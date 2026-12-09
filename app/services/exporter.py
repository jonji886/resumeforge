"""导出服务（F10.2）。

导出前检查，任一失败即阻断（抛 AuditCriticalError / ResumeForgeError）：

1. 引用与准入：每条 Claim 引用的 fact_id+version 存在，状态允许进正式简历；
2. Claim Coverage + Fact Audit：拆解失真、数字无来源、职责拔高；
3. V4 规则审计 R01–R11（纯确定性）：否认事实泄漏、幻觉项目、时间冲突、重复段落；
4. 可选 Claim 核验（--verify）：CONTRADICTED / UNSUPPORTED 阻断；
5. 锁定字段未被改写（联系方式/基本信息）；
6. 人工审批声明：引擎强制，不给 `approval` 就出不去。

HR Judge 只产出参考评分，不参与阻断（judge_blocking=False）：未校准的启发式
打分不能否决事实正确的简历。

导出确定性审计每轮全量重跑（C9），不信任生成时的缓存结果。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.audit.claim_coverage import audit_claim_coverage
from app.audit.fact_audit import audit_facts
from app.audit.v4_adapter import audit_version
from app.audit.v4_rules import AuditReport
from app.core.errors import AuditCriticalError, ResumeForgeError, SCHEMA_ERROR
from app.core.logging import utc_now
from app.core.text import normalize_text
from app.domain.audits import AuditResult, CoverageReport
from app.domain.claims import ResumeVersion
from app.domain.facts import ADMISSIBLE_STATUSES, Fact
from app.evaluation.gates import decide_quality
from app.evaluation.hr_judge import JudgeResult, judge_resume
from app.evaluation.human_review import build_review_package, has_approval, record_approval
from app.services.audit_recorder import from_coverage, from_fact, from_rules, persist
from app.services.fact_manager import FactManager
from app.services.resume_generator import extract_locked_fields
from app.storage.database import Database
from app.storage.repositories.resume_repo import ResumeRepository
from app.storage.repositories.source_repo import SourceRepository

_CONTACT_HINT = re.compile(r"(?i)(手机|电话|邮箱|email|微信|qq|@)")
_PREVIEW_LIMIT = 4000


def _collect_facts(
    db: Database, resume: ResumeVersion
) -> tuple[dict[tuple[str, int], Fact], list[str], list[str]]:
    """返回 (facts_by_ref, 无效版本引用, 未准入事实)。"""
    facts_service = FactManager(db)
    facts_by_ref: dict[tuple[str, int], Fact] = {}
    invalid_versions: list[str] = []
    inadmissible: list[str] = []
    for bullet in resume.bullets:
        for claim in bullet.claims:
            for ref in claim.fact_refs:
                pair = (ref.fact_id, ref.version)
                if pair in facts_by_ref:
                    continue
                fact = facts_service.repo.get(*pair)
                if fact is None:
                    invalid_versions.append(f"{ref.fact_id}@v{ref.version}")
                    continue
                if fact.status not in ADMISSIBLE_STATUSES:
                    inadmissible.append(f"{ref.fact_id}@v{ref.version}({fact.status})")
                facts_by_ref[pair] = fact
    return facts_by_ref, invalid_versions, inadmissible


def _source_text(db: Database, facts_by_ref: dict[tuple[str, int], Fact]) -> str:
    sources = SourceRepository(db)
    for fact in facts_by_ref.values():
        source = sources.get_resume(fact.source.source_id)
        if source is not None:
            return source.raw_text
    return ""


def _hr_review(db: Database, resume: ResumeVersion) -> dict[str, Any]:
    """离线确定性 HR 参考评分：不调模型，只作参考分，不参与阻断。"""
    jd = SourceRepository(db).get_jd(resume.target_jd_id)
    jd_text = jd.raw_text if jd is not None else ""
    resume_text = "\n".join(bullet.text for bullet in resume.bullets)
    return judge_resume(jd_text, resume_text).model_dump()


def run_export_checks(
    db: Database,
    resume: ResumeVersion,
    verification: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """返回 (blocking_findings, gate_failures, audit_details)。gate_failures 非空即阻断。"""
    facts_by_ref, invalid_versions, inadmissible = _collect_facts(db, resume)
    claim_report = audit_claim_coverage(resume, facts_by_ref)
    fact_report = audit_facts(resume, facts_by_ref)
    rules_report: AuditReport = audit_version(
        resume, facts_by_ref, original_text=_source_text(db, facts_by_ref)
    )

    gate_failures: list[dict[str, Any]] = []
    if invalid_versions:
        gate_failures.append({
            "gate": "claim_fact_reference_valid",
            "detail": f"以下事实版本引用无效：{sorted(set(invalid_versions))}",
        })
    if inadmissible:
        gate_failures.append({
            "gate": "facts_admissible",
            "detail": f"以下事实未确认，禁止进入正式简历（C2）：{sorted(set(inadmissible))}",
        })

    blocking_findings = [
        {"source": "claim_coverage", "severity": item.severity, "status": item.status,
         "detail": item.reason, "anchor": item.missing_concept}
        for item in claim_report.missing_items
        if item.severity in {"critical", "high"}
    ] + [
        {"source": "fact_audit", "severity": item.risk_level, "detail": item.finding,
         "claim_id": item.claim_id}
        for item in fact_report.findings
        if item.risk_level in {"critical", "high"}
    ] + [
        {"source": "rules_v4", "severity": item.severity.lower(), "rule_id": item.rule_id,
         "detail": item.detail, "claim_id": item.claim_id}
        for item in rules_report.blocking_findings
    ]
    if blocking_findings:
        gate_failures.append({
            "gate": "no_unresolved_critical_high",
            "detail": f"存在 {len(blocking_findings)} 条未解决 Critical/High 风险",
        })

    locked_failures = _locked_field_check(db, resume, facts_by_ref)
    if locked_failures:
        gate_failures.append({
            "gate": "locked_fields_unchanged",
            "detail": "联系方式/基本信息疑似被改写：" + "；".join(locked_failures),
        })

    # 质量决策：事实/核验阻断生效，HR Judge 只作参考（judge_blocking=False）。
    hr_review = _hr_review(db, resume)
    decision = decide_quality(
        JudgeResult.model_validate(hr_review),
        fact_audit=rules_report,
        verification=verification,
        human_approved=False,
        judge_blocking=False,
    )
    if decision.verdict != "PASS":
        gate_failures.append({
            "gate": "quality_decision",
            "detail": f"质量决策 {decision.verdict}：" + "；".join(decision.reasons),
        })

    details: dict[str, Any] = {
        "claim_coverage": claim_report.model_dump(),
        "fact_audit": fact_report.model_dump(),
        "rules_v4": rules_report.model_dump(),
        "hr_review": hr_review,
        "quality_decision": decision.model_dump(),
    }
    if verification is not None:
        details["claim_verification"] = (
            verification.model_dump() if hasattr(verification, "model_dump") else verification
        )
    return blocking_findings, gate_failures, details


def _approval_state(resume_version_id: str, approval: str | None) -> dict[str, Any]:
    """审批状态：显式声明优先，其次沿用该版本既有的审批记录。"""
    if approval is not None:
        try:
            record = record_approval(resume_version_id, approval)
        except ValueError as error:
            return {"approved": False, "source": "statement", "reason": str(error)}
        return {
            "approved": True, "source": "statement",
            "statement": record["statement"], "approved_at": record["approved_at"],
        }
    if has_approval(resume_version_id):
        return {
            "approved": True, "source": "record",
            "reason": "沿用该版本既有审批记录（版本内容不可变，审计每次重跑）",
        }
    return {"approved": False, "source": "none", "reason": "缺少人工审批声明"}


def _review_package(
    db: Database, resume: ResumeVersion, details: dict[str, Any], markdown: str
) -> dict[str, Any]:
    facts_by_ref, _, _ = _collect_facts(db, resume)
    diff = _diff_against_source(db, resume, markdown)
    package = build_review_package(
        task_id=resume.resume_version_id,
        original_resume=_source_text(db, facts_by_ref)[:_PREVIEW_LIMIT],
        generated_resume=markdown[:_PREVIEW_LIMIT],
        diff=diff[:_PREVIEW_LIMIT],
        fact_audit=details.get("fact_audit", {}),
        claim_verification=details.get("claim_verification", {}),
        hr_review=details.get("hr_review", {}),
        unresolved_issues=details.get("quality_decision", {}).get("unresolved_issues", []),
    )
    payload = package.model_dump()
    payload["note"] = (
        "这是导出前的人工核对包。核对无误后执行："
        'report export <resume_version_id> --approve "用户确认：已核对 diff"'
    )
    return payload


def export_resume(
    db: Database,
    exports_dir: Path,
    resume_version_id: str,
    approval: str | None = None,
    verification: Any = None,
    tag: str = "EXPORT",
) -> dict[str, Any]:
    resume = ResumeRepository(db).get(resume_version_id)
    if resume is None:
        raise ResumeForgeError(SCHEMA_ERROR, f"简历版本 {resume_version_id} 不存在")

    blocking, gate_failures, details = run_export_checks(db, resume, verification)
    stored = persist(db, [
        from_coverage(resume_version_id, CoverageReport.model_validate(details["claim_coverage"]), tag),
        from_fact(resume_version_id, AuditResult.model_validate(details["fact_audit"]), tag),
        from_rules(resume_version_id, AuditReport.model_validate(details["rules_v4"]), tag),
    ], tag=tag)
    details["audit_records"] = stored

    markdown = render_markdown(db, resume)

    if gate_failures:
        raise AuditCriticalError(
            gate_failures,
            extra={"audits": details, "blocking_findings": blocking},
        )

    state = _approval_state(resume_version_id, approval)
    if not state["approved"]:
        raise AuditCriticalError(
            [{
                "gate": "human_approval",
                "detail": (
                    "导出前必须取得用户明确确认（引擎强制，无参数无法绕过）："
                    f'{state["reason"]}。执行 report export {resume_version_id} '
                    '--approve "用户确认：已核对 diff"'
                ),
            }],
            extra={"review_package": _review_package(db, resume, details, markdown)},
            message="缺少人工审批声明，禁止导出",
        )

    exports_dir.mkdir(parents=True, exist_ok=True)
    stamp = utc_now().replace(":", "").replace("+00:00", "Z")
    base = exports_dir / f"{resume_version_id}_{stamp[:15]}"

    md_path = base.with_suffix(".md")
    md_path.write_text(markdown, encoding="utf-8")

    # F10.1：最终确认必须含"与原始简历的修改对比"。确定性 difflib，不经 LLM。
    diff_text = _diff_against_source(db, resume, markdown)
    diff_path = base.with_suffix(".diff")
    diff_path.write_text(diff_text, encoding="utf-8")

    details["quality_decision"].update({"human_approved": True, "export_allowed": True})
    payload = {
        "resume_version_id": resume.resume_version_id,
        "target_jd_id": resume.target_jd_id,
        "generated_at": resume.generated_at,
        "audit_status": resume.audit_status,
        "used_fact_versions": [ref.model_dump() for ref in resume.used_fact_versions],
        "bullets": [bullet.model_dump() for bullet in resume.bullets],
        "audits": details,
        "approval": state,
        "diff_file": str(diff_path),
        "disclaimer": "输出只表示用户已确认的事实被使用，不表示客观真实性已被验证（C4）。",
    }
    json_path = base.with_suffix(".json")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "status": "exported",
        "markdown": str(md_path),
        "json": str(json_path),
        "diff": str(diff_path),
        "audit_status": "passed",
        "approval": state,
        "audit_records": stored,
    }


def _locked_field_check(
    db: Database, resume: ResumeVersion, facts_by_ref: dict[tuple[str, int], Fact]
) -> list[str]:
    """生成文本中出现联系方式形态、但与原始锁定字段不一致 → 判修改（F5.3）。"""
    sources = SourceRepository(db)
    source_ids = {fact.source.source_id for fact in facts_by_ref.values()}
    locked: list[str] = []
    for source_id in source_ids:
        source = sources.get_resume(source_id)
        if source is not None:
            locked.extend(extract_locked_fields(source.raw_text))
    if not locked:
        return []
    locked_norm = {normalize_text(line) for line in locked}
    bullet_text = normalize_text(" ".join(b.text for b in resume.bullets))
    failures: list[str] = []
    for token in re.findall(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+|1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}", bullet_text
    ):
        if not any(normalize_text(token) in entry for entry in locked_norm):
            failures.append(f"出现与原始简历不一致的联系方式形态：{token}")
    return failures


def _diff_against_source(db: Database, resume: ResumeVersion, markdown: str) -> str:
    """生成简历 ↔ 原始简历的行级 diff（difflib 确定性输出，供 F10.1 用户确认）。"""
    import difflib

    sources = SourceRepository(db)
    manager = FactManager(db)
    raw_text = ""
    for ref in resume.used_fact_versions:
        fact = manager.repo.get(ref.fact_id, ref.version)
        if fact is None:
            continue
        source = sources.get_resume(fact.source.source_id)
        if source is not None:
            raw_text = source.raw_text
            break
    generated_lines = markdown.splitlines()
    original_lines = raw_text.splitlines()
    diff = difflib.unified_diff(
        original_lines, generated_lines,
        fromfile="原始简历", tofile="定制简历", lineterm="",
    )
    return "\n".join(diff)


def render_markdown(db: Database, resume: ResumeVersion) -> str:
    """确定性渲染（非 LLM，C11 同源原则）：单栏、标准章节、无表格无图片。"""
    sources = SourceRepository(db)
    facts_service = FactManager(db)
    header_lines: list[str] = []
    for ref in resume.used_fact_versions:
        fact = facts_service.repo.get(ref.fact_id, ref.version)
        if fact is None:
            continue
        source = sources.get_resume(fact.source.source_id)
        if source is not None:
            header_lines = extract_locked_fields(source.raw_text)
            break
    lines = ["# 定制简历"]
    if header_lines:
        lines.append(" | ".join(header_lines[:3]))
    lines += ["", "## 经历与项目"]
    for bullet in resume.bullets:
        lines.append(f"- {bullet.text}")
    lines += [
        "",
        "---",
        f"resume_version_id: {resume.resume_version_id}",
        f"target_jd_id: {resume.target_jd_id}",
        "本简历仅使用用户已确认的事实（C4：确认不等于证明）。",
    ]
    return "\n".join(lines) + "\n"

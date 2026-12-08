"""导出服务（F10.2）。

导出前四项校验，任一失败即阻断（抛 AuditCriticalError / ResumeForgeError）：
1. 不含 extracted / inferred / pending / rejected 状态事实；
2. 不含未解决的 Critical / High 风险 Claim；
3. 每条 Claim 引用有效 fact_id + version；
4. 锁定字段未被修改。

校验通过才落盘 Markdown（ATS 友好单栏）与 JSON（完整 Claim-Evidence 映射）。
导出确定性审计每轮全量重跑（C9），不信任生成时的缓存结果。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.audit.claim_coverage import audit_claim_coverage
from app.audit.fact_audit import audit_facts
from app.core.errors import AUDIT_CRITICAL, AuditCriticalError, ResumeForgeError, SCHEMA_ERROR
from app.core.logging import utc_now
from app.core.text import normalize_text
from app.domain.claims import ResumeVersion
from app.domain.facts import ADMISSIBLE_STATUSES, Fact
from app.services.resume_generator import extract_locked_fields
from app.storage.database import Database
from app.storage.repositories.resume_repo import ResumeRepository
from app.storage.repositories.source_repo import SourceRepository
from app.services.fact_manager import FactManager

_CONTACT_HINT = re.compile(r"(?i)(手机|电话|邮箱|email|微信|qq|@)")


def run_export_checks(
    db: Database, resume: ResumeVersion
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """返回 (blocking_findings, gate_failures, audit_details)。gate_failures 非空即阻断。"""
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

    claim_report = audit_claim_coverage(resume, facts_by_ref)
    fact_report = audit_facts(resume, facts_by_ref)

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

    return blocking_findings, gate_failures, {
        "claim_coverage": claim_report.model_dump(),
        "fact_audit": fact_report.model_dump(),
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


def export_resume(db: Database, exports_dir: Path, resume_version_id: str) -> dict[str, Any]:
    resume = ResumeRepository(db).get(resume_version_id)
    if resume is None:
        raise ResumeForgeError(SCHEMA_ERROR, f"简历版本 {resume_version_id} 不存在")

    blocking, gate_failures, audit_details = run_export_checks(db, resume)
    if gate_failures:
        raise AuditCriticalError(gate_failures)

    exports_dir.mkdir(parents=True, exist_ok=True)
    stamp = utc_now().replace(":", "").replace("+00:00", "Z")
    base = exports_dir / f"{resume_version_id}_{stamp[:15]}"

    markdown = render_markdown(db, resume)
    md_path = base.with_suffix(".md")
    md_path.write_text(markdown, encoding="utf-8")

    # F10.1：最终确认必须含"与原始简历的修改对比"。确定性 difflib，不经 LLM。
    diff_text = _diff_against_source(db, resume, markdown)
    diff_path = base.with_suffix(".diff")
    diff_path.write_text(diff_text, encoding="utf-8")

    payload = {
        "resume_version_id": resume.resume_version_id,
        "target_jd_id": resume.target_jd_id,
        "generated_at": resume.generated_at,
        "audit_status": resume.audit_status,
        "used_fact_versions": [ref.model_dump() for ref in resume.used_fact_versions],
        "bullets": [bullet.model_dump() for bullet in resume.bullets],
        "audits": audit_details,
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
    }


def _diff_against_source(db: Database, resume: ResumeVersion, markdown: str) -> str:
    """生成简历 ↔ 原始简历的行级 diff（difflib 确定性输出，供 F10.1 用户确认）。"""
    import difflib

    from app.services.fact_manager import FactManager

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

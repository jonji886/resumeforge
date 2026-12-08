"""岗位定制简历生成服务（F5 / ⑨⑩⑭）。

流程：准入事实 → LLM 生成（Bullet + Claim 原子化拆解）→ 引擎绑定事实版本
→ 确定性审计（Claim Coverage + Fact Audit 每轮全量，C9）→ 违规打回重生成
（自动修复最多 2 轮，F9.2）→ 落库。

关键设计：
- LLM 只引用 fact_id，version 由引擎绑定为当前版本（C3 不能交给概率组件）；
- 修复循环只喂确定性违规，不喂 LLM 主观意见；
- 轮次耗尽仍有 Critical/High 时 audit_status 记 blocked 并保留风险，
  绝不置为 PASS（C7）；
- resume_version_id 可由 run_id 推导，保证工作流重试幂等。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.audit.claim_coverage import audit_claim_coverage
from app.audit.fact_audit import audit_facts
from app.core.anchors import EMAIL_RE, PHONE_DASHED_RE, PHONE_RE
from app.core.errors import (
    BUDGET_EXCEEDED, FACT_NOT_CONFIRMED, SCHEMA_ERROR, ResumeForgeError,
)
from app.core.logging import utc_now
from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import Fact, FactRef
from app.domain.jd import JDSource
from app.llm.prompts import load_prompt
from app.llm.schemas.generation import GenerationResult, coerce_level
from app.services.fact_manager import FactManager
from app.storage.database import Database
from app.storage.repositories.resume_repo import ResumeRepository
from app.storage.repositories.source_repo import SourceRepository

MAX_REPAIR_ROUNDS = 2
BLOCKING_LEVELS = {"critical", "high"}


@dataclass
class GenerationOutcome:
    resume: ResumeVersion
    rounds_used: int
    claim_coverage_passed: bool
    fact_audit_passed: bool
    blocking_findings: list[dict[str, Any]] = field(default_factory=list)
    budget_exhausted: bool = False

    @property
    def audit_status(self) -> str:
        if self.blocking_findings:
            return "blocked"
        return "deterministic_passed"


def generate_resume(
    db: Database,
    adapter: Any,
    project_id: str,
    jd_id: str,
    run_id: str = "manual",
) -> GenerationOutcome:
    facts_service = FactManager(db)
    admissible = facts_service.admissible_facts(project_id)
    if not admissible:
        raise ResumeForgeError(
            FACT_NOT_CONFIRMED,
            "事实库中没有已确认事实，无法生成正式简历（C2）。请先 facts confirm。",
        )
    jd = SourceRepository(db).get_jd(jd_id)
    if jd is None:
        raise ResumeForgeError(SCHEMA_ERROR, f"JD {jd_id} 不存在，请先 analyze-jd")

    facts_by_id: dict[str, Fact] = {fact.fact_id: fact for fact in admissible}
    source_text = _source_text_for(db, admissible)
    locked_fields = extract_locked_fields(source_text)

    repair_context = ""
    outcome: GenerationOutcome | None = None
    budget_exhausted = False
    for round_index in range(MAX_REPAIR_ROUNDS + 1):
        try:
            result = _call_generator(
                adapter, admissible, jd, locked_fields, repair_context, run_id, round_index
            )
        except ResumeForgeError as error:
            # F9.3：预算耗尽停止自动优化，保留当前版本与剩余风险；
            # 首轮就耗尽则无事可留，原样上抛。禁止为继续调用跳过审计（C7）。
            if error.code == BUDGET_EXCEEDED and outcome is not None:
                budget_exhausted = True
                break
            raise
        resume = _bind(db, facts_by_id, result, jd.jd_id, project_id, run_id, round_index)
        facts_by_ref = {(fact.fact_id, fact.version): fact for fact in admissible}
        # 也允许引用旧版本？不允许——生成只用当前版本；引用不存在的版本由审计兜底。

        claim_report = audit_claim_coverage(resume, _lookup_map(db, resume))
        fact_report = audit_facts(resume, _lookup_map(db, resume))
        blocking = [
            {"source": "claim_coverage", "severity": item.severity, "detail": item.reason}
            for item in claim_report.missing_items
            if item.severity in BLOCKING_LEVELS
        ] + [
            {"source": "fact_audit", "severity": item.risk_level, "detail": item.finding}
            for item in fact_report.findings
            if item.risk_level in BLOCKING_LEVELS
        ]
        outcome = GenerationOutcome(
            resume=resume,
            rounds_used=round_index + 1,
            claim_coverage_passed=claim_report.passed,
            fact_audit_passed=fact_report.passed,
            blocking_findings=blocking,
        )
        if not blocking:
            break
        if round_index < MAX_REPAIR_ROUNDS:
            repair_context = _format_repair_context(blocking)

    assert outcome is not None
    # 预算中断必须如实透出（无论上一轮是否通过）：通过与否只以审计结果为准，
    # 标记本身告知调用方"既定修复轮次未走完"（F9.3/C7）。
    outcome.budget_exhausted = budget_exhausted
    ResumeRepository(db).save(outcome.resume, project_id)
    _set_audit_status(db, outcome.resume.resume_version_id, outcome.audit_status)
    return outcome


def _call_generator(
    adapter: Any,
    admissible: list[Fact],
    jd: JDSource,
    locked_fields: list[str],
    repair_context: str,
    run_id: str,
    round_index: int,
) -> GenerationResult:
    template, version = load_prompt("generate_resume")
    fact_lines = [
        f"- {fact.fact_id}: {fact.content}（来源原文：{fact.source.source_text}）"
        for fact in admissible
    ]
    requirement_lines = [
        f"- {item.requirement_id} [{item.requirement_type}/{item.importance}]: {item.requirement_text}"
        for item in jd.requirements
    ]
    prompt = template.replace("{confirmed_facts}", "\n".join(fact_lines))
    prompt = prompt.replace("{locked_fields}", "\n".join(locked_fields) or "（原始简历未识别到联系方式行）")
    prompt = prompt.replace("{jd_requirements}", "\n".join(requirement_lines) or "（无）")
    prompt = prompt.replace("{repair_context}", repair_context or "（无）")
    return adapter.generate(
        prompt,
        GenerationResult,
        prompt_version=version,
        run_id=run_id,
        step_id=f"generate_resume_r{round_index}",
    )


def _bind(
    db: Database,
    facts_by_id: dict[str, Fact],
    result: GenerationResult,
    jd_id: str,
    project_id: str,
    run_id: str,
    round_index: int,
) -> ResumeVersion:
    if not result.bullets:
        raise ResumeForgeError(SCHEMA_ERROR, "生成结果为空，模型未按 Schema 输出 bullets")
    resume_version_id = _resume_id(run_id, round_index)
    bullets: list[ResumeBullet] = []
    used_refs: list[FactRef] = []
    seen_pairs: set[tuple[str, int]] = set()
    claim_seq = 0

    for bullet_index, generated in enumerate(result.bullets):
        # bullet/claim id 带版本前缀：全局主键在多轮修复或同 run 重生成时
        # 不得跨版本复用，否则 INSERT OR IGNORE 会把旧轮内容混进新版本。
        bullet_id = f"{resume_version_id}_B{bullet_index + 1:02d}"
        claims: list[Claim] = []
        for generated_claim in generated.claims:
            claim_seq += 1
            refs: list[FactRef] = []
            for fact_id in generated_claim.fact_ids:
                fact = facts_by_id.get(fact_id)
                if fact is None:
                    # 保留无效引用交给审计判 critical，而不是静默丢弃——
                    # 丢弃会让"无来源内容"以"引用完整"的形态溜过去（C1）。
                    refs.append(FactRef(fact_id=fact_id, version=1))
                    continue
                refs.append(FactRef(fact_id=fact.fact_id, version=fact.version))
            if not refs:
                refs.append(FactRef(fact_id="__MISSING__", version=1))
            first = next(
                (facts_by_id[r.fact_id] for r in refs if r.fact_id in facts_by_id), None
            )
            claims.append(
                Claim(
                    claim_id=f"{resume_version_id}_C{claim_seq:03d}",
                    bullet_id=bullet_id,
                    subject=generated_claim.subject,
                    action=generated_claim.action,
                    object=generated_claim.object,
                    scope=generated_claim.scope or None,
                    responsibility_level=coerce_level(generated_claim.responsibility_level),
                    conditions=generated_claim.conditions,
                    fact_refs=refs,
                    source_text=first.source.source_text if first else "",
                    source_span=first.source.source_span if first else None,
                )
            )
            for ref in refs:
                if (ref.fact_id, ref.version) not in seen_pairs:
                    seen_pairs.add((ref.fact_id, ref.version))
                    used_refs.append(ref)
        bullets.append(
            ResumeBullet(bullet_id=bullet_id, text=generated.text, claims=claims)
        )

    return ResumeVersion(
        resume_version_id=resume_version_id,
        target_jd_id=jd_id,
        used_fact_versions=used_refs,
        generated_at=utc_now(),
        audit_status="pending",
        bullets=bullets,
    )


def _lookup_map(db: Database, resume: ResumeVersion) -> dict[tuple[str, int], Fact]:
    """审计用的 (fact_id, version) → Fact 映射；缺失版本返回 None 由审计判 invalid。"""
    facts_service = FactManager(db)
    mapping: dict[tuple[str, int], Fact] = {}
    for ref in resume.used_fact_versions:
        fact = facts_service.repo.get(ref.fact_id, ref.version)
        if fact is not None:
            mapping[(ref.fact_id, ref.version)] = fact
    for bullet in resume.bullets:
        for claim in bullet.claims:
            for ref in claim.fact_refs:
                if (ref.fact_id, ref.version) not in mapping:
                    fact = facts_service.repo.get(ref.fact_id, ref.version)
                    if fact is not None:
                        mapping[(ref.fact_id, ref.version)] = fact
    return mapping


def _format_repair_context(blocking: list[dict[str, Any]]) -> str:
    lines = [
        f"- [{item['source']}/{item['severity']}] {item['detail']}" for item in blocking
    ]
    return "上一轮拆解存在以下确定性违规，只修复这些问题，其余内容保持不变：\n" + "\n".join(lines)


def extract_locked_fields(raw_text: str) -> list[str]:
    """F5.3 锁定字段的来源：从原文提取联系方式行与首行（姓名/职位）。

    锁定字段不进事实库（PRD 7.9.3），只用于生成透传与导出一致性校验。
    """
    locked: list[str] = []
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if lines and len(lines[0]) <= 40:
        locked.append(lines[0])
    for line in lines:
        if any(pattern.search(line) for pattern in (EMAIL_RE, PHONE_RE, PHONE_DASHED_RE)):
            if line not in locked:
                locked.append(line)
    return locked


def _resume_id(run_id: str, round_index: int) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "", run_id)[:24] or "MANUAL"
    return f"RV_{safe}_{round_index}"


def _set_audit_status(db: Database, resume_version_id: str, status: str) -> None:
    with db.connection() as connection:
        connection.execute(
            "UPDATE resume_versions SET audit_status = ? WHERE resume_version_id = ?",
            (status, resume_version_id),
        )


def _source_text_for(db: Database, facts: list[Fact]) -> str:
    """取事实对应的原始简历全文（用于锁定字段提取与 Reviewer 输入）。"""
    sources = SourceRepository(db)
    texts: list[str] = []
    for fact in facts:
        source = sources.get_resume(fact.source.source_id)
        if source is not None and source.raw_text not in texts:
            texts.append(source.raw_text)
    return "\n".join(texts)

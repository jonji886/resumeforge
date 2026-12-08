"""Reviewer 语义审计（F7.3 / F9.1，LLM 层）。

C6 分离要求：本模块独立组装 Reviewer 输入（原始材料引用 + 已确认事实及版本 +
生成简历 + Claim 映射 + JD 要求），**不传入生成模型的推理过程或自我解释**；
Reviewer 使用独立会话与独立 Prompt。

已知局限（必须写入结果）：首版使用同一供应商的独立会话不构成真正独立，
无法消除共同偏差；缓解路径为规则引擎、人工抽查与后续异构模型交叉审计。

裁判模型未配置时显式抛错而不是复用主模型——同模型自审等于假审计（C10）。
语义审计属概率能力，不承诺 100%（C10）。
"""

from __future__ import annotations

from typing import Any

from app.core.errors import MODEL_UNAVAILABLE, ResumeForgeError
from app.core.logging import utc_now
from app.domain.audits import AuditFinding, AuditResult, Severity
from app.domain.claims import ResumeVersion
from app.domain.facts import Fact
from app.domain.jd import JDSource
from app.llm.adapter import LLMAdapter
from app.llm.prompts import load_prompt
from app.llm.schemas.semantic_audit import SemanticAuditResult

RULE_VERSION = "semantic_audit_v1"

SEVERITY_MAP = {"critical": "critical", "high": "high", "medium": "medium", "low": "low"}


def audit_semantic(
    resume: ResumeVersion,
    facts_by_ref: dict[tuple[str, int], Fact],
    jd: JDSource,
    source_raw_text: str,
    settings: Any = None,
    run_id: str = "manual",
) -> AuditResult:
    reviewer_settings = settings
    if reviewer_settings is not None and not reviewer_settings.reviewer_configured:
        raise ResumeForgeError(
            MODEL_UNAVAILABLE,
            "裁判模型未配置，语义审计拒绝以主模型自审代替（C6/C10）",
        )
    adapter = LLMAdapter(settings=reviewer_settings, role="reviewer")
    # 独立性提示必须反映实际配置，不得写死"同模型不同会话"：
    # 若 reviewer 与主模型确为同端点同模型，如实标注；跨厂商/跨模型则标注实际差异。
    main_url, _, main_model = reviewer_settings.endpoint("main") if reviewer_settings else ("", "", "")
    same_endpoint = (
        reviewer_settings is not None
        and reviewer_settings.reviewer_llm_base_url == main_url
        and adapter.model == main_model
    )
    independence_note = (
        "裁判与主模型为同端点同模型（独立上下文不等于独立判断，无法消除共同偏差）；"
        if same_endpoint
        else "裁判与主模型为不同端点/不同模型，降低共同偏差，但仍不保证完全独立；"
    )
    prompt_values = _assemble_prompt(resume, facts_by_ref, jd, source_raw_text)
    template, version = load_prompt("semantic_audit")
    for key, value in prompt_values.items():
        template = template.replace("{" + key + "}", value)
    result = adapter.generate(
        template,
        SemanticAuditResult,
        prompt_version=version,
        temperature=0.1,
        run_id=run_id,
        step_id="semantic_audit",
    )

    findings = [
        AuditFinding(
            finding_id=f"SEM_{item.claim_id}_{index + 1:03d}",
            audit_type="fact",
            risk_level=SEVERITY_MAP.get(item.severity, "medium"),
            finding=f"[{item.risk_type}] {item.reason}",
            claim_id=item.claim_id,
            evidence_refs=[item.claim_id],
            suggestion=item.suggested_revision or None,
            reviewer=f"reviewer:{adapter.model}",
            interviewer_question=item.interviewer_question or None,
            created_at=utc_now(),
        )
        for index, item in enumerate(result.findings)
    ]
    blocking = any(f.risk_level in {"critical", "high"} for f in findings)
    risk: Severity = "high" if blocking else ("medium" if findings else "info")
    return AuditResult(
        audit_id=f"AUDIT_{utc_now().replace(':', '').replace('-', '')[:15]}_SEM",
        resume_version_id=resume.resume_version_id,
        audit_type="fact",
        rule_version=f"{RULE_VERSION}/{version}",
        risk_level=risk,
        findings=findings,
        passed=not blocking,
        created_at=utc_now(),
        note=(
            independence_note
            + "语义审计属概率检查，不承诺 100% 正确（C10）。"
        ),
    )


def _assemble_prompt(
    resume: ResumeVersion,
    facts_by_ref: dict[tuple[str, int], Fact],
    jd: JDSource,
    source_raw_text: str,
) -> dict[str, str]:
    """独立组装 Reviewer 输入：只有材料，没有生成侧的任何解释（C6）。"""
    cited_pairs: set[tuple[str, int]] = set()
    bullet_lines: list[str] = []
    for bullet in resume.bullets:
        claim_lines = []
        for claim in bullet.claims:
            refs = [f"{ref.fact_id}@v{ref.version}" for ref in claim.fact_refs]
            cited_pairs.update((ref.fact_id, ref.version) for ref in claim.fact_refs)
            claim_lines.append(
                f"  - {claim.claim_id}: 主体={claim.subject} 动作={claim.action} "
                f"对象={claim.object} 范围={claim.scope or '-'} "
                f"职责级={claim.responsibility_level or '-'} 引用={refs}"
            )
        bullet_lines.append(f"Bullet {bullet.bullet_id}: {bullet.text}\n" + "\n".join(claim_lines))

    fact_lines = []
    for pair in sorted(cited_pairs):
        fact = facts_by_ref.get(pair)
        if fact is None:
            fact_lines.append(f"- {pair[0]}@v{pair[1]}: （事实库中不存在）")
            continue
        fact_lines.append(
            f"- {fact.fact_id}@v{fact.version} [{fact.status}]: {fact.content}\n"
            f"  原文引用: {fact.source.source_text} ({fact.source.source_span or '未提供'})"
        )

    requirements = [
        f"- {item.requirement_id} [{item.requirement_type}/{item.importance}]: {item.requirement_text}"
        for item in jd.requirements
    ]
    return {
        "source_excerpts": source_raw_text[:6000],
        "confirmed_facts": "\n".join(fact_lines) or "（无）",
        "jd_requirements": "\n".join(requirements) or "（无）",
        "bullets_with_claims": "\n".join(bullet_lines) or "（无）",
    }

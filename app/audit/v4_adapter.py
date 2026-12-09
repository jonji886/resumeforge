"""领域对象 → v4_rules 入参的适配层。

`app/audit/v4_rules.py` 是纯确定性规则（无模型），入参是原始 dict/文本，便于单测；
主流程手里是 `ResumeVersion`，转换逻辑集中在这里，生成与导出共用同一份口径。
"""

from __future__ import annotations

from app.audit.v4_rules import AuditReport, audit_resume_v4
from app.domain.claims import ResumeVersion
from app.domain.facts import Fact

RULE_VERSION = "v4_rules_v1"


def claim_dicts(resume: ResumeVersion) -> list[dict]:
    """ResumeVersion 的 Claim 摊平成 R01–R11 认识的形状。"""
    claims: list[dict] = []
    for bullet in resume.bullets:
        for claim in bullet.claims:
            claims.append({
                "claim_id": claim.claim_id,
                "subject": claim.subject,
                "action": claim.action,
                "object": claim.object,
                "scope": claim.scope,
                "responsibility_level": claim.responsibility_level,
                "fact_refs": [
                    {"fact_id": ref.fact_id, "version": ref.version}
                    for ref in claim.fact_refs
                ],
            })
    return claims


def denied_fact_ids(facts_by_ref: dict[tuple[str, int], Fact]) -> set[str]:
    """用户明确否决（rejected）的事实：R01 的输入。

    UNKNOWN 一类交给导出前的准入检查（facts_admissible）负责，这里不重复判，
    否则同一条问题会在 findings 里出现两次，掩盖真正的增量信息。
    """
    return {
        fact.fact_id
        for fact in facts_by_ref.values()
        if fact.status == "rejected"
    }


def audit_version(
    resume: ResumeVersion,
    facts_by_ref: dict[tuple[str, int], Fact],
    original_text: str = "",
) -> AuditReport:
    """对一份简历版本跑 R01–R11。facts_by_ref 用 (fact_id, version) 作键。"""
    facts_by_id = {fact.fact_id: fact for fact in facts_by_ref.values()}
    return audit_resume_v4(
        resume_text="\n".join(bullet.text for bullet in resume.bullets),
        claims=claim_dicts(resume),
        facts_by_id=facts_by_id,
        denied_fact_ids=denied_fact_ids(facts_by_ref),
        unknown_fact_ids=set(),
        original_text=original_text,
    )

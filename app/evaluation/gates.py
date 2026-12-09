"""Final quality gate. Fact errors cannot be offset by high HR scores."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.audit.claim_verifier import VerificationReport, verification_gate
from app.audit.v4_rules import AuditReport
from app.evaluation.hr_judge import JudgeResult

Verdict = Literal["PASS", "REVISE", "BLOCK"]


class QualityDecision(BaseModel):
    verdict: Verdict
    reasons: list[str]
    export_allowed: bool
    human_approved: bool
    unresolved_issues: list[str]


def decide_quality(
    judge: JudgeResult,
    fact_audit: AuditReport | None = None,
    verification: VerificationReport | None = None,
    human_approved: bool = False,
    unresolved_issues: list[str] | None = None,
    judge_blocking: bool = True,
) -> QualityDecision:
    """最终质量决策。

    judge_blocking=False 时 HR Judge 只产出参考意见、不参与阻断：未校准的启发式
    评分不能否决事实正确的简历（阻断权只给确定性规则与 Claim 核验）。
    """
    issues = list(unresolved_issues or [])
    reasons: list[str] = []

    if fact_audit is not None and fact_audit.blocked:
        reasons.append(
            "事实审计存在 CRITICAL/HIGH 问题：" + ", ".join(
                item.rule_id for item in fact_audit.blocking_findings
            )
        )
    if verification is not None:
        gate = verification_gate(verification)
        if gate["blocked"]:
            reasons.append(
                "Claim 核验发现不可接受陈述：contradicted="
                + str(gate["contradicted"]) + ", unsupported=" + str(gate["unsupported"])
            )
        issues.extend(gate["partially_supported"])

    if reasons:
        return QualityDecision(
            verdict="BLOCK", reasons=reasons, export_allowed=False,
            human_approved=human_approved, unresolved_issues=issues,
        )

    if judge_blocking:
        if judge.verdict == "BLOCK":
            return QualityDecision(
                verdict="BLOCK", reasons=["HR Judge 判定 BLOCK"], export_allowed=False,
                human_approved=human_approved, unresolved_issues=issues,
            )
        if judge.verdict == "REVISE" or issues:
            if judge.verdict == "REVISE":
                reasons.append("HR Judge 判定 REVISE")
            if issues:
                reasons.append("仍有未解决问题：" + ", ".join(issues))
            return QualityDecision(
                verdict="REVISE", reasons=reasons, export_allowed=False,
                human_approved=human_approved, unresolved_issues=issues,
            )
    else:
        if judge.verdict != "PASS":
            reasons.append(
                f"HR 参考评分 {judge.verdict}（加权 {judge.weighted_total}，阈值 "
                f"{judge.thresholds.pass_total}）；该项未校准，仅作参考，不阻断导出"
            )
        if issues:
            reasons.append("仍有未解决问题：" + ", ".join(issues))
            return QualityDecision(
                verdict="REVISE", reasons=reasons, export_allowed=False,
                human_approved=human_approved, unresolved_issues=issues,
            )

    reasons.append("自动门禁全部通过")
    return QualityDecision(
        verdict="PASS", reasons=reasons,
        export_allowed=human_approved,  # 人工审核不可跳过
        human_approved=human_approved, unresolved_issues=issues,
    )

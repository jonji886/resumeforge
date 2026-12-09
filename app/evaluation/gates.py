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
    judge: JudgeResult | None,
    fact_audit: AuditReport | None = None,
    verification: VerificationReport | None = None,
    human_approved: bool = False,
    unresolved_issues: list[str] | None = None,
    judge_blocking: bool = True,
    judge_error: str | None = None,
) -> QualityDecision:
    """最终质量决策。

    judge_blocking=False 时 HR Judge 只产出参考意见、不参与阻断：未校准的启发式
    评分不能否决事实正确的简历（阻断权只给确定性规则与 Claim 核验）。
    judge=None 表示评审器不可用/执行异常：reviewer 为必需时阻断，为参考时如实
    记录 ERROR，绝不当作 PASS。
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

    if judge is None:
        detail = judge_error or "评审器不可用"
        if judge_blocking:
            reasons.append(f"HR 评审执行异常且该项目定义为必需审计：{detail}")
        else:
            issues.append(f"HR 评审执行异常（已记 ERROR，未参与阻断）：{detail}")

    if reasons:
        return QualityDecision(
            verdict="BLOCK", reasons=reasons, export_allowed=False,
            human_approved=human_approved, unresolved_issues=issues,
        )

    if judge is None:
        # 必需评审缺失已进 reasons；此处只剩"参考评审不可用"的路径。
        reasons.append("自动门禁全部通过；HR 参考评审不可用（ERROR，未参与阻断）")
        return QualityDecision(
            verdict="PASS", reasons=reasons,
            export_allowed=human_approved,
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
                f"HR 参考评分 {judge.verdict}（模式 {judge.mode}，加权 {judge.weighted_total}，"
                f"阈值 {judge.thresholds.pass_total}）；"
                + ("该项为本地启发式打分，未校准，仅作参考，不阻断导出"
                   if judge.mode == "HEURISTIC"
                   else "该项为模型评审，未校准，仅作参考，不阻断导出")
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

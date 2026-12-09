"""Isolated Claim Verifier (V4 Phase 3).

The verifier receives only a fixed input bundle. It never receives the generator's
reasoning, fact-store internals, or the HR judge verdict. A model-backed verifier
is injected as a callable; deterministic verification is available for tests and
offline use. Score-only outputs are rejected.
"""

from __future__ import annotations

from typing import Callable, Literal

from pydantic import BaseModel, Field

Verdict = Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "UNSUPPORTED", "CONTRADICTED"]

# 审计执行状态：必须能把"没跑"和"跑了通过"区分开，否则未执行会被读成 PASS。
AuditStatus = Literal["NOT_RUN", "PASS", "FAIL", "ERROR", "SKIPPED"]

BUNDLE_FIELDS = (
    "original_resume", "confirmed_facts", "user_answers", "claim_map", "final_resume",
)


class ClaimVerification(BaseModel):
    claim_id: str
    verdict: Verdict
    evidence: str
    reason: str


class VerificationReport(BaseModel):
    items: list[ClaimVerification] = Field(default_factory=list)
    context_fields: list[str] = Field(default_factory=list)
    note: str = ""


def build_verifier_bundle(
    original_resume: str,
    confirmed_facts: list[dict],
    user_answers: list[dict],
    claim_map: dict,
    final_resume: str,
) -> dict:
    """Whitelist inputs. Nothing else may enter the verifier context."""
    return {
        "original_resume": original_resume,
        "confirmed_facts": confirmed_facts,
        "user_answers": user_answers,
        "claim_map": claim_map,
        "final_resume": final_resume,
    }


def verify_claims(
    bundle: dict,
    judge: Callable[[dict], list[dict]],
    model_isolated: bool = True,
) -> VerificationReport:
    """Run an injected verifier and enforce the output schema."""
    if set(bundle) != set(BUNDLE_FIELDS):
        raise ValueError("验证器上下文字段必须严格等于白名单")
    raw = judge(dict(bundle))
    if not isinstance(raw, list):
        raise ValueError("验证器输出必须是逐条 claim 的数组，禁止只给一个总分")
    items = [ClaimVerification.model_validate(item) for item in raw]
    return VerificationReport(
        items=items,
        context_fields=list(BUNDLE_FIELDS),
        note=("模型上下文隔离" if model_isolated else
              "警告：与主模型同源，仅独立上下文，无法消除共同偏差"),
    )


def deterministic_verifier(bundle: dict) -> list[dict]:
    """Offline verifier: uses only explicit evidence in the claim map."""
    results: list[dict] = []
    fact_texts = " ".join(
        str(item.get("content", "")) for item in bundle.get("confirmed_facts", [])
    )
    answers = " ".join(str(item.get("answer", "")) for item in bundle.get("user_answers", []))
    denied = {
        str(item.get("fact_id")) for item in bundle.get("confirmed_facts", [])
        if item.get("status") == "denied"
    }
    for claim in bundle.get("claim_map", {}).get("claims", []):
        refs = claim.get("fact_refs", [])
        ref_ids = {str(ref.get("fact_id")) for ref in refs}
        if ref_ids & denied:
            results.append({
                "claim_id": claim["claim_id"], "verdict": "CONTRADICTED",
                "evidence": "引用已否认事实", "reason": "用户明确否认的事实不得进入简历",
            })
            continue
        evidence = " ".join(str(ref.get("content") or "") for ref in refs)
        if not evidence:
            results.append({
                "claim_id": claim["claim_id"], "verdict": "UNSUPPORTED",
                "evidence": "", "reason": "无可用事实证据",
            })
            continue
        key = claim.get("object", "")
        supported = key in evidence or key in fact_texts or key in answers
        results.append({
            "claim_id": claim["claim_id"],
            "verdict": "SUPPORTED" if supported else "PARTIALLY_SUPPORTED",
            "evidence": evidence[:200],
            "reason": "证据直接包含主张对象" if supported else "仅存在关联事实，未直接覆盖主张对象",
        })
    return results


def verification_gate(report: VerificationReport) -> dict:
    """BLOCK on contradictions/unsupported claims; PARTIAL is a repair signal."""
    contradicted = [item.claim_id for item in report.items if item.verdict == "CONTRADICTED"]
    unsupported = [item.claim_id for item in report.items if item.verdict == "UNSUPPORTED"]
    partial = [item.claim_id for item in report.items if item.verdict == "PARTIALLY_SUPPORTED"]
    return {
        "blocked": bool(contradicted or unsupported),
        "contradicted": contradicted,
        "unsupported": unsupported,
        "partially_supported": partial,
    }


def verification_status(
    report: VerificationReport | None = None,
    *,
    requested: bool = False,
    error: str | None = None,
    skip_reason: str = "",
) -> dict:
    """统一审计状态语义（P0-1）。

    - requested=False  → NOT_RUN（没有要求执行）
    - requested=True + error → ERROR（执行异常，绝不等于通过）
    - requested=True + report → FAIL（存在 CONTRADICTED/UNSUPPORTED）或 PASS
    - requested=True + report=None + skip_reason → SKIPPED（按规则跳过，须带原因）

    返回结构固定为 {status, reason, blocked}，供 CLI/导出/落库共用同一口径。
    """
    if error is not None:
        return {"status": "ERROR", "reason": error, "blocked": True}
    if report is not None:
        gate = verification_gate(report)
        return {
            "status": "FAIL" if gate["blocked"] else "PASS",
            "reason": (
                "存在 CONTRADICTED/UNSUPPORTED 陈述"
                if gate["blocked"] else "逐条核验未发现矛盾或无依据陈述"
            ),
            "blocked": gate["blocked"],
            "gate": gate,
        }
    if requested and skip_reason:
        return {"status": "SKIPPED", "reason": skip_reason, "blocked": False}
    return {
        "status": "NOT_RUN",
        "reason": "未请求逐条 Claim 核验（可选审计，需配置独立裁判模型）",
        "blocked": False,
    }

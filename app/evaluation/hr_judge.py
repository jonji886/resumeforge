"""Independent HR reviewer.

The reviewer sees only the JD and the final resume (plus a deterministic ATS
extraction result). It never sees the fact store, generator reasoning, claim
verifier verdict, or other reviewers' scores.
"""

from __future__ import annotations

from typing import Callable, Literal

from pydantic import BaseModel, Field, model_validator

from app.evaluation.ats import check_ats

DIMENSIONS = {
    "JD Relevance": 0.25,
    "Evidence Coverage": 0.25,
    "Recruiter Scanability": 0.20,
    "Clarity": 0.15,
    "Conciseness": 0.10,
    "ATS Readability": 0.05,
}
Verdict = Literal["PASS", "REVISE", "BLOCK"]
Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
# 评审模式必须可区分：离线启发式 ≠ 真实 LLM 评审（P1-2）。
JudgeMode = Literal["HEURISTIC", "LLM_JUDGE", "NOT_CONFIGURED", "ERROR"]


class JudgeThresholds(BaseModel):
    pass_total: float = 3.7
    min_dimension: int = 3
    max_high_findings: int = 0
    max_medium_findings: int = 2


class JudgeFinding(BaseModel):
    dimension: str
    severity: Severity
    issue: str
    resume_paragraph: str = ""
    jd_requirement: str = ""
    suggestion: str = ""


class JudgeResult(BaseModel):
    scores: dict[str, int]
    reasons: dict[str, str]
    weighted_total: float
    findings: list[JudgeFinding] = Field(default_factory=list)
    verdict: Verdict
    thresholds: JudgeThresholds
    context_fields: list[str]
    model_note: str
    ats: dict
    # 评审模式：HEURISTIC（本地规则）/ LLM_JUDGE（真实模型评审）/
    # NOT_CONFIGURED（无可用评审器）/ ERROR（执行失败）。默认 HEURISTIC。
    mode: JudgeMode = "HEURISTIC"
    mode_reason: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> "JudgeResult":
        if set(self.scores) != set(DIMENSIONS):
            raise ValueError("Judge 必须输出全部 6 个维度")
        if any(not 1 <= score <= 5 for score in self.scores.values()):
            raise ValueError("维度打分必须在 1-5 之间")
        return self


def build_judge_context(jd_text: str, resume_text: str) -> dict:
    """Whitelist: two fields only. Enforced before the model call."""
    return {"jd": jd_text, "resume": resume_text}


def deterministic_judge(jd_text: str, resume_text: str, ats: dict) -> dict:
    """Offline fallback. Explicitly labelled as deterministic, not an LLM HR review."""
    jd_terms = [term.strip() for term in jd_text.replace("\n", " ").split() if len(term.strip()) >= 2]
    hits = sum(1 for term in jd_terms[:40] if term in resume_text)
    coverage = hits / len(jd_terms[:40]) if jd_terms else 0.0
    relevance = max(1, min(5, 1 + int(coverage * 6)))
    bullets = ats.get("bullets", 0)
    evidence = max(1, min(5, 1 + int(bullets / 2)))
    scan = ats["score"]
    clarity = 4 if ats["sections"] >= 3 else 2
    concise = 4 if ats["length"] <= 3000 else 3
    return {
        "scores": {
            "JD Relevance": relevance,
            "Evidence Coverage": evidence,
            "Recruiter Scanability": scan,
            "Clarity": clarity,
            "Conciseness": concise,
            "ATS Readability": ats["score"],
        },
        "reasons": {
            "JD Relevance": f"离线词面覆盖率 {coverage:.0%}，非语义判断",
            "Evidence Coverage": f"基于 {bullets} 个项目符号的启发式估计",
            "Recruiter Scanability": "来自确定性 ATS 文本提取",
            "Clarity": "基于章节完整性的启发式估计",
            "Conciseness": "基于长度的启发式估计",
            "ATS Readability": "来自确定性 ATS 文本提取",
        },
        "findings": [{"dimension": "ATS Readability", "severity": "LOW",
                      "issue": item} for item in ats["findings"]],
    }


def judge_resume(
    jd_text: str,
    resume_text: str,
    model_callable: Callable[[dict], dict] | None = None,
    thresholds: JudgeThresholds | None = None,
    ats: dict | None = None,
) -> JudgeResult:
    limits = thresholds or JudgeThresholds()
    context = build_judge_context(jd_text, resume_text)
    ats_result = ats or check_ats(resume_text)
    if model_callable is None:
        raw = deterministic_judge(jd_text, resume_text, ats_result)
        model_note = "离线确定性兜底评审，不是 LLM HR 评审，不得作为已校准 HR 结论"
        mode: JudgeMode = "HEURISTIC"
        mode_reason = ("评分由 Python 规则计算（词面覆盖/ATS 提取/长度），"
                       "未调用任何模型；不代表真实 HR 判断")
    else:
        raw = model_callable(dict(context))
        if not isinstance(raw, dict):
            raise ValueError("HR Judge 输出必须是对象")
        model_note = "模型评审；若与生成模型同源，仅为独立上下文，无法消除共同偏差"
        mode = "LLM_JUDGE"
        mode_reason = "由注入的模型评审函数打分；是否独立取决于该端点的实际配置"

    scores = dict(raw.get("scores", {}))
    if "ATS Readability" in scores:
        scores["ATS Readability"] = ats_result["score"]
    reasons = dict(raw.get("reasons", {}))
    reasons.setdefault("ATS Readability", "确定性文本提取结果")
    findings = [JudgeFinding.model_validate(item) for item in raw.get("findings", [])]
    weighted = round(
        sum(DIMENSIONS[name] * scores[name] for name in DIMENSIONS), 3
    )
    high = sum(1 for item in findings if item.severity in {"HIGH", "CRITICAL"})
    medium = sum(1 for item in findings if item.severity == "MEDIUM")
    critical = any(item.severity == "CRITICAL" for item in findings)
    if critical:
        verdict: Verdict = "BLOCK"
    elif (weighted >= limits.pass_total
          and all(score >= limits.min_dimension for score in scores.values())
          and high <= limits.max_high_findings
          and medium <= limits.max_medium_findings):
        verdict = "PASS"
    else:
        verdict = "REVISE"

    return JudgeResult(
        scores=scores, reasons=reasons, weighted_total=weighted, findings=findings,
        verdict=verdict, thresholds=limits, context_fields=list(context),
        model_note=model_note, ats=ats_result, mode=mode, mode_reason=mode_reason,
    )

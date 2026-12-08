"""Phase 4 acceptance: isolated judge, verdicts, bounded repair, human gate."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.audit.claim_verifier import ClaimVerification, VerificationReport
from app.audit.v4_rules import AuditReport, Finding
from app.evaluation.ats import check_ats
from app.evaluation.gates import decide_quality
from app.evaluation.hr_judge import DIMENSIONS, JudgeThresholds, build_judge_context, judge_resume
from app.evaluation.human_review import build_review_package, has_approval, record_approval
from app.evaluation.repair_loop import run_repair_loop

JD = "岗位：技术支持工程师。必须：熟悉Linux，负责客户问题排查。加分：Python脚本。"
RESUME = """# 个人简历
联系方式：zhangsan@example.com | 139-0000-0000
## 个人简介
具备多年企业客户技术支持经验，熟悉Linux问题排查与自动化巡检，能够独立完成客户现场问题定位与闭环。
## 工作经历
- 独立负责20+家客户的技术支持，熟悉Linux问题排查，持续优化客户响应流程
- 编写Python脚本自动化日常巡检，减少重复人工检查工作
- 参与跨部门协作，整理常见问题知识库并推动落地
## 教育背景
本科
## 专业技能
Linux、Python、客户支持
"""


def good_model(context: dict) -> dict:
    assert set(context) == {"jd", "resume"}
    return {
        "scores": {name: 4 for name in DIMENSIONS},
        "reasons": {name: "符合" for name in DIMENSIONS},
        "findings": [],
    }


def weak_model(context: dict) -> dict:
    return {
        "scores": {name: 2 for name in DIMENSIONS},
        "reasons": {name: "不足" for name in DIMENSIONS},
        "findings": [{"dimension": "JD Relevance", "severity": "MEDIUM",
                      "issue": "核心要求未突出", "suggestion": "前置相关经历"}],
    }


def test_judge_context_contains_only_jd_and_resume():
    context = build_judge_context(JD, RESUME)
    assert set(context) == {"jd", "resume"}
    assert "facts" not in context and "claim_verifier" not in context


def test_judge_schema_validation_rejects_bad_score():
    def bad(context: dict) -> dict:
        return {"scores": {name: 9 for name in DIMENSIONS}, "reasons": {}}
    with pytest.raises(ValueError):
        judge_resume(JD, RESUME, model_callable=bad)


def test_ats_result_overrides_model_ats_score():
    result = judge_resume(JD, RESUME, model_callable=good_model)
    assert result.scores["ATS Readability"] == check_ats(RESUME)["score"]
    assert result.ats["method"] == "deterministic_text_extraction"


def test_pass_revise_block_verdicts():
    assert judge_resume(JD, RESUME, model_callable=good_model).verdict == "PASS"
    assert judge_resume(JD, RESUME, model_callable=weak_model).verdict == "REVISE"

    def blocking(context: dict) -> dict:
        return {**good_model(context), "findings": [
            {"dimension": "Evidence Coverage", "severity": "CRITICAL", "issue": "关键经历无证据"}
        ]}
    assert judge_resume(JD, RESUME, model_callable=blocking).verdict == "BLOCK"


def test_offline_judge_is_labelled():
    result = judge_resume(JD, RESUME)
    assert "离线确定性兜底" in result.model_note


def test_fact_error_cannot_be_offset_by_high_scores():
    judge = judge_resume(JD, RESUME, model_callable=good_model)
    audit = AuditReport(findings=[Finding(
        rule_id="R01_DENIED_LEAKAGE", severity="CRITICAL", detail="否认事实泄漏")], blocked=True)
    decision = decide_quality(judge, fact_audit=audit, human_approved=True)
    assert decision.verdict == "BLOCK"
    assert decision.export_allowed is False


def test_pass_requires_human_approval_for_export():
    judge = judge_resume(JD, RESUME, model_callable=good_model)
    decision = decide_quality(judge)
    assert decision.verdict == "PASS" and decision.export_allowed is False
    assert decide_quality(judge, human_approved=True).export_allowed is True


def test_repair_loop_stops_after_two_rounds():
    evaluations = {"n": 0}

    def evaluate():
        evaluations["n"] += 1
        return decide_quality(judge_resume(JD, RESUME, model_callable=weak_model))

    repairs = []
    outcome = run_repair_loop(evaluate, lambda issues: repairs.append(issues))
    assert outcome.rounds_used == 2
    assert outcome.evaluations_run == 3
    assert outcome.exhausted is True
    assert outcome.decision.verdict == "REVISE"


def test_repair_loop_success_and_block_shortcut():
    states = iter(["REVISE", "PASS"])
    def evaluate():
        return decide_quality(judge_resume(JD, RESUME,
            model_callable=(weak_model if next(states) == "REVISE" else good_model)))
    outcome = run_repair_loop(evaluate, lambda issues: None)
    assert outcome.rounds_used == 1 and outcome.exhausted is False

    def blocked():
        return decide_quality(
            judge_resume(JD, RESUME, model_callable=good_model),
            fact_audit=AuditReport(findings=[Finding(
                rule_id="R03_INVALID_REFERENCE", severity="CRITICAL", detail="无效引用")], blocked=True),
        )
    blocked_outcome = run_repair_loop(blocked, lambda issues: pytest.fail("must not repair BLOCK"))
    assert blocked_outcome.decision.verdict == "BLOCK" and blocked_outcome.rounds_used == 0


def test_human_review_package_and_explicit_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    from app.core.paths import ensure_user_home
    ensure_user_home()
    package = build_review_package(
        "T1", "原简历", RESUME, "--- diff ---", {}, {}, {}, ["待确认问题"],
    )
    assert package.original_resume == "原简历" and package.diff == "--- diff ---"
    with pytest.raises(ValueError):
        record_approval("T1", "随便看看")
    assert has_approval("T1") is False
    assert record_approval("T1", "我已逐项核对，确认导出")["approved"] is True
    assert has_approval("T1") is True

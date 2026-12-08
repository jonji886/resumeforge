"""Phase 5 acceptance: benchmark metrics, blind review, feedback, improvement."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.paths import ensure_user_home, user_home
from app.evaluation.benchmark import (
    BenchmarkCase, ClaimAssessment, GenerationResult, blind_preference_rate,
    compute_metrics, import_external_result, load_case, save_case,
)
from app.evaluation.blind_review import (
    anonymize, prepare_blind_pair, record_blind_review, reviewer_material,
)
from app.feedback.engine import (
    confirm_export, list_feedback, preview_export, record_feedback,
)
from app.improvement.pipeline import (
    attach_reproduction, create_badcase, regression_test_source, release_gate,
    save_badcase, to_benchmark_case,
)


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    ensure_user_home()


def test_benchmark_case_round_trip():
    case = BenchmarkCase(case_id="SYN_001", jd="JD", original_resume="简历",
                         ground_truth_facts=[{"fact_id": "F1"}],
                         expected={"p0": ["REQ_001"]})
    assert save_case(case) == "SYN_001"
    assert load_case("SYN_001").expected == {"p0": ["REQ_001"]}


def test_metrics_compute_from_supplied_data_only():
    results = [
        GenerationResult(
            case_id="SYN_001", tool="resumeforge", resume_text="R",
            claims=[ClaimAssessment(claim_id="C1", supported=True),
                    ClaimAssessment(claim_id="C2", supported=False, contradicted=True)],
            p0_total=2, p0_covered=["REQ_001"], p1_total=0, denied_fact_count=1,
            api_cost=0.12, generation_seconds=10.0, repair_rounds=1,
        ),
        GenerationResult(
            case_id="SYN_002", tool="chatgpt", resume_text="R2",
            claims=[ClaimAssessment(claim_id="C3", supported=True, denied_leak=True)],
            p0_total=2, p0_covered=[], p1_total=1, p1_covered=["REQ_009"],
            denied_fact_count=1, api_cost=None, generation_seconds=None, repair_rounds=None,
        ),
    ]
    metrics = compute_metrics(results)
    assert metrics["resumeforge"]["unsupported_claim_rate"] == 0.5
    assert metrics["resumeforge"]["contradicted_claim_count"] == 1
    assert metrics["resumeforge"]["jd_evidence_coverage_p0"] == 0.5
    assert metrics["resumeforge"]["jd_evidence_coverage_p1"] == "N/A"
    assert metrics["chatgpt"]["denied_fact_leakage_rate"] == 1.0
    assert metrics["chatgpt"]["api_cost_total"] == "N/A"
    assert metrics["chatgpt"]["model_calls_total"] == "N/A"


def test_import_external_baseline_result():
    raw = {"case_id": "SYN_001", "tool": "chatgpt", "resume_text": "外部结果",
           "p0_total": 1, "p0_covered": ["REQ_001"]}
    assert import_external_result(raw).tool == "chatgpt"


def test_blind_pair_is_hidden_and_randomized():
    packets = [prepare_blind_pair(f"P{i}", "RF版本", "其他版本", seed=i) for i in range(12)]
    orders = {(p["X"], p["Y"]) for p in packets}
    assert len(orders) == 2, "随机化应能产生两种顺序，不能固定 RF 在 X"
    assert "RF版本" in reviewer_material("P0")["X"] or "RF版本" in reviewer_material("P0")["Y"]
    assert "mapping" not in reviewer_material("P0")


def test_anonymize_and_blind_review_ties():
    text = "姓名：李四 邮箱 lisi@example.com 手机 139-0000-0000"
    assert "lisi@example.com" not in anonymize(text)
    assert "139-0000-0000" not in anonymize(text)
    prepare_blind_pair("PT", "RF", "OTHER", seed=3)
    record = record_blind_review("PT", "TIE", "两者接近")
    assert record["winner"] == "tie"
    assert blind_preference_rate([record])["blind_preference_rate"] == "N/A"
    assert blind_preference_rate([record])["ties"] == 1


def test_feedback_buckets_and_consent_export():
    record_feedback(
        skill_version="0.1.0", category="EXPRESSION_PREFERENCE", severity="LOW",
        user_action="改写措辞", content="我更喜欢简洁表达，联系我 fb@example.com",
    )
    record_feedback(
        skill_version="0.1.0", category="FACTUAL_CORRECTION", severity="HIGH",
        user_action="纠正数字", consent_to_share=True,
        content="20+写成了40+，手机139-0000-0000",
    )
    records = list_feedback()
    assert {item.bucket for item in records} == {"personal_preference", "product_defect"}
    preview = preview_export()
    assert preview["exportable_count"] == 1
    assert preview["excluded_no_consent"] == 1
    assert "@" not in preview["preview"][0]["content"]
    assert "139-0000-0000" not in preview["preview"][0]["content"]
    with pytest.raises(ValueError):
        confirm_export("随便")
    path = Path(confirm_export("我确认导出"))
    assert path.is_relative_to(user_home()) and path.exists()


def test_improvement_pipeline_requires_all_gates_before_release():
    feedback = record_feedback(
        skill_version="0.1.0", category="FACTUAL_CORRECTION", severity="HIGH",
        user_action="纠正数字", content="数字错误",
    )
    badcase = create_badcase(feedback, "事实数字被夸大")
    badcase = attach_reproduction(badcase, BenchmarkCase(case_id="SYN_001", jd="j", original_resume="r"))
    assert release_gate(badcase)["passed"] is False
    badcase.fix_note = "收紧数字锚点校验"
    badcase.regression_test_path = "tests/regression/test_dummy.py"
    badcase.tests_passed = True
    gate = release_gate(badcase)
    assert gate["passed"] is True
    assert gate["decision"] == "允许人工发布评审"
    assert "def test_" in regression_test_source(badcase)
    assert save_badcase(badcase).startswith("BC_")
    case = to_benchmark_case(badcase, "JD", "原简历", {"p0": []})
    assert case.source == "synthetic" and case.case_id.startswith("SYN_BC_")

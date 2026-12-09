"""P1-2：HR Judge 能力边界。

关键不变量：
- 不调模型时 mode=HEURISTIC，输出里必须能看出来它只是 Python 规则；
- 注入模型评审函数时 mode=LLM_JUDGE，不冒充独立评审；
- 评审器异常时 mode=ERROR，无分数、不伪装通过；
- 导出侧把这些状态如实写进详情，Skill 不得改口。
"""

from __future__ import annotations

import pytest

from app.evaluation.gates import decide_quality
from app.evaluation.hr_judge import judge_resume
from app.services.exporter import run_export_checks
from app.services.resume_generator import generate_resume
from app.storage.repositories.resume_repo import ResumeRepository
from tests.unit.test_resume_generation import GoodAdapter, _seed

JD = "负责AI Agent设计与落地\n本科及以上学历"
RESUME = "独立负责20+家客户技术支持，参与ERP/MES系统集成。"


@pytest.fixture(autouse=True)
def _isolate_user_home(tmp_path, monkeypatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))


def test_default_judge_is_labelled_heuristic():
    result = judge_resume(JD, RESUME)
    assert result.mode == "HEURISTIC"
    assert "未调用任何模型" in result.mode_reason
    assert "LLM" in result.model_note


def test_injected_model_is_labelled_llm_judge():
    def fake_model(context: dict) -> dict:
        return {
            "scores": {name: 4 for name in
                       ("JD Relevance", "Evidence Coverage", "Recruiter Scanability",
                        "Clarity", "Conciseness", "ATS Readability")},
            "reasons": {},
            "findings": [],
        }

    result = judge_resume(JD, RESUME, model_callable=fake_model)
    assert result.mode == "LLM_JUDGE"
    assert "独立" in result.mode_reason


def test_judge_missing_blocks_only_when_required():
    advisory = decide_quality(None, judge_blocking=False, human_approved=True,
                              judge_error="端点 500")
    assert advisory.verdict == "PASS" and advisory.export_allowed is True
    assert any("ERROR" in reason for reason in advisory.reasons)

    required = decide_quality(None, judge_blocking=True, human_approved=True,
                              judge_error="端点 500")
    assert required.verdict == "BLOCK" and required.export_allowed is False


def test_export_details_expose_judge_mode(db):
    outcome = generate_resume(db, GoodAdapter(), "TEST", _seed(db), run_id="RUNMODE")
    _, _, details = run_export_checks(
        db, ResumeRepository(db).get(outcome.resume.resume_version_id)
    )
    assert details["hr_review"]["mode"] == "HEURISTIC"
    assert details["hr_review"]["mode_reason"]
    assert "HR 参考评分" in " ".join(details["quality_decision"]["reasons"])

"""Phase 2 acceptance: interview limits and claim-evidence map."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import FactRef
from app.domain.jd import Gap, JDRequirement
from app.generation.claim_map import build_claim_map
from app.interview.engine import (
    InterviewQuestion, InterviewSession, build_questions, next_question,
    record_answer, round_questions, session_progress,
)
from tests.unit.test_mapping import admitted


def requirements(count: int) -> list[JDRequirement]:
    return [
        JDRequirement(
            requirement_id=f"REQ_{i:03d}", requirement_text=f"负责第{i}项核心能力",
            requirement_type="core_capability", importance="high", source_text=f"负责第{i}项核心能力",
        )
        for i in range(1, count + 1)
    ]


def gaps(count: int) -> list[Gap]:
    return [
        Gap(gap_id=f"GAP_{i:03d}", requirement_id=f"REQ_{i:03d}", gap_type="responsibility",
            reason="无已准入事实支撑", priority="high")
        for i in range(1, count + 1)
    ]


def test_question_carries_why_requirement_gap_and_section():
    questions = build_questions(gaps(1), requirements(1))
    question = questions[0]
    assert "REQ_001" in question.why
    assert question.gap_id == "GAP_001"
    assert "工作经历" in question.target_section


def test_no_gap_no_question():
    assert build_questions([], requirements(1)) == []


def test_never_repeat_asked_requirement():
    questions = build_questions(gaps(2), requirements(2), already_asked={"REQ_001"})
    assert [q.requirement_id for q in questions] == ["REQ_002"]


def test_one_question_at_a_time_and_cap():
    session = InterviewSession(session_id="S1", questions=build_questions(gaps(7), requirements(7)))
    seen = []
    for _ in range(7):
        question = next_question(session)
        if question is None:
            break
        seen.append(question.question_id)
        record_answer(session, question.question_id, "我在项目中独立负责该模块交付，历时三个月。")
    assert len(seen) == 6, f"expected 2 rounds x 3 questions, got {len(seen)}"
    assert len(set(seen)) == 6
    assert next_question(session) is None


def test_answer_states_are_distinct():
    session = InterviewSession(session_id="S2", questions=build_questions(gaps(4), requirements(4)))
    qids = [q.question_id for q in session.questions[:4]]
    assert record_answer(session, qids[0], "没有相关经历").status == "denied"
    assert record_answer(session, qids[1], "不知道").status == "unknown"
    assert record_answer(session, qids[2], None).status == "skipped"
    assert record_answer(session, qids[3], "还行").status == "needs_clarification"


def test_uncompleted_question_cannot_carry_answer():
    with pytest.raises(ValueError):
        InterviewQuestion(
            question_id="Q1", requirement_id="R1", gap_id="G1", question="q",
            why="w", fact_gap="f", target_section="s", priority="high",
            status="pending", answer="编造的答案",
        )


def test_question_carries_gap_type_and_example_answer():
    """P1：每题带确定性好答案示例与 gap_type，供问题卡渲染。"""
    question = build_questions(gaps(1), requirements(1))[0]
    assert question.gap_type == "responsibility"
    assert question.example_answer and "例：" in question.example_answer


def test_legacy_question_without_new_fields_still_loads():
    """P1 兼容：旧 session JSON 无 gap_type/example_answer 字段可正常校验。"""
    legacy = InterviewQuestion.model_validate({
        "question_id": "Q1", "requirement_id": "R1", "gap_id": "G1", "question": "q",
        "why": "w", "fact_gap": "f", "target_section": "s", "priority": "high",
        "round": 1, "status": "pending", "answer": None,
    })
    assert legacy.gap_type == "technical_capability"
    assert legacy.example_answer is None


def test_session_progress_counts_states_deterministically():
    session = InterviewSession(session_id="SP1", questions=build_questions(gaps(4), requirements(4)))
    qids = [q.question_id for q in session.questions]
    record_answer(session, qids[0], "我在项目中独立负责该模块交付，历时三个月。")
    record_answer(session, qids[1], "没有相关经历")
    record_answer(session, qids[2], None)
    progress = session_progress(session)
    assert progress["current_round"] == 1 and progress["max_rounds"] == 2
    assert progress["total"] == 4
    assert progress["answered"] == 3  # answered + denied + skipped 均算已处理
    assert progress["pending"] == 1
    assert progress["status_counts"] == {"answered": 1, "denied": 1, "skipped": 1, "pending": 1}


def test_round_questions_batch_respects_round_cap():
    """A2：批量取题与逐题 next 同一轮次口径——每轮最多 3 题、两轮上限。"""
    session = InterviewSession(session_id="BQ1", questions=build_questions(gaps(7), requirements(7)))
    first = round_questions(session)
    assert len(first) == 3
    assert len(session.questions) == 7  # 批次只取 3，不吞掉其余 pending

    # 逐个推进后，批次缩容
    record_answer(session, first[0].question_id, "我在项目中独立负责该模块交付。")
    batch2 = round_questions(session)
    assert len(batch2) == 2  # 本轮还剩 2 个名额
    for q in batch2:
        record_answer(session, q.question_id, "这是我对该能力要求的具体项目经历说明。")
    # 本轮满 3 → 下一批进入第 2 轮，仍然 ≤3
    batch3 = round_questions(session)
    assert session.current_round == 2
    assert len(batch3) == 3


def test_claim_map_maps_claims_to_facts_and_flags_unsupported():
    fact = admitted("F1", "独立负责20+家客户的技术支持")
    claim = Claim(
        claim_id="C1", bullet_id="B1", subject="本人", action="负责", object="客户技术支持",
        fact_refs=[FactRef(fact_id="F1", version=1)],
    )
    broken = Claim(
        claim_id="C2", bullet_id="B1", subject="本人", action="主导", object="不存在的项目",
        fact_refs=[FactRef(fact_id="F_ABSENT", version=1)],
    )
    resume = ResumeVersion(
        resume_version_id="RV1", target_jd_id="JD1", generated_at="2026-01-01T00:00:00+00:00",
        bullets=[ResumeBullet(bullet_id="B1", text="负责客户技术支持", claims=[claim, broken])],
    )
    result = build_claim_map(resume, {("F1", 1): fact})
    assert result["claim_count"] == 2
    assert result["unsupported_claim_ids"] == ["C2"]
    assert result["claims"][0]["fact_refs"][0]["source_id"] == "SRC_1"


def test_claim_map_stays_inside_user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    from app.core.paths import ensure_user_home, user_home
    from app.generation.claim_map import write_claim_map

    ensure_user_home()
    fact = admitted("F1", "独立负责客户技术支持")
    resume = ResumeVersion(
        resume_version_id="RV2", target_jd_id="JD1", generated_at="2026-01-01T00:00:00+00:00",
        bullets=[ResumeBullet(bullet_id="B1", text="负责客户技术支持", claims=[
            Claim(claim_id="C1", bullet_id="B1", subject="本人", action="负责",
                  object="客户支持", fact_refs=[FactRef(fact_id="F1", version=1)])
        ])],
    )
    path = write_claim_map(resume, {("F1", 1): fact})
    assert path.is_relative_to(user_home())
    assert path.exists()

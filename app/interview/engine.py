"""Deterministic interview state machine.

Rules: one question at a time, at most 2 rounds × 3 questions, no repeated
requirement, no self-filled answer. Unknown / denied / skipped are distinct.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.paths import safe_user_path
from app.domain.jd import Gap, JDRequirement

QuestionStatus = Literal[
    "pending", "answered", "skipped", "unknown", "denied", "needs_clarification", "completed"
]

_TEMPLATES = {
    "responsibility": "请描述你在「{req}」中的具体职责和个人贡献（不要写团队整体成果）。",
    "technical_capability": "请说明你与「{req}」直接相关的技术/能力，以及能做到什么程度。",
    "business_scenario": "请描述「{req}」对应的真实业务场景，以及你参与的角色。",
    "project_scale": "请提供「{req}」对应的真实项目规模数据；没有数据请直接说明。",
    "business_result": "请提供「{req}」对应的真实结果数据；没有数据请直接说明。",
    "personal_contribution": "请明确「{req}」中哪些是你本人做的、哪些是他人完成的。",
}

_SECTIONS = {
    "responsibility": "工作经历 / 项目经历",
    "technical_capability": "专业技能 / 项目经历",
    "business_scenario": "项目经历",
    "project_scale": "项目经历",
    "business_result": "工作成果 / 项目经历",
    "personal_contribution": "项目经历",
}


class InterviewQuestion(BaseModel):
    question_id: str
    requirement_id: str
    gap_id: str
    question: str
    why: str
    fact_gap: str
    target_section: str
    priority: str
    round: int = Field(ge=1, le=2)
    status: QuestionStatus = "pending"
    answer: str | None = None

    @model_validator(mode="after")
    def _no_fabricated_answer(self) -> "InterviewQuestion":
        if self.status in {"pending", "skipped", "unknown", "denied", "needs_clarification"} and self.answer:
            raise ValueError("未完成的问题不得携带答案")
        return self


class InterviewSession(BaseModel):
    session_id: str
    questions: list[InterviewQuestion] = Field(default_factory=list)
    current_round: int = 1
    max_rounds: int = 2
    max_per_round: int = 3

    @property
    def asked_requirement_ids(self) -> set[str]:
        return {item.requirement_id for item in self.questions}

    @property
    def exhausted(self) -> bool:
        return not next_question(self)


def build_questions(
    gaps: list[Gap],
    requirements: list[JDRequirement],
    already_asked: set[str] | None = None,
) -> list[InterviewQuestion]:
    """Build unique, requirement-bound questions. No gap → no question."""
    asked = already_asked or set()
    by_id = {item.requirement_id: item for item in requirements}
    questions: list[InterviewQuestion] = []
    for gap in gaps:
        if gap.requirement_id in asked:
            continue
        requirement = by_id.get(gap.requirement_id)
        if requirement is None:
            continue
        template = _TEMPLATES.get(gap.gap_type, _TEMPLATES["technical_capability"])
        questions.append(InterviewQuestion(
            question_id=f"Q_{gap.gap_id}",
            requirement_id=gap.requirement_id,
            gap_id=gap.gap_id,
            question=template.format(req=requirement.requirement_text),
            why=(
                f"对应 JD 要求 {gap.requirement_id}（{requirement.importance}）："
                f"{requirement.requirement_text}；事实缺口：{gap.reason}"
            ),
            fact_gap=gap.reason,
            target_section=_SECTIONS.get(gap.gap_type, "工作经历"),
            priority=gap.priority,
            round=1,
        ))
    return questions


def next_question(session: InterviewSession) -> InterviewQuestion | None:
    """Return exactly one pending question within the 2-round / 3-per-round cap."""
    pending = [q for q in session.questions if q.status == "pending"]
    if not pending:
        return None
    in_round = [q for q in pending if q.round == session.current_round]
    answered_in_round = sum(
        1 for q in session.questions
        if q.round == session.current_round and q.status != "pending"
    )
    if (not in_round or answered_in_round >= session.max_per_round) \
            and session.current_round < session.max_rounds:
        next_round = session.current_round + 1
        promoted = 0
        for question in pending:
            if promoted >= session.max_per_round:
                break
            question.round = next_round
            promoted += 1
        session.current_round = next_round
        in_round = [q for q in pending if q.round == next_round]
    if not in_round:
        return None
    return sorted(in_round, key=lambda q: (0 if q.priority == "high" else 1, q.question_id))[0]


def record_answer(session: InterviewSession, question_id: str, answer: str | None) -> InterviewQuestion:
    """Classify the answer without inventing content."""
    for question in session.questions:
        if question.question_id != question_id:
            continue
        text = (answer or "").strip()
        if not text:
            question.status = "skipped"
            return question
        denied = any(token in text for token in ("没有相关经历", "没做过", "不具备", "没有这项"))
        unknown = any(token in text for token in ("不知道", "不清楚", "记不清", "暂不回答", "跳过"))
        vague = len(text) < 6 and not denied and not unknown
        if denied:
            question.status = "denied"
            question.answer = text
        elif unknown:
            question.status = "unknown"
            question.answer = text
        elif vague:
            question.status = "needs_clarification"
            question.answer = text
        else:
            question.status = "answered"
            question.answer = text
        return question
    raise ValueError(f"问题不存在: {question_id}")


def save_session(session: InterviewSession) -> str:
    path = safe_user_path(f"interviews/{session.session_id}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(session.model_dump_json(indent=2), encoding="utf-8")
    return session.session_id


def load_session(session_id: str) -> InterviewSession:
    path = safe_user_path(f"interviews/{session_id}.json")
    return InterviewSession.model_validate(json.loads(path.read_text(encoding="utf-8")))

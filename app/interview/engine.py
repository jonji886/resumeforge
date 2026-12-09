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

# 好答案示例（P1）：正向示范比负向约束好理解；示例只给"格式骨架"
# （含数字/日期/本人动作的槽位提示），不给内容暗示，不违反防诱导（F3.3.6）。
# 引擎只输出文本，是否渲染由 Skill 层决定。
_EXAMPLES = {
    "responsibility": "例：在 X 项目中我负责需求评审与方案设计，产出 12 页方案文档，2026-03 通过客户验收。（本人动作 + 数字 + 日期）",
    "technical_capability": "例：我用 Dify 搭建 RAG 知识库问答，完成文档切分与召回调优，问答准确率从 61% 提升到 84%。（工具 + 做了什么 + 量化程度）",
    "business_scenario": "例：某零售客户客服场景，会话自动生成回复草稿，我参与 PoC 搭建，2026-09 通过验收。（客户/行业 + 场景 + 角色 + 阶段）",
    "project_scale": "例：系统日均订单 3 万单，覆盖 6 个站点，团队 8 人，我负责其中 2 个模块。（规模数字 + 时间范围；没有数据直接说明）",
    "business_result": "例：上线后人工处理量下降 35%，月节省工时 120 小时，2026-06 起持续。（结果数字 + 时间锚点；没有数据直接说明）",
    "personal_contribution": "例：方案设计、PoC 搭建、客户演示是我本人完成；部署与运维由交付团队负责。（我做的 / 他人做的分开写）",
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
    # P1/P2 展示元数据：默认值保证旧 session JSON 与既有构造兼容。
    gap_type: str = "technical_capability"
    example_answer: str | None = None

    @model_validator(mode="after")
    def _no_fabricated_answer(self) -> "InterviewQuestion":
        # 防代填：未处理（pending）与空跳过（skipped）不得携带答案。
        # denied/unknown/needs_clarification 保留的是**用户原话**（record_answer 写入），
        # 属已处理终态/半终态，允许带答案——落盘-重载回验必须通过（interview 会话持久化）。
        if self.status in {"pending", "skipped"} and self.answer:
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
            gap_type=gap.gap_type,
            example_answer=_EXAMPLES.get(gap.gap_type),
        ))
    return questions


def session_progress(session: InterviewSession) -> dict:
    """确定性进度（P1）：当前轮次、上限与逐状态计数，供界面渲染进度条。"""
    counts: dict[str, int] = {}
    for question in session.questions:
        counts[question.status] = counts.get(question.status, 0) + 1
    answered = sum(
        counts.get(status, 0)
        for status in ("answered", "skipped", "unknown", "denied", "needs_clarification", "completed")
    )
    return {
        "current_round": session.current_round,
        "max_rounds": session.max_rounds,
        "max_per_round": session.max_per_round,
        "total": len(session.questions),
        "answered": answered,
        "pending": counts.get("pending", 0),
        "status_counts": counts,
    }


def next_question(session: InterviewSession) -> InterviewQuestion | None:
    """Return exactly one pending question within the 2-round / 3-per-round cap."""
    batch = round_questions(session)
    return batch[0] if batch else None


def round_questions(session: InterviewSession) -> list[InterviewQuestion]:
    """本轮可渲染的问题批次（≤ max_per_round - 本轮已处理数），轮次推进与
    next_question 同一规则；批量采集（一次性渲染全部卡）与逐题采集共用此口径，
    一题一答的质量规则（轮次上限、去重）由本函数与 record_answer 强制，
    与渲染形态无关。"""
    pending = [q for q in session.questions if q.status == "pending"]
    if not pending:
        return []
    in_round = [q for q in pending if q.round == session.current_round]
    handled_in_round = sum(
        1 for q in session.questions
        if q.round == session.current_round and q.status != "pending"
    )
    if (not in_round or handled_in_round >= session.max_per_round) \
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
        handled_in_round = 0
    room = max(session.max_per_round - handled_in_round, 0)
    ordered = sorted(in_round, key=lambda q: (0 if q.priority == "high" else 1, q.question_id))
    return ordered[:room]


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

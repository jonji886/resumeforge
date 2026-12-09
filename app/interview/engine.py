"""Deterministic interview state machine.

Rules: one question at a time, at most 2 rounds × 3 questions, no repeated
requirement, no self-filled answer. Unknown / denied / skipped are distinct.

产品原则（C 组，2026-12-09）：**每个问题都必须"能简单回答"**——引擎为每题
给出确定性选项（chips，可多选）+ 自定义输入；引擎给不出有效问题的（JD 标题
行污染产生的 REQ）直接不生成。选项是用户自评刻度（了解/熟悉/精通、独立/
主导/参与），不是内容暗示，不违反防诱导（F3.3.6）。
"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.paths import safe_user_path
from app.domain.jd import Gap, JDRequirement
from app.services.jd_analyzer import is_heading_line

QuestionStatus = Literal[
    "pending", "answered", "skipped", "unknown", "denied", "needs_clarification", "completed"
]

_TEMPLATES = {
    "responsibility": "请描述你在「{req}」中的具体职责和个人贡献（不要写团队整体成果）。",
    "technical_capability": "关于「{req}」：你有哪类实际经验？掌握到什么程度？（可多选，也可自己写）",
    "business_scenario": "请描述「{req}」对应的真实业务场景，以及你参与的角色。",
    "project_scale": "请提供「{req}」对应的真实项目规模数据；没有数据请直接说明。",
    "business_result": "请提供「{req}」对应的真实结果数据；没有数据请直接说明。",
    "personal_contribution": "请明确「{req}」中哪些是你本人做的、哪些是他人完成的。",
    # C 组：学历/年限类硬条件不再问"与「本科」相关的技术/能力"（用户一脸懵），
    # 改为可直接点选的自评问题。
    "education": "你的最高学历与专业是否满足「{req}」？",
    "experience": "「{req}」要求的工作年限，你的实际情况是？",
}

_SECTIONS = {
    "responsibility": "工作经历 / 项目经历",
    "technical_capability": "专业技能 / 项目经历",
    "business_scenario": "项目经历",
    "project_scale": "项目经历",
    "business_result": "工作成果 / 项目经历",
    "personal_contribution": "项目经历",
    "education": "教育背景",
    "experience": "工作经历",
}

_TECH_STOPWORDS = frozenset((
    "经验", "能力", "技术", "基础", "扎实", "熟练", "熟悉", "掌握", "了解",
    "具备", "要求", "相关", "至少", "一门", "核心", "主流", "平台", "工具",
    "项目", "实际", "完整", "独立", "快速", "能够", "良好", "优秀", "较强",
    "年以上", "及以上", "工作", "开发", "落地", "编程", "语言", "思维",
))

# 引擎给不出具体选项时的通用自评刻度——"能简单回答"是硬原则：
# 任何问题都必须有可点的东西，自定义输入永远保留。
_GENERIC_OPTIONS = ["有直接经验（在下面补充细节）", "部分参与", "没有相关经验"]


def build_options(requirement_text: str, gap_type: str) -> list[str]:
    """每题的确定性快捷选项（"能简单回答"原则的核心数据）。

    - education / experience：固定刻度选项（事实性自评，非内容暗示）。
    - technical_capability：只从**枚举结构**抽技术名——英文 token（按 /
      拆分）与顿号/斜杠分隔的短段；散文式描述（"扎实的编程基础"）不硬抽，
      否则产出"熟练掌握"这类垃圾选项。抽不到 → 通用自评刻度。
    - 其他类型（含 responsibility 等叙述型）：同样回落通用自评刻度——
      "任何问题都要有可点的东西"是硬原则，自定义输入永远保留作补充。
    选项来自 JD 原文与固定刻度，不含对用户经历的推测，符合防诱导（F3.3.6）。
    """
    if gap_type == "education":
        return ["满足（列出学历/专业）", "不满足", "在读/应届"]
    if gap_type == "experience":
        return ["满足，约 3 年", "满足，约 5 年", "满足，5 年以上", "不足"]
    tech: list[str] = []
    for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{1,}", requirement_text):
        for piece in token.split("/"):
            if piece and piece not in tech:
                tech.append(piece)
    for segment in re.split(r"[、/]", requirement_text):
        segment = segment.strip()
        if 2 <= len(segment) <= 6 and re.fullmatch(r"[\u4e00-\u9fff]+", segment) \
                and segment not in _TECH_STOPWORDS \
                and not any(stop in segment for stop in _TECH_STOPWORDS):
            if segment not in tech:
                tech.append(segment)
    # 只抽出 1 个孤 token（如仅 "ROI"）对用户没有信息量，等同抽不到 → 通用刻度。
    return tech[:8] if len(tech) >= 2 else list(_GENERIC_OPTIONS)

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
    "education": "例：本科，信息管理与信息系统，2015 年毕业。（学历 + 专业 + 年份）",
    "experience": "例：2017 至今约 9 年，其中 ToB 交付方向近 5 年。（起止年份 + 方向年限）",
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
    # C 组：确定性快捷选项（"能简单回答"原则）。默认空 = 只走自定义输入，
    # 旧 session JSON 无此字段照常加载。
    options: list[str] = Field(default_factory=list)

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
    """Build unique, requirement-bound questions. No gap → no question.

    C 组二次过滤：旧 JD 入库时未经新标题行过滤（analyze-jd 幂等不重析），
    追问生成端用同一个 is_heading_line 兜住，垃圾 REQ 不出题（产品原则：
    引擎给不出有效问题的，直接消灭，而不是让用户对着「必备资格」发懵）。
    """
    asked = already_asked or set()
    by_id = {item.requirement_id: item for item in requirements}
    questions: list[InterviewQuestion] = []
    for gap in gaps:
        if gap.requirement_id in asked:
            continue
        requirement = by_id.get(gap.requirement_id)
        if requirement is None:
            continue
        if is_heading_line(requirement.requirement_text):
            continue
        template = _TEMPLATES.get(gap.gap_type, _TEMPLATES["technical_capability"])
        questions.append(InterviewQuestion(
            question_id=f"Q_{gap.gap_id}",
            requirement_id=gap.requirement_id,
            gap_id=gap.gap_id,
            question=template.format(req=_short(requirement.requirement_text)),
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
            options=build_options(requirement.requirement_text, gap.gap_type),
        ))
    return questions


def _short(text: str, limit: int = 40) -> str:
    """题干用短形式：超长 JD 要求截断，全文保留在 why 折叠里。"""
    return text if len(text) <= limit else text[:limit - 1] + "…"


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
        denied = any(token in text for token in ("没有相关经历", "没做过", "不具备", "没有这项", "不满足", "不足"))
        unknown = any(token in text for token in ("不知道", "不清楚", "记不清", "暂不回答", "跳过"))
        # 选项文本（"满足"/"约 5 年"/技术 token）是合法短答案，不得当
        # "过于模糊"重问——模糊判定只针对既非选项、又无信息量的敷衍回答。
        option_tokens = set(question.options) | {"满足", "在读", "应届"}
        is_option = text in option_tokens or any(token in text for token in question.options)
        vague = len(text) < 6 and not denied and not unknown and not is_option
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

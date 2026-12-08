"""事实模型与状态机规则（C2'/C3/C4/C5）。

四个概念在数据结构上互不推导：status 是准入状态，source.type 是信息来源，
evidence_refs 是客观证据，confidence 只是人工排序参考。

C2 修订（用户 2026-12-05 拍板，零人工确认流程）：准入依据从"用户确认"扩展为
"用户确认 或 确定性锚点机检（extract_gate）"。机检通过 → auto_admitted
（confirmation.method="machine"，可追溯）；机检不过 → pending，不进正式简历。
人工路径（individual/batch confirm、reject、update）全部保留。
禁止用 confidence 或任何概率信号驱动准入（守卫测试约束）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.errors import FactNotConfirmedError

FactStatus = Literal["extracted", "pending", "confirmed", "batch_confirmed",
                     "auto_admitted", "inferred", "rejected"]
SourceType = Literal[
    "resume_source", "user_confirmation", "project_document", "system_log", "external_reference"
]
FactCategory = Literal[
    "work_experience", "project_experience", "technical_skill",
    "business_result", "metric", "responsibility", "problem_solving",
]
ResponsibilityLevel = Literal["independent", "lead", "responsible", "participate", "assist"]

ADMISSIBLE_STATUSES = frozenset({"confirmed", "batch_confirmed", "auto_admitted"})
TERMINAL_STATUSES = frozenset({"inferred", "rejected"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "extracted": frozenset({"pending", "confirmed", "batch_confirmed", "auto_admitted", "rejected"}),
    "pending": frozenset({"confirmed", "rejected"}),
    "confirmed": frozenset({"rejected"}),
    "batch_confirmed": frozenset({"rejected"}),
    "auto_admitted": frozenset({"rejected"}),
    "inferred": frozenset({"rejected"}),
    "rejected": frozenset(),
}


class FactSource(BaseModel):
    type: SourceType
    source_id: str
    source_text: str
    source_span: str | None = None


class Confirmation(BaseModel):
    method: Literal["individual", "batch", "machine"] | None = None
    confirmed_at: str | None = None
    confirmed_content_version: int | None = None


class Fact(BaseModel):
    fact_id: str
    version: int = Field(default=1, gt=0)
    supersedes: int | None = None
    content: str
    category: FactCategory
    status: FactStatus
    source: FactSource
    evidence_refs: list[str] = Field(default_factory=list)
    confidence: float | None = None
    confirmation: Confirmation = Field(default_factory=Confirmation)
    created_at: str
    updated_at: str

    @model_validator(mode="after")
    def _confirmation_matches_status(self) -> "Fact":
        """准入状态必须有与方法匹配的完整记录；刚提取/推断的事实不得带记录。

        method=machine 仅允许 auto_admitted（由 extract_gate 确定性机检授予）；
        individual/batch 仅允许对应的人工确认状态。
        """
        if self.status in ADMISSIBLE_STATUSES:
            expected = {"auto_admitted": "machine", "confirmed": "individual",
                        "batch_confirmed": "batch"}[self.status]
            if self.confirmation.method != expected:
                raise ValueError(f"{self.status} 的 confirmation.method 必须为 {expected}")
            if not self.confirmation.confirmed_at:
                raise ValueError(f"{self.status} 必须有 confirmed_at")
            if self.confirmation.confirmed_content_version != self.version:
                raise ValueError("确认记录必须绑定到当前内容版本")
        if self.status in {"extracted", "pending", "inferred"} and self.confirmation.method is not None:
            raise ValueError(f"{self.status} 事实不得带有确认记录")
        return self

    @property
    def admissible(self) -> bool:
        return self.status in ADMISSIBLE_STATUSES


class FactRef(BaseModel):
    fact_id: str
    version: int = Field(gt=0)


def can_transition(current: FactStatus, target: FactStatus) -> bool:
    if current == target:
        return True
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def assert_admissible(fact: Fact) -> None:
    """导出与生成前的确定性拦截点：未确认事实一律抛错（C2）。"""
    if not fact.admissible:
        raise FactNotConfirmedError(fact.fact_id, fact.version)

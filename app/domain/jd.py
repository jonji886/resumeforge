"""JD 结构化解析与缺口/追问模型（F1.2、F3.4）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RequirementType = Literal["hard_condition", "core_capability", "responsibility", "bonus"]
Importance = Literal["high", "medium", "low"]
HardConditionStatus = Literal[
    "confirmed_match", "confirmed_mismatch", "uncertain",
    "insufficient_information", "user_preference",
]
GapType = Literal[
    "responsibility", "technical_capability", "business_scenario",
    "project_scale", "business_result", "personal_contribution",
    "education", "experience",
]
QuestionStatus = Literal["pending", "answered", "skipped", "unknown", "needs_clarification", "completed"]


class JDRequirement(BaseModel):
    requirement_id: str
    requirement_text: str
    requirement_type: RequirementType
    importance: Importance
    evidence_expectation: list[str] = Field(default_factory=list)
    source_text: str
    hard_condition_status: HardConditionStatus = "insufficient_information"


class JDSource(BaseModel):
    jd_id: str
    raw_text: str
    source_path: str | None = None
    requirements: list[JDRequirement] = Field(default_factory=list)


class Gap(BaseModel):
    gap_id: str
    requirement_id: str
    gap_type: GapType
    reason: str
    priority: Importance


class Question(BaseModel):
    question_id: str
    requirement_id: str
    question: str
    reason: str
    expected_evidence: list[str] = Field(default_factory=list)
    priority: Importance
    status: QuestionStatus = "pending"
    followup_count: int = 0

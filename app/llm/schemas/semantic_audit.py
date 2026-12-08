"""Reviewer 语义审计的结构化输出 Schema（F7.3 / F8）。

输出必须结构化并经 Pydantic 校验，不接受自由文本作为审计结论（F9.1）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RiskType = Literal[
    "responsibility_exaggeration",   # 职责夸大
    "outcome_exaggeration",          # 成果虚构/夸大
    "semantic_distortion",           # 语义改变原意
    "fact_miscombination",           # 多事实组合后含义失真
    "inferred_as_fact",              # 推断写成事实
    "technical_depth_claim",         # 技术深度存疑
    "jd_mismatch_emphasis",          # 强调点与 JD 核心要求错配
]


class SemanticFinding(BaseModel):
    claim_id: str
    risk_type: RiskType
    severity: Literal["critical", "high", "medium", "low"]
    reason: str
    interviewer_question: str = ""
    evidence_available: bool = True
    suggested_revision: str = ""


class SemanticAuditResult(BaseModel):
    findings: list[SemanticFinding] = Field(default_factory=list)
    # 反谄媚约束的结构化出口：若 Reviewer 没有发现问题也必须给出检查过什么
    checked_dimensions: list[str] = Field(default_factory=list)

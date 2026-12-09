"""Claim 核验的结构化输出 Schema（V4 Phase 3）。

与 semantic_audit 的区别：语义审计按风险维度报 finding，核验按**每条 Claim**
给一个可判定的结论（SUPPORTED / PARTIALLY_SUPPORTED / UNSUPPORTED /
CONTRADICTED），因此导出可以据此硬阻断，而不是只给风险分。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Verdict = Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "UNSUPPORTED", "CONTRADICTED"]


class ClaimVerdictItem(BaseModel):
    claim_id: str
    verdict: Verdict
    evidence: str = ""
    reason: str


class ClaimVerdictList(BaseModel):
    """只接受逐条数组；单条总分无法定位到 Claim，直接拒收。"""

    items: list[ClaimVerdictItem] = Field(default_factory=list)

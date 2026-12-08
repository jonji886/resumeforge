"""工作流状态：只记录"下一步做什么、做到哪、失败几次"，不承载业务规则。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

RunStatus = Literal["pending", "running", "succeeded", "failed", "paused", "cancelled"]


class WorkflowState(BaseModel):
    project_id: str
    run_id: str
    current_step: str
    status: RunStatus = "pending"
    input_refs: list[str] = Field(default_factory=list)
    output_refs: list[str] = Field(default_factory=list)
    retry_count: int = 0
    error: dict[str, Any] | None = None
    checkpoint: dict[str, Any] = Field(default_factory=dict)


class WorkflowStepRecord(BaseModel):
    run_id: str
    step_id: str
    status: RunStatus
    retry_count: int = 0
    idempotency_key: str
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    error_type: str | None = None
    created_at: str
    updated_at: str

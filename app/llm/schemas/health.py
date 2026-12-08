"""连通性自检用的最小 Schema：只验证端点、密钥、模型名与 strict 输出链路。"""

from __future__ import annotations

from pydantic import BaseModel


class HealthPing(BaseModel):
    ok: bool
    note: str

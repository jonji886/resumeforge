"""岗位定制简历生成的结构化输出 Schema（F5.4）。

注意：LLM 只输出 fact_id，**不输出 version**——版本绑定由引擎完成（取事实
当前版本）。让模型引用版本会把 C3 的责任错误地交给概率组件。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.facts import ResponsibilityLevel


class GeneratedClaim(BaseModel):
    claim_id: str
    subject: str
    action: str
    object: str
    scope: str = ""
    responsibility_level: str = ""
    conditions: list[str] = Field(default_factory=list)
    fact_ids: list[str] = Field(default_factory=list)


class GeneratedBullet(BaseModel):
    bullet_id: str
    text: str
    claims: list[GeneratedClaim] = Field(default_factory=list)


class GenerationResult(BaseModel):
    bullets: list[GeneratedBullet] = Field(default_factory=list)


VALID_LEVELS: frozenset[str] = frozenset(
    {"independent", "lead", "responsible", "participate", "assist"}
)


def coerce_level(raw: str) -> ResponsibilityLevel | None:
    """空串/非法值一律 None（不猜测），由审计层判断是否缺失职责声明。"""
    return raw if raw in VALID_LEVELS else None  # type: ignore[return-value]

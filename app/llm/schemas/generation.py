"""岗位定制简历生成的结构化输出 Schema（F5.4，B 组精简版）。

注意：LLM 只输出 fact_id，**不输出 version**——版本绑定由引擎完成（取事实
当前版本）。让模型引用版本会把 C3 的责任错误地交给概率组件。

B 组改动：模型不再输出 Claim 原子化拆解（曾是生成阶段最贵的输出 token）。
每条 Bullet 只需 `text` + bullet 级 `fact_ids`；Claim 由引擎在绑定阶段用
app/core/claim_derive.py 从 bullet 文本确定性推导。理由：拆解不进交付物
（render_markdown 只用 text），且 LLM 拆解本身可能失真、还要花一轮审计
去核对拆解——确定性推导后该失真前提不存在，claim↔fact 审计语义不变。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class GeneratedBullet(BaseModel):
    bullet_id: str
    text: str
    fact_ids: list[str] = Field(default_factory=list)


class GenerationResult(BaseModel):
    bullets: list[GeneratedBullet] = Field(default_factory=list)

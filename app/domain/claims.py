"""Claim 原子化模型（F5.4）。

Claim 必须保留来源原文与 source_span，且必须引用 fact_id + version 二元组（C3）。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.facts import FactRef, ResponsibilityLevel


class Claim(BaseModel):
    claim_id: str
    bullet_id: str
    subject: str
    action: str
    object: str
    scope: str | None = None
    responsibility_level: ResponsibilityLevel | None = None
    conditions: list[str] = Field(default_factory=list)
    fact_refs: list[FactRef] = Field(min_length=1)
    source_text: str = ""
    source_span: str | None = None


class ResumeBullet(BaseModel):
    bullet_id: str
    text: str
    claims: list[Claim] = Field(default_factory=list)


class ResumeVersion(BaseModel):
    resume_version_id: str
    target_jd_id: str
    used_fact_versions: list[FactRef] = Field(default_factory=list)
    generated_at: str
    audit_status: str = "pending"
    bullets: list[ResumeBullet] = Field(default_factory=list)

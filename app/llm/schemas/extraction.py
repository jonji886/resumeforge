"""事实提取的结构化输出 Schema（P0）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.facts import FactCategory


class ExtractedFact(BaseModel):
    fact_id: str
    content: str
    category: FactCategory
    source_text: str
    source_span: str | None = None
    confidence: float | None = None


class ExtractionResult(BaseModel):
    facts: list[ExtractedFact] = Field(default_factory=list)

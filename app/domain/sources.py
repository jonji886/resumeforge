"""原始材料模型：原文原样保留，章节携带字符范围用于 source_span 定位。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SourceSection(BaseModel):
    title: str
    text: str
    start: int
    end: int


class ResumeSource(BaseModel):
    source_id: str
    file_name: str
    file_type: Literal["md", "txt"]
    raw_text: str
    sections: list[SourceSection] = Field(default_factory=list)

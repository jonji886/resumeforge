"""简历解析（P0 仅 Markdown / TXT）。

未知格式必须显式报错，禁止静默截断或丢弃内容（F1.1）。
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.errors import UnsupportedFormatError
from app.domain.sources import ResumeSource, SourceSection

SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt"}
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")


def parse_resume_file(path: Path, source_id: str) -> ResumeSource:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise UnsupportedFormatError(suffix)
    raw_text = path.read_text(encoding="utf-8")
    return build_resume_source(source_id, path.name, "md" if suffix in {".md", ".markdown"} else "txt", raw_text)


def build_resume_source(source_id: str, file_name: str, file_type: str, raw_text: str) -> ResumeSource:
    return ResumeSource(
        source_id=source_id,
        file_name=file_name,
        file_type=file_type,  # type: ignore[arg-type]
        raw_text=raw_text,
        sections=extract_sections(raw_text),
    )


def extract_sections(raw_text: str) -> list[SourceSection]:
    """按 Markdown 标题或空行分段，start/end 是字符偏移，供 source_span 回定位。"""
    matches = list(_HEADING_RE.finditer(raw_text))
    if matches:
        sections: list[SourceSection] = []
        if matches[0].start() > 0:
            sections.append(
                SourceSection(
                    title="前言", text=raw_text[: matches[0].start()],
                    start=0, end=matches[0].start(),
                )
            )
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(raw_text)
            sections.append(
                SourceSection(
                    title=match.group(2).strip(), text=raw_text[match.start():end],
                    start=match.start(), end=end,
                )
            )
        return sections

    # 无标题结构（纯 txt / 无空行 md）：按行聚合成 ~600 字的块，保证提取阶段
    # 能分段并行。旧实现的 (?:[^\n]+\n?)+ 会把连续行合并成单块，纯文本简历
    # 实测退化为单段串行（75s 未提速），故重写。
    sections: list[SourceSection] = []
    cursor = 0
    chunk_start: int | None = None
    for line in re.finditer(r"[^\n]*\n?", raw_text):
        text = line.group(0)
        if not text.strip():
            cursor += len(text)
            continue
        if chunk_start is None:
            chunk_start = cursor
        cursor += len(text)
        if cursor - chunk_start >= 600:
            sections.append(SourceSection(
                title=f"段落{len(sections) + 1}",
                text=raw_text[chunk_start:cursor], start=chunk_start, end=cursor))
            chunk_start = None
    if chunk_start is not None:
        sections.append(SourceSection(
            title=f"段落{len(sections) + 1}",
            text=raw_text[chunk_start:cursor], start=chunk_start, end=cursor))
    return sections

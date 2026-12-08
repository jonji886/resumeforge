"""Optional document extraction. Missing dependencies fail loudly, never pretend.

Images are intentionally not OCR'd here: use WorkBuddy's native vision ability in
the Agent conversation and pass the extracted text via --text.
"""

from __future__ import annotations

from pathlib import Path

from app.core.errors import UnsupportedFormatError
from app.services.resume_parser import SUPPORTED_SUFFIXES

TEXT_SUFFIXES = SUPPORTED_SUFFIXES
DOCX_SUFFIXES = {".docx"}
PDF_SUFFIXES = {".pdf"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
DOCUMENT_SUFFIXES = TEXT_SUFFIXES | DOCX_SUFFIXES | PDF_SUFFIXES | IMAGE_SUFFIXES

IMAGE_MESSAGE = (
    "图片解析需使用 WorkBuddy 原生视觉能力：请先由 Agent 读取图片内容，"
    "再通过 --text 提供文本；引擎不会假装已解析图片"
)


def parse_document_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix in DOCX_SUFFIXES:
        try:
            from docx import Document
        except ImportError as error:
            raise UnsupportedFormatError(
                "DOCX 解析依赖 python-docx 未安装，请安装依赖或转为 Markdown/TXT"
            ) from error
        document = Document(str(path))
        lines = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                lines.append(" | ".join(cell.text for cell in row.cells))
        return "\n".join(line for line in lines if line.strip())
    if suffix in PDF_SUFFIXES:
        try:
            from pypdf import PdfReader
        except ImportError as error:
            raise UnsupportedFormatError(
                "PDF 解析依赖 pypdf 未安装，请安装依赖或转为 Markdown/TXT"
            ) from error
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if suffix in IMAGE_SUFFIXES:
        raise UnsupportedFormatError(IMAGE_MESSAGE)
    raise UnsupportedFormatError(suffix or "(无扩展名)")

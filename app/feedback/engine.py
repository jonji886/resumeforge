"""Feedback classification and explicit-consent export.

Personal expression preferences and product defects are stored under separate
classifications. Nothing is uploaded by default; export is a two-step preview →
explicit confirmation flow, and redaction is best-effort, never guaranteed.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.logging import utc_now
from app.core.paths import safe_user_path

Category = Literal[
    "FACTUAL_CORRECTION", "MISSING_EXPERIENCE", "JD_MISMATCH",
    "EXPRESSION_PREFERENCE", "WORKFLOW_FRICTION", "JUDGE_FALSE_POSITIVE",
]
PREFERENCE_CATEGORIES = frozenset({"EXPRESSION_PREFERENCE"})

_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+")
_PHONE = re.compile(r"1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}")
_ID = re.compile(r"\b\d{17}[\dXx]\b")


class FeedbackRecord(BaseModel):
    feedback_id: str
    skill_version: str
    category: Category
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    target_claim_id: str | None = None
    user_action: str
    evidence_verified: bool = False
    consent_to_share: bool = False
    status: Literal["open", "triaged", "resolved"] = "open"
    created_at: str = Field(default_factory=utc_now)
    content: str = ""

    @property
    def bucket(self) -> str:
        return "personal_preference" if self.category in PREFERENCE_CATEGORIES else "product_defect"


def record_feedback(**kwargs: Any) -> FeedbackRecord:
    payload = dict(kwargs)
    payload.setdefault("feedback_id", f"FB_{uuid.uuid4().hex[:12]}")
    record = FeedbackRecord.model_validate(payload)
    path = safe_user_path("feedback/feedback.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(record.model_dump_json() + "\n")
    return record


def list_feedback() -> list[FeedbackRecord]:
    path = safe_user_path("feedback/feedback.jsonl")
    if not path.exists():
        return []
    return [FeedbackRecord.model_validate(json.loads(line))
            for line in path.read_text(encoding="utf-8").splitlines() if line]


def redact(text: str) -> str:
    result = _EMAIL.sub("[EMAIL]", text)
    result = _PHONE.sub("[PHONE]", result)
    return _ID.sub("[ID]", result)


def preview_export() -> dict[str, Any]:
    """Show exactly what would be exported. No file is written here."""
    shared = [item for item in list_feedback() if item.consent_to_share]
    preview = [{
        "feedback_id": item.feedback_id,
        "category": item.category,
        "bucket": item.bucket,
        "severity": item.severity,
        "content": redact(item.content),
    } for item in shared]
    return {
        "exportable_count": len(preview),
        "excluded_no_consent": len(list_feedback()) - len(preview),
        "preview": preview,
        "disclosure": [
            "可能仍包含项目名、公司名、岗位描述片段或业务数字",
            "脱敏为最佳努力，不保证完全匿名",
            "仅在用户明确确认后写入本地导出文件，不会自动上传",
        ],
    }


def confirm_export(statement: str) -> str:
    if "确认" not in (statement or "") and "approve" not in (statement or "").lower():
        raise ValueError("导出必须得到明确确认")
    preview = preview_export()
    path = safe_user_path("feedback/feedback_export.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(preview, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)

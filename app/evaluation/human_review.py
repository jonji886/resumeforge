"""Mandatory human review package and explicit approval record."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from app.core.logging import utc_now
from app.core.paths import safe_user_path

_APPROVAL_WORDS = ("确认", "同意", "approve", "approved")


class HumanReviewPackage(BaseModel):
    task_id: str
    original_resume: str
    generated_resume: str
    diff: str
    fact_audit: dict[str, Any]
    claim_verification: dict[str, Any]
    hr_review: dict[str, Any]
    unresolved_issues: list[str]
    instructions: str = "逐项核对原文、改动、审计与未解决问题；只有明确回复确认才允许导出。"


def build_review_package(
    task_id: str,
    original_resume: str,
    generated_resume: str,
    diff: str,
    fact_audit: dict[str, Any],
    claim_verification: dict[str, Any],
    hr_review: dict[str, Any],
    unresolved_issues: list[str],
) -> HumanReviewPackage:
    return HumanReviewPackage(
        task_id=task_id, original_resume=original_resume, generated_resume=generated_resume,
        diff=diff, fact_audit=fact_audit, claim_verification=claim_verification,
        hr_review=hr_review, unresolved_issues=unresolved_issues,
    )


def record_approval(task_id: str, statement: str) -> dict:
    """Only an explicit affirmation counts. Silence is never approval."""
    text = (statement or "").strip()
    if not any(word in text.lower() for word in _APPROVAL_WORDS):
        raise ValueError("必须明确回复确认/同意/approve 才能记录人工审核通过")
    payload = {
        "task_id": task_id,
        "approved": True,
        "statement": text,
        "approved_at": utc_now(),
    }
    path = safe_user_path(f"outputs/{task_id}.approval.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def has_approval(task_id: str) -> bool:
    path = safe_user_path(f"outputs/{task_id}.approval.json")
    if not path.exists():
        return False
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("approved"))
    except (ValueError, OSError):
        return False

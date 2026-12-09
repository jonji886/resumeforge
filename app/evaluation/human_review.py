"""Mandatory human review package and explicit approval record.

审批不是"项目级布尔开关"：记录与**简历内容指纹**绑定（P0-1）。同样的
resume_version_id 若内容发生变化（重新生成、手工改库、修复后覆盖），旧审批
自动失效，必须重新核对并重新确认。
"""

from __future__ import annotations

import hashlib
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


def content_fingerprint(resume_version_id: str, generated_resume: str,
                        diff: str = "", extras: dict[str, Any] | None = None) -> str:
    """审批绑定用的内容指纹：版本 id + 生成文本 + diff（+ 可选审计口径）。"""
    hasher = hashlib.sha256()
    hasher.update(resume_version_id.encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update(generated_resume.encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update(diff.encode("utf-8"))
    if extras:
        hasher.update(b"\x00")
        hasher.update(json.dumps(extras, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return hasher.hexdigest()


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


def record_approval(task_id: str, statement: str, content_sha256: str | None = None) -> dict:
    """Only an explicit affirmation counts. Silence is never approval."""
    text = (statement or "").strip()
    if not any(word in text.lower() for word in _APPROVAL_WORDS):
        raise ValueError("必须明确回复确认/同意/approve 才能记录人工审核通过")
    payload = {
        "task_id": task_id,
        "approved": True,
        "statement": text,
        "approved_at": utc_now(),
        "content_sha256": content_sha256,
    }
    path = safe_user_path(f"outputs/{task_id}.approval.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def approval_record(task_id: str) -> dict | None:
    path = safe_user_path(f"outputs/{task_id}.approval.json")
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return payload if isinstance(payload, dict) else None


def approval_state(task_id: str, content_sha256: str | None = None) -> dict:
    """审批记录是否仍然适用（内容指纹不匹配 = 已失效）。

    content_sha256 为 None 时只校验存在性（兼容旧记录），并如实标注
    "未绑定内容指纹"。调用方（导出）必须传指纹，不得依赖存在性判断。
    """
    payload = approval_record(task_id)
    if payload is None or not payload.get("approved"):
        return {"approved": False, "reason": "缺少人工审批记录"}
    recorded = payload.get("content_sha256")
    if content_sha256 is None:
        return {
            "approved": True,
            "record": payload,
            "fingerprint_checked": False,
            "reason": "沿用该版本既有审批记录（未校验内容指纹）",
        }
    if not recorded:
        return {
            "approved": True,
            "record": payload,
            "fingerprint_checked": False,
            "reason": "沿用旧版审批记录（该记录未绑定内容指纹，建议重新确认）",
        }
    if recorded != content_sha256:
        return {
            "approved": False,
            "record": payload,
            "fingerprint_checked": True,
            "reason": "审批对应的简历内容已变化（内容指纹不匹配），旧审批失效，需重新核对并重新确认",
        }
    return {
        "approved": True,
        "record": payload,
        "fingerprint_checked": True,
        "reason": "沿用该版本既有审批记录（内容指纹一致，审计每次重跑）",
    }


def has_approval(task_id: str, content_sha256: str | None = None) -> bool:
    return bool(approval_state(task_id, content_sha256)["approved"])

"""Blind A/B materials: randomized X/Y, hidden tool names, ties allowed."""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

from app.core.paths import safe_user_path

_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+")
_PHONE = re.compile(r"1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}")
_NAME = re.compile(r"(?m)^(?:姓名|候选人)[:：]\s*(.+)$")


def anonymize(text: str) -> str:
    result = _EMAIL.sub("[EMAIL]", text)
    result = _PHONE.sub("[PHONE]", result)
    result = _NAME.sub(lambda m: m.group(0).replace(m.group(1), "[NAME]"), result)
    return result


def prepare_blind_pair(
    pair_id: str,
    resume_resumeforge: str,
    resume_other: str,
    seed: int | None = None,
) -> dict[str, Any]:
    rng = random.Random(seed)
    order = ["resumeforge", "other"]
    rng.shuffle(order)
    mapping = {"X": order[0], "Y": order[1]}
    payload = {
        "pair_id": pair_id,
        "X": anonymize(resume_resumeforge if order[0] == "resumeforge" else resume_other),
        "Y": anonymize(resume_resumeforge if order[1] == "resumeforge" else resume_other),
        "mapping": mapping,  # stored separately from reviewer-facing material
        "note": "评审者只看 X / Y，不知道生成工具；平局单独记录。",
    }
    path = safe_user_path(f"evaluations/blind/{pair_id}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"pair_id": pair_id, "X": payload["X"], "Y": payload["Y"]}


def reviewer_material(pair_id: str) -> dict[str, str]:
    payload = json.loads(safe_user_path(f"evaluations/blind/{pair_id}.json").read_text(encoding="utf-8"))
    return {"pair_id": pair_id, "X": payload["X"], "Y": payload["Y"]}


def record_blind_review(
    pair_id: str,
    winner: str,
    reason: str,
    judge_agreement: bool | None = None,
) -> dict[str, Any]:
    if winner not in {"X", "Y", "TIE"}:
        raise ValueError("winner 只能是 X / Y / TIE")
    path = safe_user_path(f"evaluations/blind/{pair_id}.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    resolved = "tie" if winner == "TIE" else payload["mapping"][winner]
    record = {
        "pair_id": pair_id, "winner": resolved, "raw_winner": winner,
        "reason": reason, "judge_agreement": judge_agreement,
    }
    out = safe_user_path(f"evaluations/blind/{pair_id}.review.json")
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record

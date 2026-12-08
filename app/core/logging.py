"""JSONL Trace：只记录摘要与哈希，不写简历正文和联系方式（PRD 7.9.3）。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TraceRecord(BaseModel):
    run_id: str
    trace_id: str = Field(default_factory=lambda: uuid4().hex)
    step_id: str
    task: str
    model: str | None = None
    prompt_version: str | None = None
    input_hash: str | None = None
    output_hash: str | None = None
    token_usage: dict[str, int] = Field(default_factory=dict)
    latency_ms: int = 0
    retry_count: int = 0
    status: str
    error_type: str | None = None
    created_at: str = Field(default_factory=utc_now)


class TraceLogger:
    def __init__(self, path: Path):
        self.path = path

    def write(self, record: TraceRecord) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = record.model_dump_json()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]

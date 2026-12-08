#!/usr/bin/env python3
"""Export JSON Schemas from the canonical Pydantic models."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.audit.claim_verifier import ClaimVerification  # noqa: E402
from app.domain.claims import Claim  # noqa: E402
from app.domain.facts import Fact  # noqa: E402
from app.evaluation.hr_judge import JudgeResult  # noqa: E402
from app.feedback.engine import FeedbackRecord  # noqa: E402
from app.llm.schema_export import to_strict_schema  # noqa: E402

MODELS = {
    "fact.schema.json": Fact,
    "claim.schema.json": Claim,
    "evaluation.schema.json": JudgeResult,
    "claim_verification.schema.json": ClaimVerification,
    "feedback.schema.json": FeedbackRecord,
}


def main() -> None:
    out = ROOT / "schemas"
    if not out.exists():
        out.mkdir(parents=True)
    for name, model in MODELS.items():
        (out / name).write_text(
            json.dumps(to_strict_schema(model), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"wrote {out / name}")


if __name__ == "__main__":
    main()

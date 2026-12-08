"""V4 command entry point.

All outputs are JSON with schema_version rf-v4-cli/1. JD/resume/user files are
untrusted data: read as text, size-limited, never executed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.evaluation.benchmark import (
    BenchmarkCase, GenerationResult, blind_preference_rate, compute_metrics, save_case,
)
from app.evaluation.blind_review import prepare_blind_pair, record_blind_review
from app.evaluation.hr_judge import judge_resume
from app.feedback.engine import confirm_export, preview_export
from app.improvement.pipeline import Badcase, release_gate

MAX_FILE_BYTES = 512 * 1024
SCHEMA_VERSION = "rf-v4-cli/1"


def emit(status: str, data: Any = None, code: str | None = None) -> int:
    payload: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "status": status}
    if data is not None:
        payload["data"] = data
    if code:
        payload["code"] = code
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0 if status == "ok" else 1


def read_text(path: str) -> str:
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        raise ValueError("FILE_NOT_FOUND")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("INPUT_TOO_LARGE")
    return target.read_text(encoding="utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="resumeforge-v4")
    sub = parser.add_subparsers(dest="command", required=True)

    judge = sub.add_parser("judge")
    judge.add_argument("--jd", required=True)
    judge.add_argument("--resume", required=True)

    metrics = sub.add_parser("benchmark-metrics")
    metrics.add_argument("--results", required=True)

    case = sub.add_parser("benchmark-add")
    case.add_argument("--case", required=True)

    prepare = sub.add_parser("blind-prepare")
    prepare.add_argument("--pair-id", required=True)
    prepare.add_argument("--rf", required=True)
    prepare.add_argument("--other", required=True)
    prepare.add_argument("--seed", type=int, default=None)

    review = sub.add_parser("blind-review")
    review.add_argument("--pair-id", required=True)
    review.add_argument("--winner", required=True, choices=["X", "Y", "TIE"])
    review.add_argument("--reason", required=True)

    sub.add_parser("feedback-export-preview")
    confirm = sub.add_parser("feedback-export-confirm")
    confirm.add_argument("--statement", required=True)

    gate = sub.add_parser("badcase-gate")
    gate.add_argument("--badcase", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "judge":
            result = judge_resume(read_text(args.jd), read_text(args.resume))
            return emit("ok", result.model_dump())

        if args.command == "benchmark-metrics":
            raw = json.loads(read_text(args.results))
            results = [GenerationResult.model_validate(item) for item in raw["results"]]
            metrics = compute_metrics(results)
            if "reviews" in raw:
                metrics["blind"] = blind_preference_rate(raw["reviews"])
            return emit("ok", metrics)

        if args.command == "benchmark-add":
            case = BenchmarkCase.model_validate(json.loads(read_text(args.case)))
            return emit("ok", {"case_id": save_case(case)})

        if args.command == "blind-prepare":
            material = prepare_blind_pair(
                args.pair_id, read_text(args.rf), read_text(args.other), args.seed
            )
            return emit("ok", material)

        if args.command == "blind-review":
            return emit("ok", record_blind_review(args.pair_id, args.winner, args.reason))

        if args.command == "feedback-export-preview":
            return emit("ok", preview_export())

        if args.command == "feedback-export-confirm":
            return emit("ok", {"path": confirm_export(args.statement)})

        if args.command == "badcase-gate":
            badcase = Badcase.model_validate(json.loads(read_text(args.badcase)))
            return emit("ok", release_gate(badcase))
    except (ValueError, OSError, KeyError) as error:
        message = str(error)
        code = message if message in {"FILE_NOT_FOUND", "INPUT_TOO_LARGE"} else "INVALID_INPUT"
        return emit("error", {"message": message}, code)
    return emit("error", {"message": "未知命令"}, "UNKNOWN_COMMAND")


if __name__ == "__main__":
    raise SystemExit(main())

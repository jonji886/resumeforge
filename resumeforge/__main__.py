"""CLI dispatch: V3 engine commands + V4 evaluation/feedback commands."""

from __future__ import annotations

import sys

from app.cli.commands import main as v3_main
from resumeforge.v4 import main as v4_main

V4_COMMANDS = frozenset({
    "judge", "benchmark-metrics", "benchmark-add", "blind-prepare",
    "blind-review", "feedback-export-preview", "feedback-export-confirm", "badcase-gate",
})


def dispatch(argv: list[str]) -> int:
    if argv and argv[0] in V4_COMMANDS:
        return v4_main(argv)
    return v3_main(argv)


def main(argv: list[str] | None = None) -> int:
    """console script 入口（pyproject `resumeforge = resumeforge.__main__:main`）。"""
    return dispatch(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())

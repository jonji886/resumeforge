"""Improvement pipeline. Never edits the public skill automatically."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from app.core.paths import safe_user_path
from app.evaluation.benchmark import BenchmarkCase
from app.feedback.engine import FeedbackRecord


class Badcase(BaseModel):
    badcase_id: str
    feedback_id: str
    problem: str
    reproduction_case_id: str | None = None
    fix_note: str = ""
    regression_test_path: str = ""
    tests_passed: bool = False
    released: bool = False
    buckets: list[str] = Field(default_factory=list)


def create_badcase(feedback: FeedbackRecord, problem: str) -> Badcase:
    return Badcase(
        badcase_id=f"BC_{feedback.feedback_id}",
        feedback_id=feedback.feedback_id,
        problem=problem,
        buckets=[feedback.bucket],
    )


def attach_reproduction(badcase: Badcase, case: BenchmarkCase) -> Badcase:
    badcase.reproduction_case_id = case.case_id
    return badcase


def to_benchmark_case(
    badcase: Badcase,
    jd: str,
    original_resume: str,
    expected: dict[str, Any],
) -> BenchmarkCase:
    if not badcase.problem:
        raise ValueError("Badcase 必须有明确问题描述")
    return BenchmarkCase(
        case_id=f"SYN_BC_{badcase.badcase_id}",
        source="synthetic",
        jd=jd, original_resume=original_resume, expected=expected,
    )


def regression_test_source(badcase: Badcase) -> str:
    """Return a pytest source string. Writing it into the public skill is manual."""
    return (
        '"""Auto-generated regression skeleton; fill with synthetic assertions."""\n'
        f"def test_{badcase.badcase_id.lower()}():\n"
        f"    assert {badcase.problem!r}, {badcase.badcase_id!r}\n"
    )


def release_gate(badcase: Badcase) -> dict[str, Any]:
    requirements = {
        "problem_defined": bool(badcase.problem),
        "reproduction_case": bool(badcase.reproduction_case_id),
        "fix_documented": bool(badcase.fix_note),
        "regression_test": bool(badcase.regression_test_path),
        "tests_passed": badcase.tests_passed,
        "not_auto_released": not badcase.released,
    }
    passed = all(requirements.values())
    return {
        "passed": passed,
        "requirements": requirements,
        "decision": "允许人工发布评审" if passed else "阻断发布",
        "note": "通过门禁不等于已发布；公共 Skill 规则不得由单个用户反馈自动修改。",
    }


def save_badcase(badcase: Badcase) -> str:
    path = safe_user_path(f"evaluations/badcases/{badcase.badcase_id}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(badcase.model_dump_json(indent=2), encoding="utf-8")
    return badcase.badcase_id

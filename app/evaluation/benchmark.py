"""Offline benchmark cases and metrics. No numbers are invented: missing data = N/A."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.paths import safe_user_path

Tool = Literal["chatgpt", "other_skill", "resumeforge"]


class BenchmarkCase(BaseModel):
    case_id: str
    source: Literal["synthetic", "private"] = "synthetic"
    jd: str
    original_resume: str
    candidate_facts: list[dict[str, Any]] = Field(default_factory=list)
    confirmations: list[dict[str, Any]] = Field(default_factory=list)
    ground_truth_facts: list[dict[str, Any]] = Field(default_factory=list)
    expected: dict[str, Any] = Field(default_factory=dict)


class ClaimAssessment(BaseModel):
    claim_id: str
    supported: bool
    contradicted: bool = False
    denied_leak: bool = False


class GenerationResult(BaseModel):
    case_id: str
    tool: Tool
    resume_text: str
    claims: list[ClaimAssessment] = Field(default_factory=list)
    p0_total: int = 0
    p0_covered: list[str] = Field(default_factory=list)
    p1_total: int = 0
    p1_covered: list[str] = Field(default_factory=list)
    denied_fact_count: int = 0
    model_calls: int | None = None
    api_cost: float | None = None
    user_seconds: float | None = None
    generation_seconds: float | None = None
    repair_rounds: int | None = None
    review_verdict: str | None = None


def save_case(case: BenchmarkCase) -> str:
    path = safe_user_path(f"evaluations/benchmarks/{case.case_id}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(case.model_dump_json(indent=2), encoding="utf-8")
    return case.case_id


def load_case(case_id: str) -> BenchmarkCase:
    return BenchmarkCase.model_validate(json.loads(
        safe_user_path(f"evaluations/benchmarks/{case_id}.json").read_text(encoding="utf-8")
    ))


def import_external_result(raw: dict) -> GenerationResult:
    """Accept externally generated results (ChatGPT / other skill) as data."""
    return GenerationResult.model_validate(raw)


def _available(values: list[Any]) -> bool:
    return bool(values) and all(item is not None for item in values)


def compute_metrics(results: list[GenerationResult]) -> dict[str, dict[str, Any]]:
    by_tool: dict[str, list[GenerationResult]] = {}
    for result in results:
        by_tool.setdefault(result.tool, []).append(result)
    output: dict[str, dict[str, Any]] = {}
    for tool, items in by_tool.items():
        claims = [claim for item in items for claim in item.claims]
        unsupported = sum(1 for claim in claims if not claim.supported)
        contradicted = sum(1 for claim in claims if claim.contradicted)
        denied_cases = [item for item in items if item.denied_fact_count > 0]
        denied_leaks = sum(1 for item in denied_cases
                           if any(claim.denied_leak for claim in item.claims))
        p0_total = sum(item.p0_total for item in items)
        p1_total = sum(item.p1_total for item in items)
        cost_values = [item.api_cost for item in items]
        time_values = [item.generation_seconds for item in items]
        user_values = [item.user_seconds for item in items]
        repair_values = [item.repair_rounds for item in items]
        output[tool] = {
            "unsupported_claim_rate": round(unsupported / len(claims), 4) if claims else "N/A",
            "contradicted_claim_count": contradicted,
            "denied_fact_leakage_rate": (
                round(denied_leaks / len(denied_cases), 4) if denied_cases else "N/A"
            ),
            "jd_evidence_coverage_p0": (
                round(sum(len(item.p0_covered) for item in items) / p0_total, 4)
                if p0_total else "N/A"
            ),
            "jd_evidence_coverage_p1": (
                round(sum(len(item.p1_covered) for item in items) / p1_total, 4)
                if p1_total else "N/A"
            ),
            "api_cost_total": round(sum(cost_values), 4) if _available(cost_values) else "N/A",
            "generation_seconds_total": round(sum(time_values), 4) if _available(time_values) else "N/A",
            "user_seconds_total": round(sum(user_values), 4) if _available(user_values) else "N/A",
            "model_calls_total": (
                sum(item.model_calls for item in items)
                if _available([item.model_calls for item in items]) else "N/A"
            ),
            "repair_rounds_total": (
                sum(repair_values) if _available(repair_values) else "N/A"
            ),
            "note": "Rates computed only from supplied case data; absent fields are N/A, never zero.",
        }
    return output


def blind_preference_rate(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [item for item in reviews if item.get("winner") in {"resumeforge", "other"}]
    ties = [item for item in reviews if item.get("winner") == "tie"]
    wins = sum(1 for item in valid if item["winner"] == "resumeforge")
    agreed = [item for item in reviews if item.get("judge_agreement") is not None]
    return {
        "valid_comparisons": len(valid),
        "ties": len(ties),
        "resumeforge_wins": wins,
        "blind_preference_rate": round(wins / len(valid), 4) if valid else "N/A",
        "judge_human_agreement": (
            round(sum(1 for item in agreed if item["judge_agreement"]) / len(agreed), 4)
            if agreed else "N/A"
        ),
    }

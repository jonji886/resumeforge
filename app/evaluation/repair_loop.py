"""At most two automatic repair rounds; no forced PASS."""

from __future__ import annotations

from typing import Callable

from pydantic import BaseModel

from app.evaluation.gates import QualityDecision


class RepairOutcome(BaseModel):
    decision: QualityDecision
    rounds_used: int
    evaluations_run: int
    exhausted: bool
    log: list[str]


def run_repair_loop(
    evaluate: Callable[[], QualityDecision],
    repair: Callable[[list[str]], None],
    max_rounds: int = 2,
) -> RepairOutcome:
    """evaluate() must re-run the full audit chain on every call.

    Repair is never applied to a BLOCK decision, because fact errors are not
    cosmetic and must go to human handling.
    """
    if max_rounds < 0:
        raise ValueError("max_rounds 不能为负")
    log: list[str] = []
    evaluations = 0
    repairs = 0
    for round_index in range(max_rounds + 1):
        decision = evaluate()
        evaluations += 1
        log.append(f"evaluation {round_index}: {decision.verdict}")
        if decision.verdict == "PASS":
            return RepairOutcome(
                decision=decision, rounds_used=repairs, evaluations_run=evaluations,
                exhausted=False, log=log,
            )
        if decision.verdict == "BLOCK":
            log.append("BLOCK 不进入自动修复，转人工处理")
            return RepairOutcome(
                decision=decision, rounds_used=repairs, evaluations_run=evaluations,
                exhausted=True, log=log,
            )
        if round_index >= max_rounds:
            log.append("修复轮次耗尽，仍未通过，禁止强制 PASS")
            return RepairOutcome(
                decision=decision, rounds_used=repairs, evaluations_run=evaluations,
                exhausted=True, log=log,
            )
        repair(decision.unresolved_issues + decision.reasons)
        repairs += 1
        log.append(f"repair {repairs} applied")
    raise AssertionError("unreachable")

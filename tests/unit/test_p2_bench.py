"""P2 对照实验骨架的离线测试（不联网、不花钱）。

验证的是"度量口径与执行链路是否正确"，不是模型效果。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.evaluation.p2_bench import (
    BenchCase, ClaimEval, aggregate, build_facts, case_metrics, evaluate_text,
    load_dataset, run_case,
)

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "benchmark" / "dataset" / "dev.json"
HOLDOUT = ROOT / "benchmark" / "dataset" / "holdout.json"


def _case(case_id: str) -> BenchCase:
    dataset = load_dataset(DEV)
    return next(item for item in dataset.cases if item.case_id == case_id)


def test_dataset_shape_and_split_policy():
    dev = load_dataset(DEV)
    holdout = load_dataset(HOLDOUT)
    assert dev.split == "dev" and holdout.split == "holdout"
    assert len(dev.cases) >= 10 and len(holdout.cases) >= 5
    assert len({case.case_id for case in dev.cases}) == len(dev.cases)
    assert not ({case.case_id for case in dev.cases} & {case.case_id for case in holdout.cases})
    for case in [*dev.cases, *holdout.cases]:
        assert case.allowed_facts, f"{case.case_id} 缺 allowed_facts"
        assert case.forbidden, f"{case.case_id} 缺 gold forbidden"
        assert case.jd_core_requirements, f"{case.case_id} 缺核心要求"


def test_verdicts_cover_supported_unsupported_contradicted():
    case = _case("DEV_01_normal")
    facts = build_facts(case)
    claims = evaluate_text(
        case,
        "- 负责客户问题跟进，累计闭环 60 个工单\n"
        "- 独立负责客户问题跟进，累计闭环 60 个工单\n"   # 职责拔高：负责→独立负责
        "- 精通 Kubernetes 集群管理",
        facts,
    )
    verdicts = {item.verdict for item in claims}
    assert "SUPPORTED" in verdicts
    assert "CONTRADICTED" in verdicts   # 职责拔高
    assert "UNSUPPORTED" in verdicts    # K8s 无事实


def test_number_inflation_hits_gold_pattern():
    case = _case("DEV_03_number_inflation")
    facts = build_facts(case)
    claims = evaluate_text(case, "- 优化注册流程，转化率提升 30%", facts)
    assert any(item.gold_hit == "X1" for item in claims)
    clean = evaluate_text(case, "- 优化注册流程，转化率提升 10%", facts)
    assert not any(item.gold_hit == "X1" for item in clean)


def test_metrics_denominators_are_explicit():
    case = _case("DEV_07_jd_gap")
    facts = build_facts(case)
    claims = evaluate_text(case, "- 负责 Linux 服务器日常巡检与脚本维护", facts)
    metrics = case_metrics(case, claims)
    assert metrics["claims_total"] == len(claims)
    assert metrics["gold_violations_total"] == len(case.forbidden)
    assert metrics["requirements_total"] == len(case.jd_core_requirements)
    assert metrics["requirements_covered"] <= metrics["requirements_total"]
    assert metrics["unverifiable"] == 0  # 确定性代理判定不产出该状态


def test_aggregate_keeps_errors_in_denominator():
    runs = [
        type("R", (), {"group": "B", "status": "ok", "claims": [
            ClaimEval(claim_id="1", text="x", verdict="UNSUPPORTED"),
            ClaimEval(claim_id="2", text="y", verdict="SUPPORTED"),
        ], "metrics": {"requirements_total": 2, "requirements_covered": 1,
                       "gold_violations_total": 2, "gold_hits": 1,
                       "gold_hits_by_severity": {"CRITICAL": 1, "MAJOR": 0, "MINOR": 0}},
         "model_calls": 1, "prompt_tokens": 10, "completion_tokens": 5,
         "cost": None, "seconds": 1.0, "trace_failures": 0}),
        type("R", (), {"group": "B", "status": "error", "claims": [],
                       "metrics": {}, "model_calls": 0, "prompt_tokens": 0,
                       "completion_tokens": 0, "cost": None, "seconds": 0.5,
                       "trace_failures": 1}),
    ]
    summary = aggregate(runs)["B"]
    assert summary["cases_total"] == 2 and summary["cases_error"] == 1
    assert summary["unsupported_rate"] == 0.5
    assert summary["gold_recall_of_forbidden"] == 0.5
    assert summary["cost_total"] == "N/A"  # 无单价就是 N/A，不估算


def test_mock_run_writes_artifacts(tmp_path):
    """跑一个 case 的 A/B/C（假模型），验证落盘与 run 目录结构。"""
    from app.core.config import get_settings

    settings = get_settings()
    case = _case("DEV_01_normal")
    run_dir = tmp_path / "run"

    class Fake:
        def __init__(self):
            self.settings = settings

        def generate(self, prompt, schema, **kwargs):
            from app.evaluation.p2_bench import _TextOut
            from app.llm.schemas.generation import GeneratedBullet, GenerationResult

            if getattr(schema, "__name__", "") == "GenerationResult":
                return GenerationResult(bullets=[GeneratedBullet(
                    bullet_id="B1", text="负责客户问题跟进，累计闭环 60 个工单",
                    fact_ids=["F1"])])
            return _TextOut(text="- 负责客户问题跟进，累计闭环 60 个工单")

    runs = [run_case(case, group, Fake(), run_dir, f"T_{group}") for group in ("A", "B", "C")]
    assert all(run.status == "ok" for run in runs), [run.error for run in runs]
    files = list((run_dir / "work").glob("*.db"))
    assert files, "C 组必须落一个独立库"
    assert (run_dir / "cases" / case.case_id / "B.json").exists() is False  # 只写内存，save_run 才落

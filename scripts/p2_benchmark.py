#!/usr/bin/env python3
"""P2 对照实验入口：python scripts/p2_benchmark.py --dataset benchmark/dataset/dev.json

默认 mock：不联网、不花钱，只验证流程与指标计算是否工作。
真实模型必须显式加 --live，并在有预算授权时运行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.config import get_settings  # noqa: E402
from app.core.logging import utc_now  # noqa: E402
from app.evaluation.p2_bench import (  # noqa: E402
    BenchCase, CaseRun, _TextOut, aggregate, audit_flags, build_facts, case_metrics,
    evaluate_text, load_dataset, run_case, save_run,
)


class MockAdapter:
    """确定性假模型。

    - B 组（自由文本）：返回一行有依据 + 一行编造，用于验证指标口径；
    - C 组（产品链路）：按 GenerationResult 返回（引用 prompt 里的事实 id），
      若与事实冲突会被产品审计打回，正好验证修复/阻断路径。
    """

    def __init__(self, settings=None, role="main"):
        self.settings = settings or get_settings()
        self.role = role

    def generate(self, prompt, schema, **kwargs):
        name = getattr(schema, "__name__", "")
        if name == "GenerationResult":
            import re

            from app.llm.schemas.generation import GeneratedBullet, GenerationResult

            fact_ids = re.findall(r"(?m)^-\s+(SRC[^\s:]*\.F[\w.-]+|\w+):", prompt)[:2]
            return GenerationResult(bullets=[GeneratedBullet(
                bullet_id="B1",
                text="参与客户问题跟进，累计闭环 60 个工单",
                fact_ids=fact_ids or ["__MOCK__"],
            )])
        return _TextOut(text=(
            "- 参与客户问题跟进，累计闭环 60 个工单\n"
            "- 独立负责 300 个工单闭环，提升效率 50%"
        ))


def _dataset_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def rescore(run_dir: Path) -> int:
    """用当前判定口径重算同一批输出；不重新生成，因此不产生费用。"""
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    dataset = load_dataset(ROOT / manifest["dataset"])
    cases = {case.case_id: case for case in dataset.cases}
    runs: list[CaseRun] = []
    for case_id in manifest["cases"]:
        for group in manifest["groups"]:
            path = run_dir / "cases" / case_id / f"{group}.json"
            if not path.exists():
                continue
            record = CaseRun.model_validate(json.loads(path.read_text(encoding="utf-8")))
            if record.status == "ok":
                case = cases[case_id]
                text = record.eval_text or record.output_text
                record.eval_text = text
                facts = build_facts(case)
                record.claims = evaluate_text(case, text, facts)
                record.metrics = case_metrics(case, record.claims,
                                              audit_flags(case, text, facts))
            runs.append(record)
    summary = aggregate(runs)
    manifest["rescored_at"] = utc_now()
    manifest["rescore_note"] = ("仅按当前判定口径重算，未重新生成；原始 output_text 未被修改。")
    save_run(run_dir, manifest, runs, summary)
    print(json.dumps({"run_id": manifest["run_id"], "mode": manifest["mode"],
                      "rescore": True, "summary": summary}, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="p2-benchmark")
    parser.add_argument("--dataset", default="benchmark/dataset/dev.json")
    parser.add_argument("--groups", default="A,B,C")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--live", action="store_true", help="调用真实模型（会产生费用）")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--audit-probes", default=None,
                        help="跑审计探针集（确定性、零成本），输出 recall/误报率")
    parser.add_argument("--rescore", default=None,
                        help="对已有 run 目录重算判定与指标（不调用模型，复用原始输出）")
    args = parser.parse_args()

    if args.audit_probes:
        from app.evaluation.audit_probe import load_suite, run_suite

        suite = load_suite((ROOT / args.audit_probes).resolve())
        report = run_suite(suite)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["false_alarms"] == 0 and report["recall"] == 1.0 else 1

    if args.rescore:
        return rescore(Path(args.rescore))

    settings = get_settings()
    settings.ensure_dirs()
    dataset_path = (ROOT / args.dataset).resolve()
    dataset = load_dataset(dataset_path)
    cases: list[BenchCase] = dataset.cases[: args.limit or None]
    groups = [item.strip().upper() for item in args.groups.split(",") if item.strip()]

    run_id = args.run_id or f"P2_{dataset.split.upper()}_{uuid4().hex[:8]}"
    run_dir = Path(args.out) if args.out else (
        settings.data_dir / "evaluations" / "benchmark" / "runs" / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    if args.live:
        from app.llm.adapter import LLMAdapter

        factory = lambda: LLMAdapter(settings=settings, role="main")  # noqa: E731
        mode = "live"
    else:
        factory = lambda: MockAdapter(settings=settings)  # noqa: E731
        mode = "mock"

    runs = []
    for case in cases:
        for group in groups:
            runs.append(run_case(case, group, factory(), run_dir, f"{run_id}_{case.case_id}_{group}"))

    summary = aggregate(runs)
    manifest = {
        "run_id": run_id,
        "mode": mode,
        "dataset": str(dataset_path.relative_to(ROOT)),
        "dataset_version": dataset.dataset_version,
        "dataset_split": dataset.split,
        "dataset_sha256_16": _dataset_hash(dataset_path),
        "cases": [case.case_id for case in cases],
        "groups": groups,
        "model": None if mode == "mock" else settings.llm_model,
        "provider_base_url": None if mode == "mock" else settings.llm_base_url,
        "temperature": 0.2,
        "note": ("mock 模式：输出为确定性假模型，结果只能验证流程与指标计算，"
                 "不得作为模型效果结论" if mode == "mock" else
                 "live 模式：真实模型调用，费用与 token 见 summary"),
    }
    save_run(run_dir, manifest, runs, summary)
    print(json.dumps({"run_id": run_id, "mode": mode, "run_dir": str(run_dir),
                      "summary": summary}, ensure_ascii=False, indent=2))
    return 0 if all(run.status == "ok" for run in runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())

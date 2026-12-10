#!/usr/bin/env python3
"""离线演示用 Judge：把输入应答成合法输出，用于跑通流程与演示。

它**不是模型**，不做任何语义判断：默认对每条 Claim 回 SUPPORTED，或按 --verdicts
覆盖指定 Claim 的结论。真实评测必须用真模型，并在报告里如实标明独立性等级。

用法
    python3 evals/fixtures/mock_judge.py < judge_input.json > judge_output.json
    python3 evals/fixtures/mock_judge.py --verdicts grid.json < judge_input.json
    python3 evals/fixtures/mock_judge.py --mode invalid_json < judge_input.json

verdicts 网格格式（按 claim_id 覆盖）：
    {"CLAIM_002": {"verdict": "PARTIALLY_SUPPORTED", "unsupported_parts": ["主导"],
                   "risk_tags": ["role_inflation"], "reason": "事实只支持参与。"}}
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_REASON = "（离线演示 Judge）未做语义判断，按输入直接应答，不代表真实结论。"


def main(argv=None):
    parser = argparse.ArgumentParser(description="ResumeForge 离线演示 Judge（非模型）")
    parser.add_argument("--verdicts", help="按 claim_id 覆盖结论的 JSON 文件")
    parser.add_argument(
        "--mode",
        default="ok",
        choices=("ok", "invalid_json", "empty", "fail", "drop_one"),
    )
    parser.add_argument("--model", default="mock-judge-offline")
    args = parser.parse_args(argv)

    if args.mode == "fail":
        print("mock judge: 模拟不可用", file=sys.stderr)
        return 3
    if args.mode == "empty":
        return 0
    if args.mode == "invalid_json":
        sys.stdout.write('{"schema_version": "rf-claim-judge-output/1", "results": [')
        return 0

    request = json.loads(sys.stdin.read() or "{}")
    facts = {fact["id"]: fact for fact in request.get("facts", [])}
    grid = {}
    if args.verdicts:
        grid = json.loads(Path(args.verdicts).read_text(encoding="utf-8"))
        grid = grid.get("verdicts", grid)

    claims = request.get("claims", [])
    if args.mode == "drop_one" and len(claims) > 1:
        claims = claims[:-1]

    results = []
    for claim in claims:
        claim_id = claim.get("claim_id", "")
        override = grid.get(claim_id, {})
        refs = [ref.get("fact_id") for ref in claim.get("fact_refs", [])]
        verdict = override.get("verdict", "SUPPORTED")
        evidence = []
        for fact_id in refs[:1]:
            fact = facts.get(fact_id) or {}
            content = fact.get("content", "")
            if not content:
                continue
            quote = content[: max(6, min(18, len(content)))]
            relation = "supports"
            if verdict in {"UNSUPPORTED", "PARTIALLY_SUPPORTED"}:
                relation = "partial" if verdict == "PARTIALLY_SUPPORTED" else "context"
            if verdict == "CONTRADICTED":
                relation = "contradicts"
            evidence.append({"fact_id": fact_id, "quote": quote, "relation": relation})
        if verdict == "UNSUPPORTED":
            evidence = []
        results.append(
            {
                "claim_id": claim_id,
                "verdict": verdict,
                "evidence": evidence,
                "unsupported_parts": override.get("unsupported_parts", []),
                "risk_tags": override.get("risk_tags", []),
                "reason": override.get("reason", DEFAULT_REASON),
                "repair_guidance": override.get("repair_guidance", "按证据边界改写。"),
            }
        )

    print(
        json.dumps(
            {
                "schema_version": "rf-claim-judge-output/1",
                "judge_metadata": {
                    "provider": "offline-mock",
                    "model": args.model,
                    "independence_level": "unknown",
                    "prompt_version": "rf-judge-prompt/1",
                },
                "results": results,
                "global_notes": "离线演示输出：未做语义判断，不得作为核验证据。",
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

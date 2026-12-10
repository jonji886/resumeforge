"""可选的真实模型核验测试（默认跳过，不进 CI 门禁）。

    RF_REAL_JUDGE_CMD='python3 your_judge_adapter.py' \
    RF_REAL_JUDGE_MODEL='your-model-id' \
    python3 -m unittest evals.test_real_judge_optional -v

约定：你的适配器从 stdin 读 `rf-claim-judge-input/1`，向 stdout 写
`rf-claim-judge-output/1`。测试只断言「Schema 合法、没漏 Claim」，不硬编码语义结论
——真实模型判断有波动，把它当门禁会让 CI 靠运气。语义结果打出来供人工观察。
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "claim_judge"
JUDGE = ROOT / "scripts" / "claim_judge.py"

JUDGE_CMD = os.environ.get("RF_REAL_JUDGE_CMD", "")
JUDGE_MODEL = os.environ.get("RF_REAL_JUDGE_MODEL", "unknown")


@unittest.skipUnless(JUDGE_CMD, "未设置 RF_REAL_JUDGE_CMD，跳过真实模型测试")
class RealJudgeObservationTests(unittest.TestCase):
    def test_real_judge_output_is_schema_valid(self):
        cases = [
            ("claims_ok.json", "完全支持的单条 Claim"),
            ("claims.json", "混合场景（含夸大、否认、无来源数字）"),
        ]
        rows = []
        with tempfile.TemporaryDirectory() as tmp:
            for claims_file, label in cases:
                judge_input = Path(tmp) / f"{claims_file}.input.json"
                prepared = subprocess.run(
                    [
                        sys.executable, str(JUDGE), "prepare",
                        "--facts", str(FIXTURES / "facts.json"),
                        "--claims", str(FIXTURES / claims_file),
                        "--output", str(judge_input),
                    ],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(prepared.returncode, 0, prepared.stderr)

                judged = subprocess.run(
                    shlex.split(JUDGE_CMD),
                    input=judge_input.read_text(encoding="utf-8"),
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(judged.returncode, 0, f"Judge 调用失败：{judged.stderr[:400]}")
                judge_output = Path(tmp) / f"{claims_file}.output.json"
                judge_output.write_text(judged.stdout, encoding="utf-8")

                result = subprocess.run(
                    [
                        sys.executable, str(JUDGE), "validate",
                        "--input", str(judge_input),
                        "--report", str(judge_output),
                        "--json",
                    ],
                    capture_output=True, text=True, check=False,
                )
                payload = json.loads(result.stdout)
                schema_errors = [
                    issue for issue in payload["issues"] if issue["code"].startswith("E_")
                ]
                self.assertEqual(schema_errors, [], f"{label}：Judge 输出不合协议：{schema_errors}")
                self.assertNotEqual(payload["gate"], "PASS", f"{label}：混合场景不可能全通过")
                rows.append(
                    (
                        label,
                        payload["gate"],
                        payload["counts"],
                        payload["judge"].get("independence_level"),
                    )
                )

        print(f"\n真实模型观察（{JUDGE_MODEL}，{datetime.now(timezone.utc).isoformat(timespec='seconds')}）：")
        for label, gate, counts, level in rows:
            print(f"  {label}: gate={gate} counts={counts} independence={level}")


if __name__ == "__main__":
    unittest.main()

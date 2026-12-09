"""Regression checks for high-risk validator behavior; standard library only."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts" / "validate_resume.py"


class NumberProvenanceTests(unittest.TestCase):
    def run_case(self, source_text, resume_text):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.md"
            resume = Path(tmp) / "resume.md"
            source.write_text(source_text, encoding="utf-8")
            resume.write_text(resume_text, encoding="utf-8")
            result = subprocess.run(
                ["python3", str(VALIDATOR), "--resume", str(resume), "--source", str(source), "--json"],
                capture_output=True, text=True, check=False,
            )
            return result.returncode, json.loads(result.stdout)

    def test_same_number_with_inflated_unit_is_blocked(self):
        code, report = self.run_case("服务 20 家客户。", "服务 20 万家客户。")
        self.assertEqual(code, 1)
        self.assertIn("R04_NUMBER_FABRICATION", [x["rule_id"] for x in report["findings"]])

    def test_same_number_with_changed_unit_is_blocked(self):
        code, report = self.run_case("转化率 20%。", "转化率 20 倍。")
        self.assertEqual(code, 1)
        self.assertIn("R04_NUMBER_FABRICATION", [x["rule_id"] for x in report["findings"]])

    def test_matching_number_and_unit_is_allowed(self):
        code, report = self.run_case("服务 20 家客户。", "服务 20 家客户。")
        self.assertEqual(code, 0)
        self.assertNotIn("R04_NUMBER_FABRICATION", [x["rule_id"] for x in report["findings"]])

    def test_unit_outside_lexicon_falls_back_to_number_match(self):
        # 「位」不在单位词表里，单位解析失败不能升级成编造指控。
        code, report = self.run_case("给部门 8 个同事用。", "覆盖部门 8 位同事。")
        self.assertEqual(code, 0)
        self.assertNotIn("R04_NUMBER_FABRICATION", [x["rule_id"] for x in report["findings"]])


if __name__ == "__main__":
    unittest.main()

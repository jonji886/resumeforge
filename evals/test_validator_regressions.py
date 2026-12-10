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


class ClaimGateTests(unittest.TestCase):
    """校验器必须消费语义核验结论：核验未通过 / 未执行都不许 PASS。"""

    def run_validator(self, claim, semantic_meta=None):
        with tempfile.TemporaryDirectory() as tmp:
            resume = Path(tmp) / "resume.md"
            source = Path(tmp) / "source.md"
            resume.write_text("# 工作经历\n\n- 参与订单模块联调。\n", encoding="utf-8")
            source.write_text("参与订单模块联调。", encoding="utf-8")
            facts = Path(tmp) / "facts.json"
            claims = Path(tmp) / "claims.json"
            facts.write_text(
                json.dumps(
                    {"facts": [{"id": "FACT_001", "content": "参与订单模块联调。", "status": "user_confirmed", "version": 1}]},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            payload = {"claims": [claim]}
            if semantic_meta is not None:
                payload["llm_semantic_verification"] = semantic_meta
            claims.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run(
                [
                    "python3", str(VALIDATOR),
                    "--resume", str(resume), "--source", str(source),
                    "--facts", str(facts), "--claims", str(claims), "--json",
                ],
                capture_output=True, text=True, check=False,
            )
            return result.returncode, json.loads(result.stdout)

    def base_claim(self, **overrides):
        claim = {
            "claim_id": "CLAIM_001",
            "claim_text": "参与订单模块联调。",
            "claim_type": "responsibility",
            "risk_level": "high",
            "evidence_refs": [{"fact_id": "FACT_001", "version": 1}],
            "verification_status": "SUPPORTED",
            "verification_reason": "表述与事实一致。",
        }
        claim.update(overrides)
        return claim

    def rules(self, report):
        return [item["rule_id"] for item in report["findings"]]

    def test_supported_claim_passes(self):
        code, report = self.run_validator(self.base_claim())
        self.assertEqual(code, 0, self.rules(report))

    def test_unsupported_claim_blocks(self):
        code, report = self.run_validator(self.base_claim(verification_status="UNSUPPORTED"))
        self.assertEqual(code, 1)
        self.assertIn("R12_CLAIM_NOT_VERIFIED", self.rules(report))

    def test_contradicted_claim_blocks(self):
        code, report = self.run_validator(self.base_claim(verification_status="CONTRADICTED"))
        self.assertEqual(code, 1)
        self.assertIn("R12_CLAIM_NOT_VERIFIED", self.rules(report))

    def test_partial_claim_blocks_without_user_confirmation(self):
        code, report = self.run_validator(self.base_claim(verification_status="PARTIALLY_SUPPORTED"))
        self.assertEqual(code, 1)

    def test_partial_claim_with_user_confirmation_is_advisory(self):
        code, report = self.run_validator(
            self.base_claim(verification_status="PARTIALLY_SUPPORTED", user_resolution="confirmed")
        )
        self.assertEqual(code, 0)
        severities = [
            item["severity"] for item in report["findings"] if item["rule_id"] == "R12_CLAIM_NOT_VERIFIED"
        ]
        self.assertEqual(severities, ["MEDIUM"])

    def test_missing_verification_status_is_advisory(self):
        claim = self.base_claim()
        claim.pop("verification_status")
        code, report = self.run_validator(claim)
        self.assertEqual(code, 0)
        self.assertIn("R12_CLAIM_UNVERIFIED", self.rules(report))

    def test_explicit_not_run_blocks(self):
        claim = self.base_claim()
        claim.pop("verification_status")
        code, report = self.run_validator(claim, semantic_meta="NOT RUN")
        self.assertEqual(code, 1)
        self.assertIn("R12_SEMANTIC_NOT_RUN", self.rules(report))

    def test_invalid_status_value_blocks(self):
        code, report = self.run_validator(self.base_claim(verification_status="OK"))
        self.assertEqual(code, 1)

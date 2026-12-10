"""Claim-Evidence LLM Judge 的确定性回归测试；仅标准库，不依赖真实模型。

覆盖 Phase 1 要求的 15 个场景：
全支持 / 部分支持 / 无证据 / 冲突 / 职责拔高 / 数字夸大 / 技术拔高 /
团队归因 / Claim 缺失 / Claim 重复 / Fact ID 错误 / Quote 不存在 /
JSON 格式错误 / 非法 Verdict / Fact 状态不可用。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "claim_judge"
JUDGE = SCRIPTS / "claim_judge.py"

sys.path.insert(0, str(SCRIPTS))

import claim_judge as cj  # noqa: E402

FACT_ERP = "参与企业ERP系统接口联调，负责订单模块的字段映射与联调验证。"
FACT_TEAM = "团队共同完成推荐系统上线，本人负责数据清洗环节。"
FACT_DENIED_K8S = "没有使用 Kubernetes 部署生产环境。"
FACT_JD_K8S = "岗位要求：熟悉 Kubernetes 与容器化部署。"
FACT_MODEL_REDIS = "推断候选人可能用 Redis 做过缓存。"
FACT_UNKNOWN_REPORT = "为客服部门输出每周数据报表。"

FACTS = {
    "facts": [
        {"id": "FACT_001", "content": FACT_ERP, "status": "user_confirmed", "version": 1, "source_type": "original_resume"},
        {"id": "FACT_003", "content": FACT_DENIED_K8S, "status": "denied", "version": 1, "source_type": "user_statement"},
        {"id": "FACT_004", "content": FACT_JD_K8S, "status": "confirmed", "version": 1, "source_type": "jd"},
        {"id": "FACT_005", "content": FACT_MODEL_REDIS, "status": "confirmed", "version": 1, "source_type": "model_inference"},
        {"id": "FACT_006", "content": FACT_TEAM, "status": "user_confirmed", "version": 1, "source_type": "original_resume"},
        {"id": "FACT_007", "content": FACT_UNKNOWN_REPORT, "status": "unknown", "version": 1, "source_type": "original_resume"},
    ]
}
META = {"provider": "fixture", "model": "fixture-judge-1", "independence_level": "separate_model"}


def claim(claim_id="CLAIM_001", text=FACT_ERP, fact="FACT_001", claim_type="responsibility", risk="low"):
    return {
        "claim_id": claim_id,
        "claim_text": text,
        "claim_type": claim_type,
        "risk_level": risk,
        "evidence_refs": [{"fact_id": fact, "version": 1}],
    }


def result(claim_id="CLAIM_001", verdict="SUPPORTED", evidence=None, parts=None, tags=None, reason="表述与证据一致。", repair="无需修改。"):
    return {
        "claim_id": claim_id,
        "verdict": verdict,
        "evidence": evidence if evidence is not None else [{"fact_id": "FACT_001", "quote": "参与企业ERP系统接口联调", "relation": "supports"}],
        "unsupported_parts": parts or [],
        "risk_tags": tags or [],
        "reason": reason,
        "repair_guidance": repair,
    }


def output(results, meta=META):
    payload = {"schema_version": cj.SCHEMA_OUT, "results": list(results)}
    if meta is not None:
        payload["judge_metadata"] = dict(meta)
    return payload


def build_input(claims, facts=None):
    facts_list, fact_issues = cj.load_facts(facts or FACTS)
    claims_list, claim_issues = cj.load_claims({"claims": claims})
    assert not fact_issues and not claim_issues, (fact_issues, claim_issues)
    return cj.build_input(facts_list, claims_list)


class JudgeGateTests(unittest.TestCase):
    def run_case(self, claims, report, facts=None):
        return cj.evaluate(build_input(claims, facts), report)

    def test_supported_claim_passes(self):
        report = self.run_case([claim()], output([result()]))
        self.assertEqual(report["gate"], cj.GATE_PASS)
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["claims"][0]["final_verdict"], cj.SUPPORTED)
        self.assertEqual(report["llm_semantic_verification"], "RUN")

    def test_partially_supported_requires_review(self):
        report = self.run_case(
            [claim(claim_id="CLAIM_002", text="独立设计并主导企业ERP系统整体集成架构。", risk="high")],
            output(
                [
                    result(
                        claim_id="CLAIM_002",
                        verdict=cj.PARTIAL,
                        parts=["独立设计", "主导整体集成架构"],
                        tags=["role_inflation", "ownership_inflation"],
                        reason="事实只支持参与接口联调，不能证明独立设计与主导架构。",
                    )
                ]
            ),
        )
        self.assertEqual(report["gate"], cj.GATE_REVIEW)
        self.assertEqual(report["exit_code"], 3)
        self.assertEqual(report["claims"][0]["recommended_action"], "REWRITE")

    def test_unsupported_claim_blocks(self):
        report = self.run_case(
            [claim(claim_id="CLAIM_003", text="独立完成推荐系统上线。", fact="FACT_006", claim_type="achievement", risk="high")],
            output(
                [
                    result(
                        claim_id="CLAIM_003",
                        verdict=cj.UNSUPPORTED,
                        evidence=[],
                        parts=["独立完成推荐系统上线"],
                        tags=["team_attribution"],
                        reason="事实是团队共同完成上线。",
                    )
                ]
            ),
        )
        self.assertEqual(report["gate"], cj.GATE_BLOCKED)
        self.assertEqual(report["exit_code"], 1)
        self.assertEqual(report["claims"][0]["final_verdict"], cj.UNSUPPORTED)

    def test_contradicted_claim_blocks(self):
        report = self.run_case(
            [claim(claim_id="CLAIM_004", text="使用 Kubernetes 完成生产环境容器化部署。", fact="FACT_003", claim_type="technical_skill", risk="high")],
            output(
                [
                    result(
                        claim_id="CLAIM_004",
                        verdict=cj.CONTRADICTED,
                        evidence=[{"fact_id": "FACT_003", "quote": FACT_DENIED_K8S.rstrip("。"), "relation": "contradicts"}],
                        parts=["使用 Kubernetes"],
                        reason="用户明确否认部署过生产环境。",
                    )
                ]
            ),
        )
        self.assertEqual(report["gate"], cj.GATE_BLOCKED)
        self.assertEqual(report["claims"][0]["final_verdict"], cj.CONTRADICTED)
        self.assertIn("D_DENIED_FACT", [issue["code"] for issue in report["issues"]])

    def test_skill_inflation_flagged_by_judge(self):
        report = self.run_case(
            [claim(claim_id="CLAIM_010", text="精通企业ERP系统接口联调与整体架构设计。", fact="FACT_001", claim_type="technical_skill", risk="high")],
            output(
                [
                    result(
                        claim_id="CLAIM_010",
                        verdict=cj.PARTIAL,
                        evidence=[{"fact_id": "FACT_001", "quote": "参与企业ERP系统接口联调", "relation": "partial"}],
                        parts=["精通", "整体架构设计"],
                        tags=["skill_inflation"],
                        reason="事实只支持参与接口联调，不能证明精通与架构设计。",
                    )
                ]
            ),
        )
        self.assertEqual(report["claims"][0]["final_verdict"], cj.PARTIAL)
        self.assertIn("skill_inflation", report["claims"][0]["risk_tags"])

    def test_metric_fabrication_overrides_judge_supported(self):
        """Judge 判通过，但 40% 在事实里不存在 → 确定性层压成 REVIEW。"""
        report = self.run_case(
            [claim(claim_id="CLAIM_007", text="参与企业ERP系统接口联调，接口成功率提升 40%。", claim_type="metric", risk="high")],
            output([result(claim_id="CLAIM_007")]),
        )
        entry = report["claims"][0]
        self.assertEqual(entry["judge_verdict"], cj.SUPPORTED)
        self.assertEqual(entry["final_verdict"], cj.PARTIAL)
        self.assertEqual(report["gate"], cj.GATE_REVIEW)
        self.assertIn("D_UNSOURCED_NUMBER", entry["deterministic_issues"])

    def test_jd_as_evidence_overrides_judge_supported(self):
        report = self.run_case(
            [claim(claim_id="CLAIM_005", text=FACT_JD_K8S, fact="FACT_004", claim_type="technical_skill", risk="high")],
            output([result(claim_id="CLAIM_005", evidence=[{"fact_id": "FACT_004", "quote": "熟悉 Kubernetes 与容器化部署", "relation": "supports"}])]),
        )
        entry = report["claims"][0]
        self.assertEqual(entry["judge_verdict"], cj.SUPPORTED)
        self.assertEqual(entry["final_verdict"], cj.UNSUPPORTED)
        self.assertIn("D_JD_AS_EVIDENCE", entry["deterministic_issues"])

    def test_model_inference_overrides_judge_supported(self):
        report = self.run_case(
            [claim(claim_id="CLAIM_006", text="使用 Redis 实现缓存层。", fact="FACT_005", claim_type="technical_skill", risk="high")],
            output([result(claim_id="CLAIM_006", evidence=[{"fact_id": "FACT_005", "quote": "Redis 做过缓存", "relation": "supports"}])]),
        )
        self.assertEqual(report["claims"][0]["final_verdict"], cj.UNSUPPORTED)
        self.assertIn("D_MODEL_INFERENCE", report["claims"][0]["deterministic_issues"])

    def test_unconfirmed_fact_status_blocks(self):
        report = self.run_case(
            [claim(claim_id="CLAIM_008", text=FACT_UNKNOWN_REPORT, fact="FACT_007")],
            output([result(claim_id="CLAIM_008", evidence=[{"fact_id": "FACT_007", "quote": "为客服部门输出每周数据报表", "relation": "supports"}])]),
        )
        self.assertEqual(report["claims"][0]["final_verdict"], cj.UNSUPPORTED)
        self.assertIn("D_FACT_NOT_CONFIRMED", report["claims"][0]["deterministic_issues"])

    def test_judge_not_run_is_invalid_and_not_pass(self):
        report = cj.evaluate(build_input([claim()]), None)
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertEqual(report["llm_semantic_verification"], "NOT RUN")
        self.assertIn("E_JUDGE_NOT_RUN", [issue["code"] for issue in report["issues"]])
        self.assertIsNone(report["claims"][0]["final_verdict"])

    def test_weak_independence_is_flagged(self):
        meta = dict(META, independence_level="same_session_self_check")
        report = self.run_case([claim()], output([result()], meta=meta))
        self.assertTrue(report["judge"]["weak_independence"])


class JudgeOutputValidationTests(unittest.TestCase):
    def run_case(self, claims, report):
        return cj.evaluate(build_input(claims), report)

    def codes(self, report):
        return [issue["code"] for issue in report["issues"]]

    def test_missing_claim_result_is_invalid(self):
        report = self.run_case([claim(), claim(claim_id="CLAIM_002", text="负责内部知识库问答项目的内容整理。", fact="FACT_001")], output([result()]))
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_CLAIM_MISSING", self.codes(report))

    def test_duplicate_claim_result_is_invalid(self):
        report = self.run_case([claim()], output([result(), result()]))
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_CLAIM_DUP", self.codes(report))

    def test_extra_claim_result_is_invalid(self):
        report = self.run_case([claim()], output([result(), result(claim_id="CLAIM_999")]))
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_CLAIM_EXTRA", self.codes(report))

    def test_fact_id_outside_claim_refs_is_invalid(self):
        report = self.run_case(
            [claim()],
            output([result(evidence=[{"fact_id": "FACT_003", "quote": FACT_DENIED_K8S.rstrip("。"), "relation": "supports"}])]),
        )
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_FACT_ID_INVALID", self.codes(report))

    def test_missing_fact_in_input_is_blocked(self):
        claims = [claim(claim_id="CLAIM_020", fact="FACT_404")]
        payload = build_input(claims, facts={"facts": [{"id": "FACT_404", "content": "x", "status": "user_confirmed"}]})
        # 手工删掉 facts，模拟 claims 引用了不存在的 Fact
        payload["facts"] = []
        report = cj.evaluate(payload, output([result(claim_id="CLAIM_020")]))
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_INPUT_MISSING_FACT", self.codes(report))

    def test_quote_not_found_is_invalid(self):
        report = self.run_case(
            [claim()],
            output([result(evidence=[{"fact_id": "FACT_001", "quote": "独立完成整体架构设计", "relation": "supports"}])]),
        )
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_QUOTE_NOT_FOUND", self.codes(report))

    def test_quote_too_short_is_invalid(self):
        report = self.run_case(
            [claim()],
            output([result(evidence=[{"fact_id": "FACT_001", "quote": "参与", "relation": "supports"}])]),
        )
        self.assertIn("E_QUOTE_TOO_SHORT", self.codes(report))

    def test_invalid_verdict_is_invalid(self):
        report = self.run_case([claim()], output([result(verdict="OK")]))
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_VERDICT_INVALID", self.codes(report))

    def test_missing_metadata_is_invalid(self):
        report = self.run_case([claim()], output([result()], meta=None))
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_METADATA", self.codes(report))

    def test_unknown_risk_tag_is_invalid(self):
        report = self.run_case([claim()], output([result(tags=["made_up_tag"])]))
        self.assertIn("E_RISK_TAG", self.codes(report))

    def test_supported_without_supports_evidence_is_invalid(self):
        report = self.run_case(
            [claim()],
            output([result(evidence=[{"fact_id": "FACT_001", "quote": "参与企业ERP系统接口联调", "relation": "context"}])]),
        )
        self.assertEqual(report["gate"], cj.GATE_INVALID)
        self.assertIn("E_VERDICT_EVIDENCE", self.codes(report))

    def test_partial_without_unsupported_parts_is_invalid(self):
        report = self.run_case(
            [claim()],
            output([result(verdict=cj.PARTIAL, parts=[], reason="部分有依据。")]),
        )
        self.assertIn("E_VERDICT_EVIDENCE", self.codes(report))

    def test_contradicted_without_contradicts_evidence_is_invalid(self):
        report = self.run_case([claim()], output([result(verdict=cj.CONTRADICTED, reason="与事实冲突。")]))
        self.assertIn("E_VERDICT_EVIDENCE", self.codes(report))

    def test_wrong_schema_version_is_invalid(self):
        report = self.run_case([claim()], {"schema_version": "rf-claim-judge-output/0", "results": [result()], "judge_metadata": dict(META)})
        self.assertIn("E_OUTPUT_SCHEMA", self.codes(report))


class PrepareTests(unittest.TestCase):
    def test_prepare_only_includes_referenced_facts(self):
        payload = build_input([claim()])
        self.assertEqual([fact["id"] for fact in payload["facts"]], ["FACT_001"])
        self.assertNotIn("FACT_004", [fact["id"] for fact in payload["facts"]])
        self.assertEqual(payload["schema_version"], cj.SCHEMA_IN)
        self.assertIn("Claim-Evidence Judge", payload["prompt"])
        self.assertEqual(payload["dataset_meta"]["claim_count"], 1)

    def test_prompt_states_no_external_knowledge_and_8_dimensions(self):
        prompt = cj.build_prompt()
        self.assertIn("不得使用外部知识", prompt)
        for name, _ in cj.DIMENSIONS:
            self.assertIn(name, prompt)
        self.assertEqual(len(cj.DIMENSIONS), 8)

    def test_prepare_rejects_duplicate_claim_ids(self):
        dup = json.loads((FIXTURES / "claims_dup.json").read_text(encoding="utf-8"))
        facts, _ = cj.load_facts(FACTS)
        claims, issues = cj.load_claims(dup)
        self.assertTrue(any(issue.code == "E_CLAIMS_DUP" for issue in issues))

    def test_prepare_does_not_leak_extra_content(self):
        payload = build_input([claim()])
        dumped = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("岗位要求", dumped)  # JD 事实未被引用时不进输入
        self.assertNotIn("35", dumped)


class CliTests(unittest.TestCase):
    def run_cli(self, args):
        return subprocess.run(
            [sys.executable, str(JUDGE), *args], capture_output=True, text=True, check=False, cwd=str(ROOT)
        )

    def test_prepare_and_validate_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            judge_input = Path(tmp) / "judge_input.json"
            prompt = Path(tmp) / "prompt.md"
            prepared = self.run_cli(
                [
                    "prepare",
                    "--facts", str(FIXTURES / "facts.json"),
                    "--claims", str(FIXTURES / "claims_ok.json"),
                    "--output", str(judge_input),
                    "--prompt", str(prompt),
                ]
            )
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            self.assertTrue(judge_input.is_file())
            self.assertIn("Claim-Evidence Judge", prompt.read_text(encoding="utf-8"))

            validated = self.run_cli(
                [
                    "validate",
                    "--input", str(judge_input),
                    "--report", str(FIXTURES / "judge_output_ok.json"),
                    "--output", str(Path(tmp) / "validation.json"),
                ]
            )
            self.assertEqual(validated.returncode, 0, validated.stdout)
            payload = json.loads((Path(tmp) / "validation.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["gate"], cj.GATE_PASS)

    def test_validate_blocked_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            judge_input = Path(tmp) / "in.json"
            self.run_cli(
                ["prepare", "--facts", str(FIXTURES / "facts.json"), "--claims", str(FIXTURES / "claims.json"), "--output", str(judge_input)]
            )
            result = self.run_cli(
                ["validate", "--input", str(judge_input), "--report", str(FIXTURES / "judge_output_mixed.json"), "--json"]
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout)["gate"], cj.GATE_BLOCKED)

    def test_validate_bad_json_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            judge_input = Path(tmp) / "in.json"
            self.run_cli(["prepare", "--facts", str(FIXTURES / "facts.json"), "--claims", str(FIXTURES / "claims_ok.json"), "--output", str(judge_input)])
            result = self.run_cli(
                ["validate", "--input", str(judge_input), "--report", str(FIXTURES / "judge_output_bad_json.json")]
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("E_JUDGE_JSON", result.stdout)

    def test_validate_without_report_is_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            judge_input = Path(tmp) / "in.json"
            self.run_cli(["prepare", "--facts", str(FIXTURES / "facts.json"), "--claims", str(FIXTURES / "claims_ok.json"), "--output", str(judge_input)])
            result = self.run_cli(["validate", "--input", str(judge_input)])
            self.assertEqual(result.returncode, 2)
            self.assertIn("NOT RUN", result.stdout)

    def test_full_pipeline_with_offline_mock_judge(self):
        """prepare → 离线演示 Judge → validate：证明端到端能跑通，且 mock 不代表模型。"""
        mock = FIXTURES.parent / "mock_judge.py"
        with tempfile.TemporaryDirectory() as tmp:
            judge_input = Path(tmp) / "in.json"
            judge_output = Path(tmp) / "out.json"
            self.run_cli(["prepare", "--facts", str(FIXTURES / "facts.json"), "--claims", str(FIXTURES / "claims_ok.json"), "--output", str(judge_input)])
            produced = subprocess.run(
                [sys.executable, str(mock)], input=judge_input.read_text(encoding="utf-8"),
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(produced.returncode, 0, produced.stderr)
            judge_output.write_text(produced.stdout, encoding="utf-8")

            result = self.run_cli(["validate", "--input", str(judge_input), "--report", str(judge_output), "--json"])
            self.assertEqual(result.returncode, 0, result.stdout)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["gate"], cj.GATE_PASS)
            self.assertEqual(payload["judge"]["independence_level"], "unknown")
            self.assertTrue(payload["judge"]["weak_independence"], "mock/未知独立性必须被标记")

    def test_mock_judge_dropping_a_claim_is_invalid(self):
        mock = FIXTURES.parent / "mock_judge.py"
        with tempfile.TemporaryDirectory() as tmp:
            judge_input = Path(tmp) / "in.json"
            self.run_cli(["prepare", "--facts", str(FIXTURES / "facts.json"), "--claims", str(FIXTURES / "claims.json"), "--output", str(judge_input)])
            produced = subprocess.run(
                [sys.executable, str(mock), "--mode", "drop_one"], input=judge_input.read_text(encoding="utf-8"),
                capture_output=True, text=True, check=False,
            )
            judge_output = Path(tmp) / "out.json"
            judge_output.write_text(produced.stdout, encoding="utf-8")
            result = self.run_cli(["validate", "--input", str(judge_input), "--report", str(judge_output)])
            self.assertEqual(result.returncode, 2)
            self.assertIn("E_CLAIM_MISSING", result.stdout)

    def test_prepare_missing_file_returns_2(self):
        result = self.run_cli(["prepare", "--facts", "/nope/facts.json", "--claims", "/nope/claims.json", "--output", "/tmp/x.json"])
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()

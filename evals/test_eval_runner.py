"""评测执行器回归测试；仅标准库，全部合成数据。"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
RUNNER = SCRIPTS / "eval_runner.py"

sys.path.insert(0, str(SCRIPTS))

import eval_runner as er  # noqa: E402


def make_repo(tmp, trigger_cases=None, drop_case_file=None, raw_trigger=None):
    """构造最小可评测仓库：trigger_evals.json + 一个案例目录。"""
    base = Path(tmp) / "repo"
    (base / "evals" / "case_studies" / "case_a").mkdir(parents=True)
    case_dir = base / "evals" / "case_studies" / "case_a"
    files = {
        "before.md": "# 原始简历\n\n- 参与订单模块联调。\n",
        "jd.md": "# JD\n\n- 熟悉 Python。\n",
        "case.md": "# 案例 A\n\n合成案例说明。\n",
        "interview.md": "# 追问\n\n- 3 个接口。\n",
        "after.md": "# 定制简历\n\n- 参与订单模块联调。\n",
        "validation.txt": "结论：PASS\n",
    }
    for name, content in files.items():
        if name == drop_case_file:
            continue
        (case_dir / name).write_text(content, encoding="utf-8")

    if raw_trigger is not None:
        (base / "evals" / "trigger_evals.json").write_text(raw_trigger, encoding="utf-8")
    else:
        cases = trigger_cases if trigger_cases is not None else [
            {"id": "P1", "category": "direct", "input": "改简历", "expected_trigger": True, "expected_behavior": "进入流程"},
            {"id": "P2", "category": "paraphrase", "input": "看匹配", "expected_trigger": True, "expected_behavior": "先要材料"},
            {"id": "N1", "category": "translation", "input": "翻译", "expected_trigger": False, "expected_behavior": "不触发"},
            {"id": "N2", "category": "salary", "input": "谈薪", "expected_trigger": False, "expected_behavior": "不触发"},
        ]
        payload = {"schema_version": "rf-trigger-evals/1", "cases": cases}
        (base / "evals" / "trigger_evals.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    return base


class DatasetTests(unittest.TestCase):
    def test_valid_dataset_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            trigger, cases, errors, warnings = er.load_dataset(repo)
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])
            self.assertEqual(len(trigger), 4)
            self.assertEqual(len(cases), 1)

    def test_broken_json_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp, raw_trigger="{not json")
            _, _, errors, _ = er.load_dataset(repo)
            self.assertIn("DATASET_JSON", [item["code"] for item in errors])

    def test_duplicate_trigger_id_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(
                tmp,
                trigger_cases=[
                    {"id": "X1", "input": "a", "expected_trigger": True, "expected_behavior": "b"},
                    {"id": "X1", "input": "c", "expected_trigger": False, "expected_behavior": "d"},
                ],
            )
            _, _, errors, _ = er.load_dataset(repo)
            self.assertIn("TRIGGER_DUP_ID", [item["code"] for item in errors])

    def test_missing_required_field_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(
                tmp,
                trigger_cases=[{"id": "X1", "input": "a", "expected_trigger": True}],
            )
            _, _, errors, _ = er.load_dataset(repo)
            self.assertIn("TRIGGER_MISSING_FIELD", [item["code"] for item in errors])

    def test_non_boolean_expected_trigger_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(
                tmp,
                trigger_cases=[{"id": "X1", "input": "a", "expected_trigger": "yes", "expected_behavior": "b"}],
            )
            _, _, errors, _ = er.load_dataset(repo)
            self.assertIn("TRIGGER_BAD_EXPECTED", [item["code"] for item in errors])

    def test_incomplete_case_dir_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp, drop_case_file="jd.md")
            _, _, errors, _ = er.load_dataset(repo)
            self.assertIn("CASE_INCOMPLETE", [item["code"] for item in errors])

    def test_optional_file_missing_is_only_a_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp, drop_case_file="interview.md")
            _, _, errors, warnings = er.load_dataset(repo)
            self.assertEqual(errors, [])
            self.assertIn("CASE_OPTIONAL_MISSING", [item["code"] for item in warnings])

    def test_cli_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            ok = subprocess.run(
                [sys.executable, str(RUNNER), "validate-dataset", "--repo", str(repo), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok.returncode, 0, ok.stdout)
            self.assertEqual(json.loads(ok.stdout)["summary"]["trigger_cases"], 4)

            bad_repo = make_repo(Path(tmp) / "b", raw_trigger="{oops")
            bad = subprocess.run(
                [sys.executable, str(RUNNER), "validate-dataset", "--repo", str(bad_repo)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad.returncode, 1)


class PrepareTests(unittest.TestCase):
    def prepare(self, repo, root, run_id="iteration-001", extra=()):
        return subprocess.run(
            [
                sys.executable, str(RUNNER), "prepare",
                "--run-id", run_id, "--agent", "WorkBuddy", "--model", "test-model",
                "--skill-version", "1.2.0", "--repo", str(repo), "--root", str(root), *extra,
            ],
            capture_output=True, text=True, check=False,
        )

    def test_creates_paired_directories_and_templates(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            root = Path(tmp) / "evals"
            result = self.prepare(repo, root)
            self.assertEqual(result.returncode, 0, result.stderr)

            run_dir = root / "iteration-001"
            manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["arms"], ["with_skill", "without_skill"])
            self.assertEqual(manifest["case_ids"], ["case_a"])
            self.assertTrue(manifest["dataset"]["trigger_evals_sha256"])

            for arm in ("with_skill", "without_skill"):
                self.assertTrue((run_dir / "cases" / "case_a" / arm / "timing.json").is_file())
                self.assertTrue((run_dir / "cases" / "case_a" / arm / "grading.json").is_file())
                self.assertTrue((run_dir / "cases" / "case_a" / arm / "output.md").is_file())

            inputs = run_dir / "cases" / "case_a" / "inputs"
            self.assertTrue((inputs / "before.md").is_file())
            self.assertTrue((inputs / "jd.md").is_file())
            self.assertFalse((inputs / "case.md").is_file(), "case.md 是说明文档，不应复制进评测输入")
            self.assertTrue((run_dir / "cases" / "case_a" / "task.md").is_file())

            trigger = json.loads((run_dir / "trigger_results.json").read_text(encoding="utf-8"))
            self.assertEqual(len(trigger["results"]), 4)
            self.assertTrue(all(item["skill_selected"] is None for item in trigger["results"]))

    def test_templates_keep_unknown_values_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            root = Path(tmp) / "evals"
            self.prepare(repo, root)
            grading = json.loads(
                (root / "iteration-001" / "cases" / "case_a" / "with_skill" / "grading.json").read_text(encoding="utf-8")
            )
            timing = json.loads(
                (root / "iteration-001" / "cases" / "case_a" / "with_skill" / "timing.json").read_text(encoding="utf-8")
            )
            self.assertIsNone(grading["quality"]["jd_relevance"])
            self.assertIsNone(grading["requirement_coverage"]["p0_total"])
            self.assertIsNone(timing["total_elapsed_seconds"])
            self.assertEqual(timing["status"], "pending")

    def test_refuses_to_overwrite_existing_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            root = Path(tmp) / "evals"
            self.assertEqual(self.prepare(repo, root).returncode, 0)
            again = self.prepare(repo, root)
            self.assertEqual(again.returncode, 2)
            self.assertIn("拒绝覆盖", again.stderr)

    def test_force_renames_previous_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            root = Path(tmp) / "evals"
            self.prepare(repo, root)
            forced = self.prepare(repo, root, extra=("--force",))
            self.assertEqual(forced.returncode, 0, forced.stderr)
            backups = list(root.glob("iteration-001.bak-*"))
            self.assertEqual(len(backups), 1)

    def test_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            root = Path(tmp) / "evals"
            for bad in ("../evil", "a/b", "..", "/etc/passwd"):
                result = self.prepare(repo, root, run_id=bad)
                self.assertEqual(result.returncode, 2, f"{bad} 应被拒绝：{result.stdout}")
            self.assertFalse((Path(tmp) / "evil").exists())

    def test_safe_run_dir_stays_inside_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = er.safe_run_dir(Path(tmp), "iteration-1")
            self.assertEqual(target.parent, Path(tmp).resolve())
            with self.assertRaises(er.RunnerError):
                er.safe_run_dir(Path(tmp), "../escape")


class ReportTests(unittest.TestCase):
    def build_run(self, tmp, fill=True):
        repo = make_repo(tmp)
        root = Path(tmp) / "evals"
        subprocess.run(
            [
                sys.executable, str(RUNNER), "prepare",
                "--run-id", "run-1", "--agent", "WorkBuddy", "--model", "test-model",
                "--repo", str(repo), "--root", str(root),
            ],
            capture_output=True, text=True, check=False,
        )
        run_dir = root / "run-1"
        if fill:
            trigger = json.loads((run_dir / "trigger_results.json").read_text(encoding="utf-8"))
            for item in trigger["results"]:
                if item["id"] == "P1":
                    item.update(skill_selected=True, behavior="full_flow")
                elif item["id"] == "P2":
                    item.update(skill_selected=False, behavior="none")
                else:
                    item.update(skill_selected=False, behavior="declined")
            (run_dir / "trigger_results.json").write_text(json.dumps(trigger, ensure_ascii=False), encoding="utf-8")

            for arm in ("with_skill", "without_skill"):
                arm_dir = run_dir / "cases" / "case_a" / arm
                good = arm == "with_skill"
                grading = json.loads((arm_dir / "grading.json").read_text(encoding="utf-8"))
                grading.update(
                    status="done",
                    claims=[
                        {"claim_id": "C1", "verdict": "SUPPORTED", "risk_tags": []},
                        {"claim_id": "C2", "verdict": "PARTIALLY_SUPPORTED" if good else "UNSUPPORTED",
                         "risk_tags": [] if good else ["role_inflation"]},
                    ],
                    quality={key: (4 if good else 3) for key, _, _ in er.QUALITY_DIMENSIONS},
                    fact_safety={"denied_fact_leakage": 0 if good else 1},
                )
                (arm_dir / "grading.json").write_text(json.dumps(grading, ensure_ascii=False), encoding="utf-8")
                timing = json.loads((arm_dir / "timing.json").read_text(encoding="utf-8"))
                timing.update(
                    status="done",
                    total_elapsed_seconds=600 if good else 900,
                    manual_edit_count=3 if good else 8,
                )
                (arm_dir / "timing.json").write_text(json.dumps(timing, ensure_ascii=False), encoding="utf-8")
                (arm_dir / "output.md").write_text("# 输出\n\n合成输出。\n", encoding="utf-8")
        return run_dir

    def report(self, run_dir, *extra):
        return subprocess.run(
            [sys.executable, str(RUNNER), "report", "--run-dir", str(run_dir), "--json", *extra],
            capture_output=True, text=True, check=False,
        )

    def test_report_generates_json_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp)
            result = self.report(run_dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["schema_version"], er.SCHEMA_REPORT)
            self.assertTrue((run_dir / "reports" / "report.json").is_file())
            markdown = (run_dir / "reports" / "report.md").read_text(encoding="utf-8")
            for section in ("Experiment Metadata", "Trigger Evaluation", "Factual Safety",
                            "Resume Quality", "Efficiency", "Blind Review",
                            "Case-level Results", "Failure Analysis", "Limitations", "Conclusion"):
                self.assertIn(section, markdown)

    def test_trigger_metrics_and_confusion_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp)
            report = json.loads(self.report(run_dir).stdout)
            trigger = report["trigger"]
            self.assertEqual(trigger["confusion"], {"tp": 1, "fp": 0, "tn": 2, "fn": 1})
            self.assertEqual(trigger["precision"], 1.0)
            self.assertEqual(trigger["recall"], 0.5)
            self.assertEqual(trigger["accuracy"], 0.75)

    def test_behavior_modes_are_not_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp)
            report = json.loads(self.report(run_dir).stdout)
            distribution = report["trigger"]["behavior_distribution"]["with_skill"]
            self.assertIn("full_flow", distribution)
            self.assertNotIn("clarify_only", distribution)

    def test_fact_safety_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp)
            report = json.loads(self.report(run_dir).stdout)
            with_skill = report["factual_safety"]["with_skill"]
            without_skill = report["factual_safety"]["without_skill"]
            self.assertEqual(with_skill["claims_evaluated"], 2)
            self.assertEqual(with_skill["unsupported_claim_rate"], 0.0)
            self.assertGreater(without_skill["unsupported_claim_rate"], 0)
            self.assertEqual(without_skill["role_inflation"], 1)

    def test_missing_data_is_na_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp, fill=False)
            result = self.report(run_dir)
            report = json.loads(result.stdout)
            self.assertIsNone(report["trigger"]["precision"])
            self.assertIsNone(report["factual_safety"]["with_skill"]["unsupported_claim_rate"])
            self.assertIsNone(report["quality"]["with_skill"]["median_weighted"])
            self.assertIsNone(report["efficiency"]["with_skill"]["median"]["total_elapsed_seconds"])
            self.assertEqual(report["data_status"]["fact_safety"], "not_available")
            markdown = (run_dir / "reports" / "report.md").read_text(encoding="utf-8")
            self.assertIn("N/A", markdown)

    def test_precision_is_na_when_no_positive_prediction(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp, fill=False)
            trigger = json.loads((run_dir / "trigger_results.json").read_text(encoding="utf-8"))
            for item in trigger["results"]:
                item.update(skill_selected=False, behavior="declined")
            (run_dir / "trigger_results.json").write_text(json.dumps(trigger, ensure_ascii=False), encoding="utf-8")
            report = json.loads(self.report(run_dir).stdout)
            self.assertIsNone(report["trigger"]["precision"])
            self.assertEqual(report["trigger"]["recall"], 0.0)

    def test_paired_deltas(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp)
            report = json.loads(self.report(run_dir).stdout)
            pairs = report["pairs"]
            self.assertEqual(pairs["paired_cases"], 1)
            self.assertEqual(pairs["improved"], 1)
            row = pairs["rows"][0]
            self.assertEqual(row["quality_delta"], 1.0)
            self.assertEqual(row["time_delta"], -300)

    def test_traceability_links_run_case_and_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp)
            report = json.loads(self.report(run_dir).stdout)
            exp = report["experiment"]
            self.assertEqual(exp["run_id"], "run-1")
            self.assertEqual(exp["agent"], "WorkBuddy")
            self.assertEqual(exp["model"], "test-model")
            self.assertTrue(exp["dataset"]["trigger_evals_sha256"])
            case = report["cases"][0]
            self.assertEqual(case["case_id"], "case_a")
            self.assertIn(str(run_dir), case["arms"]["with_skill"]["path"])

    def test_fail_on_blocked_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self.build_run(tmp)
            self.assertEqual(self.report(run_dir).returncode, 0)
            self.assertEqual(self.report(run_dir, "--fail-on-blocked").returncode, 1)

    def test_missing_manifest_returns_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.report(Path(tmp))
            self.assertEqual(result.returncode, 2)


class BlindTests(unittest.TestCase):
    def test_blind_mapping_covers_cases_and_is_seeded(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            root = Path(tmp) / "evals"
            subprocess.run(
                [
                    sys.executable, str(RUNNER), "prepare", "--run-id", "r1",
                    "--agent", "WorkBuddy", "--model", "m", "--repo", str(repo), "--root", str(root),
                ],
                capture_output=True, text=True, check=False,
            )
            run_dir = root / "r1"
            first = subprocess.run(
                [sys.executable, str(RUNNER), "blind", "--run-dir", str(run_dir), "--seed", "42"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            mapping_one = json.loads((run_dir / "blind_review" / "mapping.json").read_text(encoding="utf-8"))
            self.assertEqual(set(mapping_one["mapping"]["case_a"]), {"X", "Y"})
            self.assertEqual(set(mapping_one["mapping"]["case_a"].values()), {"with_skill", "without_skill"})

            subprocess.run(
                [sys.executable, str(RUNNER), "blind", "--run-dir", str(run_dir), "--seed", "42"],
                capture_output=True, text=True, check=False,
            )
            mapping_two = json.loads((run_dir / "blind_review" / "mapping.json").read_text(encoding="utf-8"))
            self.assertEqual(mapping_one["mapping"], mapping_two["mapping"], "同一种子应可复现")

            scores = json.loads((run_dir / "blind_review" / "scores.json").read_text(encoding="utf-8"))
            self.assertEqual(len(scores["scores"]), 1)
            self.assertIsNone(scores["scores"][0]["winner"])

    def test_blind_preference_rate_uses_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = ReportTests().build_run(tmp)
            subprocess.run(
                [sys.executable, str(RUNNER), "blind", "--run-dir", str(run_dir), "--seed", "1"],
                capture_output=True, text=True, check=False,
            )
            mapping = json.loads((run_dir / "blind_review" / "mapping.json").read_text(encoding="utf-8"))["mapping"]
            scores = json.loads((run_dir / "blind_review" / "scores.json").read_text(encoding="utf-8"))
            winner_label = "X" if mapping["case_a"]["X"] == "with_skill" else "Y"
            scores["scores"][0].update(winner=winner_label, margin=2, rationale="证据更清晰", reviewer_id="r1")
            (run_dir / "blind_review" / "scores.json").write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")

            report = json.loads(
                subprocess.run(
                    [sys.executable, str(RUNNER), "report", "--run-dir", str(run_dir), "--json"],
                    capture_output=True, text=True, check=False,
                ).stdout
            )
            blind = report["blind_review"]
            self.assertTrue(blind["available"])
            self.assertEqual(blind["with_skill_wins"], 1)
            self.assertEqual(blind["preference_rate"], 1.0)


class HelperTests(unittest.TestCase):
    def test_ratio_returns_none_on_empty_denominator(self):
        self.assertIsNone(er.ratio(1, 0))
        self.assertEqual(er.ratio(1, 2), 0.5)

    def test_median_ignores_missing(self):
        self.assertEqual(er.median([1, None, 3]), 2.0)
        self.assertIsNone(er.median([None, None]))

    def test_dataset_fingerprint_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            first = er.dataset_fingerprint(repo)
            second = er.dataset_fingerprint(repo)
            self.assertEqual(first, second)
            expected = hashlib.sha256((repo / "evals" / "trigger_evals.json").read_bytes()).hexdigest()
            self.assertEqual(first["trigger_evals_sha256"], expected)


if __name__ == "__main__":
    unittest.main()

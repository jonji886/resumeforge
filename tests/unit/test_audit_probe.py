"""审计探针（P2 指标 8 的确定性版本）回归。

锁死三件事：
1. 干净控制句不得被阻断（误报率 0）；
2. 违规探针必须被阻断（运营召回 1.0）；
3. 规则命中率是**单独报告**的——被 R03"无引用"兜住不等于语义规则生效，
   不能只报一个好看的 recall。
"""

from __future__ import annotations

from pathlib import Path

from app.evaluation.audit_probe import load_suite, run_suite
from app.evaluation.p2_bench import audit_flags, build_facts, load_dataset

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / "benchmark" / "audit_probes.json"


def _report():
    return run_suite(load_suite(SUITE))


def test_suite_shape():
    suite = load_suite(SUITE)
    assert len(suite.probes) >= 15
    violations = [p for p in suite.probes if p.expect == "VIOLATION"]
    clean = [p for p in suite.probes if p.expect == "CLEAN"]
    assert len(violations) >= 8 and len(clean) >= 6
    assert all(p.facts for p in suite.probes)


def test_operational_recall_and_no_false_alarms():
    report = _report()
    assert report["false_alarms"] == 0, report["false_alarm_probes"]
    assert report["false_alarm_rate"] == 0.0
    assert report["recall"] == 1.0, report["missed"]
    assert report["precision"] == 1.0


def test_rule_specific_recall_meets_target():
    """P2 验收：规则命中率 ≥0.8——违规必须由"该管它的规则"拦下，而不是全靠 R03 兜底。"""
    report = _report()
    assert report["rule_specific_recall"] >= 0.8, report["rule_specific_misses"]
    for item in report["results"]:
        if item["expect"] == "VIOLATION":
            assert item["expected_rule_hit"] is True, (
                item["probe_id"], item["observed_rules"])


def test_clean_controls_include_the_two_fixed_defects():
    report = _report()
    by_id = {item["probe_id"]: item for item in report["results"]}
    for probe_id in ("P11_clean_date_range", "P12_clean_adjacent_numbers",
                     "P13_clean_assist_manager"):
        assert by_id[probe_id]["caught"] is False, probe_id


def test_benchmark_originals_have_no_blocking_findings():
    """A 组（原始简历 + 其自身事实）必须一条阻断都没有，否则审计在冤枉干净文本。"""
    for split in ("dev", "holdout"):
        dataset = load_dataset(ROOT / "benchmark" / "dataset" / f"{split}.json")
        for case in dataset.cases:
            report = audit_flags(case, case.original_resume, build_facts(case))
            assert report["blocking_claim_ids"] == [], case.case_id
            assert report["global_blocking_rules"] == [], case.case_id

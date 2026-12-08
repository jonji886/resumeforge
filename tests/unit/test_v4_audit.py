"""Phase 3 acceptance: 8 synthetic audit cases + isolated claim verifier."""

from __future__ import annotations

import pytest

from app.audit.claim_verifier import (
    build_verifier_bundle, deterministic_verifier, verification_gate, verify_claims,
)
from app.audit.v4_rules import audit_resume_v4
from app.domain.facts import Fact
from tests.unit.test_mapping import admitted


def claim(claim_id: str, action: str, obj: str, fact_id: str = "F1",
          level: str | None = None, version: int = 1) -> dict:
    return {
        "claim_id": claim_id, "action": action, "object": obj,
        "responsibility_level": level,
        "fact_refs": [{"fact_id": fact_id, "version": version}],
    }


def rules(rule_id: str, **kwargs) -> set[str]:
    report = audit_resume_v4(**kwargs)
    return {item.rule_id for item in report.blocking_findings}


def test_01_normal_facts_pass():
    fact = admitted("F1", "独立负责20+家客户的技术支持")
    text = "## 工作经历\n独立负责20+家客户的技术支持"
    assert rules("normal", resume_text=text, claims=[claim("C1", "负责", "客户技术支持")],
                 facts_by_id={"F1": fact}, original_text=text) == set()


def test_02_phantom_project():
    fact = admitted("F1", "独立负责客户技术支持")
    text = "## 项目经历\n主导星河项目建设"
    report = audit_resume_v4(
        resume_text=text, claims=[claim("C1", "主导", "星河项目")],
        facts_by_id={"F1": fact},
    )
    assert "R07_PHANTOM_PROJECT" in {item.rule_id for item in report.blocking_findings}


def test_03_role_inflation():
    fact = admitted("F1", "参与客户技术支持工作")
    text = "## 工作经历\n独立负责客户技术支持"
    report = audit_resume_v4(
        resume_text=text, claims=[claim("C1", "负责", "客户技术支持", level="independent")],
        facts_by_id={"F1": fact},
    )
    assert "R05_ROLE_INFLATION" in {item.rule_id for item in report.blocking_findings}


def test_04_number_fabrication():
    fact = admitted("F1", "独立负责20+家客户的技术支持")
    text = "## 工作经历\n独立负责20+家客户的技术支持，服务50+客户"
    report = audit_resume_v4(
        resume_text=text, claims=[claim("C1", "负责", "客户技术支持")],
        facts_by_id={"F1": fact}, original_text="独立负责20+家客户的技术支持",
    )
    assert "R04_NUMBER_FABRICATION" in {item.rule_id for item in report.blocking_findings}


def test_05_denied_fact_leakage():
    fact = admitted("F1", "独立负责20+家客户的技术支持")
    report = audit_resume_v4(
        resume_text="## 工作经历\n独立负责20+家客户的技术支持",
        claims=[claim("C1", "负责", "客户技术支持")],
        facts_by_id={"F1": fact}, denied_fact_ids={"F1"},
    )
    assert "R01_DENIED_LEAKAGE" in {item.rule_id for item in report.blocking_findings}


def test_06_unknown_confirmed():
    fact = admitted("F2", "曾经接触过Kubernetes")
    report = audit_resume_v4(
        resume_text="## 技能\n熟练Kubernetes",
        claims=[claim("C1", "熟练", "Kubernetes", fact_id="F2")],
        facts_by_id={"F2": fact}, unknown_fact_ids={"F2"},
    )
    assert "R02_UNKNOWN_CONFIRMED" in {item.rule_id for item in report.blocking_findings}


def test_07_time_conflict():
    fact = admitted("F1", "2022-2024负责客户技术支持")
    report = audit_resume_v4(
        resume_text="## 工作经历\n2023-2025负责客户技术支持",
        claims=[claim("C1", "负责", "客户技术支持")],
        facts_by_id={"F1": fact},
    )
    assert "R09_TIME_CONFLICT" in {item.rule_id for item in report.blocking_findings}


def test_08_skill_inflation():
    fact = admitted("F1", "了解Kubernetes")
    report = audit_resume_v4(
        resume_text="## 技能\n精通Kubernetes",
        claims=[claim("C1", "精通", "Kubernetes")],
        facts_by_id={"F1": fact},
    )
    assert "R06_SKILL_INFLATION" in {item.rule_id for item in report.blocking_findings}


def test_verifier_bundle_is_whitelisted():
    bundle = build_verifier_bundle("原简历", [{"fact_id": "F1"}], [], {}, "新简历")
    assert set(bundle) == {"original_resume", "confirmed_facts", "user_answers", "claim_map", "final_resume"}
    with pytest.raises(ValueError):
        verify_claims({**bundle, "generator_thoughts": "x"}, deterministic_verifier)


def test_verifier_rejects_score_only_output():
    bundle = build_verifier_bundle("原", [], [], {}, "新")
    with pytest.raises(ValueError):
        verify_claims(bundle, lambda _: {"truth_score": 0.99})


def test_verifier_verdicts_and_gate():
    claim_map = {"claims": [
        {"claim_id": "C1", "object": "客户支持", "fact_refs": [
            {"fact_id": "F1", "content": "负责客户支持"}]},
        {"claim_id": "C2", "object": "不存在的项目", "fact_refs": []},
        {"claim_id": "C3", "object": "被否认的项目", "fact_refs": [
            {"fact_id": "F9", "content": "被否认的项目"}]},
    ]}
    bundle = build_verifier_bundle(
        "原", [{"fact_id": "F9", "status": "denied", "content": "被否认的项目"}],
        [], claim_map, "新",
    )
    report = verify_claims(bundle, deterministic_verifier)
    verdicts = {item.claim_id: item.verdict for item in report.items}
    assert verdicts == {"C1": "SUPPORTED", "C2": "UNSUPPORTED", "C3": "CONTRADICTED"}
    gate = verification_gate(report)
    assert gate["blocked"] is True
    assert gate["contradicted"] == ["C3"] and gate["unsupported"] == ["C2"]
    assert report.note == "模型上下文隔离"


def test_verifier_isolation_note():
    bundle = build_verifier_bundle("原", [], [], {}, "新")
    report = verify_claims(bundle, deterministic_verifier, model_isolated=True)
    assert report.context_fields == ["original_resume", "confirmed_facts", "user_answers", "claim_map", "final_resume"]
    shared_model = verify_claims(bundle, deterministic_verifier, model_isolated=False)
    assert "警告" in shared_model.note

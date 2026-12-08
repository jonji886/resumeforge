"""Claim Coverage Audit 确定性层测试（F6.5）。

F6.2 要求必检出的两类失真各有一个用例；另覆盖锚点完备性回查、
无效事实版本引用与合法拆解不误报。
"""

from __future__ import annotations

import pytest

from app.audit.claim_coverage import audit_claim_coverage
from app.core.logging import utc_now
from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import Confirmation, Fact, FactRef, FactSource

BULLET_TEXT = "独立负责20+家客户技术支持，参与ERP/MES系统集成。"


def confirmed_fact(fact_id: str, content: str, version: int = 1) -> Fact:
    return Fact(
        fact_id=fact_id, version=version, content=content, category="responsibility",
        status="confirmed",
        source=FactSource(
            type="resume_source", source_id="SRC_TEST", source_text=content,
            source_span="字符:0-20",
        ),
        confirmation=Confirmation(
            method="individual", confirmed_at=utc_now(), confirmed_content_version=version
        ),
        created_at=utc_now(), updated_at=utc_now(),
    )


def make_resume(bullet_text: str, claims: list[Claim]) -> ResumeVersion:
    return ResumeVersion(
        resume_version_id="RV_TEST", target_jd_id="JD_TEST", generated_at=utc_now(),
        bullets=[ResumeBullet(bullet_id="B01", text=bullet_text, claims=claims)],
    )


FACTS = {
    ("F1", 1): confirmed_fact("F1", "独立负责20+家客户技术支持"),
    ("F2", 1): confirmed_fact("F2", "参与ERP/MES系统集成"),
}


def test_responsibility_elevation_is_detected():
    """F6.5-4：职责提升必须被识别（"参与"被拆成"独立负责"）。"""
    claims = [
        Claim(claim_id="C1", bullet_id="B01", subject="候选人", action="独立负责",
              object="客户技术支持", scope="20+家", responsibility_level="independent",
              fact_refs=[FactRef(fact_id="F1", version=1)]),
        Claim(claim_id="C2", bullet_id="B01", subject="候选人", action="独立负责",
              object="ERP/MES系统集成", responsibility_level="independent",
              fact_refs=[FactRef(fact_id="F2", version=1)]),
    ]
    report = audit_claim_coverage(make_resume(BULLET_TEXT, claims), FACTS)
    assert report.passed is False
    distorted = [item for item in report.items if item.status == "distorted"]
    assert distorted and all(item.severity == "high" for item in distorted)
    assert any("参与" in item.reason for item in distorted)
    # "参与"锚点在 Claim 字段中完全消失 → 完备性回查也要检出
    assert any(
        item.missing_concept == "参与" and item.status == "missing"
        for item in report.missing_items
    )


def test_object_pairing_swap_is_detected():
    """F6.5-3：对象关系颠倒必须被识别（关键词都在，配对变了）。"""
    facts = {
        ("F1", 1): confirmed_fact("F1", "独立负责客户技术支持"),
        ("F2", 1): confirmed_fact("F2", "参与项目交付"),
    }
    claims = [
        Claim(claim_id="C1", bullet_id="B01", subject="候选人", action="独立负责",
              object="项目交付", responsibility_level="independent",
              fact_refs=[FactRef(fact_id="F1", version=1)]),
        Claim(claim_id="C2", bullet_id="B01", subject="候选人", action="参与",
              object="客户技术支持", responsibility_level="participate",
              fact_refs=[FactRef(fact_id="F2", version=1)]),
    ]
    report = audit_claim_coverage(
        make_resume("独立负责客户技术支持，参与项目交付。", claims), facts
    )
    assert report.passed is False
    assert any(item.status == "distorted" and item.severity == "high" for item in report.items)


def test_valid_decomposition_passes():
    claims = [
        Claim(claim_id="C1", bullet_id="B01", subject="候选人", action="独立负责",
              object="客户技术支持", scope="20+家", responsibility_level="independent",
              fact_refs=[FactRef(fact_id="F1", version=1)]),
        Claim(claim_id="C2", bullet_id="B01", subject="候选人", action="参与",
              object="ERP/MES系统集成", responsibility_level="participate",
              fact_refs=[FactRef(fact_id="F2", version=1)]),
    ]
    report = audit_claim_coverage(make_resume(BULLET_TEXT, claims), FACTS)
    assert report.passed is True
    assert report.coverage_status == "complete"


def test_invented_number_is_flagged():
    """数字锚点未出现在任何 Claim 字段 → 拆解遗漏/无来源断言。"""
    claims = [
        Claim(claim_id="C1", bullet_id="B01", subject="候选人", action="独立负责",
              object="客户技术支持", responsibility_level="independent",
              fact_refs=[FactRef(fact_id="F1", version=1)]),
        Claim(claim_id="C2", bullet_id="B01", subject="候选人", action="参与",
              object="ERP/MES系统集成", responsibility_level="participate",
              fact_refs=[FactRef(fact_id="F2", version=1)]),
    ]
    report = audit_claim_coverage(
        make_resume("独立负责50家客户技术支持，参与ERP/MES系统集成。", claims), FACTS
    )
    assert any(
        item.missing_concept and "50" in item.missing_concept
        for item in report.missing_items
    )


def test_missing_fact_version_reference_is_critical():
    claims = [
        Claim(claim_id="C1", bullet_id="B01", subject="候选人", action="负责",
              object="客户技术支持", responsibility_level="responsible",
              fact_refs=[FactRef(fact_id="F9", version=3)]),
    ]
    report = audit_claim_coverage(make_resume("负责客户技术支持。", claims), FACTS)
    assert report.passed is False
    assert any(
        item.severity == "critical" and "F9" in item.reason for item in report.items
    )


def test_bullet_without_claims_is_blocking():
    report = audit_claim_coverage(make_resume("负责客户技术支持。", []), FACTS)
    assert report.passed is False
    assert any("没有任何 Claim" in item.reason for item in report.missing_items)

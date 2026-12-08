"""事实审计确定性层测试（F7.5 / C2 / C7）。"""

from __future__ import annotations

from app.audit.fact_audit import audit_facts
from app.core.logging import utc_now
from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import Confirmation, Fact, FactRef, FactSource


def make_fact(fact_id: str, content: str, status: str, version: int = 1) -> Fact:
    confirmation = (
        Confirmation(method="individual", confirmed_at=utc_now(), confirmed_content_version=version)
        if status in {"confirmed", "batch_confirmed"} else Confirmation()
    )
    return Fact(
        fact_id=fact_id, version=version, content=content, category="responsibility",
        status=status,
        source=FactSource(
            type="resume_source", source_id="SRC_TEST", source_text=content,
            source_span="字符:0-10",
        ),
        confirmation=confirmation, created_at=utc_now(), updated_at=utc_now(),
    )


def make_resume(claims: list[Claim], used: list[FactRef]) -> ResumeVersion:
    return ResumeVersion(
        resume_version_id="RV_FACT", target_jd_id="JD1", generated_at=utc_now(),
        used_fact_versions=used,
        bullets=[ResumeBullet(bullet_id="B01", text="负责20家客户技术支持", claims=claims)],
    )


def claim(refs: list[FactRef], scope: str | None = "20家") -> Claim:
    return Claim(
        claim_id="C1", bullet_id="B01", subject="候选人", action="负责",
        object="客户技术支持", scope=scope, responsibility_level="responsible",
        fact_refs=refs,
    )


def test_valid_references_pass():
    facts = {("F1", 1): make_fact("F1", "负责20家客户技术支持", "confirmed")}
    result = audit_facts(
        make_resume([claim([FactRef(fact_id="F1", version=1)])],
                    [FactRef(fact_id="F1", version=1)]),
        facts,
    )
    assert result.passed is True
    assert result.findings == []


def test_unconfirmed_fact_is_critical():
    """C2：extracted/pending/inferred/rejected 一律 critical 阻断。"""
    for status in ("extracted", "pending", "inferred", "rejected"):
        facts = {("F1", 1): make_fact("F1", "负责20家客户技术支持", status)}
        result = audit_facts(
            make_resume([claim([FactRef(fact_id="F1", version=1)])],
                        [FactRef(fact_id="F1", version=1)]),
            facts,
        )
        assert result.passed is False, status
        assert any(f.risk_level == "critical" for f in result.findings), status


def test_invalid_fact_version_is_critical():
    facts = {("F1", 1): make_fact("F1", "负责20家客户技术支持", "confirmed")}
    result = audit_facts(
        make_resume([claim([FactRef(fact_id="F1", version=7)])],
                    [FactRef(fact_id="F1", version=7)]),
        facts,
    )
    assert result.passed is False
    assert any("不存在的事实版本" in f.finding for f in result.findings)


def test_unsourced_number_is_high():
    """F7.5-4：关键数字必须有事实来源。"""
    facts = {("F1", 1): make_fact("F1", "负责20家客户技术支持", "confirmed")}
    result = audit_facts(
        make_resume([claim([FactRef(fact_id="F1", version=1)], scope="100家")],
                    [FactRef(fact_id="F1", version=1)]),
        facts,
    )
    assert result.passed is False
    assert any("100" in f.finding and f.risk_level == "high" for f in result.findings)


def test_claim_without_refs_is_critical():
    facts = {("F1", 1): make_fact("F1", "负责20家客户技术支持", "confirmed")}
    weird_claim = Claim(
        claim_id="C1", bullet_id="B01", subject="候选人", action="负责",
        object="客户技术支持", scope="20家",
        fact_refs=[FactRef(fact_id="F1", version=1)],
    )
    weird_claim.fact_refs = []  # 绕过 pydantic min_length 模拟脏数据入口
    result = audit_facts(
        make_resume([weird_claim], [FactRef(fact_id="F1", version=1)]), facts
    )
    assert any(f.risk_level == "critical" and "没有" in f.finding for f in result.findings)


def test_ref_not_in_used_versions_is_high():
    """C3：引用与 used_fact_versions 不一致必须报出。"""
    facts = {("F1", 1): make_fact("F1", "负责20家客户技术支持", "confirmed")}
    result = audit_facts(
        make_resume([claim([FactRef(fact_id="F1", version=1)])], []),
        facts,
    )
    assert result.passed is False
    assert any("used_fact_versions" in f.finding for f in result.findings)

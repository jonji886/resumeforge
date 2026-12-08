"""Reviewer 语义审计测试（F9.1 / C6 / C10）。"""

from __future__ import annotations

import pytest

from app.audit.semantic import audit_semantic
from app.core.config import Settings
from app.core.errors import MODEL_UNAVAILABLE, ResumeForgeError
from app.core.logging import utc_now
from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import Confirmation, Fact, FactRef, FactSource
from app.domain.jd import JDRequirement, JDSource
from app.llm.schemas.semantic_audit import SemanticAuditResult, SemanticFinding


def _resume() -> ResumeVersion:
    return ResumeVersion(
        resume_version_id="RV_SEM", target_jd_id="JD1", generated_at=utc_now(),
        used_fact_versions=[FactRef(fact_id="F1", version=1)],
        bullets=[ResumeBullet(bullet_id="B01", text="独立负责客户技术支持", claims=[
            Claim(claim_id="C1", bullet_id="B01", subject="候选人", action="独立负责",
                  object="客户技术支持", responsibility_level="independent",
                  fact_refs=[FactRef(fact_id="F1", version=1)]),
        ])],
    )


def _facts():
    fact = Fact(
        fact_id="F1", version=1, content="参与客户技术支持", category="responsibility",
        status="confirmed",
        source=FactSource(type="resume_source", source_id="SRC", source_text="参与客户技术支持",
                          source_span="字符:0-8"),
        confirmation=Confirmation(method="individual", confirmed_at=utc_now(),
                                  confirmed_content_version=1),
        created_at=utc_now(), updated_at=utc_now(),
    )
    return {("F1", 1): fact}


def _jd() -> JDSource:
    return JDSource(jd_id="JD1", raw_text="负责客户支持", requirements=[
        JDRequirement(requirement_id="REQ_001", requirement_text="负责客户支持",
                      requirement_type="responsibility", importance="high",
                      source_text="负责客户支持"),
    ])


def test_missing_reviewer_config_fails_loudly(monkeypatch, tmp_path):
    """C6/C10：裁判模型未配置时拒绝以主模型自审，显式报错。"""
    settings = Settings(data_dir=tmp_path, reviewer_llm_base_url=None,
                        reviewer_llm_api_key=None, reviewer_llm_model=None)
    with pytest.raises(ResumeForgeError) as excinfo:
        audit_semantic(_resume(), _facts(), _jd(), "参与客户技术支持", settings=settings)
    assert excinfo.value.code == MODEL_UNAVAILABLE


def test_reviewer_findings_map_to_audit_result(monkeypatch, tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        reviewer_llm_base_url="https://reviewer.test/v1",
        reviewer_llm_api_key="sk-test", reviewer_llm_model="review-model",
    )
    captured: dict = {}

    class FakeAdapter:
        def __init__(self, settings=None, role="main"):
            captured["role"] = role
            self.model = "review-model"

        def generate(self, prompt, schema, **kwargs):
            captured["prompt"] = prompt
            captured["kwargs"] = kwargs
            assert schema is SemanticAuditResult
            return SemanticAuditResult(findings=[SemanticFinding(
                claim_id="C1", risk_type="responsibility_exaggeration", severity="high",
                reason="事实为参与，简历写独立负责",
                interviewer_question="你独立负责了哪些部分？",
                evidence_available=False,
                suggested_revision="参与客户技术支持",
            )], checked_dimensions=["responsibility_exaggeration"])

    monkeypatch.setattr("app.audit.semantic.LLMAdapter", FakeAdapter)
    result = audit_semantic(
        _resume(), _facts(), _jd(), "参与客户技术支持", settings=settings, run_id="R1"
    )
    assert captured["role"] == "reviewer"
    assert result.passed is False  # High 风险阻断
    assert result.risk_level == "high"
    finding = result.findings[0]
    assert finding.claim_id == "C1"
    assert finding.interviewer_question
    assert "responsibility_exaggeration" in finding.finding
    # Reviewer 输入独立组装（C6）：含事实与原文，不含生成侧解释
    assert "参与客户技术支持" in captured["prompt"]
    assert "C1" in captured["prompt"]
    assert result.note  # 局限性声明必须保留


def test_independence_note_reflects_actual_endpoints(monkeypatch, tmp_path):
    """跨厂商评审不得被描述成'同模型不同会话'（真实性）。"""
    from app.core.config import Settings

    settings = Settings(
        llm_base_url="https://api.deepseek.com", llm_model="deepseek-flash",
        llm_api_key="k1", data_dir=tmp_path,
        reviewer_llm_base_url="https://reviewer.example.com/v1",
        reviewer_llm_api_key="k2", reviewer_llm_model="qwen-flash",
    )

    class FakeAdapter:
        def __init__(self, settings=None, role=None):
            self.model = "qwen-flash"

        def generate(self, *a, **kw):
            from app.llm.schemas.semantic_audit import SemanticAuditResult
            return SemanticAuditResult(findings=[])

    monkeypatch.setattr("app.audit.semantic.LLMAdapter", FakeAdapter)
    result = audit_semantic(
        _resume(), _facts(), _jd(), "参与客户技术支持", settings=settings, run_id="R_IND"
    )
    assert "不同端点/不同模型" in result.note
    assert "同端点同模型" not in result.note

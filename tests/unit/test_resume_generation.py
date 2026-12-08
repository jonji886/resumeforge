"""简历生成服务与导出门禁测试（F5.7 / F10.2 / C2 / C7）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.errors import AuditCriticalError, ResumeForgeError
from app.core.logging import utc_now
from app.domain.facts import Confirmation, Fact, FactSource
from app.llm.schemas.extraction import ExtractionResult
from app.llm.schemas.generation import GeneratedBullet, GeneratedClaim, GenerationResult
from app.services.exporter import export_resume, render_markdown, run_export_checks
from app.services.fact_manager import FactManager
from app.services.jd_analyzer import analyze_jd_basic
from app.services.resume_generator import generate_resume
from app.storage.database import Database
from app.storage.repositories.project_repo import ProjectRepository
from app.storage.repositories.source_repo import SourceRepository

RESUME_TEXT = "张三\n手机：13800001111\n\n独立负责20+家客户技术支持，参与ERP/MES系统集成。"


def _seed(db: Database, confirm: bool = True) -> str:
    """预置项目、原始简历、两条已确认事实和一个 JD，返回 jd_id。"""
    SourceRepository(db).save_resume(
        __import__("app.services.resume_parser", fromlist=["build_resume_source"])
        .build_resume_source("SRC_GEN", "resume.md", "md", RESUME_TEXT),
        "TEST", utc_now(),
    )
    manager = FactManager(db)
    facts = [
        Fact(
            fact_id="F1", version=1, content="独立负责20+家客户技术支持",
            category="responsibility", status="extracted",
            source=FactSource(type="resume_source", source_id="SRC_GEN",
                              source_text="独立负责20+家客户技术支持", source_span="段落2:0-15"),
            created_at=utc_now(), updated_at=utc_now(),
        ),
        Fact(
            fact_id="F2", version=1, content="参与ERP/MES系统集成",
            category="responsibility", status="extracted",
            source=FactSource(type="resume_source", source_id="SRC_GEN",
                              source_text="参与ERP/MES系统集成", source_span="段落2:16-30"),
            created_at=utc_now(), updated_at=utc_now(),
        ),
    ]
    manager.save_extracted(facts, "TEST")
    if confirm:
        manager.confirm_batch(["F1", "F2"])
    jd = analyze_jd_basic("负责AI Agent设计与落地\n本科及以上学历", "JD_GEN", None)
    SourceRepository(db).save_jd(jd, "TEST", utc_now())
    return jd.jd_id


class GoodAdapter:
    def __init__(self):
        self.prompts: list[str] = []

    def generate(self, prompt, schema, **kwargs):
        self.prompts.append(prompt)
        assert schema is GenerationResult
        return GenerationResult(bullets=[
            GeneratedBullet(
                bullet_id="B1",
                text="独立负责20+家企业客户技术支持，参与ERP/MES系统集成。",
                claims=[
                    GeneratedClaim(claim_id="K1", subject="候选人", action="独立负责",
                                   object="客户技术支持", scope="20+家",
                                   responsibility_level="independent", fact_ids=["F1"]),
                    GeneratedClaim(claim_id="K2", subject="候选人", action="参与",
                                   object="ERP/MES系统集成",
                                   responsibility_level="participate", fact_ids=["F2"]),
                ],
            )
        ])


class BadAdapter:
    """每一轮都把"参与"拆成"独立负责"——确定性审计必须持续打回（C7）。"""

    def __init__(self):
        self.calls = 0

    def generate(self, prompt, schema, **kwargs):
        self.calls += 1
        return GenerationResult(bullets=[
            GeneratedBullet(
                bullet_id="B1",
                text="独立负责20+家企业客户技术支持，独立负责ERP/MES系统集成。",
                claims=[
                    GeneratedClaim(claim_id="K1", subject="候选人", action="独立负责",
                                   object="客户技术支持", scope="20+家",
                                   responsibility_level="independent", fact_ids=["F1"]),
                    GeneratedClaim(claim_id="K2", subject="候选人", action="独立负责",
                                   object="ERP/MES系统集成",
                                   responsibility_level="independent", fact_ids=["F2"]),
                ],
            )
        ])


class EmptyAdapter:
    def generate(self, prompt, schema, **kwargs):
        return GenerationResult(bullets=[])


def test_generation_binds_current_fact_versions(db):
    jd_id = _seed(db)
    outcome = generate_resume(db, GoodAdapter(), "TEST", jd_id, run_id="RUN1")
    assert outcome.resume.resume_version_id == "RV_RUN1_0"
    pairs = {(ref.fact_id, ref.version) for ref in outcome.resume.used_fact_versions}
    assert pairs == {("F1", 1), ("F2", 1)}
    # LLM 只给 fact_id，version 由引擎绑定
    for bullet in outcome.resume.bullets:
        for c in bullet.claims:
            assert all(ref.version == 1 for ref in c.fact_refs)
    assert outcome.audit_status == "deterministic_passed"
    assert outcome.claim_coverage_passed and outcome.fact_audit_passed


def test_generation_blocked_when_admissible_facts_missing(db):
    ProjectRepository(db)  # db fixture 已建项目
    adapter = GoodAdapter()
    with pytest.raises(ResumeForgeError) as excinfo:
        generate_resume(db, adapter, "TEST", "JD_X", run_id="RUN0")
    assert excinfo.value.code == "FACT_NOT_CONFIRMED"  # 无已确认事实（C2）


def test_repair_loop_capped_and_never_self_pass(db):
    jd_id = _seed(db)
    adapter = BadAdapter()
    outcome = generate_resume(db, adapter, "TEST", jd_id, run_id="RUNBAD")
    # 1 次初始 + 2 次修复 = 3 次调用（F9.2 上限）
    assert adapter.calls == 3
    assert outcome.audit_status == "blocked"  # C7：轮次耗尽不得置 PASS
    assert outcome.blocking_findings
    with pytest.raises(AuditCriticalError):
        export_resume(db, Path(db.path).parent / "exports", outcome.resume.resume_version_id)


def test_good_generation_exports(db):
    jd_id = _seed(db)
    outcome = generate_resume(db, GoodAdapter(), "TEST", jd_id, run_id="RUNOK")
    exports = Path(db.path).parent / "exports"
    result = export_resume(db, exports, outcome.resume.resume_version_id)
    assert result["status"] == "exported"
    md = Path(result["markdown"]).read_text(encoding="utf-8")
    js = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    assert "独立负责20+家企业客户技术支持" in md
    assert js["used_fact_versions"] == [
        {"fact_id": "F1", "version": 1}, {"fact_id": "F2", "version": 1}
    ]
    assert js["bullets"][0]["claims"][0]["fact_refs"][0]["version"] == 1
    assert "确认" in js["disclaimer"]  # C4 表述检查


def test_export_blocked_when_fact_rejected_after_generation(db):
    jd_id = _seed(db)
    outcome = generate_resume(db, GoodAdapter(), "TEST", jd_id, run_id="RUNREJ")
    FactManager(db).reject("F1")  # 生成后事实被否决 → 导出必须重新审计并阻断
    with pytest.raises(AuditCriticalError) as excinfo:
        export_resume(db, Path(db.path).parent / "exports", outcome.resume.resume_version_id)
    assert excinfo.value.context["findings"]


def test_generation_empty_result_raises(db):
    jd_id = _seed(db)
    with pytest.raises(ResumeForgeError):
        generate_resume(db, EmptyAdapter(), "TEST", jd_id, run_id="RUNEMPTY")


def test_prompt_contains_only_admissible_facts(db):
    jd_id = _seed(db)
    manager = FactManager(db)
    # 追加一条未确认事实，生成提示词中不得出现
    manager.save_extracted([
        Fact(fact_id="F9", version=1, content="虚构的未确认经历", category="responsibility",
             status="extracted",
             source=FactSource(type="resume_source", source_id="SRC_GEN",
                               source_text="未确认", source_span="段落2:0-3"),
             created_at=utc_now(), updated_at=utc_now()),
    ], "TEST")
    adapter = GoodAdapter()
    generate_resume(db, adapter, "TEST", jd_id, run_id="RUNP")
    assert "虚构的未确认经历" not in adapter.prompts[0]
    assert "F1" in adapter.prompts[0] and "F2" in adapter.prompts[0]

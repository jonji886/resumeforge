"""确定性提取门禁与零人工准入测试（C2'）。"""

from __future__ import annotations

import pytest

from app.audit.extract_gate import check_fact
from app.core.logging import utc_now
from app.domain.facts import Confirmation, Fact, FactSource
from app.services.fact_manager import FactManager
from tests.conftest import make_fact


def _fact_with(content: str, source_text: str, fact_id: str = "FACT_G") -> Fact:
    return Fact(
        fact_id=fact_id, version=1, content=content, category="responsibility",
        status="extracted",
        source=FactSource(type="resume_source", source_id="SRC_TEST",
                          source_text=source_text, source_span="段落1:0-30"),
        confirmation=Confirmation(), created_at=utc_now(), updated_at=utc_now(),
    )


class TestExtractGateRules:
    def test_clean_paraphrase_passes(self):
        r = check_fact("F1", "承接20+家企业客户的技术支持", "负责20+家客户的技术支持与联调")
        assert r.passed and r.violations == []

    def test_number_inflation_blocked(self):
        r = check_fact("F1", "承接40+家企业客户", "负责20+家客户的技术支持")
        assert not r.passed
        assert any("40+" in v for v in r.violations)

    def test_responsibility_escalation_blocked(self):
        r = check_fact("F1", "独立负责系统集成", "参与系统集成对接")
        assert not r.passed
        assert any("职责升级" in v for v in r.violations)

    def test_responsibility_de_escalation_passes(self):
        r = check_fact("F1", "参与客户技术支持", "独立负责20+家客户的技术支持")
        assert r.passed

    def test_chinese_number_equivalence_passes(self):
        r = check_fact("F1", "管理20人团队", "管理二十人技术团队")
        assert r.passed

    def test_fabricated_qualifier_blocked(self):
        r = check_fact("F1", "首个落地的RAG方案", "落地了RAG方案")
        assert not r.passed
        assert any("首个" in v for v in r.violations)

    def test_no_qualifier_in_content_no_requirement(self):
        r = check_fact("F1", "熟悉Python与Go", "熟练使用Python、Go、Rust")
        assert r.passed


class TestAutoAdmission:
    def test_import_auto_admits_clean_and_blocks_distorted(self, db):
        manager = FactManager(db)
        summary = manager.import_facts([
            _fact_with("负责20+家客户技术支持", "负责20+家客户技术支持", "FA"),
            _fact_with("独立主导50+家客户交付", "参与30+家客户交付对接", "FB"),
        ], "TEST")
        assert [x["fact_id"] for x in summary["auto_admitted"]] == ["FA"]
        assert [x["fact_id"] for x in summary["gate_blocked"]] == ["FB"]
        assert manager.show("FA").status == "auto_admitted"
        assert manager.show("FA").confirmation.method == "machine"
        assert manager.show("FB").status == "pending"
        assert manager.show("FB").confirmation.method is None
        # pending 不得进准入集合（C2'）
        assert {f.fact_id for f in manager.admissible_facts("TEST")} == {"FA"}
        assert summary["gate_blocked"][0]["violations"]

    def test_pending_fact_still_exportable_via_reject_only(self, db):
        manager = FactManager(db)
        manager.import_facts([
            _fact_with("独立主导50+家客户交付", "参与30+家客户交付对接", "FB"),
        ], "TEST")
        rejected = manager.reject("FB")
        assert rejected.status == "rejected"

    def test_update_and_regate_zero_touch_loop(self, db):
        """C8 零人工回路：pending → 用户修正 content → 机检通过自动准入。

        机检基准是来源材料全文（用户的修正说法必须有原始材料背书）：
        SRC_GATE 原文含"参与30+家客户交付对接"，修正到该口径即自动准入。
        """
        from app.services.resume_parser import build_resume_source
        from app.storage.repositories.source_repo import SourceRepository

        SourceRepository(db).save_resume(
            build_resume_source("SRC_GATE", "gate.md", "md",
                                "参与30+家客户交付对接，配合完成系统上线。"),
            "TEST", utc_now())
        manager = FactManager(db)
        manager.import_facts([
            _fact_with("独立主导50+家客户交付", "参与30+家客户交付对接", "FB"),
        ], "TEST")
        assert manager.show("FB").status == "pending"

        # 修正到与原始材料一致的口径 → 新版本机检通过 → 自动准入，无需 confirm
        updated, violations = manager.update_and_regate(
            "FB", "参与30+家客户交付对接",
            FactSource(type="user_confirmation", source_id="SRC_GATE",
                       source_text="用户更正：实际是参与不是独立主导", source_span="口头修正"))
        assert violations == []
        assert updated.version == 2
        assert updated.status == "auto_admitted"
        assert updated.confirmation.method == "machine"

        # 修正说法在原始材料中无依据（数字对不上）→ pending + 违规原因
        still_bad, violations = manager.update_and_regate(
            "FB", "独立主导80+家客户交付",
            FactSource(type="user_confirmation", source_id="SRC_GATE",
                       source_text="用户坚持", source_span="口头修正"))
        assert still_bad.status == "pending"
        assert violations

        # 无来源材料可查时回退 source_text 基准（note 本身作为依据）
        fallback, violations = manager.update_and_regate(
            "FB", "参与交付对接",
            FactSource(type="user_confirmation", source_id="SRC_MISSING",
                       source_text="参与30+家客户交付对接", source_span="口头修正"))
        assert fallback.status == "auto_admitted" and violations == []

    def test_manual_confirm_path_still_works(self, db):
        """人工路径保留：pending 事实仍可被用户显式 confirm（覆盖机检结论）。"""
        manager = FactManager(db)
        manager.import_facts([
            _fact_with("独立主导50+家客户交付", "参与30+家客户交付对接", "FB"),
        ], "TEST")
        confirmed = manager.confirm("FB")
        assert confirmed.status == "confirmed"
        assert confirmed.confirmation.method == "individual"

"""事实状态与准入规则测试（C2/C4/C5）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.errors import FACT_NOT_CONFIRMED, FactNotConfirmedError, ResumeForgeError
from app.core.logging import utc_now
from app.domain.facts import Confirmation, Fact, FactSource, assert_admissible, can_transition
from app.services.fact_manager import FactManager
from tests.conftest import make_fact

APP_DIR = Path(__file__).resolve().parents[2] / "app"


def test_extracted_fact_cannot_enter_resume():
    fact = make_fact("参与客户支持", "参与客户支持")
    with pytest.raises(FactNotConfirmedError) as exc:
        assert_admissible(fact)
    assert exc.value.code == FACT_NOT_CONFIRMED


def test_individual_and_batch_confirmation(db):
    manager = FactManager(db)
    manager.save_extracted([make_fact("参与客户支持", "参与客户支持")], "TEST")
    confirmed = manager.confirm("FACT_001")
    assert confirmed.status == "confirmed"
    assert confirmed.confirmation.method == "individual"
    assert confirmed.confirmation.confirmed_content_version == 1

    manager.save_extracted([make_fact("熟悉Python", "熟悉Python", "FACT_002")], "TEST")
    batched = manager.confirm_batch(["FACT_002"])
    assert batched[0].status == "batch_confirmed"
    assert batched[0].confirmation.method == "batch"


def test_confirmation_is_idempotent(db):
    manager = FactManager(db)
    manager.save_extracted([make_fact("参与客户支持", "参与客户支持")], "TEST")
    first = manager.confirm("FACT_001")
    second = manager.confirm("FACT_001")
    assert first.confirmation.confirmed_at == second.confirmation.confirmed_at


def test_inferred_fact_can_never_be_confirmed():
    assert can_transition("inferred", "confirmed") is False
    assert can_transition("extracted", "confirmed") is True
    with pytest.raises(ValidationError):
        Fact(
            fact_id="FACT_X",
            content="模型推断的经验",
            category="work_experience",
            status="inferred",
            source=FactSource(type="resume_source", source_id="SRC", source_text=""),
            confirmation=Confirmation(method="individual", confirmed_at=utc_now(), confirmed_content_version=1),
            created_at=utc_now(),
            updated_at=utc_now(),
        )


def test_rejected_fact_cannot_be_revived(db):
    manager = FactManager(db)
    manager.save_extracted([make_fact("参与客户支持", "参与客户支持")], "TEST")
    manager.reject("FACT_001")
    assert manager.list_facts("TEST") == []
    assert manager.show("FACT_001").status == "rejected"
    with pytest.raises(ResumeForgeError):
        manager.update_content("FACT_001", "独立负责客户支持", manager.show("FACT_001").source)


def test_confirmation_is_not_objective_proof():
    fact = Fact(
        fact_id="FACT_Y",
        content="用户自述参与交付",
        category="responsibility",
        status="confirmed",
        source=FactSource(type="user_confirmation", source_id="SRC", source_text="我参与了交付"),
        evidence_refs=[],
        confirmation=Confirmation(method="individual", confirmed_at=utc_now(), confirmed_content_version=1),
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    assert fact.status == "confirmed"
    assert fact.evidence_refs == []
    assert fact.source.type == "user_confirmation"


def test_no_confidence_to_status_write_path():
    """守卫意图（2026-12-05 收窄）：禁止用 confidence 概率信号驱动状态提升。

    原禁令还包含 auto_confirm 字面量（当时禁止一切自动准入）；C2' 修订后
    自动准入的唯一合法依据是 extract_gate 确定性机检，与 confidence 无关，
    故 confidence 相关禁令保留、auto_confirm 禁令移除（见 app/domain/facts.py docstring）。
    """
    forbidden = ("confidence >", "if confidence")
    offenders = []
    for path in APP_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if any(token in text for token in forbidden):
            offenders.append(str(path))
    assert offenders == []


def test_auto_admitted_requires_machine_confirmation():
    """auto_admitted 必须携带 method=machine 的确认记录，否则状态机拒绝构造。"""
    with pytest.raises(ValidationError):
        Fact(
            fact_id="FACT_Z", version=1, content="x", category="responsibility",
            status="auto_admitted",
            source=FactSource(type="resume_source", source_id="SRC", source_text="x"),
            confirmation=Confirmation(method="individual", confirmed_at=utc_now(),
                                      confirmed_content_version=1),
            created_at=utc_now(), updated_at=utc_now(),
        )
    fact = Fact(
        fact_id="FACT_Z", version=1, content="x", category="responsibility",
        status="auto_admitted",
        source=FactSource(type="resume_source", source_id="SRC", source_text="x"),
        confirmation=Confirmation(method="machine", confirmed_at=utc_now(),
                                  confirmed_content_version=1),
        created_at=utc_now(), updated_at=utc_now(),
    )
    assert fact.admissible  # 准入集合包含 auto_admitted
    assert can_transition("auto_admitted", "rejected") is True
    assert can_transition("auto_admitted", "confirmed") is False


def test_report_wording_never_claims_verified_true():
    offenders = []
    for path in list(APP_DIR.rglob("*.py")) + list(APP_DIR.parent.joinpath("skills").rglob("*.md")):
        if "已验证真实" in path.read_text(encoding="utf-8"):
            offenders.append(str(path))
    assert offenders == []

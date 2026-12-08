"""事实版本不可覆盖与历史简历绑定测试（C3）。"""

from __future__ import annotations

import pytest

from app.core.errors import FactNotConfirmedError
from app.core.logging import utc_now
from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import FactRef, FactSource
from app.domain.jd import JDSource
from app.services.fact_manager import FactManager
from app.storage.repositories import ResumeRepository, SourceRepository
from tests.conftest import make_fact


def test_content_change_creates_new_version_and_keeps_history(db):
    manager = FactManager(db)
    manager.save_extracted([make_fact("参与客户支持", "参与客户支持")], "TEST")
    manager.confirm("FACT_001")

    updated = manager.update_content(
        "FACT_001",
        "独立负责客户支持",
        FactSource(type="user_confirmation", source_id="SRC_TEST", source_text="独立负责", source_span="用户补充"),
    )
    assert updated.version == 2
    assert updated.supersedes == 1
    assert updated.status == "extracted"

    old = manager.show("FACT_001", 1)
    assert old.content == "参与客户支持"
    assert old.status == "confirmed"
    assert old.confirmation.method == "individual"
    assert manager.show("FACT_001").version == 2


def test_historical_resume_stays_bound_to_old_fact_version(db):
    SourceRepository(db).save_jd(
        JDSource(jd_id="JD_TEST", raw_text="职责：客户支持"),
        "TEST",
        utc_now(),
    )
    manager = FactManager(db)
    manager.save_extracted([make_fact("参与客户支持", "参与客户支持")], "TEST")
    manager.confirm("FACT_001")

    ref_v1 = FactRef(fact_id="FACT_001", version=1)
    version = ResumeVersion(
        resume_version_id="RV_TEST",
        target_jd_id="JD_TEST",
        used_fact_versions=[ref_v1],
        generated_at=utc_now(),
        bullets=[
            ResumeBullet(
                bullet_id="BULLET_TEST",
                text="参与客户支持",
                claims=[
                    Claim(
                        claim_id="CLAIM_TEST",
                        bullet_id="BULLET_TEST",
                        subject="候选人",
                        action="参与",
                        object="客户支持",
                        fact_refs=[ref_v1],
                    )
                ],
            )
        ],
    )
    ResumeRepository(db).save(version, "TEST")

    manager.update_content(
        "FACT_001", "独立负责客户支持",
        FactSource(type="user_confirmation", source_id="SRC_TEST", source_text="独立负责", source_span="用户补充"),
    )

    stored = ResumeRepository(db).get("RV_TEST")
    assert stored is not None
    assert stored.used_fact_versions[0].version == 1
    assert stored.bullets[0].claims[0].fact_refs[0].version == 1
    assert manager.assert_admissible([ref_v1])[0].content == "参与客户支持"
    with pytest.raises(FactNotConfirmedError):
        manager.assert_admissible([FactRef(fact_id="FACT_001", version=2)])


def test_rejected_fact_version_is_filtered_from_lists(db):
    manager = FactManager(db)
    manager.save_extracted([make_fact("参与客户支持", "参与客户支持")], "TEST")
    manager.reject("FACT_001")
    assert manager.list_facts("TEST", include_rejected=False) == []
    assert len(manager.list_facts("TEST", include_rejected=True)) == 1

"""SQLite 约束测试（PRD 6.3）。"""

from __future__ import annotations

import sqlite3

import pytest
from pydantic import ValidationError

from app.core.logging import utc_now
from app.domain.facts import Confirmation, Fact, FactSource
from app.storage.repositories import FactRepository
from tests.conftest import make_fact


def test_foreign_keys_are_enabled(db):
    with db.connection() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO claim_fact_links (claim_id, fact_id, fact_version) VALUES (?, ?, ?)",
                ("CLAIM_X", "NOT_EXIST", 1),
            )


def test_fact_version_unique_constraint(db):
    repo = FactRepository(db)
    repo.save_new(make_fact("负责客户支持", "负责客户支持"), "TEST")
    with pytest.raises(sqlite3.IntegrityError):
        repo.save_new(make_fact("负责客户支持", "负责客户支持"), "TEST")


def test_claim_fact_link_unique_constraint(db):
    FactRepository(db).save_new(make_fact("负责客户支持", "负责客户支持"), "TEST")
    with db.connection() as connection:
        connection.execute(
            """INSERT INTO claims (claim_id, bullet_id, subject, action, object_name, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ("C1", "B1", "候选人", "负责", "客户支持", utc_now()),
        )
        connection.execute(
            "INSERT INTO claim_fact_links (claim_id, fact_id, fact_version) VALUES (?, ?, ?)",
            ("C1", "FACT_001", 1),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO claim_fact_links (claim_id, fact_id, fact_version) VALUES (?, ?, ?)",
                ("C1", "FACT_001", 1),
            )


def test_illegal_fact_example_is_rejected_by_model():
    with pytest.raises(ValidationError):
        Fact(
            fact_id="F_BAD",
            content="独立负责交付",
            category="responsibility",
            status="confirmed",
            source=FactSource(type="resume_source", source_id="SRC", source_text="参与交付"),
            confirmation=Confirmation(),
            created_at=utc_now(),
            updated_at=utc_now(),
        )

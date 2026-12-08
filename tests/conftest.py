"""测试公共夹具。所有数据写在 pytest 临时目录，不碰真实个人数据。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.logging import utc_now
from app.domain.facts import Confirmation, Fact, FactSource
from app.domain.sources import ResumeSource
from app.services.resume_parser import build_resume_source
from app.storage.database import Database
from app.storage.repositories.project_repo import ProjectRepository
from app.storage.repositories.source_repo import SourceRepository

FIXTURES = Path(__file__).with_name("fixtures")


@pytest.fixture(autouse=True)
def _isolate_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """每个测试独立 data_dir：提取缓存等副作用绝不落进真实 data/。"""
    from app.core.config import get_settings

    monkeypatch.setenv("RESUMEFORGE_DATA_DIR", str(tmp_path / "rf-data"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "test.db")
    database.initialize()
    ProjectRepository(database).ensure("TEST", "测试项目", utc_now())
    SourceRepository(database).save_resume(
        build_resume_source("SRC_TEST", "resume.md", "md", "负责客户技术支持"),
        "TEST",
        utc_now(),
    )
    return database


@pytest.fixture
def source() -> ResumeSource:
    text = "独立负责20+家客户的技术支持，参与ERP/MES系统集成。"
    return build_resume_source("SRC_TEST", "resume.md", "md", text)


def make_fact(
    content: str,
    source_text: str,
    fact_id: str = "FACT_001",
    status: str = "extracted",
    confirmation: Confirmation | None = None,
) -> Fact:
    return Fact(
        fact_id=fact_id,
        version=1,
        content=content,
        category="responsibility",
        status=status,  # type: ignore[arg-type]
        source=FactSource(
            type="resume_source",
            source_id="SRC_TEST",
            source_text=source_text,
            source_span="字符:0-30",
        ),
        confirmation=confirmation or Confirmation(),
        created_at=utc_now(),
        updated_at=utc_now(),
    )


def load_extraction_fixtures() -> list[dict]:
    folder = FIXTURES / "extraction_adversarial"
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.json"))]

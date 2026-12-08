"""CLI 独立入口测试（F11）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.cli.commands import main
from app.core.config import get_settings


@pytest.fixture
def isolated_data(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("RESUMEFORGE_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    yield tmp_path / "data"
    get_settings.cache_clear()


def test_analyze_jd_and_facts_list(isolated_data: Path, capsys):
    jd = isolated_data.parent / "jd.md"
    jd.write_text("本科及以上学历\n负责AI Agent设计与落地\n有FDE经验优先", encoding="utf-8")

    assert main(["analyze-jd", str(jd)]) == 0
    assert '"requirement_count": 3' in capsys.readouterr().out

    assert main(["facts", "list"]) == 0
    assert '"facts": []' in capsys.readouterr().out

    assert main(["status"]) == 0
    assert '"phase": "Phase 2"' in capsys.readouterr().out


def test_phase2_requires_jd_and_errors_cleanly(isolated_data: Path, capsys):
    """gaps/resume 已实现但缺 JD 时应显式失败，不是崩溃或假成功。"""
    assert main(["gaps", "--jd", "JD_MISSING"]) == 1
    assert '"status": "error"' in capsys.readouterr().out
    assert main(["resume", "generate", "--jd", "JD_MISSING"]) == 1
    assert '"status": "error"' in capsys.readouterr().out


def test_phase3_report_still_not_implemented(isolated_data: Path, capsys):
    # 简历版本不存在时导出应显式报错（静态 HTML 报告属 Phase 3）
    assert main(["report", "export", "RV_NONEXIST"]) == 1
    assert '"status": "error"' in capsys.readouterr().out


def test_generate_export_end_to_end(isolated_data: Path, capsys, monkeypatch):
    """CLI 全链路：analyze-jd → confirm → generate → export（fake LLM）。"""
    import json as _json

    from app.llm.schemas.generation import GeneratedBullet, GeneratedClaim, GenerationResult
    from app.services.jd_analyzer import analyze_jd_basic
    from app.storage.database import Database
    from app.storage.repositories.project_repo import ProjectRepository
    from app.storage.repositories.source_repo import SourceRepository
    from app.core.logging import utc_now
    from app.core.errors import AuditCriticalError
    from app.services.exporter import export_resume

    # 直接给引擎种数据（analyze-resume 需要真实 LLM，这里模拟其结果）
    db = Database(isolated_data / "database" / "resumeforge.db")
    db.initialize()
    ProjectRepository(db).ensure("default", "default", utc_now())
    from app.services.resume_parser import build_resume_source
    SourceRepository(db).save_resume(
        build_resume_source("SRC_E2E", "resume.md", "md",
                            "张三\n手机：13800001111\n独立负责20+家客户技术支持，参与ERP/MES系统集成。"),
        "default", utc_now(),
    )
    from app.services.fact_manager import FactManager
    from app.domain.facts import Fact, FactSource
    manager = FactManager(db)
    manager.save_extracted([
        Fact(fact_id="F1", version=1, content="独立负责20+家客户技术支持",
             category="responsibility", status="extracted",
             source=FactSource(type="resume_source", source_id="SRC_E2E",
                               source_text="独立负责20+家客户技术支持", source_span="段落1:0-15"),
             created_at=utc_now(), updated_at=utc_now()),
        Fact(fact_id="F2", version=1, content="参与ERP/MES系统集成",
             category="responsibility", status="extracted",
             source=FactSource(type="resume_source", source_id="SRC_E2E",
                               source_text="参与ERP/MES系统集成", source_span="段落1:16-30"),
             created_at=utc_now(), updated_at=utc_now()),
    ], "default")
    jd = analyze_jd_basic("负责AI Agent设计\n本科及以上学历", "JD_E2E", None)
    SourceRepository(db).save_jd(jd, "default", utc_now())

    class FakeGen:
        def __init__(self, settings=None):
            pass

        def generate(self, prompt, schema, **kwargs):
            assert schema is GenerationResult
            return GenerationResult(bullets=[GeneratedBullet(
                bullet_id="B1",
                text="独立负责20+家企业客户技术支持，参与ERP/MES系统集成。",
                claims=[
                    GeneratedClaim(claim_id="K1", subject="候选人", action="独立负责",
                                   object="客户技术支持", scope="20+家",
                                   responsibility_level="independent", fact_ids=["F1"]),
                    GeneratedClaim(claim_id="K2", subject="候选人", action="参与",
                                   object="ERP/MES系统集成",
                                   responsibility_level="participate", fact_ids=["F2"]),
                ])])

    monkeypatch.setattr("app.cli.commands.LLMAdapter", FakeGen)

    assert main(["facts", "confirm", "--batch"]) == 0
    capsys.readouterr()
    assert main(["resume", "generate", "--jd", "JD_E2E", "--run-id", "RUNE2E"]) == 0
    out = _json.loads(capsys.readouterr().out)
    assert out["audit_status"] == "deterministic_passed"
    rv_id = out["resume_version_id"]

    # audit run 对同一版本再查（确定性审计幂等，C9）
    assert main(["audit", "run", rv_id]) == 0
    assert '"passed": true' in capsys.readouterr().out

    # gaps 输出结构化缺口
    assert main(["gaps", "--jd", "JD_E2E"]) == 0
    gaps_out = _json.loads(capsys.readouterr().out)
    assert "gap_count" in gaps_out and "note" in gaps_out

    # 导出走引擎路径（CLI export 命令内部复用同一校验）
    assert main(["report", "export", rv_id]) == 0
    exported = _json.loads(capsys.readouterr().out)
    assert exported["status"] == "exported"
    md = Path(exported["markdown"]).read_text(encoding="utf-8")
    assert "独立负责20+家企业客户技术支持" in md


def test_markdown_headings_are_not_jd_requirements(isolated_data: Path, capsys):
    """真实模型实测暴露：MD 标题被当成岗位要求会污染 gaps 分母。"""
    jd = isolated_data.parent / "jd_headings.md"
    jd.write_text(
        "# 技术支持工程师\n## 岗位职责\n负责问题排查\n必须：熟悉 Linux\n优先：Python 脚本",
        encoding="utf-8",
    )
    assert main(["analyze-jd", str(jd)]) == 0
    out = capsys.readouterr().out
    assert '"requirement_count": 3' in out
    assert "技术支持工程师" not in out

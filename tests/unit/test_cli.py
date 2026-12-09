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

    from app.llm.schemas.generation import GeneratedBullet, GenerationResult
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
                fact_ids=["F1", "F2"],
            )])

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
    assert main(["report", "export", rv_id,
                 "--approve", "用户确认：已核对 diff"]) == 0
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


def test_interview_build_next_answer_roundtrip(isolated_data: Path, tmp_path: Path,
                                               capsys, monkeypatch):
    """追问会话 CLI：build → next（含进度与示例）→ answer（原文分类）→ progress。"""
    import json as _json

    from app.services.jd_analyzer import analyze_jd_basic
    from app.storage.database import Database
    from app.storage.repositories.project_repo import ProjectRepository
    from app.storage.repositories.source_repo import SourceRepository
    from app.core.logging import utc_now

    # 会话文件写用户数据目录，测试必须隔离，禁止污染真实 ~/.resumeforge
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))

    db = Database(isolated_data / "database" / "resumeforge.db")
    db.initialize()
    ProjectRepository(db).ensure("default", "default", utc_now())
    jd = analyze_jd_basic("负责AI Agent设计与落地\n本科及以上学历", "JD_IV", None)
    SourceRepository(db).save_jd(jd, "default", utc_now())

    assert main(["interview", "build", "--jd", "JD_IV"]) == 0
    built = _json.loads(capsys.readouterr().out)
    session_id = built["session_id"]
    assert built["total_questions"] >= 1
    assert built["progress"]["pending"] == built["total_questions"]

    assert main(["interview", "next", "--session", session_id]) == 0
    nxt = _json.loads(capsys.readouterr().out)
    question = nxt["question"]
    assert question["example_answer"], "P1：问题卡数据必须带好答案示例"
    assert question["gap_type"]
    assert "current_round" in nxt["progress"]

    qid = question["question_id"]
    assert main(["interview", "answer", "--session", session_id,
                 "--question", qid, "--text", "没有相关经历"]) == 0
    answered = _json.loads(capsys.readouterr().out)
    assert answered["status"] == "denied"
    assert "未入库" in answered["next_action"]

    assert main(["interview", "progress", "--session", session_id]) == 0
    prog = _json.loads(capsys.readouterr().out)
    assert prog["questions"][0]["question_id"] == qid
    assert prog["questions"][0]["status"] == "denied"

    # 未知会话显式报错，不崩溃
    assert main(["interview", "next", "--session", "IVS_NOPE"]) == 1
    assert '"status": "error"' in capsys.readouterr().out


def test_pipeline_needs_confirmation_then_reuse(isolated_data: Path, tmp_path: Path,
                                                capsys, monkeypatch):
    """A1：pipeline 一键导入 + R2 缓存确认短路 + 带 id 复用重跑（全程零 LLM）。"""
    import json as _json

    from app.core.logging import utc_now
    from app.domain.facts import Fact, FactSource
    from app.services.jd_analyzer import analyze_jd_basic
    from app.services.resume_parser import build_resume_source
    from app.services.fact_manager import FactManager
    from app.storage.database import Database
    from app.storage.repositories.project_repo import ProjectRepository
    from app.storage.repositories.source_repo import SourceRepository

    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))

    resume_text = "负责客户技术问题排查与闭环\n具备大模型PoC经验"
    jd_text = "负责客户技术问题排查与闭环\n必须：具备 K8s 生产环境运维经验"
    rfile, jfile = tmp_path / "r.md", tmp_path / "j.md"
    rfile.write_text(resume_text, encoding="utf-8")
    jfile.write_text(jd_text, encoding="utf-8")

    db = Database(isolated_data / "database" / "resumeforge.db")
    db.initialize()
    ProjectRepository(db).ensure("default", "default", utc_now())
    SourceRepository(db).save_resume(
        build_resume_source("SRC_OLD", "old.md", "md", resume_text), "default", utc_now())
    SourceRepository(db).save_jd(
        analyze_jd_basic(jd_text, "JD_OLD", None), "default", utc_now())
    FactManager(db).import_facts([Fact(
        fact_id="F_OLD", version=1, content="负责客户技术问题排查与闭环",
        category="responsibility", status="extracted",
        source=FactSource(type="resume_source", source_id="SRC_OLD",
                          source_text="负责客户技术问题排查与闭环", source_span="段落1:0-12"),
        created_at=utc_now(), updated_at=utc_now())], "default")

    # 不带确认 id → 两材料都命中哈希，一次性 needs_confirmation，零 LLM 调用
    assert main(["pipeline", "--resume", str(rfile), "--jd", str(jfile)]) == 0
    out = _json.loads(capsys.readouterr().out)
    assert out["status"] == "needs_confirmation"
    assert out["needs_confirmation"]["resume"]["source_id"] == "SRC_OLD"
    assert out["needs_confirmation"]["jd"]["jd_id"] == "JD_OLD"
    assert "--resume-id SRC_OLD" in out["next_action"]

    # 用户确认沿用 → 带 id 重跑，直接出缺口与会话
    assert main(["pipeline", "--resume", str(rfile), "--jd", str(jfile),
                 "--resume-id", "SRC_OLD", "--jd-id", "JD_OLD"]) == 0
    out = _json.loads(capsys.readouterr().out)
    assert out["status"] in {"ready", "no_gaps"}
    assert out["resume"]["status"] == "reused"
    assert out["jd"]["jd_id"] == "JD_OLD"
    if out["status"] == "ready":
        assert out["session_id"] and out["gap_count"] >= 1


def test_pipeline_requires_material_files(isolated_data: Path, capsys):
    """pipeline 缺文件显式 FILE_NOT_FOUND，不进入 LLM。"""
    assert main(["pipeline", "--resume", "/nonexistent/r.md",
                 "--jd", "/nonexistent/j.md"]) == 1
    out = capsys.readouterr().out
    assert '"status": "error"' in out and "FILE_NOT_FOUND" in out


def test_report_html_command_removed(isolated_data: Path):
    """A4：report html 是陷阱命令，已从 CLI 移除（argparse 拒绝未知子命令）。"""
    with pytest.raises(SystemExit) as excinfo:
        main(["report", "html"])
    assert excinfo.value.code == 2


def test_interview_answer_batch_imports_facts(isolated_data: Path, tmp_path: Path,
                                              capsys, monkeypatch):
    """A2：answer-batch 批量记录并把 answered 项确定性入库（机检口径同导入）。"""
    import json as _json

    from app.core.logging import utc_now
    from app.services.jd_analyzer import analyze_jd_basic
    from app.storage.database import Database
    from app.storage.repositories.project_repo import ProjectRepository
    from app.storage.repositories.source_repo import SourceRepository

    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))
    db = Database(isolated_data / "database" / "resumeforge.db")
    db.initialize()
    ProjectRepository(db).ensure("default", "default", utc_now())
    jd = analyze_jd_basic("负责AI Agent设计与落地\n本科及以上学历", "JD_B", None)
    SourceRepository(db).save_jd(jd, "default", utc_now())

    assert main(["interview", "build", "--jd", "JD_B"]) == 0
    sid = _json.loads(capsys.readouterr().out)["session_id"]
    assert main(["interview", "questions", "--session", sid]) == 0
    batch = _json.loads(capsys.readouterr().out)["questions"]
    assert len(batch) >= 1 and all(q["example_answer"] for q in batch)

    answers = [
        {"question_id": batch[0]["question_id"],
         "answer": "我独立负责客户现场 AI Agent 需求调研与 PoC 交付"},
        {"question_id": batch[1]["question_id"], "answer": None},
    ]
    assert main(["interview", "answer-batch", "--session", sid,
                 "--json", _json.dumps(answers, ensure_ascii=False)]) == 0
    out = _json.loads(capsys.readouterr().out)
    first = out["results"][0]
    assert first["status"] == "answered"
    # 口述原文入库：source_text 逐字包含"独立"与"PoC"，锚点机检必然通过
    assert first["fact_status"] == "auto_admitted"
    assert out["results"][1]["status"] == "skipped"
    assert out["admissible_count"] >= 1

    # 非法 JSON 显式报错
    assert main(["interview", "answer-batch", "--session", sid, "--json", "not-json"]) == 1
    assert '"status": "error"' in capsys.readouterr().out


def test_verify_without_reviewer_blocks_export_and_audit(isolated_data: Path, capsys,
                                                         monkeypatch):
    """P0-1：请求了核验却没有裁判模型 → 明确阻断，绝不当作通过。"""
    import json as _json

    from app.core.logging import utc_now
    from app.domain.facts import Fact, FactSource
    from app.llm.schemas.generation import GeneratedBullet, GenerationResult
    from app.services.fact_manager import FactManager
    from app.services.jd_analyzer import analyze_jd_basic
    from app.services.resume_parser import build_resume_source
    from app.storage.database import Database
    from app.storage.repositories.project_repo import ProjectRepository
    from app.storage.repositories.source_repo import SourceRepository

    for key in ("RESUMEFORGE_REVIEWER_LLM_BASE_URL", "RESUMEFORGE_REVIEWER_LLM_API_KEY",
                "RESUMEFORGE_REVIEWER_LLM_MODEL"):
        monkeypatch.setenv(key, "")
    get_settings.cache_clear()

    db = Database(isolated_data / "database" / "resumeforge.db")
    db.initialize()
    ProjectRepository(db).ensure("default", "default", utc_now())
    SourceRepository(db).save_resume(
        build_resume_source("SRC_V", "resume.md", "md", "负责客户技术支持"), "default", utc_now())
    FactManager(db).save_extracted([Fact(
        fact_id="F1", version=1, content="负责客户技术支持", category="responsibility",
        status="extracted",
        source=FactSource(type="resume_source", source_id="SRC_V",
                          source_text="负责客户技术支持", source_span="段落1:0-8"),
        created_at=utc_now(), updated_at=utc_now())], "default")
    SourceRepository(db).save_jd(
        analyze_jd_basic("负责客户技术支持", "JD_V", None), "default", utc_now())

    class FakeGen:
        def __init__(self, settings=None):
            pass

        def generate(self, prompt, schema, **kwargs):
            return GenerationResult(bullets=[GeneratedBullet(
                bullet_id="B1", text="负责客户技术支持。", fact_ids=["F1"])])

    monkeypatch.setattr("app.cli.commands.LLMAdapter", FakeGen)
    assert main(["facts", "confirm", "--batch"]) == 0
    capsys.readouterr()
    assert main(["resume", "generate", "--jd", "JD_V", "--run-id", "RUNV"]) == 0
    rv_id = _json.loads(capsys.readouterr().out)["resume_version_id"]

    assert main(["audit", "run", rv_id, "--verify"]) == 3
    audited = _json.loads(capsys.readouterr().out)
    assert audited["audit_summary"]["claim_verification"]["status"] == "ERROR"
    assert any(g["gate"] == "claim_verification_error" for g in audited["gate_failures"])

    assert main(["report", "export", rv_id, "--verify",
                 "--approve", "用户确认：已核对 diff"]) == 4
    blocked = _json.loads(capsys.readouterr().out)
    assert blocked["status"] == "blocked"

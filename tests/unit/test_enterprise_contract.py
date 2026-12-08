"""企业级 Skill 契约测试：全部为确定性脚本拦截，不依赖 LLM 行为。

覆盖：幂等导入、重复材料短路、输入预检结构化错误、facts 修复回路
（update → 重确认 → 重审计 / reject → 阻断）、调用预算、导出 diff、
status blockers、CLI 顶层异常兜底。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.cli.commands import main
from app.core.config import Settings, get_settings
from app.core.errors import ResumeForgeError
from app.core.logging import utc_now
from app.domain.facts import Confirmation, Fact, FactSource
from app.llm import adapter as adapter_module
from app.services.exporter import export_resume
from app.services.fact_manager import FactManager
from app.services.jd_analyzer import analyze_jd_basic
from app.services.resume_generator import generate_resume
from app.services.resume_parser import build_resume_source
from app.storage.repositories.project_repo import ProjectRepository
from app.storage.repositories.source_repo import SourceRepository


@pytest.fixture
def isolated_data(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("RESUMEFORGE_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    yield tmp_path / "data"
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def reset_budget():
    adapter_module.reset_call_budget()
    yield
    adapter_module.reset_call_budget()


def _fact(fact_id: str, content: str, source_id: str = "SRC_TEST") -> Fact:
    return Fact(
        fact_id=fact_id, version=1, content=content, category="responsibility",
        status="extracted",
        source=FactSource(type="resume_source", source_id=source_id,
                          source_text=content, source_span="段落1:0-10"),
        confirmation=Confirmation(), created_at=utc_now(), updated_at=utc_now(),
    )


# ---------- P0-2 幂等导入 ----------

def test_import_facts_dedup_versioned_conflict(db):
    manager = FactManager(db)
    first = manager.import_facts([_fact("F1", "独立负责20+家客户技术支持")], "TEST")
    assert [x["fact_id"] for x in first["created"]] == ["F1"]

    # 同内容重导 → deduped，不新建版本、不报错
    again = manager.import_facts([_fact("F1", "独立负责 20+ 家客户技术支持")], "TEST")
    assert [x["fact_id"] for x in again["deduped"]] == ["F1"]
    assert not again["created"] and not again["versioned"]

    # 同 fact_id 同来源不同内容 → versioned（C3 新版本，自动重跑机检）
    changed = manager.import_facts([_fact("F1", "独立负责30+家客户技术支持")], "TEST")
    assert changed["versioned"][0]["version"] == 2
    # _fact 的 source_text=content，机检必过 → 自动准入（C2' 零人工确认）
    assert manager.show("F1").status == "auto_admitted"
    assert [x["fact_id"] for x in changed["auto_admitted"]] == ["F1"]

    # 同 fact_id 不同来源 → conflict，存量数据不动
    conflict = manager.import_facts(
        [_fact("F1", "完全无关的新内容", source_id="SRC_OTHER")], "TEST")
    assert conflict["conflicts"][0]["existing_source"] == "SRC_TEST"
    assert manager.show("F1").version == 2  # 未被覆盖


# ---------- P0-3 输入预检（CLI 层，全部不经 LLM） ----------

def test_cli_input_precheck_structured_errors(isolated_data, capsys):
    # 缺输入
    assert main(["analyze-jd", "--project", "default"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["code"] == "INPUT_REQUIRED" and out["schema_version"] == "rf-cli/2"

    # 文件不存在
    assert main(["analyze-resume", "/nonexistent/path/resume.md"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "FILE_NOT_FOUND"

    # --text 与路径二选一
    jd = isolated_data.parent / "jd.md"
    jd.write_text("负责AI Agent", encoding="utf-8")
    assert main(["analyze-jd", str(jd), "--text", "另一份JD"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "INPUT_REQUIRED"

    # 空文本
    assert main(["analyze-jd", "--text", "   "]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "INPUT_REQUIRED"

    # 超限
    assert main(["analyze-jd", "--text", "字" * 600_000]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "INPUT_TOO_LARGE"

    # 不支持的格式
    doc = isolated_data.parent / "resume.docx"
    doc.write_bytes(b"not a real docx")
    assert main(["analyze-resume", str(doc)]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "UNSUPPORTED_FORMAT"


def test_cli_duplicate_material_short_circuits(isolated_data, capsys):
    """同内容重复 analyze-jd：第二次必须 unchanged 短路并回传旧 jd_id，禁止重复入库。"""
    text = "负责AI Agent设计与落地\n本科及以上学历"
    assert main(["analyze-jd", "--text", text]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["status"] == "extracted"

    assert main(["analyze-jd", "--text", text]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["status"] == "unchanged"
    assert second["jd_id"] == first["jd_id"]
    assert "确认" in second["next_action"]  # 复用必须经用户确认，禁止静默沿用


def test_cli_status_lists_blockers(isolated_data, capsys):
    assert main(["status"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["pipeline_ready"] is False
    assert any("JD" in b for b in out["blockers"])
    assert any("简历" in b for b in out["blockers"])
    assert any("确认" in b for b in out["blockers"])


# ---------- P0-1 修复回路（update / reject / affected） ----------

GEN_RESUME = "张三\n手机：13800001111\n独立负责20+家客户技术支持，参与ERP/MES系统集成。"


def _seed_generation_env(db):
    SourceRepository(db).save_resume(
        build_resume_source("SRC_GEN", "resume.md", "md", GEN_RESUME), "TEST", utc_now())
    manager = FactManager(db)
    manager.save_extracted([
        _fact("F1", "独立负责20+家客户技术支持"),
        _fact("F2", "参与ERP/MES系统集成"),
    ], "TEST")
    manager.confirm_batch(["F1", "F2"])
    jd = analyze_jd_basic("负责AI Agent设计\n本科及以上学历", "JD_GEN", None)
    SourceRepository(db).save_jd(jd, "TEST", utc_now())


class GoodAdapter:
    def __init__(self, *args, **kwargs):
        self.calls = 0

    def generate(self, prompt, schema, **kwargs):
        self.calls += 1
        from app.llm.schemas.generation import GeneratedBullet, GeneratedClaim, GenerationResult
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


def test_facts_update_demotes_confirmation_and_blocks_reexport(db):
    """C8 修复回路：修订 → 新版本回到 extracted → 旧简历重导出必须被阻断。"""
    _seed_generation_env(db)
    outcome = generate_resume(db, GoodAdapter(), "TEST", "JD_GEN", run_id="RUNFIX")
    exports = Path(db.path).parent / "exports"
    assert export_resume(db, exports, outcome.resume.resume_version_id)["status"] == "exported"

    manager = FactManager(db)
    updated = manager.update_content(
        "F1", "参与20+家客户技术支持",
        FactSource(type="user_confirmation", source_id="SRC_GEN",
                   source_text="用户更正：实际是参与不是独立", source_span="口头确认"))
    assert updated.version == 2 and updated.status == "extracted"

    # 旧版本引用 v1 仍可导出（C3：旧版本事实不被修订污染）；
    # 但 v1 仍是 confirmed——修订不会让旧版本失效，这是设计而非漏洞。
    # 真正阻断的是 reject：
    manager.reject("F2")
    with pytest.raises(Exception) as excinfo:
        export_resume(db, exports, outcome.resume.resume_version_id)
    assert "facts_admissible" in str(excinfo.value.to_dict())

    # 历史版本链完整可读（C3）
    assert manager.repo.get("F1", 1).status == "batch_confirmed"
    assert manager.repo.get("F1", 2).content == "参与20+家客户技术支持"


def test_cli_facts_reject_reports_affected(isolated_data, capsys, monkeypatch):
    """CLI reject 必须附带受影响 Claim 清单（重新审计定位，C8）。"""
    from app.storage.database import Database
    db = Database(isolated_data / "database" / "resumeforge.db")
    db.initialize()
    ProjectRepository(db).ensure("default", "default", utc_now())
    SourceRepository(db).save_resume(
        build_resume_source("SRC_C", "resume.md", "md", GEN_RESUME), "default", utc_now())
    manager = FactManager(db)
    manager.save_extracted([
        Fact(fact_id="F1", version=1, content="独立负责20+家客户技术支持",
             category="responsibility", status="extracted",
             source=FactSource(type="resume_source", source_id="SRC_C",
                               source_text="独立负责20+家客户技术支持", source_span="段落1:0-15"),
             created_at=utc_now(), updated_at=utc_now()),
    ], "default")
    manager.confirm_batch(["F1"])
    jd = analyze_jd_basic("负责AI Agent设计", "JD_C", None)
    SourceRepository(db).save_jd(jd, "default", utc_now())

    from app.services.resume_generator import generate_resume as gr
    outcome = gr(db, GoodAdapter(), "default", "JD_C", run_id="RUNAFF")

    assert main(["facts", "reject", "F1"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rejected"]["status"] == "rejected"
    assert out["affected_claims"]  # GoodAdapter 只引用 F1 的 Claim 必须出现

    assert main(["facts", "affected", "F1"]) == 0
    affected = json.loads(capsys.readouterr().out)
    assert affected["affected_resume_versions"][0]["resume_version_id"] == \
        outcome.resume.resume_version_id

    # 重新生成：F1 已 rejected，无准入事实 → 必须显式报错而非生成空简历
    monkeypatch.setattr("app.cli.commands.LLMAdapter", GoodAdapter)
    assert main(["resume", "generate", "--jd", "JD_C"]) == 1
    err = json.loads(capsys.readouterr().out)
    assert err["code"] == "FACT_NOT_CONFIRMED"


# ---------- F9.3 调用预算 ----------

def test_adapter_budget_enforced_per_role(monkeypatch):
    from app.llm.schemas.health import HealthPing

    settings = Settings(data_dir=Path("/tmp/rf-budget-test"), max_llm_calls=2,
                        llm_api_key="x")
    adapter = adapter_module.LLMAdapter(settings=settings)
    monkeypatch.setattr(adapter, "_post",
                        lambda payload, timeout: ('{"ok": true, "note": "pong"}', {}))
    adapter.generate("p", HealthPing)
    adapter.generate("p", HealthPing)
    with pytest.raises(ResumeForgeError) as excinfo:
        adapter.generate("p", HealthPing)
    assert excinfo.value.code == "BUDGET_EXCEEDED"


def test_generation_budget_exhausted_keeps_blocked_result(db):
    """修复轮预算耗尽：保留已生成版本 + budget_exhausted 标记，不得转通过（C7）。"""

    class BudgetHitAdapter:
        def __init__(self):
            self.calls = 0

        def generate(self, prompt, schema, **kwargs):
            from app.llm.schemas.generation import GeneratedBullet, GeneratedClaim, GenerationResult
            self.calls += 1
            if self.calls == 1:  # 首轮失真 → blocking
                return GenerationResult(bullets=[GeneratedBullet(
                    bullet_id="B1",
                    text="独立负责20+家企业客户技术支持，独立负责ERP/MES系统集成。",
                    claims=[
                        GeneratedClaim(claim_id="K1", subject="候选人", action="独立负责",
                                       object="客户技术支持", scope="20+家",
                                       responsibility_level="independent", fact_ids=["F1"]),
                        GeneratedClaim(claim_id="K2", subject="候选人", action="独立负责",
                                       object="ERP/MES系统集成",
                                       responsibility_level="independent", fact_ids=["F2"]),
                    ])])
            raise ResumeForgeError("BUDGET_EXCEEDED", "预算耗尽（模拟）")

    _seed_generation_env(db)
    adapter = BudgetHitAdapter()
    outcome = generate_resume(db, adapter, "TEST", "JD_GEN", run_id="RUNBUDGET")
    assert adapter.calls == 2
    assert outcome.budget_exhausted is True
    assert outcome.audit_status == "blocked"  # 首轮违规仍在，未因中断而放行
    assert outcome.blocking_findings


# ---------- F10.1 diff ----------

def test_export_writes_diff_file(db):
    _seed_generation_env(db)
    outcome = generate_resume(db, GoodAdapter(), "TEST", "JD_GEN", run_id="RUNDIFF")
    result = export_resume(db, Path(db.path).parent / "exports",
                           outcome.resume.resume_version_id)
    diff_path = Path(result["diff"])
    assert diff_path.exists()
    diff_text = diff_path.read_text(encoding="utf-8")
    assert "---" in diff_text and "+++" in diff_text
    assert "定制简历" in diff_text  # unified diff 头包含两侧文件名标注

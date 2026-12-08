"""工作流状态机：断点恢复、幂等与失败不静默。"""

from __future__ import annotations

from pathlib import Path

from app.core.errors import SCHEMA_ERROR, ResumeForgeError
from app.llm.schemas.extraction import ExtractionResult, ExtractedFact
from app.services.fact_manager import FactManager
from app.workflow.engine import WorkflowEngine
from app.workflow.nodes import build_phase1_nodes

RESUME_TEXT = "独立负责20+家客户的技术支持，参与ERP/MES系统集成。"
JD_TEXT = "本科及以上学历\n负责AI Agent设计与落地"


class FakeAdapter:
    def __init__(self, fail: bool = False):
        self.calls = 0
        self.fail = fail

    def generate(self, prompt, schema, **kwargs):
        self.calls += 1
        if self.fail:
            raise ResumeForgeError(SCHEMA_ERROR, "模型输出结构错误")
        return ExtractionResult(
            facts=[
                ExtractedFact(
                    fact_id="FACT_001",
                    content="独立负责20+家客户技术支持，参与ERP/MES集成",
                    category="responsibility",
                    source_text=RESUME_TEXT,
                    source_span="字符:4-40",
                    confidence=0.9,
                )
            ]
        )


def _files(tmp_path: Path) -> tuple[Path, Path]:
    resume = tmp_path / "resume.md"
    jd = tmp_path / "jd.md"
    resume.write_text(f"## 经历\n{RESUME_TEXT}", encoding="utf-8")
    jd.write_text(JD_TEXT, encoding="utf-8")
    return resume, jd


def _context(resume: Path, jd: Path) -> dict:
    return {
        "context": {
            "resume_path": str(resume),
            "jd_path": str(jd),
            "source_id": "SRC_TEST",
            "jd_id": "JD_TEST",
        }
    }


def test_full_run_and_resume_do_not_duplicate(db, tmp_path):
    adapter = FakeAdapter()
    engine = WorkflowEngine(db, build_phase1_nodes(db, adapter))
    resume, jd = _files(tmp_path)

    state = engine.start("TEST", [str(resume), str(jd)], "RUN_TEST", _context(resume, jd))
    paused = engine.run(state, stop_after="parse_resume")
    assert paused.status == "paused"

    finished = engine.run(engine.resume("RUN_TEST"))
    assert finished.status == "succeeded"
    assert len(finished.checkpoint["completed_steps"]) == 5
    assert adapter.calls == 1
    assert len(FactManager(db).list_facts("TEST")) == 1

    repeated = engine.run(engine.resume("RUN_TEST"))
    assert repeated.status == "succeeded"
    assert adapter.calls == 1
    assert len(FactManager(db).list_facts("TEST")) == 1


def test_failure_is_recorded_and_not_marked_success(db, tmp_path):
    engine = WorkflowEngine(db, build_phase1_nodes(db, FakeAdapter(fail=True)))
    resume, jd = _files(tmp_path)
    state = engine.start("TEST", [], "RUN_FAIL", _context(resume, jd))
    result = engine.run(state)
    assert result.status == "failed"
    assert result.error is not None
    assert result.error["code"] == SCHEMA_ERROR

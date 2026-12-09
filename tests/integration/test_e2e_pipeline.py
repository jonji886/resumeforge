"""端到端：输入文件 → 提取 → JD → 缺口 → 生成 → 审计 → 审批 → 导出。

只用合成材料与 fake LLM（不联网、不产生费用）。断言的是**真实链路**能否
跑通以及门禁是否真的生效，不是"模块存在"。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.cli.commands import main
from app.core.config import get_settings
from app.llm.schemas.extraction import ExtractedFact, ExtractionResult
from app.llm.schemas.generation import GeneratedBullet, GenerationResult

RESUME = "# 张三\n\n负责客户技术支持\n"
JD = "负责客户技术支持\n"


class FakeAdapter:
    """按 schema 分派：提取返回逐字事实，生成返回带事实引用的 bullet。"""

    def __init__(self, settings=None, role="main", **kwargs):
        self.settings = settings
        self.role = role

    def generate(self, prompt, schema, **kwargs):
        if schema is ExtractionResult:
            return ExtractionResult(facts=[ExtractedFact(
                fact_id="F1",
                content="负责客户技术支持",
                category="responsibility",
                source_text="负责客户技术支持",
            )])
        if schema is GenerationResult:
            facts = [line.split(":", 1)[0].strip("- ")
                     for line in prompt.splitlines() if line.startswith("- ") and ":" in line]
            fact_ids = [item for item in facts if item.startswith("SRC")] or ["F1"]
            return GenerationResult(bullets=[GeneratedBullet(
                bullet_id="B1",
                text="负责客户技术支持。",
                fact_ids=fact_ids[:1],
            )])
        raise AssertionError(f"未预期的 schema: {schema}")


def test_full_flow_pipeline_to_export(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))
    monkeypatch.setenv("RESUMEFORGE_DATA_DIR", str(tmp_path / "rf-data"))
    get_settings.cache_clear()
    monkeypatch.setattr("app.cli.commands.LLMAdapter", FakeAdapter)

    resume_file = tmp_path / "resume.md"
    jd_file = tmp_path / "jd.md"
    resume_file.write_text(RESUME, encoding="utf-8")
    jd_file.write_text(JD, encoding="utf-8")

    assert main(["pipeline", "--resume", str(resume_file), "--jd", str(jd_file)]) == 0
    piped = json.loads(capsys.readouterr().out)
    assert piped["status"] in {"ready", "no_gaps"}
    jd_id = piped["jd"]["jd_id"]
    source_id = piped["resume"]["source_id"]

    if piped.get("session_id"):
        # 有缺口就一次取回、全部跳过（用户不补充，不得代拟）
        assert main(["interview", "questions", "--session", piped["session_id"]]) == 0
        questions = json.loads(capsys.readouterr().out)["questions"]
        payload = [{"question_id": q["question_id"], "answer": None} for q in questions]
        assert main(["interview", "answer-batch", "--session", piped["session_id"],
                     "--json", json.dumps(payload, ensure_ascii=False)]) == 0
        capsys.readouterr()

    assert main(["resume", "generate", "--jd", jd_id, "--run-id", "RUNE2E"]) == 0
    generated = json.loads(capsys.readouterr().out)
    rv_id = generated["resume_version_id"]
    assert generated["audit_status"] == "deterministic_passed"

    assert main(["audit", "run", rv_id]) == 0
    audited = json.loads(capsys.readouterr().out)
    assert audited["passed"] is True
    assert audited["audit_summary"]["claim_verification"]["status"] == "NOT_RUN"

    # 没有审批 → 导出必须失败，且不落文件
    assert main(["report", "export", rv_id]) == 4
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["status"] == "blocked"
    assert not list((tmp_path / "rf-data" / "exports").glob("*.md"))

    assert main(["report", "export", rv_id,
                 "--approve", "用户确认：已核对 diff"]) == 0
    exported = json.loads(capsys.readouterr().out)
    assert exported["status"] == "exported"
    assert exported["audit_summary"]["claim_verification"]["status"] == "NOT_RUN"
    assert exported["approval"]["fingerprint_checked"] is True
    md = Path(exported["markdown"]).read_text(encoding="utf-8")
    assert "负责客户技术支持" in md
    assert json.loads(Path(exported["json"]).read_text(encoding="utf-8"))["content_sha256"]

    # 同内容重导出沿用审批记录（不必再签）
    assert main(["report", "export", rv_id]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["approval"]["source"] == "record"
    assert source_id  # 材料 id 由引擎管理，用户不需要理解

"""`resumeforge doctor` 环境体检（P1-1）。

要求：区分 PASS/WARN/FAIL、不联网（默认）、不显示密钥、退出码可用。
"""

from __future__ import annotations

import json
import os

import pytest

from app.cli.commands import main
from app.core.config import get_settings


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))
    monkeypatch.setenv("RESUMEFORGE_DATA_DIR", str(tmp_path / "rf-data"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _run(capsys, *extra):
    code = main(["doctor", *extra])
    return code, json.loads(capsys.readouterr().out)


def test_doctor_reports_structured_checks_without_network(capsys, monkeypatch):
    monkeypatch.setenv("RESUMEFORGE_LLM_API_KEY", "sk-test-secret-do-not-leak")
    code, payload = _run(capsys)
    assert code == 0
    assert payload["result"] in {"READY", "READY_WITH_WARNINGS"}
    names = {item["check"] for item in payload["checks"]}
    assert {"Python", "Dependencies", "Database", "Data Directory",
            "Model Endpoint", "Reviewer", "Export Directory", "API Key"} <= names
    assert {item["status"] for item in payload["checks"]} <= {"PASS", "WARN", "FAIL"}
    raw = json.dumps(payload, ensure_ascii=False)
    assert "sk-test-secret" not in raw, "doctor 不得输出密钥内容"
    assert "Model Connectivity" not in names, "默认不得做联网探测"


def test_doctor_detects_unwritable_data_dir(capsys, tmp_path, monkeypatch):
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    os.chmod(blocked, 0o500)
    monkeypatch.setenv("RESUMEFORGE_DATA_DIR", str(blocked / "data"))
    get_settings.cache_clear()
    try:
        code, payload = _run(capsys)
    finally:
        os.chmod(blocked, 0o700)
    assert code == 1
    assert payload["result"] == "NOT_READY"
    failed = {item["check"] for item in payload["checks"] if item["status"] == "FAIL"}
    assert "Data Directory" in failed


def test_doctor_warns_when_reviewer_missing(capsys, monkeypatch):
    for key in ("RESUMEFORGE_REVIEWER_LLM_BASE_URL", "RESUMEFORGE_REVIEWER_LLM_API_KEY",
                "RESUMEFORGE_REVIEWER_LLM_MODEL"):
        monkeypatch.setenv(key, "")
    get_settings.cache_clear()
    code, payload = _run(capsys)
    assert code == 0
    reviewer = next(item for item in payload["checks"] if item["check"] == "Reviewer")
    assert reviewer["status"] == "WARN"
    assert payload["result"] == "READY_WITH_WARNINGS"

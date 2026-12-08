"""Phase 6 acceptance: release package isolation and untrusted-input guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.release.security_audit import audit_package, safe_read_user_file

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "dist" / "resumeforge"


def test_clean_synthetic_package_passes(tmp_path: Path):
    sample = tmp_path / "skill"
    (sample / "references").mkdir(parents=True)
    (sample / "SKILL.md").write_text("# Skill\n合成示例 139-0000-0000\n", encoding="utf-8")
    (sample / "references" / "rules.md").write_text("zhangsan@example.com\n", encoding="utf-8")
    report = audit_package(sample)
    assert report["passed"] is True
    assert report["findings"] == []


def test_planted_secrets_and_personal_data_block(tmp_path: Path):
    sample = tmp_path / "dirty"
    sample.mkdir()
    (sample / ".env").write_text("RESUMEFORGE_LLM_API_KEY=abcdefghijklmnop\n", encoding="utf-8")
    (sample / "leak.md").write_text(
        "手机 137-1234-5678 邮箱 realuser@realcompany.com "
        "sk-abcdefghijklmnopqrstuvwxyz "
        '"source": "private"\n',
        encoding="utf-8",
    )
    report = audit_package(sample)
    kinds = {item["kind"] for item in report["findings"]}
    assert report["passed"] is False
    assert {"FORBIDDEN_FILE", "SECRET_KEY", "PHONE", "EMAIL", "PRIVATE_BENCHMARK"} <= kinds


def test_user_file_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    home = tmp_path / "private"
    (home / "profile").mkdir(parents=True)
    target = home / "profile" / "resume.md"
    target.write_text("合成简历", encoding="utf-8")
    assert safe_read_user_file("profile/resume.md") == target.resolve()
    with pytest.raises(ValueError):
        safe_read_user_file("../outside.md")


@pytest.mark.skipif(not PACKAGE.exists(), reason="release package not built in this checkout")
def test_built_package_has_no_personal_data_or_runtime_artifacts():
    files = [path.relative_to(PACKAGE).as_posix() for path in PACKAGE.rglob("*") if path.is_file()]
    assert "SKILL.md" in files and "README.md" in files
    forbidden = {"data", "tests", "docs", ".env", "env-editable.key", "ResumeForge-PRD-v1.0.md",
                 "baseline_resume_2026-12-05.md", "data_resume.md"}
    assert not any(name in forbidden for name in files)
    assert not any(name.endswith(".key") or name.endswith(".db") for name in files)
    report = audit_package(PACKAGE)
    assert report["passed"] is True, report["findings"]

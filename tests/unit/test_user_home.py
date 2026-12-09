"""Phase 0/1 acceptance: personal data isolation and path safety."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.paths import ensure_user_home, safe_user_path, user_home
from app.mapping.requirement_mapping import RequirementMapping, load_mappings, save_mappings


def test_user_home_uses_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    home = ensure_user_home()
    assert home == (tmp_path / "private").resolve()
    for name in ("config", "profile", "jobs", "outputs", "evaluations", "feedback", "logs"):
        assert (home / name).is_dir()


def test_mapping_round_trip_stays_in_user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    ensure_user_home()
    mapping = RequirementMapping(
        requirement_id="REQ_001", priority="P0", match_type="UNKNOWN", reason="证据不足",
    )
    path = save_mappings("JD_TEST", [mapping])
    assert path.is_relative_to(user_home())
    assert load_mappings("JD_TEST")[0].match_type == "UNKNOWN"


@pytest.mark.parametrize("bad", ["/etc/passwd", "../outside.json", "mappings/../../outside.json"])
def test_path_traversal_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    with pytest.raises(ValueError):
        safe_user_path(bad)


def test_default_data_dir_lives_in_user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """默认数据目录必须在用户 home，绝不落进 Skill 目录（会被整包分发）。"""
    from app.core.config import Settings

    monkeypatch.delenv("RESUMEFORGE_DATA_DIR", raising=False)
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "private"))
    settings = Settings(_env_file=None)
    assert settings.data_dir == (tmp_path / "private" / "data").resolve()
    assert settings.data_dir.is_relative_to(user_home())
    assert settings.resolved_db_path == settings.data_dir / "database" / "resumeforge.db"


def test_explicit_relative_data_dir_is_still_anchored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """显式给相对路径时仍锚定项目根——这是防"在别的 cwd 静默建空库"的旧约定。"""
    from app.core.config import PROJECT_ROOT, Settings

    monkeypatch.delenv("RESUMEFORGE_DATA_DIR", raising=False)
    settings = Settings(_env_file=None, data_dir="data")
    assert settings.data_dir == PROJECT_ROOT / "data"


def test_console_entrypoint_dispatches_v4_commands():
    """console script 必须走 __main__ 分发器，否则 judge 等 V4 命令打包后不可用。"""
    from resumeforge.__main__ import V4_COMMANDS, main

    assert "judge" in V4_COMMANDS
    # 文件不存在 → 由 V4 侧给出 FILE_NOT_FOUND，证明命令确实被 V4 分发器接住
    assert main(["badcase-gate", "--badcase", "/nonexistent/rf.json"]) == 1

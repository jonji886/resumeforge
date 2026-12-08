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

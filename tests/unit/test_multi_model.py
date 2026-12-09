"""双模型源配置测试：主模型与裁判模型必须是两个独立端点（C10 反同源偏差）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings
from app.llm.adapter import LLMAdapter
from app.core.errors import ResumeForgeError
from app.llm.schemas.health import HealthPing


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_api_key="main-key",
        llm_base_url="https://api.example.com/v1",
        llm_model="main-model",
        reviewer_llm_base_url="https://reviewer.example.com/v1",
        reviewer_llm_api_key="reviewer-key",
        reviewer_llm_model="reviewer-model",
        data_dir=tmp_path / "data",
    )


def test_reviewer_is_a_separate_endpoint(settings: Settings):
    main = LLMAdapter(settings=settings, role="main")
    reviewer = LLMAdapter(settings=settings, role="reviewer")

    assert main.base_url == "https://api.example.com/v1"
    assert reviewer.base_url == "https://reviewer.example.com/v1"
    assert (main.model, reviewer.model) == ("main-model", "reviewer-model")
    assert main.api_key != reviewer.api_key


def test_reviewer_missing_config_fails_loudly(tmp_path: Path):
    """裁判模型未配置时必须显式失败，禁止静默复用主模型。

    _env_file=None：否则 pydantic-settings 会自动读取工程根目录的 .env，
    把真实裁判配置带进来，"未配置"这个前提就不成立了。
    """
    bare = Settings(
        _env_file=None,
        llm_api_key="k",
        llm_base_url="https://api.example.com/v1",
        data_dir=tmp_path,
    )
    assert bare.reviewer_configured is False
    with pytest.raises(ValueError):
        LLMAdapter(settings=bare, role="reviewer")


def test_unknown_role_is_rejected(settings: Settings):
    with pytest.raises(ValueError):
        settings.endpoint("judge")


def test_local_only_blocks_remote_reviewer(tmp_path: Path):
    local = Settings(
        llm_base_url="http://127.0.0.1:8000/v1",
        llm_api_key="k",
        reviewer_llm_base_url="https://reviewer.example.com/v1",
        reviewer_llm_api_key="k2",
        reviewer_llm_model="m2",
        local_only=True,
        data_dir=tmp_path,
    )
    LLMAdapter(settings=local, role="main")  # 本机端点放行
    # P0-2：改为统一错误码 ResumeForgeError(LOCAL_ONLY_VIOLATION)，便于 CLI 结构化上报
    with pytest.raises(ResumeForgeError) as excinfo:
        LLMAdapter(settings=local, role="reviewer").generate("x", HealthPing, max_retries=0)
    assert excinfo.value.code == "LOCAL_ONLY_VIOLATION"

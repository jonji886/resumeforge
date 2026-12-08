"""strict schema 真实模型实测（PRD 7.7）。

默认跳过。配置好 .env 后执行：

    RESUMEFORGE_LIVE_LLM=1 python -m pytest tests/evaluation/check_strict_schema_live.py -q

未实测通过前，Phase 1 验收项"to_strict_schema 已用真实模型验证"视为未完成。
"""

from __future__ import annotations

import os

import pytest

from app.core.config import get_settings
from app.llm.adapter import LLMAdapter
from app.llm.prompts import load_prompt
from app.llm.schemas.extraction import ExtractionResult

pytestmark = pytest.mark.skipif(
    os.getenv("RESUMEFORGE_LIVE_LLM") != "1",
    reason="需设置 RESUMEFORGE_LIVE_LLM=1 并配置真实 API Key 后手动执行",
)


def test_strict_schema_with_real_model():
    settings = get_settings()
    if not settings.llm_api_key:
        pytest.fail("未配置 RESUMEFORGE_LLM_API_KEY，无法做真实模型实测")
    template, version = load_prompt("extract_facts")
    prompt = template.replace(
        "{resume_text}",
        "负责客户技术支持，参与ERP/MES系统集成。",
    )
    adapter = LLMAdapter(settings=settings)
    result = adapter.generate(
        prompt, ExtractionResult, max_retries=1,
        prompt_version=version, run_id="LIVE_STRICT_SCHEMA", step_id="live_check",
    )
    assert isinstance(result, ExtractionResult)
    assert result.facts

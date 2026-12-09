"""P0-2 本地模式与数据传输边界。

核心不变量：
- local_only=true 时，非 loopback 端点必须在**发出请求前**失败，且不静默回退云端；
- 局域网 ≠ 本机推理，语义必须区分；
- API Key 不出现在任何输出/错误里；
- 自检脚本与引擎同口径（此前 check_llm.py 绕过护栏直连）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.core.config import Settings, get_settings
from app.core.errors import LOCAL_ONLY_VIOLATION, ResumeForgeError
from app.llm.adapter import LLMAdapter
from app.llm.schemas.health import HealthPing

ROOT = Path(__file__).resolve().parents[2]


def _settings(**kwargs) -> Settings:
    base = dict(
        data_dir=kwargs.pop("data_dir", "/tmp/rf-local-only"),
        llm_base_url="https://api.example.com/v1",
        llm_api_key="sk-secret-value-1234567890",
        llm_model="some-model",
        local_only=True,
    )
    base.update(kwargs)
    return Settings(**base)


def test_local_only_rejects_cloud_endpoint_before_request():
    settings = _settings()
    with pytest.raises(ResumeForgeError) as excinfo:
        settings.assert_model_allowed()
    assert excinfo.value.code == LOCAL_ONLY_VIOLATION
    assert "api.example.com" in excinfo.value.message
    # 错误里不得出现 Key
    assert "sk-secret-value" not in excinfo.value.message


def test_local_only_rejects_lan_endpoint_as_not_local():
    settings = _settings(llm_base_url="http://192.168.1.10:8000/v1")
    with pytest.raises(ResumeForgeError) as excinfo:
        settings.assert_model_allowed()
    assert "局域网" in excinfo.value.message


def test_local_only_accepts_loopback():
    for url in ("http://localhost:11434/v1", "http://127.0.0.1:8000/v1",
                "http://[::1]:8000/v1"):
        _settings(llm_base_url=url).assert_model_allowed()


def test_no_silent_cloud_fallback(monkeypatch):
    """local_only 违反时 adapter 抛错，且不会尝试任何 HTTP 请求。"""
    calls: list = []

    def forbidden(*args, **kwargs):  # pragma: no cover - 不应被调用
        calls.append(args)
        raise AssertionError("local_only 违反时不得发出请求")

    monkeypatch.setattr("httpx.Client.post", forbidden)
    settings = _settings()
    adapter = LLMAdapter(settings=settings)
    with pytest.raises(ResumeForgeError) as excinfo:
        adapter.generate("ping", HealthPing, step_id="t")
    assert excinfo.value.code == LOCAL_ONLY_VIOLATION
    assert calls == []


def test_local_only_applies_to_reviewer_endpoint_too():
    settings = _settings(
        llm_base_url="http://127.0.0.1:8000/v1",
        reviewer_llm_base_url="https://reviewer.example.com/v1",
        reviewer_llm_api_key="sk-reviewer-123456",
        reviewer_llm_model="judge",
    )
    with pytest.raises(ResumeForgeError) as excinfo:
        settings.assert_model_allowed(settings.reviewer_llm_base_url)
    assert excinfo.value.code == LOCAL_ONLY_VIOLATION
    assert "sk-reviewer" not in excinfo.value.message


def test_check_llm_script_shares_the_same_guard():
    spec = importlib.util.spec_from_file_location(
        "check_llm", ROOT / "scripts" / "check_llm.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]

    env = {"RESUMEFORGE_LOCAL_ONLY": "true"}
    assert module.local_only_blocked(env, "https://api.deepseek.com") is not None
    assert module.local_only_blocked(env, "http://127.0.0.1:11434/v1") is None
    # 未开启本地模式时不拦（但也不代表推荐）
    assert module.local_only_blocked({"RESUMEFORGE_LOCAL_ONLY": "false"},
                                    "https://api.deepseek.com") is None
    # Key 不以任何前缀形式外泄
    masked = module.mask("sk-abcdefghijklmnop")
    assert "sk-" not in masked and "abcdefg" not in masked
    assert "长度 19" in masked


def test_trace_does_not_store_prompt_text(tmp_path):
    """Trace 只存 hash：这是隐私声明"A. 本地存储"里的承诺，必须可验证。"""
    settings = _settings(local_only=False, data_dir=str(tmp_path / "rf"))
    settings.ensure_dirs()

    class Echo:
        def generate(self, prompt, schema, **kwargs):
            return HealthPing(ok=True, note="pong")

    adapter = LLMAdapter(settings=settings)
    # 直接用真实 HTTP 会联网；这里替换 _post 验证写盘内容
    adapter._post = lambda payload, timeout: ('{"ok": true, "note": "pong"}',
                                              {"total_tokens": 3})
    adapter.generate("这是用户的简历原文片段：张三", HealthPing, step_id="trace")
    trace = settings.trace_path.read_text(encoding="utf-8")
    assert "张三" not in trace
    assert "input_hash" in trace

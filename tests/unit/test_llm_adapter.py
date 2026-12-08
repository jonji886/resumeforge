"""LLM Adapter 与 strict schema 裁剪测试（7.5/7.7）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.errors import LLM_RATE_LIMIT, ResumeForgeError
from app.core.logging import TraceLogger
from app.llm.adapter import LLMAdapter
from app.llm.schema_export import to_strict_schema
from app.llm.schemas.extraction import ExtractionResult

SUCCESS_BODY = {
    "choices": [
        {
            "message": {
                "content": json.dumps(
                    {
                        "facts": [
                            {
                                "fact_id": "FACT_001",
                                "content": "负责客户支持",
                                "category": "responsibility",
                                "source_text": "负责客户支持",
                                "source_span": "字符:0-6",
                                "confidence": 0.8,
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            }
        }
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
}


class FakeResponse:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self) -> dict:
        return self._body


class FakeClient:
    queue: list[FakeResponse] = []
    posted: list[dict] = []

    def __init__(self, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, headers=None, json=None):
        self.posted.append(json)
        return self.queue.pop(0)


@pytest.fixture
def fake_http(monkeypatch):
    FakeClient.queue = []
    FakeClient.posted = []
    monkeypatch.setattr("app.llm.adapter.httpx.Client", FakeClient)
    monkeypatch.setattr("app.llm.adapter.time.sleep", lambda *_: None)
    return FakeClient


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_api_key="test-key",
        llm_base_url="https://api.example.com/v1",
        llm_model="test-model",
        # 显式钉住默认值：本地 .env 配了 DeepSeek 的 json_object 时会
        # 被 pydantic-settings 继承，导致此 fixture 不再纯净。
        llm_response_format="json_schema",
        data_dir=tmp_path / "data",
    )


def test_strict_schema_has_no_unsupported_keys():
    schema = to_strict_schema(ExtractionResult)
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["facts"]
    item = schema["properties"]["facts"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"])
    assert "title" not in json.dumps(schema)
    assert "default" not in json.dumps(schema)


def test_success_writes_trace_without_raw_text(fake_http, settings, tmp_path):
    fake_http.queue = [FakeResponse(200, SUCCESS_BODY)]
    trace = TraceLogger(tmp_path / "trace.jsonl")
    adapter = LLMAdapter(settings=settings, trace=trace)

    result = adapter.generate(
        "提取事实", ExtractionResult, max_retries=0,
        prompt_version="v1.0", run_id="RUN1", step_id="STEP1",
    )

    assert isinstance(result, ExtractionResult)
    assert result.facts[0].fact_id == "FACT_001"
    records = trace.read_all()
    assert len(records) == 1
    assert records[0]["model"] == "test-model"
    assert records[0]["prompt_version"] == "v1.0"
    assert records[0]["token_usage"]["total_tokens"] == 15
    assert len(records[0]["input_hash"]) == 64
    assert "负责客户支持" not in json.dumps(records[0])
    payload = fake_http.posted[0]
    assert payload["response_format"]["json_schema"]["strict"] is True


def test_rate_limit_is_retried_then_succeeds(fake_http, settings, tmp_path):
    fake_http.queue = [FakeResponse(429, {}), FakeResponse(200, SUCCESS_BODY)]
    trace = TraceLogger(tmp_path / "trace.jsonl")
    adapter = LLMAdapter(settings=settings, trace=trace)

    result = adapter.generate("提取事实", ExtractionResult, max_retries=1, run_id="RUN2")

    assert len(result.facts) == 1
    record = trace.read_all()[0]
    assert record["status"] == "succeeded"
    assert record["retry_count"] == 1


def test_retry_exhaustion_is_never_reported_as_success(fake_http, settings, tmp_path):
    fake_http.queue = [FakeResponse(429, {}), FakeResponse(429, {})]
    trace = TraceLogger(tmp_path / "trace.jsonl")
    adapter = LLMAdapter(settings=settings, trace=trace)

    with pytest.raises(ResumeForgeError) as exc:
        adapter.generate("提取事实", ExtractionResult, max_retries=1, run_id="RUN3")

    assert exc.value.code == LLM_RATE_LIMIT
    record = trace.read_all()[-1]
    assert record["status"] == "failed"
    assert record["error_type"] == LLM_RATE_LIMIT


def test_json_object_mode_injects_schema_and_keeps_validation(fake_http, settings, tmp_path):
    """DeepSeek 只支持 json_object：schema 进 prompt，本地校验不能丢。"""
    settings.llm_response_format = "json_object"
    fake_http.queue = [FakeResponse(200, SUCCESS_BODY)]
    adapter = LLMAdapter(settings=settings, trace=TraceLogger(tmp_path / "t.jsonl"))

    result = adapter.generate("提取事实", ExtractionResult, run_id="RF_JSONOBJ")

    assert len(result.facts) == 1
    payload = fake_http.posted[0]
    assert payload["response_format"] == {"type": "json_object"}
    sent = payload["messages"][0]["content"]
    assert "JSON Schema" in sent and "properties" in sent
    assert "json_schema" not in json.dumps(payload["response_format"])


def test_invalid_response_format_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        Settings(llm_response_format="strict", data_dir=tmp_path / "data")

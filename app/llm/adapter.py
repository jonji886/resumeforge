"""统一模型调用入口：配置化、有限重试、结构化校验、Trace 记录。

业务代码只依赖本类，不直接接触供应商 SDK（PRD 7.5）。
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import Settings, get_settings
from app.core.errors import (
    INVALID_JSON, LLM_RATE_LIMIT, LLM_TIMEOUT, MODEL_UNAVAILABLE,
    SCHEMA_ERROR, ResumeForgeError,
)
from app.core.logging import TraceLogger, TraceRecord, hash_text
from app.llm.schema_export import to_strict_schema

_RETRYABLE = {LLM_TIMEOUT, LLM_RATE_LIMIT, INVALID_JSON, SCHEMA_ERROR}

# F9.3 调用预算：进程内确定性计数（一次 CLI 命令 ≈ 一个进程）。
# 超限抛 BUDGET_EXCEEDED 而不是继续烧钱——预算耗尽 ≠ 任务通过（C7）。
_CALL_COUNT = {"main": 0, "reviewer": 0}


def reset_call_budget() -> None:
    _CALL_COUNT.update({"main": 0, "reviewer": 0})


class LLMAdapter:
    def __init__(
        self,
        settings: Settings | None = None,
        trace: TraceLogger | None = None,
        role: str = "main",
    ):
        self.settings = settings or get_settings()
        self.trace = trace or TraceLogger(self.settings.trace_path)
        self.role = role
        # 先解析端点，裁判模型未配置时在这里就失败，而不是等到请求发出后才报错
        self.base_url, self.api_key, self.model = self.settings.endpoint(role)
        # 裁判端点大 prompt 实测慢，允许独立超时配置
        self.timeout = (
            self.settings.reviewer_llm_timeout
            if role == "reviewer" and self.settings.reviewer_llm_timeout
            else self.settings.llm_timeout
        )

    def generate(
        self,
        prompt: str,
        schema: type[BaseModel],
        model: str | None = None,
        temperature: float = 0.2,
        max_retries: int | None = None,
        timeout: int | None = None,
        prompt_version: str | None = None,
        run_id: str = "manual",
        step_id: str = "llm_generate",
    ) -> BaseModel:
        from app.core.errors import BUDGET_EXCEEDED

        budget = getattr(self.settings, "max_llm_calls", 0) or 0
        if budget and _CALL_COUNT[self.role] >= budget:
            raise ResumeForgeError(
                BUDGET_EXCEEDED,
                f"角色 {self.role} 的模型调用预算已用尽（{budget} 次/进程），"
                "停止自动优化并保留当前结果，禁止跳过审计继续调用（F9.3/C7）",
                {"role": self.role, "budget": budget},
            )
        _CALL_COUNT[self.role] += 1
        self.settings.assert_model_allowed(self.base_url)
        retries = self.settings.llm_max_retries if max_retries is None else max_retries
        request_timeout = (timeout if timeout is not None
                           else self.timeout)
        model_name = model or self.model
        strict_schema = to_strict_schema(schema)
        mode = getattr(self.settings, "llm_response_format", "json_schema")
        if mode == "json_object":
            # DeepSeek 等只支持 json_object 的端点：schema 写进 prompt，
            # 输出仍由本 adapter 的 schema.model_validate 强制校验，失败即重试。
            # 官方 json_mode 指南要求 prompt 中出现 json 字样并给出格式示例。
            fmt = {"type": "json_object"}
            effective_prompt = (
                f"{prompt}\n\n---\n"
                "只输出一个合法 JSON 对象：不要 Markdown 代码块，不要解释文字，"
                "不要额外字段。输出必须严格符合以下 JSON Schema：\n"
                f"{json.dumps(strict_schema, ensure_ascii=False)}\n"
            )
        elif mode == "json_schema":
            fmt = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "strict": True,
                    "schema": strict_schema,
                },
            }
            effective_prompt = prompt
        else:  # 配置校验已挡住，这里保留防御分支
            raise ResumeForgeError(
                MODEL_UNAVAILABLE, f"未知的结构化输出模式: {mode}"
            )
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [{"role": "user", "content": effective_prompt}],
            "temperature": temperature,
            "response_format": fmt,
        }
        # 仅主模型角色禁思考；端点若不支持该参数，置 RESUMEFORGE_LLM_DISABLE_THINKING=false
        if self.role == "main" and getattr(self.settings, "llm_disable_thinking", False):
            payload["thinking"] = {"type": "disabled"}

        started = time.monotonic()
        for attempt in range(retries + 1):
            try:
                content, usage = self._post(payload, request_timeout)
                data = json.loads(content)
                if not isinstance(data, dict):
                    raise ResumeForgeError(INVALID_JSON, "模型返回的 JSON 顶层必须是对象")
                try:
                    result = schema.model_validate(data)
                except ValidationError as error:
                    raise ResumeForgeError(
                        SCHEMA_ERROR, "模型输出不符合 Schema", {"detail": str(error)[:300]}
                    ) from error
                self._write_trace(
                    run_id, step_id, model_name, prompt_version, prompt, content,
                    usage, int((time.monotonic() - started) * 1000), attempt, "succeeded", None,
                )
                return result
            except ResumeForgeError as error:
                if error.code not in _RETRYABLE or attempt >= retries:
                    self._write_trace(
                        run_id, step_id, model_name, prompt_version, prompt, None,
                        {}, int((time.monotonic() - started) * 1000), attempt, "failed", error.code,
                    )
                    raise
                time.sleep(min(2**attempt, 8))

        raise ResumeForgeError(MODEL_UNAVAILABLE, "模型调用未能返回结果")

    def _post(self, payload: dict[str, Any], timeout: int) -> tuple[str, dict[str, int]]:
        url = self.base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as error:
            raise ResumeForgeError(LLM_TIMEOUT, "模型请求超时", {"detail": str(error)[:200]}) from error
        except httpx.RequestError as error:
            raise ResumeForgeError(MODEL_UNAVAILABLE, "模型服务不可达", {"detail": str(error)[:200]}) from error

        if response.status_code == 429:
            raise ResumeForgeError(LLM_RATE_LIMIT, "模型请求被限流", {"status": response.status_code})
        if response.status_code in {401, 403, 404} or response.status_code >= 500:
            raise ResumeForgeError(MODEL_UNAVAILABLE, "模型不可用", {"status": response.status_code})
        if not response.is_success:
            raise ResumeForgeError(MODEL_UNAVAILABLE, "模型请求失败", {"status": response.status_code})

        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise ResumeForgeError(INVALID_JSON, "模型返回结构无法解析", {"detail": str(error)[:200]}) from error
        if not isinstance(content, str):
            raise ResumeForgeError(INVALID_JSON, "模型返回内容不是字符串")

        usage = body.get("usage") or {}
        token_usage = {
            "prompt_tokens": int(usage.get("prompt_tokens", 0)),
            "completion_tokens": int(usage.get("completion_tokens", 0)),
            "total_tokens": int(usage.get("total_tokens", 0)),
        }
        return content, token_usage

    def _write_trace(
        self,
        run_id: str,
        step_id: str,
        model: str,
        prompt_version: str | None,
        prompt: str,
        output: str | None,
        usage: dict[str, int],
        latency_ms: int,
        retry_count: int,
        status: str,
        error_type: str | None,
    ) -> None:
        self.trace.write(
            TraceRecord(
                run_id=run_id,
                step_id=step_id,
                task="llm_generate",
                model=model,
                prompt_version=prompt_version,
                input_hash=hash_text(prompt),
                output_hash=hash_text(output) if output else None,
                token_usage=usage,
                latency_ms=latency_ms,
                retry_count=retry_count,
                status=status,
                error_type=error_type,
            )
        )

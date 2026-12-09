"""统一错误码：失败必须显式分类，禁止把失败包装成成功或空结果。"""

from __future__ import annotations

from typing import Any

LLM_TIMEOUT = "LLM_TIMEOUT"
LLM_RATE_LIMIT = "LLM_RATE_LIMIT"
INVALID_JSON = "INVALID_JSON"
SCHEMA_ERROR = "SCHEMA_ERROR"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
FACT_NOT_CONFIRMED = "FACT_NOT_CONFIRMED"
INVALID_FACT_VERSION = "INVALID_FACT_VERSION"
AUDIT_CRITICAL = "AUDIT_CRITICAL"
UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
INTERNAL_ERROR = "INTERNAL_ERROR"
# 输入契约（企业级 Skill 预检，确定性拦截而非提示词约束）
FILE_NOT_FOUND = "FILE_NOT_FOUND"
INPUT_REQUIRED = "INPUT_REQUIRED"
INPUT_TOO_LARGE = "INPUT_TOO_LARGE"
FACT_CONFLICT = "FACT_CONFLICT"
BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
# 本地模式被违反：配置要求只允许本机推理，但目标端点不是本机 loopback。
LOCAL_ONLY_VIOLATION = "LOCAL_ONLY_VIOLATION"


class ResumeForgeError(Exception):
    def __init__(self, code: str, message: str, context: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.context = context or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "context": self.context}


class FactNotConfirmedError(ResumeForgeError):
    def __init__(self, fact_id: str, version: int):
        super().__init__(
            FACT_NOT_CONFIRMED,
            f"事实 {fact_id} v{version} 未确认，禁止进入正式简历",
            {"fact_id": fact_id, "version": version},
        )


class InvalidFactVersionError(ResumeForgeError):
    def __init__(self, fact_id: str, version: int):
        super().__init__(
            INVALID_FACT_VERSION,
            f"事实 {fact_id} 的 v{version} 不存在",
            {"fact_id": fact_id, "version": version},
        )


class AuditCriticalError(ResumeForgeError):
    def __init__(
        self,
        details: list[dict[str, Any]],
        extra: dict[str, Any] | None = None,
        message: str = "审计存在未解决的 Critical/High 风险，禁止导出",
    ):
        context: dict[str, Any] = {"findings": details}
        if extra:
            context.update(extra)
        super().__init__(AUDIT_CRITICAL, message, context)


class UnsupportedFormatError(ResumeForgeError):
    def __init__(self, suffix: str):
        super().__init__(
            UNSUPPORTED_FORMAT,
            f"格式 {suffix or '(无扩展名)'} 暂不支持，请转为 Markdown / TXT",
            {"suffix": suffix},
        )

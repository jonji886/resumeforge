"""配置读取：环境变量优于 .env 文件，模型名称与地址禁止硬编码在业务代码里。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import sys
from urllib.parse import urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录：app/core/config.py → 上溯两级。
# 用于把**显式给出的相对** data_dir / db_path 钉死到仓库内，杜绝"在别的 cwd
# 运行 CLI 静默新建空库"的企业级事故（数据看似丢失，实为写错位置）。
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 本机 loopback 白名单：只有这些算"本机推理"。局域网（192.168/10./172.16-31）
# 不算——那仍把材料发给了另一台机器，只是发出了本机；语义必须区分。
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})


def _default_data_dir() -> Path:
    """默认数据目录：用户 home 下的 ~/.resumeforge/data（RESUMEFORGE_HOME 可覆盖）。

    个人简历/事实库/导出件一律不落进 Skill 目录：Skill 目录会被整包分发、
    被用户手工复制、被打包脚本按目录名白名单排除——默认放这里等于默认泄露。
    """
    from app.core.paths import user_home

    return user_home() / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RESUMEFORGE_",
        env_file=PROJECT_ROOT / ".env",  # .env 锚定项目根，不随 cwd 漂移
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default_factory=_default_data_dir)
    db_path: Path | None = None

    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout: int = 60
    llm_max_retries: int = 2
    # 主模型禁用思考模式（DeepSeek-V3.x / 兼容端点的 thinking 参数）。
    # 实测：提取任务开思考时单段 11k–15k 输出 token 里 ~90% 是 reasoning，
    # 墙钟 44s；禁用后同段秒级。事实提取是机械摘录，不需要推理——
    # "能确定性做的不靠模型"同样适用于思考预算。
    # 裁判（reviewer）不受此开关影响：审计是判断任务，保留推理能力。
    llm_disable_thinking: bool = True
    llm_temperature: float = 0.2
    # 结构化输出协议。默认 OpenAI strict json_schema；DeepSeek 官方 Chat API
    # 的 response_format.type 只接受 text / json_object，必须用 json_object 模式：
    # schema 注入 prompt + 本地 Pydantic 校验（校验层本来就有，不降低安全性）。
    # 官方依据（2026-12-08 现查）：api-docs.deepseek.com/api/create-chat-completion/
    llm_response_format: str = "json_schema"

    @model_validator(mode="after")
    def _validate_response_format(self) -> "Settings":
        if self.llm_response_format not in {"json_schema", "json_object"}:
            raise ValueError(
                "RESUMEFORGE_LLM_RESPONSE_FORMAT 只能是 json_schema 或 json_object"
            )
        return self

    # 裁判模型（审计侧）：留空表示不启用，此时角色 reviewer 会显式报错而不是
    # 悄悄复用主模型——同模型审计无法消除共同偏差，沉默降级等于假审计（C10）。
    reviewer_llm_base_url: str | None = None
    reviewer_llm_api_key: str | None = None
    reviewer_llm_model: str | None = None
    # 实测部分裁判端点（如 token-plan 网关）大 prompt 需数分钟，
    # 与生成侧分开设超时，避免生成用长超时、审计干等。
    reviewer_llm_timeout: int | None = None

    # F9.3 调用预算：单进程（≈单次 CLI 命令）LLM 调用上限，0 表示不限。
    # 达上限抛 BUDGET_EXCEEDED——预算耗尽绝不等于通过（C7）。
    # 默认 24：提取改为分段并行后，一次 analyze-resume 最多 ~8 段调用，
    # 加上生成阶段 3 轮修复（每轮 ≤3 次），12 会触顶。
    max_llm_calls: int = 24

    local_only: bool = False

    @model_validator(mode="after")
    def _anchor_relative_paths(self) -> "Settings":
        # 只有**显式给出的相对路径**才锚到仓库根；默认值来自 home，天然绝对。
        if not self.data_dir.is_absolute():
            self.data_dir = PROJECT_ROOT / self.data_dir
        if self.db_path is not None and not self.db_path.is_absolute():
            self.db_path = PROJECT_ROOT / self.db_path
        return self

    @property
    def reviewer_configured(self) -> bool:
        return bool(self.reviewer_llm_base_url and self.reviewer_llm_api_key and self.reviewer_llm_model)

    def endpoint(self, role: str = "main") -> tuple[str, str, str]:
        """返回 (base_url, api_key, model)。role 只有 main / reviewer 两种。"""
        if role == "main":
            return self.llm_base_url, self.llm_api_key, self.llm_model
        if role == "reviewer":
            if not self.reviewer_configured:
                raise ValueError(
                    "裁判模型未配置：需要同时提供 RESUMEFORGE_REVIEWER_LLM_BASE_URL / "
                    "RESUMEFORGE_REVIEWER_LLM_API_KEY / RESUMEFORGE_REVIEWER_LLM_MODEL"
                )
            return (
                self.reviewer_llm_base_url or "",
                self.reviewer_llm_api_key or "",
                self.reviewer_llm_model or "",
            )
        raise ValueError(f"未知的模型角色: {role}")

    @property
    def resolved_db_path(self) -> Path:
        return self.db_path or self.data_dir / "database" / "resumeforge.db"

    @property
    def trace_path(self) -> Path:
        return self.data_dir / "traces" / "llm_trace.jsonl"

    def ensure_dirs(self) -> None:
        for path in (
            self.resolved_db_path.parent,
            self.trace_path.parent,
            self.data_dir / "sources",
            self.data_dir / "exports",
            self.data_dir / "reports",
        ):
            path.mkdir(parents=True, exist_ok=True)
        self._warn_legacy_repo_data()

    def _warn_legacy_repo_data(self) -> None:
        """旧版本把数据写在 <仓库>/data。迁移期只提示，绝不自动搬运个人数据。"""
        legacy = PROJECT_ROOT / "data" / "database" / "resumeforge.db"
        if not legacy.exists() or self.resolved_db_path.exists():
            return
        print(
            f"warning: 检测到旧版数据库 {legacy}，但当前数据目录已迁到 {self.data_dir}。\n"
            "         系统不会自动搬运个人数据。如需沿用旧库，请手动移动该文件，或设置\n"
            f"         RESUMEFORGE_DATA_DIR={PROJECT_ROOT / 'data'} 继续使用旧位置。",
            file=sys.stderr,
        )

    # 本机 loopback 判定见模块级 LOCAL_HOSTS（pydantic 不允许未注解类属性）
    def assert_model_allowed(self, base_url: str | None = None) -> None:
        """本地模式只接受本机模型端点，避免"数据存本地但推理在云端"的误导（PRD 7.9.5）。

        边界说明（不夸大能力）：
        - 只约束 ResumeForge 自己发出的模型请求；
        - 拦不住本机反向代理再转发到云端（不是网络隔离）；
        - 不约束 Agent 平台（WorkBuddy 等）自身的对话模型调用。
        """
        if not self.local_only:
            return
        target = base_url or self.llm_base_url
        host = (urlparse(target).hostname or "").lower()
        if host in LOCAL_HOSTS:
            return
        from app.core.errors import LOCAL_ONLY_VIOLATION, ResumeForgeError

        kind = "外部/云端地址"
        try:
            import ipaddress

            parsed = ipaddress.ip_address(host)
            if parsed.is_private and not parsed.is_loopback:
                kind = "局域网地址（另一台机器，不是本机推理）"
        except ValueError:
            kind = "主机名（可能是外部服务或本机反代）"
        raise ResumeForgeError(
            LOCAL_ONLY_VIOLATION,
            f"RESUMEFORGE_LOCAL_ONLY=true 时模型端点必须是本机 loopback"
            f"（localhost/127.0.0.1/::1/0.0.0.0），当前是 {kind}：{host or '(空)'}。"
            "材料不会被发送，请求已中止。若确需局域网自建推理或云端服务，"
            "请显式设 RESUMEFORGE_LOCAL_ONLY=false 并自行承担数据传输。",
            {"host": host or "", "endpoint": target},
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()

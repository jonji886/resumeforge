#!/usr/bin/env python3
"""连接自检：只用标准库，验证 .env 里的两个模型端点能否真正调通。

用法：python3 scripts/check_llm.py
不打印密钥全文，只打印前 6 位 + 长度，避免日志泄露。
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

# 自检用最小 schema：只为验证 endpoint 是否接受 json_schema 严格输出
DEMO_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}, "note": {"type": "string"}},
    "required": ["ok", "note"],
    "additionalProperties": False,
}


def load_env(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.exists():
        print(f"[FATAL] 找不到 {path}")
        sys.exit(1)
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip()
    return data


def mask(secret: str) -> str:
    """只报告"是否配置 + 长度"，不打印任何前缀——Key 的任何片段都不该出现在输出里。"""
    if not secret:
        return "<未配置>"
    return f"<已配置，长度 {len(secret)}>"


def local_only_blocked(env: dict[str, str], base_url: str) -> str | None:
    """本地模式护栏：与引擎同口径（loopback 才算本机推理）。"""
    flag = env.get("RESUMEFORGE_LOCAL_ONLY", "").strip().lower()
    if flag not in {"1", "true", "yes", "on"}:
        return None
    host = (urlparse(base_url).hostname or "").lower()
    if host in LOOPBACK_HOSTS:
        return None
    return (
        f"RESUMEFORGE_LOCAL_ONLY=true，但端点 {host or '(空)'} 不是本机 loopback；"
        "自检已中止，未发送任何请求"
    )


def post(url: str, api_key: str, payload: dict, timeout: int = 60) -> tuple[int, dict | str]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", errors="replace")
        return error.code, raw[:600]
    except Exception as error:  # 网络层错误（DNS/超时/TLS）
        return -1, f"{type(error).__name__}: {error}"


def brief(result: dict | str) -> str:
    if isinstance(result, str):
        return result
    try:
        return result["choices"][0]["message"]["content"][:200]
    except Exception:
        return json.dumps(result, ensure_ascii=False)[:300]


def check(name, base_url, api_key, model, with_schema, env=None) -> bool:
    print(f"\n=== {name} ===")
    print(f"  endpoint : {base_url}")
    print(f"  model    : {model}")
    print(f"  key      : {mask(api_key)}")
    if not api_key:
        print("  [SKIP] key 为空，先填 .env")
        return False
    blocked = local_only_blocked(env or {}, base_url)
    if blocked:
        print(f"  [BLOCKED] {blocked}")
        return False

    url = base_url.rstrip("/") + "/chat/completions"
    payload: dict = {
        "model": model,
        "messages": [{"role": "user", "content": "只回 JSON：{\"ok\": true, \"note\": \"ping\"}"}],
        "temperature": 0,
    }
    if with_schema:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "Ping", "strict": True, "schema": DEMO_SCHEMA},
        }

    started = time.monotonic()
    status, result = post(url, api_key, payload)
    elapsed = int((time.monotonic() - started) * 1000)
    print(f"  HTTP     : {status}  耗时 {elapsed} ms")
    print(f"  返回     : {brief(result)}")
    return status == 200


def main() -> int:
    env = load_env(ENV_PATH)
    print(f"读取配置：{ENV_PATH}")

    main_ok = check(
        "主模型（生成侧）· 带 json_schema 严格模式",
        env.get("RESUMEFORGE_LLM_BASE_URL", ""),
        env.get("RESUMEFORGE_LLM_API_KEY", ""),
        env.get("RESUMEFORGE_LLM_MODEL", ""),
        with_schema=True,
        env=env,
    )

    if not main_ok:
        print("\n[诊断] 上面失败时，去掉 json_schema 再试一次，区分是密钥/模型名问题还是结构化输出问题：")
        plain_ok = check(
            "主模型 · 不带 json_schema",
            env.get("RESUMEFORGE_LLM_BASE_URL", ""),
            env.get("RESUMEFORGE_LLM_API_KEY", ""),
            env.get("RESUMEFORGE_LLM_MODEL", ""),
            with_schema=False,
            env=env,
        )
        if plain_ok:
            print("\n[结论] 密钥和模型名没问题，是不支持严格 json_schema → 需要改 adapter.py 的输出方式")

    check(
        "裁判模型（审计侧）· 不带 json_schema",
        env.get("RESUMEFORGE_REVIEWER_LLM_BASE_URL", ""),
        env.get("RESUMEFORGE_REVIEWER_LLM_API_KEY", ""),
        env.get("RESUMEFORGE_REVIEWER_LLM_MODEL", ""),
        with_schema=False,
        env=env,
    )

    print("\n完成。把上面整段输出贴回来即可。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

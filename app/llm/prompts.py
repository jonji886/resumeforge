"""Prompt 版本化读取：每个 Prompt 文件带 prompt_version，写入 Trace 保证可复现。"""

from __future__ import annotations

import re
from pathlib import Path

PROMPTS_DIR = Path(__file__).with_name("prompts")


def load_prompt(name: str) -> tuple[str, str]:
    path = PROMPTS_DIR / f"{name}.md"
    if not path.exists():
        raise FileNotFoundError(f"Prompt 不存在: {path}")
    text = path.read_text(encoding="utf-8")
    match = re.search(r"^prompt_version:\s*(\S+)\s*$", text, flags=re.MULTILINE)
    if match is None:
        raise ValueError(f"Prompt {name} 缺少 prompt_version 声明")
    return text, match.group(1)

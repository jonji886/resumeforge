"""SKILL.md ↔ CLI 一致性（P1-1）。

文档里写的每个 `python -m resumeforge ...` 命令，都必须在真实参数解析器里存在。
这是防止"文档教用户跑一个不存在的命令"的唯一确定性手段。
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest

from app.cli.commands import build_parser
from resumeforge.v4 import build_parser as build_v4_parser

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "SKILL.md"
COMMAND_RE = re.compile(r"-m\s+resumeforge(?:\.\w+)?\s+([A-Za-z][\w-]*)(?:\s+([A-Za-z][\w-]*))?")


def _command_map(parser: argparse.ArgumentParser) -> dict[str, set[str] | None]:
    """命令名 → 子命令集合（None 表示该命令没有子命令）。"""
    mapping: dict[str, set[str] | None] = {}
    for action in parser._actions:  # noqa: SLF001 - argparse 没有公开枚举子命令的 API
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            for name, sub_parser in action.choices.items():
                nested: set[str] = set()
                for nested_action in sub_parser._actions:  # noqa: SLF001
                    if isinstance(nested_action, argparse._SubParsersAction):  # noqa: SLF001
                        nested |= set(nested_action.choices)
                mapping[name] = nested or None
    return mapping


def test_skill_commands_exist_in_cli():
    mapping = _command_map(build_parser())
    # V4 命令（judge / benchmark-* 等）由 resumeforge/__main__.py 分派，单独合并进来。
    mapping.update(_command_map(build_v4_parser()))
    text = SKILL.read_text(encoding="utf-8")
    pairs = COMMAND_RE.findall(text)
    assert pairs, "SKILL.md 里没有解析到任何 CLI 命令，正则或文档结构已失效"
    unknown: list[str] = []
    for command, action in pairs:
        if command not in mapping:
            unknown.append(command)
            continue
        if action and not action.startswith("-"):
            actions = mapping[command]
            if actions is not None and action not in actions:
                unknown.append(f"{command} {action}")
    assert not unknown, f"SKILL.md 引用了不存在的命令：{sorted(set(unknown))}"


def test_skill_documents_doctor_and_pipeline():
    text = SKILL.read_text(encoding="utf-8")
    assert "resumeforge doctor" in text, "首次使用必须能自检环境"
    assert "-m resumeforge pipeline" in text, "首次使用应复用一键 pipeline"


@pytest.mark.parametrize("phrase", [
    "report html",              # 已移除的陷阱命令
    "--require-verify",         # 未实现过的参数
])
def test_skill_has_no_removed_or_invented_commands(phrase: str):
    assert phrase not in SKILL.read_text(encoding="utf-8")

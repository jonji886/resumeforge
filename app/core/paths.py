"""用户数据目录隔离：公开包与个人信息物理分离。

默认 ~/.resumeforge/，可用 RESUMEFORGE_HOME 覆盖。所有 V4 中间产物只能写到这个目录。
"""

from __future__ import annotations

import os
from pathlib import Path

SUBDIRS = ("config", "profile", "jobs", "outputs", "evaluations", "feedback", "logs", "mappings", "interviews")


def user_home() -> Path:
    raw = os.environ.get("RESUMEFORGE_HOME")
    return Path(raw).expanduser().resolve() if raw else (Path.home() / ".resumeforge").resolve()


def ensure_user_home() -> Path:
    home = user_home()
    for name in SUBDIRS:
        (home / name).mkdir(parents=True, exist_ok=True)
    return home


def safe_user_path(relative: str) -> Path:
    """只允许访问用户数据目录下的相对路径，阻止绝对路径与 .. 穿透。"""
    if not relative or Path(relative).is_absolute():
        raise ValueError("路径必须是用户数据目录下的相对路径")
    home = user_home()
    target = (home / relative).resolve()
    if not target.is_relative_to(home):
        raise ValueError("路径尝试越出用户数据目录")
    return target

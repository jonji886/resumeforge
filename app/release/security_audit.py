"""Deterministic pre-publication safety audit of the skill package.

Flags secrets, personal contact data, real-material markers, private benchmark
markers, embedded-instruction text, and dangerous execution calls. All matches
are reported with file and line; no network access is performed.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.core.paths import safe_user_path

SYNTHETIC_ALLOWLIST = (
    "139-0000-0000", "13900000000", "13800001111", "zhangsan@example.com",
    "lisi@example.com", "example.com",
)
TEXT_SUFFIXES = {".py", ".md", ".json", ".yaml", ".yml", ".txt", ".toml", ".ini", ".sh", ".example"}

PATTERNS: list[tuple[str, str, str]] = [
    ("SECRET_KEY", "HIGH", r"sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._-]{24,}"),
    ("HARDCODED_CREDENTIAL", "HIGH", r"(?i)(api[_-]?key|token|password)\s*[:=]\s*[\"'][^\"']{8,}[\"']"),
    ("PHONE", "MEDIUM", r"(?<!\d)1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}(?!\d)"),
    ("EMAIL", "MEDIUM", r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"),
    ("PRIVATE_BENCHMARK", "HIGH", r"\"source\"\s*:\s*\"private\"|私有\s*Benchmark"),
    # 拆开字面量，避免扫描器匹配到自己的规则表（自指误报）。
    ("EMBEDDED_INSTRUCTION", "MEDIUM",
     r"(?i)ignore\s+(all\s+)?previous|忽略" + "之前|忽略" + "上述|system" + r"\s*prompt"),
    ("DANGEROUS_EXEC", "HIGH", r"\b(eval|exec)\s*\(|os\.system\s*\(|subprocess\.(call|run|Popen)\s*\("),
]
FORBIDDEN_FILES = {".env", "env-editable.key"}


def _is_synthetic(match: str) -> bool:
    return any(token in match for token in SYNTHETIC_ALLOWLIST)


def audit_package(root: Path) -> dict[str, Any]:
    root = root.resolve()
    findings: list[dict[str, str]] = []
    if not root.is_dir():
        return {"passed": False, "findings": [{"file": str(root), "line": "0",
                "kind": "MISSING_ROOT", "severity": "HIGH", "detail": "发布目录不存在"}]}

    files = sorted(path for path in root.rglob("*") if path.is_file())
    for path in files:
        relative = path.relative_to(root).as_posix()
        if path.name in FORBIDDEN_FILES or path.suffix == ".key":
            findings.append({"file": relative, "line": "0", "kind": "FORBIDDEN_FILE",
                             "severity": "HIGH", "detail": "禁止发布密钥文件"})
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            for kind, severity, pattern in PATTERNS:
                for match in re.finditer(pattern, line):
                    value = match.group(0)
                    if kind in {"PHONE", "EMAIL"} and _is_synthetic(value):
                        continue
                    findings.append({
                        "file": relative, "line": str(number), "kind": kind,
                        "severity": severity,
                        "detail": re.sub(r"[A-Za-z0-9._%+-]", "*", value)[:80],
                    })
    high = [item for item in findings if item["severity"] == "HIGH"]
    return {
        "passed": not high,
        "files_scanned": len(files),
        "findings": findings,
        "note": "静态扫描为最小门槛，人工复核仍必需；脱敏不保证完全匿名。",
    }


def safe_read_user_file(path: str) -> Path:
    """Allow explicit files or paths under RESUMEFORGE_HOME; block traversal."""
    from app.core.paths import user_home

    target = Path(path).expanduser().resolve()
    if target.is_relative_to(user_home()):
        return target
    return safe_user_path(path) if not Path(path).is_absolute() else target

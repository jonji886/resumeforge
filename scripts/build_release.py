#!/usr/bin/env python3
"""Assemble a clean public skill package and run the security gate."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.release.security_audit import audit_package  # noqa: E402

OUT = ROOT / "dist" / "resumeforge"
DIRS = ("app", "resumeforge", "references", "schemas", "examples", "docs", "benchmark")
FILES = ("SKILL.md", "README.md", "CHANGELOG.md", "requirements.txt",
         "requirements-optional.txt", "pyproject.toml")
IGNORED = {"__pycache__", ".pytest_cache", ".venv", "data", ".tmp", "runs"}
# 内部实施报告不进公开包（含本机绝对路径）
SKIP_DOCS = {"IMPLEMENTATION_REPORT_2026-12-09.md", "P2_IMPLEMENTATION_REPORT.md"}


def copy_tree(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for item in source.rglob("*"):
        if any(part in IGNORED for part in item.parts):
            continue
        if item.is_dir():
            continue
        if item.suffix == ".pyc" or item.name.endswith(".key") or item.name == ".env":
            continue
        relative = item.relative_to(source)
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for name in DIRS:
        copy_tree(ROOT / name, OUT / name)
    for name in FILES:
        shutil.copy2(ROOT / name, OUT / name)
    for skipped in SKIP_DOCS:
        target = OUT / "docs" / skipped
        if target.exists():
            target.unlink()
    for name in ("export_schemas.py", "run_tests.sh", "p2_benchmark.py"):
        target = OUT / "scripts" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "scripts" / name, target)

    report = audit_package(OUT)
    report_path = ROOT / "dist" / "security_audit.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"package: {OUT}")
    print(f"files scanned: {report['files_scanned']}")
    print(f"findings: {len(report['findings'])}")
    print(f"passed: {report['passed']}")
    if not report["passed"]:
        for finding in report["findings"][:20]:
            print(finding)
        raise SystemExit(1)


if __name__ == "__main__":
    main()

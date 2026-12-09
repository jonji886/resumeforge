#!/usr/bin/env bash
# 每次跑测试都用全新的 TMPDIR：沙箱里 pytest 的临时目录 broker 会因残留报 EEXIST。
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p .pytesttmp
RUNTMP="$(mktemp -d .pytesttmp/runtest.XXXXXX)"
TMPDIR="$RUNTMP" .venv/bin/python -m pytest -q

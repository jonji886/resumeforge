#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
RUNTMP="$(mktemp -d ../.pytesttmp/runtest.XXXXXX)"
TMPDIR="$RUNTMP" .venv/bin/python -m pytest -q

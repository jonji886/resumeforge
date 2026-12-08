#!/usr/bin/env bash
# ResumeForge 一键自检：跑单元测试 + 真实简历链路，结果写进 reports/ 下的日志。
# 用法：
#   bash scripts/run_all.sh            # 只跑测试（不花钱）
#   bash scripts/run_all.sh --with-llm # 测试 + analyze-resume（会调用大模型，产生费用）
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

mkdir -p reports
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="reports/run_${STAMP}.log"
LATEST="reports/latest.log"

{
  echo "=== ResumeForge 自检 $(date '+%Y-%m-%d %H:%M:%S') ==="
  echo "工作目录: $ROOT"
  echo "Python: $(command -v python3) $(python3 -V 2>&1)"
  echo

  echo "--- [1/2] 单元测试 ---"
  python3 -m pytest -q tests/unit 2>&1
  PYTEST_EXIT=$?
  echo "PYTEST_EXIT=$PYTEST_EXIT"
  echo

  if [[ "${1:-}" == "--with-llm" ]]; then
    echo "--- [2/2] 真实简历链路 analyze-resume ---"
    python3 -m resumeforge analyze-resume data_resume.md 2>&1
    echo "ANALYZE_EXIT=$?"
  else
    echo "--- [2/2] 跳过 analyze-resume（未带 --with-llm，避免产生模型费用）---"
  fi

  echo
  echo "=== 结束 $(date '+%Y-%m-%d %H:%M:%S') ==="
} 2>&1 | tee "$LOG"

cp "$LOG" "$LATEST"
echo
echo "日志已保存: $LOG"
echo "同时更新:   $LATEST"

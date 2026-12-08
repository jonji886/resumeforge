# ResumeForge V4

基于个人事实库、证据追溯、独立审计与评测的岗位定制简历 Skill。Python 3.11+，SQLite + 本地文件，无服务端、无前端。

## 设计底线

- 不编造经历、职责、技能、数字或项目；不把参与写成主导。
- 模型提取结果只是"与原文一致"，不等于用户确认或客观真实。
- 每份简历都过 Rule Auditor → Claim Verifier → HR Judge；事实错误不可被高分抵消。
- 自动修复最多两轮；导出必须经用户明确确认。
- 用户数据默认在 `~/.resumeforge/`，不进入发布包，不默认上传。

## 安装

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export RESUMEFORGE_HOME="$HOME/.resumeforge"
export RESUMEFORGE_DATA_DIR="$RESUMEFORGE_HOME/data"
```

输入格式：Markdown/TXT 原生支持；DOCX/PDF 安装 `requirements-optional.txt` 后支持；图片由 Agent 视觉能力读取后通过 `--text` 提供，引擎不假装已解析。导出目前为 Markdown + JSON + diff。

配置模型端点（可选；不配置时 Agent 可在对话中做语义步骤，但没有独立模型评审）：
`RESUMEFORGE_LLM_BASE_URL` / `RESUMEFORGE_LLM_API_KEY` / `RESUMEFORGE_LLM_MODEL`。
独立 reviewer 端点单独配置；`RESUMEFORGE_LOCAL_ONLY=true` 强制只连本机模型。

## 快速使用

```bash
PYTHONPATH=scripts .venv/bin/python -m resumeforge status
PYTHONPATH=scripts .venv/bin/python -m resumeforge analyze-resume resume.md
PYTHONPATH=scripts .venv/bin/python -m resumeforge analyze-jd jd.md
PYTHONPATH=scripts .venv/bin/python -m resumeforge gaps --jd <jd_id>
PYTHONPATH=scripts .venv/bin/python -m resumeforge resume generate --jd <jd_id>
PYTHONPATH=scripts .venv/bin/python -m resumeforge report export <resume_version_id>
PYTHONPATH=scripts .venv/bin/python -m resumeforge judge --jd jd.md --resume out.md
```

## 模块

| 层 | 位置 | 职责 |
|---|---|---|
| Runtime | `app/domain`, `app/services`, `app/audit`, `app/workflow`, `app/mapping`, `app/interview`, `app/generation` | 事实、JD、缺口、生成、确定性审计 |
| Evaluation | `app/evaluation` | 隔离 HR Judge、Benchmark、盲评、门禁与修复 |
| Feedback | `app/feedback` | 六类反馈、偏好/缺陷分离、授权导出 |
| Improvement | `app/improvement` | Badcase → Benchmark → 回归 → 发布门禁 |
| Release | `app/release` | 发布包安全扫描与不可信输入边界 |

## 测试

```bash
RUNTMP=$(mktemp -d ../.pytesttmp/runtest.XXXXXX)
TMPDIR="$RUNTMP" .venv/bin/python -m pytest -q
```

测试全部使用合成数据或通过 Mock，不调用真实模型。沙箱环境需要每次新建 TMPDIR（详见 `docs/testing_strategy.md`）。

## 版本

0.1.0。未发布到公开 Skill Hub。详见 `CHANGELOG.md`。

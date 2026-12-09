# VALIDATION

可复现的验证说明。**任何测试数字都必须来自这里描述的命令实际执行结果**，禁止把历史
数字抄进新报告。

## 测试环境（本次实测，2026-12-09）

| 项 | 值 |
|---|---|
| OS | macOS (darwin 25.x) |
| Python | 3.14.3（`.venv`） |
| 依赖 | pydantic 2.x / pydantic-settings / httpx / pytest 8.x（`requirements.txt`） |
| 数据目录 | 测试内全部重定向到 `tmp_path` 或 `RESUMEFORGE_DATA_DIR`，不触碰真实 `~/.resumeforge` |
| 网络 | **不联网**。模型侧全部用 fake/stub 注入 |

## 安装

```bash
cd <skill root>
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt      # 可选：-r requirements-optional.txt（DOCX/PDF 输入）
```

## 执行

```bash
bash scripts/run_tests.sh
# 等价于：mkdir -p .pytesttmp && TMPDIR=$(mktemp -d .pytesttmp/runtest.XXXXXX) .venv/bin/python -m pytest -q
```

沙箱环境必须每次新建 `TMPDIR`（pytest 临时目录 broker 残留会报 `EEXIST`）；这不是产品缺陷。

## 测试分层与实际结果

| 层 | 位置 | 用例数 | 是否调真实模型 | 结果 |
|---|---|---|---|---|
| Unit | `tests/unit/` | 224 | 否（fake/stub） | PASS |
| Integration | `tests/integration/` | 9 | 否（合成材料 + fake LLM） | PASS |
| Regression | `tests/regression/` | 1 | 否 | PASS |
| **合计** | | **234** | | **234 passed, 0 failed, 0 skipped** |

命令：`bash scripts/run_tests.sh` → `234 passed in 24.19s`（2026-12-09 实测；耗时随机器负载浮动，以 passed 数为准）。

### 与 P0/P1 对应的新增覆盖

| 需求 | 测试文件 | 覆盖点 |
|---|---|---|
| P0-1 闭环 | `tests/unit/test_export_closure.py` | 未执行/FAIL/ERROR 三种状态；审批指纹失效；参数契约；中途失败不落文件 |
| P0-1 端到端 | `tests/integration/test_e2e_pipeline.py` | 输入文件 → 提取 → JD → 缺口 → 生成 → 审计 → 审批 → 导出（含阻塞路径） |
| P0-2 隐私边界 | `tests/unit/test_local_only.py` | local_only 拒绝云端/局域网、无静默回退、Key 不外泄、Trace 只存 hash |
| P1-1 环境体检 | `tests/unit/test_doctor.py` | 结构化 PASS/WARN/FAIL、不联网、不显示 Key、退出码 |
| P1-1 文档一致性 | `tests/unit/test_skill_doc_consistency.py` | SKILL.md 里每个命令都存在于真实解析器 |
| P1-2 评审能力 | `tests/unit/test_hr_judge_mode.py` | HEURISTIC / LLM_JUDGE / ERROR 语义与导出侧透出 |
| P2 对照实验骨架 | `tests/unit/test_p2_bench.py` | 数据集分层、三个 verdict、Gold 命中、分母纪律、mock 落盘 |
| P2 审计误报回归 | `tests/unit/test_p2_badcase_fixes.py` | 日期/相邻数字不误判、协助项目经理不算拔高 |
| P2 审计探针 | `tests/unit/test_audit_probe.py` | 运营召回 10/10、规则命中 ≥0.8（当前 1.0）、干净控制 0 误报、A 组 0 阻断 |

## 真实模型验证（不属自动化套件，需手动、会产生费用）

| 项 | 命令 | 前置 | 记录 |
|---|---|---|---|
| 端点连通 | `.venv/bin/python -m resumeforge llm-check --role all` | 配置 `RESUMEFORGE_LLM_*` / `RESUMEFORGE_REVIEWER_LLM_*` | 打印实际 base_url/model/latency，不打印 Key |
| strict schema 实测 | `RESUMEFORGE_LIVE_LLM=1 .venv/bin/python -m pytest tests/evaluation/check_strict_schema_live.py -q` | 同上 | 默认 skip；未执行即不得声称已验证 |
| 语义审计 / Claim 核验 | `audit run <rv> --semantic` / `--verify` | 配置独立 reviewer | 慢（实测单次 1–2 分钟），成本按调用计 |

最近一次真实模型端到端结论见 `docs/implementation_status.md` 的"真实模型实测"一节；
该节记录的是当时的实测结果，不代表当前代码体积/延迟，也不代表已校准。

## 审计探针（P2，零成本，可重复）

```bash
.venv/bin/python scripts/p2_benchmark.py --audit-probes benchmark/audit_probes.json
```

18 条确定性探针（10 违规 + 8 干净控制），不调模型。当前：运营召回 1.000、
规则命中率 1.000、干净控制误报 0.000。

## 真实模型评测（P2，已执行）

2026-12-09 用 `deepseek-flash` 跑了两批对照实验（dev 10 + holdout 5，A/B/C 三组）：
共 38 次调用、约 25k token、墙钟 < 40 s。原始输出在 `benchmark/runs/`（本地、已 gitignore），
汇总与结论见 `docs/benchmark/benchmark_evaluation_report.md`。该实验**不是**自动化套件的一部分，
重跑需模型预算。

## 已知限制

- 未做真实 HR 人工标注校准：HR Judge 的权重与阈值是工程默认值，无外部效度证据。
- 未覆盖 Windows；只在 macOS + Python 3.14 上实测。
- DOCX/PDF 解析依赖未在本机安装，只验证了"缺依赖显式报错"路径。
- 概率能力（语义审计、Claim 核验）只按样本报告，禁止外推为准确率。

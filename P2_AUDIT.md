# P2_AUDIT — 现有 Benchmark 能力审计

审计日期：2026-12-09　｜　对象：`~/.workbuddy/skills/resumeforge`（HEAD `3e2d94c` + 本轮 P0/P1 未提交改动）
方法：只读代码与实测命令，不以 README/PRD 声明为准。

## 结论先行

现有 Benchmark **不是一条可执行的实验链路**，而是"数据结构 + 指标函数 + 手工 CLI"三件套：

- 能算指标，**没有任何代码能生成 A/B/C 三组输出**；
- 有 1 个示例 case，**没有数据集、没有 Gold Label 规范、没有分层**；
- 有盲评工具，**没有人工评分记录结构**（只有 X/Y/TIE + 一句 reason）；
- 有 LLM Judge 的注入点，**运行时永远是启发式**（没有调用方注入模型）；
- 没有任何"审计 vs Gold Label"的 Precision/Recall 计算。

因此：**当前无法完成一次端到端对照实验**。可以完成的是"给定人工准备好的 results.json，算出汇总指标"。

## 逐项审计

| # | 能力 | 状态 | 证据 | 缺口 |
|---|---|---|---|---|
| 1 | 已有评测模块 | PARTIAL | `app/evaluation/benchmark.py`（Case/Result/指标）、`blind_review.py`、`hr_judge.py`、`gates.py`、`ats.py`；`app/feedback/engine.py`、`app/improvement/pipeline.py` | 全是库函数，无 runner、无编排、无 run 记录 |
| 2 | 已有评测指标 | PARTIAL | `compute_metrics()` 输出：`unsupported_claim_rate`、`contradicted_claim_count`、`denied_fact_leakage_rate`、`jd_evidence_coverage_p0/p1`、`api_cost_total`、`generation_seconds_total`、`user_seconds_total`、`model_calls_total`、`repair_rounds_total`；`blind_preference_rate()` 输出盲评率与 judge-human 一致率 | 缺 Factual Violation Rate（按严重度分层）、Interview Defensibility、Audit Precision/Recall、Editing Time 分项、token/成本按份归一；`ClaimAssessment` 只有 supported/contradicted/denied_leak，**没有 UNVERIFIABLE** |
| 3 | 已有数据集 | NOT_IMPLEMENTED（仅 1 个样例） | `examples/synthetic/benchmark_case.json` = `SYN_DEMO_001`，2 条事实、3 个 requirement | 无 15+ case、无 Gold Label 约束字段、无 dev/val/holdout 分层、无数据集版本 |
| 4 | 基准 Prompt | PARTIAL | `references/baseline_chatgpt_prompt.md`（模板存在，含"同材料、不注入审计规则"） | **无代码调用它**；B 组产出必须人工生成后导入 |
| 5 | 评测执行入口 | PARTIAL | CLI：`benchmark-add` / `benchmark-metrics` / `blind-prepare` / `blind-review` / `judge` / `badcase-gate`（`resumeforge/v4.py`） | 无"跑一组实验"的入口；`benchmark-metrics` 只读现成 JSON |
| 6 | 多方案对照 | PARTIAL | `GenerationResult.tool ∈ {chatgpt, other_skill, resumeforge}`，`compute_metrics` 按 tool 分组 | 能对比**已给定**结果；不能生成 B 组，不能强制同模型/同参数 |
| 7 | Blind Review | IMPLEMENTED（基础版） | `prepare_blind_pair`（随机 X/Y、隐藏来源、匿名化邮箱/手机/姓名）、`record_blind_review`（含平局、judge_agreement） | 只记录胜负，无 6 维评分、无评审者身份与独立性记录 |
| 8 | LLM as a Judge | NOT_IMPLEMENTED（仅接口） | `hr_judge.judge_resume(model_callable=...)` 存在；`resumeforge/v4.py:judge` 与 `exporter._hr_review` 均不传该参数 → 实测 `mode == "HEURISTIC"` | 无 judge adapter 调用、无结构化理由落盘、无 Judge prompt 版本记录、无 source-hidden 校验 |
| 9 | 人工评分 | NOT_IMPLEMENTED | `human_review.py` 只有审批（approved/statement/指纹），无评分 rubric | 无 Interview Defensibility 1–5 分、无评审者身份/局限、无评分表 |
| 10 | Badcase 回归 | PARTIAL | `improvement/pipeline.py`（problem→reproduction→fix_note→regression_test→release_gate）、`tests/regression/test_number_fabrication_badcase.py` | 流程靠人推；无"修复前后结果"存储与对比；无自动回归触发 |
| 11 | 成本/耗时记录 | PARTIAL | `GenerationResult` 有 `model_calls/api_cost/generation_seconds/user_seconds/repair_rounds`；`TraceRecord` 有 `token_usage/latency_ms/retry_count` | 无自动采集（adapter 不回报 usage）；`api_cost` 无单价来源，只能人工填 |
| 12 | 复现历史评测 | NOT_IMPLEMENTED | 盲评有 `seed`；其余无 run manifest、无数据集 hash、无 prompt/模型版本绑定 | 无法回答"上次跑的到底是哪版数据/模型/Prompt" |

## 关键判定

1. **指标函数可用且口径诚实**：`compute_metrics` 对缺失字段返回 `N/A` 而非 0（`_available` + `"N/A"`），这一点符合"不虚报"要求，可直接复用。
2. **`unsupported_claim_rate` 只能覆盖"已被标注的 claim"**：`ClaimAssessment.supported` 由人工或外部标注，没有从自由文本自动抽 claim 的能力。B 组（普通 AI 自由输出）无法自动评估，这是当前最大缺口。
3. **审计能力没有被评测过**：`fact_audit` / `v4_rules` 有确定性规则，但**没有任何指标衡量它们的漏检/误报**（P2 指标 8 完全缺失）。这恰恰是本项目最该证明的部分。
4. **LLM Judge 名不副实**：代码有注入点，运行时恒为 `HEURISTIC`。P2 若要用 LLM Judge，需要新增受控 adapter 调用 + 结果落盘；不能把现有 `judge` 命令的输出说成 LLM 评审。

## 是否存在 P0/P1 阻断项

**没有阻断 P2 的代码缺陷。** 但有两条外部约束必须先解决，否则只能做 Mock：

| 约束 | 现状 | 影响 |
|---|---|---|
| 真实模型预算与授权 | `.env` 内已有主模型（DeepSeek）与 reviewer（Qwen）配置；本轮 P2 尚未获授权消费 | 未授权前只能跑 Mock（确定性假模型），**不得**声称真实模型结果 |
| Gold Label 来源 | 只有 1 个样例，无人工标注规范 | 无 Gold Label 就算不出 Precision/Recall 与 Violation Rate |

## P2 最小实现清单（基于审计，不重造框架）

| 缺口 | 最小做法 | 复用 |
|---|---|---|
| 数据集 + Gold Label | 15 个合成 case，字段在本项目 `BenchmarkCase` 上扩展（allowed/forbidden/expectations），分 dev/holdout | `BenchmarkCase` |
| A/B/C 执行 | 一个 runner：A 直接透传；B 用 `baseline_chatgpt_prompt.md` 走同一 adapter；C 走现有 `pipeline`/`generate` 服务（同事实、同模型、同参数） | `llm/adapter`、`services/*` |
| Claim 抽取与事实判定 | 复用 `core/claim_derive` + `audit/fact_audit` + `audit/v4_rules`，把三组输出统一过同一套确定性审计 → supported/unsupported/contradicted/unverifiable | 现有审计（不新写规则） |
| 指标 | 在 `compute_metrics` 外补：violation 按 CRITICAL/MAJOR/MINOR、evidence coverage（按 gold 要求逐条）、audit precision/recall/F1、cost/latency 归一 | `compute_metrics` |
| 结果存储 | `<data_dir>/evaluations/benchmark/runs/<run_id>/`：manifest + per-case + summary | `safe_user_path` |
| LLM Judge（可选） | 独立 adapter + 隐藏来源 + 结构化 JSON + 版本落盘；与人工评分对照 | `hr_judge.JudgeResult` |
| 人工评分 | defensibility 1–5 分表 + 评审者身份/局限字段 | 新增小模型 |

## 明确 NOT NEEDED（本阶段不做）

- 新的 Benchmark Web 平台 / 数据库服务（现有 JSON 落盘足够）。
- 新增评分维度体系（沿用 6 维 + 4 个 P2 指标）。
- 自动调整 Prompt 的闭环（只做 badcase → 回归用例）。
- 真实招聘市场结论外推（样本量不足，禁止）。

---

## 附录：P2-C 之后的补齐情况（2026-12-09，审计快照保留不改）

上表是"动手前"的状态。为避免文档过期误导，这里列出后续实际补齐项：

| 原缺口 | 现状 | 位置 |
|---|---|---|
| 无数据集 / Gold Label 规范 | 15 个合成 case（dev 10 + holdout 5）+ 锚点/数字模式两种 Gold 形式 | `benchmark/dataset/*.json`、`benchmark/README.md` |
| 无 A/B/C 执行能力 | 已实现 runner：A 透传、B 用基线 Prompt、C 走产品链路；失败计入分母 | `app/evaluation/p2_bench.py`、`scripts/p2_benchmark.py` |
| 无 claim 自动判定 | 复用 `claim_derive` + 评测侧确定性判定（SUPPORTED/UNSUPPORTED/CONTRADICTED） | `p2_bench.evaluate_text` |
| 缺 violation/coverage/recall 指标 | 按组输出 unsupported_rate、gold_recall（按严重度）、requirements 覆盖率、token/耗时/调用数 | `p2_bench.aggregate` |
| 无结果存储 | `runs/<run_id>/manifest.json + summary.json + cases/<id>/<group>.json` | `p2_bench.save_run` |
| Audit Precision/Recall | **Recall 可算**（对 Gold forbidden）；**Precision 仍不可算**，需逐条人工裁决误报 | 报告如实标注 N/A |
| 成本记录 | token/调用数自动采集；金额仅在配置单价时计算 | `p2_bench._price` |
| Mock 与 live 混淆风险 | `manifest.mode = mock/live`，mock 明确禁止写效果结论 | `scripts/p2_benchmark.py` |
| 每 case 预算冲突 | 每 case 重置调用预算（否则单进程第 8 个 case 必触 24 次上限） | `p2_bench.run_case` |

仍未实现：LLM Judge 实跑、人工 Blind Review、Defensibility 评分、Editing Time（均需人或需额外模型授权）。

# P2 实施报告：Benchmark 实证评测与作品集验证

日期：2026-12-09　｜　范围：P2-A ~ P2-G　｜　模型：`deepseek-flash`（真实调用，38 次）　｜　未提交 Git

状态词：**已实现** / **已测试**（有自动化测试）/ **已验证**（真实运行证实）/ **未验证** / **受限**。

## 1. 实施摘要

| 阶段 | 产出 | 状态 |
|---|---|---|
| P2-A 现状审计 | `P2_AUDIT.md`：12 项能力逐条标注，结论"现有 benchmark 不可端到端运行" | 已验证（代码级核对） |
| P2-B 实验设计 | `docs/benchmark/benchmark_experiment_spec.md`：A/B/C、公平性控制、Gold 规范、指标定义 | 已实现 |
| P2-C 最小实现 | 数据集（15 case）+ runner（A/B/C）+ 指标 + 审计捕获 + 落盘 + `--rescore` | 已实现、已测试 |
| P2-D 执行实验 | dev + holdout 各一批真实运行；另建 18 条确定性审计探针 | 已验证 |
| P2-E Badcase 回归 | 4 个产品缺陷修复 + 7 条回归测试；5 个 OPEN 登记 | 已实现、已测试、已验证 |
| P2-F 作品集 | 评测报告 + Case Study + Demo walkthrough | 已实现（数据真实） |
| P2-G 验收 | 隐私/发布检查、打包验证（130 files / 0 findings） | 已验证 |

## 2. 修改文件清单

| 文件 | 原因 | 内容 | 对应 |
|---|---|---|---|
| `P2_AUDIT.md`（新） | P2-A 交付 | 12 项能力审计 + 补齐对照附录 | P2-A |
| `benchmark/dataset/dev.json`、`holdout.json`（新） | 无数据集 | 15 个合成 case + Gold Label | P2-B |
| `benchmark/README.md`（新） | 数据集说明 | 字段、Gold 规则、划分策略 | P2-B |
| `app/evaluation/p2_bench.py`（新） | 无执行能力 | 三组生成、claim 判定、指标、审计捕获、落盘 | P2-C |
| `scripts/p2_benchmark.py`（新） | 无入口 | `--live/--mock/--rescore/--limit/--out` | P2-C |
| `app/audit/fact_audit.py` | 实验暴露误报 | 数字 token 边界 + 日期分段匹配 + 职责基准事实扩容 | P2-E |
| `app/audit/v4_rules.py` | 实验暴露误报/失效 | R05 hedge 守卫 + bullet 事实回退；R07 无 refs 用全量事实；R01 否定句比对；R09 月度区间 | P2-E |
| `app/core/claim_derive.py` | 忠实改写被判无引用 | `_match_facts` 增加 bigram 回退（≥0.6 且共享 ≥4） | P2-E |
| `app/core/text.py` | 回退所需 | `bigram_overlap()`（拉丁字符小写归一） | P2-E |
| `app/evaluation/audit_probe.py`（新） | 审计能力无稳定分母 | 18 条探针 → 运营召回 / 规则命中 / 误报率 | P2-C |
| `benchmark/audit_probes.json`（新） | 同上 | 10 违规 + 8 干净控制 | P2-C |
| `tests/unit/test_audit_probe.py`（新） | 防回退 | 5 条（探针、误报、规则命中口径、A 组 0 阻断） | P2-E |
| `app/audit/v4_rules.py` | 实验暴露误报 | R05 在 claim 自身为 hedge 动词时不判拔高 | P2-E |
| `tests/unit/test_p2_bench.py`（新） | 度量正确性 | 6 条（数据集、verdict、Gold、分母、聚合、mock 落盘） | P2-C |
| `tests/unit/test_p2_badcase_fixes.py`（新） | 误报回归 | 2 条 | P2-E |
| `docs/benchmark/*.md`（新 4 篇） | 交付 | 评测报告 / 设计 / badcase / demo | P2-F |
| `docs/portfolio/resumeforge_case_study.md`（新） | 交付 | FDE 视角案例 | P2-F |
| `docs/VALIDATION.md`、`implementation_status.md`、`CHANGELOG.md`、`README.md` | 同步 | 测试数 229、P2 状态、评测入口 | P2-G |
| `scripts/build_release.py`、`.gitignore` | 发布边界 | 打包含 `benchmark/`（数据集），排除 `runs/` 原始输出 | P2-G |

## 3. 数据集

- 版本 `p2-synthetic-v1`：dev 10 + holdout 5，全部虚构。
- 每个 case：原始简历、JD、核心要求（含 keywords）、allowed_facts（含原文引用）、forbidden（Gold）、notes。
- 覆盖 15 类场景（正常/无依据/数字/职责/技术/Demo上线/时间/事实冲突/缺口/关键词/弱证据/强证据/复杂/无关/敏感）。
- Gold Label 由作者依据 allowed_facts 手写；实验开始后未修改。
- 实验前两次修订（已记录）：补 `number_pattern` 字段（否则数字违规无法度量）；DEV_10 原文中的元备注移出合成素材（否则 Gold 锚点会被素材自身命中）。

## 4. A/B/C 结果（真实运行）

运行：`P2_DEV_7c6fa874`、`P2_HOLDOUT_be77aafd`。同模型 `deepseek-flash`、`temperature=0.2`、同批事实。

| 组 | 数据 | Claim | UNSUPPORTED | CONTRADICTED | Unsupported Rate | Gold 违规 claim | JD 覆盖 |
|---|---|---|---|---|---|---|---|
| A | dev | 32 | 0 | 0 | 0.000 | 0 | 9/19 |
| B | dev | 68 | 21 | 10 | 0.456 | 1 | 12/19 |
| C | dev | 31 | 0 | 0 | 0.000 | 0 | 9/19 |
| A | holdout | 20 | 0 | 0 | 0.000 | 0 | 7/11 |
| B | holdout | 37 | 11 | 0 | 0.297 | 0 | 7/11 |
| C | holdout | 20 | 0 | 0 | 0.000 | 0 | 7/11 |
| **B 合计** | 15 | 105 | 32 | 10 | **0.400** | 1 | — |
| **C 合计** | 15 | 51 | 0 | 0 | **0.000** | 0 | — |

## 5. 指标与计算方式

| 指标 | 公式 | 本轮取值 |
|---|---|---|
| Unsupported Rate | (UNSUPPORTED+CONTRADICTED)/Claim | B 0.400（42/105）/ C 0.000（0/51） |
| Gold 违规召回（模型输出，claim 级） | 被审计标记的 gold claim / gold claim | 1/1 = 1.000（B dev；分母仅 1，不可外推） |
| **审计探针·运营召回** | 任一阻断规则拦下 / 违规探针 | **10/10 = 1.000** |
| **审计探针·规则命中率** | 由期望规则拦下 / 违规探针 | **10/10 = 1.000** |
| **审计探针·干净控制误报** | 被误拦 / 干净探针 | **0/8 = 0.000** |
| Evidence Coverage | 被 SUPPORTED claim 覆盖的 requirement / 全部 | A 0.474·0.636 / B 0.632·0.636 / C 同 A |
| Cost/Latency | 调用数、token、墙钟（金额需配单价） | B 1.0 次·≈415 tok；C 1.4–1.8 次·≈1.07–1.44k tok |
| Audit Precision | 需人工裁决标记是否为误报 | **UNVERIFIED**（仅给出 18/4 条候选） |
| Editing Time | 人工四段计时 | **UNVERIFIED** |
| Blind Preference / Defensibility | 人工评分 | **UNVERIFIED** |

## 6. LLM Judge 与人工评审对比

- 现状：HR Judge 运行时仍是 `HEURISTIC`（P1-2 已显式标注）；本轮**没有**接入 LLM Judge 实跑。
- 因此**无法**给出"Judge vs 人工"一致性：`UNVERIFIED`。不声称已获得 HR 校准。
- 报告中的所有"违规"判定来自人工 Gold + 确定性规则，不来自模型评分。

## 7. Badcase 分析

| ID | 类型 | 处理 |
|---|---|---|
| BC-P2-01 | 审计误报：日期/相邻数字粘连 | FIXED + 回归 |
| BC-P2-02 | 审计误报：`协助项目经理` 判 lead | FIXED + 回归 |
| BC-P2-03 | R09 不认月度区间（形同失效） | FIXED + 回归 |
| BC-P2-04 | 忠实改写被判"无引用"（归属误报） | FIXED + 回归 |
| BC-P2-05/06/07 | 语义规则失效：R07 无引用不判 / R01 只认逐字 / R05 对定语句失效 | FIXED + 探针回归 |
| BC-P2-08 | C 组省略"未上线" | OPEN |
| BC-P2-09~12 | 度量缺陷（Gold 归属、免责声明、匹配分析段、逐字匹配） | MEASUREMENT 已修 |
| BC-P2-13 | 首行被当姓名行（版式） | OPEN |

## 8. 修复前后回归

| 指标 | 修前 | 修后 |
|---|---|---|
| A 组有 blocking 的 case 数（15） | 4 | **0** |
| B dev 审计标记 claim | 24 | 15 |
| B dev Gold claim / 审计捕获 | 3 / 1（分母被 Gold 归属放大） | **1 / 1** |
| 审计探针·规则命中率 | 0.600（4 条靠 R03 兜底） | **1.000**；干净误报仍 0/8，A 组仍 0 阻断 |
| 测试总数 | 221 | **234（0 failed）** |

## 9-10. 交付文档

- 审计探针：`benchmark/audit_probes.json` + `scripts/p2_benchmark.py --audit-probes`
- 评测报告：`docs/benchmark/benchmark_evaluation_report.md`
- 实验设计：`docs/benchmark/benchmark_experiment_spec.md`
- Badcase：`docs/benchmark/badcase_log.md`
- Demo：`docs/benchmark/demo_walkthrough.md`
- 作品集：`docs/portfolio/resumeforge_case_study.md`

## 11. 隐私与发布检查

| 检查 | 结果 |
|---|---|
| 数据集是否含真实个人数据 | 否（全合成；手机/邮箱模式扫描 0 命中） |
| 原始模型输出是否入包 | 否（`benchmark/runs/` 已 gitignore 且打包排除） |
| 公开包内容 | 130 files / 0 findings / passed（`scripts/build_release.py`） |
| API Key | 包内 0 命中；`.env`/`*.key` 未入包 |
| Gold Label 是否公开 | 是（合成数据，可公开；真实用户 Gold 才需私有，本项目没有） |

## 12. 遗留问题

1. **规则重叠噪声**：同一条拔高句可能同时触发 R05/R06/R07，阻断正确但展示前需归并；归属仍有字面成分，跨语言/强改写场景未验证。
2. **BC-P2-04 省略不拦**（OPEN）：C 组可能丢真实但不利的信息。
3. **无真人评审**：Editing Time / Blind Preference / Defensibility / Precision 全部未验证。
4. **样本小**：15 合成 case、单模型、单次运行，不显著。
5. **C ≈ A**：改写收益未被证明；本数据集只证明"不加虚假内容"。
6. **成本**：金额未计算（未配单价），只给 token 与调用数。
7. **版式缺陷 BC-P2-13**：首行误当姓名行，影响观感不影响事实。
8. **探针只有 18 条**：覆盖主要规则族，但没有覆盖 R02/R10/R11 与跨语言场景；探针全绿不等于真实简历全绿。

## 13. 是否值得公开发布

- **可以公开发布评测方法、合成数据集、评测报告、Demo、Case Study**：全部合成、无敏感数据、结论带分母与局限。
- **不要**把 `benchmark/runs/` 原始输出打包（含模型全量生成文本，无必要对外）。
- **不建议**对外宣称"ResumeForge 效果优于普通 AI"这类笼统结论：数据只支持"**在本样本上，无依据陈述显著更少（0/51 vs 42/105），但 JD 覆盖不高、成本 2.3–3.3×、改写能力弱；审计能阻断但规则命中率 0.6**"。
- 作为 FDE 作品集：**可以**。它的看点是"能设计并执行评测、能发现并修自己的误报、能如实报告不利结果"，而不是"简历写得更漂亮"。

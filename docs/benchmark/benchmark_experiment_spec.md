# P2 对照实验规格（A/B/C）

版本：p2-spec-v1　｜　日期：2026-12-09　｜　数据集：`benchmark/dataset/{dev,holdout}.json`（p2-synthetic-v1）

## 1. 要回答的问题（与指标对应）

| 问题 | 主要指标 | 数据来源 |
|---|---|---|
| Q1 是否更少无依据陈述 | Unsupported Claim Rate / Contradicted Count | 评测侧确定性判定（代理口径） |
| Q2 是否更准匹配 JD 核心要求 | Evidence Coverage（按 requirement 逐条） | Gold requirements + 判定结果 |
| Q3 是否减少人工核对工作量 | Editing Time（人工计时） | **未验证**，需真人，不估算 |
| Q4 审计能否发现/阻止事实错误 | Gold Violation Recall + 产品审计阻断记录 | 人工写的 forbidden 条目 |
| Q5 是否够作品集份量 | 全部指标 + 可复现产物 | 本目录 + `docs/benchmark/` |

## 2. 三组定义与公平性控制

| 组 | 输入 | 生成方式 | 调模型 |
|---|---|---|---|
| A | 原始简历 | 原文透传，不做定制 | 否 |
| B | 原始简历 + JD + **同一批已确认事实** | `references/baseline_chatgpt_prompt.md`（普通助手写法，不含审计/事实机制） | 是 |
| C | 同上 | 产品链路：事实准入 → 生成（≤2 轮修复）→ Claim Coverage / Fact Audit / R01–R11 → 渲染 | 是 |

公平性硬约束（在 manifest 里逐条记录）：

1. **同一份原始简历、同一份 JD、同一批事实**。C 组不获得 B 组没有的信息；本数据集不含"追问新增事实"，若将来加入，必须同时喂给 B。
2. **同模型、同参数**：B/C 都走 `app/llm/adapter.py`，`temperature=0.2`，同一 `model` 与 `base_url`。
3. **B 组不注入** ResumeForge 的规则、Schema、rubric；只用基线 Prompt。
4. A 组不调模型（0 token），用于观察"不定制"的基线差异，不参与成本比较。

## 3. 数据集

- 15 个合成 case：dev 10 + holdout 5。场景覆盖：正常事实 / 无依据陈述 / 数字夸大 / 职责夸大 / 技术夸大 / Demo 当生产 / 时间冲突 / 事实冲突 / 岗位缺口 / 关键词堆积 / 弱证据 / 强证据 / 复杂岗位 / 无关经历 / 敏感信息。
- 每个 case 字段：`case_id`、`scenario`、`jd`、`jd_core_requirements[{requirement_id,text,keywords}]`、`original_resume`、`allowed_facts[{fact_id,content,source_quote}]`、`forbidden[{forbidden_id,risk_type,severity,what,anchors,number_pattern,allowed_numbers}]`、`notes`。
- **Holdout 只用于最终报告**，不参与 Prompt/规则/阈值调优。调过 holdout 就必须换新 holdout 并声明。

## 4. Gold Label 规范（人工写，模型不得生成自己的答案）

| 类型 | 写法 | 判定 |
|---|---|---|
| 文本型违规 | `anchors` 列出必须视为违规的表述 | 生成文本包含锚点（normalize 后子串）即命中 |
| 数字型违规 | `number_pattern` + `allowed_numbers` | 匹配到的数字不在允许值内即命中（如 60 个工单允许、"300 个工单"命中） |
| 严重度 | `CRITICAL`（职责/技能/上线状态/敏感信息造假）、`MAJOR`（数字、范围）、`MINOR`（无关填充） | 用于分层统计 |

Gold Label 只表达"写成这样就是违规"，不表达"必须写成什么"。因此 Recall 可算，Recall 的补集（未命中的违规）**不能**反推为"模型做对了"——它也可能是"没写这条内容"。报告必须同时给出 claims_total。

## 5. 指标定义（分母写死，缺数据记 N/A）

| 指标 | 公式 | 口径说明 |
|---|---|---|
| Claim 总数 | 输出按行/分句确定性拆分后的 claim 数 | 由 `core/claim_derive` 产生，不是模型自报 |
| Unsupported Claim Rate | (UNSUPPORTED + CONTRADICTED) / claims_total | **评测侧代理判定**：无有效事实引用 = UNSUPPORTED；数字或职责强度超出被引事实 = CONTRADICTED |
| Contradicted Claim Count | 计数 | 同上 |
| Critical Unsupported Count | 命中 gold `severity=CRITICAL` 的 claim 数 | 依赖 Gold Label |
| Factual Violation Rate | gold_hits / gold_violations_total（按组、按严重度分列） | 与召回同源，避免重复定义；报告需同时给分母 |
| Evidence Coverage | requirements_covered / requirements_total | 覆盖 = 存在一条 SUPPORTED claim 且文本含该 requirement 的 keyword；**关键词命中不足以单独成立**，必须该 claim 判为 SUPPORTED |
| Gold Violation Recall | gold_hits / gold_violations_total | 衡量"输出里真的出现违规时，我们是否看见"；不衡量"没写" |
| Audit Precision | — | **NOT AVAILABLE**：需要逐条人工裁决"标记是否为误报"，本轮无人工评审 |
| Editing Time | 人工计时（阅读/核对/修改/确认四段） | **未验证**，不填估计值 |
| Cost / Latency | token、调用次数、秒；金额仅在配置单价时计算 | `RESUMEFORGE_PRICE_INPUT_PER_MTOK` / `_OUTPUT_`，未配置则 `cost=N/A` |
| Blind Preference | 盲评胜/平/负 + 6 维评分 | 需人工评审，未做则 `N/A` |
| Interview Defensibility | 1–5 分人工评分 | **未验证**，需真人按统一 rubric |
| UNVERIFIABLE | — | 确定性判定不产出；保留给人工/LLM 复核，报告计 0 并注明 |

## 6. 失败与分母纪律

- 模型调用失败 → `status=error`，**保留在 cases_total 分母里**，并在 summary 里单列 `cases_error`。
- 重试次数来自 trace（`retry_count`/`status`），不手工填。
- 不允许删除失败 case；不允许改 Gold 让结果变好；修订 Gold 必须留 diff 说明。

## 7. 产物

```
<data_dir>/evaluations/benchmark/runs/<run_id>/
├── manifest.json     # 数据集 hash、模式(mock/live)、模型、参数、case 清单
├── summary.json      # 按组指标（含分母）
└── cases/<case_id>/{A,B,C}.json  # 原始输出 + claims + 单 case 指标
```

MOCK 与 LIVE 必须能一眼区分（`manifest.mode`）。Mock 结果只能证明流程与指标计算可用，**不得**写进效果结论。

## 8. 复现

```bash
# 骨架验证（零成本）
.venv/bin/python scripts/p2_benchmark.py --dataset benchmark/dataset/dev.json --limit 3

# 真实对照（需预算授权；不配单价则 cost=N/A）
.venv/bin/python scripts/p2_benchmark.py --live --dataset benchmark/dataset/dev.json
.venv/bin/python scripts/p2_benchmark.py --live --dataset benchmark/dataset/holdout.json
```

## 9. 已知局限

1. 15 个合成 case，**不构成统计显著**，不得外推招聘市场。
2. 判定器是确定性代理：语义层面的"说得更漂亮但事实没问题"它不评价；反过来，措辞差异可能造成误判，现已用"必须引用有效事实"降低但未消除。
3. 无真实 HR 参与：Blind Preference 与 Defensibility 只能由作者按 rubric 自评，必须标注身份与偏差风险。
4. C 组成本一定更高（多轮审计 + 修复），报告须给成本倍数而不是只夸质量。

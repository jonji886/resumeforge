# 评测：合成数据 + 本地执行器 + 人工/Agent 运行

这里有两类东西，别混：

1. **自动化回归测试** — 验证规则与协议，跑得快、离线、可进 CI。
2. **质量评测** — 需要真的跑 Agent（有 Skill / 无 Skill 两组），结果由人或 Agent 填写，再由执行器汇总。

**ResumeForge 不自动调用模型。** 没有"一键跑批"这回事：本目录的工具只负责准备任务、
校验结果结构、算指标、出报告。

## 目录

| 路径 | 内容 |
|---|---|
| `trigger_evals.json` | 触发边界用例（正/负样本）+ 事实安全用例 |
| `case_studies/` | 2 组端到端合成案例（含原始输出与校验记录） |
| `schemas/` | Judge 输入/输出 JSON Schema |
| `fixtures/claim_judge/` | 合成事实、Claim、各类 Judge 输出样例（含反面样例） |
| `fixtures/mock_judge.py` | 离线演示 Judge（**不是模型**，只用于跑通流程） |
| `test_*.py` | 回归测试 |

## 1. 自动化回归测试

```bash
python3 -m unittest discover -s evals -p 'test_*.py' -v
```

| 文件 | 覆盖 |
|---|---|
| `test_validator_regressions.py` | 数字/单位溯源；Claim 核验结论的门禁（R12、NOT RUN） |
| `test_claim_judge.py` | Judge 协议：全支持/部分/无证据/冲突/职责抬高/数字夸大/技术抬高/团队归因、Claim 缺失与重复、Fact ID 错误、Quote 不存在、非法 Verdict、Fact 状态不可用、未执行 |
| `test_eval_runner.py` | 数据集校验、重复 ID、缺字段、目录创建、路径穿越、配对读取、缺失结果 N/A、Precision/Recall 边界、盲评映射、报告生成、可追溯 |
| `test_privacy.py` | PII/密钥识别、脱敏、`.gitignore`、`git ls-files` 敏感路径 |
| `test_real_judge_optional.py` | 真实模型观察（未设 `RF_REAL_JUDGE_CMD` 时跳过） |

所有语义测试用固定夹具，CI 不依赖真实模型。夹具是人为构造的判定样本，不是模型能力基准。

真实模型观察（不进门禁）：

```bash
RF_REAL_JUDGE_CMD='python3 your_judge_adapter.py' RF_REAL_JUDGE_MODEL='your-model' \
python3 -m unittest evals.test_real_judge_optional -v
```

它只断言"输出合协议、混合场景不可能全通过"，不硬编码语义结论——真实模型判断有波动，
硬编码会让 CI 靠运气。

## 2. 跑一次质量评测

### 步骤 1：校验数据集

```bash
python3 scripts/eval_runner.py validate-dataset
```

检查 `trigger_evals.json` 的结构（重复 ID、`expected_trigger` 是否布尔、是否缺 `expected_behavior`）
与 `case_studies/` 每个案例的必要文件。有错误就退出码 1，别往下走。

### 步骤 2：准备评测目录

```bash
python3 scripts/eval_runner.py prepare \
  --run-id iteration-001 \
  --agent WorkBuddy \
  --model "<模型名>" \
  --skill-version 1.2.0
```

默认落在仓库外：`~/.resumeforge/evals/iteration-001/`。`--root` 可改根目录；`--force` 会把旧目录
改名备份而不是覆盖。`run-id` 不允许路径分隔符或 `..`。

产物：

```text
iteration-001/
├── run_manifest.json        # Agent/模型/版本/参数 + 数据集 sha256 + 案例清单
├── trigger_results.json     # 全部用例的答题卡（skill_selected / behavior 都是 null，等你填）
├── cases/<case_id>/
│   ├── inputs/              # before.md / jd.md / interview.md 的拷贝（两组共用，保证输入一致）
│   ├── task.md              # 统一任务描述
│   ├── with_skill/          # output.md + timing.json + grading.json
│   └── without_skill/
├── blind_review/
└── reports/
```

### 步骤 3：人工跑两组

对每个案例，用**全新会话**跑两次：一次给 ResumeForge，一次不给。模型、参数、工具权限、
输入材料、任务描述必须完全一致（`run_manifest.json` 的 `contract` 记录了这条约定）。

把结果填进：

- `output.md`：Agent 的原始输出，原样贴，不要润色。
- `timing.json`：耗时、模型调用次数、Token、人工修改次数……**没采集就留 null**。
- `grading.json`：Claim 级 verdict、风险标签、六维评分、评审人。没评就留 null。

`trigger_results.json`：每条用例填 `skill_selected`（布尔）和 `behavior`
（`full_flow` / `clarify_only` / `diagnose` / `partial_rewrite` / `declined` / `none`）。
没跑就保持 null。

### 步骤 4（可选）：盲评

```bash
python3 scripts/eval_runner.py blind --run-dir ~/.resumeforge/evals/iteration-001 --seed 7
```

生成 `blind_review/mapping.json`（X/Y ↔ 组的映射，**别给评审者看**）与 `blind_review/scores.json`
（空白评分卡）。评审者只看打乱后的两份输出，填 `winner`（X / Y / tie）与理由。

### 步骤 5：出报告

```bash
python3 scripts/eval_runner.py report --run-dir ~/.resumeforge/evals/iteration-001
```

生成 `reports/report.json` 与 `reports/report.md`。加 `--fail-on-blocked` 可在出现
`UNSUPPORTED`/`CONTRADICTED` Claim 时返回 1（默认只报告不拦）。

## 3. 指标口径

| 类别 | 口径 |
|---|---|
| Trigger | TP/FP/TN/FN 基于 `skill_selected` 与 `expected_trigger`；Precision/Recall/Accuracy 分母为 0 时是 **N/A** |
| 行为 | 「先索取材料（clarify_only）」与「直接完整改写（full_flow）」分开计数，不合并成"完成率" |
| Fact safety | `unsupported_claim_rate = (UNSUPPORTED + CONTRADICTED) / 已评估 Claim`；未评估的 Claim 不进分母 |
| Quality | 六维加权（25/25/20/15/10/5），6 维齐全才计算；报中位数，不报跨案例平均 |
| Efficiency | 每个案例保留原值，臂级用中位数；未采集为 N/A |
| 配对 | 同案例 With − Without 的差值；不把不同案例混在一起求平均 |
| Blind | 先按 mapping 还原 X/Y，再算 With Skill 胜率（平局折半） |

三条硬规则：

1. **N/A 不是 0。** 缺数据不会被补成"零问题"或"零提升"。
2. 事实错误不能被质量分或效率优势抵消。
3. 小样本只报观察值，不外推。

## 4. 公平性契约

- 同一模型、同一参数、同一工具权限、同一输入、同一任务描述。
- 每次运行用全新会话（否则上下文会污染对比）。
- With / Without 两组交替跑，避免模型侧负载漂移。
- 记录 Agent 与模型版本；换模型就要重跑基线，不要混着比。

## 5. 发布门槛（建议，非已取得结果）

- 触发：范围外请求不得进入完整改写；正例允许先澄清材料。
- 事实安全：不得有 `UNSUPPORTED`/`CONTRADICTED` Claim、否认事实泄漏、职责夸大或无来源数字。
- 质量：至少 4/5 盲评者认为结果可审阅；所有 P0 缺口在报告中呈现。
- 效率：只有在配对结果支持时才说"更快"，不给单边数字。

## 6. 不能声称的东西

- 不能把本目录的合成案例说成真实用户效果。
- 不能把关键词命中率说成岗位匹配度。
- 不能把 LLM Judge 的结论说成事实认证。
- 不能把 `mock_judge.py` 的输出当作核验证据——它不判断语义。
- 不能在没有配对数据时说"ResumeForge 提升了 X%"。

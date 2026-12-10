# ResumeForge

一个把「简历针对岗位 JD 改写」这件事做得**可核查**的 Agent Skill。

不是简历生成器，也不承诺"投递通过率"。它解决的是另一个更常见的问题：
AI 改简历时很顺手地把"参与"写成"主导"、把"20+ 家客户"写成"30 家"、把工具名堆进技能栏，
而用户投出去之后才发现每一条都要在面试里自证。

ResumeForge 的做法是：**只重组已有事实 + 缺口靠追问补齐 + 交付前跑确定性校验**。

## 它实际做什么

给定一份现有简历与一个目标 JD，按固定流程产出改后简历：

1. **JD 结构化**：把 JD 拆成带类型与优先级的需求表，硬性条件用五态判断（不做"没写=不合适"的二元结论）。
2. **事实盘点**：把简历拆成原子事实，每条标 `supported` / `needs_clarification` / `absent`。
3. **缺口追问**：按「JD 重要度 × 证据缺失」排序，每轮 ≤3 题、全程 ≤2 轮；用户说"没有"就永久不写。
4. **事实锚定改写**：按 XYZ 组织已有证据，结构可按材料省略，职责层级不升级，数字只用原文或用户确认过的。
5. **确定性校验**：完整定制时把事实和 claim 引用传给零依赖脚本，检查否认项泄漏、未确认事实、引用错误、数字与单位溯源、时间冲突、重复、内部 ID 泄漏、ATS 结构与 JD 字面关键词命中。
6. **语义核验**：对每条 claim 判定「所引证据是否真的支持这句话」，输出四态结论（`SUPPORTED` / `PARTIALLY_SUPPORTED` / `UNSUPPORTED` / `CONTRADICTED`）；Judge 未执行或输出不合协议时门禁为 `INVALID` + `NOT RUN`，绝不默认通过。
7. **交付**：输出简历 + 修改说明 + 校验报告 + 核验结论，并列出未解决项，用户确认后才算完成。

它不做的事：

- 不编造经历、项目、数字、技能、时间。
- 不做 OCR、不做 DOCX/PDF 转换。
- 不用模型给"HR 打分"并假装是真实校准结果。
- 不在没有简历的情况下给出匹配结论。

## 目录结构

```text
resumeforge/
├── SKILL.md                        # 主控工作流
├── references/
│   ├── jd_alignment_framework.md   # JD 拆解、优先级、覆盖率、ATS 规则
│   ├── bullet_rewrite_guide.md     # 事实锚定、XYZ/STAR、职责层级、失真案例
│   ├── claim_evidence_judge.md      # Judge 协议、8 维度、四态、独立性等级
│   └── quality_rubric.md           # 六维评分、判定规则、规则号对照
├── scripts/
│   ├── validate_resume.py          # 确定性简历校验（仅标准库，无网络）
│   ├── claim_judge.py              # Judge 输入准备 + 输出校验 + 门禁
│   ├── eval_runner.py              # 评测数据集校验 / 准备 / 盲评 / 报告
│   └── privacy_scan.py             # PII / 密钥扫描与脱敏
├── templates/
│   └── career_profile.md           # 可选的本地职业事实档案模板
├── evals/
│   ├── trigger_evals.json          # 触发边界与事实安全用例
│   ├── schemas/                    # Judge 输入 / 输出 JSON Schema
│   ├── fixtures/                   # 合成事实与 Claim、Judge 输出样例、离线演示 Judge
│   ├── case_studies/               # 2 组端到端对照样例 + 实际校验输出
│   └── test_*.py                   # 校验器、Judge、评测器、隐私回归测试
├── CHANGELOG.md
└── README.md
```

设计上刻意保持"薄"：**Skill 负责语义判断，脚本负责可程序化判定**，两边不互相冒充。
早先版本自带一个 Python 引擎（SQLite 事实库、CLI、审计流水线），在实践中发现大多数用户
真正需要的是"一次能跑完的改写流程"，而不是一套需要维护的本地服务；相关实现已从主线移除，
保留在 git 历史中（`git log --oneline` 可查），其中的确定性规则被提炼进 `references/` 与本脚本。

## 快速开始

### 作为 Agent Skill 使用

把整个 `resumeforge/` 目录放进 Agent 的 skills 目录，然后直接说：

> 这是我的简历（附文件），这是目标岗位 JD（附文件），帮我按 JD 改一版。

Skill 会先确认材料是否齐全，再按六步流程推进。中途会集中问 3 个左右的问题，
每题都说明"为什么问、会改哪一段"。

试用时可以直接复制以下请求：

- **快速诊断**：先不要改写整份简历，指出最重要的岗位证据缺口、表达问题和需要我确认的事实。
- **局部改写**：只改“负责公司内部系统维护”这一条，先问清必要事实，列出原句、改写和依据。
- **完整定制**：这是我的简历和岗位 JD，请按 ResumeForge 完整流程定制，保留每条改动的事实来源。

合成案例中的改写展示了可核查的差别：

| 原句 | 改写 | 依据 |
|---|---|---|
| 用 Python 写了几个接口 | 完成 3 个查询与状态流转接口 | 用户追问确认了 3 个接口 |
| 负责后端，用 Flask 做接口 | 使用 Flask 实现商品发布、搜索、下单三类接口，MySQL 设计 5 张核心表 | 原简历与追问记录 |

案例是演示材料，不代表真实用户结果。完整输入、输出和校验报告见 [应届生案例](evals/case_studies/case_01_fresh_grad_no_bigtech/case.md)。

#### 安装

本仓库根目录就是 Skill 目录。按你使用的 Agent，把仓库克隆到对应技能目录：

```bash
# Codex / Copilot / Gemini CLI / OpenCode（支持共享目录的版本）
git clone https://github.com/jonji886/resumeforge.git ~/.agents/skills/resumeforge

# Claude Code
git clone https://github.com/jonji886/resumeforge.git ~/.claude/skills/resumeforge
```

如果目标目录已存在，先在该目录运行 `git pull` 更新。安装后开启新会话，再提供简历与 JD。
所有 Agent Skill 客户端的发现路径可能随版本变化；遇到未自动发现时，可将目录放进客户端当前支持的 skills 路径，或直接要求 Agent 读取此仓库的 `SKILL.md`。

#### 两分钟体验

从 `evals/case_studies/case_01_fresh_grad_no_bigtech/` 取 `before.md` 和 `jd.md`，让 Agent 按 Skill 完成定制。预期流程包括缺口追问、逐条来源说明和校验报告；示例的完整结果与运行命令见该目录的 `case.md`。案例均为合成数据。

Skill 只依赖 Python 3.9+ 标准库，简历和 JD 不会被脚本联网上传（脚本层面成立；模型层面见下文「隐私与安全」）。可选的职业档案模板在 `templates/career_profile.md`，不需要建档也能直接开始。

### 单独使用校验脚本

无第三方依赖，Python 3.9+ 即可：

```bash
python3 scripts/validate_resume.py \
  --resume path/to/after.md \
  --source path/to/before.md \
  --jd path/to/jd.md
```

可重复传 `--source`（原始简历、追问记录、事实说明都可以作为来源）：

```bash
python3 scripts/validate_resume.py \
  --resume after.md \
  --source before.md --source interview.md \
  --facts facts.json --claims claims.json \
  --json --output validation_report.json
```

完整定制流程还会构造 facts/claims JSON，让脚本检查否认项、未知项和引用是否有效。格式如下，状态只能使用校验器接受的值：

```json
{
  "facts": [
    {
      "id": "FACT_001",
      "content": "参与订单模块联调",
      "status": "user_confirmed",
      "version": 1,
      "source_type": "original_resume"
    },
    {
      "id": "FACT_002",
      "content": "没有使用 Kubernetes",
      "status": "denied",
      "version": 1,
      "source_type": "user_statement"
    }
  ]
}
```

`source_type` 可选，取值 `original_resume` / `user_statement` / `interview` / `jd` / `model_inference`。
**`jd` 与 `model_inference` 不能作为候选人经历的正面证据**——把 JD 要求当经历、把模型推断当用户事实，都会被确定性层直接判 `UNSUPPORTED`。

```json
{
  "claims": [
    {
      "claim_id": "CLAIM_001",
      "claim_text": "参与订单模块联调",
      "claim_type": "responsibility",
      "risk_level": "low",
      "evidence_refs": [{"fact_id": "FACT_001", "version": 1}],
      "verification_status": "SUPPORTED",
      "verification_reason": "职责动词与范围均与 FACT_001 一致",
      "user_resolution": ""
    }
  ]
}
```

| 字段 | 取值 | 说明 |
|---|---|---|
| `claim_type` | `responsibility` / `technical_skill` / `project_scope` / `achievement` / `metric` / `experience` | `metric` 必须有对应量化事实，否则直接判 `UNSUPPORTED` |
| `risk_level` | `low` / `medium` / `high` | `high` 的 `PARTIALLY_SUPPORTED` 一定阻断 |
| `verification_status` | `SUPPORTED` / `PARTIALLY_SUPPORTED` / `UNSUPPORTED` / `CONTRADICTED`（`UNVERIFIED` 仅表示"声明未核验"） | 由 `claim_judge.py` 的 `final_verdict` 写回；手写视为声明，跑核验才算证据 |
| `user_resolution` | `confirmed` / `confirmed_after_ask` / `downgraded` | 用户在追问后确认降级表述时填写，解除该条的阻断 |

claims 文件顶层可声明 `"llm_semantic_verification": "RUN" | "NOT RUN"`：写 `NOT RUN` 时校验器直接判
`R12_SEMANTIC_NOT_RUN`（CRITICAL）——"没核验"不能靠缺字段蒙过去。旧格式（`claim_id` + `text` + `fact_refs`）
仍然可用；缺 `verification_status` 且未声明时是 `R12_CLAIM_UNVERIFIED`（MEDIUM，`--strict` 下阻断）。

### 语义核验：`scripts/claim_judge.py`

两步走，Judge 由宿主 Agent 在**用户授权后**执行，Python 只负责准备与校验：

```bash
# 1) 生成最小 Judge 输入（只包含被引用的必要事实，不含简历全文与 JD）
python3 scripts/claim_judge.py prepare \
  --facts facts.json --claims claims.json \
  --output judge_input.json --prompt judge_prompt.md

# 2) 把 judge_input.json 交给独立上下文的 Judge，保存它返回的 JSON，然后校验
python3 scripts/claim_judge.py validate \
  --input judge_input.json --report judge_output.json \
  --output judge_validation.json

# 离线跑通流程（用演示 Judge，不是模型，不能当核验证据）
python3 evals/fixtures/mock_judge.py < judge_input.json > judge_output.json
```

门禁与退出码：

| 条件 | 结论 | 退出码 |
|---|---|---|
| 全部 `SUPPORTED` | `PASS` | 0 |
| 存在 `PARTIALLY_SUPPORTED` | `REVIEW_REQUIRED` | 3 |
| 存在 `UNSUPPORTED` / `CONTRADICTED` | `BLOCKED` | 1 |
| 输入/输出格式错误、Claim 缺失或重复、Quote 找不到、**Judge 未执行** | `INVALID` | 2 |

`validate` 不给 `--report` 时输出 `LLM Semantic Verification: NOT RUN`，退出码 2。**没跑就是没跑，不是通过。**

拿到结论后把 `verification_status` 写回 claims JSON，交 `validate_resume.py` 做二次门禁（`R12_CLAIM_NOT_VERIFIED` / `R12_CLAIM_UNVERIFIED`）。**引用有效只证明"这条 claim 指向一条存在的证据"，不证明"这条证据支持这句话"——后者由语义核验负责，两道门缺一不可。**

`validate_resume.py` 的退出码：`0` 无阻断项；`1` 存在 CRITICAL/HIGH；`2` 参数或文件错误。
`--strict` 会把 MEDIUM 也视为阻断，适合放进 CI。

## 校验脚本能查出什么

| 规则 | 级别 | 检查内容 |
|---|---|---|
| `R01_DENIED_LEAKAGE` | CRITICAL | 用户否认过的事实以肯定形式出现（需 `--facts`） |
| `R02_UNKNOWN_CONFIRMED` | CRITICAL | 未确认内容被写成确定表述（需 `--facts`） |
| `R03_INVALID_REFERENCE` | CRITICAL | Claim 引用了不存在的事实/版本（需 `--claims` + `--facts`） |
| `R04_NUMBER_FABRICATION` | HIGH | 数字或单位组合在来源中找不到依据（支持中文数字「三个」↔「3 个」） |
| `R05_ROLE_INFLATION` | HIGH | 来源是"参与/协助"，简历写成"主导/独立负责" |
| `R06_SKILL_INFLATION` | HIGH | 来源是"了解/接触"，简历写成"精通/熟练" |
| `R09_TIME_CONFLICT` | HIGH | 时间段与来源不一致或冲突 |
| `R10_DUPLICATE_CONTENT` | MEDIUM | 重复段落 |
| `R11_STRUCTURE` | LOW | 缺少可识别章节（ATS 风险） |
| `R12_CLAIM_NOT_VERIFIED` | CRITICAL / HIGH | 语义核验为 `UNSUPPORTED`/`CONTRADICTED`（CRITICAL）；`PARTIALLY_SUPPORTED` 未获用户确认（HIGH）；已确认降级时为 MEDIUM |
| `R12_CLAIM_UNVERIFIED` | MEDIUM（`llm_semantic_verification=NOT RUN` 时为 CRITICAL） | Claim 没有语义核验结论 |
| `X01_INTERNAL_ID_LEAK` | HIGH | 正文出现 `FACT_/CLAIM_/REQ_` 等内部 ID |
| `X02_PLACEHOLDER` | HIGH | 残留 `TODO`、`XX%`、`待补充`、`【】` |
| `X03_SENSITIVE_PII` | MEDIUM | 疑似身份证号/银行卡号 |
| `X04_FORMAT_RISK` | MEDIUM | 表格、代码块、超长行、长度异常 |
| `X05_BULLET_SHAPE` | LOW | bullet 过长/过短/第一人称 |
| `X06_CONTACT` | LOW | 未识别到联系方式 |
| `X07_JD_COVERAGE` | MEDIUM | JD 关键词覆盖率低于 50% |
| `X08_UNSOURCED_TERM` | MEDIUM | 技术名词在来源中未出现 |
| `X09_UNSOURCED_ORG` | MEDIUM | 带时间的机构/项目名在来源中找不到（疑似改了雇主） |

`R05`/`R06` 用的是「两条表述共享的事实核心（最长公共子串 ≥ 4 字）+ 来源含弱化词」，
只共享"负责"这类泛词不会误报。

**脚本只覆盖可程序化判定的部分。** 语义夸大、说服力、岗位适配度仍需人工判断；
`R07_PHANTOM_PROJECT` 与"是否夸大"不在脚本范围内——脚本没报不等于没有幻觉，这一点写在
`references/quality_rubric.md` 里，避免被当成"自动保真"。

## Claim-Evidence 语义核验

引用能对上，不代表话没说大。原句「参与知识整理」引用真事实，照样能被写成「主导企业级平台建设」。
这一层专门解决"引用正确但语义不支持"的问题。

### 三层，各有边界

| 层 | 由谁执行 | 能做什么 | 不能做什么 |
|---|---|---|---|
| L1 确定性 | `claim_judge.py` 内的检查器 | 判定 Fact 是否存在、版本是否匹配、状态是否可用、数字/日期有无来源、是否踩到否认项、是否把 JD / 模型推断当证据 | **只能否决，不能批准**。它永远不输出 `SUPPORTED` |
| L2 语义 | LLM Judge（独立上下文，用户授权） | 8 个维度：Action / Ownership / Scope / Metric / Technology / Outcome / Time / Causality | 不做事实认证；输出必须通过协议校验 |
| L3 人工 | 用户 | 对 `PARTIALLY_SUPPORTED`、高风险、冲突事实、Judge 未执行做最终确认 | 不能替用户编造确认 |

### 四态

| 状态 | 含义 | 处置 |
|---|---|---|
| `SUPPORTED` | 证据充分支持该表述 | 可写入简历（仍受 L1 压制） |
| `PARTIALLY_SUPPORTED` | 部分有依据，部分超出证据 | 降级表达或追问，`REVIEW_REQUIRED` |
| `UNSUPPORTED` | 找不到能支持该主张的证据 | 禁止写入最终简历，`BLOCKED` |
| `CONTRADICTED` | 与已有事实冲突 | 阻断并核查冲突，`BLOCKED` |

四态之外没有第五种"大概没问题"。Judge 没跑或输出不可用 → 门禁是 `INVALID` + `NOT RUN`，
不是一个更宽松的通过档。**设计上刻意让"没核验"无法伪装成"核验通过"。**

### 判定优先级（谁压谁）

```
引用不存在 / 版本不符  >  踩到否认事实  >  JD / 模型推断当证据  >
事实状态不可用  >  无来源数字 / 日期  >  量化指标无证据  >  职责层级抬高启发式  >  Judge 结论
```

原则：**确定性层可以否决 Judge，Judge 不能否决确定性层。** Judge 判 `SUPPORTED`，
但证据是 JD、是模型推断、或写了来源里没有的 40%，最终结论仍是 `UNSUPPORTED` / `PARTIALLY_SUPPORTED`。

已实测的一例（`judge_output_mixed.json`）：Judge 对三条问题表述都判了 `SUPPORTED`，
确定性层分别压成 `UNSUPPORTED`、`UNSUPPORTED`、`PARTIALLY_SUPPORTED`，总门禁 `BLOCKED`。

### 输出校验（不合规就整条丢弃）

- `schema_version` 必须是 `rf-claim-judge-output/1`；`judge_metadata` 必须有 `provider` / `model` / `independence_level`。
- 每条 Claim 必须有且只有一条结果；多一条、少一条、重复 ID 都判 `INVALID`。
- `verdict` 必须在四态内；`risk_tags` 必须在枚举内。
- `evidence[].fact_id` 必须是该 Claim 自己引用过的事实。
- `evidence[].quote` 必须在对应 Fact 原文里**逐字**出现（空白归一化后做包含判断，至少 4 个字符）。
- 结论与证据必须一致：`SUPPORTED` 至少一条 `supports` 且 `unsupported_parts` 为空；
  `PARTIALLY_SUPPORTED` 必须写出哪部分无依据；`CONTRADICTED` 至少一条 `contradicts`。

### 独立性

| `independence_level` | 含义 | 报告处理 |
|---|---|---|
| `separate_model` | 不同模型、独立上下文 | 可作为独立评审记录 |
| `separate_context_same_model` / `same_model_fresh_context` | 同模型新会话 | 记录，不得宣称"不同模型验证" |
| `same_session_self_check` | 同会话自检 | **不算独立 Judge**，报告标 `weak_independence` |
| `unknown` | 未申报 | 同上，按弱独立性处理 |

### 8 个维度与 11 个风险标签

维度与标签的唯一定义在 `scripts/claim_judge.py`（`DIMENSIONS` / `RISK_TAGS`），
`references/claim_evidence_judge.md` 解释协议与边界，不复制清单。



## 评分口径

`references/quality_rubric.md` 定义了六维评分（JD 相关性、证据覆盖、扫读性、清晰度、简洁度、ATS）
与 `PASS` / `REVISE` / `BLOCK` 判定。**这是工程自检阈值，未经真实 HR 样本校准**，
对外不能说成"HR 通过率"，也不能用高分抵消事实错误。

## 评估

### 数据集

`evals/trigger_evals.json`：25 条用例（13 条正样本 / 12 条负样本，其中 4 条为高风险事实安全用例）。

- 正样本：直接请求、同义改写、缺口分析、单条 bullet、应届生、跨行转岗、英文请求、要求编造（应拒绝）。
- 负样本：无材料、纯翻译、纯排版、面试模拟、招聘方写 JD、概念问答、纯校对、职业咨询、薪资、格式转换。

`evals/case_studies/` 两组端到端合成案例：

| 案例 | 场景 | 校验结果 |
|---|---|---|
| `case_01_fresh_grad_no_bigtech` | 应届生，无大厂，信息极薄 | `PASS`，0 阻断，覆盖率 4/7（缺失 Django/Redis/Linux） |
| `case_02_career_switch_to_ai` | 运营转 AI 应用，技术深度浅 | `PASS`，0 阻断，覆盖率 4/5，1 条 MEDIUM（"大模型"非用户原话） |

每组含 `before.md`、`jd.md`、`interview.md`、`after.md`、`validation.txt`（脚本真实输出）与 `case.md`（逐条改动依据），命令写在 `case.md` 里，可自行复现。

### 自动化回归测试

```bash
python3 -m unittest discover -s evals -p 'test_*.py' -v
```

当前 **90 条：89 通过 + 1 条真实模型测试默认跳过**（2026-12-10 实测）。覆盖：
数字/单位溯源、Claim 结构与引用、Judge 协议与 15 类风险场景、确定性压制、主流程 R12 门禁、
评测器（数据集校验 / 路径穿越 / N/A / Precision-Recall 边界 / 盲评映射 / 报告）、PII 与 Git 检查。
语义测试用固定夹具，**CI 不依赖真实模型**。

真实模型观察（不作门禁）：

```bash
RF_REAL_JUDGE_CMD='python3 your_judge_adapter.py' RF_REAL_JUDGE_MODEL='your-model' \
python3 -m unittest evals.test_real_judge_optional -v
```

只断言"输出合协议、混合场景不可能全通过"，不硬编码语义结论。

### 跑一次对照评测

```bash
# 1) 校验数据集
python3 scripts/eval_runner.py validate-dataset

# 2) 生成评测目录（仓库外，With/Without 双组）
python3 scripts/eval_runner.py prepare --run-id iteration-001 \
  --agent WorkBuddy --model "<模型名>" --skill-version 1.2.0

# 3) 人工在全新会话里跑两组，填 output.md / timing.json / grading.json
#    （细则见 evals/README.md）

# 4) 可选：盲评
python3 scripts/eval_runner.py blind --run-dir ~/.resumeforge/evals/iteration-001 --seed 7

# 5) 出报告
python3 scripts/eval_runner.py report --run-dir ~/.resumeforge/evals/iteration-001
```

报告包含 10 节：实验元数据、触发指标、事实安全、简历质量、效率、盲评、逐案例对比、失败分析、局限、结论。
缺数据显示 `N/A`，不会补成 0。**ResumeForge 不自动调用模型**——评测的执行者是人或宿主 Agent。

下面是**用手填的合成数据**跑出来的报告片段，只用来说明报告长什么样，**不代表任何真实测量结果**：

| 指标 | With Skill | Without Skill |
|---|---:|---:|
| 已评估 Claim | 6 | 6 |
| Unsupported Claim Rate | 0.333 | 0.333 |
| 否认事实泄漏 | 0 | 2 |
| 加权质量（中位数） | 4.125 | 3.025 |
| 总完成时间（中位数，秒） | 600 | 900 |
| 人工修改次数（中位数） | 3 | 8 |

同一份示例里：触发 Precision 1.0 / Recall 0.846 / Accuracy 0.92（11 TP、0 FP、12 TN、2 FN）。
这些数字由我在本地手填的 JSON 生成，属于示例口径演示，不能引用为 ResumeForge 的效果证据。

## 隐私与安全

先说结论：**ResumeForge 的本地脚本不上传任何数据，但"这个 Skill 完全离线"是错的。**
只要 Agent 跑在云端模型上，你的简历正文就会被发到模型服务商。三层必须分开说：

| 层次 | 事实 | 能承诺什么 |
|---|---|---|
| 本地 Python 脚本 | `validate_resume.py`、`claim_judge.py`、`eval_runner.py`、`privacy_scan.py` 只用标准库，**不发起任何网络请求**，不读取你指定路径以外的文件 | 可以承诺：脚本自身不外传数据 |
| Agent 所用模型 | Skill 运行在 Agent 里，简历、JD、追问答案会作为上下文进入模型推理；多数客户端走云端模型 | **不能**承诺"内容不离开本机"。是否出境、是否被留存，取决于你用的模型服务商与客户端设置 |
| 语义核验 Judge | Judge 由宿主 Agent 调起；`judge_input.json` 里含被引用事实的原文，等于再传一次 | 用之前必须知情并授权：这是第二处数据传输点。`prepare` 默认不发任何内容，只落本地文件 |
| 评测结果 | `eval_runner.py` 默认写到 `~/.resumeforge/evals/`（仓库外），不自动上传、不进 Git | 可以承诺：评测数据默认不出本机；公开报告需你手动挑选 |

如果 Agent 客户端提供本地模型或隐私隔离能力，用它；提供的不到，就如实说明"内容会进入模型上下文"，不要用"本地运行"糊过去。

### 数据存在哪

- 脚本不写数据库、不写缓存、不建索引；输入文件从你给的路径读，输出写到你指定的路径或 stdout。
- 交付物默认落在用户工作目录 `outputs/<公司>_<岗位>/`，属于用户数据，**不在仓库内**。
- `--log` 只写运行元数据：`run_id`、Skill/工具版本、模型名、耗时、各状态计数、错误类型、输入文件 sha256 前 12 位。**不写简历正文、不写 Claim 正文、不写联系方式。**
- 仓库内 `evals/` 全部为合成数据；`facts.json` / `claims.json` / `outputs/` / `logs/` / `runs/` / `.env` / 密钥 / 数据库文件已在 `.gitignore` 中排除。

### 自查与脱敏

```bash
# 提交前自查（把合成语料目录声明出来，避免自己审自己）
python3 scripts/privacy_scan.py . --synthetic evals/case_studies --fail-on high

# 需要把材料贴到 issue 或公开报告时，先脱敏
python3 scripts/privacy_scan.py --redact resume.md > resume_redacted.md
```

识别手机号、邮箱、身份证号、银行卡号、`姓名：X` 标签、常见密钥写法。**无标签的中文姓名与地址不识别**——中文姓名没有可靠正则，误报比漏报更糟，这个限制写在下面的「已知限制」里。扫描结果的预览一律脱敏，原始值不落盘。

### Git

`.gitignore` 覆盖运行产物与个人材料（`outputs/`、`data/`、`logs/`、`runs/`、`*.jsonl`、`facts.json`、`claims.json`、`.env*`、`*.key`、`*.db`）。
`evals/test_privacy.py` 会实际执行 `git ls-files` 检查有没有敏感路径被跟踪，并扫描除合成语料外的整个仓库。仓库历史不做自动改写——如果你之前提交过真实简历，请自行用 `git filter-repo` 处理，本工具不会碰你的 Git 历史。

## 参与改进

欢迎提交去标识化的失败案例、跨 Agent 兼容性反馈和评估结果。请使用合成或明确授权的数据，并在报告中写明 Agent/模型版本、运行条件和失败样本。仓库使用 MIT License。

## 设计取舍

**为什么用脚本而不是让模型自查**
模型自查同一份内容，容易复述自己的判断。数字、时间、重复、内部 ID 这类问题本质是字符串比对，
交给确定性代码更可靠、更便宜、可回归。语义类问题则明确交回人工，不假装能自动判定。

**为什么校验脚本零依赖**
Skill 会被放进各种环境（本地、容器、CI），装不上依赖就等于没有校验。
只保留标准库，`python3 scripts/validate_resume.py` 在任何 3.9+ 环境都能跑。四个本地脚本
（`validate_resume` / `claim_judge` / `eval_runner` / `privacy_scan`）都不发起网络请求；
唯一可能联网的是你指定的 Judge 命令，那是显式选择，不是默认行为。

**为什么确定性层不肯给 `SUPPORTED`**
能判"引用存不存在"的代码，判不了"这句话算不算夸大"。让脚本顺手给个 `SUPPORTED`，
等于把"没查出问题"包装成"确认没问题"。所以这里把权限切死：确定性层只会否决，
`SUPPORTED` 必须由一条通过 Schema 校验的 Judge 结论来背书，且仍要被确定性层压。
代价是必须有 Judge 才能 PASS——这不是缺陷，是让"没核验"无法伪装成"已核验"。

**为什么先追问再改写**
原文的"几个接口""一些活动"是普遍状态。不追问只能写出更空的句子；追问能拿到 3 个接口、5 张表、
1500 人社群，改写质量来自信息增量，而不是修辞。追问上限（2 轮 × 3 题）是为了避免把改写变成审讯。

**为什么保留"未解决项"**
用户跳过的问题、无法佐证的表述、互相冲突的时间，都必须显式列出。
把缺口藏起来，等于把风险留给面试现场。

## 已知限制

- **语义核验只比较「Claim ↔ 它所引用的证据」**，不核验证据本身是否为真。用户自述夸大，核验也拦不住——那种问题要靠背调，不靠脚本。
- Judge 是模型，会犯错。改写幅度大、原文本身含糊、跨句合并的表述，漏判概率明显上升。`PARTIALLY_SUPPORTED` 的门槛是"能指出来哪半句没依据"，指不出来时它只会给 `UNSUPPORTED` 或低把握度，不会替你说"没问题"。
- 能核查的是 `reason` 与 `evidence.quote`，不是 Judge 的内部判断过程。协议里 `confidence` 是可选字段，有就原样转述，没有不许补。
- 确定性检查里的职责增强提示（`D_ROLE_INFLATION_HINT`）依赖字面重合，只共享泛词时不会触发；它只是补充信号，真正判定在 L2。
- 数字、时间仍是字面口径：`20 家` 与 `20 家客户` 能对上，`约 20 家` 里的"约"不是数字不参与比对；时间只识别 `YYYY.MM - YYYY.MM` 与"至今"。
- 未实现：多 Claim 之间的整体一致性（同一段经历两处口径不同）、行业规模常识校验、整篇简历级重排后的二次核验。
- 评测不自动执行：`eval_runner.py` 只准备任务、校验结果结构与算指标；Agent 运行由人在宿主环境完成。
- 触发用例的 `expected_behavior` 是自然语言说明，报告只按 `expected_trigger` 算 TP/FP/TN/FN，行为模式（先澄清 vs 直接改写）单独计数，不合成"完成率"。
- 隐私扫描不识别无标签中文姓名与无标签地址；不做 OCR、不做二进制格式转换；本地脚本不联网（模型层面见「隐私与安全」）。
- 六维评分未校准，只用于内部比较与自检。

## 真实性声明

本 README 里的结构、文件清单、用例数量、校验结果均来自本仓库实际文件与脚本运行输出
（工具版本 1.2.0，测试 90 条：89 通过 + 1 条真实模型用例默认跳过，2026-12-10 实测）。
Benchmark 一节的数字来自手填的合成示例，已在该节标注，不代表真实测量结果。
样例中的简历、JD、追问记录全部为合成数据，不含真实个人信息；仓库不含真实用户简历。

## License

本仓库按 MIT License 发布，详见 `LICENSE.md`。

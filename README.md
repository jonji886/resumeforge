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
4. **事实锚定改写**：每条 bullet 按 XYZ 组织，职责层级不升级，数字只用原文或用户确认过的。
5. **确定性校验**：跑零依赖脚本，检查数字与单位溯源、时间冲突、重复、内部 ID 泄漏、ATS 结构与 JD 字面关键词命中。
6. **交付**：输出简历 + 修改说明 + 校验报告，并列出未解决项，用户确认后才算完成。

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
│   └── quality_rubric.md           # 六维评分、判定规则、规则号对照
├── scripts/
│   └── validate_resume.py          # 确定性校验（仅标准库，无网络）
├── evals/
│   ├── trigger_evals.json          # 触发边界测试集（9 正 / 12 负）
│   └── case_studies/               # 2 组端到端对照样例 + 实际校验输出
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

退出码：`0` 无阻断项；`1` 存在 CRITICAL/HIGH；`2` 参数或文件错误。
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

## 评分口径

`references/quality_rubric.md` 定义了六维评分（JD 相关性、证据覆盖、扫读性、清晰度、简洁度、ATS）
与 `PASS` / `REVISE` / `BLOCK` 判定。**这是工程自检阈值，未经真实 HR 样本校准**，
对外不能说成"HR 通过率"，也不能用高分抵消事实错误。

## 评估

`evals/trigger_evals.json`：21 条触发边界用例（9 条正样本 + 12 条负样本，含 2 条"近义但不应触发"）。

- 正样本覆盖：直接请求、同义改写、缺口分析、单条 bullet、应届生、跨行转岗、英文请求。
- 负样本覆盖：无材料、纯翻译、纯排版、面试模拟、招聘方写 JD、概念问答、要求编造、纯校对、职业咨询、薪资、格式转换。

评判方式是人工/LLM judge，判据写在文件里；**没有做过自动跑批，也没有准确率数字**。
数字校验回归用例可通过 `python3 -m unittest discover -s evals -p 'test_*.py'` 运行。
Agent 端到端评估协议见 `evals/README.md`。仓库当前没有真实用户研究数据，不宣称已证明提效或提升投递结果。

`evals/case_studies/` 两组端到端样例：

| 案例 | 场景 | 校验结果 |
|---|---|---|
| `case_01_fresh_grad_no_bigtech` | 应届生，无大厂，信息极薄 | `PASS`，0 阻断，覆盖率 4/7（缺失 Django/Redis/Linux） |
| `case_02_career_switch_to_ai` | 运营转 AI 应用，技术深度浅 | `PASS`，0 阻断，覆盖率 4/5，1 条 MEDIUM（"大模型"非用户原话） |

每组含 `before.md`、`jd.md`、`interview.md`、`after.md`、`validation.txt`（真实脚本输出）与 `case.md`（逐条改动依据）。
结果可以自己复现，命令写在每个 `case.md` 里。

## 设计取舍

**为什么用脚本而不是让模型自查**
模型自查同一份内容，容易复述自己的判断。数字、时间、重复、内部 ID 这类问题本质是字符串比对，
交给确定性代码更可靠、更便宜、可回归。语义类问题则明确交回人工，不假装能自动判定。

**为什么校验脚本零依赖**
Skill 会被放进各种环境（本地、容器、CI），装不上依赖就等于没有校验。
只保留标准库，`python3 scripts/validate_resume.py` 在任何 3.9+ 环境都能跑，也不联网。

**为什么先追问再改写**
原文的"几个接口""一些活动"是普遍状态。不追问只能写出更空的句子；追问能拿到 3 个接口、5 张表、
1500 人社群，改写质量来自信息增量，而不是修辞。追问上限（2 轮 × 3 题）是为了避免把改写变成审讯。

**为什么保留"未解决项"**
用户跳过的问题、无法佐证的表述、互相冲突的时间，都必须显式列出。
把缺口藏起来，等于把风险留给面试现场。

## 已知限制

- 脚本关键词统计是字面命中 + 少量同义词，不代表需求语义覆盖、岗位匹配分或 ATS 录取概率；实际需求覆盖须逐条映射证据。
- R05/R06 依赖文本相似度，改写幅度很大时可能漏报；`--claims` 提供结构化映射时更准。
- 时间区间只识别 `YYYY.MM - YYYY.MM` 与"至今"，其他写法会漏。
- 不做 OCR、不做二进制格式转换、不联网。
- 六维评分未校准，只用于内部比较与自检。

## 真实性声明

本 README 里的结构、行数、用例数量、校验结果均来自本仓库实际文件与脚本运行输出；
样例中的简历、JD、追问记录全部为合成数据，不含真实个人信息。

## License

本技能已发布到 SkillHub 社区源（slug：`resumeforge`），可通过 `skillhub` 命令行安装。
未附开源许可证文件，默认保留所有权利；如需在其他平台再分发，请先确认该平台的分发要求。

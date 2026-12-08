# ResumeForge 需求文档（含技术架构设计）

| 项目 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 日期 | 2026-12-04 |
| 文档性质 | 产品需求 + 技术架构合并规格，供实现方（编码 Agent / 开发者）直接据此开发 |
| 产品名称 | ResumeForge |
| 产品定位 | 基于个人事实库、证据追溯与独立审计的 AI 简历定制工具 |
| 交付形态 | 本地 Python 应用：Core Engine + CLI + Skill 入口 + 静态 HTML 审计报告 |
| 运行环境 | 本地 macOS 单机，无服务端、无容器 |
| 首版范围 | Phase 1–3（见第 10 章），Phase 4–5 为按需触发 |

## 阅读指引

本文档由 PRD v0.4（产品需求）与技术架构方案 v2.0（技术选型）合并而成，并补充实现方必须遵守的交付纪律。文档自包含，实现方无需依赖任何外部对话上下文。

章节用途：

- 第 1–3 章：产品定位、范围与业务流程，说明"要做什么、不做什么"。
- 第 4 章：全局设计约束 C1–C12。**这是硬性约束，优先级高于其余所有章节**；其他章节任何描述与本节冲突时，以本节为准。
- 第 5 章：功能需求 F1–F11，每项含规则与验收标准。
- 第 6–7 章：数据模型与持久化、技术架构与选型（含选型论证与已知坑）。
- 第 8–9 章：运行追踪/审计/评测三套机制、测试与验收标准。
- 第 10 章：分阶段实施计划（Phase 1–5，每阶段含验收标准）。
- 第 11 章：不引入技术清单、已知实现坑、术语表、交付纪律。

实现方首次接手时的最短阅读路径：第 1 章 → 第 4 章 → 第 10 章 Phase 1 → 第 6 章数据模型，即可开始编码；遇到具体模块再回查第 5 章对应条目。

---

# 1. 产品定位与目标

## 1.1 要解决的问题

现有 AI 简历工具的典型做法是：输入 JD 与简历 → 提取关键词 → 改写措辞 → 优化 ATS 匹配度 → 输出定制简历，部分产品再附一个"简历评分"。这类工具存在四个结构性问题：

1. **信息缺口无法靠改写弥补**。原始简历本身信息不完整时，改写只能润色已有内容，无法补上缺失的关键经历。
2. **AI 会悄悄拔高**。把"参与"写成"负责"，把"了解"写成"熟练"，把团队成果写成个人主导成果——用户往往察觉不到。
3. **生成结果无法追溯**。简历里某句话到底来自哪段真实经历，没有记录，也没有校验。
4. **看着匹配，面试露馅**。简历表达符合 JD，但候选人无法解释具体工作内容、技术决策与项目过程。

此外，用户每换一个岗位都要向 AI 重复补充同一批个人经历。

## 1.2 核心价值

让 AI 不只是修改简历，而是：**帮助用户挖掘真实经历、补充关键信息，并确保最终简历中的重要表述有据可查、经得起面试追问。**

产品的核心差异化不在"简历生成效果"，而在**生成结果的事实可靠性与可追溯性**。因此实现过程中凡在"证据链完整性"与"功能丰富度 / 开发速度"之间取舍时，一律优先证据链完整性。

## 1.3 与传统工具的对比

| 维度 | 传统简历工具 | ResumeForge |
|---|---|---|
| 输入处理 | 直接改写简历 | 先提取事实，再审计提取是否遗漏 |
| 信息补充 | 依赖当次输入 | 主动追问，建立可复用个人事实库 |
| 匹配逻辑 | 关键词匹配、ATS 分数 | 真实经历与岗位要求对齐 |
| 质量保障 | 生成后简单检查或打分 | 原文覆盖审计 + Claim 覆盖审计 + 事实审计 + 面试可辩护性审计 |
| 复用性 | 每次重新输入经历 | 已确认事实跨岗位复用 |
| 决策权 | 部分产品支持达标自动投递 | 始终由用户决定是否投递 |

## 1.4 目标用户与使用场景

- 首版：作者本人 dogfooding（个人求职自用，目标岗位为 AI FDE / AI 应用工程师 / AI 解决方案岗）。
- 次级：具备一定技术背景、使用 AI Agent 环境的求职者。
- 不将 Agent 环境作为长期用户的硬性限制（后续可扩展入口形态）。

核心场景：给定一份原始简历与一个目标岗位 JD，系统识别经历缺口、主动追问、建立已确认事实库、生成岗位定制简历，并对原文覆盖、Claim 证据、事实真实性边界与面试可辩护性进行审计，最终由用户确认后导出简历与审计报告。

## 1.5 首版成功标准

首版不以下载量、用户规模、页面数量、代码行数或简历评分作为成功标准。重点验证以下能力：

| 维度 | 成功标准 |
|---|---|
| 事实提取 | 重要事实保留来源与原始上下文，可定位回原文 |
| 提取完整性 | 能发现提取过程中的关键数字、日期、职责限定词遗漏 |
| 事实确认 | 可通过多轮对话补充并确认事实，支持分级与批量确认 |
| 事实管理 | 状态机可控，版本只增不改，历史可还原 |
| 简历生成 | 基于已确认事实生成岗位定制简历 |
| 证据追溯 | 每条重要 Claim 可追溯到 Fact 及其版本 |
| 内容审计 | 能发现职责夸大、数字失真、技术能力拔高、对象关系颠倒 |
| 面试审计 | 能识别难以解释或缺少依据的表述，并给出可能的面试追问 |
| 风险阻断 | Critical / High 风险无法被自动放行 |
| 工程可靠性 | 有运行记录、错误分类、有限重试、断点恢复 |
| 效果评估 | 有固定测试集与可复现的评测记录 |
| 实际使用 | 能真实完成多个岗位的简历定制流程，降低重复工作量 |

## 1.6 首版明确不做

自动投递简历；招聘网站爬取；简历模板商城；多用户 SaaS；云端个人简历数据库；复杂 Multi-Agent 协作；以大模型评分达到某分数作为投递条件；自动判断用户是否应投递某岗位；承诺提升面试率或通过率；为提高岗位匹配度而虚构或拔高经历。

其余技术层面的不引入项见第 11.1 节。

---

# 2. 产品范围

## 2.1 P0（首版必须实现）

原始简历解析（Markdown / TXT）；JD 解析与要求分层；原始简历事实提取；Source Coverage Audit；个人事实库（状态、版本、分级确认）；JD 缺口识别与主动追问；基于已确认事实生成定制简历；Claim 原子化与证据映射；Claim Coverage Audit；Fact Audit；Interview Defensibility Audit；独立 Reviewer；有限轮次风险修复与重新审计；人工确认；Markdown / JSON 导出；最小 CLI 与薄 Skill 入口；SQLite 持久化；JSONL Trace；pytest 测试集。

## 2.2 P1（核心流程稳定后建设）

静态 HTML 审计报告（Python 渲染）；PDF / DOCX 简历解析；DOCX / PDF 简历导出；LLM 语义审计层补全与增量审计；只读 FastAPI 接口（按需）；脱敏演示数据集。

## 2.3 P2（当前不建设，出现明确需求后评估）

React Web 工作台；完整读写 API；MCP 工具接口；LangGraph 编排；Langfuse 可观测；异构模型交叉审计；面试问题自动生成与面试回答联动；投递反馈统计。

---

# 3. 核心业务流程

## 3.1 主流程（15 步）

```text
输入：原始简历 + 目标岗位 JD
  |
① 文档解析（简历、JD）
  |
② 原始事实提取
  |
③ Source Coverage Audit（原文覆盖审计）
  |
④ 建立初始事实库（全部 extracted 状态）
  |
⑤ JD 要求分析与分层
  |
⑥ 缺口识别 + 主动追问        ← ④⑥⑦ 可迭代多轮
  |
⑦ 更新事实库（确认 / 补充 / 拒绝）
  |
⑧ 最终岗位匹配分析
  |
⑨ 生成岗位定制简历
  |
⑩ Claim 原子化拆解与证据映射
  |
⑪ Claim Coverage Audit
  |
⑫ Fact Audit
  |
⑬ Interview Defensibility Audit
  |
⑭ 风险修复与重新审计（最多 2 轮）
  |
⑮ 用户确认与导出
```

## 3.2 流程设计原则

1. 初始事实库在提取后立即建立，不需等追问完成。
2. 初始提取的事实默认 `extracted`，不得直接进入正式简历。
3. 缺口识别（⑥）可基于初始 extracted 库进行；**正式岗位匹配分析（⑧）必须发生在事实库确认与补充（⑦）之后**。
4. 只有符合准入条件的事实（confirmed / batch_confirmed）才能用于正式简历生成。
5. 简历生成后必须经过 Claim 覆盖审计与事实审计，审计未通过不得导出。
6. Critical / High 风险不能因修复轮次耗尽、Token 预算耗尽或模型调用失败而自动放行。
7. 用户确认是流程的必经节点，最终投递决定始终由用户作出。

---

# 4. 全局设计约束（C1–C12）

以下 12 条为硬性约束，是本项目区别于普通 AI 简历工具的实质内容。实现方不得自行放宽；如认为某条无法实现，需明确提出而非静默变通。

| 编号 | 约束 | 检测方法 |
|---|---|---|
| **C1 不编造** | 生成简历只能重组、精简、突出、改写**已确认事实**。禁止虚构经历与成果、擅自增加量化指标、把"参与"写成"负责"、把"负责"写成"主导"、把"使用某技术"写成"设计其架构"、把团队成果写成个人成果、把模型推断写成用户真实经历。 | Fact Audit 确定性层 + 对抗测试集（9.3） |
| **C2 状态机准入** | 仅 `confirmed` / `batch_confirmed` 事实可进入正式简历；`extracted` / `pending` / `inferred` / `rejected` 一律禁止。 | 导出前全量校验，违反抛 `FACT_NOT_CONFIRMED` 并阻断 |

> **C2' 修订（2026-12-05，用户拍板）**：准入依据从"用户人工确认"扩展为"用户确认 **或** 确定性锚点机检"。
> 新增状态 `auto_admitted`（`confirmation.method="machine"`，准入依据可追溯）：导入/修订时由
> `app/audit/extract_gate.py` 机检——数量锚点回查、职责升级拦截、熟练度升级拦截、排他性断言核对，
> 全部通过才准入；不通过转 `pending`（不进简历、不打扰用户，缺口由 gaps 暴露）。
> `ADMISSIBLE_STATUSES = {confirmed, batch_confirmed, auto_admitted}`。人工 confirm/reject 路径保留。
> 修订动机：70 条事实的人工批量确认是安全剧场（用户必点全选），而失真形态（改数字、抬职责）
> 恰是脚本可 100% 检出的；人工注意力移到唯一终审点——导出 diff（F10.1）。
> C5 不受影响：机检不使用 confidence，守卫测试 `test_no_confidence_to_status_write_path` 保留
> confidence 禁令（`auto_confirm` 字面量禁令随本次修订移除，理由见测试 docstring）。
| **C3 版本不可覆盖** | 事实内容变化必须创建新版本（version 自增 + supersedes 指向旧版本），旧版本永久保留可读。Claim 必须引用 `fact_id + version` 二元组，禁止只引用 fact_id。历史简历版本永久绑定生成时使用的事实版本，不因后续修改而改变含义。 | `test_fact_version.py`，含"历史简历引用被新版本覆盖"回归用例 |
| **C4 确认不等于证明** | 四个概念必须在数据结构上分离且不得互相推导：用户确认状态 `status`、信息来源 `source.type`、客观证据 `evidence_refs`、模型置信度 `confidence`。用户确认 ≠ 系统已客观证明真实。任何输出文案不得出现"已验证真实"，只能说"用户已确认"。 | 数据模型审查 + 报告文案检查 |
| **C5 confidence 禁令** | `confidence` 仅供人工参考与排序。禁止用它做事实准入判断、禁止用它跳过确认、禁止出现 `if confidence > X: auto_confirm` 类逻辑。 | `test_fact_status.py` 断言不存在 confidence → status 的写路径 |
| **C6 审计不得自我放行** | 简历生成与审计必须分离调用：不同会话、不同 Prompt、独立组装输入。Reviewer 输入为「原始材料引用 + 已确认事实及版本 + 生成简历 + Claim 映射 + 审计规则」，**不含生成模型的推理过程或自我解释**。同模型独立会话不等于真正独立，该局限必须在代码注释与文档中写明。 | 代码审查 + Reviewer Prompt 审查 |
| **C7 预算耗尽不等于通过** | 模型调用失败、重试次数用尽、修复轮次达上限、Token 预算耗尽，均不得将审计状态置为 `PASS`。未解决的 Critical / High 风险必须保留并阻断最终导出。 | `AUDIT_CRITICAL` 阻断路径 + "High 风险口头确认后错误放行"回归用例 |
| **C8 口头确认不放行** | 用户口头声称"我确实做过"不能解除 High 风险。正确路径：更新事实库 → 创建新事实版本 → 重新确认 → 重新生成受影响 Claim → 重新执行校验与审计。禁止直接修改审计结果状态来绕过事实确认。 | 状态流转测试 + 回归用例 |
| **C9 确定性校验每轮全量** | Python 确定性校验（引用有效性、状态合法性、版本存在性、数字锚点）每轮审计全量执行，不得为省时间跳过。增量策略只允许用于 LLM 语义审计，且首版直接全量。 | 审计流程日志检查 |
| **C10 双轨验收不得混淆** | 引用与结构有效性属可程序化确定性验证，要求 100%；语义保真（是否夸大、是否改变含义）只能由 LLM + 人工判断，属概率能力，禁止承诺 100%，禁止把小样本检出率表述为系统整体准确率。 | 指标报告格式审查 |
| **C11 展示层不得由 LLM 生成** | HTML 审计报告必须由 Python 渲染器从结构化 `AuditResult` JSON 生成，禁止让 LLM 直接输出整份 HTML。理由：LLM 生成会二次表述审计结果造成失真，且不可重复、不可自动化测试。可验收属性：修改展示模板不触发任何模型调用。 | 渲染链路代码审查 + 测试 |
| **C12 入口不得绕过引擎** | CLI 与 Skill 只是交互入口，业务逻辑只在 Core Engine 实现一次。禁止 Skill 自行维护事实库、自行实现审计规则、自行判断风险放行、直接读写 SQLite 或 JSON 文件绕过引擎。 | 架构审查 |

---

# 5. 功能需求

## F1 简历与 JD 解析

### F1.1 输入

- 原始简历：**P0 支持 Markdown / TXT**；P1 支持 PDF / DOCX；图片简历 OCR 暂不支持。
- 目标 JD：粘贴文本，或 TXT / Markdown 文件。
- 遇到 P0 不支持的格式，必须明确报错提示"格式暂不支持，请转为 Markdown / TXT"，**禁止静默截断或丢弃内容**。

### F1.2 JD 结构化解析

将 JD 拆为四类：

| 类别 | 说明 |
|---|---|
| 硬性条件 | 学历、工作年限、语言、地点等明确条件 |
| 核心能力 | 岗位必须具备的技术与业务能力 |
| 岗位职责 | 实际需要承担的工作与交付责任 |
| 加分项 | 优先考虑但非必要的条件 |

每项要求记录：`requirement_id`、`requirement_text`、`requirement_type`、`importance`、`evidence_expectation`（需要哪些证据支撑）、`source_text`（JD 原文片段）。

### F1.3 硬性条件处理（禁止二元判断）

状态取值：

| 状态 | 含义 |
|---|---|
| `confirmed_match` | 有已确认事实支持匹配 |
| `confirmed_mismatch` | 有明确事实表明不匹配 |
| `uncertain` | 信息存在但不足以判断 |
| `insufficient_information` | 缺少必要信息 |
| `user_preference` | 属用户个人选择（地点、薪资等），非招聘硬门槛 |

规则：
1. 没有证据不代表用户不具备该能力；**信息缺失禁止判定为能力不匹配**。
2. 只有 `confirmed_mismatch` 才提示不匹配。
3. 年限、学历等边界情况一律标 `uncertain`，交人工判断。
4. 系统只提示差异与潜在风险，**不自动阻断流程、不替用户决定是否投递**。

### F1.4 简历事实提取

提取范围：基本信息、工作经历、项目经历、工作职责、技术栈、业务场景、项目规模、业务成果、个人贡献、客户与系统集成情况、教育经历、证书、量化指标。

每条提取结果保留：`fact_id`、`source_id`、`source_text`（原文片段，原样保留）、`source_span`（页码 / 段落 / 句子 / 字符范围定位）、`extracted_content`、`confidence`、`extraction_status`。

**禁止模型自行补充缺失的学历、职位、公司、日期。**

### F1.5 验收标准

1. 能正确解析一份真实简历（Markdown / TXT）并提取主要工作经历、项目、技术栈与量化成果。
2. JD 核心要求能结构化输出，每项带 requirement_id 与 source_text。
3. 每条提取事实保留原始来源且 source_span 可定位回原文。
4. 解析失败时提供明确错误信息，无静默丢弃。
5. 未支持的格式给出明确提示而非尝试解析。
6. 解析结果可供用户检查与修正。
7. 硬性条件不满足时只提示，不阻断。

---

## F2 Source Coverage Audit（原文覆盖审计）

### F2.1 检查对象与目的

检查对象是 **原始简历 → 事实提取结果**，即判断提取过程有没有丢信息、弱化信息或改变信息。**它不判断原始简历本身是否客观真实。**

典型失真案例（必须能被检出）：原文"独立负责 20+ 家客户的技术支持，参与 ERP/MES 系统集成"，提取结果变成"服务 20+ 家客户，参与 ERP/MES 系统集成"——"独立负责"被悄悄丢弃。若无本审计，后续整条证据链看起来全绿，但简历已被削弱。

### F2.2 检查维度

| 维度 | 示例 |
|---|---|
| 数字 | 20+ 家客户、80+ 个应用、40% 提升 |
| 时间 | 2021.04—2026.01、3 年 |
| 职责 | 独立负责、参与、协助 |
| 程度 | 了解、熟悉、掌握、精通 |
| 范围 | 全流程、部分模块、单一环节 |
| 条件 | 在特定业务场景下、针对特定客户 |
| 否定 | 未独立开发、没有生产经验、不支持 |
| 对象关系 | "独立负责客户支持，但参与项目交付"这类 A-B 配对 |

### F2.3 实现方式（两层，先确定性后语义）

**第一层 · Python 确定性检查（首版必须实现）**
- 正则提取原文与提取结果中的全部数字 + 单位、日期区间；
- 关键限定词表提取与比对，词表至少覆盖：独立、主导、负责、参与、协助、配合、精通、熟练、掌握、熟悉、了解、全部、部分、首个、唯一、未、没有、不；
- 否定词识别；
- 原始句子与提取条目的关联检查；
- `source_span` 完整性与字段非空检查。

**第二层 · LLM 语义回查（P1 补全）**
对照原文与提取结果判断：是否遗漏重要职责、是否弱化或改变个人贡献、是否扩大或缩小工作范围、是否改变能力程度、是否丢失否定条件与适用范围。

### F2.4 输出

每项原始信息标记为 `covered` / `partially_covered` / `missing` / `uncertain`，并保留原始文本、提取结果、差异说明与 severity。

发现 high severity 遗漏时：要求重新提取或交用户确认，**不得直接进入正式事实库**。

输出示例：

```json
{
  "source_id": "RESUME_001",
  "coverage_status": "incomplete",
  "missing_items": [
    {
      "original_text": "独立负责20+家客户的技术支持",
      "missing_concept": "独立负责",
      "severity": "high"
    }
  ],
  "passed": false
}
```

### F2.5 必须声明的局限

关键词覆盖检查 **不等于** 语义完整性证明。系统必须保留检查结果与未解决的不确定项并上报，不得静默判定通过。该说明需写入代码注释与文档。

### F2.6 验收标准

1. 数字与日期差异能被确定性检测。
2. 重要职责限定词遗漏能被测试用例发现（含 10 个提取对抗样本）。
3. 否定信息遗漏能被检出。
4. 原始文本可通过 source_span 定位。
5. 语义审计结果附明确原因，不确定项被保留而非忽略。

---

## F3 JD 匹配与主动追问

### F3.1 缺口识别

将 JD 核心要求与事实库关联，识别六类缺口：

| 缺口类型 | 追问方向示例 |
|---|---|
| 职责缺口 | 是否独立负责方案设计？独立完成还是团队协作？ |
| 技术能力缺口 | 是否实际开发或调试过 API？为什么选这个技术？ |
| 业务场景缺口 | 项目解决了什么业务问题？ |
| 项目规模缺口 | 涉及多少客户、系统、用户或数据量？ |
| 业务成果缺口 | 是否有上线、效率或成本改善？如何验证？ |
| 个人贡献缺口 | 哪些工作由本人完成，哪些由同事完成？ |

### F3.2 追问机制

追问示例——JD 要求"独立完成企业级 AI Agent 的设计与落地"，事实库只有"使用 Dify 搭建内部知识库问答助手"，可追问：
1. 这个助手是否由你从零搭建？
2. 是否涉及 Workflow、MCP 或 API 工具调用？
3. 你负责哪些模块，哪些由同事完成？
4. 是否有实际使用者与使用反馈？
5. 是否做过异常处理或效果评估？

### F3.3 追问规则（全部强制）

1. 每轮最多 3–5 个问题，按"JD 重要度高 × 证据缺失"排序。
2. 每个问题必须关联具体 `requirement_id`，并说明提问目的。
3. 不重复询问事实库已有充分证据的信息。
4. 允许用户回答"不知道""没有数据"或跳过；**用户跳过的问题禁止系统自动补全**。
5. 不为追求量化而强迫用户提供数字。
6. **禁止诱导用户把"参与"描述成"独立负责"**，禁止暗示性提问（如"你应该独立负责过吧？"）。
7. 回答模糊可继续追问，但单个问题追问次数上限默认 2 次，达到上限标记 `unknown`。
8. 用户回答不得直接写入简历：必须先转为事实记录（保留用户原始回答文本），再由用户确认。

### F3.4 问题结构与状态

问题字段：`question_id`、`requirement_id`、`question`、`reason`、`expected_evidence[]`、`priority`。

追问状态：`pending` / `answered` / `skipped` / `unknown` / `needs_clarification` / `completed`。

### F3.5 验收标准

1. 能根据缺口生成针对性问题，每个问题关联具体 JD 要求并说明目的。
2. 支持多轮追问，支持跳过与中断恢复。
3. 不重复询问已有充分证据的问题。
4. 模糊回答会触发追问，但追问次数有上限。
5. 信息充分时能停止追问。
6. 未确认信息不能直接进入正式简历；无法获取的内容标记为待补充而非编造。

---

## F4 个人事实库

### F4.1 设计目标

建立跨岗位复用的本地个人事实库。首次建库后，针对不同 JD 只需补充新经历或确认存疑事实，避免每次从头整理简历。

**复用原则**：不同岗位可引用同一事实，但**不能改变事实本身**。同一段经历可按岗位调整表达侧重（如 ERP/MES 集成经历：FDE 岗突出客户交付与系统集成、技术支持岗突出问题定位与接口排查、解决方案岗突出需求分析与方案设计），事实内容不变。不同岗位生成的简历**不得反向覆盖原始事实库**。

### F4.2 事实分类

`work_experience` / `project_experience` / `technical_skill` / `business_result` / `metric` / `responsibility` / `problem_solving`。

### F4.3 事实状态机

| 状态 | 含义 | 能否进入正式简历 |
|---|---|---|
| `extracted` | AI 从材料提取，尚未确认 | 否 |
| `pending` | 等待用户补充或确认 | 否 |
| `confirmed` | 用户单条确认 | 是 |
| `batch_confirmed` | 用户批量核对确认 | 是 |
| `inferred` | 模型推断 | 否（终态，永不自动升级） |
| `rejected` | 用户明确否认或拒绝 | 否（终态，永久禁用） |

转移规则：

```text
extracted --(单条确认)--> confirmed
extracted --(批量核对)--> batch_confirmed
extracted --(需补充)--> pending --(补充后确认)--> confirmed
任意状态 --(用户否认)--> rejected
模型推断 --> inferred
confirmed / batch_confirmed --(内容变更)--> 新 version，状态回到 extracted，必须重新确认
```

**`rejected` 事实永久禁用**，任何查询默认过滤，不得在后续岗位中复活。

### F4.4 来源、证据与确认状态分离（C4）

- **信息来源 `source.type`**：`resume_source` / `user_confirmation` / `project_document` / `system_log` / `external_reference`
- **客观证据 `evidence_refs`**：项目文档、代码仓库、系统日志、截图或交付记录等可核验材料
- **用户确认状态 `status`**：见 F4.3

不能因为用户确认了事实，就将其标记为拥有客观证据；也不能因为存在客观证据就跳过用户确认。

### F4.5 分级确认机制

| 事实类型 | 确认方式 |
|---|---|
| 公司、职位、任职时间 | 批量展示 diff，用户一次性核对 → `batch_confirmed` |
| 普通工作内容 | 批量展示原文 vs 提取结果 |
| 职责、个人贡献 | 重点展示，关键差异必须逐条确认 |
| 数字、量化成果 | 必须展示数字原文出处，**必须逐条确认** |
| 追问新增信息 | 保留用户原始回答，确认后入库 |
| AI 推断信息 | 不允许进入正式事实库 |

确认记录至少包含：`confirmation.method`（individual / batch）、`confirmed_at`、`confirmed_content_version`。**事实内容变化后原有确认不自动继承。**

### F4.6 版本管理

事实修改不得覆盖历史内容。字段：`fact_id`、`version`、`content`、`supersedes`（被替代的旧版本号）、`updated_at`。

```text
FACT_001
  |-- version 1：参与客户技术方案设计
  |-- version 2：独立负责部分客户技术方案设计
```

version 2 必须重新确认。历史简历仍引用生成时使用的事实版本，不因后续修改而改变历史记录含义。首版只需 JSON / SQLite 保存版本记录，不需要事件溯源系统。

### F4.7 验收标准

1. 未确认事实不能进入正式简历（确定性拦截，要求 100%）。
2. 事实修改必须产生新版本，修改后必须重新确认。
3. 历史版本可正常读取，`rejected` 事实不可被复活使用。
4. 事实能跨岗位复用，且能识别重复事实。
5. 每条事实可追溯来源，来源与证据字段可区分。
6. AI 推断信息不能自动变为已确认事实。

---

## F5 岗位定制简历生成

### F5.1 生成原则

简历只能基于 `confirmed` / `batch_confirmed` 状态的事实生成。

允许：优化语言表达、调整经历顺序、按岗位突出相关项目、合并重复内容、口语化转专业表达、中文经历翻译为英文。

禁止：编造工作经历、虚构项目成果、擅自增加量化指标、将参与描述为负责、将负责描述为主导、将使用某项技术写成独立设计其底层架构、将推断或未确认信息写入正式简历。

**不为了匹配 JD 而改变事实边界。**

### F5.2 定制策略（按优先级）

1. 突出与 JD 高度相关的真实经历；
2. 优化项目描述与职责表达；
3. 调整工作经历与项目经历的排列顺序；
4. 删除明显无关内容；
5. 补充能支撑岗位要求的**已确认**事实。

### F5.3 基本信息锁定字段

姓名、联系方式、雇主、职位、工作日期、学历、证书——生成时禁止修改。发现原始信息不一致时必须要求用户确认，不允许模型自动修改。

### F5.4 Claim 原子化（核心数据结构）

每条简历 Bullet 必须拆解为一个或多个原子 Claim，每个 Claim 关联具体事实版本。

结构示例：

```json
{
  "claim_id": "CLAIM_001",
  "bullet_id": "BULLET_001",
  "subject": "候选人",
  "action": "负责",
  "object": "客户PaaS技术支持",
  "scope": "20+家KA客户",
  "responsibility_level": "responsible",
  "conditions": [],
  "fact_refs": [
    { "fact_id": "FACT_001", "version": 1 }
  ]
}
```

Bullet 拆解示例：

```json
{
  "bullet_id": "BULLET_001",
  "text": "负责20+家企业客户的PaaS技术支持与方案交付，推动80+个应用上线",
  "claims": [
    { "claim_id": "CLAIM_001", "text": "负责企业客户PaaS技术支持", "fact_refs": [{"fact_id": "FACT_001", "version": 1}] },
    { "claim_id": "CLAIM_002", "text": "服务20+家企业客户", "fact_refs": [{"fact_id": "FACT_002", "version": 1}] },
    { "claim_id": "CLAIM_003", "text": "推动80+个应用上线", "fact_refs": [{"fact_id": "FACT_003", "version": 1}] }
  ]
}
```

规则：
- 每个原子 Claim 必须有明确来源，`fact_refs` 非空；
- 一条 Claim 可关联多条事实，一条事实可支撑多个 Claim；
- Claim 必须保留来源原文与 `source_span`；
- **禁止只引用 fact_id 而不记录 version**（C3）；
- **不允许通过引用一条真实事实来掩盖其他无来源的描述**（这是 Claim 原子化存在的理由）。

`responsibility_level` 取值：`independent` / `lead` / `responsible` / `participate` / `assist`。

### F5.5 简历版本记录

每次生成必须记录：`resume_version_id`、`target_jd_id`、`used_fact_versions`（生成时使用的全部 fact_id + version）、`generated_at`、`audit_status`。

### F5.6 输出格式

P0：Markdown、JSON（含完整 Claim-Evidence 映射）。P1：DOCX、PDF。

格式要求：ATS 友好、单栏布局、标准章节标题、避免复杂表格、避免图片化文字、字体与间距一致、重点突出 JD 相关经历。

### F5.7 验收标准

1. 每条 Bullet 都有 Claim 映射，每条 Claim 都有事实版本引用。
2. 所有数字 Claim、职责 Claim、关键技术 Claim 都有事实来源。
3. 未确认信息不出现在正式简历中。
4. 锁定字段未被修改。
5. 导出文件可正常打开与编辑。

---

## F6 Claim Coverage Audit（Claim 覆盖审计）

### F6.1 检查对象与目的

检查对象是 **生成后的简历 Bullet → Claim 拆解结果**，即防止拆解过程改变原表达的主体、动作、对象与职责程度。它是 Source Coverage Audit 在生成端的对应审计（双向覆盖）。

### F6.2 必须检出的两类失真（写入代码注释）

**类型一 · 职责提升**
原文："独立负责 20+ 家客户技术支持，**参与** ERP/MES 系统集成。"
错误拆解：
- Claim A："独立负责 20+ 家客户技术支持"
- Claim B："独立负责 ERP/MES 系统集成" ← "参与"被提升为"独立负责"

**类型二 · 对象关系颠倒**
原文："独立负责客户技术支持，参与项目交付。"
错误拆解："独立负责项目交付，参与客户技术支持。"
**关键词全部还在，但职责与对象的配对关系变了**——因此不能只检查关键词是否存在。

### F6.3 实现方式

**Python 确定性层（首版必须实现，这是拆解链的护栏）**
- Claim 字段完整性检查；
- Claim 与 Fact ID / Version 的引用存在性校验；
- **完备性回查**：从 Bullet 原文用正则抽取全部数字、日期、限定词、否定词，逐项断言其出现在某个 Claim 的字段中；缺失即打回重拆；
- Bullet 与 Claim 的数量与对应关系检查（每条 Bullet 至少 1 个 Claim，每个 Claim 必属某条 Bullet）；
- **对象关系配对粗筛**：抽取 Bullet 原文中的（限定词, 对象）二元组，与 Claim 的（`responsibility_level`, `object`）二元组比对，配对不一致标记 `distorted`。

**LLM 语义层**
语义覆盖判断、职责与对象关系判断、是否发生职责升级、是否存在语义遗漏或错误拆解。

### F6.4 输出

状态：`covered` / `partially_covered` / `missing` / `distorted` / `uncertain`。发现关键职责或对象关系错误时，**不允许进入最终简历**。

### F6.5 验收标准

1. 每条 Bullet 都能找到对应 Claim，每条 Claim 都能引用有效事实版本。
2. 关键数字、职责程度与对象关系可被审计。
3. "对象关系颠倒"测试用例必须被识别。
4. "职责提升"测试用例必须被识别。
5. 不能仅依赖关键词匹配判定通过。

---

## F7 Fact Audit（事实审计）

### F7.1 检查对象

Claim → Fact 引用关系，以及生成内容是否夸大或失真。

### F7.2 确定性校验（Python，每轮全量执行）

- Fact ID 是否存在；
- Fact Version 是否存在且与生成记录一致；
- 事实状态是否允许进入正式简历；
- 是否引用了 `rejected` / `pending` / `inferred` / `extracted` 事实；
- 数字是否存在对应事实来源；
- 数字与日期是否存在明显冲突；
- 引用关系是否完整。

**要求：引用有效性 100% 通过，否则不能通过审计。**

### F7.3 语义审计（LLM）

- 表达是否超出事实边界；
- 是否改变原始含义；
- 是否夸大职责或拔高技术能力；
- 是否虚构项目成果；
- 是否错误组合多个事实（每条单独为真，组合后含义失真）；
- 是否将推断内容写成客观事实；
- 是否与用户明确否认的信息冲突。

语义审计属概率性检查，**不承诺 100% 正确**，需通过测试集、人工抽查与审计记录持续验证（C10）。

### F7.4 风险等级

| 等级 | 说明 |
|---|---|
| `CRITICAL` | 明显虚构、事实冲突、无依据的关键经历 |
| `HIGH` | 职责拔高、关键数字无来源、严重语义失真 |
| `MEDIUM` | 描述不够准确、证据较弱、存在歧义 |
| `LOW` | 表达、结构或措辞优化建议 |
| `PASS` | 通过当前审计规则 |

### F7.5 验收标准

1. 不存在无效 Fact ID；
2. 不允许使用未确认事实；
3. 不允许引用不存在的事实版本；
4. 关键数字必须有来源；
5. Critical 风险必须阻断导出。

---

## F8 Interview Defensibility Audit（面试可辩护性审计）

### F8.1 目的

从面试官视角判断简历表述能否经得起追问。不只检查内容是否有事实来源，还检查候选人是否能解释具体工作过程。

### F8.2 审计维度

| 维度 | 检查问题 |
|---|---|
| 职责边界 | 是否把参与写成主导？ |
| 技术深度 | 是否掌握所写技术的实现细节？ |
| 业务价值 | 是否能解释成果如何产生？ |
| 项目真实性 | 能否讲清项目背景与实施过程？ |
| 个人贡献 | 能否区分个人工作与团队成果？ |
| 技术决策 | 能否解释为什么采用该方案？ |
| 问题处理 | 能否说明遇到的问题与解决方式？ |
| JD 错配 | 简历强调的能力与岗位核心要求是否一致？ |

### F8.3 输出字段

`claim_id`、`risk_type`、`severity`、`reason`、`interviewer_question`、`evidence_available`（事实库当前是否有答案）、`missing_information`、`suggested_revision`。

输出示例：

```json
{
  "claim_id": "CLAIM_001",
  "risk_type": "responsibility_exaggeration",
  "severity": "high",
  "reason": "事实库记录为参与技术方案交付，生成内容表述为独立负责",
  "interviewer_question": "你独立负责了方案中的哪些部分？",
  "evidence_available": false,
  "suggested_revision": "参与客户技术方案交付，负责接口问题排查与技术支持"
}
```

追问示例——Claim："基于 RAG 和 MCP 构建企业内部智能助手"：为什么选择 RAG？知识库如何切分与召回？MCP 实际调用了哪些工具？如何处理超时与异常？如何验证回答准确性？

### F8.4 处理原则

用户无法回答时，**禁止 AI 直接补写不存在的技术细节**。只能给两种建议：
1. 建议用户补充真实经历（走追问 → 入库 → 确认）；
2. 建议降低简历中的技术表达深度。

### F8.5 验收标准

1. 能识别职责夸大、技术深度不足、业务价值不清、数字缺乏依据、项目细节不足、JD 错配；
2. 每项风险定位到具体 Claim，并给出具体面试追问与修复建议；
3. 不自动编造缺失答案；
4. **不输出综合总分，不做自动投递判断**。

---

## F9 独立 Reviewer 与风险修复

### F9.1 Reviewer 设计

- 与简历生成任务分离：独立会话、独立 Prompt、独立输入组装（C6）；
- Reviewer 独立获取：原始材料引用、已确认事实及版本、简历内容、Claim 映射、审计规则；
- Reviewer **不接收**生成模型的自我解释或推理过程；
- Reviewer 的任务设定是"主动找问题"，Prompt 必须包含反谄媚指令（如"不要赞美这份简历"）；
- 输出必须结构化并经 Pydantic 校验，不接受自由文本作为审计结论；
- 首版可用同一模型供应商的独立会话，但必须在代码注释、README 与审计报告中写明：**同模型不同会话不等于真正独立，无法消除共同偏差**；缓解路径为异构模型交叉审计（P2）、规则引擎、人工抽查。

### F9.2 修复规则

自动修复**最多 2 轮**，每轮只处理新增或未解决的问题，不反复改动已通过审计的内容。

| 等级 | 处理规则 |
|---|---|
| `CRITICAL` | 必须删除或修正，禁止带入最终简历，阻断导出 |
| `HIGH` | 必须修正或补充事实后重新审计（走 C8 流程），禁止无提示放行 |
| `MEDIUM` | 最多修复 2 轮，剩余交用户判断 |
| `LOW` | 保留优化建议，不阻塞交付 |

修复过程**禁止为了让风险消失而擅自删除关键事实或编造解释**。

2 轮后仍存在的 Critical / High 风险：必须明确展示，要求用户处理（修改事实 / 删除表述 / 重新审计）后才能完成最终确认。**达到修复轮次上限不代表真实性审计通过。**

### F9.3 调用预算

- 限制单份简历的 Claim 数量；
- 限制每轮 Reviewer 的输入规模；
- LLM 语义审计只重审变化的 Claim 及其关联项；
- **确定性校验每轮全量执行**（C9）；
- 记录模型调用次数与 Token 消耗；
- 达预算上限停止自动优化，保留当前版本与剩余风险；
- **禁止通过跳过审计来满足预算要求**（C7）。

### F9.4 增量审计（P1）

依赖链：`Fact → Claim → ResumeBullet → AuditFinding`。某 Fact 变化时：定位关联 Claim → 定位关联 Bullet → 重新执行确定性校验 → 重新执行受影响的语义审计 → 更新审计结果。无法准确定位影响范围时退化为全量语义审计。**首版直接全量，不实现增量。**

### F9.5 验收标准

1. 自动修复不超过 2 轮；
2. Critical / High 风险无法绕过最终确认；
3. 预算或轮次耗尽不会把风险状态变成 PASS；
4. High 风险的口头确认不会直接放行（回归用例）。

---

## F10 人工确认、导出与审计报告

### F10.1 最终确认展示内容

最终简历内容；与原始简历的修改对比（diff）；新增或修改的事实；Claim-Fact-Evidence 映射；未解决风险；JD 核心要求覆盖情况；事实库变更记录；审计结果与执行记录。

用户确认项：新增事实是否真实、修改后的职责是否准确、量化指标是否可靠、最终简历是否可使用。

**最终投递决定由用户完成。系统不自动投递，不给出录用概率或面试成功保证。**

### F10.2 导出前校验（任一失败即阻断）

1. 不含 `extracted` / `inferred` / `pending` / `rejected` 状态事实；
2. 不含未解决的 Critical / High 风险 Claim；
3. 每条 Claim 引用有效 `fact_id + version`；
4. 锁定字段未被修改。

导出时同时保存：简历版本、对应 JD、Claim-Evidence 映射、审计报告、事实库变更记录。审计报告可单独导出。

### F10.3 静态 HTML 审计报告（P1）

生成链路：

```text
AuditResult (Pydantic) --> audit_result.json --> Python HTML Renderer --> audit_report.html
```

要求：单文件、内嵌数据、无外部 CDN 依赖；**禁止 LLM 生成 HTML**（C11）；可重复生成；JSON 可被自动化测试；修改展示模板不触发模型调用。

报告模块：

| 模块 | 展示内容 |
|---|---|
| 审计概览 | 简历版本、审计时间、状态 |
| 简历内容 | 原始 Bullet 与生成 Bullet 对照 |
| Claim 映射 | Claim 对应的 Fact ID 与版本 |
| 证据详情 | 原始来源、source_span、确认状态 |
| 风险列表 | 按 Critical / High / Medium / Low 分组 |
| 修复建议 | 风险原因与修改建议 |
| 面试追问 | Reviewer 可能提出的问题 |
| 审计记录 | Reviewer、规则版本、修复轮次 |
| 未解决问题 | 缺口清单与待确认项 |

### F10.4 公开演示脱敏要求（强制）

真实简历、联系方式、客户名称属敏感材料。对外演示（GitHub Pages、README 截图、面试展示）必须使用脱敏数据、合成简历、虚构客户名称、不含真实联系方式的示例。**禁止将真实审计报告上传到公开位置。**

### F10.5 验收标准

1. 导出前四项校验全部生效，任一失败阻断；
2. 审计报告可独立查看，不依赖后端运行；
3. 修改展示模板不触发模型调用；
4. JSON 审计数据可被自动化测试；
5. 公开示例不含真实敏感信息。

---

## F11 交互入口：CLI 与 Skill

### F11.1 职责划分

CLI 与 Skill 不是两套业务系统，而是 Core Engine 的两种使用方式，业务逻辑只实现一次（C12）。

- **CLI**：稳定、独立、可测试、可被自动化调用的执行入口。
- **Skill**：自然语言交互、任务引导、主动追问、结果展示。

### F11.2 CLI 命令

```bash
python -m resumeforge analyze-resume resume.md      # 解析简历（P0 仅 md/txt）
python -m resumeforge analyze-jd jd.md              # 解析 JD
python -m resumeforge facts list                    # 查看事实列表
python -m resumeforge facts show FACT_001           # 查看事实详情与版本
python -m resumeforge facts confirm FACT_001        # 单条确认
python -m resumeforge facts confirm --batch         # 批量确认（分级确认中的批量档）
python -m resumeforge gaps                          # 查看缺口与待追问项
python -m resumeforge resume generate               # 生成定制简历
python -m resumeforge audit run                     # 执行审计
python -m resumeforge report export                 # 导出审计报告
python -m resumeforge status                        # 查看当前流程状态与断点
```

CLI 不需要复杂交互体验。需要补充经历的场景由 Skill 发起对话，再通过 CLI 或 Python API 调用引擎保存结果。

### F11.3 Skill 职责边界

Skill 负责：接收简历与 JD；判断当前任务阶段；引导事实提取；识别事实缺口；主动向用户追问；将用户回答提交引擎；展示待确认事实；调用简历生成；调用审计；展示风险与修复建议。

Skill **不负责**：自行维护事实数据库；自行实现事实版本管理；自行实现审计规则；自行判断风险是否可放行；绕过引擎直接读写 SQLite 或 JSON 文件。

### F11.4 Skill 与引擎的调用方式

统一使用结构化 JSON 输入输出：

```text
Skill --> CLI / Python Interface --> Core Engine --> SQLite --> Structured JSON Result --> Skill 展示
```

若 Agent 平台不支持直接调用本地 Python 或存在执行权限限制，应通过该平台实际支持的工具调用机制实现薄适配，**不要假设所有 Skill 环境都能直接执行本地命令**。

### F11.5 验收标准

1. CLI 可独立执行核心操作，无需 Skill 参与；
2. Skill 能通过引擎完成多轮追问、事实确认、简历生成、审计与展示；
3. Skill 不绕过引擎修改数据（架构审查）；
4. 业务逻辑不存在 CLI 与 Skill 双份实现。

---

# 6. 数据模型与持久化

## 6.1 对象关系

```text
ResumeSource --> Fact --> FactVersion --> Claim --> ResumeBullet --> ResumeVersion --> AuditResult
                                    |
                          JDRequirement / Question
                                    |
                    WorkflowRun / WorkflowStep / TraceRecord
```

关系基数：一个 Fact 可被多个 Claim 引用；一条 Claim 可引用多个 Fact 版本；一个 Bullet 可含多个 Claim；一个 ResumeVersion 绑定生成时使用的全部事实版本；一个 AuditResult 绑定唯一 ResumeVersion。**一个 Fact 版本变化时，必须能查出所有引用它的 Claim、Bullet 与 ResumeVersion。**

## 6.2 Pydantic 模型（P0）

```python
from pydantic import BaseModel, Field
from typing import Literal

FactStatus = Literal[
    "extracted", "pending", "confirmed", "batch_confirmed", "inferred", "rejected"
]
SourceType = Literal[
    "resume_source", "user_confirmation", "project_document",
    "system_log", "external_reference"
]
FactCategory = Literal[
    "work_experience", "project_experience", "technical_skill",
    "business_result", "metric", "responsibility", "problem_solving"
]
ResponsibilityLevel = Literal[
    "independent", "lead", "responsible", "participate", "assist"
]


class FactSource(BaseModel):
    type: SourceType
    source_id: str
    source_text: str                      # 原文片段，原样保留
    source_span: str | None = None        # 段落 / 句子 / 字符范围定位


class Confirmation(BaseModel):
    method: Literal["individual", "batch"] | None = None
    confirmed_at: str | None = None
    confirmed_content_version: int | None = None


class Fact(BaseModel):
    fact_id: str
    version: int = 1
    supersedes: int | None = None         # 被替代的旧版本号
    content: str
    category: FactCategory
    status: FactStatus
    source: FactSource
    evidence_refs: list[str] = Field(default_factory=list)   # 独立于确认状态
    confidence: float | None = None       # 仅参考，禁止用于准入判断（C5）
    confirmation: Confirmation = Field(default_factory=Confirmation)
    created_at: str
    updated_at: str


class FactRef(BaseModel):
    fact_id: str
    version: int                          # 必填（C3）


class Claim(BaseModel):
    claim_id: str
    bullet_id: str
    subject: str
    action: str
    object: str
    scope: str | None = None
    responsibility_level: ResponsibilityLevel | None = None
    conditions: list[str] = Field(default_factory=list)
    fact_refs: list[FactRef] = Field(min_length=1)
```

**示例数据必须合法**：一条刚从简历提取、尚未确认的事实，`status` 必须是 `"extracted"`，`confirmation.method` 与 `confirmed_at` 必须为 `null`。文档、注释、fixtures 中**禁止出现"source.type 是 resume_source 但 status 是 confirmed"的示例**（开发时示例极易被照抄，错误示例会直接摧毁状态机）。所有示例的时间戳与置信度必须由系统真实生成，或明确标注为占位值。

## 6.3 SQLite 建表

表清单：

```text
projects
resume_sources
jd_sources
facts
fact_versions
fact_evidence
claims
claim_fact_links
resume_versions
resume_bullets
audits
audit_findings
workflow_runs
workflow_steps
```

强制约束：

1. `facts` 与 `fact_versions` 分离；更新事实 = 插入新 version 行，**禁止 UPDATE content**；
2. `claim_fact_links` 含 `fact_id` + `fact_version` 两列，`UNIQUE(claim_id, fact_id, fact_version)`；
3. `resume_versions` 保存生成时使用的事实版本快照（JSON 列或关联表）；
4. `audits` 外键绑定 `resume_versions`；
5. 每次连接设置 `PRAGMA foreign_keys = ON`（SQLite 默认关闭）；
6. 唯一性约束覆盖 `(fact_id, version)`、`resume_version_id`、`run_id`；
7. 历史记录只新增不删除，删除用软删除标记（如 `is_archived`），不得破坏已有审计记录；
8. 使用 Python 内置 `sqlite3`，**不引入 ORM**；
9. SQL 只允许出现在 `storage/repositories/`，业务服务层禁止裸写 SQL。

## 6.4 存储分工

| 数据 | 存储方式 |
|---|---|
| Fact / FactVersion / Evidence 元数据 | SQLite |
| Claim / Claim-Fact 关系 | SQLite |
| ResumeVersion / ResumeBullet | SQLite |
| Audit / AuditFinding | SQLite |
| WorkflowRun / WorkflowStep | SQLite |
| 原始简历、JD 原文、导出简历 | 本地文件 |
| 审计报告数据 | JSON |
| 审计报告展示 | 静态 HTML |
| 人工可读事实库视图 | Markdown |
| 模型调用日志 | JSONL |

## 6.5 运行记录与恢复

每次运行记录：`run_id`、`step_id`、`status`（pending / running / succeeded / failed / paused / cancelled）、`retry_count`、`idempotency_key`、`checkpoint`、`error_type`、`created_at`、`updated_at`。

要求：
1. 每步成功后立即落盘状态（含追问进行到第几轮、各问题状态），长流程中断后可从断点恢复；
2. 有副作用的操作（事实确认、文件导出、数据库写入）必须幂等：重复执行不产生重复数据、不覆盖已确认内容；
3. 失败不得静默，必须使用统一错误码并保留可诊断上下文。

---

# 7. 技术架构与选型

## 7.1 架构分层

```text
                   用户
                    |
          +---------+---------+
          |                   |
      Skill 入口           CLI 入口
          |                   |
          +---------+---------+
                    |
                    v
            Python Core Engine
                    |
      +-------------+-------------+
      |             |             |
  Workflow      Domain         LLM Adapter
  Engine        Services           |
      |             |             |
      |      +------+------+      |
      |      |             |      |
      |   Fact Manager  Resume Generator
      |      |             |      |
      |   Claim Manager  Audit Engine
      |      |             |      |
      +------+-------------+------+
                    |
                    v
            Data Persistence
                    |
          +---------+---------+
          |                   |
       SQLite           Local Files
          |                   |
          +---------+---------+
                    |
                    v
          Structured Results (JSON)
                    |
            +-------+-------+
            |               |
        Markdown        HTML Report
```

核心分工：Skill 负责自然语言交互与追问；CLI 提供独立可测试入口；Core Engine 是唯一业务逻辑实现；Workflow Engine 管理流程与状态；LLM Adapter 统一模型调用；SQLite 管理结构化数据与版本关系；Local Files 管理原始材料与导出文件；HTML Report 展示结构化审计结果。**Core Engine 不依赖 Skill 或 CLI，可独立运行与测试。**

## 7.2 技术栈（已冻结）

| 模块 | 选型 | 优先级 |
|---|---|---|
| 开发语言 | Python 3.11+ | P0 |
| 数据模型 / 结构化输出 | Pydantic v2 + JSON Schema | P0 |
| 数据库 | SQLite（内置 sqlite3，不用 ORM） | P0 |
| 文件存储 | 本地文件系统 | P0 |
| 工作流编排 | 原生 Python 状态机 | P0 |
| 模型调用 | OpenAI 兼容接口 + 自建 LLM Adapter | P0 |
| 交互入口 | 最小 CLI + 薄 Skill | P0 |
| 质量审计 | Python 确定性规则 + LLM 语义审计（独立 Reviewer） | P0 |
| 运行追踪 | JSONL Trace | P0 |
| 自动化测试 | pytest | P0 |
| 报告展示 | Python 渲染静态 HTML | P1 |
| API 层 | FastAPI（仅只读，按需） | P1/P2 |
| 前端 | React + TS + Vite | P2（不建设） |
| MCP / LangGraph / Langfuse / Docker / 向量库 / PostgreSQL / Redis / K8s | 不引入 | P2 |

## 7.3 关键选型论证（需原样写入 README）

**为什么不用 LangGraph 做首版编排**
本流程是以确定性业务步骤为主的固定管道（15 步中仅 6 处需要 LLM：材料理解、JD 语义分析、缺口识别、追问生成、简历语言生成、语义审计），不是需要动态分支与自主决策的 Agent 场景。LangGraph 的核心价值（动态图、循环、human-in-the-loop 原语）在本项目中只用得到一小部分，引入成本高于收益，且会增加调试复杂度。领域逻辑（Fact / Claim / Audit）独立于编排层实现，未来若流程复杂度显著增加，可只替换编排层为 LangGraph 节点，无需重写领域服务。

**为什么不用 JSON 文件做主存储**
数据存在多重关联（Fact ↔ FactVersion ↔ Claim ↔ Bullet ↔ ResumeVersion ↔ AuditResult），核心操作是关联查询（"某事实版本变化后影响哪些 Claim 与简历版本"）。JSON 需手写遍历与一致性维护，恰是最易出 bug 处。SQLite 嵌入式、零服务、单文件可备份，外键与 JOIN 天然解决，不违反轻量原则。JSON 保留用于交换与报告数据，Markdown 保留用于人工可读视图。

**为什么不用 Dify / LangChain 承载主流程**
本项目的价值在确定性校验节点（覆盖审计、Claim 完备性回查、引用校验、风险阻断）。低代码编排会把这些逻辑藏进"代码节点"，框架抽象会包住最需要展示与调试的 Prompt 与校验细节，反而削弱项目的工程可解释性。

## 7.4 工作流引擎职责边界

状态机**只**负责：决定下一步执行哪个节点、检查前置条件、记录执行状态、控制异常与重试、等待用户输入、保存检查点。

业务逻辑全部实现为不依赖状态机的函数接口：

```python
def extract_facts(source) -> list[Fact]: ...
def audit_source_coverage(source, facts) -> CoverageReport: ...
def analyze_jd(jd) -> list[JDRequirement]: ...
def identify_fact_gaps(facts, requirements) -> list[Gap]: ...
def generate_questions(gaps, facts) -> list[Question]: ...
def generate_resume(facts, requirements) -> ResumeDraft: ...
def split_claims(draft) -> list[Claim]: ...
def audit_claims(claims, facts) -> AuditResult: ...
```

状态结构：

```python
class WorkflowState:
    project_id: str
    run_id: str
    current_step: str
    status: str
    input_refs: list
    output_refs: list
    retry_count: int
    error: dict | None
```

## 7.5 LLM Adapter

接口契约：

```python
class LLMAdapter:
    def generate(
        self,
        prompt: str,
        schema: type[BaseModel],
        model: str | None = None,
        temperature: float = 0.2,
        max_retries: int = 2,
        timeout: int = 60,
    ) -> BaseModel: ...
```

**业务代码禁止直接 import 任何模型供应商 SDK。**

能力清单：
1. OpenAI 兼容接口（`base_url` / `api_key` 配置化，首版只接一种）；
2. 模型名称与参数配置化，禁止硬编码；
3. Pydantic → JSON Schema 导出用于结构化输出；
4. JSON 解析、Pydantic 校验、领域规则校验三段分离；
5. 超时控制；有限次数重试（指数退避），重试上限可配置；
6. Token 使用量与调用耗时写入 JSONL Trace；
7. 统一错误分类（见 7.6）；
8. 模型切换能力（配置层切换，不改业务代码）；
9. **Prompt 版本化**：每个 Prompt 存 `app/llm/prompts/<name>.md`，带 `prompt_version`，写入 Trace，保证评测可复现；
10. **Schema 裁剪函数**（见 7.7）。

首版先接入一种主要接口，后续按实际兼容情况扩展适配器。**不要为多模型支持提前建设复杂模型路由系统。**

## 7.6 统一错误码

| 错误码 | 含义 | 处理策略 |
|---|---|---|
| `LLM_TIMEOUT` | 请求超时 | 有限重试 |
| `LLM_RATE_LIMIT` | 限流 | 退避重试 |
| `INVALID_JSON` | 返回无法解析 | 有限重试或格式修复 |
| `SCHEMA_ERROR` | 结构不符 Schema | 有限重试；仍失败则阻断，不进入下一步 |
| `MODEL_UNAVAILABLE` | 模型不可用 | 记录失败，必要时按配置切换 |
| `FACT_NOT_CONFIRMED` | 使用未确认事实 | 阻断生成 |
| `INVALID_FACT_VERSION` | 引用的事实版本不存在 | 阻断并定位引用 |
| `AUDIT_CRITICAL` | 审计发现严重风险 | 阻断导出 |
| `INTERNAL_ERROR` | 系统内部异常 | 记录可诊断信息 |

重试必须有次数上限。**禁止把失败的模型请求包装成成功结果**，禁止用空列表或默认值填充后继续流程。

## 7.7 结构化输出的 Schema 兼容性（已知坑，必须处理）

OpenAI 系 strict structured output 只接受 JSON Schema 的**子集**：通常要求 `additionalProperties: false`、所有字段列入 `required`、不支持部分关键字（某些 `format`、复杂 `anyOf`）。Pydantic v2 默认导出的 Schema 直接投递可能报错或被降级。

实现要求：在 `app/llm/schema_export.py` 提供 `to_strict_schema(model) -> dict` 裁剪/降级函数；**Phase 1 必须用实际配置的模型跑一次真实请求验证通过**，并把验证结果写入阶段报告。不接受"写好了但未实测"。

## 7.8 工程目录

```text
resumeforge/
├── app/
│   ├── core/            # config.py / errors.py / logging.py
│   ├── domain/          # facts/ claims/ resumes/ audits/  领域模型与规则
│   ├── services/        # resume_parser / jd_analyzer / fact_manager /
│   │                    # question_manager / resume_generator / export_service
│   ├── workflow/        # engine.py / state.py / nodes.py
│   ├── llm/             # adapter.py / schema_export.py / prompts/ / schemas/
│   ├── audit/           # source_coverage / claim_coverage / fact_audit /
│   │                    # interview_audit / reviewer
│   ├── storage/         # database.py / schema.sql / repositories/
│   ├── reporting/       # json_renderer.py / html_renderer.py
│   └── cli/             # commands.py
├── skills/resumeforge/SKILL.md
├── data/                # database/ sources/ exports/ reports/ traces/  全部 gitignore
├── tests/               # unit/ integration/ evaluation/ fixtures/
├── docs/                # architecture.md / data-model.md / audit-design.md
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```

目录按实施阶段逐步创建，不要求第一天建全。

## 7.9 隐私与安全

1. 简历、事实库、历史版本默认本地保存，不建设云端个人数据库；
2. API Key 放环境变量或平台安全配置，禁止提交到仓库；
3. 日志不记录完整简历内容与联系方式、身份证件等敏感字段，Trace 只存 hash 与摘要；
4. 使用云端模型时必须明确提示用户：相关材料可能被发送至模型服务商；
5. **本地存储不等于本地推理**，必须区分数据存储位置与模型推理位置；若标记为本地模式，解析、生成与审计都不得混用云端模型；
6. `.gitignore` 必须排除：数据库文件、真实简历、事实库、导出文件、报告、运行日志、密钥；
7. 对外展示必须使用脱敏数据（见 F10.4）；
8. 提供本地事实库备份、历史版本保留、用户手动删除个人数据的能力；项目代码与个人数据分离。

---

# 8. Trace / Audit / Evaluation（三者必须独立）

| 机制 | 回答的问题 | 载体 |
|---|---|---|
| Trace | 系统做了什么？ | JSONL |
| Audit | 生成结果是否符合业务规则？ | SQLite + JSON |
| Evaluation | 系统是否真的变好了？ | pytest + 固定测试集 + 人工标注 |

## 8.1 Trace

每行字段：`run_id`、`trace_id`、`step_id`、`task`、`model`、`prompt_version`、`input_hash`、`output_hash`、`token_usage`、`latency_ms`、`retry_count`、`status`、`error_type`、`created_at`。

## 8.2 Audit

字段：`audit_id`、`resume_version_id`、`audit_type`（source_coverage / claim_coverage / fact / interview_defensibility / export_validation）、`rule_version`、`risk_level`、`finding`、`evidence_refs`、`suggestion`、`reviewer`、`created_at`。

## 8.3 Evaluation

固定测试集，pytest 执行；语义能力部分必须有**人工标注基线**，否则不得报告指标。首版不需要 Langfuse，JSONL Trace 足以支撑初期调试。

核心指标（分类报告，遵守 C10）：

- 确定性指标（要求 100%）：事实引用有效率、未确认事实拦截率；
- 概率性指标（按实测样本数报告，禁止外推为整体准确率）：关键事实覆盖率、职责夸大检出率、严重风险漏检率、语义审计误报率。

**禁止仅用大模型给出的综合评分判断系统质量。**

---

# 9. 测试与验收标准

## 9.1 测试类型

| 类型 | 目标 |
|---|---|
| Unit Test | 事实状态、版本、引用、规则 |
| Integration Test | 解析、生成、审计的协作 |
| Evaluation Test | 模型语义能力（需人工标注基线） |
| Regression Test | 防止修改后已有能力退化 |

## 9.2 首版测试数据规模

| 类别 | 数量 |
|---|---|
| 真实个人简历（作者本人） | 1 |
| 差异较大的目标岗位 JD | 3 |
| 事实提取对抗样本 | 10 |
| Claim 拆解与覆盖对抗样本 | 10 |
| 职责夸大样本 | 5 |
| 数字 / 业务价值失真样本 | 5 |
| 未确认事实使用样本 | 5 |
| 完整端到端真实流程 | 1 |

这是首版起步规模，**不代表足以证明所有场景的准确率**，后续按真实使用问题持续增加。测试数据优先使用脱敏样本与人工构造样本。

## 9.3 对抗样本必须覆盖

数字遗漏；职责程度变化；参与与主导混淆；否定信息遗漏；**对象关系颠倒**；事实版本更新；未确认事实进入简历；无来源 Claim；**High 风险口头确认后错误放行**；**历史简历引用被新版本覆盖**。

## 9.4 分模块验收标准

| 模块 | 验收标准 |
|---|---|
| A 事实库 | 未确认事实不能进入正式简历；修改必产生新版本；修改后必须重新确认；历史版本可读取；来源与证据字段可区分；`rejected` 不可复活 |
| B Source Coverage | 数字与日期差异可确定性检测；限定词遗漏可被用例发现；原文可定位；语义结果附原因；不确定项被保留 |
| C Claim Coverage | 每条 Bullet 有对应 Claim；每条 Claim 引用有效事实版本；数字、职责程度、对象关系可审计；对象关系颠倒用例必须被识别；不依赖纯关键词匹配 |
| D Fact Audit | 无无效 Fact ID；不允许未确认事实；不允许引用不存在的版本；关键数字必须有来源；Critical 阻断 |
| E 可辩护性审计 | 能识别职责夸大与技术深度不足；能给出具体面试追问；不自动编造答案；不输出总分 |
| F 端到端 | 用真实简历 + 真实 FDE 岗 JD 完成全流程，产出定制简历、事实引用清单、审计报告、未解决问题清单 |

## 9.5 核心验收指标表

| 指标 | 标准 |
|---|---|
| 引用有效性（确定性） | 100% |
| Claim 来源可追溯性（确定性） | 100% |
| 未确认事实拦截率（确定性） | 100% |
| 原文关键数字覆盖 | 测试样本中无遗漏 |
| 重要限定词覆盖 | 通过对抗测试与人工抽查 |
| Critical 风险处理 | 不允许未处理进入最终简历 |
| High 风险处理 | 必须修正或走 C8 流程确认 |
| 自动修复轮次 | 最多 2 轮 |
| 端到端流程 | 至少完成 1 次真实案例 |
| 数据隐私 | 个人数据不进入公开仓库 |

此处的 100% 仅适用于可由程序确定性验证的引用与结构要求，**不代表简历客观真实性达到 100%**。

---

# 10. 分阶段实施计划

## Phase 1 · 核心引擎 + 最小交互入口（首要交付）

**目标**：建立事实提取、确认与来源追溯的最小闭环，当周即可开始真实 dogfooding。

实现内容：
1. Python 项目初始化（pyproject.toml、.env.example、.gitignore）；
2. Pydantic 数据模型（Fact / FactVersion / Claim / JDRequirement / AuditResult / WorkflowRun）；
3. SQLite schema.sql + 建库 + repositories 层（含外键与唯一约束）；
4. 简历解析（MD / TXT）+ JD 基础解析；
5. 事实提取（LLM + Schema 校验 + 领域规则校验）；
6. Source Coverage Audit 的 Python 确定性锚点层；
7. 事实状态管理 + 版本管理 + 分级确认（含批量确认）；
8. LLM Adapter（含 `to_strict_schema` 并用真实模型实测通过）；
9. JSONL Trace；
10. 工作流状态机骨架 + 运行记录 + 断点恢复 + 幂等；
11. 最小 CLI（F11.2 命令集）；
12. 薄 Skill（`skills/resumeforge/SKILL.md`）；
13. pytest 基础集：`test_fact_status.py`、`test_fact_version.py`、`test_source_coverage.py` + 10 个提取对抗 fixtures。

**验收标准**：
- 能导入一份真实简历（MD/TXT）并提取结构化事实；
- 每条事实可定位回原始来源（source_span）；
- Source Coverage Audit 能发现关键数字、日期、职责限定词遗漏；
- 支持批量确认与单条确认；
- 事实修改产生新版本，历史版本不被覆盖，修改后需重新确认；
- 未确认事实不能进入正式简历（确定性拦截生效）；
- CLI 可独立执行核心操作；
- Skill 能通过引擎进行多轮追问与事实确认，且不绕过引擎改数据；
- JSONL Trace 记录到模型、prompt_version、token、耗时；
- `to_strict_schema` 已用真实模型验证通过并记录结果；
- pytest 基础集全部真实执行通过。

**开发顺序建议**：先建 Schema 与 SQLite → 再实现解析与提取 → 再实现 Source Coverage 的 Python 层 → 最后接 LLM 语义层。**每个 LLM 调用点上线前，其对应的确定性校验必须先就位。**

## Phase 2 · 简历生成与完整审计闭环

**目标**：完成可真实用于求职的核心产品流程。

实现内容：JD 语义分析；缺口识别；针对性主动追问；基于 confirmed 事实生成简历；Claim 原子化拆解；Claim Coverage Audit（Python 完备性回查 + 对象关系粗筛 + LLM 语义层）；Fact Audit（确定性 + 语义）；Interview Defensibility Audit；独立 Reviewer 会话；有限轮次修复与重新审计；Markdown / JSON 导出；简历版本与事实版本绑定。

**验收标准**：
- 未确认事实不能进入正式简历；
- 每条重要 Claim 有 Fact 与版本引用，引用有效性 100%；
- 能识别明显职责夸大、数字失真、对象关系颠倒；
- Critical 风险阻断导出，High 风险不可无提示放行；
- Reviewer 输出独立结构化审计结果，输入不含生成模型自我解释；
- 自动修复不超过 2 轮，修复后重新执行审计；
- 预算或轮次耗尽不会把风险置为 PASS；
- 历史简历可追溯到生成时的事实版本；
- 用户能通过 Skill 完成一个完整岗位定制流程；
- 10 个 Claim 对抗样本 + 5 个职责夸大 + 5 个数字失真 + 5 个未确认事实用例执行完毕并记录检出与误报。

## Phase 3 · 静态审计报告与项目展示

**目标**：让核心工程能力可被直观验证。

实现内容：统一 AuditResult 定义；JSON 审计结果导出；Python HTML Renderer（单文件、内嵌数据、无 CDN）；Claim-Fact-Evidence 关系展示；风险等级与修复建议展示；审计规则版本与执行记录展示；脱敏演示数据集；README 与架构文档（含 7.3 的选型论证）。

**验收标准**：
- 审计结果可独立查看，报告不依赖后端运行；
- 修改展示模板不触发模型调用；
- JSON 数据可被自动化测试；
- 公开示例使用脱敏数据，不含真实简历与客户信息；
- README 包含：为什么不用 LangGraph、为什么不用 JSON 做主存储、为什么确定性校验不交给 LLM、同模型 Reviewer 的局限说明。

## Phase 4 · Web 工作台（按需，触发条件制）

**触发条件**（满足任一才评估，不以岗位数量为硬门槛）：事实库编辑与确认已成为明显效率瓶颈；需要频繁在 Claim、Fact、Evidence 之间跳转；多岗位多版本管理变得困难；对话式交互无法满足审计修复需求。

实现内容：FastAPI（首版建议先只做只读端点）；React + TS + Vite；事实库管理；简历版本管理；Claim 与 Evidence 映射视图；审计中心；历史记录与任务状态。前端只调用 API，不复制核心业务逻辑，不直接操作 SQLite 文件。

## Phase 5 · 工程增强与生态接入（按需）

MCP 工具接口（`analyze_jd` / `extract_resume_facts` / `query_facts` / `confirm_fact` / `generate_resume` / `audit_resume` / `export_resume`，只负责协议不重复实现业务）；更完善的任务恢复与幂等；增量审计；DOCX / PDF 导出；多模型评测；LangGraph 与 Langfuse 评估；权限与数据安全增强。

---

# 11. 附录

## 11.1 明确不引入的技术及原因

| 技术 | 原因 |
|---|---|
| Docker | 本地单机使用无必要，增加容器维护成本 |
| PostgreSQL | 无多用户与远程数据库需求 |
| Redis | 无高并发任务队列需求 |
| 向量数据库 | 个人事实库规模小，结构化查询足够 |
| LangGraph | 原生 Python 状态机可满足首版流程（论证见 7.3） |
| Langfuse | JSONL Trace 已满足初期调试需求 |
| Multi-Agent 框架 | 增加状态管理、调试与调用成本 |
| React | 首版交互由 Skill 与 CLI 承担 |
| 完整 FastAPI 读写服务 | 当前无独立服务端必要，避免建设无使用者的接口 |
| Kubernetes | 与项目规模和部署目标不匹配 |
| ORM（SQLAlchemy 等） | 数据模型简单，内置 sqlite3 + repositories 足够，减少抽象层 |

这些不是永久禁用，而是当前引入收益不足以抵消复杂度。

## 11.2 已知实现坑（务必提前处理）

1. **SQLite 外键默认关闭**：每个连接都要 `PRAGMA foreign_keys = ON`，否则约束不生效。
2. **strict structured output 的 Schema 子集限制**：见 7.7，必须实测。
3. **SQLite 并发写入**：单进程内串行写入即可；开启 `journal_mode=WAL` 可改善读写并发。
4. **中文限定词匹配**：限定词表需覆盖中文语境（独立、主导、参与、协助、精通、熟悉、了解、未、没有、不），正则需注意全角/半角数字与单位（如 `20+`、`80余个`、`40%`）。
5. **正则锚点回查的假阳性**：数字锚点比对需先做文本归一化（全角转半角、"二十"与"20"、日期区间格式），否则会大量误报。
6. **Skill 环境执行权限**：不要假设所有 Skill 环境都能直接执行本地命令，需按平台实际支持的工具调用机制做薄适配。
7. **LLM 输出"看起来对"**：Schema 校验通过 ≠ 内容无幻觉；返回非空 ≠ 事实成立。空数组、默认值填充都可能掩盖失败，必须做领域规则二次校验。

## 11.3 术语表

| 术语 | 含义 |
|---|---|
| Fact | 一条个人经历事实，带状态、来源与版本 |
| FactVersion | 事实的不可变版本记录，内容变更即新增版本 |
| Claim | 简历 Bullet 拆解出的原子陈述，必须挂接事实版本 |
| Bullet | 简历中的一条具体描述 |
| ResumeVersion | 一次生成的简历版本，绑定当时使用的全部事实版本 |
| Source Coverage Audit | 原文 → 事实提取的覆盖审计 |
| Claim Coverage Audit | Bullet → Claim 拆解的覆盖审计 |
| Fact Audit | Claim → Fact 引用与事实一致性审计 |
| Interview Defensibility Audit | 面试可辩护性审计 |
| Reviewer | 独立于生成过程的审计角色（独立会话与 Prompt） |
| Trace / Audit / Evaluation | 系统运行追踪 / 业务质量审计 / 效果评估，三者独立 |
| Dogfooding | 作者本人真实使用本产品完成自己的求职投递 |

## 11.4 交付纪律

1. 按 Phase 顺序交付，每完成一个 Phase 停下报告，不一次性写完所有模块。
2. 不自行扩大范围，未列出的功能不加。
3. 不用占位实现冒充完成：`TODO` / `pass` / `NotImplementedError` / 硬编码假数据的桩函数必须在报告中标注为未完成。
4. 不编造测试结果：只报告真实执行过的命令与真实输出；测试失败如实报告，**禁止为让测试变绿而修改断言、放宽阈值或跳过用例**。
5. 不修改验收标准来适配实现：做不到就说明原因并提出方案，等待人工决定。
6. 规格存在歧义时列出来提问，不自行猜测填补。
7. 每个 Phase 结束输出报告：已实现模块清单、真实执行的测试命令与输出摘要、未完成项、遇到的歧义、下一步建议。
8. 代码注释与 docstring 用中文，标识符用英文；不写 emoji；注释解释"为什么"而非复述"做了什么"。
9. **C1–C12 约束优先于任何实现便利性考虑。**

---

**最终开发优先级**：事实可信 > 追问有效 > 证据可追溯 > 审计可靠 > 工程可恢复 > 展示体验。

**产品底线**：简历可以优化表达，但不能改变事实；可以突出优势，但不能夸大能力；可以提高岗位相关性，但不能牺牲真实性。

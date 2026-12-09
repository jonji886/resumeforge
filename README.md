# ResumeForge

基于个人事实库的岗位定制简历引擎，附一个 Agent Skill 入口。Python 3.11+，SQLite + 本地文件，无服务端、无前端。

版本 0.1.0，未发布到任何公开 Skill Hub。

## 它实际做什么

主流程只有三步，每步都由 Python 代码执行、都有可查输出：

1. **提取事实并机检**（`analyze-resume`）：简历原文切段 → 模型提取事实 → 引擎用确定性锚点检查每条事实是否偏离原文。通过即准入（`auto_admitted`），不通过留 `pending`，不进简历。
2. **按 JD 生成**（`resume generate`）：只用已准入事实生成，模型只输出 Bullet 文本与 `fact_id` 引用；Claim 拆解与版本绑定由引擎确定性完成（`app/core/claim_derive.py`）。每轮生成后跑三道确定性审计（Claim Coverage、Fact Audit、R01–R11 规则），有 critical/high 就打回重生成，最多 2 轮修复。
3. **确认后导出**（`report export`）：不信任生成时的结果，全量重跑审计，再要求一条显式审批声明。审计不过或没确认都抛错、退出码 4、不落盘。

它不做的事：

- 不做 HR 偏好校准。`judge` 是离线启发式打分，不是真实 HR 评价，也不阻断导出。
- 不保证语义层面的诚实。确定性审计只能证明"数字/职责/引用没偏离原文"，不能证明内容客观为真。
- 不做 OCR，不产出 DOCX/PDF，不生成 HTML 报告（`report html` 命令已移除——曾是固定返回 `not_implemented` 的陷阱入口）。

## 核心能力与真实执行链

| 能力 | 实现 | 触发方式 | 默认执行 | 能否阻断 |
|---|---|---|---|---|
| Source Coverage Audit（原文→事实锚点覆盖） | `app/audit/source_coverage.py` | `analyze-resume` | 是 | 能：未通过返回退出码 3 |
| Extract Gate（确定性机检，自动准入唯一依据） | `app/audit/extract_gate.py` | `analyze-resume` | 是 | 能：未过即 `pending`，不进简历 |
| Claim Coverage Audit（拆解结构核对；B 组后对推导产物构造性自洽，防失真职责移到 Claim↔Fact） | `app/audit/claim_coverage.py` | `resume generate` 每轮、`audit run`、`report export` | 是 | 能：critical/high 计入 blocking |
| Fact Audit（Claim→Fact 引用与数字来源） | `app/audit/fact_audit.py` | 同上 | 是 | 能：同上 |
| Rule Auditor R01–R11（幻觉项目、时间冲突、重复段落等） | `app/audit/v4_rules.py` + `app/audit/v4_adapter.py` | 同上 | **是** | 能：CRITICAL/HIGH 计入 blocking |
| Export Gate（引用/准入/质量决策/锁定字段） | `app/services/exporter.py:run_export_checks` | `audit run`、`report export` | 是 | 能：抛 `AuditCriticalError`，退出码 4 |
| 人工审批声明（引擎强制） | `app/services/exporter.py` + `app/evaluation/human_review.py` | `report export --approve` | **是** | 能：缺声明退出码 4，无参数可绕过 |
| Claim Verifier（白名单上下文逐条核验） | `app/audit/claim_verifier.py` + `verifier_llm.py` | `--verify` 参数 | 否（需裁判模型） | 能：CONTRADICTED / UNSUPPORTED 阻断；执行失败（`ERROR`）也阻断 |
| Semantic Audit（Reviewer 语义审计） | `app/audit/semantic.py` | `--semantic` 参数 | 否（需裁判模型） | **不能**：结果只追加到输出，不改 `audit_status` 与退出码 |
| HR Judge（6 维打分 + ATS 提取） | `app/evaluation/hr_judge.py` | `report export` 自动算 + `judge` 命令 | 是（只作参考） | **不能**：`judge_blocking=False`，未校准评分不否决导出 |
| Benchmark / 盲评 / 反馈 / Badcase 门禁 | `app/evaluation/`、`app/feedback/`、`app/improvement/` | 对应 V4 命令，手动 | 否 | 否 |

### 仍未接入主流程的部分

- `app/evaluation/repair_loop.py`：通用修复循环框架，生成侧已有等价的 2 轮循环，未重复接线（避免双循环）。`gates.py` 的 `decide_quality` 已由导出调用。
- `app/mapping/`、`app/generation/`：有实现与测试，CLI 无对应命令。（`app/interview/` 已接 CLI：`interview build|next|answer|progress`，会话落盘 `~/.resumeforge/interviews/`。）
- `hr_judge.py` 的模型分支（`model_callable`）：`judge` 命令与导出侧都不传该参数，因此**恒为离线确定性打分**，不调用任何模型。

准确的说法是：**每份简历都过 Claim Coverage、Fact Audit、R01–R11 三道确定性审计（生成每轮 + 导出重跑），导出另加质量决策与人工审批声明两道门。语义审计、Claim 核验、HR Judge 都是模型侧能力，其中只有 Claim 核验可阻断且需显式开启。**

### 审计状态怎么读（别把"没跑"当"通过"）

`generate` / `audit run` / `report export` 的输出都带 `audit_summary`：

| 字段 | 取值 | 含义 |
|---|---|---|
| `claim_coverage` / `fact_audit` / `rules_v4` | `PASS` / `FAIL` | 确定性审计，每次全量重跑，FAIL 阻断 |
| `claim_verification.status` | `NOT_RUN` | 没加 `--verify`，**不是通过** |
| | `SKIPPED` | 按明确规则跳过（带 `reason`） |
| | `ERROR` | 要求跑了但失败（裁判模型未配置/端点异常），**阻断导出** |
| | `PASS` / `FAIL` | 逐条核验结论，FAIL 阻断 |
| `human_approval` | `PENDING` / `PASS` | 导出必须显式确认；审批绑定简历内容指纹，内容一变旧审批失效 |

HR Judge 的 `hr_review.mode` 同样是显式值：`HEURISTIC`（默认，Python 规则算分，不调模型）/
`LLM_JUDGE`（注入了模型评审函数）/ `ERROR`（执行异常，无评分）。

## 工作原理

```
resume.md ──analyze-resume──> facts（auto_admitted / pending）
                                   │
jd.md ────analyze-jd────> requirements
                                   │
                            gaps（缺口问答）
                                   │
              resume generate（LLM 生成 → 引擎绑版本 → 三审 → ≤2 轮修复）
                                   │
                  RV_xxxx_0（audit_status: deterministic_passed | blocked）
                                   │
              report export（全量重审 → 人工签确认 → 通过才写 .md / .diff / .json）
```

## 快速开始

依赖在 `requirements.txt`：`pydantic`、`pydantic-settings`、`httpx`、`pytest`。DOCX/PDF 输入需额外装 `requirements-optional.txt`（`pypdf`、`python-docx`）。

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# 可选：需要读 DOCX/PDF 时
.venv/bin/pip install -r requirements-optional.txt
```

在项目根目录直接用模块入口，不需要设 `PYTHONPATH`：

```bash
.venv/bin/python -m resumeforge status
```

> `pyproject.toml` 的 console script `resumeforge` 已指向 `resumeforge.__main__:main`，与 `python -m resumeforge` 行为一致，V3/V4 命令都能调到。仍需先 `pip install -e .` 才会有这个脚本；不装就用 `python -m`。

数据目录默认是 `~/.resumeforge/data`，不需要配。

### 不配置模型也能跑的命令

`status`、`doctor`、`sources`、`facts list|show|confirm|update|reject|history|affected`、`gaps`、`interview build|next|answer|progress`、`judge`、`benchmark-add`、`benchmark-metrics`、`blind-prepare`、`blind-review`、`feedback-export-preview`、`feedback-export-confirm`、`badcase-gate`。

`audit run` 与 `report export` 的确定性审计不调模型（加 `--semantic` 或 `--verify` 才需要裁判模型），但需要已存在的 `resume_version_id`；而生成简历必须调主模型，所以纯离线只能跑到"事实库"这一步，出不了简历版本。

### 完整流程（需要主模型）

```bash
cd /path/to/resumeforge

# 正常路径（A 组提速后 5–7 回合，见下方说明）：
.venv/bin/python -m resumeforge pipeline --resume resume.md --jd jd.md   # 导入+缺口+会话一键
.venv/bin/python -m resumeforge interview questions --session IVS_XXXX   # 取本轮全部问题（渲染问题卡）
.venv/bin/python -m resumeforge interview answer-batch --session IVS_XXXX \
    --json '[{"question_id":"Q_GAP_REQ_004","answer":"用户原文"},{"question_id":"Q_GAP_REQ_005","answer":null}]'
.venv/bin/python -m resumeforge resume generate --jd JD_XXXXXXXX
# 先看核对包（不带 --approve 必然失败，退出码 4，输出 review_package）
.venv/bin/python -m resumeforge report export RV_RUNXXXX_0
# 用户核对 diff 后，带上确认语句再导一次
.venv/bin/python -m resumeforge report export RV_RUNXXXX_0 --approve "用户确认：已核对 diff"

# 单步入口仍全部保留（调试/修复回路用）：status、analyze-resume、analyze-jd、gaps、
# interview build|next|answer|progress、audit run（facts update 后重审场景）。
# 注意：正常路径不需要 audit run——report export 内含全量确定性重审（C9）。
```

导出通过后落三个文件到 `<data_dir>/exports/`：`.md`（ATS 友好单栏）、`.diff`（与原始简历的行级对比）、`.json`（完整 Claim-Evidence 映射 + 审计与审批记录）。

## 命令参考

V3 引擎命令：

| 命令 | 参数 | 说明 |
|---|---|---|
| `status` | `[--project NAME]` | 事实状态统计、材料清单、最近简历版本、`blockers` |
| `doctor` | `[--check-model]` | 环境体检：Python/依赖/配置/数据目录/数据库/端点/Reviewer/导出目录/可选解析依赖；默认不联网、不显示 Key，有 `FAIL` 时退出码 1 |
| `sources` | `[--project NAME]` | 已导入简历与 JD 清单（含 `created_at`） |
| `analyze-resume` | `[path] [--text] [--source-id]` | 路径与 `--text` 二选一；同内容重跑返回 `unchanged`，不重复入库 |
| `analyze-jd` | `[path] [--text] [--jd-id]` | 同上，按内容哈希幂等 |
| `facts list` | `[--status S]` | S 可取 `extracted/pending/confirmed/batch_confirmed/auto_admitted/inferred/rejected` |
| `facts show` | `<fact_id> [--version N]` | 查看单条事实的某个版本 |
| `facts confirm` | `<fact_id>` 或 `--batch` | 人工确认，覆盖机检结论 |
| `facts update` | `<fact_id> --content "..." [--note "..."]` | 产生新版本并立即重跑机检 |
| `facts reject` | `<fact_id>` | 永久作废 |
| `facts history` | `<fact_id>` | 全部版本链 |
| `facts affected` | `<fact_id>` | 反查引用它的 Claim 与简历版本 |
| `gaps` | `--jd <jd_id>` | 缺口识别，结果对应 JD requirement |
| `interview build` | `--jd <jd_id> [--session IVS_xxx]` | 按当前缺口生成追问会话（问题含轮次/优先级/示例），落盘返回 session_id |
| `interview questions` | `--session <ivs_id>` | 一次取回本轮全部待答问题（每题含确定性快捷选项 `options`，渲染为 chips + 自定义输入；轮次上限由引擎强制，A2/C 组） |
| `interview answer-batch` | `--session <ivs_id> --json '[{"question_id":...,"answer":"原文或null"}]'` | 批量分类记录；answered 项确定性入事实库（source_type=user_confirmation，机检口径同导入） |
| `interview next` | `--session <ivs_id>` | 取当前应问一题 + progress（逐题模式） |
| `interview answer` | `--session <ivs_id> --question <qid> [--text "用户原文"]` | 确定性分类 answered/denied/unknown/skipped/needs_clarification；不传 `--text` = skipped |
| `interview progress` | `--session <ivs_id>` | 会话进度与逐题状态 |
| `resume generate` | `--jd <jd_id> [--semantic] [--run-id ID]` | 生成并三审，最多 2 轮修复 |
| `audit run` | `<resume_version_id> [--semantic] [--verify]` | 对已有版本重跑审计，结果落库（正常路径不需要——export 内含全量重审；facts update 后重审用） |
| `report export` | `<resume_version_id> --approve "用户确认：…" [--verify]` | 审计 + 审批双门禁，缺一即退出码 4 |
| `pipeline` | `--resume <路径\|--resume-inline> --jd <路径\|--jd-inline> [--resume-id ID] [--jd-id ID]` | 一键：两导入 + gaps + interview build；哈希命中未确认时返回 `needs_confirmation` 一次问清（A1） |
| `llm-check` | `[--role main\|reviewer\|all]` | 探测模型端点连通性 |

V4 命令（评测与反馈，全部手动触发）：

| 命令 | 参数 |
|---|---|
| `judge` | `--jd <file> --resume <file>`（离线确定性打分） |
| `benchmark-add` | `--case <json>` |
| `benchmark-metrics` | `--results <json>` |
| `blind-prepare` | `--pair-id ID --rf <file> --other <file> [--seed N]` |
| `blind-review` | `--pair-id ID --winner X\|Y\|TIE --reason "..."` |
| `feedback-export-preview` | — |
| `feedback-export-confirm` | `--statement "..."` |
| `badcase-gate` | `--badcase <json>` |

退出码：`0` 成功；`1` 错误（读 JSON 的 `code`）；`2` 未实现；`3` 审计阻断（`analyze-resume` 覆盖未过、`resume generate` 有 blocking、`audit run` 门禁失败）；`4` 导出门禁失败（含缺少人工审批声明）。

## 配置

配置来自环境变量，`env_prefix` 为 `RESUMEFORGE_`，同时读取**项目根目录**的 `.env`（路径锚定到仓库，不随 cwd 漂移）。

### 模型

| 项 | 环境变量 | 默认值 | 是否必需 |
|---|---|---|---|
| 主模型地址 | `RESUMEFORGE_LLM_BASE_URL` | `https://api.openai.com/v1` | `analyze-resume`、`resume generate` 必需 |
| 主模型 Key | `RESUMEFORGE_LLM_API_KEY` | 空 | 同上 |
| 主模型名 | `RESUMEFORGE_LLM_MODEL` | `gpt-4o-mini` | 同上 |
| 超时 / 重试 / 温度 | `RESUMEFORGE_LLM_TIMEOUT` / `_MAX_RETRIES` / `_TEMPERATURE` | `60` / `2` / `0.2` | 否 |
| 关闭思考模式 | `RESUMEFORGE_LLM_DISABLE_THINKING` | `true` | 否（端点不支持该参数报 400 时置 `false`） |
| 结构化输出协议 | `RESUMEFORGE_LLM_RESPONSE_FORMAT` | `json_schema` | 否（DeepSeek 官方 API 必须改 `json_object`） |
| 裁判模型三项 | `RESUMEFORGE_REVIEWER_LLM_BASE_URL` / `_API_KEY` / `_MODEL` | 空 | 可选，`--semantic` 与 `--verify` 用，三项须同时配置 |
| 裁判模型超时 | `RESUMEFORGE_REVIEWER_LLM_TIMEOUT` | 空 | 否 |
| 单次命令调用预算 | `RESUMEFORGE_MAX_LLM_CALLS` | `24`（0 = 不限） | 否 |
| 只连本机模型 | `RESUMEFORGE_LOCAL_ONLY` | `false` | 否 |

要点：

- **主模型是核心工作流必需项。** 没有它 `analyze-resume` 与 `resume generate` 都跑不了，不存在"降级为纯规则"的路径。
- **Reviewer 是独立配置，不与主模型共用。** 三项缺任一项时 `--semantic` / `--verify` 直接抛错，不会静默复用主模型自审。没配 Reviewer 只影响这两个可选审计，确定性审计照常执行。
- **HR Judge 不需要模型配置。** 导出时自动算一次参考分，`judge` 命令也能单独跑，都走 `deterministic_judge` 离线打分。`model_note` 会写明"离线确定性兜底评审，不是 LLM HR 评审"。
- 模型名与地址没有硬编码在业务代码里，全部走 Settings。配置对不对先跑 `llm-check`，它会打印实际生效的 `base_url` 与 `model`。

### 数据目录

| 项 | 环境变量 | 默认值 |
|---|---|---|
| 数据目录 | `RESUMEFORGE_DATA_DIR` | 空 → `~/.resumeforge/data` |
| SQLite 路径 | `RESUMEFORGE_DB_PATH` | 空 → `<data_dir>/database/resumeforge.db` |
| 用户根目录 | `RESUMEFORGE_HOME` | `~/.resumeforge/` |

默认值落在用户 home，不在 Skill 目录——Skill 目录会被整包分发、被手工复制，数据放里面等于默认泄露。

显式给的**相对**路径仍会被钉到项目根（旧口径，为了杜绝"在别的目录跑 CLI 静默建空库"），但那会把个人数据放回仓库，不建议再用；要自定义位置请给绝对路径。

从旧版本升级时，如果 `<仓库>/data/database/resumeforge.db` 还在而新目录是空的，CLI 会在 stderr 提示一次。系统不会自动搬你的个人数据。

### 示例

```bash
cp .env.example .env
# 编辑 .env：
# RESUMEFORGE_DATA_DIR=/Users/you/.resumeforge-data
# RESUMEFORGE_LLM_BASE_URL=https://api.openai.com/v1
# RESUMEFORGE_LLM_API_KEY=sk-...
# RESUMEFORGE_LLM_MODEL=gpt-4o-mini
# 用 DeepSeek 官方 API 时追加：
# RESUMEFORGE_LLM_RESPONSE_FORMAT=json_object
```

`.env` 与 `*.key` 已在 `.gitignore` 中。不要提交，也不要把真实 Key 贴进任何文档。

## 隐私与数据安全

三件事分开说，不要混为一谈。

### A. 本地数据存储

**默认落在用户 home，不在 Skill 目录。** `Settings.data_dir` 默认 `~/.resumeforge/data`（随 `RESUMEFORGE_HOME` 变），实测解析为 `/Users/<you>/.resumeforge/data`。

| 内容 | 路径（`<data_dir>` 默认 `~/.resumeforge/data`） |
|---|---|
| SQLite 库（简历原文、事实与版本、JD、Claim、简历版本、审计记录） | `<data_dir>/database/resumeforge.db` |
| 分段提取缓存（含原文锚点片段） | `<data_dir>/extraction_cache/<hash>.json` |
| 模型调用轨迹（run/step/模型/输入输出哈希/token 用量，不含原文） | `<data_dir>/traces/llm_trace.jsonl` |
| 导出产物 | `<data_dir>/exports/*.md` / `*.diff` / `*.json` |
| 人工审批记录 | `~/.resumeforge/outputs/<resume_version_id>.approval.json` |

`ensure_dirs()` 还会建 `<data_dir>/sources`、`<data_dir>/reports`，主流程当前不写入这两个目录。

### B. 模型推理与数据传输

推理走 HTTP：`POST {RESUMEFORGE_LLM_BASE_URL}/chat/completions`，OpenAI 兼容协议，`Authorization: Bearer <key>`。**只要用云端模型，材料就离开了本机。**

| 阶段 | 发送给模型的内容 |
|---|---|
| `analyze-resume` | 简历分段原文 |
| `resume generate` | 已准入事实（含来源锚点片段）、JD 要求、锁定字段（姓名行与联系方式行） |
| `--semantic` | 生成后的简历、事实与版本、JD、原始材料 |
| `--verify` | 原始简历、被引用的已准入事实、Claim 与事实引用、生成后的简历 |

服务商是否留存、是否用于训练，由其政策决定，ResumeForge 不控制也不做过滤。敏感材料请用自建或本机模型。

`RESUMEFORGE_LOCAL_ONLY=true` 校验目标 `base_url` 的 hostname 必须是 `localhost` / `127.0.0.1` / `::1` / `0.0.0.0`，违反时抛 `LOCAL_ONLY_VIOLATION` 并在**发请求前**中止。两点必须说清：

- **局域网不算本机**：`192.168.x` / `10.x` / `172.16–31.x` 指向另一台机器，仍属于"材料发出本机以外"，会被拒绝；要用局域网自建推理就显式设 `false`。
- **这是防误配护栏，不是网络隔离**：指向本机反向代理、再由代理转发到云端，这道检查拦不住。

API Key 只从环境变量或 `.env` 读取，代码里没有硬编码；`.gitignore` 排除 `.env` 与 `*.key`。`llm-check` 与 `doctor` 只报告"是否配置 + 长度"，不打印任何片段。

### D. Agent 平台推理（本 Skill 管不到）

ResumeForge 通常跑在 Agent 平台（WorkBuddy / Codex 等）里：

- `RESUMEFORGE_LOCAL_ONLY` 只能约束 **ResumeForge 自己**发出的模型请求。
- 它约束不了平台自身的对话模型——用户把简历贴进对话，那段内容由平台模型按平台策略处理。
- 用户在别处配置的第三方服务（网盘、笔记、连接器）同理，不在本项目控制范围。

所以准确的产品描述是：**Local-first storage, optional cloud inference with explicit user configuration**，不宣称 "no data upload"，也不宣称 "fully offline"。

### C. Skill 发布与个人数据隔离

打包走 `scripts/build_release.py`，**白名单复制**，不是全量拷贝：

- 目录：`app/`、`resumeforge/`、`references/`、`schemas/`、`examples/`、`docs/`
- 文件：`SKILL.md`、`README.md`、`CHANGELOG.md`、`requirements.txt`、`requirements-optional.txt`、`pyproject.toml`、`scripts/export_schemas.py`、`scripts/run_tests.sh`
- 排除：内部实施报告（`docs/IMPLEMENTATION_REPORT_*.md`，含本机绝对路径）
- 排除：`__pycache__`、`.pytest_cache`、`.venv`、`data`、`.tmp`、`*.pyc`、`*.key`、`.env`

打包后立即跑 `app/release/security_audit.py` 扫描密钥、手机号、邮箱、私有 benchmark 标记、危险执行调用，出现 HIGH 直接退出码 1。

发布前必须实际跑一次 `build_release.py` 并核对 `dist/security_audit.json`，不要只读本文件或 `.gitignore` 就下结论。`dist/*.zip` 是构建产物，已加入 `.gitignore` 且不入库，每次打包重新生成。

白名单只认 `data` 这个目录名：如果你把 `RESUMEFORGE_DATA_DIR` 指到会被打包的位置（比如 `app/` 下），这层检查不会替你发现。默认值现在落在 `~/.resumeforge/data`，不会进包。

## 审计与质量保证

三道确定性审计 + 两道门（质量决策、人工审批）+ 一层可选概率审计。

**确定性（无模型，可复现）**

- **Source Coverage**：原文 → 事实提取的锚点覆盖，`analyze-resume` 时执行，未过返回退出码 3。
- **Extract Gate**：四条硬规则——数量/日期锚点可回查原文、职责等级不得提升、熟练度不得提升、排他性断言需有原文依据。只拦"夸大方向"，保守改写放行（最终由导出 diff 人工兜底）。通过即 `auto_admitted`，不通过留 `pending`。
- **Claim Coverage**：核对拆解结构——字段完整性、锚点完备性、职责-对象配对。B 组起 Claim 由引擎从 Bullet 原文推导，"拆歪"前提不存在，此层对推导产物构造性自洽；防职责拔高的实际基准在 Fact Audit 与 R05–R07（Claim↔Fact）。
- **Fact Audit**：引用有效性、事实状态是否允许进简历、Claim 里每个数字是否在引用事实中出现、Claim 职责断言是否高于所引事实（bullet 文本层的夸大经推导进 Claim 后在此拦截）、锁定字段有没有被改写。
- **Rule Auditor R01–R11**：否认事实泄漏、UNKNOWN 写成确认、无效引用、数字虚构、职责/熟练度拔高、幻觉项目、时间冲突、重复段落、缺章节结构。CRITICAL/HIGH 进 blocking，`resume generate` 每轮和 `report export` 都跑。
- **Export Gate**：`run_export_checks` 汇总上述结果 + 质量决策 + 锁定字段，任一失败即阻断（退出码 4）。
- **人工审批**：见下节，引擎强制。

**概率（需 Reviewer 配置）**

- **Claim Verifier（`--verify`）**：逐条 Claim 判定 SUPPORTED / PARTIALLY_SUPPORTED / UNSUPPORTED / CONTRADICTED，白名单 5 字段上下文，只接受逐条数组、拒绝单条总分。CONTRADICTED / UNSUPPORTED 阻断导出；PARTIALLY_SUPPORTED 记为待修复问题。
- **Semantic Audit（`--semantic`）**：独立组装 Reviewer 输入，不传生成模型的推理过程。结果只追加到输出 JSON，**不影响 `audit_status`、不影响退出码、不阻断导出**——它是提示信息，不是门禁。

**HR Judge 的位置**

每次导出自动算一次离线参考分（六维 + ATS 文本提取），写进输出的 `audits.hr_review` 与 `quality_decision.reasons`。它以 `judge_blocking=False` 参与决策：**只提意见，不否决**。理由很直接——它是词面覆盖率与文本特征拼出来的启发式，未校准，用它卡交付等于用噪声否决事实正确的简历。

**审计与简历版本的关联程度**

- `resume_versions.audit_status` 记录 `blocked` / `deterministic_passed`。
- 每次生成、`audit run`、`report export` 都会把结果写进 `audits` / `audit_findings`，`audit_id` 带命令标签与时间戳，**同一版本反复审计保留历史，不覆盖**。
- 查询方式：`sqlite3 <data_dir>/database/resumeforge.db "select audit_type,passed,risk_level,created_at from audits where resume_version_id='RV_xxx'"`。

**失败、超时、结果缺失时的行为**

- 生成轮次或调用预算耗尽（`budget_exhausted: true`）：保留当前版本，剩余 `blocking_findings` 原样输出，`audit_status` 记 `blocked`，绝不置为通过。
- Reviewer 超时或未配置：`--semantic` / `--verify` 显式报错，不降级为主模型自审。
- 审计项缺失：不当作通过，`gate_failures` 非空即阻断。

## 人工确认与导出的边界

审批是**引擎层门禁**，不是提示词约定。

**怎么拦的**：`report export` 必须带 `--approve "用户确认：…"`（「确认 / 同意 / approve」任一即可，纯"好的"不算）。不带就抛 `AuditCriticalError`、退出码 4、不落盘，同时在输出里给出 `review_package`——原始简历片段、生成简历、diff、各项审计、未解决问题，供人核对后再签。审批记录写入 `~/.resumeforge/outputs/<resume_version_id>.approval.json`。

**同一版本重导出**：已有审批记录时不必再签一次。版本内容不可变，审计每次照跑，风险不变。

**这一层的真实强度**：它强制"必须出现一条显式确认声明"，但**无法验证声明真的来自用户**——Agent 若编造语句仍可通过。所以 `SKILL.md` 另外要求 Agent 展示 diff 并取得用户原话，那条是行为约束，靠 Agent 遵守，不是技术保证。

**Skill 层（`SKILL.md`）**：展示简历预览、diff、审计结果与未解决问题，取得明确"确认"后才执行带 `--approve` 的导出；禁止替用户编造确认语句。

## 已知限制

- 确定性审计只能证明"改写没有偏离原文"，不能证明事实客观为真；语义层面的夸大、含糊、暗示都在范围外。
- `judge` 的离线打分基于词面覆盖率与 ATS 文本特征，不是 HR 判断，也未校准。分数不能当结论，也不阻断导出。
- 语义审计与 Claim 核验属概率能力，不承诺 100%；未配置 Reviewer 时不可用。
- 审批门禁只保证"存在显式确认声明"，无法证明声明确实来自用户本人。
- DOCX/PDF 输入需额外依赖，缺失时 CLI 明确报错并建议转 Markdown/TXT，不假装解析成功。
- 图片不解析。请由 Agent 用原生视觉能力读成文本，再用 `--text` 传入。
- 导出只有 Markdown + JSON + diff，DOCX/PDF 转换不在包内实现。
- 自动修复上限 2 轮，超出后停在 `blocked`，需要人改事实再重跑，系统不会无限自我迭代。

## 项目结构

```
app/
  cli/commands.py        CLI（V3 命令，argparse）
  core/                  Settings、路径锚定、错误码、锚点原语
  domain/                Fact / Claim / JD / ResumeVersion 模型与状态机
  services/              提取、JD 分析、缺口、生成、导出、文档解析、审计落库
  audit/                 source_coverage / extract_gate / claim_coverage / fact_audit
                         / semantic / v4_rules + v4_adapter / claim_verifier + verifier_llm
  storage/               SQLite schema 与仓储（含 audits / audit_findings）
  workflow/              运行记录
  evaluation/            hr_judge / ats / gates / repair_loop / benchmark / blind_review / human_review
  mapping/ interview/ generation/ feedback/ improvement/ release/
resumeforge/             模块入口（__main__.py 做 V3/V4 命令分发，也是 console script）
references/              原则、追问策略、HR rubric、审计规则、隐私边界
schemas/                 Fact / Claim / Evaluation / Feedback 的 JSON Schema
examples/synthetic/      合成示例，禁止替换为真实材料
docs/                    架构、数据模型、评测规范、隐私规范、测试策略、实现状态
scripts/                 build_release.py / check_llm.py / export_schemas.py / run_tests.sh
tests/                   unit / integration / regression，全部合成数据
```

## 评测（Benchmark，P2）

```bash
.venv/bin/python scripts/p2_benchmark.py --audit-probes benchmark/audit_probes.json         # 审计探针（确定性，零成本）
.venv/bin/python scripts/p2_benchmark.py --dataset benchmark/dataset/dev.json                # 骨架验证（mock，零成本）
.venv/bin/python scripts/p2_benchmark.py --live --dataset benchmark/dataset/dev.json         # 真实模型（产生费用）
.venv/bin/python scripts/p2_benchmark.py --rescore <run_dir>                                 # 只重算口径，不重跑模型
```

- 数据：`benchmark/dataset/{dev,holdout}.json`（15 个合成 case，人工 Gold Label）；holdout 只用于最终报告。
- 三组：A 原始简历 / B 普通 AI（`references/baseline_chatgpt_prompt.md`）/ C ResumeForge 全链路。
- 结果与局限：`docs/benchmark/benchmark_evaluation_report.md`；实验设计：`docs/benchmark/benchmark_experiment_spec.md`；
  Badcase 台账：`docs/benchmark/badcase_log.md`；演示：`docs/benchmark/demo_walkthrough.md`；
  作品集视角：`docs/portfolio/resumeforge_case_study.md`。
- Mock 与 live 在 `manifest.json.mode` 里区分；mock 结果不得写成效果结论。

## 开发与测试

```bash
.venv/bin/python -m pytest -q
```

沙箱环境下 pytest 的临时目录 broker 会因根目录残留报 `EEXIST`，此时用项目自带脚本，每次新建 `TMPDIR`：

```bash
bash scripts/run_tests.sh
```

约定：测试不调用真实模型（依赖模型的代码用 fake/stub 注入），不使用真实简历、真实 JD、真实反馈。详见 `docs/testing_strategy.md`。

**测试数字的唯一来源是 `docs/VALIDATION.md`**（由实际执行得出，当前 221 passed / 0 failed / 0 skipped）；任何报告里的历史数字都不代表当前状态。真实模型验证（`llm-check`、`check_strict_schema_live.py`）需手动执行并自行承担费用，未执行即不得声称已验证。

其他文档：`docs/architecture.md`、`docs/data_model.md`、`docs/workflow.md`、`docs/evaluation_spec.md`、`docs/privacy_spec.md`、`docs/implementation_status.md`、`references/audit_rules.md`、`CHANGELOG.md`。

## 尚未实现（不要当已有功能）

- HTML 审计报告（`report html` 已移除；Phase 3 若做会以新命令重新引入）。
- DOCX/PDF 导出。
- `app/mapping/`、`app/generation/` 的 CLI 入口（`interview` 已接线）。
- `evaluation/repair_loop.py` 与现有生成循环合并（当前并存，生成侧走自己的 2 轮循环）。

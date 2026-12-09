# ResumeForge P0–P1 实施报告

日期：2026-12-09　｜　范围：P0-1、P0-2、P1-1、P1-2、P1-3　｜　未提交 Git（无 commit/push/reset）

## 0. Phase 0-A：审查结论（先确认，再动手）

仓库：Skill 根目录（本地路径已隐去），分支 `main`，审计时 HEAD `3e2d94c`，
工作区**干净**，无未提交修改（开工前实测 `git status --short` 为空）。

先前审查提出的 5 条线索，逐条核实结果：

| 线索 | 结论 | 证据 |
|---|---|---|
| `commands.py` 与 `exporter.py` 参数签名不匹配 | **已不成立**（此前的接线修复已解决） | `exporter.py:export_resume(..., approval=…, verification=…)`，CLI 调用同名参数 |
| Claim Verifier 未进入默认审计 | **成立**（设计上可选），但**状态不可见**：未执行时不留下任何痕迹，导出输出里看起来和"通过"一样 | `commands.py` 仅 `--verify` 分支调用；`run_export_checks` 无状态字段 |
| `RESUMEFORGE_LOCAL_ONLY` 约束不完整 | **部分成立**：引擎侧只查 hostname，但 `scripts/check_llm.py` 用 `urllib` **绕过护栏**直连；局域网与"本机"未区分 | `grep httpx/urllib` 实测 |
| SKILL.md 未充分使用 pipeline | **不成立**：已以 pipeline 为正常路径 | `SKILL.md` 常用命令 |
| README/final_report/implementation_status 测试状态不一致 | **成立**：文档写 154 / 165 / 158，实测 **190** | `bash scripts/run_tests.sh` 实测 |

真实调用链（代码核实，不是照 README）：

```
输入文件 → analyze-resume(LLM+extract_gate) → analyze-jd
        → gaps → interview build/questions/answer-batch
        → resume generate（LLM 生成 → 引擎推导 Claim/绑事实版本 → 三审 → ≤2 轮修复）
        → audit run（可选，全量重审）
        → report export（全量重审 → 门禁 → 人工审批 → 写 .md/.diff/.json）
```

默认流程执行的审计：Claim Coverage、Fact Audit、R01–R11（生成每轮 + 导出重跑）。
可选：Claim Verifier（`--verify`，需独立裁判模型）、Semantic Audit（`--semantic`，不阻断）、
HR Judge（导出自动算，只作参考）。**不存在绕过导出门禁的第二种写法**：CLI 只有
`report export` 一条落盘路径，`workflow/nodes.py` 的 export 节点未接 CLI。

---

## 1. 修改摘要

### P0-1 审计 / 审批 / 导出闭环
- 新增统一审计状态语义 `verification_status()`：`NOT_RUN / SKIPPED / ERROR / PASS / FAIL`。
  三者（未跑/跳过/失败）在输出里都是显式值，**不再可能被读成通过**。
- `generate` / `audit run` / `report export` 输出统一 `audit_summary`。
- `report export --verify` 但裁判模型未配置/端点异常 → `AuditCriticalError`（退出码 4，
  gate `claim_verification_error`），而不是退化成普通 error 或静默通过。
- 审批绑定**内容指纹**（版本 id + 生成文本 + diff + 必需审计状态）：内容一变旧审批失效。
- 导出顺序改为"先算 diff/指纹 → 过门禁 → 才写文件"，中途失败不留半成品。
- 导出时若真的跑了 Claim 核验，会写 `claim_verification` 审计记录（可追溯）。
- 接口契约固定为 `export_resume(db, exports_dir, resume_version_id, approval=, verification=,
  verification_meta=, tag=)`，有测试锁签名、禁止 `**kwargs` 掩盖。

### P0-2 隐私边界与 Local Only
- 全项目网络出口清查：仅 `app/llm/adapter.py`（httpx）一个应用级出口；`scripts/check_llm.py`
  的 `urllib` 直连已与引擎同口径（local_only 前置拦截）。
- `local_only` 违反 → `LOCAL_ONLY_VIOLATION` 结构化错误码，在**发请求前**中止，无静默云端回退；
  明确区分 loopback / 局域网 / 外部云端（局域网不算本机推理）。
- `check_llm.py` 不再打印 Key 前缀（原为前 6 位），只报"已配置 + 长度"。
- 文档补齐四层边界：本地存储 / 本机推理 / 云端推理 / **Agent 平台推理**（本开关管不到）。

### P1-1 新人首次使用
- 新增 `resumeforge doctor`：Python / 依赖 / 配置 / 数据目录 / 数据库 / 模型端点 / Key（不显示）/
  Reviewer / Local Only / 导出目录 / 可选解析依赖；结构化 PASS/WARN/FAIL，`FAIL` 退出码 1；
  默认零网络，`--check-model` 才做一次真实请求。
- SKILL.md 增加"首次使用（从零到导出）"6 步、"已有项目继续优化"、退出码处置表，
  并写明审计状态不得改口。
- 新增 `tests/unit/test_skill_doc_consistency.py`：SKILL.md 里每个 `python -m resumeforge ...`
  都必须在真实解析器（V3 + V4）里存在。
- 修复 `scripts/run_tests.sh`：`mktemp` 目标目录不存在导致静默退化到系统临时目录。

### P1-2 HR Judge 能力显式化
- `JudgeResult` 增加 `mode`（`HEURISTIC` / `LLM_JUDGE` / `NOT_CONFIGURED` / `ERROR`）与 `mode_reason`，
  导出详情与决策理由都带出模式。
- 评审器异常 → `mode=ERROR`，**无评分**，参考评审不阻断但如实记录（`decide_quality` 支持 `judge=None`）。
- 文档不再把启发式评分说成 LLM 评审。

### P1-3 文档与测试状态
- 新增 `docs/VALIDATION.md`：环境、安装、命令、分层、Mock/live 区分、实测数字、已知限制。
- 重写 `docs/implementation_status.md` 为当前状态；`docs/final_report.md` 标注为历史报告。
- 隐私文档（`references/privacy_policy.md`、`docs/privacy_spec.md`）改为准确表述
  "Local-first storage, optional cloud inference with explicit user configuration"，
  并附数据流清单（哪类数据可能离开本机、去哪）。
- README 增加 `doctor`、`audit_summary` 读法、Local Only 边界、Agent 平台边界、VALIDATION 指引。

## 2. 修改文件清单

| 文件 | 修改原因 | 修改内容 | 需求 |
|---|---|---|---|
| `app/audit/claim_verifier.py` | 状态不可见 | 新增 `AuditStatus` 与 `verification_status()` | P0-1B |
| `app/services/exporter.py` | 闭环/审批/契约 | `audit_summary`、`verification_meta`、指纹审批、先门禁后写盘、核验审计留痕 | P0-1B/C/D |
| `app/evaluation/human_review.py` | 审批无内容绑定 | `content_fingerprint`、`approval_state`、记录写指纹 | P0-1D |
| `app/evaluation/gates.py` | 评审不可用被当通过 | `judge: Optional`、`judge_error`、模式化理由 | P0-1 / P1-2 |
| `app/evaluation/hr_judge.py` | 启发式冒充评审 | `mode` / `mode_reason` 字段 | P1-2 |
| `app/cli/commands.py` | 核验状态/doctor | `_verification_state`、导出/审计分支改造、`doctor` 命令 | P0-1B/C、P1-1C |
| `app/core/config.py` | Local Only 语义 | `LOCAL_HOSTS`、局域网识别、`LOCAL_ONLY_VIOLATION`、能力边界注释 | P0-2B |
| `app/core/errors.py` | 新错误码 | `LOCAL_ONLY_VIOLATION` | P0-2B |
| `scripts/check_llm.py` | 绕过护栏/泄露前缀 | 同口径 local_only 拦截、Key 只报长度 | P0-2B |
| `scripts/run_tests.sh` | 脚本失效 | `mkdir -p .pytesttmp`，TMPDIR 指向项目内 | P1-3C |
| `SKILL.md` | 新人流程 | first-run/续做/退出码表/审计状态/边界 | P1-1D、P0-1、P0-2D |
| `README.md` | 状态与能力对齐 | doctor、audit_summary、LR 边界、VALIDATION | P1-1/P1-2/P1-3 |
| `references/privacy_policy.md`、`docs/privacy_spec.md` | 声明与实现不一致 | 四层边界 + 数据流清单 | P0-2A/E |
| `docs/implementation_status.md` | 状态过期 | 全量重写为当前事实 | P1-3A |
| `docs/final_report.md` | 历史数字被当现状 | 顶部标注历史 + 指向 VALIDATION | P1-3A |
| `docs/VALIDATION.md`（新） | 无复现说明 | 环境/命令/分层/实测/限制 | P1-3C |
| `docs/testing_strategy.md`、`docs/architecture.md`、`CHANGELOG.md` | 同步 | 门禁不变量、测试策略、变更记录 | P1-3 |
| `tests/unit/test_export_closure.py`（新） | 闭环无测试 | 11 条门禁/审批/契约用例 | P0-1E |
| `tests/integration/test_e2e_pipeline.py`（新） | 缺真实端到端 | 文件→提取→JD→缺口→生成→审计→审批→导出 | P0-1E |
| `tests/unit/test_local_only.py`（新） | Local Only 无测试 | 7 条边界/泄漏/回退用例 | P0-2 |
| `tests/unit/test_doctor.py`（新） | 新命令 | 3 条结构/失败/告警用例 | P1-1C |
| `tests/unit/test_skill_doc_consistency.py`（新） | 文档漂移 | 4 条命令存在性/必需流程用例 | P1-1D |
| `tests/unit/test_hr_judge_mode.py`（新） | 评审模式 | 4 条模式/异常用例 | P1-2 |
| `tests/unit/test_cli.py` | 补 CLI 级阻断 | `--verify` 无裁判模型 → 3/4 退出码 | P0-1C |
| `tests/unit/test_multi_model.py` | 异常类型变更 | `ValueError` → `ResumeForgeError(LOCAL_ONLY_VIOLATION)` | P0-2B |

## 3. 测试报告（实际执行）

命令：`bash scripts/run_tests.sh`（Python 3.14.3，`.venv`，不联网）

| 测试类别 | 执行情况 | 结果 |
|---|---|---|
| 原有单元测试 | 实际执行 | PASS（211 unit 全通过） |
| 新增闭环测试 | 实际执行 | PASS（11） |
| 隐私边界测试 | 实际执行 | PASS（7） |
| Doctor 测试 | 实际执行 | PASS（3） |
| Judge 模式测试 | 实际执行 | PASS（4） |
| SKILL 一致性测试 | 实际执行 | PASS（4） |
| 端到端测试（文件→导出） | 实际执行 | PASS（1，含两条阻塞路径） |
| 集成测试合计 | 实际执行 | PASS（9） |
| 回归测试 | 实际执行 | PASS（1） |
| **合计** | | **221 passed, 0 failed, 0 skipped（31.42s）** |

未执行（如实声明）：真实模型 live 套件（`RESUMEFORGE_LIVE_LLM=1`）、`doctor --check-model`、
`--semantic` / `--verify` 的真实端点调用 —— 均需外部 Key 与费用，本轮未跑，不声称通过。

发布链路实测：`.venv/bin/python scripts/build_release.py` → `files scanned: 120, findings: 0,
passed: True`；包内含 docs（VALIDATION 等），已排除内部实施报告。

## 4. 验收结果

| 需求 | 结果 | 说明 |
|---|---|---|
| P0-1A 调用链梳理 | PASS | 代码级核实，见第 0 节 |
| P0-1B Claim Verifier 状态语义 | PASS | NOT_RUN/SKIPPED/ERROR/PASS/FAIL + 阻断 |
| P0-1C 导出接口契约 | PASS | 签名一致 + 测试锁死（原线索已不成立） |
| P0-1D 人工确认机制 | PASS | 审批绑定内容指纹，内容变化即失效 |
| P0-1E 端到端与异常测试 | PASS | 10 类场景 + 1 条完整链路 |
| P0-2A 数据流清单 | PASS | 单一出口 + 文档表格 |
| P0-2B Local Only 语义 | PASS | 前置拦截、无回退、区分局域网 |
| P0-2C 云端授权说明 | PASS | README/隐私文档明确"材料离开本机" |
| P0-2D Agent 平台边界 | PASS | 新增章节明确"本开关管不到" |
| P0-2E 文档更新 | PASS | README/.env.example/privacy/SKILL |
| P1-1A 复用 pipeline | PASS | 已是最短路径，未新增入口 |
| P1-1B 新人流程 | PASS | SKILL 6 步 + 内部 ID 由引擎管理 |
| P1-1C doctor | PASS | 12 项检查、退出码、零网络、不泄密 |
| P1-1D SKILL 一致性 | PASS | 自动化测试保障 |
| P1-2A 能力清单 | PASS | 代码事实：默认 HEURISTIC |
| P1-2B 评审模式 | PARTIAL | 四态已落地；`NOT_CONFIGURED` 由调用方判定，未单独产出 JudgeResult |
| P1-2C 报告拆分 | PARTIAL | 确定性审计与 `hr_review` 已分列；未新增维度打分体系（明确不做） |
| P1-2D 文档 | PASS | SKILL/README 明确启发式定位 |
| P1-3A 文档事实来源 | PASS | status/validation/final_report 职责分离 |
| P1-3B 测试数据统一 | PASS | 221 实测，Mock/live 分开 |
| P1-3C 可复现验证 | PASS | VALIDATION.md |
| P1-3D 功能声明复核 | PASS | 移除/纠正夸大表述 |

## 5. 遗留问题

1. **HR Judge 仍是启发式，未做真实 HR 校准**（未解决，非缺陷）：阈值/权重是工程默认值，无外部效度。
   影响：不能作为"HR 会怎么看"的依据；不阻断发布（文档已如实标注）。
2. **`--semantic` 语义审计不阻断导出**（设计如此）：它是概率能力，只落在输出与审计表。
3. **DOCX/PDF 解析未实测**：本机未安装 `pypdf` / `python-docx`，只验证了缺依赖显式报错。
4. **真实模型 live 套件本轮未跑**：需要 Key 与费用；历史 2026-12-08 有一次实测记录。
5. **`app/mapping/`、`app/generation/`、`repair_loop.py` 仍无 CLI 入口**（不影响主流程）。
6. **`dist/` 目录存在旧构建副本**（未跟踪、已 gitignore），打包前需重建，避免误用旧代码。
7. 未提交 Git：按要求未执行 commit/push。

## 6. 发布建议

- **本地自用**：可以。主流程、门禁、审批、doctor 均在本地可跑，221 测试覆盖关键异常。
- **作品集展示**：可以，但必须如实说明"HR 评审为启发式、未校准""真实模型验证为一次性实测"。
- **发布到 Skill Hub**：**条件性可以**。本轮已实测 `build_release.py`
  （120 files / 0 findings / passed），`dist/resumeforge` 已刷新为当前代码；发布前仍建议重跑
  `doctor` + 完整回归 + 打包，并核对 `dist/security_audit.json`。
- **不存在**"未执行审计即通过""审批可绕过""Key 泄漏到日志"这三类阻断级问题（已用测试锁死）。

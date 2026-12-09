# Implementation Status

Last updated: 2026-12-09（P0/P1 + P2 评测轮）
维护规则：**本文件描述当前代码事实**。历史阶段结论留在 `docs/final_report.md`，
测试数字的唯一来源是 `docs/VALIDATION.md`（必须来自实际执行）。

## 当前状态一览

| 能力 | 状态 | 证据 |
|---|---|---|
| 事实提取 + 确定性机检准入 | 已实现、已测试 | `app/services/fact_extractor.py`、`app/audit/extract_gate.py` |
| JD 解析 / 缺口识别 / 追问会话 | 已实现、已测试 | `app/services/jd_analyzer.py`、`app/services/gap_analyzer.py`、`app/interview/engine.py` |
| 简历生成（≤2 轮修复） | 已实现、已测试 | `app/services/resume_generator.py` |
| Claim Coverage / Fact Audit / R01–R11 | 已实现、默认执行、可阻断 | `app/audit/`、`app/cli/commands.py`（generate / audit / export 三处） |
| Claim Verifier | 已实现、**默认不执行**（需 `--verify` + 独立裁判模型） | `app/audit/claim_verifier.py`、`app/audit/verifier_llm.py` |
| 导出闭环（审计重跑 + 人工审批 + 内容指纹） | 已实现、已测试 | `app/services/exporter.py`、`app/evaluation/human_review.py` |
| 环境体检 `doctor` | 已实现、已测试 | `app/cli/commands.py:_doctor` |
| HR Judge | 已实现，**默认离线启发式**（`mode=HEURISTIC`），只作参考 | `app/evaluation/hr_judge.py` |
| 语义审计 | 已实现，`--semantic` 才跑，需 reviewer 端点，不阻断 | `app/audit/semantic.py` |
| Local Only 护栏 | 已实现、已测试（只认 loopback） | `app/core/config.py` |
| Benchmark / 盲评 / 反馈 / Badcase | 已实现、已测试，均需手动触发 | `app/evaluation/`、`app/feedback/`、`app/improvement/` |
| DOCX/PDF 输入 | 代码路径已实现，**本机未实测**（依赖未安装） | `app/services/document_parser.py` |

## 审计状态语义（P0-1 统一口径）

`audit_summary.claim_verification.status` 只可能是：

| 值 | 含义 | 是否阻断导出 |
|---|---|---|
| `NOT_RUN` | 没要求跑（未加 `--verify`） | 否，但**不是通过** |
| `SKIPPED` | 按明确规则跳过（附原因） | 否 |
| `ERROR` | 要求跑了但执行失败（含裁判模型未配置、端点异常） | **是** |
| `PASS` | 逐条核验无 CONTRADICTED/UNSUPPORTED | 否 |
| `FAIL` | 存在 CONTRADICTED/UNSUPPORTED | **是** |

必需审计（Claim Coverage / Fact Audit / R01–R11）每次导出全量重跑；人工审批与简历
内容指纹绑定，内容或 diff 变化后旧审批失效。

## 真实模型实测（历史记录，非当前自动化套件）

2026-12-08 曾用用户授权的 DeepSeek 主模型 + 跨厂商 reviewer 跑通过一次端到端：
提取 9 条事实、生成 1 轮无阻断、语义审计 63 findings（0 high/critical）、5 次调用
21,821 tokens、0 失败；同时暴露并修复两个真实缺陷（MD 标题被当 JD 要求；语义审计
把"同模型"写死）。这是当时的实测结论，不是持续验证，也未做 HR 人工校准。
复现方式见 `docs/VALIDATION.md`。

## 本轮（2026-12-09）P0/P1 变更

### P0-1 闭环
- `audit_summary` 统一状态语义（NOT_RUN / PASS / FAIL / ERROR / SKIPPED），
  `generate` / `audit run` / `report export` 三处输出一致；整体阻断由退出码 3/4 表达。
- `report export --verify`：请求了核验却跑不了 → `AuditCriticalError`（退出码 4），
  不再退化成普通 error 或静默通过。
- 审批绑定内容指纹（`app/evaluation/human_review.py:content_fingerprint`）：内容或 diff
  变化 → 旧审批失效，必须重新确认。
- 导出接口契约固定：`export_resume(db, exports_dir, resume_version_id, approval=…,
  verification=…, verification_meta=…, tag=…)`，有测试锁签名（禁止 `**kwargs` 掩盖）。
- HR 评审异常 → `mode=ERROR`，无评分、不伪装通过；参考评审不阻断。

### P0-2 隐私边界
- 唯一应用级网络出口是 `app/llm/adapter.py:POST {base}/chat/completions`；
  `scripts/check_llm.py` 此前用 `urllib` 绕过护栏，现已同口径（local_only 拦截）。
- `local_only` 违反时抛 `LOCAL_ONLY_VIOLATION`（结构化错误码），且明确区分
  "本机 loopback / 局域网 / 外部云端"，不再用一句"必须指向本机"糊过去。
- `check_llm.py` 不再打印 Key 前缀，只报"已配置 + 长度"。
- 文档区分四层边界：本地存储 / 本机推理 / 云端推理 / Agent 平台推理。

### P1-1 新人体验
- 新增 `resumeforge doctor`（默认不联网、不显示 Key、结构化 PASS/WARN/FAIL、退出码 0/1）。
- SKILL.md 增加"首次使用（从零到导出）"与"已有项目继续优化"两条完整路径，
  以及退出码处置表；命令一致性有测试（`tests/unit/test_skill_doc_consistency.py`）。
- `scripts/run_tests.sh` 修复 `mktemp` 目标目录不存在的问题（此前静默退化为系统临时目录）。

### P1-2 评审能力
- `JudgeResult` 增加 `mode`（HEURISTIC / LLM_JUDGE / NOT_CONFIGURED / ERROR）与 `mode_reason`；
  导出详情带出，`decide_quality` 的理由里写明模式。
- 文档不再把启发式评分说成 LLM 评审。

### P1-3 文档一致性
- 测试数字以 `docs/VALIDATION.md` 为唯一来源（本次 234 passed）。
- `docs/final_report.md` 标注为历史阶段报告，不再当作当前状态。
- 打包白名单纳入 `docs/`（VALIDATION 等），排除内部实施报告；实测 120 files / 0 findings / passed。

## P2 — 对照实验与评测（2026-12-09）

- 新增 `benchmark/dataset/{dev,holdout}.json`（p2-synthetic-v1，15 case）与 Gold Label 规范。
- 新增 `app/evaluation/p2_bench.py` + `scripts/p2_benchmark.py`：A/B/C 执行、claim 判定、
  指标聚合、审计捕获统计、`--rescore`（只重算不重跑）。
- 真实运行（`deepseek-flash`）：dev + holdout 各一批，共 38 次调用、约 25k token。
  结果：B 组（普通 AI）Unsupported Rate 0.400（42/105），C 组 0.000（0/51），A 组 0.000（0/52）。
- 新增确定性审计探针（18 条，零成本）：运营召回 1.000 / 规则命中 1.000 / 干净控制误报 0.000。
- 实验暴露并修复 4 个产品缺陷：数字粘连、`协助项目经理` 判 lead、R09 不认月度区间、忠实改写被判无引用；
  A 组 blocking 从 4 个 case 降到 0。
- 遗留：规则重叠噪声（同一句触发 R05/R06/R07）、C 组省略不利信息（BC-P2-08，OPEN）、
  真人评审与 Editing Time 未做（UNVERIFIED）。
- 报告：`docs/benchmark/benchmark_evaluation_report.md`、`docs/portfolio/resumeforge_case_study.md`。

## 仍未接入主流程 / 未验证

- `app/evaluation/repair_loop.py`：通用修复循环框架，生成侧已有等价 2 轮循环，不重复接线。
- `app/mapping/`、`app/generation/`：有实现与测试，CLI 无对应命令。
- `hr_judge.py` 的 `model_callable` 分支：`judge` 命令与导出侧都不注入，恒为 HEURISTIC。
- DOCX/PDF、Windows、真实 HR 校准：未验证（见 VALIDATION 已知限制）。

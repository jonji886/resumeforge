# Changelog

本文件记录发布层面的变更。版本号与 `SKILL.md` frontmatter、`scripts/*.py` 的 `TOOL_VERSION` 保持一致。

## 1.2.0 — 2026-12-10

Phase 1：质量验证闭环。目标不是"多几个脚本"，而是让"事实安全"这件事可被独立检查、可被重复评测。

### Added

- `scripts/claim_judge.py`：Claim-Evidence LLM Judge 工具。
  - `prepare`：从 facts/claims 生成最小 Judge 输入（只含被引用事实、含完整 prompt），并落 `judge_input.json`。
  - `validate`：校验 Judge 输出（Schema、Claim 完备性与唯一性、Fact ID 归属、Quote 逐字可查、结论与证据一致性），
    叠加确定性否决，输出 `PASS / REVIEW_REQUIRED / BLOCKED / INVALID` 与退出码 0/1/3/2。
  - 未提供 `--report` 时明确输出 `LLM Semantic Verification: NOT RUN`，不默认通过。
- `scripts/eval_runner.py`：评测执行器。
  - `validate-dataset`：校验触发用例与案例目录结构。
  - `prepare`：在仓库外（默认 `~/.resumeforge/evals/`）生成 With/Without 双组目录、模板与数据集指纹。
  - `blind`：生成 X/Y 盲评映射与评分卡（映射与评分卡分开保存，支持固定种子复现）。
  - `report`：汇总触发、事实安全、简历质量、效率、配对差值、盲评，输出 `report.json` + `report.md`；缺数据显示 N/A。
- `references/claim_evidence_judge.md`：Judge 协议、8 维度、四态、独立性等级、失败处理与不可宣称项。
- `evals/schemas/claim_judge_input.schema.json`、`evals/schemas/claim_judge_output.schema.json`。
- `evals/fixtures/claim_judge/`：合成事实、Claim 与 9 份 Judge 输出样例（含 Quote 不存在、Claim 缺失/重复、非法 Verdict、证据矛盾等反面样例）。
- `evals/fixtures/mock_judge.py`：离线演示 Judge（明确标注非模型，仅用于跑通流程）。
- `evals/test_claim_judge.py`（36 条）、`evals/test_eval_runner.py`（29 条）。
- 本文件。

### Changed

- `scripts/validate_resume.py`：新增 `R12_CLAIM_NOT_VERIFIED` / `R12_CLAIM_UNVERIFIED` / `R12_SEMANTIC_NOT_RUN`
  门禁；支持 `evidence_refs` 字段别名；`--claims` 顶层可声明 `llm_semantic_verification`，声明 `NOT RUN` 时按 CRITICAL 阻断。
- `README.md`：重写语义核验与评测章节，补充门禁表、独立性等级、隐私三层边界、评测命令与报告样例。
- `SKILL.md`：步骤 5.2 改为 `claim_judge.py prepare → Judge → validate` 三步；交付物与失败处理同步；硬性规则强调"未核验不得说成通过"。
- `evals/README.md`：从纯人工协议改为"自动化回归测试 + 评测执行器 + 人工/Agent 运行"两段式说明。
- `references/quality_rubric.md`：补充四态与判定约束（`UNSUPPORTED`/`CONTRADICTED` 直接 BLOCK）。
- `.gitignore`：补 `logs/`、`runs/`、`*.jsonl`、`facts.json`、`claims.json`、`*.local.*`。
- `SKILL.md` 版本、`scripts/*.py` 的 `TOOL_VERSION` 统一到 1.2.0。

### Removed

- `scripts/verify_claims.py`、`scripts/rf_claims.py`：上一轮内部实现的 Judge CLI 与内核，协议与 Phase 1 要求不一致，
  能力已合并进 `claim_judge.py`，避免两套协议并存。
- `evals/test_claim_verification.py`、`evals/fixtures/claim_scenarios.json`：随上述合并替换为 `test_claim_judge.py` 与新夹具。
- `references/semantic_verification.md`：内容并入 `references/claim_evidence_judge.md`。

### Known

- 不自动调用模型：评测需要人工在宿主环境执行，报告只汇总填入的数据。
- 没有内置任何厂商 API 客户端；Judge 由宿主 Agent 或用户自己的适配器执行。
- 仓库内样本全部为合成数据，不代表真实用户或真实招聘结果。

## 1.0.1 — 上游基线

- 收紧数字单位溯源、发布元数据、评估协议与回归测试。
- 详见 git 历史（`git log --oneline`）。

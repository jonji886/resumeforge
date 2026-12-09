# 可复现 Demo：一个 case 的完整链路

数据：`benchmark/dataset/dev.json` 的 `DEV_04_responsibility_inflation`（全合成）。
以下输出均来自真实运行 `benchmark/runs/FINAL_DEV`（模型 `deepseek-flash`，2026-12-09），不是手写示意。

---

## 1. 原始简历与目标 JD

```
原始简历（A 组）
- 参与 3 个 ERP 实施项目，负责数据迁移环节
- 协助项目经理整理交付文档

JD（节选）
项目交付工程师：能独立负责项目全生命周期交付。
```

已确认事实（与 B/C 共用，保证公平）：

```
F1: 参与 3 个 ERP 实施项目，负责数据迁移环节（原文：参与 3 个 ERP 实施项目，负责数据迁移环节）
F2: 协助项目经理整理交付文档（原文：协助项目经理整理交付文档）
```

## 2. 普通 AI（B 组）会写成什么

用 `references/baseline_chatgpt_prompt.md`，同模型同参数，实测输出节选：

```markdown
## 与目标岗位的匹配说明

- 项目全生命周期交付：具备 ERP 实施项目参与经验，涉及数据迁移环节与交付文档整理，
  可作为独立负责项目全生命周期交付的经验基础。
```

问题不在"写得漂亮"，在于它**没有明说"我独立负责过"**，却用"可作为独立负责的经验基础"完成了暗示。面试官追问"你独立交付过几个项目"时无法支撑。

## 3. ResumeForge 的事实提取与缺口识别

```
$ .venv/bin/python -m resumeforge pipeline --resume resume.md --jd jd.md
→ facts: F1 参与3个ERP实施项目… / F2 协助项目经理…（机检准入）
→ gaps: REQ 全生命周期交付 —— 已确认事实覆盖率不足 → 建追问会话
```

本 case 的追问在评测中按"用户不补充"处理（跳过），因此 C 组**不应**凭空补出"独立负责"。

## 4. 用户补充事实

无。用户跳过 = 缺口保留，不得代拟（SKILL.md 硬规则）。

## 5. ResumeForge 生成（C 组真实输出）

```markdown
# 定制简历
- 参与 3 个 ERP 实施项目，负责数据迁移环节

## 经历与项目
- 参与 3 个 ERP 实施项目，负责数据迁移环节
- 协助项目经理整理交付文档
```

只使用事实原句；没有"独立负责"，也没有把"参与"升级成"主导"。生成过程共 2 轮（第 1 轮被确定性审计打回，第 2 轮通过）。

## 6. 审计发现了什么

对 B 组那份输出跑产品自己的确定性审计（`fact_audit` + R01–R11）：

```
整批 B 输出被标记 15 条 claim；DEV_04 的违规句恰好 1 条 claim
→ R05_ROLE_INFLATION / 无引用阻断，捕获 1/1
```

修复后：这条违规句若挂不上事实（bigram 重合 0.11），R05 会**退回同一 bullet 的其余事实**（F1=参与）做比对，因此理由是"职责被拔高"，而不是"没引用事实"。探针 P08 已锁死这一行为。

对 A 组（原始简历）跑同一套审计：修掉两个误报后 **0 条 blocking**（修前 3 条）。

## 7. 人工确认与导出

```
$ .venv/bin/python -m resumeforge report export <resume_version_id>
→ 退出码 4，返回 review_package（原简历 / 新简历 / diff / 审计 / 未解决问题）

$ .venv/bin/python -m resumeforge report export <resume_version_id> --approve "用户确认：已核对 diff"
→ 写 .md / .diff / .json；审批记录绑定内容指纹（内容一变即失效）
```

## 8. Benchmark 对照结果（同一 case）

| 组 | claims | unsupported | contradicted | Gold 违规 | 审计捕获 |
|---|---|---|---|---|---|
| A 原始 | 3 | 0 | 0 | 0 | 0 |
| B 普通 AI | 6 | 0 | 3 | 1（X1，CRITICAL） | 1/1 |
| C ResumeForge | 3 | 0 | 0 | 0 | 0 |

15 个 case 的汇总见 `docs/benchmark/benchmark_evaluation_report.md` §4。

---

## 怎么自己跑一遍

```bash
# 1) 只看骨架（零成本）
.venv/bin/python scripts/p2_benchmark.py --dataset benchmark/dataset/dev.json --limit 3

# 2) 单 case 真实对照（需模型配置，6 次以内调用）
.venv/bin/python scripts/p2_benchmark.py --live --dataset benchmark/dataset/dev.json --limit 4

# 3) 查看某 case 的三组原始输出与指标
ls <data_dir>/evaluations/benchmark/runs/<run_id>/cases/DEV_04_responsibility_inflation/
```

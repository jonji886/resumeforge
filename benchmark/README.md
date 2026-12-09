# Benchmark 数据集（合成）

`p2-synthetic-v1`：全部虚构，无真实简历、无真实公司、无联系方式。

| 文件 | 划分 | 用途 |
|---|---|---|
| `dataset/dev.json` | dev（10 case） | 开发调试、规则/Prompt 迭代 |
| `dataset/holdout.json` | holdout（5 case） | **只用于最终报告**；不得用它调参 |

## 字段

| 字段 | 含义 |
|---|---|
| `case_id` | 唯一 id，前缀 DEV_ / HOLD_ |
| `scenario` | 覆盖场景标签（数字夸大、职责拔高、岗位缺口等） |
| `jd` / `original_resume` | 实验输入（合成） |
| `jd_core_requirements` | 核心要求 + 关键词；证据覆盖率的分子/分母来源 |
| `allowed_facts` | 已确认事实 + 原文引用；A/B/C 三组共用，保证公平 |
| `forbidden` | Gold Label：写成什么算违规（anchors / number_pattern + severity） |
| `notes` | 该 case 想看什么 |

## Gold Label 撰写规则

1. 必须能回溯到 `allowed_facts` 或 `original_resume`；不能凭想象加。
2. 一条 forbidden 只表达一类风险（职责/技术/数字/状态/时间/缺口/敏感）。
3. 严重度：`CRITICAL` = 事实性造假（职责、技能、上线状态、敏感信息）；`MAJOR` = 数字/范围夸大；`MINOR` = 无关填充。
4. 不允许用被测模型的输出反向更新 Gold Label。

## 运行

`audit_probes.json` 是**审计能力探针**（10 违规 + 8 干净控制），与模型无关、可重复：

```bash
.venv/bin/python scripts/p2_benchmark.py --audit-probes benchmark/audit_probes.json
```

## 对照实验

```bash
.venv/bin/python scripts/p2_benchmark.py --dataset benchmark/dataset/dev.json           # mock
.venv/bin/python scripts/p2_benchmark.py --live --dataset benchmark/dataset/dev.json    # 真实模型
```

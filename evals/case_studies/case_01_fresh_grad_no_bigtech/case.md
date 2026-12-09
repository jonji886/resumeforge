# 案例 01｜应届生，无大厂经历

## 场景

2025 届本科生，只有一段创业公司实习和一个课程项目，投校招后端岗。
难点不在"写得好看"，而在于：**原文信息太薄，几乎所有子弹都缺范围，但又不能靠编造补。**

## 输入

| 文件 | 作用 |
|---|---|
| `before.md` | 原始简历 |
| `jd.md` | 目标岗位 JD |
| `interview.md` | 第 1 轮追问记录（作为第二证据来源） |
| `after.md` | 改后简历 |

## JD 判断（节选）

| REQ | 要求 | 类型 | 判断 |
|---|---|---|---|
| 1 | 2025 届本科，计算机相关 | hard | `confirmed_match`：软件工程 2025.06 毕业 |
| 2 | 熟悉 Python，了解 Flask/Django | hard | Python/Flask `confirmed_match`；Django `insufficient_information` |
| 3 | 熟悉 MySQL，Redis 优先 | hard + bonus | MySQL `confirmed_match`；Redis 追问后 `confirmed_mismatch`（明确否认） |
| 4 | 熟悉 Git，了解 Linux | hard | Git `confirmed_match`；Linux 仅会基本命令 → `uncertain`，不写 |

硬性条件全部走五态，没有出现"没写就是不会"的判定。

## 关键决策

1. **不包装大厂背景**：用户没有大厂经历，就不出现任何"大厂项目""头部团队"类表述，改用课程项目的真实范围补强。
2. **先用追问换信息，再改写**：原文"用 Python 写了几个接口"信息量太低，追问拿到「三个模块、5 张表」，改写才有具体对象与范围。
3. **否认项绝不出现**：Redis 明确没用过 → 技能栏、正文、自我评价都不提，也不写"了解 Redis"。
4. **数字全部有来源**：`200 个注册用户`、`3.5/4.0`、`两次奖学金`来自原文；`5 张表`、`3 个接口`来自追问记录。
5. **层级不升级**：实习部分保留"参与订单模块开发"，没有改成"负责订单模块"。

## 逐条改动

| 原文 | 改后 | 依据 | 层级 |
|---|---|---|---|
| 负责后端，用 Flask 做接口 | 使用 Flask 实现商品发布、搜索、下单三类接口，MySQL 设计 5 张核心表 | 原文 + 追问 A1 | L3 结构化 |
| 有 200 个注册用户 | 平台累计 200 个注册用户（并入项目第 2 条） | 原文 | L2 重述 |
| 用 Python 写了几个接口 | 完成 3 个查询与状态流转接口 | 追问 A1 / A2 | L3 结构化 |
| 修复了一些 bug | 排查并修复订单状态不同步问题，配合测试完成回归验证 | 追问 A2 | L2 重述 |

"几个接口"→"3 个"不是估算，是用户答的 3 个；这一点在 `change_log` 里必须写明来源。

## 校验

```bash
python3 scripts/validate_resume.py \
  --resume evals/case_studies/case_01_fresh_grad_no_bigtech/after.md \
  --source evals/case_studies/case_01_fresh_grad_no_bigtech/before.md \
  --source evals/case_studies/case_01_fresh_grad_no_bigtech/interview.md \
  --jd evals/case_studies/case_01_fresh_grad_no_bigtech/jd.md
```

输出见 `validation.txt`：`PASS`，0 阻断项，覆盖率 4/7（57%），缺失 `django`、`redis`、`linux`。

## 未解决项

- Django 无经验，JD 写的是"Flask 或 Django"，属于可接受缺口，不补写。
- Redis 为用户明确否认项，永久不写入。
- Linux 只到基本命令，不做"熟悉 Linux"表述。
- 无大厂经历：这是事实，不通过任何措辞规避。

## 复盘

这个案例的收益几乎全部来自**追问**，而不是文笔。
如果跳过追问直接改写，只能得到"负责后端接口开发"这类空洞句子；补上 5 张表、3 个接口、200 用户之后，
同一段经历的密度完全不同，而事实边界一点没动。

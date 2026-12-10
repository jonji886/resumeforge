# Claim-Evidence Judge 协议

配套实现：`scripts/claim_judge.py`（`prepare` / `validate`）。
本文解释**协议、判定口径与边界**；维度、标签、枚举的唯一定义在代码里（`DIMENSIONS` / `RISK_TAGS` / `VERDICTS`），
本文不复制清单，避免两份口径漂移。

## 1. 为什么需要它

`validate_resume.py` 能证明"这条 Claim 指向了一条存在且状态可用的事实"，
不能证明"这条事实支持这句话"。反例：

| | |
|---|---|
| 事实 | 参与企业 ERP 系统接口联调 |
| 简历写成 | 独立设计并主导企业 ERP 系统整体集成架构 |

引用完全能对上，但职责被抬了两级。这类问题只能靠语义判断，靠字符串比对抓不住。

## 2. 谁在什么时候必须核验

| 变更 | 是否必须核验 |
|---|---|
| 职责层级（参与 → 负责 → 主导） | 必须 |
| 技术深度（了解 → 熟练 → 精通 / 使用 → 设计架构） | 必须 |
| 成果归属（团队 → 个人） | 必须 |
| 范围（单客户 → 全行业，单模块 → 全平台） | 必须 |
| 数字、比例、规模、时间跨度 | 必须（且确定性层会二次拦截） |
| 仅调语序、删冗余、同义替换，事实边界不变 | 可只跑确定性校验，但交付时要写明"语义未核验" |

## 3. 输入协议（`rf-claim-judge-input/1`）

由 `prepare` 生成，只包含**被引用的事实**：

```json
{
  "schema_version": "rf-claim-judge-input/1",
  "prompt": "<完整 Judge Prompt>",
  "dataset_meta": {"claim_count": 1, "fact_count": 1, "claims_sha256": "...", "facts_sha256": "..."},
  "dimensions": [{"id": "Action", "description": "..."}],
  "claims": [{"claim_id": "CLAIM_001", "text": "...", "claim_type": "...", "risk_level": "high",
              "fact_refs": [{"fact_id": "FACT_001", "version": 1}]}],
  "facts": [{"id": "FACT_001", "content": "...", "status": "user_confirmed", "source_type": "original_resume", "version": 1}]
}
```

硬约束：

- 不含简历全文、不含 JD、不含生成模型的推理过程；JD 与模型推断类事实即使被引用，也会被确定性层判为不可用。
- 事实只带被引用的部分，`dataset_meta` 里的 hash 用来追溯"这份输入对应哪版事实库"。
- 同一 `claim_id` 不允许重复（`prepare` 直接拒绝）。

## 4. 输出协议（`rf-claim-judge-output/1`）

```json
{
  "schema_version": "rf-claim-judge-output/1",
  "judge_metadata": {"provider": "...", "model": "...", "independence_level": "separate_model"},
  "results": [{
    "claim_id": "CLAIM_001",
    "verdict": "PARTIALLY_SUPPORTED",
    "evidence": [{"fact_id": "FACT_001", "quote": "参与企业ERP系统接口联调", "relation": "supports"}],
    "unsupported_parts": ["独立设计", "主导整体集成架构"],
    "risk_tags": ["role_inflation", "ownership_inflation"],
    "reason": "事实只支持参与接口联调，不能证明独立设计与主导架构。",
    "repair_guidance": "改回参与联调，删除独立设计与主导架构。"
  }]
}
```

`validate` 会检查（任一不满足即整批 `INVALID` 或该条无效）：

1. `schema_version` 精确匹配；
2. `judge_metadata` 三个必填字段齐全，`independence_level` 在枚举内；
3. 每条 Claim 有且只有一条结果（缺失 / 重复 / 多出都报错）；
4. `verdict` 在四态内，`risk_tags` 在枚举内；
5. `evidence.fact_id` 属于该 Claim 的 `fact_refs`；
6. `evidence.quote` 在对应 Fact 原文中**逐字**出现（NFKC + 空白归一化后包含，至少 4 字符）；
7. 结论与证据一致：`SUPPORTED` 需 ≥1 条 `supports` 且 `unsupported_parts` 为空；
   `PARTIALLY_SUPPORTED` 必须写 `unsupported_parts`；`CONTRADICTED` 需 ≥1 条 `contradicts`。

第 6 条是刻意的从严：允许 Judge 转述，等于把"证据"降级成"印象"。

## 5. 判定与压制

```
CONTRADICTED > UNSUPPORTED > PARTIALLY_SUPPORTED > SUPPORTED
```

最终结论取「Judge 结论」与「确定性结论」中更严重的一个：

- Judge 判 `SUPPORTED`，但引用的是 JD 事实 → `UNSUPPORTED`
- Judge 判 `SUPPORTED`，但写了来源里没有的 40% → `PARTIALLY_SUPPORTED`
- Judge 判 `SUPPORTED`，但踩到用户否认的事实 → `CONTRADICTED`

**确定性层可以否决 Judge，Judge 不能否决确定性层。** 理由：引用是否存在、数字是否有来源是可判定事实，
语义支持是模型判断，前者的可靠性高于后者。

## 6. 四态与门禁

| verdict | 含义 | 门禁 |
|---|---|---|
| `SUPPORTED` | 所有重要主张都有证据 | `PASS`（exit 0） |
| `PARTIALLY_SUPPORTED` | 部分有依据，部分超出证据 | `REVIEW_REQUIRED`（exit 3） |
| `UNSUPPORTED` | 找不到能支持的证据 | `BLOCKED`（exit 1） |
| `CONTRADICTED` | 已有事实与之冲突 | `BLOCKED`（exit 1） |

协议错误、Claim 缺失/重复、Quote 找不到、**Judge 未执行** → `INVALID`（exit 2），
并在报告里标记 `llm_semantic_verification: NOT RUN`。没有第五种"大概没问题"。

## 7. 独立性等级

| 等级 | 含义 | 能不能叫"独立验证" |
|---|---|---|
| `separate_model` | 不同模型、独立上下文 | 可以作为独立评审记录 |
| `separate_context_same_model` / `same_model_fresh_context` | 同模型、新会话 | 不能说"不同模型验证" |
| `same_session_self_check` | 同会话自检 | **不能**，报告标 `weak_independence` |
| `unknown` | 未申报 | **不能**，按弱独立性处理 |

向云端模型发送简历或事实前必须获得用户明确授权；未授权就不执行外部传输，
按"未核验"处理，不得默认通过。

## 8. 失败处理

| 情况 | 处理 |
|---|---|
| Judge 未执行 | `INVALID` + `NOT RUN`，交付说明里单列 |
| 输出不是 JSON / 缺 `results` | `INVALID`（`E_JUDGE_JSON` / `E_OUTPUT_SCHEMA`） |
| 某条 Claim 缺结果 | `INVALID`（`E_CLAIM_MISSING`），不猜、不补 |
| Quote 在原文找不到 | `INVALID`（`E_QUOTE_NOT_FOUND`），要求 Judge 重出 |
| 结论与证据矛盾 | `INVALID`（`E_VERDICT_EVIDENCE`） |
| `PARTIALLY_SUPPORTED` | 改稿或追问；带 `risk_level=high` 时必须处理 |
| 确定性层压制 | 以压制后的结论为准，`override` 字段说明原因 |

## 9. 不能宣称的东西

- 不能说"语义核验通过 = 内容为真"。核验只回答"这句话有没有被它引用的事实支持"。
- 不能把 Judge 模型当事实认证机构，也不能把 `reason` 之外的判断过程当证据。
- 不能把同模型新会话包装成"独立模型评审"。
- 不能在 Judge 未执行时说"已检查"。
- 不能拿 Judge 结果替代背调；用户自述本身夸大时，这一层拦不住。

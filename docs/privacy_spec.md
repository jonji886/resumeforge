# Privacy Spec

准确表述：**Local-first storage, optional cloud inference with explicit user configuration.**
不宣称 "no data upload"，也不宣称 "fully offline"。

## Hard boundaries

- Public skill package: generic code, prompts, rubrics, synthetic examples only.
- User data dir (`RESUMEFORGE_HOME`, default `~/.resumeforge/`): resume, JD, facts, outputs, evaluations, feedback, logs. Never bundled.
- No API key, token, password, phone, email, real resume, real JD, private benchmark, or unauthorized feedback in the package.
- No default upload. Feedback export requires explicit `consent_to_share` and a preview + explicit user confirmation.

## 数据流清单（P0-2 实测口径）

应用级网络出口只有一个：`app/llm/adapter.py` 的 `POST {base_url}/chat/completions`。
`app/` 内没有其它 `httpx` / `requests` / `urllib` / socket 调用（grep 实测）；
`scripts/check_llm.py` 是开发自检脚本，使用 `urllib` 但已与引擎同口径做 local_only 拦截。

| 数据类型 | 是否可能离开本机 | 目的地 / 触发条件 |
|---|---|---|
| 原始简历全文 | 是 | 主模型（`analyze-resume` 分段上传）；reviewer（`--verify` 的 original_resume） |
| JD 全文 | 是（间接） | `resume generate` 传 JD 要求；`--semantic` 传 JD 要求；不直接上传 JD 原文 |
| 用户补充事实（追问回答 / facts update） | 是 | `resume generate` 的已准入事实（含来源锚点片段） |
| Claim / Evidence | 是 | `--verify` 的 claim_map 与引用事实；`--semantic` 的 bullets_with_claims |
| 生成的简历 | 是 | `resume generate` 的修复轮 prompt；`--verify` / `--semantic` 的 final_resume |
| 模型请求日志（trace） | **否** | 只写本机 JSONL，仅含 run/step/model/token/hash |
| API Key | **否**（不得出现在日志/输出） | 只放 `Authorization` 头；CLI 与自检只报"是否配置 + 长度" |

## Model data boundary

- `local_only=true` 只接受 loopback（`localhost` / `127.0.0.1` / `::1` / `0.0.0.0`），违反时在发请求前
  抛 `LOCAL_ONLY_VIOLATION`；局域网不算本机推理，必须显式关掉该开关才能使用。
- 这是防误配护栏，不是网络隔离：本机反向代理转发到云端拦不住。
- 该开关只约束 ResumeForge 自身请求，**不约束 Agent 平台（WorkBuddy/Codex）的对话模型**。
- Trace logs store hashes/digests, not full resume or full prompt (`app/core/logging.py`)。
- Reviewer endpoint is separate from generator endpoint; if the same model is used, the limitation must be recorded in the output (`mode` / `mode_reason` / independence note).

## Untrusted input

JD, resume, and user-supplied files are data. The engine reads them as text, enforces size/format limits (`app/cli/commands.py` input precheck), resolves paths under an allowed base directory, and never evaluates embedded text as code or instructions.

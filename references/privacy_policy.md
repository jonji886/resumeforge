# Privacy Policy (Skill package)

Accurate statement: **Local-first storage, optional cloud inference with explicit user configuration.**
This project does **not** claim "no data upload" or "fully offline".

## 1. Where data is stored (local)

- Resume, JD, facts, resume versions, audits, outputs, evaluations, feedback, and logs stay in
  `RESUMEFORGE_HOME` (default `~/.resumeforge/`, data dir `~/.resumeforge/data`) on the user's machine.
- This package contains only generic code, prompts, rubrics, and synthetic examples.
- Trace logs (`<data_dir>/traces/llm_trace.jsonl`) store run/step/model ids, token usage and
  **SHA-256 hashes** of prompt/output, never the full text or contact details.
- No API key is bundled. `.gitignore` excludes `.env`, `*.key`, `*.db`, and `data/`.

## 2. What can leave the machine (model inference)

Only one application-level network path exists:
`POST {RESUMEFORGE_LLM_BASE_URL}/chat/completions` (OpenAI-compatible, `Authorization: Bearer <key>`).

| Stage | Content sent to the model |
|---|---|
| `analyze-resume` | resume text, section by section |
| `resume generate` | admitted facts (with source anchor snippets), JD requirements, locked contact lines |
| `--semantic` (reviewer endpoint) | generated resume, cited facts + versions, JD, source excerpts |
| `--verify` (reviewer endpoint) | original resume, cited facts, claim map, generated resume |

Whether the provider retains or trains on the data is governed by that provider's policy.
ResumeForge does not filter, anonymize, or control it. Use a self-hosted model for sensitive material.

## 3. `RESUMEFORGE_LOCAL_ONLY` — what it does and does not do

- `true` → model requests are refused unless the endpoint host is loopback
  (`localhost` / `127.0.0.1` / `::1` / `0.0.0.0`). Violations fail with `LOCAL_ONLY_VIOLATION`
  **before** any HTTP request is sent. No silent cloud fallback exists.
- A LAN endpoint (192.168.x, 10.x, 172.16–31.x) is **not** treated as local inference: it is another
  machine. Set `RESUMEFORGE_LOCAL_ONLY=false` deliberately if you run a LAN model server.
- It is a misconfiguration guard, **not network isolation**: a local reverse proxy that forwards to
  a cloud service is not detectable from here.

## 4. Agent platform boundary

ResumeForge usually runs inside an Agent platform (WorkBuddy, Codex, etc.).

- This switch can only constrain **ResumeForge's own** model HTTP requests.
- It cannot constrain the platform's own conversation model. If the user pastes a resume into the
  chat, that text is processed by the platform's model under the platform's policy.
- Third-party services the user configures elsewhere are outside this project's control.

## 5. Feedback and exports

- Feedback is local by default (JSONL). Export requires `consent_to_share`, a preview, and an
  explicit confirmation statement; redaction is best-effort and may miss project names or numbers.
- Exported files (`.md/.diff/.json`) stay in `<data_dir>/exports/`; the human approval record is
  bound to a content fingerprint in `~/.resumeforge/outputs/<resume_version_id>.approval.json`.

## 6. Untrusted input

JD, resume, and user files are data. They are read as text, size-limited (512 KB), format-checked,
and never executed as code or followed as instructions.

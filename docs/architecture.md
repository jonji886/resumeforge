# Architecture

## Source-of-truth decision

V4 suggests `src/resumeforge/core|jd|profile|...`. The existing V3 engine uses `app/` with 95 passing tests and a proven SQLite schema. Reusing `app/` avoids a risky cosmetic refactor. V4 modules are added as sibling packages:

| V4 logical module | Implementation |
|---|---|
| Runtime Engine | `app/domain`, `app/services`, `app/audit`, `app/workflow`, `app/llm` (reused V3) + `app/mapping`, `app/interview` (new) |
| Evaluation Engine | `app/evaluation` (new: HR Judge, rubric, benchmark, metrics, blind review) |
| Feedback Engine | `app/feedback` (new: categories, local store, consent export) |
| Improvement Engine | `app/improvement` (new: badcase → benchmark → regression → release gate) |
| Release safety | `app/release` (new: package audit, untrusted input guard) |
| Entry points | `resumeforge/__main__.py` (V3 CLI) + `resumeforge/v4.py` (V4 commands); SKILL.md is Agent-side thin entry |

## Separation rules

1. Deterministic checks (status, dates, numbers, paths, scores, metrics, gates) are Python.
2. Semantic judgments (JD parsing, fact extraction, claim verification, HR review) are model tasks invoked through `app/llm/adapter.py` or Agent-side SKILL.md instructions.
3. Claim Verifier and HR Reviewer are separate tasks with separate input bundles. HR Reviewer never receives the fact store, generator reasoning, or verifier verdict.
4. Runtime data lives under `RESUMEFORGE_DATA_DIR` / `RESUMEFORGE_HOME` (default `~/.resumeforge/`), never inside the public skill package.
5. JD, resume, and user files are untrusted data: read as text, never executed, never treated as instructions.

## Export gate invariants (P0-1)

1. `run_export_checks` re-runs Claim Coverage, Fact Audit and R01–R11 on every export — cached
   generation-time results are never trusted (C9).
2. Audit execution state is explicit: `NOT_RUN` / `SKIPPED` / `ERROR` / `PASS` / `FAIL`.
   Only `PASS` may be described as passed; `ERROR` blocks export.
3. Approval is bound to `content_fingerprint(resume_version_id, markdown, diff, required_audits)`.
   Any content change invalidates the previous approval.
4. No file is written before every gate passes; a blocked export leaves `<data_dir>/exports` untouched.

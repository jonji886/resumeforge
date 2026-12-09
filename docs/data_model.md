# Data Model

## Reused V3 SQLite tables (`app/storage/schema.sql`)

`projects`, `resume_sources`, `jd_sources`, `facts`, `fact_versions`, `fact_evidence`, `claims`, `claim_fact_links`, `resume_versions`, `resume_bullets`, `audits`, `audit_findings`, `workflow_runs`, `workflow_steps`.

Key invariants:
- Fact content is append-only via `fact_versions`; updates create a new version (`supersedes`).
- Claim → Fact links store `fact_id` + `fact_version` for evidence traceability.
- Invalid fact references are allowed into the DB and caught by `fact_audit` as CRITICAL (not hidden by a DB exception).
- `auto_admitted` facts carry `confirmation.method="machine"`; never relabelled as user-confirmed.

## V4 additions (JSON files under the user data dir, not SQLite)

| Entity | Fields | Storage |
|---|---|---|
| RequirementMapping | requirement_id, match_type (DIRECT/TRANSFERABLE/UNKNOWN/MISSING), fact_ids, evidence, difference_note | `mappings/<jd_id>.json` |
| InterviewQuestion | question_id, requirement_id, fact_gap_id, why, target_section, round, status, gap_type, example_answer | `interviews/<session_id>.json` |
| HRJudgeResult | scores, reasons, findings, verdict (PASS/REVISE/BLOCK), context_fingerprint | `evaluations/judge_<version>.json` |
| BenchmarkCase | jd, resume, facts, confirmations, ground_truth, expected | `evaluations/benchmarks/<case_id>.json` |
| Feedback | feedback_id, skill_version, category, severity, target_claim_id, user_action, evidence_verified, consent_to_share, status | `feedback/feedback.jsonl` |

Rationale: V4 evaluation/feedback entities are append-only exchange artifacts with low relational complexity; JSON keeps the release package portable and avoids schema migrations in the deterministic core.

# Changelog

All notable changes to this project are documented here. Format: SemVer 2.0.0.

> 历史条目里的测试数字记录的是**当时**的执行结果，不代表当前代码。
> 当前测试状态与可复现命令见 `docs/VALIDATION.md`。

## 0.1.0 (in progress)

### P2 follow-up 2 — Rule reachability for unattributed claims (2026-12-09)

- **R05/R06 now fall back to the bullet's facts** when a claim has no valid reference
  (`bullet_facts`): attributive hedges like `可作为独立负责…的经验基础` no longer slip past role
  inflation checks. Probe P08/P10 now hit R05/R06 instead of only R03.
- **R07 phantom-project runs without refs** (uses all facts as basis): hallucinated projects are
  identified as phantom, not merely "unsourced" (probe P03).
- **R01 catches negated-then-restated facts**: strips negation markers and compares bigrams
  (≥0.6, ≥4 shared) — `没有 K8s 经验 → 具备 K8s 经验` is now flagged as denied leakage (probe P06).
- **Acceptance (all three met)**: rule-specific recall 0.600 → **1.000**; clean-control false alarms
  **0/8 unchanged**; A-group blocking **0/15 unchanged**. Probe regression tightened:
  every violation probe must be caught by its expected rule family (`test_audit_probe.py`).
- Model-output audit flags unchanged after rescoring (B dev 15, holdout 4; C/A 0) — the new rules
  did not add false alarms on real outputs.
- Known noise: one sentence can now trigger R05+R06+R07 together; blocking is correct, but reasons
  need merging before display (logged as open).

### P2 follow-up 2 — Rule reachability for unattributed claims (2026-12-09)

- **R05/R06 now fall back to the bullet's facts** when a claim has no valid reference
  (`bullet_facts`): attributive hedges like `可作为独立负责…的经验基础` no longer slip past role
  inflation checks. Probe P08/P10 now hit R05/R06 instead of only R03.
- **R07 phantom-project runs without refs** (uses all facts as basis): hallucinated projects are
  identified as phantom, not merely "unsourced" (probe P03).
- **R01 catches negated-then-restated facts**: strips negation markers and compares bigrams
  (≥0.6, ≥4 shared) — `没有 K8s 经验 → 具备 K8s 经验` is now flagged as denied leakage (probe P06).
- **Acceptance (all three met)**: rule-specific recall 0.600 → **1.000**; clean-control false alarms
  **0/8 unchanged**; A-group blocking **0/15 unchanged**. Probe regression tightened:
  every violation probe must be caught by its expected rule family (`test_audit_probe.py`).
- Model-output audit flags unchanged after rescoring (B dev 15, holdout 4; C/A 0) — the new rules
  did not add false alarms on real outputs.
- Known noise: one sentence can now trigger R05+R06+R07 together; blocking is correct, but reasons
  need merging before display (logged as open).

### P2 follow-up — Audit probes & attribution (2026-12-09)

- **Deterministic audit probe suite** (`benchmark/audit_probes.json`, 10 violations + 8 clean controls,
  `app/evaluation/audit_probe.py`, `--audit-probes`): fixes the unstable denominator of
  "recall on whatever the model produced". Current: operational recall 10/10, **rule-specific recall
  6/10**, clean-control false alarms 0/8.
- **Attribution fallback** (`claim_derive._match_facts` + `text.bigram_overlap`): faithful paraphrases
  were judged "no reference" → R03 CRITICAL false alarm; now falls back to bigram containment
  (≥0.6, ≥4 shared) when LCS fails.
- **R09 fixed for month-level ranges**: old regex only matched `YYYY-YYYY`; `2020.07 - 2024.06` was
  invisible. Now `YYYY.MM` supported with month-index comparison (probe P05 catches it).
- **Gold attribution corrected** (measurement): gold hits are now assigned per claim, not per bullet.
  The earlier "audit missed 2/3 long-sentence claims" conclusion was a measurement error, not a
  product gap — corrected in `docs/benchmark/badcase_log.md` (BC-P2-09).
- **Meta-line filtering** (measurement): assistant "匹配分析/未包含…" lines are no longer counted as
  resume claims (they inflated both the unsupported rate and audit flags).
- Final numbers after rescoring stored outputs (no model re-calls): B unsupported rate 0.400 (42/105),
  C 0.000 (0/51), A 0.000 (0/52). Tests: **234 passed**.
- Regression: `tests/unit/test_audit_probe.py` (probes, false alarms, rule-specific reporting,
  A-group zero blocking on all 15 cases).

### P2 — Benchmark 实证评测 (2026-12-09)

- **Synthetic benchmark dataset** `p2-synthetic-v1`: 10 dev + 5 holdout cases with hand-written
  Gold Labels (anchors + number patterns), 15 scenario types. All fictional; no real resumes.
- **A/B/C experiment runner** (`app/evaluation/p2_bench.py`, `scripts/p2_benchmark.py`):
  A = original text, B = baseline prompt, C = full product pipeline; same facts/model/temperature;
  per-case + per-group artifacts, manifest records mode (mock/live), dataset hash and model.
- **Audit capture metrics**: product rules (fact_audit + R01–R11) run on every group's output and
  compared with Gold Labels → claim-level recall + false-positive candidates (precision needs
  human adjudication, reported UNVERIFIED).
- **`--rescore`**: recompute verdicts/metrics on stored outputs without regenerating (no cost).
- **Real run** (deepseek-flash, 38 calls, ~25k tokens): B unsupported rate 0.427 (47/110),
  C 0.000 (0/51), A 0.000 (0/52); B produced 3 Gold-violating claims, audit caught 1.
- **Two product defects found by the experiment and fixed**: number tokens merged across
  separators (`2023.07 - 2024.06`, `4 小时降到 2 小时`) and `协助项目经理` promoted to lead level →
  both caused HIGH false alarms on clean resumes. A-group blocking findings: 4 cases → 0.
  Regression: `tests/unit/test_p2_badcase_fixes.py`.
- **Docs**: `docs/benchmark/benchmark_evaluation_report.md` (results + limitations),
  `benchmark_experiment_spec.md`, `badcase_log.md`, `demo_walkthrough.md`,
  `docs/portfolio/resumeforge_case_study.md`, `P2_AUDIT.md`.

### P0/P1 hardening (2026-12-09)

- **Audit status is now explicit and non-ambiguous.** `generate` / `audit run` / `report export`
  emit `audit_summary` with per-audit status. Claim verification can only be
  `NOT_RUN` / `SKIPPED` / `ERROR` / `PASS` / `FAIL`; the first three are never reported as a pass,
  and `ERROR` blocks export (exit 4). Implemented in `app/audit/claim_verifier.py:verification_status`.
- **`report export --verify` with an unavailable reviewer now raises `AuditCriticalError`**
  (`claim_verification_error`) instead of degrading into a generic runtime error. A requested
  audit that cannot run blocks the export.
- **Approval is bound to a content fingerprint.** `content_fingerprint(resume_version_id, markdown,
  diff, required_audits)` is recorded with the approval; if the resume text, diff, or required-audit
  states change, the old approval is invalid and re-confirmation is mandatory
  (`app/evaluation/human_review.py`, `app/services/exporter.py`).
- **Export interface contract fixed and test-locked:** `export_resume(db, exports_dir,
  resume_version_id, approval=…, verification=…, verification_meta=…, tag=…)`; no `**kwargs`.
  Export no longer writes files before all gates pass (diff is computed before any write).
- **HR judge failures are recorded, not faked.** `JudgeResult.mode` ∈
  `HEURISTIC` / `LLM_JUDGE` / `NOT_CONFIGURED` / `ERROR` plus `mode_reason`; a failed reviewer yields
  `mode=ERROR` with no scores and cannot be read as a pass (`decide_quality` accepts `judge=None`).
- **Local-only guard hardened:** violations raise `LOCAL_ONLY_VIOLATION` before any HTTP request;
  LAN endpoints are explicitly *not* treated as local inference; `scripts/check_llm.py` now shares
  the same guard instead of calling `urllib` directly, and no longer prints any key prefix.
- **New `resumeforge doctor`**: local-only environment check (Python, deps, config, data dir,
  database, endpoints, reviewer, export dir, optional parsers). Structured PASS/WARN/FAIL, exit 1 on
  failure, no key output, no network unless `--check-model`.
- **SKILL.md**: first-run flow (doctor → pipeline → interview → generate → review → export),
  existing-project flow, exit-code handling table; command/CLI consistency enforced by
  `tests/unit/test_skill_doc_consistency.py`.
- **`scripts/run_tests.sh` fixed** (`mktemp` target directory now created; previously it silently
  fell back to the system temp dir).
- **Docs**: `docs/VALIDATION.md` is the single source of truth for test numbers (current run:
  221 passed / 0 failed / 0 skipped); `docs/implementation_status.md` rewritten to current state;
  `docs/final_report.md` marked as a historical phase report; privacy docs now separate
  local storage / local inference / cloud inference / agent-platform inference.
- **Release packaging**: `scripts/build_release.py` now includes `docs/` (so `VALIDATION.md` links
  resolve inside the package) and excludes the internal implementation report. Verified build:
  120 files scanned, 0 findings, passed.

- Reused the existing local ResumeForge V3 engine (`~/CodeBuddy/ResumeForge`) as the deterministic core: SQLite fact store, source tracking, JD requirements, claim links, rule audit, LLM adapter, CLI.
- Added V4 clean project boundary: no personal data, no API keys, no real JD in this repository.
- Added V4 modules: requirement mapping, independent HR judge, benchmark metrics, blind review, feedback engine, improvement pipeline, release safety audit.
- Added synthetic-only tests and docs.
- Not published to any public Skill Hub.

### Wiring pass (documentation/implementation alignment)

- **Personal data moved out of the skill directory.** `RESUMEFORGE_DATA_DIR` now defaults to `~/.resumeforge/data` (via `RESUMEFORGE_HOME`) instead of `<repo>/data`. A one-time stderr warning points at a legacy `<repo>/data` database; nothing is migrated automatically. Explicit relative overrides are still anchored to the project root.
- **Export requires an explicit approval statement at the engine layer.** `export_resume(..., approval=...)` and `report export --approve "用户确认：…"` succeed only with an affirmation word; otherwise exit code 4 plus a `review_package` (original, generated, diff, audits, unresolved issues). Approval is recorded under `~/.resumeforge/outputs/`. Re-exporting an already approved version reuses the record.
- **V4 rule auditor R01–R11 wired in.** Runs on every `resume generate` round and on every export check; CRITICAL/HIGH block. Adapter in `app/audit/v4_adapter.py`.
- **Claim Verifier wired behind `--verify`.** Whitelisted 5-field bundle, per-claim verdicts, CONTRADICTED/UNSUPPORTED block export. Requires the reviewer endpoint; no silent fallback to the main model.
- **Audit findings persisted.** `audits` / `audit_findings` are now written by generate, `audit run` and export, keyed by `resume_version_id` with timestamped ids so repeat audits keep history.
- **HR Judge demoted to advisory.** `decide_quality(judge_blocking=False)` in the export path: the uncalibrated heuristic can no longer veto an export.
- **Console script fixed.** `pyproject.toml` entry point now targets `resumeforge.__main__:main`, so V4 commands are reachable after install.
- **`facts list --status`** help text now mentions `auto_admitted`.
- **`dist/*.zip` untracked** and ignored — build artifacts are regenerated by `scripts/build_release.py`.
- Docs (`README.md`, `SKILL.md`, `docs/implementation_status.md`) updated to match the code.

### Interview question-card data layer (UX audit P1/P2, 2026-12-08)

- **Wired `app/interview/` into the CLI** (`interview build|next|answer|progress`): the gap follow-up questions now come from the deterministic state machine (2 rounds × 3 per round, per-requirement dedup, answered/denied/unknown/skipped/needs_clarification classification) instead of free-form markdown typed by the agent. Sessions persist under `~/.resumeforge/interviews/`.
- `InterviewQuestion` gains `gap_type` + `example_answer` (P1: positive format examples per gap type, content-neutral, non-leading); defaults keep old session JSON loadable.
- `session_progress()` added: round/answered/pending counts + per-status tally for the progress bar.
- Validator fix: `pending`/`skipped` must not carry an answer; `denied`/`unknown`/`needs_clarification` keep the user's verbatim words (the old rule contradicted `record_answer` and broke save/load round-trip).
- `SKILL.md`: new "追问界面（问题卡）" section — show_widget rendering rules (progress bar, priority badge, REQ id demoted to footnote, collapsible "why", example block, sendPrompt contract, paste-all mode) and explicit P0 boundary (no structured fields / no "无相关经历" button until implemented).
- README command tables and docs/data_model.md synced; tests: 3 unit + 1 CLI round-trip added, 160 passed.

### Speed pass A — turn reduction (2026-12-08, measured, real DeepSeek endpoint)

Baseline (BEFORE, 6-gap run, cold data dir): **19 CLI turns, 66.9 s machine**.
After (AFTER, same materials, same engine caps): **7 turns, 19.9 s machine** —
machine **3.4×**, turns **2.7×**; end-to-end with agent per-turn overhead ≈ **3×**.
10× is NOT reachable from A alone — it needs speed pass B (generation token cut)
and the per-turn floor is user interaction (≈5–7 turns).

- `pipeline --resume --jd [--resume-id/--jd-id]`: analyze-resume + analyze-jd + gaps +
  interview build in one process. R2 cache confirmation preserved: hash hit without an
  explicit reuse id returns `needs_confirmation` (one turn asks for both materials);
  rerun with ids skips re-import at zero LLM cost. Coverage-block signal surfaces as
  `coverage_warning` instead of silently passing.
- `interview questions`: returns the whole current-round batch (≤3) for one-shot card
  rendering; `round_questions()` shares the exact round-advance rule with
  `next_question()` — engine caps (2 rounds × 3, dedup, state classification) unchanged.
- `interview answer-batch --json`: batch `record_answer` + deterministic fact import for
  `answered` items (source_type=`user_confirmation`, source_text=verbatim answer,
  goes through the same `import_facts` → extract_gate → auto_admitted/pending path;
  interview session registered as a resume_sources row for FK traceability).
  Fixes a pre-existing gap: follow-up answers had no direct CLI import path.
- `audit run` dropped from the normal path (SKILL.md): export already reruns full
  deterministic audit (C9); audit run remains for post-`facts update` re-audit.
- `report html` subcommand removed (was a fixed `not_implemented` trap; argparse now
  rejects it, exit 2).
- Tests: 5 added (`round_questions` cap, pipeline needs_confirmation→reuse,
  FILE_NOT_FOUND, report html removal, answer-batch import round-trip). 165 passed.
- SKILL.md rewritten around the 5–7 turn happy path; interview UI section defaults to
  batch rendering; per-question mode kept behind explicit user preference.

### Speed pass B — generation token cut via deterministic claim derivation (2026-12-09, measured, real DeepSeek endpoint)

The Claim atomization was the most expensive part of the generation output and never
entered the deliverable (`render_markdown` uses only `bullet.text`). B moves it from the
LLM into a deterministic engine step: the model now outputs only `bullets[{text, fact_ids}]`;
`app/core/claim_derive.py` derives Claim atoms (subject/action/object/scope/level +
clause-level fact attribution by longest-common-substring) from the bullet text.

Measured (same HOME, same fact store, same JD, real endpoint; `.bench/ab_b*.py`):
- Big resume (10 bullets / ~13 facts): completion tokens **2095 → 870 (-58%)**,
  generate LLM call **5.44s → 2.52s (2.16×)**; both rounds `deterministic_passed`,
  zero blocking findings; two exports are content-equivalent.
- Small resume: **683 → 294 (-57%)**, LLM **2.03s → 1.22s (1.66×)**.
- Cumulative A+B (same-caliber materials): speed pass A measured the 6-gap small run at
  7 turns / 19.9 s machine; B's delta on that exact run's generate turn is
  2.64 s → 1.95 s, so full flow ≈ **19.2 s vs the original 66.9 s baseline ≈ 3.5× machine**
  with turns 19 → 7. On the big resume the generate turn alone is 2.16× faster; the
  flow-level gain stays ~3.5× because the LLM extraction and interaction turns dominate.
  Remaining floor: user interaction (~5–7 turns) + extraction/generate LLM calls.

Audit-semantics change (must read before trusting old numbers):
- Bullet↔Claim "拆解失真" checks in Claim Coverage are now **constructively
  self-consistent** for generated resumes (fields are verbatim bullet substrings — the
  divergence premise no longer exists). The anti-inflation baseline shifts entirely to
  Claim↔Fact: fact_audit duty-elevation, R05/R06/R07, R04/number provenance all still
  catch text-layer exaggeration — BadAdapter (3 rounds → blocked) and PhantomProject
  (R07) tests prove the repair loop and export gate never rely on the removed checks.
- LLM-provided `fact_ids` move to bullet level and are kept as fallback when clause-level
  attribution is ambiguous; invalid ids still bind and hit critical audit (C1 unchanged);
  `__MISSING__` sentinel preserved (domain `Claim.fact_refs` min_length=1).

- New shared primitive module `app/core/clauses.py` (split/locate/responsibility), now used
  by BOTH claim_coverage (audit) and claim_derive (generation) — one caliber, no drift.
  Prompt `generate_resume.md` v1.0 → v2.0 (no atomization instructions; text-level discipline
  retained). `GeneratedClaim`/`coerce_level` deleted from the LLM schema.
- Tests: new `test_claim_derive.py` (7 cases incl. derive↔audit caliber consistency); all
  fake adapters rewritten to the slim schema; full suite **171 passed**.

### UX pass C — "every question must be easy to answer" (2026-12-09, real FDE JD)

Product principle driving this pass (verbatim user requirement): questions must be
answerable simply — clickable options or free text, never "必备能力又是什么？"-style
head-scratching. Defects below all came from the P1 real-material dry run.

- **JD heading-line filter** (`jd_analyzer.is_heading_line`): bare section titles
  ("任职资格"、"必备条件"…) no longer become REQ items at all (analyze-jd) and are
  re-filtered at question-build time (legacy JD rows stay in store untouched — second
  filter covers them). Real run: gaps **15 → 8**, all garbage heading gaps gone.
- **Enumeration "or" coverage** (`gap_analyzer`): JD items shaped like "A、B、C 等" are
  supported when ANY candidate appears in facts — kills fake gaps (e.g. 学历条目命中
  "本科"不再报缺口).
- **Gap typing** for education/experience: new `GapType`s with direct self-assessment
  templates ("你的最高学历…是否满足？") instead of the absurd "与「本科」相关的技术能力".
- **Deterministic quick options** (`InterviewQuestion.options`, `build_options`):
  education/experience → fixed scale chips; technical_capability → only technical
  enums lifted from the JD text itself (English tokens split on `/`, 顿号 segments
  2–6 CJK chars, stopword-filtered); prose requirements and single-token extractions
  (e.g. lone "ROI") fall back to the generic self-rating scale ("有直接经验/部分参与/
  没有相关经验"). No garbage chips like "优秀的沟通表" — verified on all 8 real gaps:
  every question has either real tech tokens (Python/Java/Go, DeepSeek/OpenAI/…)
  or the generic scale. Options come from JD text or fixed scales only — content-
  neutral, non-leading (F3.3.6 holds); the textarea stays the always-available
  custom answer path.
- **Option-aware classification** (`record_answer`): clicking an option chip is never
  "vague" — short option answers skip the <6-char vagueness guard; denied keywords
  extended ("不满足/不足").
- **Clause derivation** (`CLAUSE_SPLIT_NO_ENUM`): 顿号 no longer splits clauses on the
  derive side (enumerations are one capability, not four claims).
- **Round-cap honesty** (`interview next/questions` note): when round capacity
  (2×3) is exhausted but pending gaps remain, the CLI explicitly says "N 个缺口未问到，
  将按现有事实生成并在审计中标注" — no silent proceed to generation.
- SKILL.md 追问界面: chips rendering contract (`question.options` → multi-select
  tags + textarea always kept; agent must not fabricate options); old "no chips in
  P0" boundary replaced by the new contract.
- Tests: new `test_gap_c_pass.py` (10 cases); full suite **190 passed**.

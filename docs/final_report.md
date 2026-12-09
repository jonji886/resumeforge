# ResumeForge V4 — Final Development Report

> **历史文档（2026-12-08 阶段报告）。** 其中的测试数字（154）与能力描述反映当时的代码，
> 不是当前状态。当前实现状态见 `docs/implementation_status.md`；测试数字的唯一来源是
> `docs/VALIDATION.md`（由实际执行得出，当前为 220 passed）。本文件仅保留作阶段性验收记录。

Date: 2026-12-08 · Version: 0.1.0 · Status: **release package ready, not published**

## 1. Implementation Summary

All six phases were implemented. The existing V3 engine at `~/CodeBuddy/ResumeForge` was inspected and reused (source only); it was not rebuilt from scratch.

| Phase | Delivered |
|---|---|
| 0 | Clean project at `~/.workbuddy/skills/resumeforge`; source-only reuse; `RESUMEFORGE_HOME` isolation; official Skill spec verified; baseline 95 tests passed |
| 1 | Fact store/versions/sources/JD parser (reused); requirement mapping DIRECT/TRANSFERABLE/UNKNOWN/MISSING with P0/P1/P2; path-traversal guard |
| 2 | Interview state machine (one question, 2 rounds × 3, no self-fill); `claim_map.json`; V3 generator (2-round repair) and deterministic diff |
| 3 | 11 deterministic audit rules; isolated Claim Verifier with 4 verdicts; 8 required synthetic safety cases |
| 4 | Isolated HR Judge (6 weighted dimensions, deterministic ATS override); PASS/REVISE/BLOCK; gate where facts override scores; 2-round repair; mandatory human approval |
| 5 | Benchmark cases + metrics (N/A when missing); baseline ChatGPT prompt; randomized blind X/Y; six feedback categories with consent export; badcase → regression → release gate |
| 6 | V4 CLI; optional DOCX/PDF parsing with explicit fallback; security audit; JSON Schemas; synthetic examples; official package validation and zip |

## 2. Architecture

Four logically independent engines: Runtime (`app/domain`, `app/services`, `app/audit`, `app/workflow`, `app/mapping`, `app/interview`, `app/generation`), Evaluation (`app/evaluation`), Feedback (`app/feedback`), Improvement (`app/improvement`). Release safety lives in `app/release`. `resumeforge/__main__.py` dispatches V3 commands and V4 commands. SKILL.md is the thin Agent-side entry; Python owns all deterministic logic. The suggested `src/resumeforge/...` layout was replaced with the proven `app/` package to preserve 95 working tests; this deviation is documented in `docs/architecture.md`.

Judge isolation: HR Judge receives only `{jd, resume}` plus a deterministic ATS extraction result. Claim Verifier receives only five whitelisted fields. Neither sees fact-store internals, generator reasoning, or the other's verdict.

## 3. Test Results

Actual final command: `TMPDIR=<fresh mktemp> .venv/bin/python -m pytest -q`

| Metric | Count |
|---|---:|
| Total | 154 |
| Passed | 154 |
| Failed | 0 |
| Skipped / not executed | 0 |

Coverage includes: fact state transitions, source/fact links, requirement mapping, UNKNOWN vs MISSING, DENIED blocking, claim-evidence mapping, company/date/number rules, Judge schema validation, PASS/REVISE/BLOCK transitions, two-round repair cap, benchmark metric computation, feedback classification, consented export, private-package isolation, path safety, and untrusted input handling. All model-dependent tests use deterministic fakes; no live API call was made.

## 4. Evaluation Capability

```bash
PYTHONPATH=scripts .venv/bin/python -m resumeforge judge --jd examples/synthetic/jd.md --resume examples/synthetic/resume.md
PYTHONPATH=scripts .venv/bin/python -m resumeforge benchmark-add --case examples/synthetic/benchmark_case.json
PYTHONPATH=scripts .venv/bin/python -m resumeforge benchmark-metrics --results <results.json>
PYTHONPATH=scripts .venv/bin/python -m resumeforge blind-prepare --pair-id P1 --rf <rf.md> --other <other.md>
PYTHONPATH=scripts .venv/bin/python -m resumeforge blind-review --pair-id P1 --winner X --reason "..."
```

Measured synthetic example (offline judge, not a real HR result): weighted total 3.25, verdict REVISE, ATS readability 5/5 from deterministic extraction. Metrics compute unsupported claim rate, contradicted count, denied leakage, P0/P1 evidence coverage, blind preference, judge-human agreement, cost and timing; missing fields are reported as `N/A`, never zero. External ChatGPT/other-skill results are imported through `import_external_result` / `benchmark-add` as data — no product API was accessed.

## 5. Feedback Capability

`app/feedback/engine.py` records six categories and separates `personal_preference` from `product_defect`. Records are local JSONL. `feedback-export-preview` shows exactly what would be shared and excludes records without `consent_to_share`; `feedback-export-confirm --statement "我确认导出"` is required before any file is written. Redaction is best-effort and the disclosure explicitly warns that project names and business numbers may remain. `app/improvement/pipeline.py` turns a feedback record into a badcase, attaches a synthetic benchmark case, generates a regression-test skeleton, and gates release on problem / reproduction / fix note / passing regression test. No public skill rule is changed automatically. A concrete regression test exists at `tests/regression/test_number_fabrication_badcase.py`.

## 6. Privacy & Security

- Package contains generic code, prompts, rubrics, schemas, and synthetic examples only. No resume, real JD, real feedback, private benchmark, API key, or personal data.
- Final security scan: 104 files, 0 findings. Explicit regex check for the user's real phone/email and key patterns: 0 matches.
- Verified absent from the zip: `data/`, `tests/`, `docs/`, `.env`, `*.key`, `*.db`, the V3 PRD, and all baseline resume files.
- `RESUMEFORGE_HOME` defaults to `~/.resumeforge/`; `safe_user_path` blocks absolute and `..` traversal for V4 artifacts.
- JD/resume/user files are read as text, size-limited, never executed as instructions. Image input returns an explicit "use Agent vision" error rather than pretending OCR.
- No upload path exists. No network call occurs in offline commands — verified with `socket.socket.connect` patched to raise; command still exited 0.

## 7. Known Limitations

1. **No live model evaluation.** HR Judge default is a deterministic heuristic, explicitly labelled as not a calibrated HR review. Semantic auditor requires a separately configured reviewer endpoint; no such endpoint was called here.
2. **DOCX/PDF extraction unverified.** `pypdf` and `python-docx` could not be installed in this environment (pip was terminated); the code path was tested only for the loud "dependency missing → convert to Markdown/TXT" error. Optional requirements are bundled.
3. **Images are not OCR'd.** The Agent must read the image with native vision and pass text via `--text`.
4. **Export formats.** Only Markdown + JSON + diff are produced. DOCX/PDF export is not implemented.
5. **Human approval is a recorded flag**, not a cryptographic signature; the Agent must enforce it in the conversation.
6. **Fact admission semantics.** V3 `auto_admitted` means "consistent with source text", not verified truth. It must never be presented as user confirmation.
7. Initial judge thresholds (3.7 / min 3) are engineering defaults, not HR-calibrated.
8. Sandbox pytest temp bug requires a fresh `TMPDIR` per run; documented, not a product defect.

## 8. How to Use

```bash
# 1. install
cd ~/.workbuddy/skills/resumeforge
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export RESUMEFORGE_HOME="$HOME/.resumeforge" RESUMEFORGE_DATA_DIR="$HOME/.resumeforge/data"
# 2. check (must be done before generation)
PYTHONPATH=scripts .venv/bin/python -m resumeforge status
# 3. import materials
PYTHONPATH=scripts .venv/bin/python -m resumeforge analyze-resume examples/synthetic/resume.md
PYTHONPATH=scripts .venv/bin/python -m resumeforge analyze-jd examples/synthetic/jd.md
# 4. gaps → answer in conversation → update facts → generate → audit
PYTHONPATH=scripts .venv/bin/python -m resumeforge gaps --jd <jd_id>
PYTHONPATH=scripts .venv/bin/python -m resumeforge facts update <fact_id> --content "..." --note "用户口述依据"
PYTHONPATH=scripts .venv/bin/python -m resumeforge resume generate --jd <jd_id>
PYTHONPATH=scripts .venv/bin/python -m resumeforge judge --jd examples/synthetic/jd.md --resume <exported.md>
# 5. human review, then explicit confirmation, then export
PYTHONPATH=scripts .venv/bin/python -m resumeforge report export <resume_version_id>
```

For a Skill install: install `dist/resumeforge.zip` through WorkBuddy's skill mechanism, then follow `SKILL.md` in the installed directory.

## 9. Skill Hub Release

- Package: `~/.workbuddy/skills/resumeforge/dist/resumeforge.zip` (104 files, 132 KB range).
- Validated with WorkBuddy's official `skill-creator/scripts/package_skill.py` — validation and packaging succeeded.
- Install test: unzipped into a fresh temp directory; `status` returned `rf-cli/2`, `judge` returned `rf-v4-cli/1` with verdict `REVISE`; zip integrity `No errors detected`.
- **Not published.** No upload to any public Skill Hub was performed; publication requires explicit user authorization.

## 10. Next Steps

Only work with a concrete payoff:

1. Configure a real independent reviewer endpoint and replace the offline heuristic judge; then calibrate thresholds on real HR decisions.
2. Install `pypdf` / `python-docx` in a normal environment and verify DOCX/PDF extraction end to end.
3. Run the synthetic benchmark with real model calls (with the user's authorization) to obtain actual metrics; do not fill numbers by hand.
4. After the user authorizes publication, publish the validated zip and monitor feedback for badcases.

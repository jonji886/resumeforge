# Workflow

1. **status** — check readiness and blockers before any generation.
2. **analyze-resume** — parse resume, deterministic extraction gate, source-bound facts.
3. **analyze-jd** — parse JD, classify requirements P0/P1/P2.
4. **map** — JD requirement → candidate fact → evidence (DIRECT / TRANSFERABLE / UNKNOWN / MISSING).
5. **gaps / interview** — one question at a time, max 2 rounds × 3 questions; no self-filling.
6. **resume generate** — generate customized resume + claim map; original resume untouched.
7. **audit** — rule auditor + claim verifier (isolated) + HR reviewer (isolated).
8. **repair** — max 2 rounds; re-run full audit after every repair.
9. **human review** — show original, generated, diff, audits, unresolved issues; wait for explicit approval.
10. **export** — Markdown mandatory; DOCX/PDF only if the environment has a reliable converter. Blocked unless audits pass and human approval is recorded.
11. **feedback** — classify, store locally, optional consented export; badcases feed regression tests.

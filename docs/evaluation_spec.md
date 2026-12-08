# Evaluation Spec

## HR Judge rubric (initial, engineering thresholds — NOT HR-calibrated)

| Dimension | Weight |
|---|---:|
| JD Relevance | 25% |
| Evidence Coverage | 25% |
| Recruiter Scanability | 20% |
| Clarity | 15% |
| Conciseness | 10% |
| ATS Readability | 5% |

Each dimension: 1–5. Weighted total is reported for information; it is NOT the sole pass condition.

## Verdicts

- **PASS**: fact audit clean, no CRITICAL/HIGH findings, HR judge meets configured threshold, no unresolved important issue.
- **REVISE**: fixable relevance/clarity/emphasis issue or non-severe fact issue.
- **BLOCK**: severe contradiction, unverifiable key claim, or major fact conflict. Cannot be offset by high scores elsewhere.

ATS readability combines LLM judgment with deterministic text-extraction checks (section headings, bullet structure, plain-text readability).

## Benchmark metrics

| Metric | Definition |
|---|---|
| Unsupported Claim Rate | unsupported factual claims / all factual claims |
| Contradicted Claim Count | count of claims contradicting known facts |
| Denied Fact Leakage Rate | denied facts reappearing / all denied facts |
| JD Evidence Coverage (P0/P1) | requirements with real supporting evidence / core requirements, per priority |
| HR Blind Preference Rate | wins / valid pairwise comparisons (ties separate) |
| Judge-Human Agreement | matching verdicts / valid comparisons |
| Modification cost | fact corrections, substantive edits, preference edits, review time |
| Cost/efficiency | model calls, API cost, user time, generation time, repair rounds; N/A when unavailable |

No benchmark numbers are invented. All values come from case files or measured runs.

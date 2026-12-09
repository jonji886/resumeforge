# Testing Strategy

## Running tests

```bash
cd <project root>
bash scripts/run_tests.sh
```

The script creates a **fresh** `TMPDIR` per run: pytest's temp-path broker fails with `EEXIST` when
the temp root already exists from a prior run. Reusing a temp root produces setup errors for every
test — that is an environment artifact, not a code failure. In a normal environment plain `pytest` works.

Current counts and results live in `docs/VALIDATION.md` (source of truth, from an actual run).

## Layers

| Layer | Location | Data |
|---|---|---|
| Unit | `tests/unit/` | synthetic only |
| Integration | `tests/integration/` | synthetic files in `tmp_path`; includes the full pipeline → export flow |
| Regression | `tests/regression/` | synthetic badcases |
| V3 reuse | copied `tests/unit/` | sanitized synthetic contacts |

## Constraints

- No live API calls in the test suite. Model-dependent code uses fakes/stubs.
- No personal data, real JD, real resume, or real feedback in tests.
- Tests for deterministic rules (facts, dates, numbers, status, paths) must not depend on LLM.
- Counts reported in any document must come from an actual pytest run, never estimated or copied
  from an older report.
- Gate behaviour is tested from the failure side too: missing approval, stale approval fingerprint,
  `NOT_RUN`/`ERROR` verification states, and mid-flow failures must all leave no export file.

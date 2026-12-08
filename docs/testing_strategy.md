# Testing Strategy

## Running tests

```bash
cd <project root>
RUNTMP=$(mktemp -d ../.pytesttmp/runtest.XXXXXX)
TMPDIR="$RUNTMP" .venv/bin/python -m pytest -q
```

A **fresh** `TMPDIR` must be created per run in this sandbox: pytest's temp-path broker fails with `EEXIST` when the temp root already exists from a prior run. Reusing a temp root produces setup errors for every test — that is an environment artifact, not a code failure. In a normal environment plain `pytest` works.

## Layers

| Layer | Location | Data |
|---|---|---|
| Unit | `tests/unit/` | synthetic only |
| Integration | `tests/integration/` | synthetic files in `tmp_path` |
| Regression | `tests/regression/` | synthetic badcases |
| V3 reuse | copied `tests/unit/` | sanitized synthetic contacts |

## Constraints

- No live API calls in the test suite. Model-dependent code uses fakes/stubs.
- No personal data, real JD, real resume, or real feedback in tests.
- Tests for deterministic rules (facts, dates, numbers, status, paths) must not depend on LLM.
- Counts reported in `implementation_status.md` must come from an actual pytest run, never estimated.

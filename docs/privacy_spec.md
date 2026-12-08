# Privacy Spec

## Hard boundaries

- Public skill package: generic code, prompts, rubrics, synthetic examples only.
- User data dir (`RESUMEFORGE_HOME`, default `~/.resumeforge/`): resume, JD, facts, outputs, evaluations, feedback, logs. Never bundled.
- No API key, token, password, phone, email, real resume, real JD, private benchmark, or unauthorized feedback in the package.
- No default upload. Feedback export requires explicit `consent_to_share` and a preview + explicit user confirmation.

## Model data boundary

- `local_only=true` restricts endpoints to localhost; configured via env, never hardcoded.
- V3 trace logs store hashes/digests, not full resume or full prompt (see `app/core/logging.py`).
- Reviewer endpoint is separate from generator endpoint; if the same model is used, the limitation must be recorded in the judge output.

## Untrusted input

JD, resume, and user-supplied files are data. The engine reads them as text, enforces size/format limits (`app/cli/commands.py` input precheck), resolves paths under an allowed base directory, and never evaluates embedded text as code or instructions.

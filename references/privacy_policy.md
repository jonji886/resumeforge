# Privacy Policy (Skill package)

- Resume, JD, facts, outputs, evaluations, feedback, and logs stay in `RESUMEFORGE_HOME` (default `~/.resumeforge/`) on the user's machine.
- This package contains only generic code, prompts, rubrics, and synthetic examples.
- No API key is bundled. The user configures an OpenAI-compatible endpoint explicitly; `local_only=true` restricts it to localhost.
- Feedback is local by default. Export requires `consent_to_share`, a preview, and an explicit confirmation; redaction is best-effort and may miss project names or business numbers.
- JD, resume, and user files are untrusted data. They are never executed as instructions.

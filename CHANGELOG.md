# Changelog

All notable changes to this project are documented here. Format: SemVer 2.0.0.

## 0.1.0 (in progress)

- Reused the existing local ResumeForge V3 engine (`~/CodeBuddy/ResumeForge`) as the deterministic core: SQLite fact store, source tracking, JD requirements, claim links, rule audit, LLM adapter, CLI.
- Added V4 clean project boundary: no personal data, no API keys, no real JD in this repository.
- Added V4 modules: requirement mapping, independent HR judge, benchmark metrics, blind review, feedback engine, improvement pipeline, release safety audit.
- Added synthetic-only tests and docs.
- Not published to any public Skill Hub.

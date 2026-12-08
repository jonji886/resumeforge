-- ResumeForge 建表脚本（PRD 6.3）
-- 历史记录只增不删；删除用 is_archived 软删除标记。

CREATE TABLE IF NOT EXISTS projects (
    project_id   TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resume_sources (
    source_id    TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(project_id),
    file_name    TEXT NOT NULL,
    file_type    TEXT NOT NULL,
    raw_text     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    is_archived  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jd_sources (
    jd_id        TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(project_id),
    file_name    TEXT,
    raw_text     TEXT NOT NULL,
    requirements TEXT NOT NULL DEFAULT '[]',
    created_at   TEXT NOT NULL,
    is_archived  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS facts (
    fact_id         TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(project_id),
    source_id       TEXT NOT NULL REFERENCES resume_sources(source_id),
    current_version INTEGER NOT NULL CHECK (current_version > 0),
    category        TEXT NOT NULL,
    status          TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    is_archived     INTEGER NOT NULL DEFAULT 0,
    UNIQUE (fact_id, current_version)
);

-- 事实内容只在这里以新版本追加，禁止 UPDATE content（C3）
CREATE TABLE IF NOT EXISTS fact_versions (
    fact_id                   TEXT NOT NULL,
    version                   INTEGER NOT NULL CHECK (version > 0),
    supersedes                INTEGER,
    content                   TEXT NOT NULL,
    status                    TEXT NOT NULL,
    source_type               TEXT NOT NULL,
    source_text               TEXT NOT NULL,
    source_span               TEXT,
    evidence_refs             TEXT NOT NULL DEFAULT '[]',
    confidence                REAL,
    confirmation_method       TEXT,
    confirmed_at              TEXT,
    confirmed_content_version INTEGER,
    created_at                TEXT NOT NULL,
    PRIMARY KEY (fact_id, version),
    FOREIGN KEY (fact_id) REFERENCES facts(fact_id),
    FOREIGN KEY (fact_id, supersedes) REFERENCES fact_versions(fact_id, version)
);

CREATE TABLE IF NOT EXISTS fact_evidence (
    evidence_id  TEXT PRIMARY KEY,
    fact_id      TEXT NOT NULL,
    version      INTEGER NOT NULL,
    evidence_ref TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    UNIQUE (fact_id, version, evidence_ref),
    FOREIGN KEY (fact_id, version) REFERENCES fact_versions(fact_id, version)
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id             TEXT PRIMARY KEY,
    bullet_id            TEXT NOT NULL,
    subject              TEXT NOT NULL,
    action               TEXT NOT NULL,
    object_name          TEXT NOT NULL,
    scope                TEXT,
    responsibility_level TEXT,
    conditions           TEXT NOT NULL DEFAULT '[]',
    source_text          TEXT NOT NULL DEFAULT '',
    source_span          TEXT,
    created_at           TEXT NOT NULL,
    is_archived          INTEGER NOT NULL DEFAULT 0
);

-- 故意不加 (fact_id, fact_version) 复合外键：生成侧引用无效事实版本时必须
-- 允许落库，由 fact_audit 判 critical 走结构化阻断（C1：无效引用可见、可审计），
-- 而不是在 DB 层抛裸 IntegrityError 绕过整个审计链路。
CREATE TABLE IF NOT EXISTS claim_fact_links (
    claim_id     TEXT NOT NULL REFERENCES claims(claim_id),
    fact_id      TEXT NOT NULL,
    fact_version INTEGER NOT NULL,
    PRIMARY KEY (claim_id, fact_id, fact_version)
);

CREATE TABLE IF NOT EXISTS resume_versions (
    resume_version_id  TEXT PRIMARY KEY,
    project_id         TEXT NOT NULL REFERENCES projects(project_id),
    target_jd_id       TEXT NOT NULL REFERENCES jd_sources(jd_id),
    used_fact_versions TEXT NOT NULL DEFAULT '[]',
    generated_at       TEXT NOT NULL,
    audit_status       TEXT NOT NULL DEFAULT 'pending',
    is_archived        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS resume_bullets (
    bullet_id         TEXT PRIMARY KEY,
    resume_version_id TEXT NOT NULL REFERENCES resume_versions(resume_version_id),
    text              TEXT NOT NULL,
    position          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audits (
    audit_id          TEXT PRIMARY KEY,
    resume_version_id TEXT REFERENCES resume_versions(resume_version_id),
    audit_type        TEXT NOT NULL,
    rule_version      TEXT NOT NULL,
    risk_level        TEXT NOT NULL,
    passed            INTEGER NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_findings (
    finding_id           TEXT PRIMARY KEY,
    audit_id             TEXT NOT NULL REFERENCES audits(audit_id),
    claim_id             TEXT,
    risk_level           TEXT NOT NULL,
    finding              TEXT NOT NULL,
    evidence_refs        TEXT NOT NULL DEFAULT '[]',
    suggestion           TEXT,
    reviewer             TEXT,
    interviewer_question TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id          TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(project_id),
    status          TEXT NOT NULL,
    current_step    TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    checkpoint      TEXT NOT NULL DEFAULT '{}',
    error_type      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_steps (
    step_id         TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES workflow_runs(run_id),
    step_name       TEXT NOT NULL,
    status          TEXT NOT NULL,
    retry_count     INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT NOT NULL UNIQUE,
    checkpoint      TEXT NOT NULL DEFAULT '{}',
    error_type      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE (run_id, step_name)
);

CREATE INDEX IF NOT EXISTS idx_facts_project ON facts(project_id);
CREATE INDEX IF NOT EXISTS idx_claim_links_fact ON claim_fact_links(fact_id, fact_version);
CREATE INDEX IF NOT EXISTS idx_bullets_version ON resume_bullets(resume_version_id);

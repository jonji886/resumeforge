"""审计结果与发现仓储。"""

from __future__ import annotations

import json

from app.core.logging import utc_now
from app.domain.audits import AuditFinding, AuditResult
from app.storage.database import Database


class AuditRepository:
    def __init__(self, db: Database):
        self.db = db

    def save(self, result: AuditResult) -> None:
        with self.db.connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO audits
                   (audit_id, resume_version_id, audit_type, rule_version,
                    risk_level, passed, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    result.audit_id, result.resume_version_id, result.audit_type,
                    result.rule_version, result.risk_level, int(result.passed), result.created_at,
                ),
            )
            for finding in result.findings:
                connection.execute(
                    """INSERT OR IGNORE INTO audit_findings
                       (finding_id, audit_id, claim_id, risk_level, finding,
                        evidence_refs, suggestion, reviewer, interviewer_question, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        finding.finding_id, result.audit_id, finding.claim_id,
                        finding.risk_level, finding.finding,
                        json.dumps(finding.evidence_refs, ensure_ascii=False),
                        finding.suggestion, finding.reviewer,
                        finding.interviewer_question, finding.created_at or utc_now(),
                    ),
                )

    def get(self, audit_id: str) -> AuditResult | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM audits WHERE audit_id = ?", (audit_id,)
            ).fetchone()
            if row is None:
                return None
            findings = connection.execute(
                "SELECT * FROM audit_findings WHERE audit_id = ? ORDER BY finding_id", (audit_id,)
            ).fetchall()
        return AuditResult(
            audit_id=row["audit_id"],
            resume_version_id=row["resume_version_id"],
            audit_type=row["audit_type"],
            rule_version=row["rule_version"],
            risk_level=row["risk_level"],
            passed=bool(row["passed"]),
            created_at=row["created_at"],
            findings=[
                AuditFinding(
                    finding_id=item["finding_id"],
                    audit_type=row["audit_type"],
                    risk_level=item["risk_level"],
                    finding=item["finding"],
                    claim_id=item["claim_id"],
                    evidence_refs=json.loads(item["evidence_refs"]),
                    suggestion=item["suggestion"],
                    reviewer=item["reviewer"],
                    interviewer_question=item["interviewer_question"],
                    created_at=item["created_at"],
                )
                for item in findings
            ],
        )

"""简历版本、Bullet 与 Claim 仓储。简历版本永久绑定生成时使用的事实版本。"""

from __future__ import annotations

import json
import sqlite3

from app.core.logging import utc_now
from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import FactRef
from app.storage.database import Database


class ResumeRepository:
    def __init__(self, db: Database):
        self.db = db

    def save(self, version: ResumeVersion, project_id: str) -> None:
        used = json.dumps([item.model_dump() for item in version.used_fact_versions], ensure_ascii=False)
        with self.db.connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO resume_versions
                   (resume_version_id, project_id, target_jd_id, used_fact_versions,
                    generated_at, audit_status)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    version.resume_version_id, project_id, version.target_jd_id,
                    used, version.generated_at, version.audit_status,
                ),
            )
            for position, bullet in enumerate(version.bullets):
                connection.execute(
                    """INSERT OR IGNORE INTO resume_bullets
                       (bullet_id, resume_version_id, text, position) VALUES (?, ?, ?, ?)""",
                    (bullet.bullet_id, version.resume_version_id, bullet.text, position),
                )
                for claim in bullet.claims:
                    self._insert_claim(connection, claim)

    @staticmethod
    def _insert_claim(connection: sqlite3.Connection, claim: Claim) -> None:
        connection.execute(
            """INSERT OR IGNORE INTO claims
               (claim_id, bullet_id, subject, action, object_name, scope,
                responsibility_level, conditions, source_text, source_span, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                claim.claim_id, claim.bullet_id, claim.subject, claim.action, claim.object,
                claim.scope, claim.responsibility_level,
                json.dumps(claim.conditions, ensure_ascii=False),
                claim.source_text, claim.source_span, utc_now(),
            ),
        )
        for ref in claim.fact_refs:
            connection.execute(
                """INSERT OR IGNORE INTO claim_fact_links
                   (claim_id, fact_id, fact_version) VALUES (?, ?, ?)""",
                (claim.claim_id, ref.fact_id, ref.version),
            )

    def get(self, resume_version_id: str) -> ResumeVersion | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM resume_versions WHERE resume_version_id = ?", (resume_version_id,)
            ).fetchone()
            if row is None:
                return None
            bullets = connection.execute(
                """SELECT * FROM resume_bullets WHERE resume_version_id = ?
                   ORDER BY position""",
                (resume_version_id,),
            ).fetchall()
            claim_rows = connection.execute(
                """SELECT c.*, l.fact_id, l.fact_version FROM claims c
                   JOIN resume_bullets b ON b.bullet_id = c.bullet_id
                   LEFT JOIN claim_fact_links l ON l.claim_id = c.claim_id
                   WHERE b.resume_version_id = ?""",
                (resume_version_id,),
            ).fetchall()

        refs_by_claim: dict[str, list[FactRef]] = {}
        for item in claim_rows:
            if item["fact_id"]:
                refs_by_claim.setdefault(item["claim_id"], []).append(
                    FactRef(fact_id=item["fact_id"], version=item["fact_version"])
                )

        claims_by_bullet: dict[str, dict[str, Claim]] = {}
        for item in claim_rows:
            if item["claim_id"] in claims_by_bullet.get(item["bullet_id"], {}):
                continue
            refs = refs_by_claim.get(item["claim_id"], [])
            if not refs:
                raise ValueError(f"Claim {item['claim_id']} 缺少事实版本引用")
            claims_by_bullet.setdefault(item["bullet_id"], {})[item["claim_id"]] = Claim(
                claim_id=item["claim_id"],
                bullet_id=item["bullet_id"],
                subject=item["subject"],
                action=item["action"],
                object=item["object_name"],
                scope=item["scope"],
                responsibility_level=item["responsibility_level"],
                conditions=json.loads(item["conditions"]),
                source_text=item["source_text"],
                source_span=item["source_span"],
                fact_refs=refs,
            )

        return ResumeVersion(
            resume_version_id=row["resume_version_id"],
            target_jd_id=row["target_jd_id"],
            used_fact_versions=[FactRef.model_validate(v) for v in json.loads(row["used_fact_versions"])],
            generated_at=row["generated_at"],
            audit_status=row["audit_status"],
            bullets=[
                ResumeBullet(
                    bullet_id=bullet["bullet_id"],
                    text=bullet["text"],
                    claims=list(claims_by_bullet.get(bullet["bullet_id"], {}).values()),
                )
                for bullet in bullets
            ],
        )

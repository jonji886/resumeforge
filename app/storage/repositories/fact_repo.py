"""事实与事实版本仓储。

内容变化只插入新 fact_versions 行（C3）；状态确认只更新状态列，不改内容。
"""

from __future__ import annotations

import json
import sqlite3

from app.domain.facts import Confirmation, Fact, FactSource, FactStatus
from app.storage.database import Database

_FACT_COLUMNS = """
    f.fact_id, f.project_id, f.source_id, f.current_version, f.category,
    f.status, f.created_at, f.updated_at,
    v.version, v.supersedes, v.content, v.status AS version_status,
    v.source_type, v.source_text,
    v.source_span, v.evidence_refs, v.confidence, v.confirmation_method,
    v.confirmed_at, v.confirmed_content_version
"""


def _row_to_fact(row: sqlite3.Row) -> Fact:
    return Fact(
        fact_id=row["fact_id"],
        version=row["version"],
        supersedes=row["supersedes"],
        content=row["content"],
        category=row["category"],
        status=row["version_status"],
        source=FactSource(
            type=row["source_type"],
            source_id=row["source_id"],
            source_text=row["source_text"],
            source_span=row["source_span"],
        ),
        evidence_refs=json.loads(row["evidence_refs"]),
        confidence=row["confidence"],
        confirmation=Confirmation(
            method=row["confirmation_method"],
            confirmed_at=row["confirmed_at"],
            confirmed_content_version=row["confirmed_content_version"],
        ),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class FactRepository:
    def __init__(self, db: Database):
        self.db = db

    def save_new(self, fact: Fact, project_id: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                """INSERT INTO facts
                   (fact_id, project_id, source_id, current_version, category,
                    status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    fact.fact_id, project_id, fact.source.source_id, fact.version,
                    fact.category, fact.status, fact.created_at, fact.updated_at,
                ),
            )
            self._insert_version(connection, fact)

    @staticmethod
    def _insert_version(connection: sqlite3.Connection, fact: Fact) -> None:
        connection.execute(
            """INSERT INTO fact_versions
               (fact_id, version, supersedes, content, status, source_type, source_text,
                source_span, evidence_refs, confidence, confirmation_method,
                confirmed_at, confirmed_content_version, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                fact.fact_id, fact.version, fact.supersedes, fact.content, fact.status,
                fact.source.type, fact.source.source_text, fact.source.source_span,
                json.dumps(fact.evidence_refs, ensure_ascii=False), fact.confidence,
                fact.confirmation.method, fact.confirmation.confirmed_at,
                fact.confirmation.confirmed_content_version, fact.created_at,
            ),
        )
        for ref in fact.evidence_refs:
            connection.execute(
                """INSERT OR IGNORE INTO fact_evidence
                   (evidence_id, fact_id, version, evidence_ref, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (f"{fact.fact_id}:{fact.version}:{ref}", fact.fact_id, fact.version, ref, fact.created_at),
            )

    def get(self, fact_id: str, version: int | None = None) -> Fact | None:
        sql = f"SELECT {_FACT_COLUMNS} FROM facts f JOIN fact_versions v ON v.fact_id = f.fact_id"
        params: list[object] = [fact_id]
        if version is None:
            sql += " WHERE f.fact_id = ? AND v.version = f.current_version"
        else:
            sql += " WHERE f.fact_id = ? AND v.version = ?"
            params.append(version)
        with self.db.connection() as connection:
            row = connection.execute(sql, params).fetchone()
        return _row_to_fact(row) if row else None

    def list(
        self,
        project_id: str,
        statuses: list[FactStatus] | None = None,
        include_rejected: bool = False,
    ) -> list[Fact]:
        sql = f"SELECT {_FACT_COLUMNS} FROM facts f JOIN fact_versions v ON v.fact_id = f.fact_id AND v.version = f.current_version"
        sql += " WHERE f.project_id = ? AND f.is_archived = 0"
        params: list[object] = [project_id]
        if not include_rejected:
            sql += " AND f.status != 'rejected'"
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            sql += f" AND f.status IN ({placeholders})"
            params.extend(statuses)
        sql += " ORDER BY f.fact_id"
        with self.db.connection() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [_row_to_fact(row) for row in rows]

    def set_status(
        self, fact_id: str, version: int, status: FactStatus, confirmation: Confirmation
    ) -> Fact:
        with self.db.connection() as connection:
            current = connection.execute(
                "SELECT current_version FROM facts WHERE fact_id = ?", (fact_id,)
            ).fetchone()
            if current is None:
                raise ValueError(f"事实 {fact_id} 不存在")
            if current["current_version"] != version:
                raise ValueError(f"只能确认当前版本，当前为 v{current['current_version']}")
            connection.execute(
                "UPDATE facts SET status = ?, updated_at = ? WHERE fact_id = ?",
                (status, confirmation.confirmed_at or fact_now(), fact_id),
            )
            connection.execute(
                """UPDATE fact_versions SET status = ?, confirmation_method = ?,
                   confirmed_at = ?, confirmed_content_version = ?
                   WHERE fact_id = ? AND version = ?""",
                (
                    status, confirmation.method, confirmation.confirmed_at,
                    confirmation.confirmed_content_version, fact_id, version,
                ),
            )
        fact = self.get(fact_id, version)
        assert fact is not None
        return fact

    def create_version(
        self,
        fact_id: str,
        content: str,
        source: FactSource,
        confidence: float | None = None,
    ) -> Fact:
        """内容变更产生新版本，状态回到 extracted，必须重新确认（F4.3）。"""
        with self.db.connection() as connection:
            row = connection.execute(
                """SELECT f.current_version, f.category, f.created_at
                   FROM facts f WHERE f.fact_id = ?""",
                (fact_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"事实 {fact_id} 不存在")
            old_version = row["current_version"]
            new_version = old_version + 1
            updated_at = fact_now()
            fact = Fact(
                fact_id=fact_id,
                version=new_version,
                supersedes=old_version,
                content=content,
                category=row["category"],
                status="extracted",
                source=source,
                confidence=confidence,
                created_at=row["created_at"],
                updated_at=updated_at,
            )
            self._insert_version(connection, fact)
            connection.execute(
                """UPDATE facts SET current_version = ?, status = 'extracted', updated_at = ?
                   WHERE fact_id = ?""",
                (new_version, updated_at, fact_id),
            )
        return fact

    def affected_claims(self, fact_id: str) -> list[str]:
        """查出引用过该事实任意版本的 Claim，供影响分析与重新审计使用。"""
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT DISTINCT claim_id FROM claim_fact_links WHERE fact_id = ?", (fact_id,)
            ).fetchall()
        return [row["claim_id"] for row in rows]


def fact_now() -> str:
    from app.core.logging import utc_now

    return utc_now()

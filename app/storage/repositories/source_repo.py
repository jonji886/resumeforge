"""原始简历与 JD 仓储。原文原样保存，章节范围可回定位。"""

from __future__ import annotations

import json

from app.domain.jd import JDRequirement, JDSource
from app.domain.sources import ResumeSource, SourceSection
from app.storage.database import Database


class SourceRepository:
    def __init__(self, db: Database):
        self.db = db

    def find_resume_by_hash(self, project_id: str, raw_text: str) -> ResumeSource | None:
        """按内容哈希查重（幂等导入的确定性短路，无需 LLM 参与）。"""
        import hashlib

        target = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM resume_sources WHERE project_id = ? AND is_archived = 0",
                (project_id,),
            ).fetchall()
        for row in rows:
            if hashlib.sha256(row["raw_text"].encode("utf-8")).hexdigest() == target:
                return ResumeSource(
                    source_id=row["source_id"], file_name=row["file_name"],
                    file_type=row["file_type"], raw_text=row["raw_text"],
                    sections=[],
                )
        return None

    def save_resume(self, source: ResumeSource, project_id: str, created_at: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                """INSERT INTO resume_sources
                   (source_id, project_id, file_name, file_type, raw_text, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source_id) DO UPDATE SET
                       file_name = excluded.file_name,
                       file_type = excluded.file_type,
                       raw_text = excluded.raw_text""",
                (
                    source.source_id, project_id, source.file_name,
                    source.file_type, source.raw_text, created_at,
                ),
            )

    def get_resume(self, source_id: str) -> ResumeSource | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM resume_sources WHERE source_id = ? AND is_archived = 0",
                (source_id,),
            ).fetchone()
        if row is None:
            return None
        return ResumeSource(
            source_id=row["source_id"],
            file_name=row["file_name"],
            file_type=row["file_type"],
            raw_text=row["raw_text"],
            sections=[
                SourceSection(title="全文", text=row["raw_text"], start=0, end=len(row["raw_text"]))
            ],
        )

    def save_jd(self, source: JDSource, project_id: str, created_at: str) -> None:
        payload = json.dumps(
            [item.model_dump() for item in source.requirements], ensure_ascii=False
        )
        with self.db.connection() as connection:
            connection.execute(
                """INSERT INTO jd_sources
                   (jd_id, project_id, file_name, raw_text, requirements, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(jd_id) DO UPDATE SET
                       file_name = excluded.file_name,
                       raw_text = excluded.raw_text,
                       requirements = excluded.requirements""",
                (
                    source.jd_id, project_id, source.source_path,
                    source.raw_text, payload, created_at,
                ),
            )

    def find_jd_by_hash(self, project_id: str, raw_text: str) -> dict | None:
        """JD 查重：返回 {jd_id, created_at} 或 None。"""
        import hashlib

        target = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT jd_id, created_at, raw_text FROM jd_sources "
                "WHERE project_id = ? AND is_archived = 0",
                (project_id,),
            ).fetchall()
        for row in rows:
            if hashlib.sha256(row["raw_text"].encode("utf-8")).hexdigest() == target:
                return {"jd_id": row["jd_id"], "created_at": row["created_at"]}
        return None

    def list_jds(self, project_id: str) -> list[dict]:
        """JD 清单（含时效字段）：供 Skill 判断"复用哪份 JD 必须先问用户"。"""
        with self.db.connection() as connection:
            rows = connection.execute(
                """SELECT jd_id, file_name, created_at, length(raw_text) AS raw_len
                   FROM jd_sources WHERE project_id = ? AND is_archived = 0
                   ORDER BY created_at DESC""",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_resumes(self, project_id: str) -> list[dict]:
        with self.db.connection() as connection:
            rows = connection.execute(
                """SELECT source_id, file_name, created_at, length(raw_text) AS raw_len
                   FROM resume_sources WHERE project_id = ? AND is_archived = 0
                   ORDER BY created_at DESC""",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_jd(self, jd_id: str) -> JDSource | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM jd_sources WHERE jd_id = ? AND is_archived = 0", (jd_id,)
            ).fetchone()
        if row is None:
            return None
        return JDSource(
            jd_id=row["jd_id"],
            raw_text=row["raw_text"],
            source_path=row["file_name"],
            requirements=[JDRequirement.model_validate(item) for item in json.loads(row["requirements"])],
        )

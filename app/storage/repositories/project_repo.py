"""项目记录仓储。"""

from __future__ import annotations

from app.storage.database import Database


class ProjectRepository:
    def __init__(self, db: Database):
        self.db = db

    def ensure(self, project_id: str, name: str, created_at: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO projects (project_id, name, created_at) VALUES (?, ?, ?)",
                (project_id, name, created_at),
            )

    def exists(self, project_id: str) -> bool:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row is not None

"""运行与步骤记录仓储。每步成功后立即落盘，支持中断后从检查点恢复。"""

from __future__ import annotations

import json

from app.domain.workflow import WorkflowState, WorkflowStepRecord
from app.storage.database import Database


class WorkflowRepository:
    def __init__(self, db: Database):
        self.db = db

    def create_run(self, state: WorkflowState) -> None:
        with self.db.connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO workflow_runs
                   (run_id, project_id, status, current_step, idempotency_key,
                    checkpoint, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    state.run_id, state.project_id, state.status, state.current_step,
                    f"run:{state.run_id}",
                    json.dumps(state.checkpoint, ensure_ascii=False),
                    state.checkpoint.get("created_at", ""),
                    state.checkpoint.get("updated_at", state.checkpoint.get("created_at", "")),
                ),
            )

    def update_run(self, state: WorkflowState) -> None:
        with self.db.connection() as connection:
            connection.execute(
                """UPDATE workflow_runs SET status = ?, current_step = ?, checkpoint = ?,
                   error_type = ?, updated_at = ? WHERE run_id = ?""",
                (
                    state.status, state.current_step,
                    json.dumps(state.checkpoint, ensure_ascii=False),
                    (state.error or {}).get("code"), state.checkpoint.get("updated_at", ""),
                    state.run_id,
                ),
            )

    def get_run(self, run_id: str) -> WorkflowState | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        if row is None:
            return None
        return WorkflowState(
            project_id=row["project_id"],
            run_id=row["run_id"],
            current_step=row["current_step"],
            status=row["status"],
            retry_count=0,
            error={"code": row["error_type"]} if row["error_type"] else None,
            checkpoint=json.loads(row["checkpoint"]),
        )

    def list_runs(self, project_id: str) -> list[dict[str, object]]:
        with self.db.connection() as connection:
            rows = connection.execute(
                """SELECT run_id, status, current_step, updated_at FROM workflow_runs
                   WHERE project_id = ? ORDER BY created_at""",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_step(self, record: WorkflowStepRecord) -> None:
        with self.db.connection() as connection:
            connection.execute(
                """INSERT INTO workflow_steps
                   (step_id, run_id, step_name, status, retry_count, idempotency_key,
                    checkpoint, error_type, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(step_id) DO UPDATE SET
                       status = excluded.status,
                       retry_count = excluded.retry_count,
                       checkpoint = excluded.checkpoint,
                       error_type = excluded.error_type,
                       updated_at = excluded.updated_at""",
                (
                    record.step_id, record.run_id, record.step_id, record.status,
                    record.retry_count, record.idempotency_key,
                    json.dumps(record.checkpoint, ensure_ascii=False),
                    record.error_type, record.created_at, record.updated_at,
                ),
            )

    def get_step(self, run_id: str, step_name: str) -> WorkflowStepRecord | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM workflow_steps WHERE run_id = ? AND step_name = ?",
                (run_id, step_name),
            ).fetchone()
        if row is None:
            return None
        return WorkflowStepRecord(
            run_id=row["run_id"],
            step_id=row["step_id"],
            status=row["status"],
            retry_count=row["retry_count"],
            idempotency_key=row["idempotency_key"],
            checkpoint=json.loads(row["checkpoint"]),
            error_type=row["error_type"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

"""工作流状态机骨架：状态落盘、有限重试、断点恢复、幂等跳过。

状态机只决定下一步执行哪个节点、记录执行状态与控制异常（PRD 7.4）。
"""

from __future__ import annotations

from typing import Any, Callable

from app.core.errors import INTERNAL_ERROR, ResumeForgeError
from app.core.logging import utc_now
from app.domain.workflow import WorkflowState, WorkflowStepRecord
from app.storage.database import Database
from app.storage.repositories.workflow_repo import WorkflowRepository

Node = Callable[[dict[str, Any]], dict[str, Any]]
MAX_RETRIES = 2


class WorkflowEngine:
    def __init__(self, db: Database, nodes: dict[str, Node]):
        self.repo = WorkflowRepository(db)
        self.nodes = nodes
        self.steps = list(nodes)

    def start(
        self,
        project_id: str,
        input_refs: list[str],
        run_id: str,
        checkpoint: dict[str, Any] | None = None,
    ) -> WorkflowState:
        now = utc_now()
        initial = dict(checkpoint or {})
        context = dict(initial.get("context", {}))
        context.setdefault("project_id", project_id)
        context.setdefault("run_id", run_id)
        initial["context"] = context
        state = WorkflowState(
            project_id=project_id,
            run_id=run_id,
            current_step=self.steps[0],
            input_refs=input_refs,
            checkpoint={
                "context": initial.get("context", {}),
                "completed_steps": initial.get("completed_steps", []),
                "created_at": now,
                "updated_at": now,
            },
        )
        self.repo.create_run(state)
        return state

    def resume(self, run_id: str) -> WorkflowState:
        state = self.repo.get_run(run_id)
        if state is None:
            raise ResumeForgeError(INTERNAL_ERROR, f"运行记录 {run_id} 不存在")
        return state

    def run(self, state: WorkflowState, stop_after: str | None = None) -> WorkflowState:
        completed = set(state.checkpoint.get("completed_steps", []))
        context = dict(state.checkpoint.get("context", {}))
        context.setdefault("project_id", state.project_id)
        context.setdefault("run_id", state.run_id)

        for step in self.steps:
            if step in completed:
                continue
            state.current_step = step
            state.status = "running"
            if not self._persist_step(state, step, "running", 0, {}):
                return state

            for attempt in range(MAX_RETRIES + 1):
                try:
                    output = self.nodes[step](context)
                    context.update(output)
                    completed.add(step)
                    state.checkpoint["context"] = context
                    state.checkpoint["completed_steps"] = sorted(completed)
                    state.checkpoint["updated_at"] = utc_now()
                    self._persist_step(state, step, "succeeded", attempt, output)
                    break
                except Exception as error:
                    code = error.code if isinstance(error, ResumeForgeError) else INTERNAL_ERROR
                    if attempt >= MAX_RETRIES:
                        state.status = "failed"
                        state.retry_count = attempt
                        state.error = {"code": code, "message": str(error)[:300]}
                        state.checkpoint["updated_at"] = utc_now()
                        self._persist_step(state, step, "failed", attempt, {}, code)
                        self.repo.update_run(state)
                        return state
                    attempt_record = WorkflowStepRecord(
                        run_id=state.run_id,
                        step_id=step,
                        status="running",
                        retry_count=attempt + 1,
                        idempotency_key=f"{state.run_id}:{step}",
                        checkpoint={"context_keys": sorted(context.keys())},
                        error_type=code,
                        created_at=utc_now(),
                        updated_at=utc_now(),
                    )
                    self.repo.save_step(attempt_record)

            self.repo.update_run(state)
            if stop_after == step:
                state.status = "paused"
                self.repo.update_run(state)
                return state

        state.status = "succeeded"
        state.checkpoint["updated_at"] = utc_now()
        self.repo.update_run(state)
        return state

    def _persist_step(
        self,
        state: WorkflowState,
        step: str,
        status: str,
        retry_count: int,
        checkpoint: dict[str, Any],
        error_type: str | None = None,
    ) -> bool:
        record = WorkflowStepRecord(
            run_id=state.run_id,
            step_id=step,
            status=status,  # type: ignore[arg-type]
            retry_count=retry_count,
            idempotency_key=f"{state.run_id}:{step}",
            checkpoint=checkpoint,
            error_type=error_type,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        self.repo.save_step(record)
        return True

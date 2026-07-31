from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.db.repository import (
    WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
    TaskRepository,
    WorkItemPlanExecutionRunRecord,
)
from app.temporal_app.workflows import WorkItemPlanExecutionWorkflow


@dataclass(frozen=True)
class WorkItemPlanExecutionStartTemporalError(Exception):
    reason: str

    def __str__(self) -> str:
        return self.reason


def _workflow_run_id_from_handle(handle: object) -> str | None:
    for attribute in ("result_run_id", "run_id", "first_execution_run_id"):
        value = getattr(handle, attribute, None)
        if isinstance(value, str) and value:
            return value
    execution = getattr(handle, "execution", None)
    value = getattr(execution, "run_id", None)
    return value if isinstance(value, str) and value else None


def _is_workflow_already_started_error(exc: Exception) -> bool:
    return exc.__class__.__name__ == "WorkflowAlreadyStartedError"


async def start_work_item_plan_execution_workflow(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    mode: str = WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
    failure_policy: str = "fail_fast",
    max_parallel: int | None = None,
    force_restart: bool = False,
    selected_task_ids: list[str] | None = None,
) -> WorkItemPlanExecutionRunRecord:
    workflow_id = f"work-item-plan-exec-{work_item_id}-{plan_id}"
    execution = repository.start_work_item_plan_execution_run(
        work_item_id=work_item_id,
        plan_id=plan_id,
        mode=mode,
        workflow_id=workflow_id,
        failure_policy=failure_policy,
        max_parallel=max_parallel,
        force_new_attempt=force_restart,
        selected_task_ids=selected_task_ids,
    )
    options = {
        "workflow_id": workflow_id,
        "mode": mode,
        "failure_policy": failure_policy,
        "max_parallel": max_parallel,
        "force_new_attempt": force_restart,
        "selected_task_ids": selected_task_ids,
    }
    try:
        handle = await temporal_client.start_workflow(
            WorkItemPlanExecutionWorkflow.run,
            args=[project_id, work_item_id, plan_id, options],
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except Exception as exc:  # noqa: BLE001 - support fake clients and Temporal already-started variants.
        if _is_workflow_already_started_error(exc):
            return execution
        repository.fail_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            error={"reason": str(exc)},
        )
        raise WorkItemPlanExecutionStartTemporalError(
            f"Failed to start plan execution workflow: {exc}"
        ) from exc

    return repository.mark_work_item_plan_execution_running(
        work_item_id,
        plan_id,
        workflow_id=workflow_id,
        workflow_run_id=_workflow_run_id_from_handle(handle),
    ) or execution

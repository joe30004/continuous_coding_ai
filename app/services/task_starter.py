from __future__ import annotations

from dataclasses import dataclass

from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.repository import TASK_STATUS_QUEUED, STARTABLE_STATUSES, TaskRepository
from app.temporal_app.workflows import TaskWorkflow


class TaskStartError(Exception):
    pass


class TaskStartNotFoundError(TaskStartError):
    pass


class TaskStartConflictError(TaskStartError):
    pass


class TaskStartTemporalError(TaskStartError):
    pass


@dataclass(frozen=True)
class StartExistingTaskResult:
    task_id: str
    workflow_id: str
    workflow_run_id: str | None
    status: str


async def start_existing_task_workflow(
    *,
    task_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
) -> StartExistingTaskResult:
    task = repository.get_task(task_id)
    if task is None:
        raise TaskStartNotFoundError("Task not found")
    if task.status not in STARTABLE_STATUSES or task.workflow_id:
        raise TaskStartConflictError("Task is already started")

    workflow_id = f"task-{task_id}"
    prepared = repository.prepare_task_start(task_id, workflow_id=workflow_id)
    if prepared is None:
        raise TaskStartConflictError("Task is already started")

    try:
        handle = await temporal_client.start_workflow(
            TaskWorkflow.run,
            task_id,
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except WorkflowAlreadyStartedError:
        repository.append_event(
            task_id,
            "WORKFLOW_ALREADY_STARTED",
            "Temporal workflow was already started",
            {"workflow_id": workflow_id},
        )
        return StartExistingTaskResult(
            task_id=task_id,
            workflow_id=workflow_id,
            workflow_run_id=None,
            status=TASK_STATUS_QUEUED,
        )
    except Exception as exc:
        reason = f"Failed to start Temporal workflow: {exc}"
        repository.mark_task_start_failed(task_id, reason=reason)
        repository.fail_backlog_item_for_task(task_id, reason=reason, error={"reason": reason})
        raise TaskStartTemporalError(reason) from exc

    run_id = getattr(handle, "result_run_id", None) or getattr(handle, "run_id", None)
    updated = repository.set_workflow_metadata(
        task_id,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
        status=TASK_STATUS_QUEUED,
    )
    if not repository.is_pipeline_task(task_id):
        repository.get_or_create_workflow_run_for_task(
            task_id=task_id,
            temporal_workflow_id=workflow_id,
            temporal_run_id=run_id,
            input={
                "title": task.title,
                "description": task.description,
                "project_id": task.project_id,
            },
            status=TASK_STATUS_QUEUED,
        )
    repository.append_event(
        task_id,
        "WORKFLOW_STARTED",
        "Temporal workflow started",
        {"workflow_id": workflow_id, "workflow_run_id": run_id},
    )
    return StartExistingTaskResult(
        task_id=task_id,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
        status=updated.status if updated else TASK_STATUS_QUEUED,
    )

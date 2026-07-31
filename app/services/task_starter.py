from __future__ import annotations

from dataclasses import dataclass

from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.repository import (
    BACKLOG_STATUS_RETRY_LATER,
    STARTABLE_STATUSES,
    TASK_STATUS_QUEUED,
    WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
    TaskRepository,
)
from app.temporal_app.workflows import TaskWorkflow


class TaskStartError(Exception):
    pass


class TaskStartNotFoundError(TaskStartError):
    pass


class TaskStartConflictError(TaskStartError):
    pass


class TaskStartTemporalError(TaskStartError):
    pass


def _workflow_run_id_from_handle(handle: object) -> str | None:
    for attribute in ("result_run_id", "run_id", "first_execution_run_id"):
        run_id = getattr(handle, attribute, None)
        if run_id:
            return str(run_id)
    execution = getattr(handle, "execution", None)
    if execution is not None:
        run_id = getattr(execution, "run_id", None)
        if run_id:
            return str(run_id)
    return None


async def _recover_existing_workflow_run_id(temporal_client: object, workflow_id: str) -> str | None:
    get_handle = getattr(temporal_client, "get_workflow_handle", None)
    if get_handle is None:
        return None
    handle = get_handle(workflow_id)
    run_id = _workflow_run_id_from_handle(handle)
    describe = getattr(handle, "describe", None)
    if describe is None:
        return run_id
    description = await describe()
    return _workflow_run_id_from_handle(description) or run_id


@dataclass(frozen=True)
class StartExistingTaskResult:
    task_id: str
    workflow_id: str
    workflow_run_id: str | None
    status: str


async def enqueue_existing_task_workflow_start(
    *,
    task_id: str,
    repository: TaskRepository,
    settings: Settings,
    materialized_work_item_id: str | None = None,
    materialized_plan_id: str | None = None,
    materialized_start_mode: str | None = None,
) -> StartExistingTaskResult:
    task = repository.get_task(task_id)
    if task is None:
        raise TaskStartNotFoundError("Task not found")
    materialized_links = repository.list_materialized_task_links_for_task(task_id)
    if materialized_links:
        allowed = (
            materialized_start_mode == WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER
            and materialized_work_item_id is not None
            and materialized_plan_id is not None
            and repository.is_materialized_task_start_allowed_for_service_scheduler(
                task_id,
                work_item_id=materialized_work_item_id,
                plan_id=materialized_plan_id,
            )
        )
        if not allowed:
            raise TaskStartConflictError(
                "Materialized WorkItem task must be started by WorkItemPlanExecutionWorkflow"
            )
    if task.status not in STARTABLE_STATUSES or task.workflow_id:
        raise TaskStartConflictError("Task is already started")
    if repository.list_unsatisfied_task_dependencies(task_id):
        raise TaskStartConflictError("Task dependencies are not satisfied")
    if repository.is_materialized_task_blocked_by_spec_freeze(task_id):
        raise TaskStartConflictError("Spec Freeze is not approved")

    workflow_id = f"task-{task_id}"
    prepared = repository.prepare_task_start(
        task_id,
        workflow_id=workflow_id,
        task_queue=settings.temporal_task_queue,
    )
    if prepared is None:
        raise TaskStartConflictError("Task is already started")
    return StartExistingTaskResult(
        task_id=task_id,
        workflow_id=workflow_id,
        workflow_run_id=None,
        status=prepared.status,
    )


async def start_existing_task_workflow(
    *,
    task_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    materialized_work_item_id: str | None = None,
    materialized_plan_id: str | None = None,
    materialized_start_mode: str | None = None,
) -> StartExistingTaskResult:
    result = await enqueue_existing_task_workflow_start(
        task_id=task_id,
        repository=repository,
        settings=settings,
        materialized_work_item_id=materialized_work_item_id,
        materialized_plan_id=materialized_plan_id,
        materialized_start_mode=materialized_start_mode,
    )
    workflow_id = result.workflow_id

    try:
        handle = await temporal_client.start_workflow(
            TaskWorkflow.run,
            task_id,
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
        run_id = _workflow_run_id_from_handle(handle)
    except WorkflowAlreadyStartedError:
        run_id = await _recover_existing_workflow_run_id(temporal_client, workflow_id)
        repository.append_event(
            task_id,
            "WORKFLOW_ALREADY_STARTED",
            "Temporal workflow was already started",
            {"workflow_id": workflow_id, "workflow_run_id": run_id},
            idempotency_key=f"workflow-already-started:{task_id}:{workflow_id}",
        )
    except Exception as exc:
        reason = f"Failed to start Temporal workflow: {exc}"
        repository.fail_workflow_start_outbox(
            task_id=task_id,
            reason=reason,
            error={"reason": reason},
            retry_later=True,
        )
        repository.fail_backlog_item_for_task(
            task_id,
            reason=reason,
            error={"reason": reason},
            status=BACKLOG_STATUS_RETRY_LATER,
        )
        raise TaskStartTemporalError(reason) from exc

    updated = repository.ack_workflow_start_outbox(
        task_id=task_id,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
    )
    return StartExistingTaskResult(
        task_id=task_id,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
        status=updated.status if updated else TASK_STATUS_QUEUED,
    )

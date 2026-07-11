from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.repository import (
    BACKLOG_STATUS_DEAD_LETTER,
    BACKLOG_STATUS_RETRY_LATER,
    DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_RETRY_LATER,
    WORKFLOW_START_OUTBOX_ACKED,
    WORKFLOW_START_OUTBOX_FAILED,
    WORKFLOW_START_OUTBOX_PENDING,
    WORKFLOW_START_OUTBOX_STARTING,
    TaskRepository,
    WorkflowStartOutboxRecord,
)
from app.temporal_app.workflows import TaskWorkflow


@dataclass(frozen=True)
class ReconcilerResult:
    started: int = 0
    acked: int = 0
    failed: int = 0
    backlog_reclaimed: int = 0
    errors: list[str] = field(default_factory=list)


def _workflow_run_id_from_object(value: object) -> str | None:
    for attribute in ("result_run_id", "run_id", "first_execution_run_id"):
        run_id = getattr(value, attribute, None)
        if run_id:
            return str(run_id)
    execution = getattr(value, "execution", None)
    if execution is not None:
        run_id = getattr(execution, "run_id", None)
        if run_id:
            return str(run_id)
    return None


async def _describe_workflow(temporal_client: object, workflow_id: str) -> tuple[object | None, str | None]:
    get_handle = getattr(temporal_client, "get_workflow_handle", None)
    if get_handle is None:
        return None, None
    handle = get_handle(workflow_id)
    run_id = _workflow_run_id_from_object(handle)
    describe = getattr(handle, "describe", None)
    if describe is None:
        return handle, run_id
    description = await describe()
    return description, _workflow_run_id_from_object(description) or run_id


async def _start_outbox_workflow(
    *,
    item: WorkflowStartOutboxRecord,
    repository: TaskRepository,
    temporal_client: object,
) -> str | None:
    try:
        handle = await temporal_client.start_workflow(
            TaskWorkflow.run,
            item.task_id,
            id=item.workflow_id,
            task_queue=item.task_queue,
        )
        return _workflow_run_id_from_object(handle)
    except WorkflowAlreadyStartedError:
        _description, run_id = await _describe_workflow(temporal_client, item.workflow_id)
        return run_id


async def reconcile_once(
    *,
    repository: TaskRepository,
    temporal_client: object,
    settings: Settings,
    claimed_by: str = "reconciler",
) -> ReconcilerResult:
    started = 0
    acked = 0
    failed = 0
    errors: list[str] = []

    backlog_reclaimed = repository.reclaim_stale_backlog_claims()

    while True:
        item = repository.claim_workflow_start_outbox(claimed_by=claimed_by)
        if item is None:
            break

        try:
            _description, existing_run_id = await _describe_workflow(temporal_client, item.workflow_id)
            run_id = existing_run_id
            if run_id is None and item.status in {
                WORKFLOW_START_OUTBOX_PENDING,
                WORKFLOW_START_OUTBOX_STARTING,
                WORKFLOW_START_OUTBOX_FAILED,
            }:
                run_id = await _start_outbox_workflow(
                    item=item,
                    repository=repository,
                    temporal_client=temporal_client,
                )
                started += 1

            repository.ack_workflow_start_outbox(
                task_id=item.task_id,
                workflow_id=item.workflow_id,
                workflow_run_id=run_id,
            )
            acked += 1
        except Exception as exc:  # noqa: BLE001 - reconciler must isolate per-item failures.
            failed += 1
            reason = f"Workflow start reconciliation failed: {exc}"
            errors.append(reason)
            retry_later = item.attempt_count < DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS
            error = {"reason": reason, "attempt_count": item.attempt_count}
            repository.fail_workflow_start_outbox(
                task_id=item.task_id,
                reason=reason,
                error=error,
                retry_later=retry_later,
            )
            task_status = TASK_STATUS_RETRY_LATER if retry_later else TASK_STATUS_DEAD_LETTER
            backlog_status = BACKLOG_STATUS_RETRY_LATER if retry_later else BACKLOG_STATUS_DEAD_LETTER
            repository.update_task_status(item.task_id, task_status)
            repository.fail_backlog_item_for_task(
                item.task_id,
                reason=reason,
                error=error,
                status=backlog_status,
            )

    return ReconcilerResult(
        started=started,
        acked=acked,
        failed=failed,
        backlog_reclaimed=backlog_reclaimed,
        errors=errors,
    )

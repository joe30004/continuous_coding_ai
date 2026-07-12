from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.repository import (
    BACKLOG_STATUS_DEAD_LETTER,
    BACKLOG_STATUS_FAILED,
    BACKLOG_STATUS_RETRY_LATER,
    DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_SUCCEEDED,
    WORKFLOW_RUN_FAILED,
    WORKFLOW_RUN_SUCCEEDED,
    WORKFLOW_START_OUTBOX_ACKED,
    WORKFLOW_START_OUTBOX_FAILED,
    WORKFLOW_START_OUTBOX_PENDING,
    WORKFLOW_START_OUTBOX_STARTING,
    TaskRepository,
    WorkflowRunRecord,
    WorkflowStartOutboxRecord,
)
from app.temporal_app.workflows import TaskWorkflow


@dataclass(frozen=True)
class ReconcilerResult:
    started: int = 0
    acked: int = 0
    failed: int = 0
    backlog_reclaimed: int = 0
    terminal_reconciled: int = 0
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


async def _describe_workflow(
    temporal_client: object,
    workflow_id: str,
    run_id: str | None = None,
) -> tuple[object | None, str | None]:
    get_handle = getattr(temporal_client, "get_workflow_handle", None)
    if get_handle is None:
        return None, None
    try:
        handle = get_handle(workflow_id, run_id=run_id) if run_id else get_handle(workflow_id)
    except TypeError:
        handle = get_handle(workflow_id)
    recovered_run_id = _workflow_run_id_from_object(handle) or run_id
    describe = getattr(handle, "describe", None)
    if describe is None:
        return handle, recovered_run_id
    description = await describe()
    return description, _workflow_run_id_from_object(description) or recovered_run_id


def _temporal_status_name(description: object | None) -> str | None:
    if description is None:
        return None
    status = getattr(description, "status", None)
    if status is None:
        return None
    name = getattr(status, "name", None) or str(status)
    normalized = name.rsplit(".", 1)[-1].upper()
    for prefix in ("WORKFLOW_EXECUTION_STATUS_", "EVENT_TYPE_WORKFLOW_EXECUTION_"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix) :]
    return normalized


def _is_terminal_temporal_status(status_name: str | None) -> bool:
    return status_name in {"COMPLETED", "FAILED", "CANCELED", "CANCELLED", "TERMINATED", "TIMED_OUT"}


def _terminal_status_payload(workflow_run: WorkflowRunRecord, status_name: str) -> dict[str, str | None]:
    return {
        "source": "temporal_reconciler",
        "temporal_status": status_name,
        "temporal_workflow_id": workflow_run.temporal_workflow_id,
        "temporal_run_id": workflow_run.temporal_run_id,
    }


def _reconcile_terminal_workflow_run(
    repository: TaskRepository,
    workflow_run: WorkflowRunRecord,
    status_name: str,
) -> None:
    task = repository.get_task(workflow_run.task_id)
    if task is None:
        raise ValueError(f"Task not found: {workflow_run.task_id}")
    payload = _terminal_status_payload(workflow_run, status_name)
    idempotency_key = f"temporal-terminal:{workflow_run.id}:{status_name}"
    if status_name == "COMPLETED":
        if workflow_run.status != WORKFLOW_RUN_SUCCEEDED:
            repository.complete_workflow_run(workflow_run.id, payload)
        repository.update_task_status(workflow_run.task_id, TASK_STATUS_SUCCEEDED)
        repository.append_event(
            workflow_run.task_id,
            "TASK_SUCCEEDED",
            "Task workflow completed in Temporal; local status reconciled",
            payload,
            idempotency_key=idempotency_key,
        )
        return

    reason = f"Temporal workflow reached terminal status {status_name}"
    error = {**payload, "reason": reason}
    if workflow_run.status != WORKFLOW_RUN_FAILED:
        repository.fail_workflow_run(workflow_run.id, error)
    repository.update_task_status(workflow_run.task_id, TASK_STATUS_FAILED)
    repository.fail_backlog_item_for_task(
        workflow_run.task_id,
        reason=reason,
        error=error,
        workflow_run_id=workflow_run.id,
        status=BACKLOG_STATUS_FAILED,
    )
    repository.append_event(
        workflow_run.task_id,
        "TASK_FAILED",
        "Task workflow failed in Temporal; local status reconciled",
        error,
        idempotency_key=idempotency_key,
    )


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
    terminal_reconciled = 0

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

    for workflow_run in repository.list_active_temporal_workflow_runs():
        try:
            description, described_run_id = await _describe_workflow(
                temporal_client,
                workflow_run.temporal_workflow_id or "",
                run_id=workflow_run.temporal_run_id,
            )
            status_name = _temporal_status_name(description)
            if described_run_id and described_run_id != workflow_run.temporal_run_id:
                workflow_run = repository.set_workflow_run_temporal_metadata(
                    workflow_run.id,
                    temporal_workflow_id=workflow_run.temporal_workflow_id,
                    temporal_run_id=described_run_id,
                ) or workflow_run
            if not _is_terminal_temporal_status(status_name):
                continue
            assert status_name is not None
            _reconcile_terminal_workflow_run(repository, workflow_run, status_name)
            terminal_reconciled += 1
        except Exception as exc:  # noqa: BLE001 - reconciler must isolate per-run failures.
            reason = f"Terminal workflow reconciliation failed for {workflow_run.id}: {exc}"
            errors.append(reason)

    return ReconcilerResult(
        started=started,
        acked=acked,
        failed=failed,
        backlog_reclaimed=backlog_reclaimed,
        terminal_reconciled=terminal_reconciled,
        errors=errors,
    )

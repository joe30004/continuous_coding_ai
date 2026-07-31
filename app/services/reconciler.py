from __future__ import annotations

from dataclasses import dataclass, field

from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.repository import (
    BACKLOG_STATUS_DEAD_LETTER,
    BACKLOG_STATUS_FAILED,
    BACKLOG_STATUS_RETRY_LATER,
    DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_SUCCEEDED,
    WORKFLOW_RUN_FAILED,
    WORKFLOW_RUN_SUCCEEDED,
    TaskRepository,
    WorkflowRunRecord,
    WorkflowStartOutboxRecord,
)
from app.platform_nodes.runtime_limits import (
    allows_materialized_work_item_auto_execution,
    resolve_runtime_limits,
)
from app.services.execution_run_continuation import continue_work_item_plan_execution_run
from app.services.materialized_dag_scheduler import start_ready_materialized_work_item_tasks
from app.services.work_item_plan_execution_starter import start_work_item_plan_execution_workflow
from app.temporal_app.workflows import TaskWorkflow


@dataclass(frozen=True)
class ReconcilerResult:
    started: int = 0
    acked: int = 0
    failed: int = 0
    backlog_reclaimed: int = 0
    resource_locks_expired: int = 0
    resource_lock_backlog_requeued: int = 0
    terminal_reconciled: int = 0
    continuation_plans_scanned: int = 0
    continuations_enqueued: int = 0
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


def _is_cancelled_temporal_status(status_name: str | None) -> bool:
    return status_name in {"CANCELED", "CANCELLED", "TERMINATED"}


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
        if task.status == TASK_STATUS_CANCELLED:
            return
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

    if _is_cancelled_temporal_status(status_name):
        reason = f"Temporal workflow reached terminal status {status_name}"
        repository.cancel_task(
            workflow_run.task_id,
            reason=reason,
            temporal_status=status_name,
            source="temporal_reconciler",
        )
        return

    if task.status == TASK_STATUS_CANCELLED:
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
    materialized_links = repository.list_materialized_task_links_for_task(item.task_id)
    if materialized_links and not any(
        repository.is_materialized_task_start_allowed_for_service_scheduler(
            item.task_id,
            work_item_id=link.work_item_id,
            plan_id=link.plan_id,
        )
        for link in materialized_links
    ):
        raise ValueError("Materialized WorkItem task start is controlled by WorkItemPlanExecutionWorkflow")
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

    try:
        backlog_reclaimed = repository.reclaim_stale_backlog_claims()
    except Exception as exc:  # noqa: BLE001 - independent maintenance failures should not stop reconciliation.
        backlog_reclaimed = 0
        errors.append(f"Backlog claim reclamation failed: {exc}")

    try:
        runtime_limits = resolve_runtime_limits(settings)
    except Exception as exc:  # noqa: BLE001 - continue domains that do not need runtime limits.
        runtime_limits = None
        errors.append(f"Runtime limits resolution failed: {exc}")

    resource_locks_expired = 0
    resource_lock_backlog_requeued = 0
    try:
        lock_config = getattr(getattr(runtime_limits, "code_task_isolation", None), "locks", None)
        reclaim_batch_size = int(getattr(lock_config, "resource_lock_reclaim_batch_size", 200) or 200)
        terminal_released_locks = repository.release_resource_locks_for_terminal_task_holders(limit=reclaim_batch_size)
        affected_projects = {lock.project_id for lock in terminal_released_locks}
        for lock in terminal_released_locks:
            if not lock.task_id:
                continue
            payload = {
                "lock_id": lock.id,
                "project_id": lock.project_id,
                "resource_key": lock.resource_key,
                "mode": lock.mode,
                "holder_type": lock.holder_type,
                "holder_id": lock.holder_id,
                "task_id": lock.task_id,
                "workflow_run_id": lock.workflow_run_id,
                "acquired_at": lock.acquired_at,
                "released_at": lock.released_at,
                "released_by": "reconciler",
                "reason": "holder_terminal",
            }
            repository.append_event(
                lock.task_id,
                "RESOURCE_LOCK_RELEASED",
                "Resource lock was released after holder reached a terminal state",
                payload,
                idempotency_key=f"resource-lock-holder-terminal:{lock.id}",
            )
        expired_locks = repository.expire_stale_resource_locks(limit=reclaim_batch_size)
        resource_locks_expired = len(expired_locks)
        affected_projects.update(lock.project_id for lock in expired_locks)
        for lock in expired_locks:
            if not lock.task_id:
                continue
            payload = {
                "lock_id": lock.id,
                "project_id": lock.project_id,
                "resource_key": lock.resource_key,
                "mode": lock.mode,
                "holder_type": lock.holder_type,
                "holder_id": lock.holder_id,
                "task_id": lock.task_id,
                "workflow_run_id": lock.workflow_run_id,
                "acquired_at": lock.acquired_at,
                "heartbeat_at": lock.heartbeat_at,
                "expires_at": lock.expires_at,
                "expired_at": lock.released_at,
                "expired_by": "reconciler",
                "reason": "ttl_elapsed",
            }
            repository.append_event(
                lock.task_id,
                "RESOURCE_LOCK_EXPIRED",
                "Resource lock expired and was reclaimed",
                payload,
                idempotency_key=f"resource-lock-expired:{lock.id}",
            )
        for project_id in affected_projects:
            resource_lock_backlog_requeued += repository.requeue_unblocked_resource_lock_backlog_items(project_id)
    except Exception as exc:  # noqa: BLE001 - continue with workflow reconciliation after lock repair failure.
        errors.append(f"Resource lock reconciliation failed: {exc}")
    terminal_reconciled = 0

    while True:
        try:
            item = repository.claim_workflow_start_outbox(claimed_by=claimed_by)
        except Exception as exc:  # noqa: BLE001 - avoid tight retry loops on claim failures.
            errors.append(f"Workflow start outbox claim failed: {exc}")
            break
        if item is None:
            break

        try:
            run_id = item.temporal_run_id
            if run_id is None:
                run_id = await _start_outbox_workflow(
                    item=item,
                    repository=repository,
                    temporal_client=temporal_client,
                )
                started += 1
            else:
                _description, existing_run_id = await _describe_workflow(
                    temporal_client,
                    item.workflow_id,
                    run_id=run_id,
                )
                run_id = existing_run_id or run_id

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
            try:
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
            except Exception as repair_exc:  # noqa: BLE001 - report repair failure but keep the loop alive.
                errors.append(f"Workflow start failure repair failed for {item.task_id}: {repair_exc}")

    continuation_plans_scanned = 0
    continuations_enqueued = 0

    try:
        workflow_runs = repository.list_active_temporal_workflow_runs()
    except Exception as exc:  # noqa: BLE001 - skip terminal reconciliation this iteration only.
        workflow_runs = []
        errors.append(f"Terminal workflow run listing failed: {exc}")

    for workflow_run in workflow_runs:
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

    try:
        auto_execution_enabled = bool(
            runtime_limits is not None and allows_materialized_work_item_auto_execution(runtime_limits)
        )
    except Exception as exc:  # noqa: BLE001 - skip continuation recovery this iteration only.
        auto_execution_enabled = False
        errors.append(f"Materialized auto-execution policy check failed: {exc}")

    if auto_execution_enabled:
        try:
            execution_run_candidates = repository.list_active_service_scheduler_execution_runs(limit=50)
        except Exception as exc:  # noqa: BLE001 - skip execution-run recovery this iteration only.
            execution_run_candidates = []
            errors.append(f"Execution run continuation candidate listing failed: {exc}")
        for candidate in execution_run_candidates:
            continuation_plans_scanned += 1
            try:
                result = await continue_work_item_plan_execution_run(
                    project_id=candidate.project_id,
                    work_item_id=candidate.work_item_id,
                    plan_id=candidate.plan_id,
                    repository=repository,
                    settings=settings,
                    temporal_client=temporal_client,
                    trigger="reconciler",
                )
                continuations_enqueued += len(result.started_task_ids or [])
            except Exception as exc:  # noqa: BLE001 - missed-trigger recovery must isolate per-plan failures.
                errors.append(
                    f"Execution run continuation failed for {candidate.work_item_id}:{candidate.plan_id}: {exc}"
                )

        try:
            candidates = repository.list_materialized_plans_with_ready_continuations(limit=50)
        except Exception as exc:  # noqa: BLE001 - skip continuation recovery this iteration only.
            candidates = []
            errors.append(f"Continuation candidate listing failed: {exc}")
        execution_run_keys = {(candidate.work_item_id, candidate.plan_id) for candidate in execution_run_candidates}
        for candidate in candidates:
            if (candidate.work_item_id, candidate.plan_id) in execution_run_keys:
                continue
            continuation_plans_scanned += 1
            try:
                if repository.is_work_item_plan_parent_execution_active(candidate.work_item_id, candidate.plan_id):
                    continue
                if repository.is_work_item_plan_service_scheduler_execution_run_present(candidate.work_item_id, candidate.plan_id):
                    continue
                preflight = await start_ready_materialized_work_item_tasks(
                    project_id=candidate.project_id,
                    work_item_id=candidate.work_item_id,
                    plan_id=candidate.plan_id,
                    requested_by="reconciler_preflight",
                    repository=repository,
                    settings=settings,
                    temporal_client=temporal_client,
                    dry_run=True,
                )
                if not preflight.selected_task_ids:
                    continue
                await start_work_item_plan_execution_workflow(
                    project_id=candidate.project_id,
                    work_item_id=candidate.work_item_id,
                    plan_id=candidate.plan_id,
                    repository=repository,
                    settings=settings,
                    temporal_client=temporal_client,
                )
                continuations_enqueued += 1
            except Exception as exc:  # noqa: BLE001 - missed-trigger recovery must isolate per-plan failures.
                errors.append(
                    f"Continuation reconciliation failed for {candidate.work_item_id}:{candidate.plan_id}: {exc}"
                )

    return ReconcilerResult(
        started=started,
        acked=acked,
        failed=failed,
        backlog_reclaimed=backlog_reclaimed,
        resource_locks_expired=resource_locks_expired,
        resource_lock_backlog_requeued=resource_lock_backlog_requeued,
        terminal_reconciled=terminal_reconciled,
        continuation_plans_scanned=continuation_plans_scanned,
        continuations_enqueued=continuations_enqueued,
        errors=errors,
    )

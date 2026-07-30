from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.db.repository import (
    TASK_BLOCKED_STATUSES,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES,
    WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
    WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING,
    WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED,
    TaskRecord,
    TaskRepository,
    WorkItemPlanExecutionRunRecord,
)
from app.services.materialized_dag_scheduler import (
    StartMaterializedPlanResult,
    start_ready_materialized_work_item_tasks,
)
from app.temporal_app.workflows import IntegrationArbiterWorkflow


@dataclass(frozen=True)
class ExecutionRunContinuationResult:
    project_id: str
    work_item_id: str
    plan_id: str
    triggered: bool
    reason: str | None = None
    started_task_ids: list[str] | None = None
    execution: WorkItemPlanExecutionRunRecord | None = None
    start_result: StartMaterializedPlanResult | None = None


def _selected_task_records(repository: TaskRepository, task_ids: list[str]) -> list[TaskRecord]:
    tasks: list[TaskRecord] = []
    for task_id in task_ids:
        task = repository.get_task(task_id)
        if task is not None:
            tasks.append(task)
    return tasks


def _selected_task_snapshot(tasks: list[TaskRecord]) -> dict[str, Any]:
    running: list[str] = []
    succeeded: list[str] = []
    failed: list[str] = []
    blocked: list[str] = []
    skipped: list[str] = []
    for task in tasks:
        if task.status in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING}:
            running.append(task.id)
        elif task.status == TASK_STATUS_SUCCEEDED:
            succeeded.append(task.id)
        elif task.status in {TASK_STATUS_FAILED, TASK_STATUS_RETRY_LATER, TASK_STATUS_DEAD_LETTER, TASK_STATUS_CANCELLED}:
            failed.append(task.id)
        elif task.status in TASK_BLOCKED_STATUSES:
            blocked.append(task.id)
        else:
            skipped.append(task.id)
    return {
        "running_task_ids": running,
        "succeeded_task_ids": succeeded,
        "failed_task_ids": failed,
        "blocked_task_ids": blocked,
        "skipped_task_ids": skipped,
    }


def _blocked_task_detail(item: Any) -> dict[str, Any]:
    return {
        "taskId": item.task_id,
        "reason": item.reason,
        "upstreamTaskIds": item.upstream_task_ids,
        "gateStages": item.gate_stages,
        "resourceKey": item.resource_key,
        "conflictingTaskId": item.conflicting_task_id,
        "conflictReason": item.conflict_reason,
        "parallelizationHint": item.parallelization_hint,
    }


def _selected_terminal_result(
    tasks: list[TaskRecord],
    selected_task_ids: list[str],
    execution: WorkItemPlanExecutionRunRecord,
) -> tuple[str | None, dict[str, Any] | None, str | None]:
    selected_task_ids = list(dict.fromkeys(selected_task_ids))
    if not selected_task_ids:
        return None, None, None
    tasks_by_id = {task.id: task for task in tasks}
    execution_started_task_ids = {
        *execution.last_batch_task_ids,
        *execution.running_task_ids,
        *execution.succeeded_task_ids,
    }
    succeeded_task_ids: list[str] = []
    failed_task_ids: list[str] = []
    pending_task_ids: list[str] = []
    for task_id in selected_task_ids:
        task = tasks_by_id.get(task_id)
        status = task.status if task else None
        if status == TASK_STATUS_SUCCEEDED:
            succeeded_task_ids.append(task_id)
        elif status is None or status in {TASK_STATUS_DEAD_LETTER, TASK_STATUS_CANCELLED}:
            failed_task_ids.append(task_id)
        elif status in {TASK_STATUS_FAILED, TASK_STATUS_RETRY_LATER}:
            if task.workflow_id or task_id in execution_started_task_ids:
                failed_task_ids.append(task_id)
            else:
                pending_task_ids.append(task_id)
        else:
            pending_task_ids.append(task_id)

    if succeeded_task_ids and not failed_task_ids and not pending_task_ids:
        return WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED, None, "selected_tasks_succeeded"
    if failed_task_ids:
        status = (
            WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED
            if succeeded_task_ids
            else WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED
        )
        reason = "selected tasks partially failed" if succeeded_task_ids else "selected task failed"
        return (
            status,
            {
                "reason": reason,
                "task_id": failed_task_ids[0],
                "failed_task_ids": failed_task_ids,
                "succeeded_task_ids": succeeded_task_ids,
            },
            "selected_tasks_partial_failed" if succeeded_task_ids else "selected_task_failed",
        )
    return None, None, None


def _last_batch_integration_pending(
    repository: TaskRepository,
    work_item_id: str,
    plan_id: str,
    execution: WorkItemPlanExecutionRunRecord,
) -> list[str]:
    batch_task_ids = list(dict.fromkeys(execution.last_batch_task_ids))
    if not batch_task_ids:
        return []
    tasks = _selected_task_records(repository, batch_task_ids)
    tasks_by_id = {task.id: task for task in tasks}
    if any(tasks_by_id.get(task_id) is None or tasks_by_id[task_id].status != TASK_STATUS_SUCCEEDED for task_id in batch_task_ids):
        return []
    if repository.are_task_patch_sets_integrated(work_item_id, plan_id, batch_task_ids):
        return []
    return batch_task_ids


def _integration_result_is_blocked(result: dict[str, Any]) -> bool:
    status = result.get("normalized_status") or result.get("status")
    error = result.get("error")
    return (
        status in {"blocked", "needs_repair", "paused_for_drift"}
        or (isinstance(error, dict) and bool(error.get("blocked")))
        or result.get("reason") == "missing_patch_sets"
    )


async def _wait_for_workflow_result(handle: object) -> dict[str, Any]:
    result_fn = getattr(handle, "result", None)
    if result_fn is not None:
        result = result_fn()
        if hasattr(result, "__await__"):
            result = await result
        return result if isinstance(result, dict) else {"status": "malformed", "result": result}
    if hasattr(handle, "__await__"):
        result = await handle
        return result if isinstance(result, dict) else {"status": "malformed", "result": result}
    return {"status": "running", "handle": str(handle)}


async def _run_batch_integration(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    execution: WorkItemPlanExecutionRunRecord,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    batch_task_ids: list[str],
) -> dict[str, Any]:
    latest = repository.get_latest_integration_run(work_item_id, plan_id)
    next_attempt = (latest.attempt + 1) if latest is not None else 1
    workflow_prefix = execution.workflow_id or f"service-scheduler-{work_item_id}-{plan_id}"
    workflow_id = f"{workflow_prefix}-integration-attempt-{next_attempt}"
    options = {
        "scope": "work_item_plan_batch",
        "producing_task_ids": batch_task_ids,
        "require_patch_sets_for_task_ids": True,
        "mark_work_item_completed": False,
        "persist_integration_state": True,
        "batch_index": execution.attempt,
        "parent_workflow_id": execution.workflow_id,
        "workflow_id": workflow_id,
        "force_new_attempt": True,
    }
    handle = await temporal_client.start_workflow(
        IntegrationArbiterWorkflow.run,
        args=[project_id, work_item_id, plan_id, options],
        id=workflow_id,
        task_queue=settings.temporal_task_queue,
    )
    return await _wait_for_workflow_result(handle)


def _finalize_execution_run(
    repository: TaskRepository,
    work_item_id: str,
    plan_id: str,
    terminal_status: str,
    error: dict[str, Any] | None,
) -> WorkItemPlanExecutionRunRecord | None:
    if terminal_status == WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED:
        return repository.complete_work_item_plan_execution_run(work_item_id, plan_id)
    if terminal_status == WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED:
        return repository.partial_fail_work_item_plan_execution_run(work_item_id, plan_id, error=error)
    if terminal_status == WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED:
        return repository.fail_work_item_plan_execution_run(work_item_id, plan_id, error=error)
    return None


def _refresh_and_finalize_selected_execution_run(
    *,
    repository: TaskRepository,
    work_item_id: str,
    plan_id: str,
    selected_task_ids: list[str],
    execution: WorkItemPlanExecutionRunRecord,
    trigger: str,
    snapshot_overrides: dict[str, Any] | None = None,
) -> tuple[WorkItemPlanExecutionRunRecord | None, str | None]:
    selected_tasks = _selected_task_records(repository, selected_task_ids)
    snapshot = _selected_task_snapshot(selected_tasks)
    if snapshot_overrides:
        snapshot.update(snapshot_overrides)
    terminal_status, error, reason = _selected_terminal_result(selected_tasks, selected_task_ids, execution)
    if terminal_status == WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED:
        pending_integration = _last_batch_integration_pending(repository, work_item_id, plan_id, execution)
        if pending_integration:
            terminal_status = None
            reason = None
            error = {
                "reason": "batch_integration_required",
                "task_ids": pending_integration,
            }
    if error is not None:
        error = {**error, "trigger": trigger}
    refreshed = repository.update_work_item_plan_execution_snapshot(
        work_item_id,
        plan_id,
        **snapshot,
        last_error=error,
    )
    if terminal_status is None:
        return refreshed, None
    finalized = _finalize_execution_run(
        repository,
        work_item_id,
        plan_id,
        terminal_status,
        error,
    )
    return finalized or refreshed or execution, reason


def _inactive_result(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    reason: str,
    execution: WorkItemPlanExecutionRunRecord | None = None,
) -> ExecutionRunContinuationResult:
    return ExecutionRunContinuationResult(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        triggered=False,
        reason=reason,
        started_task_ids=[],
        execution=execution,
    )


async def continue_work_item_plan_execution_run(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object | None,
    trigger: str,
) -> ExecutionRunContinuationResult:
    execution = repository.get_work_item_plan_execution_run(work_item_id, plan_id)
    if execution is None:
        return _inactive_result(project_id=project_id, work_item_id=work_item_id, plan_id=plan_id, reason="no_execution_run")
    if execution.mode != WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER:
        return _inactive_result(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            reason="not_service_scheduler",
            execution=execution,
        )
    if execution.status in {WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING, WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED}:
        return _inactive_result(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            reason="execution_run_cancelling" if execution.status == WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING else "execution_run_inactive",
            execution=execution,
        )
    if execution.status not in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES:
        return _inactive_result(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            reason="execution_run_inactive",
            execution=execution,
        )
    selected_task_ids = list(dict.fromkeys(execution.selected_task_ids))
    if not selected_task_ids:
        return _inactive_result(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            reason="no_selected_tasks",
            execution=execution,
        )

    refreshed, terminal_reason = _refresh_and_finalize_selected_execution_run(
        repository=repository,
        work_item_id=work_item_id,
        plan_id=plan_id,
        selected_task_ids=selected_task_ids,
        execution=execution,
        trigger=trigger,
    )
    if terminal_reason is not None:
        return ExecutionRunContinuationResult(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            triggered=True,
            reason=terminal_reason,
            started_task_ids=[],
            execution=refreshed or execution,
        )
    execution = refreshed or execution

    pending_integration = _last_batch_integration_pending(repository, work_item_id, plan_id, execution)
    if pending_integration:
        if temporal_client is None:
            refreshed = repository.update_work_item_plan_execution_snapshot(
                work_item_id,
                plan_id,
                last_error={
                    "reason": "batch_integration_required",
                    "task_ids": pending_integration,
                    "trigger": trigger,
                },
            )
            return ExecutionRunContinuationResult(
                project_id=project_id,
                work_item_id=work_item_id,
                plan_id=plan_id,
                triggered=True,
                reason="batch_integration_required",
                started_task_ids=[],
                execution=refreshed or execution,
            )
        integration_result = await _run_batch_integration(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            execution=execution,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            batch_task_ids=pending_integration,
        )
        if _integration_result_is_blocked(integration_result):
            refreshed = repository.block_work_item_plan_execution_run(
                work_item_id,
                plan_id,
                error={
                    "reason": "batch integration blocked",
                    "task_ids": pending_integration,
                    "integration_result": integration_result,
                    "trigger": trigger,
                },
            )
            return ExecutionRunContinuationResult(
                project_id=project_id,
                work_item_id=work_item_id,
                plan_id=plan_id,
                triggered=True,
                reason="batch_integration_blocked",
                started_task_ids=[],
                execution=refreshed or execution,
            )
        integration_status = integration_result.get("normalized_status") or integration_result.get("status")
        if integration_status != "passed":
            refreshed = repository.fail_work_item_plan_execution_run(
                work_item_id,
                plan_id,
                error={
                    "reason": "batch integration did not pass",
                    "task_ids": pending_integration,
                    "integration_result": integration_result,
                    "trigger": trigger,
                },
            )
            return ExecutionRunContinuationResult(
                project_id=project_id,
                work_item_id=work_item_id,
                plan_id=plan_id,
                triggered=True,
                reason="batch_integration_failed",
                started_task_ids=[],
                execution=refreshed or execution,
            )
        refreshed, terminal_reason = _refresh_and_finalize_selected_execution_run(
            repository=repository,
            work_item_id=work_item_id,
            plan_id=plan_id,
            selected_task_ids=selected_task_ids,
            execution=execution,
            trigger=trigger,
        )
        if terminal_reason is not None:
            return ExecutionRunContinuationResult(
                project_id=project_id,
                work_item_id=work_item_id,
                plan_id=plan_id,
                triggered=True,
                reason=terminal_reason,
                started_task_ids=[],
                execution=refreshed or execution,
            )
        execution = refreshed or execution

    result = await start_ready_materialized_work_item_tasks(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        requested_by=f"execution_run_continuation:{trigger}",
        repository=repository,
        settings=settings,
        temporal_client=temporal_client,
        max_parallel=execution.max_parallel,
        start_mode=(execution.start_mode or "enqueue") if temporal_client is not None else "enqueue",
        task_ids=selected_task_ids,
    )
    refreshed, terminal_reason = _refresh_and_finalize_selected_execution_run(
        repository=repository,
        work_item_id=work_item_id,
        plan_id=plan_id,
        selected_task_ids=selected_task_ids,
        execution=execution,
        trigger=trigger,
        snapshot_overrides={
            "last_batch_task_ids": [task.task_id for task in result.started],
            "blocked_task_ids": [item.task_id for item in result.blocked],
            "blocked_task_details": [_blocked_task_detail(item) for item in result.blocked],
            "skipped_task_ids": [item.task_id for item in result.skipped],
        },
    )

    started_task_ids = [task.task_id for task in result.started]
    return ExecutionRunContinuationResult(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        triggered=True,
        reason=None,
        started_task_ids=started_task_ids,
        execution=refreshed or execution,
        start_result=result,
    )


def refresh_service_scheduler_execution_run_terminal_state(
    *,
    repository: TaskRepository,
    work_item_id: str,
    plan_id: str,
    trigger: str,
) -> WorkItemPlanExecutionRunRecord | None:
    execution = repository.get_work_item_plan_execution_run(work_item_id, plan_id)
    if execution is None:
        return None
    if execution.mode != WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER:
        return repository.update_work_item_plan_execution_snapshot(work_item_id, plan_id)
    if execution.status in {WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING, WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED}:
        return repository.update_work_item_plan_execution_snapshot(work_item_id, plan_id)
    if execution.status not in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES:
        return repository.update_work_item_plan_execution_snapshot(work_item_id, plan_id)
    selected_task_ids = list(dict.fromkeys(execution.selected_task_ids))
    if not selected_task_ids:
        return repository.update_work_item_plan_execution_snapshot(work_item_id, plan_id)
    refreshed, _terminal_reason = _refresh_and_finalize_selected_execution_run(
        repository=repository,
        work_item_id=work_item_id,
        plan_id=plan_id,
        selected_task_ids=selected_task_ids,
        execution=execution,
        trigger=trigger,
    )
    return refreshed or execution


async def continue_execution_runs_for_task(
    *,
    task_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object | None,
    trigger: str,
) -> dict[str, Any]:
    links = repository.list_materialized_task_links_for_task(task_id)
    plan_keys: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for link in links:
        work_item = repository.get_work_item(link.work_item_id)
        if work_item is None:
            continue
        key = (work_item.project_id, link.work_item_id, link.plan_id)
        if key in seen:
            continue
        seen.add(key)
        plan_keys.append(key)

    enqueued_task_ids: list[str] = []
    errors: list[str] = []
    triggered = 0
    for project_id, work_item_id, plan_id in plan_keys:
        try:
            result = await continue_work_item_plan_execution_run(
                project_id=project_id,
                work_item_id=work_item_id,
                plan_id=plan_id,
                repository=repository,
                settings=settings,
                temporal_client=temporal_client,
                trigger=trigger,
            )
        except Exception as exc:  # noqa: BLE001 - continuation must not undo the triggering state change.
            errors.append(f"{work_item_id}:{plan_id}:{exc}")
            continue
        if result.triggered:
            triggered += 1
        enqueued_task_ids.extend(result.started_task_ids or [])

    return {
        "plan_count": len(plan_keys),
        "triggered_plan_count": triggered,
        "enqueued_task_ids": enqueued_task_ids,
        "errors": errors,
    }

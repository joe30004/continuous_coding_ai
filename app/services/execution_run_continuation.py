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
    TaskRecord,
    TaskRepository,
    WorkItemPlanExecutionRunRecord,
)
from app.services.materialized_dag_scheduler import StartMaterializedPlanResult, start_ready_materialized_work_item_tasks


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


def _selected_task_snapshot(tasks: list[TaskRecord]) -> dict[str, list[str]]:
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
    }


def _failed_selected_task(tasks: list[TaskRecord], execution: WorkItemPlanExecutionRunRecord) -> TaskRecord | None:
    execution_started_task_ids = {
        *execution.last_batch_task_ids,
        *execution.running_task_ids,
        *execution.succeeded_task_ids,
    }
    for task in tasks:
        if task.status in {TASK_STATUS_DEAD_LETTER, TASK_STATUS_CANCELLED}:
            return task
        if task.status == TASK_STATUS_FAILED and (task.workflow_id or task.id in execution_started_task_ids):
            return task
    return None


def _all_selected_succeeded(tasks: list[TaskRecord], selected_task_ids: list[str]) -> bool:
    statuses_by_id = {task.id: task.status for task in tasks}
    return bool(selected_task_ids) and all(statuses_by_id.get(task_id) == TASK_STATUS_SUCCEEDED for task_id in selected_task_ids)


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

    selected_tasks = _selected_task_records(repository, selected_task_ids)
    failed_task = _failed_selected_task(selected_tasks, execution)
    if failed_task is not None:
        refreshed = repository.update_work_item_plan_execution_snapshot(
            work_item_id,
            plan_id,
            **_selected_task_snapshot(selected_tasks),
            last_error={"reason": "selected task failed", "task_id": failed_task.id, "trigger": trigger},
        )
        failed = repository.fail_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            error={"reason": "selected task failed", "task_id": failed_task.id, "trigger": trigger},
        )
        return ExecutionRunContinuationResult(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            triggered=True,
            reason="selected_task_failed",
            started_task_ids=[],
            execution=failed or refreshed or execution,
        )
    if _all_selected_succeeded(selected_tasks, selected_task_ids):
        refreshed = repository.update_work_item_plan_execution_snapshot(
            work_item_id,
            plan_id,
            **_selected_task_snapshot(selected_tasks),
        )
        completed = repository.complete_work_item_plan_execution_run(work_item_id, plan_id)
        return ExecutionRunContinuationResult(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            triggered=True,
            reason="selected_tasks_succeeded",
            started_task_ids=[],
            execution=completed or refreshed or execution,
        )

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
    selected_tasks = _selected_task_records(repository, selected_task_ids)
    snapshot = _selected_task_snapshot(selected_tasks)
    snapshot.update(
        {
            "last_batch_task_ids": [task.task_id for task in result.started],
            "blocked_task_ids": [item.task_id for item in result.blocked],
            "blocked_task_details": [_blocked_task_detail(item) for item in result.blocked],
            "skipped_task_ids": [item.task_id for item in result.skipped],
        }
    )
    refreshed = repository.update_work_item_plan_execution_snapshot(
        work_item_id,
        plan_id,
        **snapshot,
    )
    failed_task = _failed_selected_task(selected_tasks, refreshed or execution)
    if failed_task is not None:
        refreshed = repository.fail_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            error={"reason": "selected task failed", "task_id": failed_task.id, "trigger": trigger},
        ) or refreshed
    elif _all_selected_succeeded(selected_tasks, selected_task_ids):
        refreshed = repository.complete_work_item_plan_execution_run(work_item_id, plan_id) or refreshed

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

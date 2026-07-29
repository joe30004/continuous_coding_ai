from __future__ import annotations

from typing import Any

from app.api.schemas import (
    ApprovalRequestResponse,
    ExecutionRunBlockedDetailResponse,
    ExecutionRunDetailResponse,
    ExecutionRunNextActionResponse,
    ResourceLockResponse,
    TaskSummary,
    WorkItemPlanExecutionRunResponse,
    WorkItemPlanSummaryResponse,
    WorkItemResponse,
)
from app.db.repository import (
    APPROVAL_STATUS_PENDING,
    STARTABLE_STATUSES,
    TASK_BLOCKED_STATUSES,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_NEEDS_HUMAN,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TASK_STATUS_WAITING_FOR_APPROVAL,
    WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES,
    WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
    WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED,
    TaskRepository,
)
from app.services.execution_run_continuation import (
    refresh_service_scheduler_execution_run_terminal_state,
)

_FAILED_TASK_STATUSES = {
    TASK_STATUS_FAILED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_CANCELLED,
}
_RUNNING_TASK_STATUSES = {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING}


def execution_run_id(execution) -> str:
    return execution.workflow_id or f"{execution.work_item_id}:{execution.plan_id}:attempt-{execution.attempt}"


def to_work_item_plan_execution_response(execution) -> WorkItemPlanExecutionRunResponse:
    return WorkItemPlanExecutionRunResponse(
        work_item_id=execution.work_item_id,
        plan_id=execution.plan_id,
        execution_run_id=execution_run_id(execution),
        mode=execution.mode,
        workflow_id=execution.workflow_id,
        workflow_run_id=execution.workflow_run_id,
        status=execution.status,
        failure_policy=execution.failure_policy,
        max_parallel=execution.max_parallel,
        started_at=execution.started_at,
        completed_at=execution.completed_at,
        running_task_ids=execution.running_task_ids,
        succeeded_task_ids=execution.succeeded_task_ids,
        failed_task_ids=execution.failed_task_ids,
        blocked_task_ids=execution.blocked_task_ids,
        blocked_task_details=execution.blocked_task_details,
        skipped_task_ids=execution.skipped_task_ids,
        last_batch_task_ids=execution.last_batch_task_ids,
        selected_task_ids=execution.selected_task_ids,
        start_mode=execution.start_mode,
        counts=execution.counts,
        last_error=execution.last_error,
        attempt=execution.attempt,
    )


def to_task_summary(task, parallel_status=None) -> TaskSummary:
    return TaskSummary(
        id=task.id,
        project_id=task.project_id,
        title=task.title,
        status=task.status,
        workflow_id=task.workflow_id,
        workflow_run_id=task.workflow_run_id,
        workflow_definition_id=task.workflow_definition_id,
        workflow_definition_version=task.workflow_definition_version,
        workflow_definition_sha256=task.workflow_definition_sha256,
        created_at=task.created_at,
        updated_at=task.updated_at,
        parallel_status=parallel_status.__dict__ if parallel_status is not None else None,
    )


def _value(payload: dict[str, Any], snake: str, camel: str | None = None) -> Any:
    if snake in payload:
        return payload[snake]
    if camel is not None and camel in payload:
        return payload[camel]
    return None


def _text_contains(value: object, *needles: str) -> bool:
    text = str(value or "").lower()
    return any(needle in text for needle in needles)


def _blocked_category(detail: dict[str, Any]) -> str:
    reason = _value(detail, "reason")
    if _value(detail, "gate_stages", "gateStages") or _text_contains(reason, "human", "approval", "gate"):
        return "human"
    if (
        _value(detail, "resource_key", "resourceKey")
        or _value(detail, "conflicting_task_id", "conflictingTaskId")
        or _value(detail, "conflict_reason", "conflictReason")
        or _text_contains(reason, "resource", "lock")
    ):
        return "resource"
    if _text_contains(reason, "capacity", "parallel", "concurrency", "slot"):
        return "capacity"
    if _text_contains(reason, "failed", "dead_letter", "dead-letter", "cancelled"):
        return "hard_failed"
    if _value(detail, "upstream_task_ids", "upstreamTaskIds") or _text_contains(reason, "dependency", "upstream"):
        return "dependency"
    return "unknown"


def _blocked_detail_response(detail: dict[str, Any]) -> ExecutionRunBlockedDetailResponse:
    return ExecutionRunBlockedDetailResponse(
        task_id=_value(detail, "task_id", "taskId") or "",
        reason=str(_value(detail, "reason") or "blocked"),
        category=_blocked_category(detail),
        upstream_task_ids=_value(detail, "upstream_task_ids", "upstreamTaskIds"),
        gate_stages=_value(detail, "gate_stages", "gateStages"),
        resource_key=_value(detail, "resource_key", "resourceKey")
        or _value(detail, "requested_resource_key", "requestedResourceKey")
        or _value(detail, "blocking_resource_key", "blockingResourceKey"),
        conflicting_task_id=_value(detail, "conflicting_task_id", "conflictingTaskId")
        or _value(detail, "blocking_task_id", "blockingTaskId"),
        conflict_reason=_value(detail, "conflict_reason", "conflictReason") or _value(detail, "reason"),
        parallelization_hint=_value(detail, "parallelization_hint", "parallelizationHint"),
    )


def _resource_lock_blocking_from_task_detail(detail) -> dict[str, Any] | None:
    for event in reversed(detail.events):
        if event.type == "TASK_BLOCKED_BY_RESOURCE_LOCK" and isinstance(event.payload, dict):
            return event.payload
    for run in reversed(detail.workflow_runs):
        if isinstance(run.error, dict):
            error_type = str(run.error.get("type") or run.error.get("error_type") or "")
            reason = str(run.error.get("reason") or run.error.get("message") or "")
            if "RESOURCE_LOCK" in error_type.upper() or "resource_lock" in reason.lower():
                return run.error
    return None


def _filter_related_locks(locks, task_ids: set[str], blocked_details: list[ExecutionRunBlockedDetailResponse]):
    resource_keys = {detail.resource_key for detail in blocked_details if detail.resource_key}
    conflicting_task_ids = {
        detail.conflicting_task_id for detail in blocked_details if detail.conflicting_task_id
    }
    filtered = []
    seen_ids: set[str] = set()
    for lock in locks:
        if lock.id in seen_ids:
            continue
        if lock.task_id in task_ids or lock.task_id in conflicting_task_ids or lock.resource_key in resource_keys:
            filtered.append(lock)
            seen_ids.add(lock.id)
    return filtered


def _next_action(
    *,
    execution,
    running: list[TaskSummary],
    retryable_task_ids: list[str],
    blocked_details: list[ExecutionRunBlockedDetailResponse],
    human_gates: list[ApprovalRequestResponse],
    resource_locks: list[ResourceLockResponse],
    cancellable: bool,
    continuable: bool,
) -> ExecutionRunNextActionResponse:
    if execution.status == WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED:
        return ExecutionRunNextActionResponse(
            action="completed",
            label="Execution completed",
            reason="All selected tasks have completed.",
            enabled=False,
        )
    if running:
        return ExecutionRunNextActionResponse(
            action="wait_running_tasks",
            label="Wait for running tasks",
            reason="One or more selected tasks are currently queued or running.",
            enabled=False,
            target_type="task",
            target_ids=[task.id for task in running],
        )
    human_blockers = [detail for detail in blocked_details if detail.category == "human"]
    if human_gates or human_blockers:
        return ExecutionRunNextActionResponse(
            action="resolve_human_gate",
            label="Resolve human gate",
            reason="A pending human approval is blocking this execution run.",
            enabled=False,
            target_type="approval",
            target_ids=[gate.id for gate in human_gates] or [detail.task_id for detail in human_blockers],
        )
    resource_blockers = [detail for detail in blocked_details if detail.category == "resource"]
    if resource_blockers or resource_locks:
        return ExecutionRunNextActionResponse(
            action="release_or_wait_resource_lock",
            label="Release or wait for resource lock",
            reason="A resource lock is blocking this execution run.",
            enabled=False,
            target_type="resource_lock",
            target_ids=[lock.id for lock in resource_locks] or [detail.task_id for detail in resource_blockers],
        )
    if continuable:
        return ExecutionRunNextActionResponse(
            action="continue_ready_tasks",
            label="Continue ready tasks",
            reason="Ready selected tasks can be started now.",
            enabled=True,
            target_type="execution_run",
            target_ids=[execution_run_id(execution)],
        )
    if retryable_task_ids:
        return ExecutionRunNextActionResponse(
            action="retry_failed_tasks",
            label="Retry failed tasks",
            reason="Failed selected tasks can be reset and retried.",
            enabled=True,
            target_type="task",
            target_ids=retryable_task_ids,
        )
    if cancellable:
        return ExecutionRunNextActionResponse(
            action="cancel_available",
            label="Cancel execution run",
            reason="The execution run is still active and can be cancelled.",
            enabled=True,
            target_type="execution_run",
            target_ids=[execution_run_id(execution)],
        )
    if execution.status in {
        WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED,
        WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED,
        WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED,
    }:
        return ExecutionRunNextActionResponse(
            action="failed_terminal",
            label="Execution ended",
            reason="The execution run is terminal and has no retryable selected tasks.",
            enabled=False,
        )
    return ExecutionRunNextActionResponse(
        action="no_action_available",
        label="No action available",
        reason="There is no backend action available for the current execution state.",
        enabled=False,
    )


def build_execution_run_detail(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: TaskRepository,
) -> ExecutionRunDetailResponse | None:
    execution = refresh_service_scheduler_execution_run_terminal_state(
        repository=repository,
        work_item_id=work_item_id,
        plan_id=plan_id,
        trigger="api_execution_detail",
    )
    if execution is None:
        return None

    context = repository.get_work_item_execution_context(work_item_id, plan_id)
    if context is None:
        return None

    selected_task_ids = list(dict.fromkeys(execution.selected_task_ids))
    if not selected_task_ids:
        selected_task_ids = list(dict.fromkeys(task.id for task in context.tasks))
    selected_task_id_set = set(selected_task_ids)

    tasks = [task for task in context.tasks if not selected_task_id_set or task.id in selected_task_id_set]
    tasks_by_id = {task.id: task for task in tasks}

    running_ids = set(execution.running_task_ids)
    succeeded_ids = set(execution.succeeded_task_ids)
    failed_ids = set(execution.failed_task_ids)
    blocked_ids = set(execution.blocked_task_ids)
    skipped_ids = set(execution.skipped_task_ids)

    def task_summaries(task_ids: set[str], statuses: set[str] | None = None) -> list[TaskSummary]:
        records = []
        for task in tasks:
            if task.id in task_ids or (statuses is not None and task.status in statuses):
                records.append(to_task_summary(task))
        return records

    all_summaries = [to_task_summary(task) for task in tasks]
    running = task_summaries(running_ids, _RUNNING_TASK_STATUSES)
    succeeded = task_summaries(succeeded_ids, {TASK_STATUS_SUCCEEDED})
    failed = task_summaries(failed_ids, _FAILED_TASK_STATUSES)
    blocked = task_summaries(blocked_ids, TASK_BLOCKED_STATUSES)
    skipped = task_summaries(skipped_ids)

    blocked_details = [_blocked_detail_response(detail) for detail in execution.blocked_task_details]
    blocked_task_ids_with_details = {detail.task_id for detail in blocked_details if detail.task_id}
    for task in tasks:
        if task.id in blocked_task_ids_with_details:
            continue
        if task.status in {TASK_STATUS_NEEDS_HUMAN, TASK_STATUS_WAITING_FOR_APPROVAL}:
            blocked_details.append(
                ExecutionRunBlockedDetailResponse(
                    task_id=task.id,
                    reason="human_gate_pending",
                    category="human",
                )
            )
        elif task.status == TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK:
            detail = repository.get_task_detail(task.id)
            payload = _resource_lock_blocking_from_task_detail(detail) if detail is not None else None
            if payload is not None:
                blocked_details.append(_blocked_detail_response({"task_id": task.id, **payload}))
            else:
                blocked_details.append(
                    ExecutionRunBlockedDetailResponse(
                        task_id=task.id,
                        reason="resource_lock_blocked",
                        category="resource",
                    )
                )

    human_gate_records = repository.list_human_gate_approval_requests(
        project_id=project_id,
        status=APPROVAL_STATUS_PENDING,
        limit=200,
    )
    human_gates = [
        ApprovalRequestResponse(**approval.__dict__)
        for approval in human_gate_records
        if approval.task_id in selected_task_id_set
    ]

    active_lock_records = list(context.active_resource_locks)
    if any(detail.category == "resource" for detail in blocked_details):
        active_lock_records.extend(repository.list_active_resource_locks(project_id=project_id, limit=500))
    related_lock_records = _filter_related_locks(active_lock_records, selected_task_id_set, blocked_details)
    resource_locks = [ResourceLockResponse(**lock.__dict__) for lock in related_lock_records]

    retryable_task_ids = [
        task_id
        for task_id in execution.failed_task_ids
        if task_id in tasks_by_id and tasks_by_id[task_id].status in _FAILED_TASK_STATUSES | STARTABLE_STATUSES
    ]
    cancellable = execution.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES
    continuable = (
        execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER
        and execution.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES
        and bool(execution.selected_task_ids)
        and not running
        and any(
            task.status in STARTABLE_STATUSES
            and task.id not in succeeded_ids
            and task.id not in failed_ids
            for task in tasks
        )
        and not human_gates
        and not any(detail.category in {"human", "resource"} for detail in blocked_details)
    )

    return ExecutionRunDetailResponse(
        execution=to_work_item_plan_execution_response(execution),
        work_item=WorkItemResponse(**context.work_item.__dict__),
        plan=WorkItemPlanSummaryResponse(**context.current_plan.__dict__) if context.current_plan is not None else None,
        tasks=all_summaries,
        running=running,
        succeeded=succeeded,
        failed=failed,
        blocked=blocked,
        skipped=skipped,
        blocked_details=blocked_details,
        human_gates=human_gates,
        resource_locks=resource_locks,
        retryable_task_ids=retryable_task_ids,
        cancellable=cancellable,
        continuable=continuable,
        next_action=_next_action(
            execution=execution,
            running=running,
            retryable_task_ids=retryable_task_ids,
            blocked_details=blocked_details,
            human_gates=human_gates,
            resource_locks=resource_locks,
            cancellable=cancellable,
            continuable=continuable,
        ),
    )

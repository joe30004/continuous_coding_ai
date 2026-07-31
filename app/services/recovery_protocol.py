from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.repository import (
    STARTABLE_STATUSES,
    WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
    WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
    WORK_ITEM_PLAN_EXECUTION_STATUS_BLOCKED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING,
    WORK_ITEM_PLAN_EXECUTION_STATUS_RUNNING,
    WORKFLOW_START_OUTBOX_ACKED,
    TaskRepository,
)
from app.services.execution_run_continuation import continue_work_item_plan_execution_run
from app.services.task_starter import (
    TaskStartConflictError,
    TaskStartNotFoundError,
    start_existing_task_workflow,
)
from app.services.work_item_observability import WorkItemObservabilityService
from app.services.work_item_plan_execution_starter import start_work_item_plan_execution_workflow
from app.temporal_app.workflows import TaskWorkflow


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


async def _describe_workflow_run_id(temporal_client: object, workflow_id: str) -> str | None:
    get_handle = getattr(temporal_client, "get_workflow_handle", None)
    if get_handle is None:
        return None
    handle = get_handle(workflow_id)
    run_id = _workflow_run_id_from_object(handle)
    describe = getattr(handle, "describe", None)
    if describe is None:
        return run_id
    description = await describe()
    return _workflow_run_id_from_object(description) or run_id


@dataclass(frozen=True)
class RecoveryOperationResult:
    target_type: str
    target_id: str
    action: str
    status: str
    reason: str | None = None
    affected_task_ids: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


def _noop(
    *,
    target_type: str,
    target_id: str,
    action: str,
    reason: str,
    details: dict[str, Any] | None = None,
) -> RecoveryOperationResult:
    return RecoveryOperationResult(
        target_type=target_type,
        target_id=target_id,
        action=action,
        status="noop",
        reason=reason,
        details=details or {},
    )


def _performed(
    *,
    target_type: str,
    target_id: str,
    action: str,
    reason: str | None = None,
    affected_task_ids: list[str] | None = None,
    details: dict[str, Any] | None = None,
) -> RecoveryOperationResult:
    return RecoveryOperationResult(
        target_type=target_type,
        target_id=target_id,
        action=action,
        status="performed",
        reason=reason,
        affected_task_ids=affected_task_ids or [],
        details=details or {},
    )


async def recover_task_start(
    *,
    task_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    reason: str | None = None,
    dry_run: bool = False,
) -> RecoveryOperationResult:
    task = repository.get_task(task_id)
    if task is None:
        raise TaskStartNotFoundError("Task not found")

    outbox = repository.get_workflow_start_outbox(task_id)
    materialized_links = repository.list_materialized_task_links_for_task(task_id)
    allowed_materialized_link = next(
        (
            link
            for link in materialized_links
            if repository.is_materialized_task_start_allowed_for_service_scheduler(
                task_id,
                work_item_id=link.work_item_id,
                plan_id=link.plan_id,
            )
        ),
        None,
    )
    if materialized_links and allowed_materialized_link is None:
        raise TaskStartConflictError(
            "Materialized WorkItem task start is controlled by WorkItemPlanExecutionWorkflow"
        )
    if task.workflow_id and (outbox is None or outbox.status == WORKFLOW_START_OUTBOX_ACKED):
        return _noop(
            target_type="task",
            target_id=task_id,
            action="recover_start",
            reason="task_already_started",
            details={"workflowId": task.workflow_id, "workflowRunId": task.workflow_run_id},
        )
    if task.status not in STARTABLE_STATUSES and outbox is None:
        return _noop(
            target_type="task",
            target_id=task_id,
            action="recover_start",
            reason="task_not_startable",
            details={"status": task.status},
        )
    if dry_run:
        return _noop(
            target_type="task",
            target_id=task_id,
            action="recover_start",
            reason="dry_run",
            details={"status": task.status, "workflowId": task.workflow_id},
        )

    if outbox is not None and task.workflow_id:
        if dry_run:
            return _noop(
                target_type="task",
                target_id=task_id,
                action="recover_start",
                reason="dry_run",
                details={"status": outbox.status, "workflowId": task.workflow_id},
            )
        run_id = outbox.temporal_run_id or task.workflow_run_id
        try:
            if run_id is None:
                handle = await temporal_client.start_workflow(
                    TaskWorkflow.run,
                    task_id,
                    id=task.workflow_id,
                    task_queue=outbox.task_queue,
                )
                run_id = _workflow_run_id_from_object(handle)
        except WorkflowAlreadyStartedError:
            run_id = await _describe_workflow_run_id(temporal_client, task.workflow_id) or run_id
        updated = repository.ack_workflow_start_outbox(
            task_id=task_id,
            workflow_id=task.workflow_id,
            workflow_run_id=run_id,
        )
        details = {"workflowId": task.workflow_id, "workflowRunId": run_id, "status": updated.status if updated else task.status}
        repository.append_event(
            task_id,
            "RECOVERY_OPERATION",
            "Task workflow start outbox recovered",
            {"action": "recover_start", "reason": reason, **details},
            idempotency_key=f"recovery:task-recover-start:{task_id}:{task.workflow_id}",
        )
        return _performed(
            target_type="task",
            target_id=task_id,
            action="recover_start",
            reason="outbox_recovered",
            affected_task_ids=[task_id],
            details=details,
        )

    try:
        result = await start_existing_task_workflow(
            task_id=task_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            materialized_work_item_id=allowed_materialized_link.work_item_id if allowed_materialized_link else None,
            materialized_plan_id=allowed_materialized_link.plan_id if allowed_materialized_link else None,
            materialized_start_mode=WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER if allowed_materialized_link else None,
        )
    except TaskStartConflictError:
        task = repository.get_task(task_id)
        if not task or not task.workflow_id:
            raise
        workflow_run_id = task.workflow_run_id
        try:
            handle = temporal_client.get_workflow_handle(task.workflow_id)
            describe = getattr(handle, "describe", None)
            if describe is not None:
                description = await describe()
                for attribute in ("result_run_id", "run_id", "first_execution_run_id"):
                    value = getattr(description, attribute, None)
                    if value:
                        workflow_run_id = str(value)
                        break
                execution_obj = getattr(description, "execution", None)
                if workflow_run_id is None and execution_obj is not None:
                    value = getattr(execution_obj, "run_id", None)
                    if value:
                        workflow_run_id = str(value)
        except Exception:
            workflow_run_id = task.workflow_run_id
        repository.ack_workflow_start_outbox(
            task_id=task_id,
            workflow_id=task.workflow_id,
            workflow_run_id=workflow_run_id,
        )
        result_details = {"workflowId": task.workflow_id, "workflowRunId": workflow_run_id}
        repository.append_event(
            task_id,
            "RECOVERY_OPERATION",
            "Task workflow start recovery confirmed existing workflow",
            {"action": "recover_start", "reason": reason, **result_details},
            idempotency_key=f"recovery:task-recover-start:{task_id}:{task.workflow_id}",
        )
        return _performed(
            target_type="task",
            target_id=task_id,
            action="recover_start",
            reason="existing_workflow_acked",
            affected_task_ids=[task_id],
            details=result_details,
        )
    except WorkflowAlreadyStartedError:
        task = repository.get_task(task_id)
        if not task or not task.workflow_id:
            raise
        repository.ack_workflow_start_outbox(
            task_id=task_id,
            workflow_id=task.workflow_id,
            workflow_run_id=task.workflow_run_id,
        )
        result_details = {"workflowId": task.workflow_id, "workflowRunId": task.workflow_run_id}
        return _performed(
            target_type="task",
            target_id=task_id,
            action="recover_start",
            reason="already_started_recovered",
            affected_task_ids=[task_id],
            details=result_details,
        )

    details = {"workflowId": result.workflow_id, "workflowRunId": result.workflow_run_id, "status": result.status}
    repository.append_event(
        task_id,
        "RECOVERY_OPERATION",
        "Task workflow start recovered",
        {"action": "recover_start", "reason": reason, **details},
        idempotency_key=f"recovery:task-recover-start:{task_id}:{result.workflow_id}",
    )
    return _performed(
        target_type="task",
        target_id=task_id,
        action="recover_start",
        reason="workflow_start_recovered",
        affected_task_ids=[task_id],
        details=details,
    )


async def recover_execution_run(
    *,
    execution_run_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object | None,
    reason: str | None = None,
    dry_run: bool = False,
) -> RecoveryOperationResult:
    execution = repository.get_work_item_plan_execution_run_by_id(execution_run_id)
    if execution is None:
        return _noop(
            target_type="execution_run",
            target_id=execution_run_id,
            action="recover",
            reason="execution_run_not_found",
        )
    if execution.status in {WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED, WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING}:
        return _noop(
            target_type="execution_run",
            target_id=execution_run_id,
            action="recover",
            reason="execution_run_cancelled",
            details={"status": execution.status},
        )
    if execution.mode != WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER:
        return _noop(
            target_type="execution_run",
            target_id=execution_run_id,
            action="recover",
            reason="not_service_scheduler",
            details={"mode": execution.mode, "status": execution.status},
        )
    if execution.status not in {WORK_ITEM_PLAN_EXECUTION_STATUS_RUNNING, WORK_ITEM_PLAN_EXECUTION_STATUS_BLOCKED}:
        return _noop(
            target_type="execution_run",
            target_id=execution_run_id,
            action="recover",
            reason="execution_run_inactive",
            details={"status": execution.status},
        )
    if dry_run:
        return _noop(
            target_type="execution_run",
            target_id=execution_run_id,
            action="recover",
            reason="dry_run",
            details={"status": execution.status},
        )

    continuation = await continue_work_item_plan_execution_run(
        project_id=repository.get_work_item(execution.work_item_id).project_id,  # type: ignore[union-attr]
        work_item_id=execution.work_item_id,
        plan_id=execution.plan_id,
        repository=repository,
        settings=settings,
        temporal_client=temporal_client,
        trigger="recovery_protocol",
    )
    status = "performed" if continuation.triggered else "noop"
    return RecoveryOperationResult(
        target_type="execution_run",
        target_id=execution_run_id,
        action="recover",
        status=status,
        reason=continuation.reason or reason,
        affected_task_ids=continuation.started_task_ids or [],
        details={"workItemId": execution.work_item_id, "planId": execution.plan_id},
    )


async def recover_work_item(
    *,
    project_id: str,
    work_item_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    plan_id: str | None = None,
    action: str | None = None,
    target_id: str | None = None,
    reason: str | None = None,
    dry_run: bool = False,
) -> RecoveryOperationResult:
    actions_payload = WorkItemObservabilityService(repository).recovery_actions(work_item_id, plan_id)
    if actions_payload is None:
        return _noop(
            target_type="work_item",
            target_id=work_item_id,
            action=action or "recover",
            reason="work_item_not_found",
        )
    actions = list(actions_payload.get("actions") or [])
    selected = None
    for candidate in actions:
        if action and candidate.get("action") != action:
            continue
        if target_id and candidate.get("target_id") != target_id:
            continue
        if candidate.get("enabled"):
            selected = candidate
            break
    if selected is None:
        return _noop(
            target_type="work_item",
            target_id=work_item_id,
            action=action or "recover",
            reason="no_enabled_recovery_action",
            details={"actions": actions},
        )
    selected_action = str(selected.get("action"))
    selected_target_id = selected.get("target_id")
    if selected_action == "retry_failed_task" and selected_target_id:
        task_id = str(selected_target_id)
        if dry_run:
            return _noop(
                target_type="task",
                target_id=task_id,
                action="retry_failed_task",
                reason="dry_run",
            )
        repository.reset_materialized_work_item_task_for_retry(work_item_id, task_id, actor="recovery_protocol")
        links = [
            link
            for link in repository.list_materialized_task_links_for_task(task_id)
            if link.work_item_id == work_item_id
        ]
        plan_ids = list(dict.fromkeys(link.plan_id for link in links))
        if not plan_ids:
            return _noop(
                target_type="work_item",
                target_id=work_item_id,
                action="retry_failed_task",
                reason="task_not_linked_to_work_item",
                details={"taskId": task_id},
            )
        if len(plan_ids) > 1:
            return _noop(
                target_type="work_item",
                target_id=work_item_id,
                action="retry_failed_task",
                reason="task_linked_to_multiple_plans",
                details={"taskId": task_id, "planIds": plan_ids},
            )
        work_item = repository.get_work_item(work_item_id)
        plan_id = work_item.current_plan_id if work_item and work_item.current_plan_id in plan_ids else plan_ids[0]
        execution = await start_work_item_plan_execution_workflow(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            mode=WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
            force_restart=True,
            selected_task_ids=[task_id],
        )
        return RecoveryOperationResult(
            target_type="work_item",
            target_id=work_item_id,
            action="retry_failed_task",
            status="performed",
            reason=reason or "work_item_recovery",
            affected_task_ids=[task_id],
            details={"taskId": task_id, "executionRunId": execution.workflow_id, "planId": plan_id},
        )
    return _noop(
        target_type="work_item",
        target_id=work_item_id,
        action=selected_action,
        reason="recovery_action_not_executable",
        details={"action": selected},
    )

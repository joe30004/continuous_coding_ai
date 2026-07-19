from __future__ import annotations

from dataclasses import dataclass, field

from app.config import Settings
from app.db.repository import (
    STARTABLE_STATUSES,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    WORK_ITEM_PLAN_STATUS_MATERIALIZED,
    TaskDependencyRecord,
    TaskRecord,
    TaskRepository,
)
from app.services.task_starter import (
    TaskStartConflictError,
    TaskStartError,
    TaskStartNotFoundError,
    TaskStartTemporalError,
    start_existing_task_workflow,
)

REASON_UNSATISFIED_DEPENDENCY = "unsatisfied_dependency"
REASON_HUMAN_GATE_PENDING = "human_gate_pending"
REASON_NOT_STARTABLE_STATUS = "not_startable_status"
REASON_PARALLELISM_LIMIT_REACHED = "parallelism_limit_reached"
REASON_ALREADY_RUNNING = "already_running"
REASON_ALREADY_SUCCEEDED = "already_succeeded"
REASON_DRY_RUN = "dry_run"


class StartMaterializedPlanNotFoundError(TaskStartError):
    pass


class StartMaterializedPlanConflictError(TaskStartError):
    pass


@dataclass(frozen=True)
class StartedMaterializedTask:
    task_id: str
    workflow_id: str
    workflow_run_id: str | None
    status: str


@dataclass(frozen=True)
class BlockedMaterializedTask:
    task_id: str
    reason: str
    upstream_task_ids: list[str] | None = None
    gate_stages: list[str] | None = None


@dataclass(frozen=True)
class SkippedMaterializedTask:
    task_id: str
    reason: str


@dataclass(frozen=True)
class StartMaterializedPlanResult:
    work_item_id: str
    plan_id: str
    started: list[StartedMaterializedTask] = field(default_factory=list)
    blocked: list[BlockedMaterializedTask] = field(default_factory=list)
    skipped: list[SkippedMaterializedTask] = field(default_factory=list)
    max_parallel: int | None = None
    remaining_ready_count: int = 0
    dry_run: bool = False


def _blocked_by_dependencies(
    task_id: str,
    dependencies: list[TaskDependencyRecord],
) -> BlockedMaterializedTask:
    return BlockedMaterializedTask(
        task_id=task_id,
        reason=REASON_UNSATISFIED_DEPENDENCY,
        upstream_task_ids=list(dict.fromkeys(dependency.upstream_task_id for dependency in dependencies)),
    )


def _skip_reason_for_task(task: TaskRecord) -> str:
    if task.status == TASK_STATUS_SUCCEEDED:
        return REASON_ALREADY_SUCCEEDED
    if task.status in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING} or task.workflow_id:
        return REASON_ALREADY_RUNNING
    return REASON_NOT_STARTABLE_STATUS


async def start_ready_materialized_work_item_tasks(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    requested_by: str | None,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    max_parallel: int | None = None,
    dry_run: bool = False,
) -> StartMaterializedPlanResult:
    del requested_by
    if max_parallel is not None and max_parallel < 1:
        raise StartMaterializedPlanConflictError("max_parallel must be at least 1")

    work_item = repository.get_work_item(work_item_id)
    if work_item is None or work_item.project_id != project_id:
        raise StartMaterializedPlanNotFoundError("Work item not found")
    context = repository.get_work_item_execution_context(work_item_id, plan_id)
    if context is None or context.current_plan is None:
        raise StartMaterializedPlanNotFoundError(f"Work item plan not found: {plan_id}")
    if context.current_plan.status != WORK_ITEM_PLAN_STATUS_MATERIALIZED:
        raise StartMaterializedPlanConflictError("Work item plan is not materialized")

    readiness = repository.list_materialized_plan_task_readiness(work_item_id, plan_id)
    pending_gate_stages = repository.list_pending_required_work_item_plan_human_gates(
        work_item_id,
        plan_id,
    )
    if pending_gate_stages:
        return StartMaterializedPlanResult(
            work_item_id=work_item_id,
            plan_id=plan_id,
            blocked=[
                BlockedMaterializedTask(
                    task_id=record.task.id,
                    reason=REASON_HUMAN_GATE_PENDING,
                    gate_stages=pending_gate_stages,
                )
                for record in readiness
            ],
            max_parallel=max_parallel,
            dry_run=dry_run,
        )

    ready_tasks: list[TaskRecord] = []
    blocked: list[BlockedMaterializedTask] = []
    skipped: list[SkippedMaterializedTask] = []
    for record in readiness:
        task = record.task
        if record.unsatisfied_dependencies:
            blocked.append(_blocked_by_dependencies(task.id, record.unsatisfied_dependencies))
        elif task.status in STARTABLE_STATUSES and not task.workflow_id:
            ready_tasks.append(task)
        else:
            skipped.append(SkippedMaterializedTask(task_id=task.id, reason=_skip_reason_for_task(task)))

    selected_ready_tasks = ready_tasks if max_parallel is None else ready_tasks[:max_parallel]
    remaining_ready_tasks = [] if max_parallel is None else ready_tasks[max_parallel:]
    blocked.extend(
        BlockedMaterializedTask(task_id=task.id, reason=REASON_PARALLELISM_LIMIT_REACHED)
        for task in remaining_ready_tasks
    )

    if dry_run:
        skipped.extend(
            SkippedMaterializedTask(task_id=task.id, reason=REASON_DRY_RUN)
            for task in selected_ready_tasks
        )
        return StartMaterializedPlanResult(
            work_item_id=work_item_id,
            plan_id=plan_id,
            blocked=blocked,
            skipped=skipped,
            max_parallel=max_parallel,
            remaining_ready_count=len(remaining_ready_tasks),
            dry_run=True,
        )

    started: list[StartedMaterializedTask] = []
    for task in selected_ready_tasks:
        try:
            result = await start_existing_task_workflow(
                task_id=task.id,
                repository=repository,
                settings=settings,
                temporal_client=temporal_client,
            )
        except TaskStartNotFoundError:
            skipped.append(SkippedMaterializedTask(task_id=task.id, reason=REASON_NOT_STARTABLE_STATUS))
        except TaskStartConflictError:
            current_task = repository.get_task(task.id)
            unsatisfied = repository.list_unsatisfied_task_dependencies(task.id)
            if unsatisfied:
                blocked.append(_blocked_by_dependencies(task.id, unsatisfied))
            elif current_task is None:
                skipped.append(SkippedMaterializedTask(task_id=task.id, reason=REASON_NOT_STARTABLE_STATUS))
            else:
                skipped.append(
                    SkippedMaterializedTask(
                        task_id=task.id,
                        reason=_skip_reason_for_task(current_task),
                    )
                )
        except TaskStartTemporalError:
            raise
        else:
            started.append(
                StartedMaterializedTask(
                    task_id=result.task_id,
                    workflow_id=result.workflow_id,
                    workflow_run_id=result.workflow_run_id,
                    status=result.status,
                )
            )

    return StartMaterializedPlanResult(
        work_item_id=work_item_id,
        plan_id=plan_id,
        started=started,
        blocked=blocked,
        skipped=skipped,
        max_parallel=max_parallel,
        remaining_ready_count=len(remaining_ready_tasks),
        dry_run=False,
    )

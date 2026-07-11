from __future__ import annotations

from dataclasses import dataclass, field

from app.config import Settings
from app.db.repository import BacklogItemRecord, TaskRepository
from app.services.task_starter import StartExistingTaskResult, start_existing_task_workflow


@dataclass(frozen=True)
class BacklogSchedulerItemResult:
    backlog_item: BacklogItemRecord
    task_id: str | None = None
    workflow_id: str | None = None
    workflow_run_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class BacklogSchedulerRunResult:
    project_id: str
    claimed: int = 0
    started: int = 0
    skipped: int = 0
    failed: int = 0
    items: list[BacklogSchedulerItemResult] = field(default_factory=list)


async def run_backlog_scheduler_once(
    *,
    project_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    limit: int = 1,
    claimed_by: str = "api-scheduler",
) -> BacklogSchedulerRunResult:
    limit = max(1, min(limit, 20))
    results: list[BacklogSchedulerItemResult] = []
    claimed = 0
    started = 0
    failed = 0

    for _ in range(limit):
        item = repository.claim_next_backlog_item(project_id=project_id, claimed_by=claimed_by)
        if item is None:
            break
        claimed += 1
        try:
            task = repository.create_task(
                item.title,
                item.description,
                project_id=item.project_id,
            )
            start_result: StartExistingTaskResult = await start_existing_task_workflow(
                task_id=task.id,
                repository=repository,
                settings=settings,
                temporal_client=temporal_client,
            )
            updated_item = repository.mark_backlog_item_queued(
                item.id,
                task_id=task.id,
                workflow_id=start_result.workflow_id,
                workflow_run_id=start_result.workflow_run_id,
            ) or item
            started += 1
            results.append(
                BacklogSchedulerItemResult(
                    backlog_item=updated_item,
                    task_id=task.id,
                    workflow_id=start_result.workflow_id,
                    workflow_run_id=start_result.workflow_run_id,
                )
            )
        except Exception as exc:
            failed += 1
            reason = str(exc)
            failed_item = repository.fail_backlog_item(
                item.id,
                reason=reason,
                error={"reason": reason},
            ) or item
            results.append(BacklogSchedulerItemResult(backlog_item=failed_item, error=reason))
            break

    return BacklogSchedulerRunResult(
        project_id=project_id,
        claimed=claimed,
        started=started,
        skipped=0 if claimed else 1,
        failed=failed,
        items=results,
    )

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.db.repository import TaskRecord, TaskRepository, TaskTemplateRecord
from app.services.task_starter import (
    StartExistingTaskResult,
    TaskStartTemporalError,
    start_existing_task_workflow,
)

TEMPLATE_TASK_START_RETRY_LATER = "START_RETRY_LATER"


@dataclass(frozen=True)
class CreateAndStartTemplateTaskResult:
    template: TaskTemplateRecord
    task: TaskRecord
    start: StartExistingTaskResult | None
    start_error: str | None = None

    @property
    def start_status(self) -> str:
        return self.start.status if self.start is not None else TEMPLATE_TASK_START_RETRY_LATER

    @property
    def start_workflow_id(self) -> str | None:
        if self.start is not None:
            return self.start.workflow_id
        return self.task.workflow_id

    @property
    def start_workflow_run_id(self) -> str | None:
        if self.start is not None:
            return self.start.workflow_run_id
        return self.task.workflow_run_id


async def create_and_start_task_from_template(
    *,
    template_id: str,
    description: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
) -> CreateAndStartTemplateTaskResult:
    task, template = repository.create_task_from_template(
        template_id=template_id,
        description=description,
    )
    try:
        start = await start_existing_task_workflow(
            task_id=task.id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
        )
    except TaskStartTemporalError as exc:
        updated_task = repository.get_task(task.id) or task
        return CreateAndStartTemplateTaskResult(
            template=template,
            task=updated_task,
            start=None,
            start_error=str(exc),
        )

    updated_task = repository.get_task(task.id) or task
    return CreateAndStartTemplateTaskResult(
        template=template,
        task=updated_task,
        start=start,
    )

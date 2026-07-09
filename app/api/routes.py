from inspect import isawaitable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from temporalio.exceptions import WorkflowAlreadyStartedError

from app.api.schemas import (
    ArtifactResponse,
    CreateTaskRequest,
    StartTaskResponse,
    TaskDetailResponse,
    TaskEventResponse,
    TaskResponse,
    TaskSummary,
)
from app.config import Settings, get_settings
from app.db.connection import check_connection
from app.db.repository import STARTABLE_STATUSES, TASK_STATUS_QUEUED, TaskRepository
from app.temporal_app.client import get_temporal_client
from app.temporal_app.workflows import TaskWorkflow

router = APIRouter()


def get_repository() -> TaskRepository:
    return TaskRepository()


RepositoryDep = Annotated[TaskRepository, Depends(get_repository)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
TemporalClientDep = Annotated[object, Depends(get_temporal_client)]


def to_task_response(task) -> TaskResponse:
    return TaskResponse(**task.__dict__)


def to_task_summary(task) -> TaskSummary:
    return TaskSummary(
        id=task.id,
        title=task.title,
        status=task.status,
        workflow_id=task.workflow_id,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


async def resolve_temporal_client_for_ready(request: Request) -> object:
    dependency = request.app.dependency_overrides.get(get_temporal_client, get_temporal_client)
    result = dependency()
    if isawaitable(result):
        return await result
    return result


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    request: Request,
    response: Response,
    settings: SettingsDep,
) -> dict[str, Any]:
    checks: dict[str, dict[str, str]] = {}

    try:
        check_connection(settings.sqlite_path)
        checks["sqlite"] = {"status": "ok"}
    except Exception as exc:
        checks["sqlite"] = {"status": "unavailable", "detail": str(exc)}

    try:
        await resolve_temporal_client_for_ready(request)
        checks["temporal"] = {"status": "ok"}
    except HTTPException as exc:
        checks["temporal"] = {"status": "unavailable", "detail": str(exc.detail)}
    except Exception as exc:
        checks["temporal"] = {"status": "unavailable", "detail": str(exc)}

    is_ready = all(check["status"] == "ok" for check in checks.values())
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ready" if is_ready else "not_ready",
        "checks": checks,
    }


@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(request: CreateTaskRequest, repository: RepositoryDep) -> TaskResponse:
    task = repository.create_task(request.title, request.description)
    return to_task_response(task)


@router.get("/tasks", response_model=list[TaskSummary])
def list_tasks(
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[TaskSummary]:
    return [
        to_task_summary(task)
        for task in repository.list_tasks(status=status_filter, limit=limit)
    ]


@router.get("/tasks/{task_id}", response_model=TaskDetailResponse)
def get_task(task_id: str, repository: RepositoryDep) -> TaskDetailResponse:
    detail = repository.get_task_detail(task_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return TaskDetailResponse(
        task=to_task_response(detail.task),
        events=[TaskEventResponse(**event.__dict__) for event in detail.events],
        artifacts=[ArtifactResponse(**artifact.__dict__) for artifact in detail.artifacts],
    )


@router.post("/tasks/{task_id}/start", response_model=StartTaskResponse)
async def start_task(
    task_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> StartTaskResponse:
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    if task.status not in STARTABLE_STATUSES or task.workflow_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Task is already started")

    workflow_id = f"task-{task_id}"
    try:
        handle = await temporal_client.start_workflow(
            TaskWorkflow.run,
            task_id,
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except WorkflowAlreadyStartedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workflow is already started",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to start Temporal workflow: {exc}",
        ) from exc

    run_id = getattr(handle, "result_run_id", None) or getattr(handle, "run_id", None)
    updated = repository.set_workflow_metadata(
        task_id,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
        status=TASK_STATUS_QUEUED,
    )
    repository.append_event(
        task_id,
        "WORKFLOW_STARTED",
        "Temporal workflow started",
        {"workflow_id": workflow_id, "workflow_run_id": run_id},
    )
    return StartTaskResponse(
        task_id=task_id,
        workflow_id=workflow_id,
        status=updated.status if updated else TASK_STATUS_QUEUED,
    )

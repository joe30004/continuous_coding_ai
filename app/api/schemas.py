from typing import Any

from pydantic import BaseModel, Field


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    repo_path: str = Field(min_length=1)
    description: str | None = None
    default_branch: str = Field(default="main", min_length=1, max_length=100)


class ProjectResponse(BaseModel):
    id: str
    name: str
    repo_path: str
    description: str | None
    default_branch: str
    created_at: str
    updated_at: str


class CreateTaskRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1)


class TaskResponse(BaseModel):
    id: str
    project_id: str | None
    title: str
    description: str
    status: str
    workflow_id: str | None
    workflow_run_id: str | None
    created_at: str
    updated_at: str


class TaskSummary(BaseModel):
    id: str
    project_id: str | None
    title: str
    status: str
    workflow_id: str | None
    created_at: str
    updated_at: str


class TaskEventResponse(BaseModel):
    id: int
    type: str
    message: str
    payload: dict[str, Any] | None
    created_at: str


class ArtifactResponse(BaseModel):
    id: int
    type: str
    name: str
    payload: dict[str, Any]
    created_at: str


class TaskDetailResponse(BaseModel):
    task: TaskResponse
    events: list[TaskEventResponse]
    artifacts: list[ArtifactResponse]


class StartTaskResponse(BaseModel):
    task_id: str
    workflow_id: str
    status: str

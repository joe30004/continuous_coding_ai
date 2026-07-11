from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.repository import TaskRepository
from app.temporal_app.workflows import ProjectAgentWorkflow


class ProjectAgentStartError(Exception):
    pass


class ProjectAgentStartNotFoundError(ProjectAgentStartError):
    pass


class ProjectAgentStartTemporalError(ProjectAgentStartError):
    pass


@dataclass(frozen=True)
class StartProjectAgentResult:
    project_agent_id: str
    workflow_id: str
    workflow_run_id: str | None
    status: str


def _workflow_run_id_from_handle(handle: object) -> str | None:
    for attribute in ("result_run_id", "run_id", "first_execution_run_id"):
        run_id = getattr(handle, attribute, None)
        if run_id:
            return str(run_id)
    execution = getattr(handle, "execution", None)
    if execution is not None:
        run_id = getattr(execution, "run_id", None)
        if run_id:
            return str(run_id)
    return None


async def ensure_project_agent_workflow(
    *,
    project_agent_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
) -> StartProjectAgentResult:
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ProjectAgentStartNotFoundError("Project agent not found")

    workflow_id = f"project-agent-{project_agent_id}"
    run_id = None
    try:
        handle = await temporal_client.start_workflow(
            ProjectAgentWorkflow.run,
            project_agent_id,
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
        run_id = _workflow_run_id_from_handle(handle)
    except WorkflowAlreadyStartedError:
        status = "ALREADY_RUNNING"
    except Exception as exc:
        reason = f"Failed to start ProjectAgentWorkflow: {exc}"
        raise ProjectAgentStartTemporalError(reason) from exc
    else:
        status = "STARTED"

    return StartProjectAgentResult(
        project_agent_id=project_agent_id,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
        status=status,
    )


async def signal_project_agent_workflow(
    *,
    project_agent_id: str,
    trigger: dict[str, Any],
    temporal_client: object,
) -> str:
    workflow_id = f"project-agent-{project_agent_id}"
    get_handle = getattr(temporal_client, "get_workflow_handle", None)
    if get_handle is None:
        raise ProjectAgentStartTemporalError("Temporal client does not support workflow signals")
    handle = get_handle(workflow_id)
    signal = getattr(handle, "signal", None)
    if signal is None:
        raise ProjectAgentStartTemporalError("Temporal workflow handle does not support signals")
    try:
        await signal(ProjectAgentWorkflow.wake, trigger)
    except Exception as exc:
        reason = f"Failed to signal ProjectAgentWorkflow: {exc}"
        raise ProjectAgentStartTemporalError(reason) from exc
    return workflow_id

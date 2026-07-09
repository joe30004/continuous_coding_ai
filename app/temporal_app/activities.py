from dataclasses import asdict, dataclass

from temporalio import activity

from app.config import get_settings
from app.db.repository import (
    TASK_STATUS_FAILED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TaskRepository,
)
from app.graph.schemas import (
    GRAPH_SCHEMA_VERSION,
    STAGE_STATUS_FAILED,
    STAGE_STATUS_STARTED,
    GraphArtifact,
)
from app.graph.task_graph import (
    GraphCallbacks,
    GraphStepEvent,
)
from app.graph.task_graph import (
    run_task_graph as run_langgraph_task,
)


@dataclass
class TaskWorkflowResult:
    task_id: str
    status: str
    artifact_count: int


class GraphProgressRecorder:
    def __init__(self, repository: TaskRepository, task_id: str) -> None:
        self.repository = repository
        self.task_id = task_id

    def record_step_started(self, event: GraphStepEvent) -> None:
        self.repository.append_event(
            self.task_id,
            "GRAPH_STEP_STARTED",
            f"Graph step started: {event.stage}",
            {
                "schema_version": GRAPH_SCHEMA_VERSION,
                "stage": event.stage,
                "stage_status": STAGE_STATUS_STARTED,
                "sequence": event.sequence,
                "artifact_type": event.artifact_type,
            },
        )

    def record_artifact_completed(self, artifact: GraphArtifact) -> None:
        persisted_artifact = self.repository.create_artifact(
            self.task_id,
            artifact.type,
            artifact.name,
            artifact.payload,
        )
        self.repository.append_event(
            self.task_id,
            "GRAPH_STEP_COMPLETED",
            f"Graph produced artifact: {artifact.type}",
            {
                "schema_version": GRAPH_SCHEMA_VERSION,
                "stage": artifact.stage,
                "stage_status": artifact.stage_status,
                "sequence": artifact.sequence,
                "artifact_id": persisted_artifact.id,
                "artifact_type": artifact.type,
                "artifact_name": artifact.name,
            },
        )
        if artifact.type == "VERIFY_RESULT":
            passed = bool(artifact.payload.get("passed"))
            stage_status = artifact.stage_status if passed else STAGE_STATUS_FAILED
            self.repository.append_event(
                self.task_id,
                "VERIFY_COMPLETED" if passed else "VERIFY_FAILED",
                "Verification command completed" if passed else "Verification command failed",
                {
                    "schema_version": GRAPH_SCHEMA_VERSION,
                    "stage": artifact.stage,
                    "stage_status": stage_status,
                    "artifact_id": persisted_artifact.id,
                    "passed": passed,
                    "exit_code": artifact.payload.get("exit_code"),
                    "command": artifact.payload.get("command"),
                },
            )

    def record_step_failed(self, event: GraphStepEvent, exc: BaseException) -> None:
        self.repository.append_event(
            self.task_id,
            "GRAPH_STEP_FAILED",
            f"Graph step failed: {event.stage}",
            {
                "schema_version": GRAPH_SCHEMA_VERSION,
                "stage": event.stage,
                "stage_status": STAGE_STATUS_FAILED,
                "sequence": event.sequence,
                "artifact_type": event.artifact_type,
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
        )


@activity.defn
async def mark_task_running(task_id: str) -> None:
    repository = TaskRepository()
    repository.update_task_status(task_id, TASK_STATUS_RUNNING)
    repository.append_event(task_id, "TASK_RUNNING", "Task workflow is running")


@activity.defn
async def run_task_graph(task_id: str) -> dict:
    repository = TaskRepository()
    context = repository.get_task_execution_context(task_id)
    if context is None:
        raise ValueError(f"Task not found: {task_id}")

    settings = get_settings()
    task = context.task
    project = context.project
    project_context = {
        "id": project.id,
        "name": project.name,
        "repo_path": project.repo_path,
        "default_branch": project.default_branch,
        "verify_command": settings.verify_command,
        "verify_timeout_seconds": settings.verify_timeout_seconds,
    }
    recorder = GraphProgressRecorder(repository, task_id)
    result = run_langgraph_task(
        task_id=task.id,
        title=task.title,
        description=task.description,
        project=project_context,
        callbacks=GraphCallbacks(
            on_step_started=recorder.record_step_started,
            on_artifact_completed=recorder.record_artifact_completed,
            on_step_failed=recorder.record_step_failed,
        ),
    )

    return asdict(
        TaskWorkflowResult(
            task_id=task_id,
            status=result.status,
            artifact_count=len(result.artifacts),
        )
    )


@activity.defn
async def finalize_task(result: dict) -> None:
    task_id = result["task_id"]
    status = result.get("status", TASK_STATUS_SUCCEEDED)
    repository = TaskRepository()
    if status == TASK_STATUS_SUCCEEDED:
        repository.update_task_status(task_id, TASK_STATUS_SUCCEEDED)
        repository.append_event(
            task_id,
            "TASK_SUCCEEDED",
            "Task workflow completed successfully",
            {"artifact_count": result.get("artifact_count", 0)},
        )
    else:
        repository.update_task_status(task_id, TASK_STATUS_FAILED)
        repository.append_event(
            task_id,
            "TASK_FAILED",
            "Task graph returned a failed status",
            result,
        )


@activity.defn
async def mark_task_failed(task_id: str, reason: str) -> None:
    repository = TaskRepository()
    repository.update_task_status(task_id, TASK_STATUS_FAILED)
    repository.append_event(task_id, "TASK_FAILED", "Task workflow failed", {"reason": reason})

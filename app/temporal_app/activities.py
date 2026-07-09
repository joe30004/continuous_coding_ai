from dataclasses import asdict, dataclass

from temporalio import activity

from app.db.repository import (
    TASK_STATUS_FAILED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TaskRepository,
)
from app.graph.schemas import GRAPH_SCHEMA_VERSION, STAGE_STATUS_FAILED, STAGE_STATUS_STARTED
from app.graph.task_graph import run_task_graph as run_langgraph_task


@dataclass
class TaskWorkflowResult:
    task_id: str
    status: str
    artifact_count: int


@activity.defn
async def mark_task_running(task_id: str) -> None:
    repository = TaskRepository()
    repository.update_task_status(task_id, TASK_STATUS_RUNNING)
    repository.append_event(task_id, "TASK_RUNNING", "Task workflow is running")


@activity.defn
async def run_task_graph(task_id: str) -> dict:
    repository = TaskRepository()
    task = repository.get_task(task_id)
    if task is None:
        raise ValueError(f"Task not found: {task_id}")

    result = run_langgraph_task(task_id=task.id, title=task.title, description=task.description)

    for artifact in result.artifacts:
        repository.append_event(
            task_id,
            "GRAPH_STEP_STARTED",
            f"Graph step started: {artifact.stage}",
            {
                "schema_version": GRAPH_SCHEMA_VERSION,
                "stage": artifact.stage,
                "stage_status": STAGE_STATUS_STARTED,
                "sequence": artifact.sequence,
                "artifact_type": artifact.type,
            },
        )
        persisted_artifact = repository.create_artifact(
            task_id,
            artifact.type,
            artifact.name,
            artifact.payload,
        )
        repository.append_event(
            task_id,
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
            repository.append_event(
                task_id,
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

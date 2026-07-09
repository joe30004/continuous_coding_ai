from app.db.repository import TaskRepository
from app.graph.schemas import GraphArtifact, GraphResult
from app.temporal_app import activities


async def test_run_task_graph_persists_verify_completed_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")

    def fake_repository():
        return TaskRepository(sqlite_path)

    def fake_run_langgraph_task(*, task_id: str, title: str, description: str):
        return GraphResult(
            task_id=task_id,
            status="SUCCEEDED",
            artifacts=[
                GraphArtifact(
                    type="VERIFY_RESULT",
                    name="Verification result",
                    payload={
                        "command": "python -m pytest",
                        "stdout": "passed",
                        "stderr": "",
                        "exit_code": 0,
                        "passed": True,
                    },
                )
            ],
        )

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    result = await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert result == {"task_id": task.id, "status": "SUCCEEDED", "artifact_count": 1}
    assert detail is not None
    assert [artifact.type for artifact in detail.artifacts] == ["VERIFY_RESULT"]
    verify_event = detail.events[-1]
    assert verify_event.type == "VERIFY_COMPLETED"
    assert verify_event.payload == {
        "artifact_id": detail.artifacts[0].id,
        "passed": True,
        "exit_code": 0,
        "command": "python -m pytest",
    }


async def test_run_task_graph_persists_verify_failed_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")

    def fake_repository():
        return TaskRepository(sqlite_path)

    def fake_run_langgraph_task(*, task_id: str, title: str, description: str):
        return GraphResult(
            task_id=task_id,
            status="FAILED",
            artifacts=[
                GraphArtifact(
                    type="VERIFY_RESULT",
                    name="Verification result",
                    payload={
                        "command": "python -m pytest",
                        "stdout": "",
                        "stderr": "failed",
                        "exit_code": 1,
                        "passed": False,
                    },
                )
            ],
        )

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    verify_event = detail.events[-1]
    assert verify_event.type == "VERIFY_FAILED"
    assert verify_event.payload == {
        "artifact_id": detail.artifacts[0].id,
        "passed": False,
        "exit_code": 1,
        "command": "python -m pytest",
    }

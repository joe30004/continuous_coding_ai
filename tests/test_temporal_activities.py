from app.db.repository import TaskRepository
from app.graph.schemas import GraphArtifact, GraphResult
from app.graph.task_graph import GraphStepEvent
from app.temporal_app import activities


def graph_artifact(
    *,
    artifact_type: str,
    name: str,
    stage: str,
    stage_status: str = "COMPLETED",
    sequence: int = 1,
    payload: dict | None = None,
) -> GraphArtifact:
    artifact_payload = {
        "schema_version": 1,
        "stage": stage,
        "stage_status": stage_status,
        **(payload or {}),
    }
    return GraphArtifact(
        schema_version=1,
        stage=stage,
        stage_status=stage_status,
        sequence=sequence,
        type=artifact_type,
        name=name,
        payload=artifact_payload,
    )


def emit_artifact(callbacks, task_id: str, artifact: GraphArtifact) -> None:
    callbacks.on_step_started(
        GraphStepEvent(
            task_id=task_id,
            stage=artifact.stage,
            stage_status="STARTED",
            sequence=artifact.sequence,
            artifact_type=artifact.type,
        )
    )
    callbacks.on_artifact_completed(artifact)


async def test_run_task_graph_persists_verify_completed_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")

    def fake_repository():
        return TaskRepository(sqlite_path)

    def fake_run_langgraph_task(*, task_id: str, title: str, description: str, callbacks=None):
        artifact = graph_artifact(
            artifact_type="VERIFY_RESULT",
            name="Verification result",
            stage="VERIFY",
            sequence=4,
            payload={
                "command": "python -m pytest",
                "stdout": "passed",
                "stderr": "",
                "exit_code": 0,
                "passed": True,
            },
        )
        emit_artifact(callbacks, task_id, artifact)
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[artifact])

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    result = await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert result == {"task_id": task.id, "status": "SUCCEEDED", "artifact_count": 1}
    assert detail is not None
    assert [artifact.type for artifact in detail.artifacts] == ["VERIFY_RESULT"]
    started_event = detail.events[1]
    assert started_event.type == "GRAPH_STEP_STARTED"
    assert started_event.payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "STARTED",
        "sequence": 4,
        "artifact_type": "VERIFY_RESULT",
    }
    verify_event = detail.events[-1]
    assert verify_event.type == "VERIFY_COMPLETED"
    assert verify_event.payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "COMPLETED",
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

    def fake_run_langgraph_task(*, task_id: str, title: str, description: str, callbacks=None):
        artifact = graph_artifact(
            artifact_type="VERIFY_RESULT",
            name="Verification result",
            stage="VERIFY",
            stage_status="FAILED",
            sequence=4,
            payload={
                "command": "python -m pytest",
                "stdout": "",
                "stderr": "failed",
                "exit_code": 1,
                "passed": False,
            },
        )
        emit_artifact(callbacks, task_id, artifact)
        return GraphResult(task_id=task_id, status="FAILED", artifacts=[artifact])

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    completed_event = next(event for event in detail.events if event.type == "GRAPH_STEP_COMPLETED")
    assert completed_event.payload["stage"] == "VERIFY"
    assert completed_event.payload["stage_status"] == "FAILED"
    verify_event = detail.events[-1]
    assert verify_event.type == "VERIFY_FAILED"
    assert verify_event.payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "FAILED",
        "artifact_id": detail.artifacts[0].id,
        "passed": False,
        "exit_code": 1,
        "command": "python -m pytest",
    }


async def test_run_task_graph_uses_explicit_plan_and_deliver_stages(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Check stages")

    def fake_repository():
        return TaskRepository(sqlite_path)

    def fake_run_langgraph_task(*, task_id: str, title: str, description: str, callbacks=None):
        artifacts = [
            graph_artifact(
                artifact_type="IMPLEMENT_PLAN",
                name="Implementation plan",
                stage="PLAN",
                sequence=3,
                payload={"steps": ["Do it"]},
            ),
            graph_artifact(
                artifact_type="DELIVERY_REPORT",
                name="Delivery report",
                stage="DELIVER",
                sequence=5,
                payload={"status": "SUCCEEDED"},
            ),
        ]
        for artifact in artifacts:
            emit_artifact(callbacks, task_id, artifact)
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=artifacts)

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    completed_events = [event for event in detail.events if event.type == "GRAPH_STEP_COMPLETED"]
    assert [event.payload["stage"] for event in completed_events] == ["PLAN", "DELIVER"]
    assert [event.payload["artifact_type"] for event in completed_events] == [
        "IMPLEMENT_PLAN",
        "DELIVERY_REPORT",
    ]


async def test_run_task_graph_persists_progress_before_graph_returns(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Check live progress")

    def fake_repository():
        return TaskRepository(sqlite_path)

    def fake_run_langgraph_task(*, task_id: str, title: str, description: str, callbacks=None):
        artifact = graph_artifact(
            artifact_type="IMPLEMENT_PLAN",
            name="Implementation plan",
            stage="PLAN",
            sequence=3,
            payload={"steps": ["Do it"]},
        )
        emit_artifact(callbacks, task_id, artifact)

        detail = repository.get_task_detail(task.id)
        assert detail is not None
        assert [event.type for event in detail.events] == [
            "TASK_CREATED",
            "GRAPH_STEP_STARTED",
            "ARTIFACT_CREATED",
            "GRAPH_STEP_COMPLETED",
        ]
        assert [artifact.type for artifact in detail.artifacts] == ["IMPLEMENT_PLAN"]

        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[artifact])

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)


async def test_run_task_graph_persists_step_failed_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail graph")

    def fake_repository():
        return TaskRepository(sqlite_path)

    def fake_run_langgraph_task(*, task_id: str, title: str, description: str, callbacks=None):
        event = GraphStepEvent(
            task_id=task_id,
            stage="EXPLORE",
            stage_status="FAILED",
            sequence=2,
            artifact_type="EXPLORE_REPORT",
        )
        callbacks.on_step_started(event)
        callbacks.on_step_failed(event, RuntimeError("explore failed"))
        raise RuntimeError("explore failed")

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    try:
        await activities.run_task_graph(task.id)
    except RuntimeError as exc:
        assert str(exc) == "explore failed"
    else:
        raise AssertionError("Expected graph failure")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    failed_event = detail.events[-1]
    assert failed_event.type == "GRAPH_STEP_FAILED"
    assert failed_event.payload == {
        "schema_version": 1,
        "stage": "EXPLORE",
        "stage_status": "FAILED",
        "sequence": 2,
        "artifact_type": "EXPLORE_REPORT",
        "error_type": "RuntimeError",
        "error": "explore failed",
    }

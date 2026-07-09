from dataclasses import dataclass

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import routes as api_routes
from app.api.routes import get_repository, get_temporal_client
from app.config import Settings, get_settings
from app.db.repository import TaskRepository
from app.db.schema import init_db
from app.main import create_app
from app.temporal_app import client as temporal_client_module


@dataclass
class FakeWorkflowHandle:
    run_id: str = "fake-run-id"


class FakeTemporalClient:
    async def start_workflow(self, *args, **kwargs):
        return FakeWorkflowHandle()


def build_client(
    sqlite_path: str,
    override_temporal: bool = True,
    temporal_dependency=None,
) -> TestClient:
    init_db(sqlite_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(sqlite_path=sqlite_path)
    app.dependency_overrides[get_repository] = lambda: TaskRepository(sqlite_path)
    if override_temporal:
        app.dependency_overrides[get_temporal_client] = temporal_dependency or (
            lambda: FakeTemporalClient()
        )
    return TestClient(app)


def test_health_remains_ok(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_sqlite_temporal_and_worker_status(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {
            "sqlite": {"status": "ok"},
            "temporal": {"status": "ok"},
            "worker": {
                "status": "unavailable",
                "detail": "No worker heartbeat has been recorded",
                "name": "temporal-worker",
            },
        },
    }


def test_ready_reports_fresh_worker(sqlite_path):
    repository = TaskRepository(sqlite_path)
    repository.record_runtime_component_heartbeat("temporal-worker")
    client = build_client(sqlite_path)

    response = client.get("/ready")
    body = response.json()

    assert response.status_code == 200
    assert body["status"] == "ready"
    assert body["checks"]["worker"]["status"] == "ok"
    assert body["checks"]["worker"]["name"] == "temporal-worker"
    assert body["checks"]["worker"]["last_seen_at"]


def test_ui_prototype_renders(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/ui")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Task Manager" in response.text
    assert "task-form" in response.text
    assert "task-board" in response.text
    assert "status-filter" in response.text
    assert "auto-refresh" in response.text
    assert "CREATED" in response.text
    assert "QUEUED" in response.text
    assert "RUNNING" in response.text
    assert "SUCCEEDED" in response.text
    assert "FAILED" in response.text
    assert "Worker" in response.text
    assert "/ready" in response.text
    assert "/tasks?status=" in response.text
    assert "ARTIFACT_STAGE_BY_TYPE" in response.text
    assert "preview_fields" in response.text
    assert "stage_status" in response.text


def test_ready_reports_temporal_failure_with_sqlite_ok(sqlite_path):
    async def fail_temporal():
        raise HTTPException(
            status_code=503,
            detail="Failed to connect to Temporal server: Temporal unavailable",
        )

    client = build_client(sqlite_path, temporal_dependency=fail_temporal)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {
            "sqlite": {"status": "ok"},
            "temporal": {
                "status": "unavailable",
                "detail": "Failed to connect to Temporal server: Temporal unavailable",
            },
            "worker": {
                "status": "unavailable",
                "detail": "No worker heartbeat has been recorded",
                "name": "temporal-worker",
            },
        },
    }


def test_ready_reports_both_failures_without_short_circuit(sqlite_path, monkeypatch):
    def fail_sqlite(sqlite_path):
        raise RuntimeError("SQLite unavailable")

    async def fail_temporal():
        raise HTTPException(
            status_code=503,
            detail="Failed to connect to Temporal server: Temporal unavailable",
        )

    monkeypatch.setattr(api_routes, "check_connection", fail_sqlite)
    client = build_client(sqlite_path, temporal_dependency=fail_temporal)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {
            "sqlite": {"status": "unavailable", "detail": "SQLite unavailable"},
            "temporal": {
                "status": "unavailable",
                "detail": "Failed to connect to Temporal server: Temporal unavailable",
            },
            "worker": {
                "status": "unavailable",
                "detail": "No worker heartbeat has been recorded",
                "name": "temporal-worker",
            },
        },
    }


def test_task_api_create_list_get_and_start(sqlite_path):
    client = build_client(sqlite_path)

    create_response = client.post(
        "/tasks",
        json={"title": "Demo", "description": "Run the stub graph"},
    )
    assert create_response.status_code == 201
    task = create_response.json()
    assert task["status"] == "CREATED"

    list_response = client.get("/tasks")
    assert list_response.status_code == 200
    assert [item["id"] for item in list_response.json()] == [task["id"]]

    detail_response = client.get(f"/tasks/{task['id']}")
    assert detail_response.status_code == 200
    assert detail_response.json()["events"][0]["type"] == "TASK_CREATED"

    start_response = client.post(f"/tasks/{task['id']}/start")
    assert start_response.status_code == 200
    assert start_response.json() == {
        "task_id": task["id"],
        "workflow_id": f"task-{task['id']}",
        "status": "QUEUED",
    }

    second_start_response = client.post(f"/tasks/{task['id']}/start")
    assert second_start_response.status_code == 409


def test_task_api_status_filter(sqlite_path):
    client = build_client(sqlite_path)

    queued_task = client.post(
        "/tasks",
        json={"title": "Queued", "description": "Start this task"},
    ).json()
    created_task = client.post(
        "/tasks",
        json={"title": "Created", "description": "Keep this task created"},
    ).json()
    start_response = client.post(f"/tasks/{queued_task['id']}/start")
    assert start_response.status_code == 200

    queued_response = client.get("/tasks?status=QUEUED")
    created_response = client.get("/tasks?status=CREATED")

    assert queued_response.status_code == 200
    assert created_response.status_code == 200
    assert [task["id"] for task in queued_response.json()] == [queued_task["id"]]
    assert [task["id"] for task in created_response.json()] == [created_task["id"]]


def test_task_api_missing_task_returns_404(sqlite_path):
    client = build_client(sqlite_path)

    assert client.get("/tasks/missing").status_code == 404
    assert client.post("/tasks/missing/start").status_code == 404


async def test_task_api_temporal_connect_failure_returns_503(sqlite_path, monkeypatch):
    async def fail_connect(*args, **kwargs):
        raise RuntimeError("Temporal unavailable")

    monkeypatch.setattr(temporal_client_module.Client, "connect", fail_connect)
    client = build_client(sqlite_path, override_temporal=False)

    create_response = client.post(
        "/tasks",
        json={"title": "Demo", "description": "Run the stub graph"},
    )
    task = create_response.json()

    start_response = client.post(f"/tasks/{task['id']}/start")

    assert start_response.status_code == 503
    assert start_response.json() == {
        "detail": "Failed to connect to Temporal server: Temporal unavailable"
    }

from dataclasses import dataclass

from fastapi.testclient import TestClient

from app.api.routes import get_repository, get_temporal_client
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


def build_client(sqlite_path: str, override_temporal: bool = True) -> TestClient:
    init_db(sqlite_path)
    app = create_app()
    app.dependency_overrides[get_repository] = lambda: TaskRepository(sqlite_path)
    if override_temporal:
        app.dependency_overrides[get_temporal_client] = lambda: FakeTemporalClient()
    return TestClient(app)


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

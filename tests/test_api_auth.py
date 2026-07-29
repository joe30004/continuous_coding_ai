from pathlib import Path

from fastapi.testclient import TestClient
from test_api_tasks import FakeTemporalClient

from app.api.auth import PROJECT_ROLE_REVIEWER
from app.api.routes_legacy import get_repository, get_settings, get_temporal_client
from app.config import Settings
from app.db.repository import TaskRepository
from app.db.schema import init_db
from app.main import create_app


def build_auth_client(sqlite_path, tmp_path, *, token="secret-token"):
    init_db(sqlite_path)
    settings = Settings(
        sqlite_path=sqlite_path,
        api_auth_enabled=True,
        api_dev_token=token,
        runtime_limits_path=str(Path(tmp_path) / "runtime_limits.yaml"),
    )
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_repository] = lambda: TaskRepository(sqlite_path, settings=settings)
    app.dependency_overrides[get_temporal_client] = lambda: FakeTemporalClient()
    return TestClient(app), settings


def test_auth_enabled_rejects_missing_and_invalid_tokens(sqlite_path, tmp_path):
    client, _settings = build_auth_client(sqlite_path, tmp_path)

    assert client.get("/projects").status_code == 401
    assert client.get("/projects", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_auth_enabled_accepts_dev_token_and_writes_project_audit(sqlite_path, tmp_path):
    client, settings = build_auth_client(sqlite_path, tmp_path)
    headers = {"Authorization": f"Bearer {settings.api_dev_token}"}

    response = client.post(
        "/projects",
        json={"name": "Auth API", "repo_path": ".", "default_branch": "main"},
        headers=headers,
    )

    assert response.status_code == 201
    project_id = response.json()["id"]

    repository = TaskRepository(
        sqlite_path,
        settings=settings,
    )
    membership = repository.get_project_membership(project_id, settings.api_bootstrap_admin_user_id)
    assert membership is not None
    assert membership.role == "owner"
    events = repository.list_audit_events(project_id=project_id)
    assert [event.action for event in events] == ["project.create"]


def test_auth_enabled_requires_admin_for_runtime_limit_updates(sqlite_path, tmp_path):
    client, settings = build_auth_client(sqlite_path, tmp_path)
    headers = {
        "X-Task-Manager-User-Id": "viewer-1",
        "X-Task-Manager-User-Name": "Viewer",
        "X-Task-Manager-User-Role": "user",
    }
    settings.api_trusted_identity_headers_enabled = True

    response = client.put(
        "/runtime-limits",
        json={
            "agent_backend_timeout_seconds": 600,
            "task_graph_activity_timeout_seconds": 720,
            "task_execution": {"concurrency": {"max_running_tasks_per_project": 1}},
        },
        headers=headers,
    )

    assert response.status_code == 403


def test_auth_enabled_writes_audit_for_approval_changes_and_rejections(sqlite_path, tmp_path):
    client, settings = build_auth_client(sqlite_path, tmp_path)
    headers = {"Authorization": f"Bearer {settings.api_dev_token}"}
    repository = TaskRepository(sqlite_path, settings=settings)
    project = repository.create_project("Approval Audit", ".")
    repository.upsert_user(
        user_id=settings.api_bootstrap_admin_user_id,
        display_name=settings.api_bootstrap_admin_display_name,
        role="admin",
    )
    repository.add_project_membership(
        project_id=project.id,
        user_id=settings.api_bootstrap_admin_user_id,
        role=PROJECT_ROLE_REVIEWER,
    )
    changes_request = repository.create_approval_request(
        project_id=project.id,
        risk_level="medium",
        risk_reason="needs review",
        requested_by="agent",
    )
    rejection_request = repository.create_approval_request(
        project_id=project.id,
        risk_level="high",
        risk_reason="needs rejection",
        requested_by="agent",
    )

    changes_response = client.post(
        f"/approval-requests/{changes_request.id}/request-changes",
        json={"decided_by": "manual", "reason": "revise scope"},
        headers=headers,
    )
    reject_response = client.post(
        f"/approval-requests/{rejection_request.id}/reject",
        json={"decided_by": "manual", "reason": "too risky"},
        headers=headers,
    )

    assert changes_response.status_code == 200
    assert reject_response.status_code == 200
    events = sorted(repository.list_audit_events(project_id=project.id), key=lambda event: event.action)
    assert [event.action for event in events] == [
        "approval.reject",
        "approval.request_changes",
    ]
    assert [event.reason for event in events] == ["too risky", "revise scope"]

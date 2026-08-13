import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import routes as api_routes
from app.api.routes import (
    get_repository,
    get_task_event_stream_service,
    get_temporal_client,
    get_work_item_plan_generation_service,
)
from app.config import Settings, get_settings
from app.db.connection import open_connection
from app.db.repository import (
    APPROVAL_STATUS_APPROVED,
    APPROVAL_STATUS_CHANGES_REQUESTED,
    APPROVAL_STATUS_PENDING,
    APPROVAL_STATUS_REJECTED,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_CREATED,
    TASK_STATUS_FAILED,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    WORKFLOW_RUN_RETRY_LATER,
    TaskRepository,
)
from app.main import create_app
from app.services import task_starter
from app.services.task_event_stream import TaskEventStreamService
from app.services.work_item_plan_generation import WorkItemPlanGenerationService
from app.temporal_app import client as temporal_client_module
from app.temporal_app.workflows import (
    IntegrationArbiterWorkflow,
    ProjectAgentWorkflow,
    TaskWorkflow,
    WorkItemPlanExecutionWorkflow,
)
from app.workflows.loader import DEFAULT_WORKFLOW_PATH


@dataclass
class FakeWorkflowHandle:
    run_id: str = "fake-run-id"


class FakeTemporalClient:
    async def start_workflow(self, *args, **kwargs):
        return FakeWorkflowHandle()


class ApiTestRepository(TaskRepository):
    def generate_work_item_plan(
        self,
        work_item_id: str,
        *,
        created_by: str | None = "claude_cli",
        runtime=None,
        progress_callback=None,
        generation_job_id: str | None = None,
        budget=None,
    ):
        return self.generate_rule_only_work_item_plan(
            work_item_id,
            created_by=created_by,
            progress_callback=progress_callback,
            generation_job_id=generation_job_id,
        )


class RecordingWorkflowHandle:
    def __init__(self, workflow_id: str) -> None:
        self.workflow_id = workflow_id
        self.signals = []
        self.cancelled = False

    async def signal(self, *args):
        self.signals.append(args)

    async def cancel(self):
        self.cancelled = True


class RecordingTemporalClient:
    def __init__(self, exc: Exception | None = None) -> None:
        self.calls = []
        self.handles = {}
        self.exc = exc

    async def start_workflow(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        workflow_id = kwargs.get("id", "workflow")
        self.handles.setdefault(workflow_id, RecordingWorkflowHandle(workflow_id))
        if self.exc is not None:
            raise self.exc
        return FakeWorkflowHandle()

    def get_workflow_handle(self, workflow_id: str):
        return self.handles.setdefault(workflow_id, RecordingWorkflowHandle(workflow_id))


def build_client(
    sqlite_path: str,
    override_temporal: bool = True,
    temporal_dependency=None,
    settings_override=None,
    plan_generation_service=None,
    task_event_stream_service=None,
    planning_human_gate_mode=None,
    repository_cls=ApiTestRepository,
) -> TestClient:
    app = create_app()
    settings_dependency = settings_override or (lambda: Settings(sqlite_path=sqlite_path))
    app.dependency_overrides[get_settings] = settings_dependency
    app.dependency_overrides[get_repository] = lambda: repository_cls(
        sqlite_path,
        settings=settings_dependency(),
        planning_human_gate_mode=planning_human_gate_mode,
    )
    if plan_generation_service is not None:
        app.dependency_overrides[get_work_item_plan_generation_service] = lambda: plan_generation_service
    if task_event_stream_service is not None:
        app.dependency_overrides[get_task_event_stream_service] = lambda: task_event_stream_service
    if override_temporal:
        app.dependency_overrides[get_temporal_client] = temporal_dependency or (
            lambda: FakeTemporalClient()
        )
    return TestClient(app)


def workflow_started_events(sqlite_path: str, task_id: str):
    detail = TaskRepository(sqlite_path).get_task_detail(task_id)
    assert detail is not None
    return [event for event in detail.events if event.type == "WORKFLOW_STARTED"]


def test_runtime_limits_api_round_trips_code_task_isolation(sqlite_path, tmp_path):
    runtime_limits_path = tmp_path / "runtime_limits.yaml"
    client = build_client(
        sqlite_path,
        settings_override=lambda: Settings(
            sqlite_path=sqlite_path,
            runtime_limits_path=str(runtime_limits_path),
        ),
    )

    response = client.get("/runtime-limits")

    assert response.status_code == 200
    body = response.json()
    assert body["limits"]["task_execution"]["concurrency"] == {
        "max_running_tasks_per_project": 3,
        "max_running_tasks_per_work_item": 2,
        "max_code_tasks_per_project": 1,
        "max_doc_test_tasks_per_project": 2,
    }
    assert body["limits"]["task_execution"]["auto_execution"] == {
        "enabled": True,
        "scope": "materialized_work_items",
    }
    assert body["limits"]["code_task_isolation"]["concurrency"] == {
        "max_code_tasks_per_project": 1,
        "max_doc_test_tasks_per_project": 2,
    }
    assert body["limits"]["code_task_isolation"]["locks"]["path_module_locks_enabled"] is True
    assert body["limits"]["code_task_isolation"]["locks"]["max_predicted_paths"] == 20
    payload = {
        "agent_backend_timeout_seconds": 120,
        "task_graph_activity_timeout_seconds": 240,
        "task_execution": {
            "concurrency": {
                "max_running_tasks_per_project": 5,
                "max_running_tasks_per_work_item": 3,
                "max_code_tasks_per_project": 2,
                "max_doc_test_tasks_per_project": 4,
            },
            "auto_execution": {
                "enabled": False,
                "scope": "materialized_work_items",
            },
        },
        "code_task_isolation": {
            "concurrency": {
                "max_code_tasks_per_project": 2,
                "max_doc_test_tasks_per_project": 4,
            },
            "locks": {
                "exclusive_capabilities": ["dependencies", "release"],
                "path_module_locks_enabled": True,
                "path_case_sensitive": False,
                "max_predicted_paths": 10,
                "module_lock_roots": ["app", "src"],
                "exact_path_locks": ["pyproject.toml", ".github/workflows/**"],
                "resource_lock_ttl_seconds": 1800,
                "resource_lock_heartbeat_interval_seconds": 60,
                "resource_lock_reclaim_batch_size": 200,
                "human_gate_lock_strategy": "hold",
            },
        },
    }

    update = client.put("/runtime-limits", json=payload)

    assert update.status_code == 200
    updated_limits = update.json()["limits"]
    assert {key: updated_limits[key] for key in payload} == payload
    assert updated_limits["work_item_planning"] == {
        "total_timeout_seconds": 240.0,
        "complexity_judge_timeout_seconds": 45.0,
        "plan_generator_timeout_seconds": 150.0,
        "invalid_output_repair_timeout_seconds": 45.0,
        "terminate_grace_seconds": 5.0,
        "kill_grace_seconds": 5.0,
        "pipe_drain_grace_seconds": 3.0,
        "max_invalid_output_repairs": 1,
    }
    assert "task_execution" in runtime_limits_path.read_text(encoding="utf-8")
    assert "code_task_isolation" in runtime_limits_path.read_text(encoding="utf-8")


def test_runtime_limits_api_deep_merges_work_item_planning_patch(sqlite_path, tmp_path):
    runtime_limits_path = tmp_path / "runtime_limits.yaml"
    client = build_client(
        sqlite_path,
        settings_override=lambda: Settings(
            sqlite_path=sqlite_path,
            runtime_limits_path=str(runtime_limits_path),
        ),
    )

    response = client.put(
        "/runtime-limits",
        json={"work_item_planning": {"terminate_grace_seconds": 0}},
    )

    assert response.status_code == 200
    planning = response.json()["limits"]["work_item_planning"]
    assert planning["terminate_grace_seconds"] == 0
    assert planning["total_timeout_seconds"] == 240
    assert planning["plan_generator_timeout_seconds"] == 150
    assert planning["max_invalid_output_repairs"] == 1


def test_runtime_limits_api_rejects_role_timeout_above_total(sqlite_path, tmp_path):
    client = build_client(
        sqlite_path,
        settings_override=lambda: Settings(
            sqlite_path=sqlite_path,
            runtime_limits_path=str(tmp_path / "runtime_limits.yaml"),
        ),
    )

    response = client.put(
        "/runtime-limits",
        json={
            "work_item_planning": {
                "total_timeout_seconds": 30,
                "complexity_judge_timeout_seconds": 31,
            }
        },
    )

    assert response.status_code == 400
    assert "must not exceed total_timeout_seconds" in response.json()["detail"]


def test_human_gate_policy_api_reads_defaults_and_saves(sqlite_path, tmp_path):
    policy_path = tmp_path / "human_gate_policy.yaml"
    client = build_client(
        sqlite_path,
        settings_override=lambda: Settings(
            sqlite_path=sqlite_path,
            human_gate_policy_config_path=str(policy_path),
        ),
    )

    response = client.get("/human-gate-policy")

    assert response.status_code == 200
    payload = response.json()
    assert payload["exists"] is False
    assert payload["path"] == str(policy_path)
    assert payload["config"]["work_item_planning"]["human_gate_mode"] == "policy_based"
    assert payload["config"]["task_workflow"]["human_gate_mode"] == "policy_based"
    assert payload["config"]["task_workflow"]["gate_types"]["diff_review"] == "always_require"
    assert "task_workflow:" in payload["yaml_text"]
    assert "human_gate_mode: policy_based" in payload["yaml_text"]
    assert payload["errors"] == []

    save_response = client.put(
        "/human-gate-policy",
        json={
            "work_item_planning": {"human_gate_mode": "always_skip"},
            "task_workflow": {
                "human_gate_mode": "always_skip",
                "auto_decided_by": "api-test-policy",
                "auto_decision_reason": "Skipped by API test policy.",
                "gate_types": {"diff_review": "always_skip"},
            },
        },
    )

    assert save_response.status_code == 200
    saved = save_response.json()
    assert saved["exists"] is True
    assert saved["config"]["work_item_planning"]["human_gate_mode"] == "always_skip"
    assert saved["config"]["task_workflow"]["human_gate_mode"] == "always_skip"
    assert saved["config"]["task_workflow"]["auto_decided_by"] == "api-test-policy"
    assert saved["config"]["task_workflow"]["gate_types"]["diff_review"] == "always_skip"
    assert client.get("/human-gate-policy").json()["config"] == saved["config"]
    saved_text = policy_path.read_text(encoding="utf-8")
    assert "human_gate_mode: always_skip" in saved_text
    assert "task_workflow:" in saved_text


def test_human_gate_policy_api_rejects_invalid_mode(sqlite_path, tmp_path):
    policy_path = tmp_path / "human_gate_policy.yaml"
    client = build_client(
        sqlite_path,
        settings_override=lambda: Settings(
            sqlite_path=sqlite_path,
            human_gate_policy_config_path=str(policy_path),
        ),
    )

    response = client.put(
        "/human-gate-policy",
        json={"work_item_planning": {"human_gate_mode": "sometimes"}},
    )

    assert response.status_code == 422

    task_workflow_response = client.put(
        "/human-gate-policy",
        json={"task_workflow": {"gate_types": {"diff_review": "sometimes"}}},
    )

    assert task_workflow_response.status_code == 422


def create_project_task(
    client: TestClient,
    title: str = "Demo",
    description: str = "Run the stub graph",
):
    repo_path = f"/repo/{title.lower().replace(' ', '-')}"
    project = client.post(
        "/projects",
        json={"name": f"{title} Project", "repo_path": repo_path},
    ).json()
    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": title, "description": description},
    )
    assert response.status_code == 201
    return project, response.json()


def test_create_project_task_does_not_auto_start_by_default(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post(
        "/projects",
        json={"name": "Manual Project", "repo_path": "/repo/manual"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Manual task", "description": "Create only"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == TASK_STATUS_CREATED
    assert body["workflow_id"] is None
    assert temporal.calls == []


def test_create_project_task_auto_start_starts_task(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post(
        "/projects",
        json={"name": "Auto Project", "repo_path": "/repo/auto"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Auto task", "description": "Create and start", "autoStart": True},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == TASK_STATUS_QUEUED
    assert body["workflow_id"] == f"task-{body['id']}"
    assert len(temporal.calls) == 1
    args, kwargs = temporal.calls[0]
    assert args[0] is TaskWorkflow.run
    assert args[1] == body["id"]
    assert kwargs["id"] == f"task-{body['id']}"


def test_create_project_task_auto_start_temporal_failure_keeps_created_task(sqlite_path):
    temporal = RecordingTemporalClient(exc=RuntimeError("temporal unavailable"))
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post(
        "/projects",
        json={"name": "Auto Fail Project", "repo_path": "/repo/auto-fail"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Auto fail", "description": "Create then fail start", "autoStart": True},
    )

    assert response.status_code == 503
    assert "Failed to start Temporal workflow" in response.json()["detail"]
    tasks = TaskRepository(sqlite_path).list_tasks(project_id=project["id"])
    assert len(tasks) == 1
    assert tasks[0].title == "Auto fail"
    assert tasks[0].status == TASK_STATUS_RETRY_LATER


def _decode_sse_events(text: str) -> list[dict]:
    events = []
    for raw_event in text.strip().split("\n\n"):
        event_type = None
        data = None
        for line in raw_event.splitlines():
            if line.startswith("event: "):
                event_type = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
        if data is not None:
            data["event"] = event_type
            events.append(data)
    return events


def create_project_work_item(client: TestClient):
    project = client.post(
        "/projects",
        json={"name": "Planning Project", "repo_path": "/repo/planning"},
    ).json()
    response = client.post(
        f"/projects/{project['id']}/work-items",
        json={
            "title": "Implement WorkItem planning persistence API",
            "description": "Persist generated plans and approval flow.",
            "requester": "api-test",
            "metadata": {"priority": "high"},
        },
    )
    assert response.status_code == 201
    return project, response.json()


def test_project_work_item_delete_removes_unmaterialized_item(sqlite_path):
    client = build_client(sqlite_path)
    project, work_item = create_project_work_item(client)

    response = client.delete(f"/projects/{project['id']}/work-items/{work_item['id']}")

    assert response.status_code == 204
    assert client.get(f"/projects/{project['id']}/work-items/{work_item['id']}").status_code == 404
    assert client.get(f"/projects/{project['id']}/work-items/summaries").json() == []



def test_project_work_item_delete_returns_404_and_409(sqlite_path):
    client = build_client(sqlite_path)
    project, work_item = create_project_work_item(client)
    other_project = client.post(
        "/projects",
        json={"name": "Other Project", "repo_path": "/repo/other"},
    ).json()
    TaskRepository(sqlite_path).update_work_item_status(work_item["id"], "running")

    missing = client.delete(f"/projects/{project['id']}/work-items/missing")
    wrong_project = client.delete(f"/projects/{other_project['id']}/work-items/{work_item['id']}")
    conflict = client.delete(f"/projects/{project['id']}/work-items/{work_item['id']}")

    assert missing.status_code == 404
    assert wrong_project.status_code == 404
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "Active work items cannot be deleted"



def test_project_work_item_batch_delete_allows_partial_success_and_aliases(sqlite_path):
    client = build_client(sqlite_path)
    project, first = create_project_work_item(client)
    second = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Second WorkItem", "requester": "api-test"},
    ).json()
    blocked = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Blocked WorkItem", "requester": "api-test"},
    ).json()
    other_project = client.post(
        "/projects",
        json={"name": "Other Project", "repo_path": "/repo/other"},
    ).json()
    other_work_item = client.post(
        f"/projects/{other_project['id']}/work-items",
        json={"title": "Other WorkItem", "requester": "api-test"},
    ).json()
    TaskRepository(sqlite_path).update_work_item_status(blocked["id"], "running")

    response = client.post(
        f"/projects/{project['id']}/work-items/delete",
        json={"workItemIds": [first["id"], first["id"], blocked["id"], other_work_item["id"], "missing", second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["requestedWorkItemIds"] == [first["id"], blocked["id"], other_work_item["id"], "missing", second["id"]]
    assert body["deletedWorkItemIds"] == [first["id"], second["id"]]
    assert body["counts"] == {"requested": 5, "deleted": 2, "failed": 3}
    assert [(item["workItemId"], item["code"], item["statusCode"]) for item in body["failed"]] == [
        (blocked["id"], "conflict", 409),
        (other_work_item["id"], "not_in_project", 404),
        ("missing", "not_found", 404),
    ]
    assert client.get(f"/projects/{project['id']}/work-items/{first['id']}").status_code == 404
    assert client.get(f"/projects/{project['id']}/work-items/{second['id']}").status_code == 404
    assert client.get(f"/projects/{project['id']}/work-items/{blocked['id']}").status_code == 200



def test_project_work_item_summaries_include_progress_and_do_not_shadow_detail_route(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project, work_item = create_project_work_item(client)

    draft_response = client.get(f"/projects/{project['id']}/work-items/summaries")

    assert draft_response.status_code == 200
    draft_summary = draft_response.json()[0]
    assert draft_summary["work_item"]["id"] == work_item["id"]
    assert draft_summary["current_plan"] is None
    assert draft_summary["progress"]["total_steps"] == 0
    assert draft_summary["open_risk_count"] == 0

    generate_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    )
    assert generate_response.status_code == 200
    detail = generate_response.json()

    response = client.get(f"/projects/{project['id']}/work-items/summaries")

    assert response.status_code == 200
    summaries = response.json()
    assert [summary["work_item"]["id"] for summary in summaries] == [work_item["id"]]
    summary = summaries[0]
    assert summary["current_plan"]["id"] == detail["plan"]["id"]
    assert summary["progress"]["total_steps"] == len(detail["steps"])
    assert "completed_steps" in summary["progress"]
    assert "blocked_steps" in summary["progress"]
    assert "failed_steps" in summary["progress"]
    assert "progress_percent" in summary["progress"]
    assert summary["next_action"]
    assert summary["failed_task_count"] == 0
    assert summary["blocking_approval_count"] == 0
    assert summary["active_lock_count"] == 0


def test_project_work_item_observability_api_includes_workflow_run_id(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project, work_item = create_project_work_item(client)
    detail_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    )
    assert detail_response.status_code == 200
    detail = detail_response.json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    for record in client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approvals"
    ).json():
        if record["approval_status"] == APPROVAL_STATUS_PENDING:
            assert client.post(
                f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/human-gates/{record['gate_stage']}/approve",
                json={"decided_by": "api-test", "reason": "ready"},
            ).status_code == 200

    materialize_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    )
    assert materialize_response.status_code == 200
    materialized = materialize_response.json()
    assert materialized["task_ids"]
    TaskRepository(sqlite_path).update_task_status(materialized["task_ids"][0], TASK_STATUS_FAILED)

    overview_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/overview"
    )
    assert overview_response.status_code == 200
    overview = overview_response.json()
    assert overview["failed_tasks"]
    assert all("workflow_run_id" in task for task in overview["failed_tasks"])

    execution_map_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/execution-map?plan_id={plan_id}"
    )
    assert execution_map_response.status_code == 200
    execution_map = execution_map_response.json()
    task_summaries = [entry["task"] for entry in execution_map["entries"] if entry["task"]]
    assert task_summaries
    assert all("workflow_run_id" in task for task in task_summaries)

    delivery_report_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/delivery-report"
    )
    assert delivery_report_response.status_code == 200
    delivery_report = delivery_report_response.json()
    assert delivery_report["task_summaries"]
    assert all("workflow_run_id" in task for task in delivery_report["task_summaries"])


def test_task_event_stream_replays_persisted_events(sqlite_path):
    service = TaskEventStreamService(poll_seconds=0.01, heartbeat_seconds=0.01)
    with build_client(sqlite_path, task_event_stream_service=service) as client:
        _project, task = create_project_task(client, title="Stream Replay")
        repository = TaskRepository(sqlite_path)
        running = repository.append_event(task["id"], "TASK_RUNNING", "Task workflow is running")
        repository.append_event(
            task["id"],
            "GRAPH_STEP_STARTED",
            "Graph step started: PLAN",
            {"stage": "PLAN", "node_id": "plan", "node_type": "agent.plan"},
        )
        repository.update_task_status(task["id"], TASK_STATUS_SUCCEEDED)
        repository.append_event(task["id"], "TASK_SUCCEEDED", "Task workflow succeeded")

        response = client.get(f"/tasks/{task['id']}/events")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _decode_sse_events(response.text)
    event_types = [event["type"] for event in events]
    assert event_types[-3:] == [
        "TASK_RUNNING",
        "GRAPH_STEP_STARTED",
        "TASK_SUCCEEDED",
    ]
    running_event = next(event for event in events if event["type"] == "TASK_RUNNING")
    step_event = next(event for event in events if event["type"] == "GRAPH_STEP_STARTED")
    assert running_event["event"] == "TASK_RUNNING"
    assert running_event["id"] == running.id
    assert step_event["payload"]["node_id"] == "plan"


def test_task_event_stream_respects_last_event_id_query_and_header(sqlite_path):
    service = TaskEventStreamService(poll_seconds=0.01, heartbeat_seconds=0.01)
    with build_client(sqlite_path, task_event_stream_service=service) as client:
        _project, task = create_project_task(client, title="Stream Cursor")
        repository = TaskRepository(sqlite_path)
        first = repository.append_event(task["id"], "TASK_RUNNING", "Task workflow is running")
        second = repository.append_event(task["id"], "GRAPH_STEP_STARTED", "Graph step started")
        repository.append_event(task["id"], "TASK_SUCCEEDED", "Task workflow succeeded")
        repository.update_task_status(task["id"], TASK_STATUS_SUCCEEDED)

        query_response = client.get(f"/tasks/{task['id']}/events?last_event_id={first.id}")
        header_response = client.get(
            f"/tasks/{task['id']}/events",
            headers={"Last-Event-ID": str(second.id)},
        )

    query_events = _decode_sse_events(query_response.text)
    header_events = _decode_sse_events(header_response.text)
    assert [event["type"] for event in query_events] == ["GRAPH_STEP_STARTED", "TASK_SUCCEEDED"]
    assert [event["type"] for event in header_events] == ["TASK_SUCCEEDED"]


def test_task_event_stream_unknown_task_returns_404(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/tasks/missing-task/events")

    assert response.status_code == 404
    assert response.json()["detail"] == "Task not found"


def test_project_work_item_plan_generation_job_streams_events(sqlite_path):
    service = WorkItemPlanGenerationService(heartbeat_seconds=0.01)
    with build_client(sqlite_path, plan_generation_service=service) as client:
        project, work_item = create_project_work_item(client)

        start_response = client.post(
            f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate-jobs"
        )

        assert start_response.status_code == 202
        job = start_response.json()
        assert job["status"] in {"queued", "running", "succeeded"}
        assert job["stream_url"].endswith(f"/{job['job_id']}/events")

        job_record = service.get_job(job["job_id"])
        deadline = time.monotonic() + 5
        while job_record is not None and not job_record.is_terminal and time.monotonic() < deadline:
            time.sleep(0.01)
            job_record = service.get_job(job["job_id"])
        assert job_record is not None
        assert job_record.status == "succeeded"

        stream_response = client.get(job["stream_url"])
        assert stream_response.status_code == 200
        assert stream_response.headers["content-type"].startswith("text/event-stream")
        events = _decode_sse_events(stream_response.text)

        event_types = [event["type"] for event in events]
        assert "job_started" in event_types
        assert "work_item_loaded" in event_types
        assert "persistence_completed" in event_types
        assert event_types[-1] == "plan_completed"
        completed = events[-1]
        assert completed["event"] == "plan_completed"
        assert completed["data"]["status"] == "succeeded"
        assert completed["data"]["detail"]["plan"]["status"] == "proposed"
        assert completed["data"]["detail"]["generation_status"] is not None
        assert completed["data"]["detail"]["generation_status"]["source"] == "rule_only"

        status_response = client.get(
            f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate-jobs/{job['job_id']}"
        )
        assert status_response.status_code == 200
        assert status_response.json()["status"] == "succeeded"
        assert status_response.json()["result"]["plan"]["id"] == completed["data"]["plan_id"]

        attempt_response = client.get(
            f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generation-attempts/latest"
        )
        assert attempt_response.status_code == 200
        attempt = attempt_response.json()
        assert attempt["status"] == "succeeded"
        assert attempt["job_id"] == job["job_id"]
        assert attempt["plan_id"] == completed["data"]["plan_id"]
        assert attempt["error"] is None


class FailingApiTestRepository(ApiTestRepository):
    def generate_work_item_plan(
        self,
        work_item_id: str,
        *,
        created_by: str | None = "claude_cli",
        runtime=None,
        progress_callback=None,
        generation_job_id: str | None = None,
        budget=None,
    ):
        work_item = self.get_work_item(work_item_id)
        assert work_item is not None
        preparation = self._prepare_work_item_plan_generation(
            work_item_id,
            created_by=created_by,
            generation_job_id=generation_job_id,
            emit_progress=lambda event_type, **data: progress_callback(event_type, data) if progress_callback else None,
        )
        exc = RuntimeError("forced async plan failure")
        self._record_work_item_plan_generation_failure(preparation, exc, stage="planning")
        raise exc


def test_project_work_item_plan_generation_job_persists_failure_attempt(sqlite_path):
    service = WorkItemPlanGenerationService(heartbeat_seconds=0.01)
    with build_client(
        sqlite_path,
        repository_cls=FailingApiTestRepository,
        plan_generation_service=service,
    ) as client:
        project, work_item = create_project_work_item(client)

        start_response = client.post(
            f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate-jobs"
        )
        assert start_response.status_code == 202
        job = start_response.json()

        job_record = service.get_job(job["job_id"])
        deadline = time.monotonic() + 5
        while job_record is not None and not job_record.is_terminal and time.monotonic() < deadline:
            time.sleep(0.01)
            job_record = service.get_job(job["job_id"])
        assert job_record is not None
        assert job_record.status == "failed"

        stream_response = client.get(job["stream_url"])
        assert stream_response.status_code == 200
        events = _decode_sse_events(stream_response.text)
        assert events[-1]["event"] == "job_failed"
        assert events[-1]["data"]["error"] == "forced async plan failure"

        attempt_response = client.get(
            f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generation-attempts/latest"
        )
        assert attempt_response.status_code == 200
        attempt = attempt_response.json()
        assert attempt["status"] == "failed"
        assert attempt["job_id"] == job["job_id"]
        assert attempt["plan_id"] is None
        assert attempt["error"]["message"] == "forced async plan failure"
        assert attempt["error"]["stage"] == "planning"


def test_project_work_item_plan_clarifications_regenerate_resolved_plan(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Clarification Project", "repo_path": "/repo/clarification"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={
            "title": "Build unclear game",
            "description": "The platform and controls are tbd and unclear.",
            "requester": "api-test",
        },
    ).json()
    first_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    )
    assert first_response.status_code == 200
    first = first_response.json()
    first_plan_id = first["plan"]["id"]
    assert first["plan"]["open_questions"]
    assert first["executionPlan"] is None
    assert "executionPlan" not in first["plan"]["raw_plan"]

    approve_first = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{first_plan_id}/approve",
        json={"decided_by": "api-test"},
    )
    assert approve_first.status_code == 200
    blocked_preview = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{first_plan_id}/preview-materialization"
    )
    assert blocked_preview.status_code == 409
    assert "unresolved open questions" in blocked_preview.json()["detail"]

    answers = [
        {"question_index": index, "answer": f"Answer {index}: use desktop keyboard and Three.js."}
        for index, _question in enumerate(first["plan"]["open_questions"])
    ]
    clarify_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{first_plan_id}/clarifications",
        json={"answered_by": "api-test", "answers": answers},
    )
    assert clarify_response.status_code == 200
    metadata = clarify_response.json()["metadata"]
    assert metadata["planning"]["clarifications"]["answers"][0]["source_plan_id"] == first_plan_id

    second_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    )
    assert second_response.status_code == 200
    second = second_response.json()
    second_plan_id = second["plan"]["id"]
    assert second_plan_id != first_plan_id
    assert second["plan"]["version"] == first["plan"]["version"] + 1
    assert second["plan"]["open_questions"] == []
    assert second["work_item"]["current_plan_id"] == second_plan_id
    assert second["executionPlan"]["schemaVersion"] == 1
    assert second["executionPlan"]["packages"]
    assert second["executionPlan"]["waves"]
    assert second["executionPlan"]["parallelizationDiagnostics"]["parallelizationMode"] == "balanced"

    stale_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{first_plan_id}/clarifications",
        json={"answered_by": "api-test", "answers": answers},
    )
    assert stale_response.status_code == 409

    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{second_plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    preview_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{second_plan_id}/preview-materialization"
    )
    assert preview_response.status_code == 200
    preview = preview_response.json()
    assert preview["executionPlan"]["planId"] == second_plan_id
    assert preview["task_specs"]



    client = build_client(sqlite_path, planning_human_gate_mode="always_require")
    project, work_item = create_project_work_item(client)
    assert work_item["status"] == "draft"
    assert work_item["project_id"] == project["id"]

    list_response = client.get(f"/projects/{project['id']}/work-items")
    assert list_response.status_code == 200
    assert [item["id"] for item in list_response.json()] == [work_item["id"]]

    generate_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    )
    assert generate_response.status_code == 200
    detail = generate_response.json()
    assert detail["work_item"]["status"] == "awaiting_approval"
    assert detail["plan"]["status"] == "proposed"
    assert detail["generationStatus"] is not None
    assert detail["generationStatus"]["approve"]["allowed"] is True
    assert detail["steps"]
    assert detail["grouped_steps"]
    plan_id = detail["plan"]["id"]

    get_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}"
    )
    assert get_response.status_code == 200
    get_detail = get_response.json()
    assert get_detail["plan"]["id"] == plan_id
    generation_status = get_detail["generationStatus"]
    assert generation_status["source"] == "rule_only"
    assert generation_status["degraded"] is False
    assert generation_status["agentStatus"] == "not_applicable"
    assert generation_status["semanticQualityStatus"] == "passed"
    assert generation_status["executionPlanStatus"] in {"compiled", "not_eligible"}
    assert generation_status["regenerate"]["allowed"] is True
    assert generation_status["approve"]["allowed"] is True
    assert generation_status["materialize"]["allowed"] is False
    assert generation_status["traces"] == []

    approvals_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approvals"
    )
    assert approvals_response.status_code == 200
    assert any(record["gate_stage"] == "before_materialization" for record in approvals_response.json())

    approve_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test", "comment": "approved"},
    )
    assert approve_response.status_code == 200
    approved_detail = approve_response.json()
    assert approved_detail["work_item"]["status"] == "approved"
    assert approved_detail["generationStatus"] is not None
    assert approved_detail["generationStatus"]["materialize"]["allowed"] is False
    assert "before_materialization" in approved_detail["generationStatus"]["materialize"]["reason"]

    blocked_materialize_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    )
    assert blocked_materialize_response.status_code == 409

    gate_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/human-gates/before_materialization/approve",
        json={"decided_by": "api-test", "reason": "ready"},
    )
    assert gate_response.status_code == 200
    assert gate_response.json()["approval_status"] == "APPROVED"
    for record in client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approvals"
    ).json():
        if record["approval_status"] == APPROVAL_STATUS_PENDING:
            assert client.post(
                f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/human-gates/{record['gate_stage']}/approve",
                json={"decided_by": "api-test", "reason": "ready"},
            ).status_code == 200

    materialize_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    )
    assert materialize_response.status_code == 200
    materialized = materialize_response.json()
    assert materialized["status"] == "materialized"
    assert materialized["work_item_id"] == work_item["id"]
    assert materialized["plan_id"] == plan_id
    assert materialized["created"] is True
    assert len(materialized["task_ids"]) == len(detail["steps"])
    assert materialized["links"]
    step_links = [link for link in materialized["links"] if link["plan_step_id"] is not None]
    assert len(step_links) == len(detail["steps"])
    assert all(link["materialization_key"] for link in step_links)

    repeat_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    )
    assert repeat_response.status_code == 200
    repeat = repeat_response.json()
    assert repeat["status"] == "already_materialized"
    assert repeat["created"] is False
    assert repeat["task_ids"] == materialized["task_ids"]

    repository = TaskRepository(sqlite_path)
    tasks = repository.list_tasks(project_id=project["id"])
    assert {task.id for task in tasks} == set(materialized["task_ids"])

    overview_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/overview"
    )
    assert overview_response.status_code == 200
    overview = overview_response.json()
    assert overview["work_item"]["id"] == work_item["id"]
    assert overview["progress"]["total_steps"] == len(detail["steps"])
    assert overview["scheduling_signal"]["plan_id"] == plan_id

    structure_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/structure"
    )
    assert structure_response.status_code == 200
    structure = structure_response.json()
    assert structure["plan"]["id"] == plan_id
    assert structure["delivery_phases"]
    assert structure["delivery_phases"][0]["source"] == "derived"

    execution_map_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/execution-map?plan_id={plan_id}"
    )
    assert execution_map_response.status_code == 200
    execution_map = execution_map_response.json()
    assert execution_map["entries"]
    assert {entry["plan_step"]["id"] for entry in execution_map["entries"]} == {
        step["id"] for step in detail["steps"]
    }
    assert all("dependencySummary" in entry for entry in execution_map["entries"])
    assert all("upstreamDependencies" in entry for entry in execution_map["entries"])
    assert all("downstreamDependencies" in entry for entry in execution_map["entries"])
    assert any(entry["upstreamDependencies"] for entry in execution_map["entries"])
    assert any(entry["downstreamDependencies"] for entry in execution_map["entries"])

    report_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/delivery-report"
    )
    assert report_response.status_code == 200
    assert report_response.json()["work_item"]["id"] == work_item["id"]

    recovery_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/recovery-actions"
    )
    assert recovery_response.status_code == 200
    assert recovery_response.json()["actions"]


def test_project_work_item_plan_markdown_export(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_require")
    project, work_item = create_project_work_item(client)

    generate_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    )
    assert generate_response.status_code == 200
    detail = generate_response.json()
    plan_id = detail["plan"]["id"]

    response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/export.md"
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    disposition = response.headers["content-disposition"]
    assert "attachment" in disposition
    assert ".md" in disposition
    assert "# WorkItem Plan:" in response.text
    assert work_item["id"] in response.text
    assert plan_id in response.text
    assert "## Requirement Summary" in response.text
    assert "## Generation Status" in response.text
    assert "## Steps" in response.text
    assert detail["steps"][0]["step_key"] in response.text

    missing_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/missing/export.md"
    )
    assert missing_response.status_code == 404
    assert missing_response.json()["detail"] == "Work item plan not found"


def test_project_work_item_plan_api_reparallelizes_preview_and_persist(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="policy_based")
    project = client.post(
        "/projects",
        json={"name": "Planning Project", "repo_path": "/repo/planning"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={
            "title": "Reparallelize existing plan",
            "description": "database migration lock recovery workflow api",
        },
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]

    preview_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/reparallelize",
        json={
            "parallelizationMode": "maximize_safe",
            "manifestNormalization": True,
            "contractTransform": True,
            "persist": False,
        },
    )
    assert preview_response.status_code == 200
    preview = preview_response.json()
    assert preview["persisted"] is False
    assert preview["sourcePlanId"] == plan_id
    assert preview["planId"] == plan_id
    assert preview["executionPlan"]["parallelizationMode"] == "maximize_safe"
    assert preview["beforeOptimization"]
    assert preview["afterOptimization"]
    assert preview["diagnostics"]["parallelizationMode"] == "maximize_safe"
    assert isinstance(preview["changes"], list)
    assert client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans"
    ).json()[0]["id"] == plan_id

    persist_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/reparallelize",
        json={"parallelizationMode": "maximize_safe", "persist": True},
    )
    assert persist_response.status_code == 200
    persisted = persist_response.json()
    assert persisted["persisted"] is True
    assert persisted["sourcePlanId"] == plan_id
    assert persisted["planId"] != plan_id
    assert persisted["version"] == detail["plan"]["version"] + 1
    assert persisted["executionPlan"]["parallelizationMode"] == "maximize_safe"
    plans = client.get(f"/projects/{project['id']}/work-items/{work_item['id']}/plans").json()
    assert [plan["id"] for plan in plans] == [persisted["planId"], plan_id]

    unsupported_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/reparallelize",
        json={"manifestNormalization": False},
    )
    assert unsupported_response.status_code == 400



def test_project_work_item_plan_api_previews_and_materializes_multi_task(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_require")
    project = client.post(
        "/projects",
        json={"name": "Planning Project", "repo_path": "/repo/planning"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={
            "title": "Implement multi-task materialization",
            "description": "database migration lock recovery workflow api",
        },
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]
    detail_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}"
    )
    assert detail_response.status_code == 200
    assert detail_response.json()["executionPlan"]["schemaVersion"] == 1
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    for record in client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approvals"
    ).json():
        if record["approval_status"] == APPROVAL_STATUS_PENDING and record["required_reason"] != "Spec Freeze approval required before implementation.":
            assert client.post(
                f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/human-gates/{record['gate_stage']}/approve",
                json={"decided_by": "api-test"},
            ).status_code == 200

    preview_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/preview-materialization"
    )
    assert preview_response.status_code == 200
    preview = preview_response.json()
    assert preview["executionPlan"]["schemaVersion"] == 1
    assert preview["executionPlan"]["waves"]
    assert preview["executionPlan"]["packages"]
    assert preview["specFreeze"]["status"] == "draft"
    assert preview["acceptanceTestSkeleton"]["testFiles"]
    assert isinstance(preview["executionPlan"]["dependencyEdges"], list)
    assert isinstance(preview["executionPlan"]["conflictEdges"], list)
    assert preview["executionPlan"]["maxParallelism"] >= 1
    assert "integration" in preview["executionPlan"]
    assert len(preview["task_specs"]) == len(preview["executionPlan"]["packages"])
    first_spec = preview["task_specs"][0]
    assert {
        "affectedPaths",
        "requiredCapabilities",
        "resourceLockHints",
        "isolationHints",
        "humanGateRequired",
        "verificationStrategy",
        "workPackageId",
        "executionWaveId",
        "role",
        "parallelGroup",
        "integrationRequired",
    }.issubset(first_spec)
    assert ":package:" in first_spec["idempotencyKey"]
    assert first_spec["linkType"] in {
        "work_package_task",
        "integration_task",
        "verification_task",
        "spec_freeze_task",
        "acceptance_test_skeleton_task",
    }
    assert isinstance(first_spec["affectedPaths"], list)
    assert isinstance(first_spec["requiredCapabilities"], list)
    assert isinstance(first_spec["resourceLockHints"], list)
    assert isinstance(first_spec["isolationHints"], dict)
    assert isinstance(first_spec["humanGateRequired"], bool)
    assert isinstance(first_spec["verificationStrategy"], list)
    assert preview["strategy"] == "execution_plan"
    assert preview["fallback_strategy"] == "multi_task"
    assert isinstance(preview["parallelization_eligible"], bool)
    assert isinstance(preview["downgrade_reasons"], list)
    assert preview["materialization_only"] is True
    assert preview["auto_execution"] is False
    policy = preview["parallelization_policy"]
    assert policy["schemaVersion"] == 1
    assert policy["strategy"] == preview["strategy"]
    assert policy["maxRecommendedParallelism"] == preview["executionPlan"]["maxParallelism"]
    assert policy["fallbackStrategy"] == preview["fallback_strategy"]
    assert policy["eligible"] == preview["parallelization_eligible"]
    assert policy["downgradeReasons"] == preview["downgrade_reasons"]
    assert policy["materializationOnly"] is True
    assert policy["autoExecution"] is False
    assert preview["parallelizationMode"] == "balanced"
    assert preview["executionPlan"]["parallelizationMode"] == "balanced"
    assert preview["beforeOptimization"]["waves"]
    assert preview["afterOptimization"]["waves"]
    assert preview["parallelizationDiagnostics"]["parallelizationMode"] == "balanced"
    assert policy["parallelizationMode"] == "balanced"

    single_pipeline_preview_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/preview-materialization",
        json={"mode": "single_pipeline_task", "parallelizationMode": "conservative"},
    )
    assert single_pipeline_preview_response.status_code == 200
    single_pipeline_preview = single_pipeline_preview_response.json()
    assert single_pipeline_preview["executionPlan"] is None
    assert single_pipeline_preview["parallelizationMode"] == "conservative"
    assert single_pipeline_preview["task_specs"]

    maximize_preview_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/preview-materialization",
        json={"parallelizationMode": "maximize_safe"},
    )
    assert maximize_preview_response.status_code == 200
    maximize_preview = maximize_preview_response.json()
    assert maximize_preview["parallelizationMode"] == "maximize_safe"
    assert maximize_preview["executionPlan"]["parallelizationMode"] == "maximize_safe"
    assert maximize_preview["parallelizationDiagnostics"]["parallelizationMode"] == "maximize_safe"

    invalid_mode_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/preview-materialization",
        json={"parallelizationMode": "unsafe"},
    )
    assert invalid_mode_response.status_code == 422
    approve_spec_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/spec-freeze/approve",
        json={"decided_by": "api-test", "reason": "Spec reviewed"},
    )
    assert approve_spec_response.status_code == 200
    assert approve_spec_response.json()["approval_status"] == "APPROVED"
    approved_preview_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/preview-materialization"
    )
    assert approved_preview_response.status_code == 200
    assert approved_preview_response.json()["specFreeze"]["status"] == "approved"
    assert TaskRepository(sqlite_path).list_tasks(project_id=project["id"]) == []

    materialize_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize",
        json={"parallelizationMode": "balanced"},
    )
    assert materialize_response.status_code == 200
    materialized = materialize_response.json()
    assert materialized["status"] == "materialized"
    assert materialized["parallelizationMode"] == "balanced"
    assert materialized["beforeOptimization"]["waves"]
    assert materialized["afterOptimization"]["waves"]
    assert materialized["parallelizationDiagnostics"]["parallelizationMode"] == "balanced"
    assert len(materialized["task_ids"]) == len(preview["executionPlan"]["packages"])
    package_links = [
        link
        for link in materialized["links"]
        if link["link_type"]
        in {
            "work_package_task",
            "integration_task",
            "verification_task",
            "spec_freeze_task",
            "acceptance_test_skeleton_task",
        }
    ]
    assert len(package_links) == len(preview["executionPlan"]["packages"])
    assert all(link["materialization_key"] and ":package:" in link["materialization_key"] for link in package_links)
    assert all(link["workPackageId"] for link in package_links)
    assert materialized["createdTasks"]

    repeat_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    )
    assert repeat_response.status_code == 200
    repeat = repeat_response.json()
    assert repeat["status"] == "already_materialized"
    assert repeat["task_ids"] == materialized["task_ids"]
    assert repeat["parallelizationMode"] == "balanced"

    mode_mismatch_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize",
        json={"parallelizationMode": "conservative"},
    )
    assert mode_mismatch_response.status_code == 409
    assert "parallelizationMode=balanced" in mode_mismatch_response.json()["detail"]


def test_task_detail_includes_materialized_work_item_memberships(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Task Membership Project", "repo_path": "/repo/task-membership"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Expose task WorkItems", "description": "Show task ownership."},
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()
    task_id = materialized["task_ids"][0]

    response = client.get(f"/tasks/{task_id}?include_delivery_report_payload=false")

    assert response.status_code == 200
    body = response.json()
    assert body["work_items"]
    membership = body["work_items"][0]
    assert membership["work_item"]["id"] == work_item["id"]
    assert membership["work_item"]["title"] == work_item["title"]
    assert membership["link"]["task_id"] == task_id
    assert membership["link"]["work_item_id"] == work_item["id"]
    assert membership["link"]["plan_id"] == plan_id
    assert "workPackageId" in membership["link"]
    assert "role" in membership["link"]


def test_project_work_item_plan_materialize_auto_start_starts_parent_execution_workflow(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Materialize Auto Project", "repo_path": "/repo/materialize-auto"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Implement materialize auto start", "description": "Create tasks and execute."},
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize",
        json={"autoStart": True, "maxParallel": 2},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "materialized"
    assert body["task_ids"]
    assert body["autoStartResult"] is None
    assert body["autoStartError"] is None
    execution = body["execution"]
    assert execution is not None
    assert execution["mode"] == "temporal_parent_workflow"
    assert execution["maxParallel"] == 2
    assert len(temporal.calls) == 1
    args, kwargs = temporal.calls[0]
    assert args[0] is WorkItemPlanExecutionWorkflow.run
    assert args[0] is not TaskWorkflow.run
    assert kwargs["id"] == f"work-item-plan-exec-{work_item['id']}-{plan_id}"
    assert kwargs["args"][0:3] == [project["id"], work_item["id"], plan_id]
    options = kwargs["args"][3]
    assert options["mode"] == "temporal_parent_workflow"
    assert options["max_parallel"] == 2
    assert options["workflow_id"] == kwargs["id"]
    repository = TaskRepository(sqlite_path)
    assert all(call_args[0] is not TaskWorkflow.run for call_args, _call_kwargs in temporal.calls)
    for task_id in body["task_ids"]:
        assert repository.get_task(task_id).status == TASK_STATUS_CREATED
        assert repository.get_workflow_start_outbox(task_id) is None


def test_project_work_item_plan_materialize_rejects_max_parallel_without_auto_start(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")

    response = client.post(
        "/projects/project/work-items/work-item/plans/plan/materialize",
        json={"maxParallel": 2},
    )

    assert response.status_code == 422


def test_project_work_item_plan_materialize_rejects_invalid_max_parallel(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")

    response = client.post(
        "/projects/project/work-items/work-item/plans/plan/materialize",
        json={"autoStart": True, "maxParallel": 0},
    )

    assert response.status_code == 422


def test_project_work_item_plan_start_ready_starts_roots_and_supports_dry_run(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Start Ready Project", "repo_path": "/repo/start-ready"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={
            "title": "Implement scheduler",
            "description": "Start ready tasks.",
        },
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()

    dry_run = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/start-ready",
        json={"maxParallel": 1, "dryRun": True},
    )

    assert dry_run.status_code == 200
    dry_body = dry_run.json()
    assert dry_body["workItemId"] == work_item["id"]
    assert dry_body["planId"] == plan_id
    assert dry_body["startedTaskIds"] == []
    assert len(dry_body["selectedTaskIds"]) == 1
    assert dry_body["maxParallel"] == 1
    assert dry_body["limits"]["requestedMaxParallel"] == 1
    assert dry_body["limits"]["maxRunningTasksPerProject"] == 3
    assert dry_body["activeCounts"]["project"] == 0
    assert dry_body["dryRun"] is True
    assert any(item["reason"] == "dry_run" for item in dry_body["skipped"])
    assert dry_body["parallelizationDiagnostics"]["runtimeSelection"]["selectedTaskIds"] == dry_body["selectedTaskIds"]
    assert dry_body["blocked"]
    assert all(item["parallelizationHint"] for item in dry_body["blocked"])
    task_list_response = client.get(f"/projects/{project['id']}/tasks?status=CREATED&limit=200")
    assert task_list_response.status_code == 200
    task_list = task_list_response.json()
    parallel_tasks = [task for task in task_list if task.get("parallelStatus")]
    assert parallel_tasks
    parallel_status = parallel_tasks[0]["parallelStatus"]
    assert parallel_status["workItemId"] == work_item["id"]
    assert parallel_status["planId"] == plan_id
    assert parallel_status["workPackageId"]
    assert "waveId" in parallel_status
    assert "parallelGroup" in parallel_status
    assert isinstance(parallel_status["isParallelCandidate"], bool)
    assert len(temporal.calls) == 0
    repository = TaskRepository(sqlite_path)
    for task_id in materialized["task_ids"]:
        task = repository.get_task(task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert task.workflow_id is None

    start = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/start-ready",
        json={"maxParallel": 1},
    )

    assert start.status_code == 409
    assert "/execution/start" in start.json()["detail"]
    assert len(temporal.calls) == 0


def test_project_work_item_plan_execution_start_starts_parent_workflow(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Execution Start Project", "repo_path": "/repo/execution-start"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Implement execution start", "description": "Start parent workflow."},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/start",
        json={"mode": "temporal_parent_workflow", "maxParallel": 1},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "temporal_parent_workflow"
    assert body["maxParallel"] == 1
    assert body["workflowId"] == f"work-item-plan-exec-{work_item['id']}-{plan_id}"
    assert len(temporal.calls) == 1
    args, kwargs = temporal.calls[0]
    assert args[0] is WorkItemPlanExecutionWorkflow.run
    assert args[0] is not TaskWorkflow.run
    assert all(call_args[0] is not TaskWorkflow.run for call_args, _call_kwargs in temporal.calls)
    assert kwargs["id"] == body["workflowId"]
    assert kwargs["args"][0:3] == [project["id"], work_item["id"], plan_id]
    assert kwargs["args"][3]["mode"] == "temporal_parent_workflow"
    assert kwargs["args"][3]["max_parallel"] == 1
    repository = TaskRepository(sqlite_path)
    for task_id in materialized["task_ids"]:
        assert repository.get_task(task_id).status == TASK_STATUS_CREATED
        assert repository.get_workflow_start_outbox(task_id) is None


def test_project_work_item_plan_execution_run_bulk_start_records_selected_intent(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Bulk Start Project", "repo_path": "/repo/bulk-start"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={
            "title": "Implement scheduler",
            "description": "Start ready tasks.",
        },
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()
    repository = TaskRepository(sqlite_path)
    context = repository.get_work_item_execution_context(work_item["id"], plan_id)
    assert context is not None
    assert len(context.steps) >= 2
    first_step = context.steps[0]
    second_step = context.steps[1]
    upstream_link = next(link for link in context.task_links if link.plan_step_id == first_step.id)
    downstream_link = next(link for link in context.task_links if link.plan_step_id == second_step.id)
    selected_ids = [upstream_link.task_id, downstream_link.task_id]
    unselected_ids = [task_id for task_id in materialized["task_ids"] if task_id not in selected_ids]

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution-runs",
        json={"taskIds": selected_ids, "startMode": "enqueue", "maxParallel": 10},
    )

    assert response.status_code == 200
    body = response.json()
    execution = body["execution"]
    start_result = body["startResult"]
    assert execution["mode"] == "service_scheduler"
    assert execution["selectedTaskIds"] == selected_ids
    assert execution["startMode"] == "enqueue"
    assert execution["lastBatchTaskIds"] == [upstream_link.task_id]
    assert start_result["startedTaskIds"] == [upstream_link.task_id]
    assert {item["taskId"] for item in start_result["blocked"]} == {downstream_link.task_id}
    assert start_result["blocked"][0]["reason"] == "unsatisfied_dependency"
    assert start_result["blocked"][0]["parallelizationHint"]
    assert "hard dependencies" in start_result["blocked"][0]["parallelizationHint"]
    assert execution["executionRunId"] == f"service-scheduler-{work_item['id']}-{plan_id}"
    assert {item["taskId"] for item in execution["blockedTaskDetails"]} == {downstream_link.task_id}
    blocked_detail = execution["blockedTaskDetails"][0]
    assert blocked_detail["reason"] == "unsatisfied_dependency"
    assert blocked_detail["upstreamTaskIds"] == [upstream_link.task_id]
    assert blocked_detail["parallelizationHint"] == start_result["blocked"][0]["parallelizationHint"]
    status_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/status"
    )
    assert status_response.status_code == 200
    execution_status = status_response.json()
    assert execution_status["selectedTaskIds"] == selected_ids
    assert execution_status["blockedTaskDetails"] == execution["blockedTaskDetails"]
    upstream_task = repository.get_task(upstream_link.task_id)
    downstream_task = repository.get_task(downstream_link.task_id)
    assert upstream_task is not None
    assert downstream_task is not None
    assert upstream_task.status == TASK_STATUS_QUEUED
    assert upstream_task.workflow_id == f"task-{upstream_link.task_id}"
    assert downstream_task.status == TASK_STATUS_CREATED
    assert downstream_task.workflow_id is None
    for task_id in unselected_ids:
        task = repository.get_task(task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert task.workflow_id is None
    task_list_response = client.get(f"/projects/{project['id']}/tasks?status=CREATED&limit=200")
    assert task_list_response.status_code == 200
    created_tasks = task_list_response.json()
    downstream_summary = next(task for task in created_tasks if task["id"] == downstream_link.task_id)
    downstream_parallel = downstream_summary["parallelStatus"]
    assert downstream_summary["status"] == TASK_STATUS_CREATED
    assert downstream_parallel["includedInExecution"] is True
    assert downstream_parallel["executionRunId"] == execution["executionRunId"]
    assert downstream_parallel["executionStatus"] == "running"
    assert downstream_parallel["blockedReason"] == "unsatisfied_dependency"
    assert downstream_parallel["waitingForTaskIds"] == [upstream_link.task_id]
    assert downstream_parallel["parallelizationHint"] == blocked_detail["parallelizationHint"]
    assert downstream_parallel["ready"] is False
    for task_id in unselected_ids:
        unselected_summary = next((task for task in created_tasks if task["id"] == task_id), None)
        if unselected_summary is not None and unselected_summary.get("parallelStatus"):
            assert unselected_summary["parallelStatus"].get("includedInExecution") is False
    queued_task_list_response = client.get(f"/projects/{project['id']}/tasks?status=QUEUED&limit=200")
    assert queued_task_list_response.status_code == 200
    queued_summary = next(task for task in queued_task_list_response.json() if task["id"] == upstream_link.task_id)
    assert queued_summary["parallelStatus"]["includedInExecution"] is True
    assert queued_summary["parallelStatus"]["executionRunId"] == execution["executionRunId"]
    persisted = repository.get_work_item_plan_execution_run(work_item["id"], plan_id)
    assert persisted is not None
    assert persisted.selected_task_ids == selected_ids
    assert persisted.blocked_task_details == execution["blockedTaskDetails"]
    assert persisted.start_mode == "enqueue"


def test_project_work_item_plan_execution_detail_and_continue(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Execution Detail Project", "repo_path": "/repo/execution-detail"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Implement execution detail scheduler", "description": "Show run control plane."},
    ).json()
    plan = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = plan["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize").json()

    not_started = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/detail"
    )
    assert not_started.status_code == 404
    unknown_run = client.get("/execution-runs/missing-run/detail")
    assert unknown_run.status_code == 404

    repository = TaskRepository(sqlite_path)
    context = repository.get_work_item_execution_context(work_item["id"], plan_id)
    assert context is not None
    upstream_link = next(link for link in context.task_links if link.plan_step_id == context.steps[0].id)
    downstream_link = next(link for link in context.task_links if link.plan_step_id == context.steps[1].id)
    selected_ids = [upstream_link.task_id, downstream_link.task_id]

    start_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution-runs",
        json={"taskIds": selected_ids, "startMode": "enqueue", "maxParallel": 1},
    )
    assert start_response.status_code == 200

    detail_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/detail"
    )
    assert detail_response.status_code == 200
    detail = detail_response.json()
    execution_run_id = detail["execution"]["executionRunId"]
    run_detail_response = client.get(f"/execution-runs/{execution_run_id}/detail")
    assert run_detail_response.status_code == 200
    assert run_detail_response.json() == detail
    assert detail["execution"]["selectedTaskIds"] == selected_ids
    assert detail["workItem"]["id"] == work_item["id"]
    assert detail["plan"]["id"] == plan_id
    assert {task["id"] for task in detail["tasks"]} == set(selected_ids)
    assert [task["id"] for task in detail["running"]] == [upstream_link.task_id]
    assert [item["taskId"] for item in detail["blockedDetails"]] == [downstream_link.task_id]
    assert detail["blockedDetails"][0]["category"] == "dependency"
    assert detail["nextAction"]["action"] == "wait_running_tasks"
    assert detail["cancellable"] is True
    assert detail["continuable"] is False

    repository.update_task_status(upstream_link.task_id, TASK_STATUS_SUCCEEDED)
    continue_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/continue"
    )
    assert continue_response.status_code == 200
    continued = continue_response.json()
    assert continued["execution"]["selectedTaskIds"] == selected_ids
    assert continued["execution"]["lastBatchTaskIds"] == [upstream_link.task_id]
    assert continued["execution"]["lastError"]["reason"] == "batch integration did not pass"
    assert continued["nextAction"]["action"] == "failed_terminal"
    downstream = repository.get_task(downstream_link.task_id)
    assert downstream is not None
    assert downstream.status == TASK_STATUS_CREATED
    assert repository.get_workflow_start_outbox(downstream_link.task_id) is None
    assert len(temporal.calls) == 1
    args, kwargs = temporal.calls[0]
    assert args[0] is IntegrationArbiterWorkflow.run
    assert kwargs["args"][0:3] == [project["id"], work_item["id"], plan_id]
    assert kwargs["args"][3]["producing_task_ids"] == [upstream_link.task_id]
    assert kwargs["args"][3]["persist_integration_state"] is True


def test_service_scheduler_execution_cancel_stops_future_auto_start_without_temporal_cancel(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Cancel Bulk Start Project", "repo_path": "/repo/cancel-bulk-start"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Cancel scheduler", "description": "Stop future starts."},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize").json()
    repository = TaskRepository(sqlite_path)
    context = repository.get_work_item_execution_context(work_item["id"], plan_id)
    assert context is not None
    first_step = context.steps[0]
    second_step = context.steps[1]
    upstream_link = next(link for link in context.task_links if link.plan_step_id == first_step.id)
    downstream_link = next(link for link in context.task_links if link.plan_step_id == second_step.id)
    selected_ids = [upstream_link.task_id, downstream_link.task_id]

    start_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution-runs",
        json={"taskIds": selected_ids, "startMode": "enqueue"},
    )
    assert start_response.status_code == 200
    assert start_response.json()["execution"]["mode"] == "service_scheduler"

    cancel_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/cancel"
    )

    assert cancel_response.status_code == 200
    cancelled = cancel_response.json()
    assert cancelled["status"] == "cancelled"
    child_handle = temporal.handles[f"task-{upstream_link.task_id}"]
    assert child_handle.cancelled is True
    repository.update_task_status(upstream_link.task_id, TASK_STATUS_SUCCEEDED)
    status_response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/status"
    )
    assert status_response.status_code == 200
    assert status_response.json()["status"] == "cancelled"
    downstream = repository.get_task(downstream_link.task_id)
    assert downstream is not None
    assert downstream.status == TASK_STATUS_CREATED
    assert repository.get_workflow_start_outbox(downstream_link.task_id) is None
    task_list_response = client.get(f"/projects/{project['id']}/tasks?status=CREATED&limit=200")
    downstream_summary = next(task for task in task_list_response.json() if task["id"] == downstream_link.task_id)
    assert downstream_summary["parallelStatus"]["includedInExecution"] is True
    assert downstream_summary["parallelStatus"]["executionStatus"] == "cancelled"


def test_project_work_item_task_retry_resets_and_starts_failed_materialized_task(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Retry Failed Materialized Task", "repo_path": "/repo/retry-materialized"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Retry failed package", "description": "Retry one failed materialized task."},
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()
    repository = TaskRepository(sqlite_path)
    task_id = next(
        candidate
        for candidate in materialized["task_ids"]
        if not repository.list_unsatisfied_task_dependencies(candidate)
    )
    failed = repository.update_task_status(task_id, TASK_STATUS_FAILED)
    assert failed is not None
    assert failed.status == TASK_STATUS_FAILED

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/tasks/{task_id}/retry"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "temporal_parent_workflow"
    assert body["workflowId"] == f"work-item-plan-exec-{work_item['id']}-{plan_id}"
    assert body["selectedTaskIds"] == [task_id]
    assert body["status"] == "running"
    assert len(temporal.calls) == 1
    args, kwargs = temporal.calls[0]
    assert args[0] is WorkItemPlanExecutionWorkflow.run
    assert args[0] is not TaskWorkflow.run
    assert kwargs["id"] == f"work-item-plan-exec-{work_item['id']}-{plan_id}"
    assert kwargs["args"][3]["selected_task_ids"] == [task_id]
    updated = repository.get_task(task_id)
    assert updated is not None
    assert updated.status == TASK_STATUS_CREATED
    assert updated.workflow_id is None
    assert repository.get_workflow_start_outbox(task_id) is None


def test_generic_task_start_rejects_materialized_work_item_task(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post("/projects", json={"name": "Block Materialized Start", "repo_path": "/repo/block-start"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Block direct task start", "description": "Materialized tasks require parent workflow."},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize").json()
    repository = TaskRepository(sqlite_path)
    task_id = next(task_id for task_id in materialized["task_ids"] if not repository.list_unsatisfied_task_dependencies(task_id))

    response = client.post(f"/tasks/{task_id}/start")

    assert response.status_code == 409
    assert "WorkItemPlanExecutionWorkflow" in response.json()["detail"]
    assert temporal.calls == []
    task = repository.get_task(task_id)
    assert task is not None
    assert task.status == TASK_STATUS_CREATED
    assert task.workflow_id is None
    assert repository.get_workflow_start_outbox(task_id) is None


def test_project_tasks_batch_start_rejects_materialized_work_item_task(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post("/projects", json={"name": "Block Batch Materialized", "repo_path": "/repo/block-batch"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Block batch start", "description": "Materialized tasks require parent workflow."},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize").json()
    repository = TaskRepository(sqlite_path)
    task_id = next(task_id for task_id in materialized["task_ids"] if not repository.list_unsatisfied_task_dependencies(task_id))

    dry_run = client.post(f"/projects/{project['id']}/tasks/start", json={"taskIds": [task_id], "dryRun": True})
    start = client.post(f"/projects/{project['id']}/tasks/start", json={"taskIds": [task_id]})

    assert dry_run.status_code == 200
    assert dry_run.json()["startedTaskIds"] == []
    assert dry_run.json()["failed"][0]["statusCode"] == 409
    assert "WorkItemPlanExecutionWorkflow" in dry_run.json()["failed"][0]["message"]
    assert start.status_code == 200
    assert start.json()["startedTaskIds"] == []
    assert start.json()["failed"][0]["statusCode"] == 409
    assert "WorkItemPlanExecutionWorkflow" in start.json()["failed"][0]["message"]
    assert temporal.calls == []
    task = repository.get_task(task_id)
    assert task is not None
    assert task.status == TASK_STATUS_CREATED
    assert task.workflow_id is None
    assert repository.get_workflow_start_outbox(task_id) is None


def test_project_work_item_plan_start_ready_requires_materialized_plan(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Start Ready Project", "repo_path": "/repo/start-ready"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Implement planning"},
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/start-ready",
        json={"dryRun": True},
    )

    assert response.status_code == 409
    assert "not materialized" in response.json()["detail"]


def test_project_work_item_plan_start_ready_human_gate_pending_blocks(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_require")
    project = client.post(
        "/projects",
        json={"name": "Start Ready Gated", "repo_path": "/repo/start-ready"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Gated execution"},
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip").materialize_work_item_plan(
        work_item["id"],
        plan_id,
    )

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/start-ready",
        json={"dryRun": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["startedTaskIds"] == []
    assert len(temporal.calls) == 0
    assert {item["taskId"] for item in body["blocked"]} == set(materialized.task_ids)
    assert {item["reason"] for item in body["blocked"]} == {"human_gate_pending"}


def test_project_work_item_plan_api_accepts_explicit_single_pipeline_materialize(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Planning Project", "repo_path": "/repo/planning"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Implement legacy materialization"},
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    for record in client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approvals"
    ).json():
        if record["approval_status"] == APPROVAL_STATUS_PENDING:
            assert client.post(
                f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/human-gates/{record['gate_stage']}/approve",
                json={"decided_by": "api-test"},
            ).status_code == 200

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize",
        json={"mode": "single_pipeline_task"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["created"] is True
    assert len(body["task_ids"]) == 1
    assert len([link for link in body["links"] if link["link_type"] == "single_pipeline_task"]) == 1


    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Planning Project", "repo_path": "/repo/planning"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Implement planning"},
    ).json()
    detail = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate"
    ).json()

    materialize_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{detail['plan']['id']}/materialize"
    )

    assert materialize_response.status_code == 409
    assert TaskRepository(sqlite_path).list_tasks(project_id=project["id"]) == []


def test_project_work_item_api_cross_project_access_returns_404(sqlite_path):
    client = build_client(sqlite_path)
    first = client.post("/projects", json={"name": "First", "repo_path": "/repo/first"}).json()
    second = client.post("/projects", json={"name": "Second", "repo_path": "/repo/second"}).json()
    work_item = client.post(
        f"/projects/{first['id']}/work-items",
        json={"title": "Project scoped work item"},
    ).json()

    response = client.get(f"/projects/{second['id']}/work-items/{work_item['id']}")

    assert response.status_code == 404


def test_project_task_api_accepts_pipeline_selection(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Pipeline Project", "repo_path": "/repo/pipeline"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={
            "title": "Pipeline task",
            "description": "Run three workflows",
            "pipeline": {
                "steps": [
                    {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
                    {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "default_builtin"},
                    {"step_key": "workflow_c", "step_name": "Workflow C", "workflow_id": "default_builtin"},
                ]
            },
        },
    )

    assert response.status_code == 201
    task = response.json()
    detail_response = client.get(f"/tasks/{task['id']}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert [step["step_order"] for step in detail["pipeline_steps"]] == [1, 2, 3]
    assert [step["step_key"] for step in detail["pipeline_steps"]] == [
        "workflow_a",
        "workflow_b",
        "workflow_c",
    ]
    assert detail["workflow_runs"] == []


def test_task_template_api_creates_lists_updates_and_deletes(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Template Project", "repo_path": "/repo/template"},
    ).json()

    create_response = client.post(
        f"/projects/{project['id']}/task-templates",
        json={
            "name": "Default template",
            "description": "Use default workflow",
            "workflow_id": "default_builtin",
            "title_template": "Task: {description_first_line}",
        },
    )

    assert create_response.status_code == 201
    template = create_response.json()
    assert template["project_id"] == project["id"]
    assert template["execution_mode"] == "workflow"
    assert template["pipeline_steps"] == []

    list_response = client.get(f"/projects/{project['id']}/task-templates")
    assert list_response.status_code == 200
    assert [item["id"] for item in list_response.json()] == [template["id"]]

    update_response = client.patch(
        f"/task-templates/{template['id']}",
        json={"name": "Updated template", "enabled": False},
    )
    assert update_response.status_code == 200
    assert update_response.json()["name"] == "Updated template"
    assert update_response.json()["enabled"] is False

    delete_response = client.delete(f"/task-templates/{template['id']}")
    assert delete_response.status_code == 204
    assert client.get(f"/task-templates/{template['id']}").status_code == 404


def test_task_template_api_creates_and_starts_task_from_description(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post(
        "/projects",
        json={"name": "Template Start Project", "repo_path": "/repo/template-start"},
    ).json()
    template = client.post(
        f"/projects/{project['id']}/task-templates",
        json={
            "name": "Starter",
            "workflow_id": "default_builtin",
            "title_template": "Generated: {description_first_line}",
        },
    ).json()

    response = client.post(
        f"/task-templates/{template['id']}/tasks",
        json={"description": "Implement template start\nwith details"},
    )

    assert response.status_code == 200
    body = response.json()
    task = body["task"]
    assert body["template_id"] == template["id"]
    assert task["project_id"] == project["id"]
    assert task["title"] == "Generated: Implement template start"
    assert task["status"] == TASK_STATUS_QUEUED
    assert task["workflow_id"] == f"task-{task['id']}"
    assert body["start"]["workflow_id"] == f"task-{task['id']}"
    assert body["start"]["workflow_run_id"] == "fake-run-id"
    assert temporal.calls


def test_task_template_api_rejects_disabled_template_create(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Disabled Template Project", "repo_path": "/repo/disabled-template"},
    ).json()
    template = client.post(
        f"/projects/{project['id']}/task-templates",
        json={"name": "Disabled", "workflow_id": "default_builtin", "enabled": False},
    ).json()

    response = client.post(
        f"/task-templates/{template['id']}/tasks",
        json={"description": "Should not create"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Task template is disabled"
    assert TaskRepository(sqlite_path).list_tasks(limit=10) == []


def test_task_template_api_returns_accepted_when_start_fails_after_creation(sqlite_path):
    temporal = RecordingTemporalClient(exc=RuntimeError("temporal down"))
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post(
        "/projects",
        json={"name": "Retry Template Project", "repo_path": "/repo/retry-template"},
    ).json()
    template = client.post(
        f"/projects/{project['id']}/task-templates",
        json={"name": "Retry", "workflow_id": "default_builtin"},
    ).json()

    response = client.post(
        f"/task-templates/{template['id']}/tasks",
        json={"description": "Create but retry start"},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["task"]["project_id"] == project["id"]
    assert body["start"]["status"] == "START_RETRY_LATER"
    assert body["start"]["error"]
    assert len(TaskRepository(sqlite_path).list_tasks(limit=10)) == 1


def test_task_template_api_accepts_pipeline_template(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Pipeline Template Project", "repo_path": "/repo/pipeline-template"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/task-templates",
        json={
            "name": "Pipeline template",
            "pipeline": {
                "steps": [
                    {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
                    {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "default_builtin"},
                ]
            },
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["execution_mode"] == "pipeline"
    assert [step["step_key"] for step in body["pipeline_steps"]] == ["workflow_a", "workflow_b"]


def test_work_item_phase08_execution_plan_and_spec_freeze_endpoints(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="policy_based")
    project = client.post("/projects", json={"name": "Phase 08", "repo_path": "/repo/phase08"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Persist execution plan", "description": "Large database schema work"},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]

    execution_response = client.get(f"/projects/{project['id']}/work-items/{work_item['id']}/execution-plan")
    spec_response = client.get(f"/projects/{project['id']}/work-items/{work_item['id']}/spec-freezes")

    assert execution_response.status_code == 200
    execution_body = execution_response.json()
    assert execution_body["source"] in {"db", "raw_plan", "legacy"}
    assert execution_body["planId"] == plan_id
    assert execution_body["packages"]
    assert "parallelGroup" in execution_body["packages"][0]
    assert spec_response.status_code == 200
    spec_body = spec_response.json()
    assert spec_body["source"] in {"db", "none"}
    assert spec_body["planId"] == plan_id


def test_work_item_patch_queue_endpoint_returns_empty_queue(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post("/projects", json={"name": "Patch Queue", "repo_path": "/repo/patch"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Patch queue", "description": "Queue patches"},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]

    response = client.get(f"/projects/{project['id']}/work-items/{work_item['id']}/patch-queue")

    assert response.status_code == 200
    body = response.json()
    assert body["patchSets"] == []
    assert body["pending"] == []
    assert body["latestArbiterReport"] is None
    assert plan_id


def test_work_item_patch_queue_endpoint_returns_patch_sets_and_latest_report(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post("/projects", json={"name": "Patch Queue", "repo_path": "/repo/patch"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Patch queue", "description": "Queue patches"},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()
    repository = TaskRepository(sqlite_path)
    task_id = materialized["task_ids"][0]
    patch_payload = {
        "schemaVersion": 1,
        "artifactType": "PATCH_SET",
        "patchSet": {
            "id": "patch-api",
            "workItemId": work_item["id"],
            "planId": plan_id,
            "workPackageId": "pkg-api",
            "producingTaskId": task_id,
            "baseCommit": "abc123",
            "status": "pending",
            "diff": "--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1 @@\n+demo\n",
            "diffArtifactPath": None,
            "affectedPaths": ["app/api/routes.py"],
            "addedTests": ["tests/test_api_tasks.py"],
            "verificationCommands": ["python -m pytest tests/test_api_tasks.py"],
            "verificationResult": {"passed": True},
            "assumptions": [],
            "integrationNotes": "API route patch.",
            "riskLevel": "medium",
            "specFreezeId": "spec-plan-v1",
            "specVersion": 1,
            "declaredSpecDrift": False,
            "declaredSpecDriftReason": None,
        },
    }
    repository.create_artifact(task_id, "PATCH_SET", "PatchSet", patch_payload)
    old_report = repository.create_artifact(task_id, "INTEGRATION_ARBITER_REPORT", "Old", {"planId": plan_id, "old": True})
    latest_report = repository.create_artifact(task_id, "INTEGRATION_ARBITER_REPORT", "Latest", {"planId": plan_id})

    response = client.get(f"/projects/{project['id']}/work-items/{work_item['id']}/patch-queue")

    assert response.status_code == 200
    body = response.json()
    assert [artifact["type"] for artifact in body["patchSets"]] == ["PATCH_SET"]
    assert [artifact["id"] for artifact in body["pending"]] == [body["patchSets"][0]["id"]]
    assert body["latestArbiterReport"]["id"] == latest_report.id
    assert body["latestArbiterReport"]["id"] != old_report.id


def test_work_item_integration_status_reports_pending_patch_sets_without_attempts(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post("/projects", json={"name": "Integration Status", "repo_path": "/repo/integration"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Integration status", "description": "Integrate patches"},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()
    repository = TaskRepository(sqlite_path)
    repository.create_patch_set(
        {
            "id": "patch-pending-integration",
            "workItemId": work_item["id"],
            "planId": plan_id,
            "workPackageId": "pkg-integration",
            "producingTaskId": materialized["task_ids"][0],
            "baseCommit": "abc123",
            "status": "pending",
            "affectedPaths": ["app/api/routes.py"],
            "addedTests": [],
            "verificationCommands": ["pytest"],
            "verificationResult": {"passed": True},
            "assumptions": [],
            "integrationNotes": "Pending integration.",
            "riskLevel": "medium",
            "declaredSpecDrift": False,
        }
    )

    response = client.get(
        f"/projects/{project['id']}/work-items/{work_item['id']}/integration/status?plan_id={plan_id}"
    )

    assert response.status_code == 200
    body = response.json()
    assert [patch_set["id"] for patch_set in body["patchSets"]] == ["patch-pending-integration"]
    assert body["applyAttempts"] == []
    assert body["integrationRun"] is None
    assert body["deliveryAllowed"] is False
    assert body["deliveryBlocker"]["code"] == "pending_integration"
    assert body["deliveryBlocker"]["label"] == "待集成"


def test_work_item_integration_start_records_run(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post("/projects", json={"name": "Integration Start", "repo_path": "/repo/integration"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Integration start", "description": "Start integration"},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize")

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/integration/start",
        json={"planId": plan_id},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["workflowId"].startswith(f"integration-arbiter-{work_item['id']}-{plan_id}")
    assert body["status"] == "running"
    assert temporal.calls
    args, kwargs = temporal.calls[0]
    assert len(args) == 1
    assert kwargs["args"] == [
        project["id"],
        work_item["id"],
        plan_id,
        {
            "workflow_id": body["workflowId"],
            "force_new_attempt": False,
            "full_verification_commands": ["pytest"],
            "stop_on_first_repair": True,
            "max_repair_attempts": 2,
        },
    ]
    run = TaskRepository(sqlite_path).get_latest_integration_run(work_item["id"], plan_id)
    assert run is not None
    assert run.workflow_id == body["workflowId"]


def test_task_delivery_report_api_returns_latest_report(sqlite_path):
    client = build_client(sqlite_path)
    _project, task = create_project_task(client)
    repository = TaskRepository(sqlite_path)
    repository.create_artifact(task["id"], "DELIVERY_REPORT", "Old report", {"summary": "old"})
    latest = repository.create_artifact(task["id"], "DELIVERY_REPORT", "New report", {"summary": "new"})

    response = client.get(f"/tasks/{task['id']}/delivery-report")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == latest.id
    assert body["payload"]["summary"] == "new"



def test_task_detail_can_omit_delivery_report_payload(sqlite_path):
    client = build_client(sqlite_path)
    _project, task = create_project_task(client)
    repository = TaskRepository(sqlite_path)
    report = repository.create_artifact(
        task["id"],
        "DELIVERY_REPORT",
        "Large report",
        {"summary": "full", "large": ["payload"]},
    )

    detail_response = client.get(
        f"/tasks/{task['id']}?include_delivery_report_payload=false"
    )
    report_response = client.get(f"/tasks/{task['id']}/delivery-report")

    assert detail_response.status_code == 200
    detail_body = detail_response.json()
    assert detail_body["work_items"] == []
    assert detail_body["artifacts"] == [
        {
            "id": report.id,
            "type": "DELIVERY_REPORT",
            "name": "Large report",
            "payload": {},
            "workflow_run_id": None,
            "node_run_id": None,
            "idempotency_key": None,
            "created_at": report.created_at,
        }
    ]
    assert report_response.status_code == 200
    assert report_response.json()["payload"] == {"summary": "full", "large": ["payload"]}



def test_task_delivery_report_api_returns_404_when_missing(sqlite_path):
    client = build_client(sqlite_path)
    _project, task = create_project_task(client)

    response = client.get(f"/tasks/{task['id']}/delivery-report")

    assert response.status_code == 404
    assert response.json()["detail"] == "Delivery report not found"



def test_task_detail_api_includes_workflow_node_runs(sqlite_path):
    client = build_client(sqlite_path)
    _project, task = create_project_task(
        client,
        title="Node Output",
        description="Expose workflow node output",
    )
    repository = TaskRepository(sqlite_path)
    workflow_run = repository.create_workflow_run(task_id=task["id"], status="RUNNING")
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="explore",
        node_type="builtin:agent_explore",
        input={"prompt": "inspect code"},
    )
    repository.complete_workflow_node_run(
        workflow_run.id,
        "explore",
        output={"summary": "found files", "files": ["app/api/routes.py"]},
    )
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="verify",
        node_type="builtin:run_command",
    )
    repository.fail_workflow_node_run(
        workflow_run.id,
        "verify",
        error={"error_type": "RuntimeError", "error": "command failed"},
    )

    response = client.get(f"/tasks/{task['id']}")

    assert response.status_code == 200
    detail = response.json()
    assert [node_run["node_id"] for node_run in detail["workflow_node_runs"]] == [
        "explore",
        "verify",
    ]
    assert detail["workflow_node_runs"][0]["workflow_run_id"] == workflow_run.id
    assert detail["workflow_node_runs"][0]["input"] == {"prompt": "inspect code"}
    assert detail["workflow_node_runs"][0]["output"] == {
        "summary": "found files",
        "files": ["app/api/routes.py"],
    }
    assert detail["workflow_node_runs"][1]["error"] == {
        "error_type": "RuntimeError",
        "error": "command failed",
    }


def test_project_task_api_accepts_real_four_stage_pipeline_selection(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Pipeline Project", "repo_path": "/repo/pipeline"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={
            "title": "Pipeline task",
            "description": "Run one-sentence product pipeline",
            "pipeline": {
                "steps": [
                    {
                        "step_key": "requirements",
                        "step_name": "需求理解与任务拆分",
                        "workflow_id": "requirement_breakdown",
                    },
                    {
                        "step_key": "implementation_planning",
                        "step_name": "实现方案规划",
                        "workflow_id": "implementation_planning",
                    },
                    {
                        "step_key": "development",
                        "step_name": "开发实现",
                        "workflow_id": "development_implementation",
                    },
                    {
                        "step_key": "integration",
                        "step_name": "集成合并",
                        "workflow_id": "integration_merge",
                    },
                ]
            },
        },
    )

    assert response.status_code == 201
    task = response.json()
    detail_response = client.get(f"/tasks/{task['id']}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["task"]["workflow_definition_id"] is None
    assert [step["step_key"] for step in detail["pipeline_steps"]] == [
        "requirements",
        "implementation_planning",
        "development",
        "integration",
    ]
    assert [step["workflow_id"] for step in detail["pipeline_steps"]] == [
        "requirement_breakdown",
        "implementation_planning",
        "development_implementation",
        "integration_merge",
    ]
    assert all(step["workflow_version"] == "1" for step in detail["pipeline_steps"])
    assert all(step["workflow_sha256"].startswith("sha256:") for step in detail["pipeline_steps"])


def test_project_task_api_rejects_workflow_and_pipeline_selection(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Pipeline Project", "repo_path": "/repo/pipeline"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={
            "title": "Ambiguous task",
            "description": "Invalid selection",
            "workflow_id": "default_builtin",
            "pipeline": {
                "steps": [
                    {"workflow_id": "default_builtin"},
                    {"workflow_id": "default_builtin"},
                    {"workflow_id": "default_builtin"},
                ]
            },
        },
    )

    assert response.status_code == 422


def test_project_backlog_api_create_list_and_get(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post("/projects", json={"name": "Backlog", "repo_path": "/repo/backlog"}).json()

    create_response = client.post(
        f"/projects/{project['id']}/backlog-items",
        json={
            "title": "Fix lint",
            "description": "Run lint and fix issues",
            "source_type": "manual",
            "source_id": "lint",
            "idempotency_key": "manual:lint",
            "priority": 5,
        },
    )
    duplicate_response = client.post(
        f"/projects/{project['id']}/backlog-items",
        json={
            "title": "Fix lint duplicate",
            "description": "Duplicate",
            "source_type": "manual",
            "source_id": "lint",
            "idempotency_key": "manual:lint",
        },
    )

    assert create_response.status_code == 201
    item = create_response.json()
    assert duplicate_response.status_code == 201
    assert duplicate_response.json()["id"] == item["id"]
    list_response = client.get(f"/projects/{project['id']}/backlog-items")
    assert list_response.status_code == 200
    assert [listed["id"] for listed in list_response.json()] == [item["id"]]
    get_response = client.get(f"/backlog-items/{item['id']}")
    assert get_response.status_code == 200
    assert get_response.json()["title"] == "Fix lint"


def test_project_agent_api_create_update_start_wake_list(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post("/projects", json={"name": "Agent", "repo_path": "/repo/agent"}).json()

    create_response = client.post(f"/projects/{project['id']}/agent", json={})
    duplicate_response = client.post(
        f"/projects/{project['id']}/agent",
        json={"mode": "AUTONOMOUS", "enabled": False, "max_concurrent_tasks": 5},
    )
    get_response = client.get(f"/projects/{project['id']}/agent")
    patch_response = client.patch(
        f"/projects/{project['id']}/agent",
        json={"enabled": False, "max_concurrent_tasks": 2, "settings": {"scan_todos": False, "wakeup_seconds": 1}},
    )
    start_response = client.post(f"/projects/{project['id']}/agent/start")
    wake_response = client.post(
        f"/projects/{project['id']}/agent/wake",
        json={"trigger": {"type": "manual", "source": "test"}},
    )
    runs_response = client.get(f"/projects/{project['id']}/agent/runs")
    state_response = client.get(f"/projects/{project['id']}/agent/state")

    assert create_response.status_code == 201
    agent = create_response.json()
    assert agent["mode"] == "ASSISTED"
    assert duplicate_response.status_code == 201
    assert duplicate_response.json()["id"] == agent["id"]
    assert duplicate_response.json()["mode"] == "ASSISTED"
    assert get_response.status_code == 200
    assert patch_response.status_code == 200
    assert patch_response.json()["enabled"] is False
    assert patch_response.json()["max_concurrent_tasks"] == 2
    assert patch_response.json()["settings"] == {"scan_todos": False, "wakeup_seconds": 60}
    assert start_response.status_code == 200
    assert start_response.json()["workflow_id"] == f"project-agent-{agent['id']}"
    assert temporal.calls[0][0][0] == ProjectAgentWorkflow.run
    assert wake_response.status_code == 200
    workflow_id = f"project-agent-{agent['id']}"
    assert temporal.handles[workflow_id].signals[0][0] == ProjectAgentWorkflow.wake
    assert temporal.handles[workflow_id].signals[0][1] == {
        "type": "config",
        "source": "project_agent_update",
        "changed": ["enabled", "max_concurrent_tasks", "settings"],
    }
    assert temporal.handles[workflow_id].signals[1][0] == ProjectAgentWorkflow.wake
    assert temporal.handles[workflow_id].signals[1][1] == {"type": "manual", "source": "test"}
    assert runs_response.status_code == 200
    assert state_response.status_code == 200


def test_project_agent_api_missing_agent_returns_404(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post("/projects", json={"name": "Agent", "repo_path": "/repo/agent"}).json()

    get_response = client.get(f"/projects/{project['id']}/agent")
    wake_response = client.post(f"/projects/{project['id']}/agent/wake", json={})

    assert get_response.status_code == 404
    assert wake_response.status_code == 404


def test_backlog_item_create_wakes_project_agent(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    project = client.post("/projects", json={"name": "Backlog wake", "repo_path": "/repo/backlog"}).json()
    agent = repository.create_project_agent(project_id=project["id"])

    response = client.post(
        f"/projects/{project['id']}/backlog-items",
        json={"title": "Run task", "description": "Execute finite workflow", "source_type": "manual"},
    )

    assert response.status_code == 201
    workflow_id = f"project-agent-{agent.id}"
    assert temporal.handles[workflow_id].signals[0][0] == ProjectAgentWorkflow.wake
    assert temporal.handles[workflow_id].signals[0][1] == {
        "type": "backlog_created",
        "backlog_item_id": response.json()["id"],
        "source_type": "manual",
        "source_id": response.json()["source_id"],
    }


def test_approval_request_api_lists_gets_approves_and_wakes_agent(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    project = client.post("/projects", json={"name": "Approval", "repo_path": "/repo/approval"}).json()
    agent = repository.create_project_agent(project_id=project["id"])
    item = repository.create_backlog_item(
        project_id=project["id"],
        title="High risk",
        description="Needs approval",
        source_type="manual",
        source_id="approval-1",
        risk_level="HIGH",
    )
    approval = repository.create_approval_request(
        project_id=project["id"],
        project_agent_id=agent.id,
        backlog_item_id=item.id,
        risk_level="HIGH",
        risk_reason="Needs review",
    )

    list_response = client.get(f"/projects/{project['id']}/approval-requests")
    get_response = client.get(f"/approval-requests/{approval.id}")
    approve_response = client.post(
        f"/approval-requests/{approval.id}/approve",
        json={"decided_by": "operator@example.com", "reason": "Safe enough"},
    )

    assert list_response.status_code == 200
    assert [request["id"] for request in list_response.json()] == [approval.id]
    assert get_response.status_code == 200
    assert get_response.json()["risk_reason"] == "Needs review"
    assert approve_response.status_code == 200
    body = approve_response.json()
    assert body["approval_request"]["status"] == "APPROVED"
    assert body["approval_request"]["approved_by"] == "operator@example.com"
    assert body["wake_status"] == "SIGNALED"
    workflow_id = f"project-agent-{agent.id}"
    assert temporal.handles[workflow_id].signals[0][0] == ProjectAgentWorkflow.wake
    assert temporal.handles[workflow_id].signals[0][1] == {
        "type": "approval_decision",
        "approval_request_id": approval.id,
        "decision": "APPROVED",
    }
    assert repository.get_backlog_item(item.id).status == "PENDING"
    conflict_response = client.post(
        f"/approval-requests/{approval.id}/approve",
        json={"decided_by": "operator@example.com", "reason": "Already approved"},
    )
    assert conflict_response.status_code == 409
    assert len(temporal.handles[workflow_id].signals) == 1


def test_project_human_participation_api_lists_task_human_gates(sqlite_path):
    client = build_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    project, task = create_project_task(client, title="Human Participation", description="Review gate")
    human_gate = repository.create_approval_request(
        project_id=project["id"],
        risk_level="medium",
        risk_reason="Confirm requirements",
        task_id=task["id"],
        workflow_id=f"task-{task['id']}",
        workflow_run_id="workflow-run-1",
        metadata={"kind": "HUMAN_GATE", "gate_type": "requirement_confirmation"},
    )
    repository.create_approval_request(
        project_id=project["id"],
        risk_level="HIGH",
        risk_reason="Project agent approval",
    )

    response = client.get(f"/projects/{project['id']}/human-participation")

    assert response.status_code == 200
    body = response.json()
    assert body["counts"][APPROVAL_STATUS_PENDING] == 1
    assert body["counts"]["TOTAL"] == 1
    assert [item["human_gate"]["id"] for item in body["items"]] == [human_gate.id]
    assert body["items"][0]["task"]["id"] == task["id"]
    assert body["items"][0]["task"]["title"] == "Human Participation"



def test_project_human_participation_api_filters_pending_and_handled(sqlite_path):
    client = build_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    project, pending_task = create_project_task(client, title="Pending Gate", description="Review pending")
    _project, approved_task = create_project_task(client, title="Approved Gate", description="Review approved")
    _project, rejected_task = create_project_task(client, title="Rejected Gate", description="Review rejected")
    pending = repository.create_approval_request(
        project_id=project["id"],
        risk_level="medium",
        risk_reason="Pending review",
        task_id=pending_task["id"],
        metadata={"kind": "HUMAN_GATE", "gate_type": "pending"},
    )
    approved = repository.create_approval_request(
        project_id=project["id"],
        risk_level="medium",
        risk_reason="Approved review",
        task_id=approved_task["id"],
        metadata={"kind": "HUMAN_GATE", "gate_type": "approved"},
    )
    rejected = repository.create_approval_request(
        project_id=project["id"],
        risk_level="medium",
        risk_reason="Rejected review",
        task_id=rejected_task["id"],
        metadata={"kind": "HUMAN_GATE", "gate_type": "rejected"},
    )
    repository.auto_approve_human_gate_approval_request(
        approved.id,
        approved_by="human_gate_policy",
        reason="Skipped by policy.",
        metadata={"auto_decided": True, "policy_mode": "always_skip"},
    )
    repository.reject_approval_request(rejected.id, rejected_by="ui")

    pending_response = client.get(
        f"/projects/{project['id']}/human-participation?status={APPROVAL_STATUS_PENDING}"
    )
    handled_response = client.get(f"/projects/{project['id']}/human-participation?status=HANDLED")

    assert pending_response.status_code == 200
    assert [item["human_gate"]["id"] for item in pending_response.json()["items"]] == [pending.id]
    assert handled_response.status_code == 200
    handled_items = handled_response.json()["items"]
    handled_statuses = {item["human_gate"]["status"] for item in handled_items}
    assert handled_statuses == {APPROVAL_STATUS_APPROVED, APPROVAL_STATUS_REJECTED}
    assert APPROVAL_STATUS_PENDING not in handled_statuses
    auto_approved = next(item for item in handled_items if item["human_gate"]["id"] == approved.id)
    assert auto_approved["human_gate"]["metadata"]["auto_decided"] is True



def test_project_human_participation_api_rejects_missing_project(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/projects/missing/human-participation")

    assert response.status_code == 404



def test_human_gate_api_lists_requests_changes_and_signals_task_workflow(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    project, task = create_project_task(client, title="Human Gate", description="Confirm requirements")
    approval = repository.create_approval_request(
        project_id=project["id"],
        risk_level="medium",
        risk_reason="Confirm requirements",
        task_id=task["id"],
        workflow_id=f"task-{task['id']}",
        workflow_run_id="workflow-run-1",
        metadata={
            "kind": "HUMAN_GATE",
            "gate_type": "design_review",
            "allowed_actions": ["approve", "request_changes", "reject"],
            "display_artifacts": [
                {"node": "plan_implementation", "artifact_type": "IMPLEMENTATION_PLAN"}
            ],
        },
    )

    list_response = client.get(f"/tasks/{task['id']}/human-gates")
    response = client.post(
        f"/approval-requests/{approval.id}/request-changes",
        json={"decided_by": "operator@example.com", "reason": "Please clarify scope"},
    )

    assert list_response.status_code == 200
    assert [gate["id"] for gate in list_response.json()] == [approval.id]
    assert response.status_code == 200
    body = response.json()
    assert body["approval_request"]["status"] == APPROVAL_STATUS_CHANGES_REQUESTED
    assert body["wake_status"] == "SIGNALED"
    workflow_id = f"task-{task['id']}"
    assert temporal.handles[workflow_id].signals[0][0] == TaskWorkflow.submit_human_gate_decision
    assert temporal.handles[workflow_id].signals[0][1]["approval_request_id"] == approval.id
    assert temporal.handles[workflow_id].signals[0][1]["action"] == APPROVAL_STATUS_CHANGES_REQUESTED



def test_human_gate_alias_approves_diff_review_and_signals_task_workflow(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    project, task = create_project_task(client, title="Diff Review", description="Confirm diff")
    approval = repository.create_approval_request(
        project_id=project["id"],
        risk_level="high",
        risk_reason="Review diff",
        task_id=task["id"],
        workflow_id=f"task-{task['id']}",
        workflow_run_id="workflow-run-1",
        metadata={
            "kind": "HUMAN_GATE",
            "gate_type": "diff_review",
            "allowed_actions": ["approve", "request_changes", "reject"],
            "display_artifacts": [
                {"node": "build_diff_review_package", "artifact_type": "DIFF_REVIEW_PACKAGE"}
            ],
        },
    )

    response = client.post(
        f"/human-gates/{approval.id}/approve",
        json={"decided_by": "operator@example.com", "reason": "Diff looks good"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["approval_request"]["status"] == "APPROVED"
    assert body["wake_status"] == "SIGNALED"
    workflow_id = f"task-{task['id']}"
    assert temporal.handles[workflow_id].signals[0][0] == TaskWorkflow.submit_human_gate_decision
    assert temporal.handles[workflow_id].signals[0][1]["approval_request_id"] == approval.id
    assert temporal.handles[workflow_id].signals[0][1]["action"] == "APPROVED"



def test_human_gate_alias_rejects_non_human_gate(sqlite_path):
    client = build_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    project = client.post("/projects", json={"name": "Approval", "repo_path": "/repo/approval"}).json()
    approval = repository.create_approval_request(
        project_id=project["id"],
        risk_level="HIGH",
        risk_reason="Project agent approval",
    )

    response = client.post(
        f"/human-gates/{approval.id}/approve",
        json={"decided_by": "operator@example.com"},
    )

    assert response.status_code == 404



def test_approval_request_api_rejects_and_wakes_agent(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    project = client.post("/projects", json={"name": "Approval", "repo_path": "/repo/approval"}).json()
    agent = repository.create_project_agent(project_id=project["id"])
    item = repository.create_backlog_item(
        project_id=project["id"],
        title="High risk",
        description="Needs approval",
        source_type="manual",
        source_id="approval-reject-1",
        risk_level="HIGH",
    )
    approval = repository.create_approval_request(
        project_id=project["id"],
        project_agent_id=agent.id,
        backlog_item_id=item.id,
        risk_level="HIGH",
        risk_reason="Needs review",
    )

    response = client.post(
        f"/approval-requests/{approval.id}/reject",
        json={"decided_by": "operator@example.com", "reason": "Too risky"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["approval_request"]["status"] == "REJECTED"
    assert body["wake_status"] == "SIGNALED"
    assert repository.get_backlog_item(item.id).status == "CANCELLED"


def test_project_agent_observability_api_reports_seeded_metrics(sqlite_path):
    settings = Settings(sqlite_path=sqlite_path)
    client = build_client(sqlite_path, settings_override=lambda: settings)
    repository = TaskRepository(sqlite_path)
    project = client.post("/projects", json={"name": "Observe", "repo_path": "/repo/observe"}).json()
    agent = repository.create_project_agent(
        project_id=project["id"],
        next_wakeup_at="2026-07-13T09:00:00+08:00",
    )
    repository.update_project_agent(agent.id, state="RUNNING")
    active_item = repository.create_backlog_item(
        project_id=project["id"],
        title="Active",
        description="Active child",
        source_type="manual",
        source_id="active-1",
    )
    task = repository.create_task("Active", "Active child", project_id=project["id"])
    repository.mark_backlog_item_queued(active_item.id, task_id=task.id, workflow_id=f"task-{task.id}")
    pending_item = repository.create_backlog_item(
        project_id=project["id"],
        title="Pending approval",
        description="Needs approval",
        source_type="manual",
        source_id="approval-observe-1",
        risk_level="HIGH",
    )
    repository.create_approval_request(
        project_id=project["id"],
        project_agent_id=agent.id,
        backlog_item_id=pending_item.id,
        risk_level="HIGH",
        risk_reason="Needs review",
    )
    failed_item = repository.create_backlog_item(
        project_id=project["id"],
        title="Failed",
        description="Failed work",
        source_type="manual",
        source_id="failed-1",
    )
    repository.mark_backlog_item_status(failed_item.id, status="DEAD_LETTER", reason="Repeated failure")
    repository.record_budget_usage(
        project_id=project["id"],
        usage_date="2026-07-12",
        backend="anthropic",
        model="claude-opus-4-8",
        input_tokens=10,
        output_tokens=5,
        cache_creation_tokens=2,
        cache_read_tokens=3,
        cost=0.001,
        runtime_seconds=1.5,
        task_count=1,
    )
    repository.record_runtime_component_heartbeat(
        settings.worker_runtime_component_name,
        detail={"task_queue": settings.temporal_task_queue},
    )

    project_response = client.get(f"/projects/{project['id']}/project-agent-observability")
    global_response = client.get("/project-agents/observability")

    assert project_response.status_code == 200
    body = project_response.json()
    assert body["project_id"] == project["id"]
    assert body["active_project_agents"] == 1
    assert body["active_child_workflows"] == 1
    assert body["backlog_counts"]["QUEUED"] == 1
    assert body["backlog_counts"]["WAITING_FOR_APPROVAL"] == 1
    assert body["active_backlog_breakdown"] == {"QUEUED": 1}
    assert body["concurrency"]["active_child_workflows"] == 1
    assert body["concurrency"]["available_capacity"] == 0
    assert body["approval_wait"]["pending_count"] == 1
    assert body["approval_wait"]["expired_count"] == 0
    assert body["budget_usage"]["total_tokens"] == 15
    assert body["budget_usage"]["cache_creation_tokens"] == 2
    assert body["budget_usage"]["cache_read_tokens"] == 3
    assert body["dead_letter_count"] == 1
    assert body["top_failure_reasons"][0]["reason"] == "Repeated failure"
    assert body["worker"]["status"] == "ok"
    assert global_response.status_code == 200
    assert global_response.json()["active_project_agents"] == 1


def test_backlog_scheduler_creates_task_starts_workflow_and_does_not_repeat(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post("/projects", json={"name": "Backlog", "repo_path": "/repo/backlog"}).json()
    item = client.post(
        f"/projects/{project['id']}/backlog-items",
        json={"title": "Run task", "description": "Execute finite workflow"},
    ).json()

    first_response = client.post(f"/projects/{project['id']}/scheduler/run", json={"limit": 1})
    second_response = client.post(f"/projects/{project['id']}/scheduler/run", json={"limit": 1})

    assert first_response.status_code == 200
    first = first_response.json()
    assert first["claimed"] == 1
    assert first["started"] == 1
    assert first["items"][0]["id"] == item["id"]
    assert first["items"][0]["task_id"]
    assert first["items"][0]["workflow_id"] == f"task-{first['items'][0]['task_id']}"
    assert len(temporal.calls) == 1
    assert temporal.calls[0][0][0] == TaskWorkflow.run

    assert second_response.status_code == 200
    assert second_response.json()["claimed"] == 0
    assert second_response.json()["started"] == 0
    assert len(temporal.calls) == 1


def test_backlog_scheduler_no_backlog_does_not_call_temporal(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post("/projects", json={"name": "Backlog", "repo_path": "/repo/backlog"}).json()

    response = client.post(f"/projects/{project['id']}/scheduler/run", json={"limit": 1})

    assert response.status_code == 200
    assert response.json()["claimed"] == 0
    assert response.json()["started"] == 0
    assert temporal.calls == []


def test_automation_rule_create_exposes_mode_and_decisions_endpoint(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    project = client.post("/projects", json={"name": "Backlog", "repo_path": "/repo/backlog"}).json()
    agent = repository.create_project_agent(project_id=project["id"])

    response = client.post(
        f"/projects/{project['id']}/automation-rules",
        json={
            "name": "Shadow docs",
            "source_type": "todo-scan",
            "mode": "shadow-auto-run",
            "payload": {"files": ["docs/readme.md"], "diff_lines": 5},
            "policy": {"daily_auto_candidate_cap": 1},
        },
    )
    rule = response.json()
    workflow_id = f"project-agent-{agent.id}"
    assert temporal.handles[workflow_id].signals[0][0] == ProjectAgentWorkflow.wake
    assert temporal.handles[workflow_id].signals[0][1] == {
        "type": "automation_rule_changed",
        "action": "created",
        "rule_id": rule["id"],
    }
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    item = repository.create_backlog_item(
        project_id=project["id"],
        title="Docs",
        description="Docs",
        source_type="todo-scan",
        source_id="docs/readme.md:1:abc",
        rule_id=rule["id"],
    )
    repository.record_automation_decision(
        project_id=project["id"],
        project_agent_id=agent.id,
        project_agent_run_id=run.id,
        rule_id=rule["id"],
        backlog_item_id=item.id,
        candidate_id=item.source_id,
        mode="shadow-auto-run",
        decision="would_run",
        would_run=True,
        risk_level="LOW",
        idempotency_key="api:decision",
    )

    decisions = client.get(f"/projects/{project['id']}/automation-decisions?would_run=true")
    auto_pr = client.post(
        f"/projects/{project['id']}/automation-rules",
        json={"name": "Autonomous PR", "source_type": "todo-scan", "mode": "auto-run-to-pr"},
    )

    assert response.status_code == 201
    assert rule["mode"] == "shadow-auto-run"
    assert rule["policy"] == {"daily_auto_candidate_cap": 1}
    assert decisions.status_code == 200
    assert decisions.json()[0]["decision"] == "would_run"
    assert decisions.json()[0]["rule_id"] == rule["id"]
    assert decisions.json()[0]["execution_status"] is None
    assert auto_pr.status_code == 201
    assert auto_pr.json()["mode"] == "auto-run-to-pr"


def test_automation_rule_fire_is_idempotent_per_window(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post("/projects", json={"name": "Backlog", "repo_path": "/repo/backlog"}).json()
    rule = client.post(
        f"/projects/{project['id']}/automation-rules",
        json={
            "name": "Health scan",
            "source_type": "code-health",
            "payload": {"title": "Scan", "description": "Run scan", "source_id": "health"},
            "default_priority": 3,
        },
    ).json()

    first = client.post(
        f"/projects/{project['id']}/automation-rules/{rule['id']}/fire",
        json={"window_start": "2026-07-11T10:00:00+08:00"},
    )
    second = client.post(
        f"/projects/{project['id']}/automation-rules/{rule['id']}/fire",
        json={"window_start": "2026-07-11T10:00:00+08:00"},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["backlog_item"]["id"] == first.json()["backlog_item"]["id"]
    list_response = client.get(f"/projects/{project['id']}/backlog-items")
    assert len(list_response.json()) == 1


def test_automation_rule_fire_wakes_project_agent(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    project = client.post("/projects", json={"name": "Fire wake", "repo_path": "/repo/fire"}).json()
    agent = repository.create_project_agent(project_id=project["id"])
    rule = client.post(
        f"/projects/{project['id']}/automation-rules",
        json={
            "name": "Health scan",
            "source_type": "code-health",
            "payload": {"title": "Scan", "description": "Run scan", "source_id": "health"},
        },
    ).json()
    workflow_id = f"project-agent-{agent.id}"
    temporal.handles[workflow_id].signals.clear()

    response = client.post(
        f"/projects/{project['id']}/automation-rules/{rule['id']}/fire",
        json={"window_start": "2026-07-11T10:00:00+08:00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert temporal.handles[workflow_id].signals[0][0] == ProjectAgentWorkflow.wake
    assert temporal.handles[workflow_id].signals[0][1] == {
        "type": "automation_rule_fired",
        "rule_id": rule["id"],
        "backlog_item_id": body["backlog_item"]["id"],
        "scheduler_firing_id": body["id"],
    }


def test_automation_rule_fire_scheduler_run_links_firing_and_does_not_duplicate(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    project = client.post("/projects", json={"name": "Backlog", "repo_path": "/repo/backlog"}).json()
    rule = client.post(
        f"/projects/{project['id']}/automation-rules",
        json={
            "name": "Health scan",
            "source_type": "code-health",
            "payload": {"title": "Scan", "description": "Run scan", "source_id": "health"},
            "default_priority": 3,
        },
    ).json()

    first_fire = client.post(
        f"/projects/{project['id']}/automation-rules/{rule['id']}/fire",
        json={"window_start": "2026-07-11T10:00:00+08:00"},
    )
    second_fire = client.post(
        f"/projects/{project['id']}/automation-rules/{rule['id']}/fire",
        json={"window_start": "2026-07-11T10:00:00+08:00"},
    )
    first_scheduler = client.post(f"/projects/{project['id']}/scheduler/run", json={"limit": 1})
    second_scheduler = client.post(f"/projects/{project['id']}/scheduler/run", json={"limit": 1})

    assert first_fire.status_code == 200
    assert second_fire.status_code == 200
    assert second_fire.json()["id"] == first_fire.json()["id"]
    assert second_fire.json()["backlog_item"]["id"] == first_fire.json()["backlog_item"]["id"]
    assert first_scheduler.status_code == 200
    assert first_scheduler.json()["claimed"] == 1
    assert first_scheduler.json()["started"] == 1
    assert second_scheduler.status_code == 200
    assert second_scheduler.json()["claimed"] == 0
    assert second_scheduler.json()["started"] == 0
    assert len(temporal.calls) == 1

    scheduled_item = first_scheduler.json()["items"][0]
    firing = TaskRepository(sqlite_path).get_scheduler_firing(first_fire.json()["id"])
    assert firing is not None
    assert firing.backlog_item_id == scheduled_item["id"]
    assert firing.task_id == scheduled_item["task_id"]
    assert firing.workflow_id == scheduled_item["workflow_id"]
    assert firing.workflow_run_id == scheduled_item["workflow_run_id"]


def test_task_start_temporal_failure_records_local_failed_intent(sqlite_path):
    temporal = RecordingTemporalClient(exc=RuntimeError("Temporal down"))
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    _project, task = create_project_task(client)

    response = client.post(f"/tasks/{task['id']}/start")

    assert response.status_code == 503
    detail = client.get(f"/tasks/{task['id']}").json()
    assert detail["task"]["status"] == TASK_STATUS_RETRY_LATER
    assert detail["task"]["workflow_id"] == f"task-{task['id']}"
    assert detail["workflow_runs"][0]["status"] == WORKFLOW_RUN_RETRY_LATER
    assert [event["type"] for event in detail["events"]][-2:] == [
        "WORKFLOW_START_REQUESTED",
        "WORKFLOW_START_FAILED",
    ]


def test_diagnostics_logs_list_and_read_tail(sqlite_path, tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "api.log").write_bytes(b"alpha\nbeta\ngamma\n")
    (log_dir / "temporal-worker.log.1").write_bytes(b"rotated\n")
    (log_dir / "notes.txt").write_bytes(b"ignore\n")
    settings = Settings(sqlite_path=sqlite_path, diagnostics_log_dir=str(log_dir))
    client = build_client(sqlite_path, settings_override=lambda: settings)

    response = client.get("/diagnostics/logs")

    assert response.status_code == 200
    names = [item["name"] for item in response.json()]
    assert names == ["api.log", "temporal-worker.log.1"]

    read_response = client.get("/diagnostics/logs/api.log", params={"tail_chars": 6})

    assert read_response.status_code == 200
    body = read_response.json()
    assert body["name"] == "api.log"
    assert body["content"] == "gamma\n"
    assert body["tail_chars"] == 6
    assert body["truncated"] is True


def test_diagnostics_logs_rejects_unsafe_names(sqlite_path, tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "api.log").write_text("ok\n", encoding="utf-8")
    settings = Settings(sqlite_path=sqlite_path, diagnostics_log_dir=str(log_dir))
    client = build_client(sqlite_path, settings_override=lambda: settings)

    for name in ("..%2Fsecret.log", "foo%2Fbar.log", "foo%5Cbar.log", "secret.txt"):
        response = client.get(f"/diagnostics/logs/{name}")
        assert response.status_code == 404


def test_diagnostics_logs_disabled_returns_no_logs(sqlite_path, tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "api.log").write_text("ok\n", encoding="utf-8")
    settings = Settings(
        sqlite_path=sqlite_path,
        diagnostics_enabled=False,
        diagnostics_log_dir=str(log_dir),
    )
    client = build_client(sqlite_path, settings_override=lambda: settings)

    assert client.get("/diagnostics/logs").json() == []
    assert client.get("/diagnostics/logs/api.log").status_code == 404


def test_diagnostics_logs_rejects_symlinks(sqlite_path, tmp_path):
    if not hasattr(os, "symlink"):
        pytest.skip("symlinks are not supported on this platform")
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    target = tmp_path / "secret.log"
    target.write_text("secret\n", encoding="utf-8")
    try:
        os.symlink(target, log_dir / "api.log")
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not permitted")
    settings = Settings(sqlite_path=sqlite_path, diagnostics_log_dir=str(log_dir))
    client = build_client(sqlite_path, settings_override=lambda: settings)

    assert client.get("/diagnostics/logs").json() == []
    assert client.get("/diagnostics/logs/api.log").status_code == 404


def test_live_reports_process_alive(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/live")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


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


def test_task_detail_includes_resource_lock_blocking_context(sqlite_path):
    client = build_client(sqlite_path)
    project, task = create_project_task(client, title="Blocked lock", description="Wait for dependency lock")
    repository = TaskRepository(sqlite_path)
    repository.update_task_status(task["id"], TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK)
    lock = repository.acquire_resource_lock(
        project_id=project["id"],
        resource_key=f"capability:{project['id']}:dependencies",
        holder_type="task_workflow",
        holder_id="workflow-blocker",
        task_id=task["id"],
        workflow_run_id=None,
        metadata={"reason": "dependency install"},
    )
    repository.append_event(
        task["id"],
        "TASK_BLOCKED_BY_RESOURCE_LOCK",
        "Blocked by resource lock",
        {
            "resource_key": lock.resource_key,
            "blocking_task_id": "blocking-task-1",
            "conflict_reason": "exact_key_exclusive_conflict",
            "expires_at": lock.expires_at,
        },
    )

    response = client.get(f"/tasks/{task['id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["task"]["status"] == TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK
    assert body["activeLocks"][0]["resource_key"] == lock.resource_key
    assert body["resourceLockBlocking"]["resource_key"] == lock.resource_key
    assert body["resourceLockBlocking"]["blocking_task_id"] == "blocking-task-1"

    blockers_response = client.get(f"/tasks/{task['id']}/blockers")

    assert blockers_response.status_code == 200
    blockers = blockers_response.json()
    resource_blocker = next(blocker for blocker in blockers if blocker["kind"] == "resource_lock")
    assert resource_blocker["resource_key"] == lock.resource_key
    assert resource_blocker["blocking_resource_key"] == lock.resource_key
    assert resource_blocker["blocking_task_id"] == "blocking-task-1"
    assert resource_blocker["blocking_holder_id"] == "workflow-blocker"
    assert resource_blocker["blocking_mode"] == "exclusive"
    assert resource_blocker["blocking_lock_heartbeat_at"] == lock.heartbeat_at
    assert resource_blocker["blocking_lock_expires_at"] == lock.expires_at
    assert resource_blocker["next_action"] == "wait_for_lock_release"


def test_resource_lock_control_plane_endpoints(sqlite_path):
    client = build_client(sqlite_path)
    project, task = create_project_task(client, title="Lock API", description="Expose locks")
    repository = TaskRepository(sqlite_path)
    active_lock = repository.acquire_resource_lock(
        project_id=project["id"],
        resource_key=f"capability:{project['id']}:dependencies",
        holder_type="task_workflow",
        holder_id=task["id"],
        task_id=task["id"],
        ttl_seconds=3600,
    )
    released_lock = repository.acquire_resource_lock(
        project_id=project["id"],
        resource_key=f"path:{project['id']}:docs/**",
        holder_type="integration",
        holder_id="integration-run",
        task_id=None,
    )
    repository.release_resource_locks_for_holder(holder_type="integration", holder_id="integration-run")

    active_response = client.get(f"/projects/{project['id']}/resource-locks/active")
    global_response = client.get("/resource-locks/active", params={"taskId": task["id"]})
    released_response = client.get(
        f"/projects/{project['id']}/resource-locks",
        params={"status": "RELEASED"},
    )
    timeline_response = client.get(f"/projects/{project['id']}/resource-locks/timeline")

    assert active_response.status_code == 200
    assert active_response.json()[0]["resource_key"] == active_lock.resource_key
    assert active_response.json()[0]["holder_id"] == task["id"]
    assert active_response.json()[0]["heartbeat_at"] == active_lock.heartbeat_at
    assert active_response.json()[0]["expires_at"] == active_lock.expires_at
    assert global_response.status_code == 200
    assert [lock["id"] for lock in global_response.json()] == [active_lock.id]
    assert released_response.status_code == 200
    assert [lock["id"] for lock in released_response.json()] == [released_lock.id]
    assert timeline_response.status_code == 200
    assert {lock["id"] for lock in timeline_response.json()} >= {active_lock.id, released_lock.id}


def test_stale_resource_lock_endpoint_is_read_only(sqlite_path):
    client = build_client(sqlite_path)
    project, task = create_project_task(client, title="Stale Lock", description="Expired active lock")
    repository = TaskRepository(sqlite_path)
    stale_lock = repository.acquire_resource_lock(
        project_id=project["id"],
        resource_key=f"capability:{project['id']}:stale",
        holder_type="task_workflow",
        holder_id=task["id"],
        task_id=task["id"],
        ttl_seconds=1,
    )
    fresh_task = repository.create_task("Fresh", "Fresh lock", project_id=project["id"])
    fresh_lock = repository.acquire_resource_lock(
        project_id=project["id"],
        resource_key=f"capability:{project['id']}:fresh",
        holder_type="task_workflow",
        holder_id=fresh_task.id,
        task_id=fresh_task.id,
        ttl_seconds=3600,
    )
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE resource_locks SET expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", stale_lock.id),
        )
        connection.execute(
            "UPDATE resource_locks SET expires_at = ? WHERE id = ?",
            ("2999-01-01T00:00:00+00:00", fresh_lock.id),
        )

    response = client.get(f"/projects/{project['id']}/resource-locks/stale")

    assert response.status_code == 200
    assert [lock["id"] for lock in response.json()] == [stale_lock.id]
    with open_connection(sqlite_path) as connection:
        row = connection.execute(
            "SELECT status, released_at FROM resource_locks WHERE id = ?",
            (stale_lock.id,),
        ).fetchone()
    assert row["status"] == "ACTIVE"
    assert row["released_at"] is None


def test_ui_prototype_renders(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/ui")
    styles_response = client.get("/static/ui/styles.css")
    script_response = client.get("/static/ui/app.js")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert styles_response.status_code == 200
    assert script_response.status_code == 200
    ui_source = response.text + styles_response.text + script_response.text
    assert "/static/ui/styles.css" in ui_source
    assert "/static/ui/app.js" in ui_source
    assert "Task Manager" in ui_source
    assert "task-form" in ui_source
    assert "task-create-dialog" in ui_source
    assert "open-task-create-dialog" in ui_source
    assert "openTaskCreateDialog" in ui_source
    assert "closeTaskCreateDialog" in ui_source
    assert "task-template-quick-dialog" in ui_source
    assert "task-template-quick-form" in ui_source
    assert "task-template-quick-select" in ui_source
    assert "task-template-quick-description" in ui_source
    assert "open-task-template-quick-dialog" in ui_source
    assert "close-task-template-quick-dialog" in ui_source
    assert "cancel-task-template-quick-dialog" in ui_source
    assert "openTaskTemplateQuickDialog" in ui_source
    assert "closeTaskTemplateQuickDialog" in ui_source
    assert "createTaskFromTemplate" in ui_source
    assert "showModal" in ui_source
    assert "task-board" in ui_source
    assert "selectedTaskIds" in ui_source
    assert "data-task-select" in ui_source
    assert "data-task-select-id" in ui_source
    assert "<article class=\"task-card" in ui_source
    assert "role=\"button\" tabindex=\"0\"" in ui_source
    assert "item.addEventListener('keydown'" in ui_source
    assert "<button type=\"button\" class=\"task-card" not in ui_source
    assert "batch-start-selected-tasks" in ui_source
    assert "batch-start-selected-tasks-as-dag" in ui_source
    assert "batch-delete-selected-tasks" in ui_source
    assert "select-visible-created-tasks" in ui_source
    assert "select-current-work-item-dag-tasks" in ui_source
    assert "clear-selected-tasks" in ui_source
    assert "startSelectedTasks" in ui_source
    assert "startSelectedTasksAsDagExecutionRun" in ui_source
    assert "selectCurrentWorkItemDagTasks" in ui_source
    assert "selectedDagExecutionContext" in ui_source
    assert "taskPlanId" in ui_source
    assert "/execution-runs" in ui_source
    assert "/execution/detail" in ui_source
    assert "Plan generation status / 生成状态" in ui_source
    assert "workItemPlanGenerationStatus" in ui_source
    assert "workItemPlanActionEligibility" in ui_source
    assert "work-item-plan-degraded-warning" in ui_source
    assert "plan_degraded" in ui_source
    assert "当前内容是降级 fallback，不具备执行资格" in ui_source
    assert "executionRunMarker" in ui_source
    assert "if (executionRunMarker)" in ui_source
    assert "/execution/continue" in ui_source
    assert "Execution Run 控制面" in ui_source
    assert "Next action" in ui_source
    assert "nextActionTargetType" in ui_source
    assert "nextActionTargetIds" in ui_source
    assert "nextActionRequiresHumanApproval" in ui_source
    assert "data-work-item-execution-continue" in ui_source
    assert "data-work-item-execution-retry" in ui_source
    assert "data-work-item-execution-cancel" in ui_source
    assert "startMode: 'enqueue'" in ui_source
    assert "按 DAG 启动所选" in ui_source
    assert "deleteSelectedTasks" in ui_source
    assert "batchStartedTaskIds" in ui_source
    assert "batchFailurePreview" in ui_source
    assert "batchHasDependencyFailures" in ui_source
    assert "batchDeletedTaskIds" in ui_source
    assert "batchDeleteFailurePreview" in ui_source
    assert "data-task-delete" in ui_source
    assert "data-task-delete-id" in ui_source
    assert "selectedWorkItemIds" in ui_source
    assert "isWorkItemDeletable" in ui_source
    assert "deleteWorkItemById" in ui_source
    assert "deleteSelectedWorkItems" in ui_source
    assert "batchDeletedWorkItemIds" in ui_source
    assert "batchDeleteWorkItemFailurePreview" in ui_source
    assert "data-work-item-select" in ui_source
    assert "data-work-item-delete" in ui_source
    assert "data-work-item-batch-delete" in ui_source
    assert "secondary danger" in ui_source
    assert "依赖未满足的 DAG 任务请到对应 WorkItem 使用“启动执行工作流”" in ui_source
    assert "/projects/${state.selectedProjectId}/tasks/start" in ui_source
    assert "/projects/${state.selectedProjectId}/tasks/delete" in ui_source
    assert "/projects/${state.selectedProjectId}/work-items/delete" in ui_source
    assert "workItemIds" in ui_source
    assert "taskIds" in ui_source
    assert "dryRun: true" in ui_source
    assert "暂不可启动任务" in ui_source
    assert "物化后立即启动 WorkItem 执行工作流" in ui_source
    assert "repeat(auto-fit, minmax(220px, 1fr))" in ui_source
    assert "grid-template-columns: minmax(0, 1fr)" in ui_source
    assert "min-width: 0" in ui_source
    assert "status-filter" in ui_source
    assert "task-project-select" in ui_source
    assert "auto-refresh" in ui_source
    assert "CREATED" in ui_source
    assert "QUEUED" in ui_source
    assert "RUNNING" in ui_source
    assert "SUCCEEDED" in ui_source
    assert "FAILED" in ui_source
    assert "RETRY_LATER" in ui_source
    assert "BLOCKED_BY_RESOURCE_LOCK" in ui_source
    assert "NEEDS_HUMAN" in ui_source
    assert "TASK_STATUS_GROUPS" in ui_source
    assert "Blocked / retry" in ui_source
    assert "In progress" in ui_source
    assert "selectedStatusFilter" in ui_source
    assert "renderStatusGroupLane" in ui_source
    assert "const FILTERS = ['ALL', ...STATUSES];" not in ui_source
    assert "STATUSES.map(renderLane)" not in ui_source
    assert "renderResourceLocks" in ui_source
    assert "renderResourceLockBlocking" in ui_source
    assert "/resource-locks/active" in ui_source
    assert "/resource-locks/stale" in ui_source
    assert "`/tasks/${taskId}/blockers`" in ui_source
    assert "Active Locks panel" in ui_source
    assert "Task Blockers" in ui_source
    assert "Stale lock warning" in ui_source
    assert "Holder task link" in ui_source
    assert "overview.parallelization?.diagnostics" in ui_source
    assert "renderParallelizationDiagnostics(parallelizationDiagnostics)" in ui_source
    assert "renderParallelCapacityCallout" in ui_source
    assert "renderTopSerializationReasons" in ui_source
    assert "renderSharedManifestOwnership" in ui_source
    assert "renderOptimizationEdgeDiagnostics" in ui_source
    assert "renderPreviewConflictEdges" in ui_source
    assert "data-work-item-action=\"reparallelize-plan\"" in ui_source
    assert "Max parallelism" in ui_source
    assert "Actual max wave width" in ui_source
    assert "Reparallelize Plan" in ui_source
    assert "Blocked by resource lock" in ui_source
    assert "Worker" in ui_source
    assert "/ready" in ui_source
    assert "/projects/${state.selectedProjectId}/tasks?status=" in ui_source
    assert "task-project-scope" in ui_source
    assert "ARTIFACT_STAGE_BY_TYPE" in ui_source
    assert "STAGE_ORDER" in ui_source
    assert "stageStatusFromDetail" in ui_source
    assert "failureReasonFromDetail" in ui_source
    assert "renderVerifyOutput" in ui_source
    assert "renderRichText" in ui_source
    assert "renderDisplayText" in ui_source
    assert "renderRichListItems" in ui_source
    assert "work-item-rich-text" in ui_source
    assert "sanitizeUrl" in ui_source
    assert "preview_fields" in ui_source
    assert "stage_status" in ui_source
    assert "last_seen_at" in ui_source
    assert "age_seconds" in ui_source
    assert "reported_status" in ui_source
    assert "Workflow 列表" in ui_source
    assert "page-workflow-view" in ui_source
    assert "page-workflow-edit" in ui_source
    assert "workflow-list" in ui_source
    assert "workflow-count" in ui_source
    assert "DEFAULT_TABLE_PAGE_SIZE" in ui_source
    assert "renderPaginationControls" in ui_source
    assert "data-workflow-page" in ui_source
    assert "data-builtin-page" in ui_source
    assert "workflow-definition-table" in ui_source
    assert "workflow-definition-table--workflows" in ui_source
    assert "workflow-definition-table--builtins" in ui_source
    assert "<th class=\"workflow-table-main\">Workflow</th>" in ui_source
    assert "<th class=\"workflow-table-compact\">Category</th>" in ui_source
    assert "<th class=\"workflow-table-pin\">Pinned</th>" in ui_source
    assert "workflow-search" in ui_source
    assert "workflow-category-filter" in ui_source
    assert "workflow-pinned-filter" in ui_source
    assert "toggleWorkflowPinned" in ui_source
    assert "workflow?.category" in ui_source
    assert "workflow?.pinned" in ui_source
    assert "workflow.sha256" not in ui_source
    assert "workflow-group-dialog" in ui_source
    assert "workflow-group-category" in ui_source
    assert "data-workflow-group" in ui_source
    assert "openWorkflowGroupDialog" in ui_source
    assert "saveWorkflowGroup" in ui_source
    assert "保存分组" in ui_source
    assert "copyWorkflow" in ui_source
    assert "deleteWorkflow" in ui_source
    assert "data-workflow-delete" in ui_source
    assert "workflow.can_delete" in ui_source
    assert " DELETE /workflows" not in ui_source
    assert " COPY" in ui_source
    assert "is_active: true" in ui_source
    assert "workflow-panel" in ui_source
    assert "workflow-select" in ui_source
    assert "task-workflow-select" in ui_source
    assert "task-execution-mode" in ui_source
    assert "task-pipeline-workflow-a-select" in ui_source
    assert "task-pipeline-workflow-b-select" in ui_source
    assert "task-pipeline-workflow-c-select" in ui_source
    assert "workflowExecutionMode" in ui_source
    assert "taskWorkflowOptionsForMode('single')" in ui_source
    assert "taskWorkflowOptionsForMode('pipeline')" in ui_source
    assert "暂无单 Workflow" in ui_source
    assert "暂无多 Workflow" in ui_source
    assert "renderPipelineStages" in ui_source
    assert "pipeline-stage-list" in ui_source
    assert "workflow-draft-form" in ui_source
    assert "workflow-draft-text" in ui_source
    assert "workflow-draft-result" in ui_source
    assert "workflow-title-input" in ui_source
    assert "updateDraftWorkflowTitle" in ui_source
    assert "readDraftYamlMetadataName" in ui_source
    assert "writeDraftYamlMetadataName" in ui_source
    assert "无法更新当前草稿的 metadata.name；请检查 Workflow YAML/JSON。" in ui_source
    assert "workflow-node-select" in ui_source
    assert "workflow-node-builtin-select" in ui_source
    assert "workflow-node-config-form" in ui_source
    assert "workflow-dag-editor" in ui_source
    assert "workflow-permissions-editor" in ui_source
    assert "workflow-phases-panel" in ui_source
    assert "workflow-phases-list" in ui_source
    assert "workflow-phases-status" in ui_source
    assert "navigateWorkflowEdit(button.dataset.workflowPhases, 'phases')" not in ui_source
    assert "renderWorkflowPhasesEditor" in ui_source
    assert "syncWorkflowPhasesFromForm" in ui_source
    assert "setWorkflowNodePhase" in ui_source
    assert "workflow-permissions-form" in ui_source
    assert "workflow-permissions-status" in ui_source
    assert "workflow-permission-hints" in ui_source
    assert "Permissions" in ui_source
    assert "workflow-node-library" in ui_source
    assert "workflow-dag-canvas" in ui_source
    assert "workflow-dag-edges" in ui_source
    assert "workflow-dag-nodes" in ui_source
    assert "renderWorkflowDagEditor" in ui_source
    assert "createWorkflowNodeFromBuiltin" in ui_source
    assert "addGraphEdge" in ui_source
    assert "removeGraphEdge" in ui_source
    assert "deleteWorkflowNode" in ui_source
    assert "data-delete-dag-node" in ui_source
    assert "background-color: #f8fbff" in ui_source
    assert "node.needs" in ui_source
    assert "renderWorkflowNodeConfigEditor" in ui_source
    assert "syncWorkflowNodeConfigFromForm" in ui_source
    assert "replaceSelectedWorkflowNodeBuiltin" in ui_source
    assert "workflow-permissions-llm-allow" in ui_source
    assert "workflow-permissions-filesystem-read" in ui_source
    assert "workflow-permissions-filesystem-write" in ui_source
    assert "workflow-permissions-commands-allow" in ui_source
    assert "workflow-permissions-apply-selected-node" in ui_source
    assert "renderWorkflowPermissionsEditor" in ui_source
    assert "syncWorkflowPermissionsFromForm" in ui_source
    assert "readWorkflowPermissionsFromForm" in ui_source
    assert "writeWorkflowPermissionsToDraft" in ui_source
    assert "spec.permissions" in ui_source
    assert "permissions.llm.allow" in ui_source
    assert "permissions.filesystem.read" in ui_source
    assert "permissions.filesystem.write" in ui_source
    assert "permissions.commands.allow" in ui_source
    assert "PERMISSION_HINTS_BY_CAPABILITY" in ui_source
    assert "permissionHintsForNode" in ui_source
    assert "agentCliCommandHint" in ui_source
    assert "process.exec" in ui_source
    assert "commands.allow" in ui_source
    assert "filesystem.read" in ui_source
    assert "filesystem.write" in ui_source
    assert "llm.allow" in ui_source
    assert "当前需要允许命令：claude" in ui_source
    assert "builtin.config_schema" in ui_source
    assert "saveWorkflowDraft" in ui_source
    assert "validateWorkflowDraft" in ui_source
    assert "publishWorkflowDraft" in ui_source
    assert "execution-graph" in ui_source
    assert "loadWorkflows" in ui_source
    assert "renderExecutionGraph" in ui_source
    assert "workflow_definition_id" in ui_source
    assert "workflow_definition_version" in ui_source
    assert "/workflows/${encodeURIComponent(workflowId)}/validate" in ui_source
    assert "/workflows/${encodeURIComponent(workflowId)}/draft" in ui_source
    assert "/workflows/${encodeURIComponent(workflowId)}/publish" in ui_source
    assert "stdout" in ui_source
    assert "stderr" in ui_source
    assert "Patch 提案" in ui_source
    assert "patch proposal only" in ui_source
    assert "DIFF_REVIEW_PACKAGE" in ui_source
    assert "renderDiffReviewPackage" in ui_source
    assert "HUMAN_GATE：确认代码变更" in ui_source
    assert "/tasks/${taskId}/human-gates" in ui_source
    assert "/human-gates/${approvalRequestId}/${action}" in ui_source
    assert "确认并创建 PR" in ui_source
    assert "要求修改" in ui_source
    assert "拒绝" in ui_source
    assert "Raw artifact JSON" in ui_source
    assert "task-delivery-report" in ui_source
    assert "renderDeliveryReportLink" in ui_source
    assert "/tasks/${encodeURIComponent(taskId)}/delivery-report" in ui_source
    assert "include_delivery_report_payload=false" in ui_source
    assert "renderTaskWorkItems" in ui_source
    assert "taskStartEligibility" in ui_source
    assert "detail?.work_items" in ui_source
    assert "该任务由 WorkItem 执行工作流管理，请从所属 WorkItem 启动或重试执行。" in ui_source
    assert "button.disabled = !taskStartEligibility(state.selectedTaskDetail).allowed" in ui_source
    assert "work_items" in ui_source
    assert "所属 WorkItem" in ui_source
    assert "workItemRouteHash(workItem.id, 'tasks')" in ui_source
    assert "查看 WorkItem" in ui_source
    assert "app-shell" in ui_source
    assert "sidebar" in ui_source
    assert "main-content" in ui_source
    assert "page-overview" in ui_source
    assert "page-projects" in ui_source
    assert "page-project-agent" in ui_source
    assert "ProjectAgentWorkflow" in ui_source
    assert "project-agent-create-button" in ui_source
    assert "loadProjectAgent" in ui_source
    assert "/projects/${state.selectedProjectId}/agent/start" in ui_source
    assert "assisted mode proposals" in ui_source
    assert "page-workflows" in ui_source
    assert "page-builtins" in ui_source
    assert "builtins-list" in ui_source
    assert "page-builtin-detail" in ui_source
    assert 'data-page="builtin-detail"' in ui_source
    assert "selectedBuiltinKey" in ui_source
    assert "builtinRouteHash" in ui_source
    assert "navigateBuiltinDetail" in ui_source
    assert "renderBuiltinDetail" in ui_source
    assert "data-builtin-key" in ui_source
    assert "data-builtin-view" in ui_source
    assert "<th class=\"workflow-table-main\">Builtin</th>" in ui_source
    assert "<th class=\"workflow-table-compact\">Stage</th>" in ui_source
    assert "<th class=\"workflow-table-list\">Artifact</th>" in ui_source
    assert "loadBuiltins" in ui_source
    assert "renderBuiltins" in ui_source
    assert "/builtins" in ui_source
    assert "page-backends" in ui_source
    assert "backends-list" in ui_source
    assert "loadBackends" in ui_source
    assert "renderBackends" in ui_source
    assert "/backends" in ui_source
    assert "page-backend-profiles" in ui_source
    assert "backend-profiles-text" in ui_source
    assert "page-human-gate-policy" in ui_source
    assert 'data-page="human-gate-policy"' in ui_source
    assert "WorkItem Human Gate 策略" in ui_source
    assert "Human Gate 策略" in ui_source
    assert "runtime-limit-agent-backend-timeout" in ui_source
    assert "runtime-limit-task-graph-timeout" in ui_source
    assert "runtime-limit-max-running-tasks-per-project" in ui_source
    assert "runtime-limit-max-running-tasks-per-work-item" in ui_source
    assert "runtime-limit-max-code-tasks-per-project" in ui_source
    assert "runtime-limit-max-doc-test-tasks-per-project" in ui_source
    assert "task_execution" in ui_source
    assert "max_running_tasks_per_project" in ui_source
    assert "max_running_tasks_per_work_item" in ui_source
    assert "max_code_tasks_per_project" in ui_source
    assert "max_doc_test_tasks_per_project" in ui_source
    assert "loadRuntimeLimits" in ui_source
    assert "saveRuntimeLimits" in ui_source
    assert "/runtime-limits" in ui_source
    assert "WorkItem Human Gate Policy" in ui_source
    assert "planning-human-gate-mode" in ui_source
    assert "loadHumanGatePolicy" in ui_source
    assert "saveHumanGatePolicy" in ui_source
    assert "/human-gate-policy" in ui_source
    assert "always_skip" in ui_source
    assert "policy_based" in ui_source
    assert "always_require" in ui_source
    assert "WorkItem planning gates only" in ui_source
    assert "loadBackendProfiles" in ui_source
    assert "validateBackendProfiles" in ui_source
    assert "saveBackendProfiles" in ui_source
    assert "/backend-profiles" in ui_source
    assert "profile: claude_code" in ui_source
    assert "page-tasks" in ui_source
    assert "page-task-detail" in ui_source
    assert 'data-route="overview"' in ui_source
    assert 'data-route="projects"' in ui_source
    assert 'data-route="workflows"' in ui_source
    assert 'data-route="builtins"' in ui_source
    assert 'data-route="backends"' in ui_source
    assert 'data-route="backend-profiles"' in ui_source
    assert 'data-route="human-gate-policy"' in ui_source
    assert 'data-route="tasks"' in ui_source
    assert 'data-route="human-participation"' in ui_source
    assert 'data-route="logs"' in ui_source
    assert 'data-page="human-participation"' in ui_source
    assert 'data-page="logs"' in ui_source
    assert "page-human-participation" in ui_source
    assert "human-participation-list" in ui_source
    assert "loadHumanParticipation" in ui_source
    assert "renderHumanParticipation" in ui_source
    assert "/projects/${state.selectedProjectId}/human-participation" in ui_source
    assert "work-item-create-form" in ui_source
    assert "work-item-title" in ui_source
    assert "work-item-list-view" in ui_source
    assert "work-item-detail-view" in ui_source
    assert "返回 WorkItems 列表" in ui_source
    assert "/work-items/summaries?limit=200" in ui_source
    assert "progress_percent" in ui_source
    assert "completed_steps" in ui_source
    assert "blocked_steps" in ui_source
    assert "failed_steps" in ui_source
    assert "state.selectedWorkItemId = null;" in ui_source
    assert "work-item-detail-header" in ui_source
    assert "work-item-subnav" in ui_source
    assert "work-item-view-overview" in ui_source
    assert "work-item-view-pipeline" in ui_source
    assert "work-item-view-plan" in ui_source
    assert "work-item-view-packages" in ui_source
    assert "work-item-view-tasks" in ui_source
    assert "work-item-view-diagnostics" in ui_source
    assert "WORK_ITEM_SUBVIEWS" in ui_source
    assert "selectedWorkItemSubview" in ui_source
    assert "workItemRouteHash" in ui_source
    assert "navigateWorkItemSubview" in ui_source
    assert "work-item-actions" in ui_source
    assert "work-item-plan-detail" in ui_source
    assert "data-open-question-answer-index" in ui_source
    assert "data-work-item-plan-clarify-submit" in ui_source
    assert "/clarifications" in ui_source
    assert "submitWorkItemPlanClarifications" in ui_source
    assert "work-item-plan-approvals" in ui_source
    assert "work-item-materialization-preview" in ui_source
    assert "work-item-materialized-tasks" in ui_source
    assert "selectedWorkItemMaterializationPreviewError" in ui_source
    assert "workItemMaterializationMode" in ui_source
    assert "document.querySelector('#work-item-materialization-mode')?.value || state.selectedWorkItemMaterializationMode || 'multi_task'" in ui_source
    assert "MATERIALIZATION_MODES.map((mode)" in ui_source
    assert "mode === state.selectedWorkItemMaterializationMode ? 'selected' : ''" in ui_source
    assert "'multi_task', 'single_pipeline_task', 'execution_plan'" in ui_source
    assert "renderWorkItemMaterializationPreview" in ui_source
    assert "renderMaterializationPreviewParallelBoard" in ui_source
    assert "renderMaterializedTaskParallelBoard" in ui_source
    assert "work-item-parallel-lane" in ui_source
    assert "parallel candidate" in ui_source
    assert "Can run in parallel" in ui_source
    assert "workPackageId" in ui_source
    assert "executionWaveId" in ui_source
    assert "parallelGroup" in ui_source
    assert "integrationRequired" in ui_source
    assert "renderWorkItemPackages" in ui_source
    assert "renderExecutionPlanWaveBoard" in ui_source
    assert "work-item-execution-plan-visual" in ui_source
    assert "work-item-package-board" in ui_source
    assert "data-execution-plan-package" in ui_source
    assert "/execution-plan?plan_id=" in ui_source
    assert "sourcePlanStepIds" in ui_source
    assert "Affected Paths" in ui_source
    assert "Required Capabilities" in ui_source
    assert "Verification Strategy" in ui_source
    assert "Dependencies" in ui_source
    assert "物化预览失败" in ui_source
    assert "event.stopPropagation()" in ui_source
    assert "创建 WorkItem" in ui_source
    assert "生成拆分 Plan" in ui_source
    assert "${base}/plans/generate" in ui_source
    assert "/export.md" in ui_source
    assert "download" in ui_source
    assert "导出 Markdown" in ui_source
    assert "/preview-materialization" in ui_source
    assert "/materialize" in ui_source
    assert "/human-gates/${encodeURIComponent(gateStage)}/approve" in ui_source
    assert "createWorkItem" in ui_source
    assert "runWorkItemAction" in ui_source
    assert "approveSelectedWorkItemGate" in ui_source
    assert "renderWorkItemMaterializedTasks" in ui_source
    assert "分拆任务详情" in ui_source
    assert "WorkItem 执行工作流" in ui_source
    assert "预检可执行批次" in ui_source
    assert "启动执行工作流" in ui_source
    assert "/execution/start" in ui_source
    assert "temporal_parent_workflow" in ui_source
    assert "data-work-item-plan-start-ready-dry-run" in ui_source
    assert "data-work-item-plan-start-ready" in ui_source
    assert "startSelectedWorkItemPlanReadyTasks" in ui_source
    assert "/execution/start-ready" in ui_source
    assert "data-work-item-task-retry" in ui_source
    assert "retrySelectedWorkItemMaterializedTask" in ui_source
    assert "/tasks/${encodeURIComponent(taskId)}/retry" in ui_source
    assert "重试失败任务" in ui_source
    assert "由执行工作流按依赖调度" in ui_source
    assert "依赖关系概览" in ui_source
    assert "Ready 可启动" in ui_source
    assert "依赖阻塞" in ui_source
    assert "renderMaterializedTaskDependencies" in ui_source
    assert "dependencySummary" in ui_source
    assert "upstreamDependencies" in ui_source
    assert "downstreamDependencies" in ui_source
    assert "/execution-map?plan_id=" in ui_source
    assert "data-work-item-task-start" not in ui_source
    assert "启动 Task</button>" not in ui_source
    assert "data-work-item-task-view" in ui_source
    assert "parallelStatus" in ui_source
    assert "renderTaskParallelStatus" in ui_source
    assert "task-parallel-meta" in ui_source
    assert "selectedWorkItemExecutionRun" in ui_source
    assert "/execution/status" in ui_source
    assert "includedInExecution" in ui_source
    assert "blockedReason" in ui_source
    assert "已纳入执行" in ui_source
    assert "等待依赖" in ui_source
    assert "等待资源锁" in ui_source
    assert "等待并发槽位" in ui_source
    assert "taskBoardView" in ui_source
    assert "renderTaskBoardViewToggle" in ui_source
    assert "renderWorkItemGroupedBoard" in ui_source
    assert "groupTasksByWorkItem" in ui_source
    assert "taskWorkItemId" in ui_source
    assert "独立任务 / 未关联 WorkItem" in ui_source
    assert "按 WorkItem" in ui_source
    assert "workItemRouteHash(group.id, 'tasks')" in ui_source
    assert "/work-items/summaries?limit=200" in ui_source
    assert "limit=200" in ui_source
    assert "loadLogs" in ui_source
    assert "/diagnostics/logs" in ui_source
    assert '<a class="nav-link" data-route="task-detail" href="#/task-detail">' not in ui_source
    assert "'task-detail'" in ui_source
    assert "navigateTaskDetail" in ui_source
    assert "renderDeliveryReport" in ui_source
    assert "交付总结" in ui_source
    assert "人工审批记录" in ui_source
    assert "后续建议" in ui_source
    assert "hashchange" in ui_source
    assert "renderRoute" in ui_source
    assert "getRouteFromHash" in ui_source
    assert "sidebar-toggle" in ui_source
    assert "sidebar-collapsed" in ui_source
    assert "toggleSidebar" in ui_source
    assert "applySidebarState" in ui_source
    assert "sidebarCollapsed" in ui_source
    assert "requiredElement" in ui_source
    assert "bindRequired" in ui_source
    assert "initUi" in ui_source
    assert "UI initialization failed" in ui_source
    assert ".sidebar-nav" in ui_source
    assert "navigate(link.dataset.route)" in ui_source
    assert "正在加载 Agent Backend" in ui_source
    assert "currentValue.join('\\n')" in ui_source
    assert "control.value.split('\\n')" in ui_source
    assert ".split('\\n')" in ui_source
    assert ".join('\\n')" in ui_source


def test_ui_work_item_text_uses_readable_rich_text_renderer(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/ui")
    styles_response = client.get("/static/ui/styles.css")
    script_response = client.get("/static/ui/app.js")

    assert response.status_code == 200
    assert styles_response.status_code == 200
    assert script_response.status_code == 200
    ui_source = response.text + styles_response.text + script_response.text
    assert "function renderRichText(value)" in ui_source
    assert "function renderDisplayText(value)" in ui_source
    assert "function renderRichListItems(items)" in ui_source
    assert "function sanitizeUrl(url)" in ui_source
    assert ".work-item-rich-text" in ui_source
    assert "overflow-wrap: anywhere;" in ui_source
    assert "word-break: break-word;" in ui_source
    assert "white-space: normal;" in ui_source
    assert "<div class=\"workflow-table-description workflow-table-clamp work-item-rich-text\">${renderDisplayText(item.description || '无描述')}</div>" in ui_source
    assert "<div class=\"work-item-rich-text\">${renderDisplayText(step.description)}</div>" in ui_source


def test_ui_embedded_script_prefers_specific_failure_reason(sqlite_path, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to evaluate the embedded UI script")
    client = build_client(sqlite_path)

    response = client.get("/ui")
    script_response = client.get("/static/ui/app.js")

    assert response.status_code == 200
    assert script_response.status_code == 200
    helper_match = re.search(
        r"(?P<script>function errorReason\(error\).*?)\n    function renderTaskWorkItems\(detail\)",
        script_response.text,
        flags=re.S,
    )
    assert helper_match is not None
    harness = """
function eventStage(event) {
  return event.payload?.stage || event.payload?.graph_stage || event.payload?.step || null;
}
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[char]));
}
function formatPayload(value) {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  return JSON.stringify(value, null, 2);
}
function badgeClass(status) {
  if (['ok', 'ready', 'SUCCEEDED', 'COMPLETED', 'APPROVED', 'approved', 'materialized', 'succeeded'].includes(status)) return 'ok';
  if (['unavailable', 'not_ready', 'failed', 'FAILED', 'REJECTED', 'rejected', 'EXPIRED'].includes(status)) return 'bad';
  return 'neutral';
}
function artifactsForNodeRun() { return []; }
function renderArtifact() { return ''; }
function renderEvent() { return ''; }
function renderNodeRunDetails() { return ''; }
"""
    assertions = """
const graphThenGeneric = failureReasonFromDetail({
  task: { status: 'FAILED' },
  events: [
    { type: 'GRAPH_STEP_FAILED', message: 'Graph step failed: EXPLORE', payload: { stage: 'EXPLORE', error_type: 'RuntimeError', error: 'explore failed' } },
    { type: 'TASK_FAILED', payload: { reason: 'Activity task failed' } },
  ],
  workflow_runs: [],
  workflow_node_runs: [],
});
if (graphThenGeneric !== 'EXPLORE failed: RuntimeError: explore failed') {
  throw new Error(`unexpected graph reason: ${graphThenGeneric}`);
}
const verifyThenGenericGraph = failureReasonFromDetail({
  task: { status: 'FAILED' },
  events: [
    { type: 'VERIFY_FAILED', payload: { command: 'python -m pytest', exit_code: 5, stage_status: 'FAILED' } },
    { type: 'GRAPH_STEP_FAILED', payload: { stage: 'VERIFY', error_type: 'RuntimeError', error: 'Workflow node returned FAILED status' } },
  ],
  workflow_runs: [],
  workflow_node_runs: [],
});
if (verifyThenGenericGraph !== 'Verification failed: python -m pytest exited with 5') {
  throw new Error(`unexpected verify reason: ${verifyThenGenericGraph}`);
}
const succeededWithOldFailure = failureReasonFromDetail({
  task: { status: 'SUCCEEDED' },
  events: [
    { type: 'VERIFY_FAILED', payload: { command: 'python -m pytest', exit_code: 5, stage_status: 'FAILED' } },
    { type: 'GRAPH_STEP_FAILED', payload: { stage: 'VERIFY', error_type: 'RuntimeError', error: 'Workflow node returned FAILED status' } },
  ],
  workflow_runs: [],
  workflow_node_runs: [],
});
if (succeededWithOldFailure !== '') {
  throw new Error(`unexpected succeeded reason: ${succeededWithOldFailure}`);
}
const nodeThenGeneric = failureReasonFromDetail({
  task: { status: 'FAILED' },
  events: [{ type: 'TASK_FAILED', payload: { reason: 'Activity task failed' } }],
  workflow_runs: [],
  workflow_node_runs: [
    { status: 'FAILED', node_id: 'agent', error: { error_type: 'RuntimeError', error: 'agent crashed' } },
  ],
});
if (nodeThenGeneric !== 'agent failed: RuntimeError: agent crashed') {
  throw new Error(`unexpected node reason: ${nodeThenGeneric}`);
}
const genericOnly = failureReasonFromDetail({
  task: { status: 'FAILED' },
  events: [{ type: 'TASK_FAILED', payload: { reason: 'Activity task failed' } }],
  workflow_runs: [],
  workflow_node_runs: [],
});
if (genericOnly !== 'Task failed: Activity task failed') {
  throw new Error(`unexpected generic reason: ${genericOnly}`);
}
const currentRunPatchFailure = failureReasonFromDetail({
  task: { status: 'FAILED' },
  events: [
    { type: 'GRAPH_STEP_FAILED', payload: { stage: 'IMPLEMENT', error_type: 'AgentBackendTimeoutError', error: 'Agent CLI timed out after 600 seconds', workflow_run_id: 'old-run' } },
    { type: 'GRAPH_STEP_FAILED', payload: { stage: 'IMPLEMENT', error_type: 'ValueError', error: 'Patch creates existing file: frontend/tsconfig.json', workflow_run_id: 'current-run' } },
    { type: 'TASK_FAILED', payload: { reason: 'Activity task failed', workflow_run_id: 'current-run' } },
  ],
  workflow_runs: [
    { id: 'old-run', status: 'FAILED', created_at: '2026-08-10T14:28:06+08:00', updated_at: '2026-08-10T14:43:57+08:00' },
    { id: 'current-run', status: 'FAILED', created_at: '2026-08-12T10:00:00+08:00', updated_at: '2026-08-12T10:01:00+08:00' },
  ],
  workflow_node_runs: [],
});
if (currentRunPatchFailure !== 'IMPLEMENT failed: ValueError: Patch creates existing file: frontend/tsconfig.json') {
  throw new Error(`unexpected current-run reason: ${currentRunPatchFailure}`);
}
const latestNonPipeline = primaryWorkflowRun({
  workflow_runs: [
    { id: 'old-failed', status: 'FAILED', created_at: '2026-07-29T20:05:32+08:00', updated_at: '2026-07-29T20:07:33+08:00' },
    { id: 'new-success', status: 'SUCCEEDED', created_at: '2026-07-29T20:07:13+08:00', updated_at: '2026-07-29T20:09:46+08:00' },
  ],
});
if (latestNonPipeline.id !== 'new-success') {
  throw new Error(`expected latest non-pipeline run, got ${latestNonPipeline.id}`);
}
const latestPipeline = primaryWorkflowRun({
  workflow_runs: [
    { id: 'step-old-failed', pipeline_step_order: 2, status: 'FAILED', created_at: '2026-07-29T20:05:32+08:00', updated_at: '2026-07-29T20:07:33+08:00' },
    { id: 'step-new-success', pipeline_step_order: 2, status: 'SUCCEEDED', created_at: '2026-07-29T20:07:13+08:00', updated_at: '2026-07-29T20:09:46+08:00' },
  ],
});
if (latestPipeline.id !== 'step-new-success') {
  throw new Error(`expected latest pipeline fallback run, got ${latestPipeline.id}`);
}
const pipelineHtml = renderPipelineStages({
  pipeline_steps: [{ step_order: 2, step_name: 'IMPLEMENT', workflow_id: 'development_implementation', workflow_version: '1', workflow_sha256: 'sha' }],
  workflow_runs: [
    { id: 'old-failed', pipeline_step_order: 2, status: 'FAILED', error: { reason: 'IMPLEMENT failed' }, created_at: '2026-07-29T20:05:32+08:00', updated_at: '2026-07-29T20:07:33+08:00' },
    { id: 'new-success', pipeline_step_order: 2, status: 'SUCCEEDED', error: null, created_at: '2026-07-29T20:07:13+08:00', updated_at: '2026-07-29T20:09:46+08:00' },
  ],
  workflow_node_runs: [],
  artifacts: [],
  events: [],
});
if (!pipelineHtml.includes('new-success') || pipelineHtml.includes('IMPLEMENT failed')) {
  throw new Error(`pipeline stage did not render latest successful run: ${pipelineHtml}`);
}
"""
    script_path = tmp_path / "ui-failure-reason.js"
    script_path.write_text(harness + helper_match.group("script") + assertions, encoding="utf-8")
    result = subprocess.run(
        [node, str(script_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_ui_embedded_script_is_valid_javascript(sqlite_path, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to syntax-check the embedded UI script")
    script_path = Path("app/static/ui/app.js")
    result = subprocess.run(
        [node, "--check", str(script_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_ui_routes_keep_nav_pages_and_allowed_routes_in_sync(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/ui")
    script_response = client.get("/static/ui/app.js")

    assert response.status_code == 200
    assert script_response.status_code == 200
    allowed_routes_match = re.search(
        r"const allowedRoutes = \[(?P<routes>.*?)\];",
        script_response.text,
        flags=re.S,
    )
    assert allowed_routes_match is not None
    allowed_routes = set(re.findall(r"'([^']+)'", allowed_routes_match.group("routes")))

    sidebar_routes = [
        "overview",
        "projects",
        "project-agent",
        "workflows",
        "builtins",
        "backends",
        "backend-profiles",
        "human-gate-policy",
        "tasks",
        "work-items",
        "human-participation",
    ]
    for route in sidebar_routes:
        assert f'data-route="{route}"' in response.text
        assert f'href="#/{route}"' in response.text
        assert f'data-page="{route}"' in response.text
        assert route in allowed_routes

    internal_routes = ["task-detail", "builtin-detail"]
    for route in internal_routes:
        assert f'data-page="{route}"' in response.text
        assert route in allowed_routes
        assert f'data-route="{route}"' not in response.text
        assert f'href="#/{route}"' not in response.text

    workflow_subroutes = ["workflow-view", "workflow-edit"]
    for route in workflow_subroutes:
        assert f'data-page="{route}"' in response.text
        assert route in allowed_routes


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


def test_project_api_create_list_get_and_scoped_tasks(sqlite_path):
    client = build_client(sqlite_path)

    create_project = client.post(
        "/projects",
        json={
            "name": "Task Manager",
            "repo_path": "D:/work/prj_task_manager",
            "description": "Development project",
            "default_branch": "master",
        },
    )
    assert create_project.status_code == 201
    project = create_project.json()
    assert project["name"] == "Task Manager"
    assert project["repo_path"] == "D:/work/prj_task_manager"
    assert project["default_branch"] == "master"

    assert client.get(f"/projects/{project['id']}").json() == project
    assert project["id"] in [item["id"] for item in client.get("/projects").json()]

    task_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Project task", "description": "Run in project"},
    )
    assert task_response.status_code == 201
    task = task_response.json()
    assert task["project_id"] == project["id"]

    scoped_response = client.get(f"/projects/{project['id']}/tasks")
    assert scoped_response.status_code == 200
    assert [item["id"] for item in scoped_response.json()] == [task["id"]]


def test_project_api_missing_project_returns_404(sqlite_path):
    client = build_client(sqlite_path)

    assert client.get("/projects/missing").status_code == 404
    assert client.get("/projects/missing/tasks").status_code == 404
    response = client.post(
        "/projects/missing/tasks",
        json={"title": "Missing", "description": "No project"},
    )
    assert response.status_code == 404


def test_task_detail_exposes_artifact_workflow_and_node_links(sqlite_path):
    client = build_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Linked artifact", "Expose linkage")
    repository.create_artifact(
        task.id,
        "IMPLEMENT_RESULT",
        "Implementation result",
        {"summary": "Implemented", "node_id": "implement"},
        workflow_run_id="workflow-run-1",
        node_run_id="node-run-1",
    )

    response = client.get(f"/tasks/{task.id}")

    assert response.status_code == 200
    artifact = response.json()["artifacts"][0]
    assert artifact["workflow_run_id"] == "workflow-run-1"
    assert artifact["node_run_id"] == "node-run-1"


def test_runtime_limits_api_reads_defaults_and_saves(sqlite_path, tmp_path):
    limits_path = tmp_path / "runtime_limits.yaml"
    client = build_client(
        sqlite_path,
        settings_override=lambda: Settings(
            sqlite_path=sqlite_path,
            runtime_limits_path=str(limits_path),
        ),
    )

    response = client.get("/runtime-limits")

    assert response.status_code == 200
    payload = response.json()
    assert payload["exists"] is False
    assert payload["path"] == str(limits_path)
    assert payload["limits"]["agent_backend_timeout_seconds"] == 600
    assert payload["limits"]["task_graph_activity_timeout_seconds"] == 720
    assert payload["limits"]["task_execution"]["concurrency"] == {
        "max_running_tasks_per_project": 3,
        "max_running_tasks_per_work_item": 2,
        "max_code_tasks_per_project": 1,
        "max_doc_test_tasks_per_project": 2,
    }
    assert payload["limits"]["task_execution"]["auto_execution"] == {
        "enabled": True,
        "scope": "materialized_work_items",
    }
    assert payload["limits"]["code_task_isolation"]["concurrency"] == {
        "max_code_tasks_per_project": 1,
        "max_doc_test_tasks_per_project": 2,
    }
    assert payload["errors"] == []

    save_response = client.put(
        "/runtime-limits",
        json={
            "agent_backend_timeout_seconds": 1800,
            "task_graph_activity_timeout_seconds": 2400,
        },
    )

    assert save_response.status_code == 200
    assert save_response.json()["exists"] is True
    assert save_response.json()["limits"]["agent_backend_timeout_seconds"] == 1800
    assert save_response.json()["limits"]["task_graph_activity_timeout_seconds"] == 2400
    assert client.get("/runtime-limits").json()["limits"] == save_response.json()["limits"]
    assert limits_path.exists()

    limits_path.write_text("version: 1\nagent_backend_timeout_seconds: 0\n", encoding="utf-8")
    invalid_file_response = client.get("/runtime-limits")
    assert invalid_file_response.status_code == 200
    assert invalid_file_response.json()["limits"]["agent_backend_timeout_seconds"] == 600
    assert invalid_file_response.json()["limits"]["task_graph_activity_timeout_seconds"] == 720
    assert invalid_file_response.json()["errors"]

    invalid_response = client.put(
        "/runtime-limits",
        json={
            "agent_backend_timeout_seconds": 0,
            "task_graph_activity_timeout_seconds": 2400,
        },
    )
    assert invalid_response.status_code == 422

    invalid_scope_response = client.put(
        "/runtime-limits",
        json={
            "agent_backend_timeout_seconds": 1800,
            "task_graph_activity_timeout_seconds": 2400,
            "task_execution": {
                "auto_execution": {
                    "enabled": True,
                    "scope": "all_created_tasks",
                }
            },
        },
    )
    assert invalid_scope_response.status_code == 422



def test_backend_profiles_api_reads_template_validates_and_saves(sqlite_path, tmp_path):
    profiles_path = tmp_path / "agent_backend_profiles.yaml"
    client = build_client(
        sqlite_path,
        settings_override=lambda: Settings(
            sqlite_path=sqlite_path,
            agent_backend_profiles_path=str(profiles_path),
        ),
    )

    response = client.get("/backend-profiles")

    assert response.status_code == 200
    payload = response.json()
    assert payload["exists"] is False
    assert payload["path"] == str(profiles_path)
    assert "claude_code" in payload["yaml_text"]
    assert payload["errors"] == []

    valid_yaml = """version: 1
profiles:
  claude_code:
    type: local_cli
    command:
      - claude
      - -p
"""
    validate_response = client.post("/backend-profiles/validate", json={"yaml_text": valid_yaml})
    assert validate_response.status_code == 200
    assert validate_response.json()["valid"] is True
    assert validate_response.json()["profiles"]["claude_code"]["command"] == ["claude", "-p"]

    invalid_response = client.post(
        "/backend-profiles/validate",
        json={"yaml_text": "version: 1\nprofiles:\n  bad:\n    type: local_cli\n    command: []\n"},
    )
    assert invalid_response.status_code == 200
    assert invalid_response.json()["valid"] is False
    assert invalid_response.json()["errors"]

    save_response = client.put("/backend-profiles", json={"yaml_text": valid_yaml})
    assert save_response.status_code == 200
    saved = save_response.json()
    assert saved["exists"] is True
    assert profiles_path.read_text(encoding="utf-8") == valid_yaml

    reject_response = client.put(
        "/backend-profiles",
        json={"yaml_text": "version: 1\nprofiles:\n  bad:\n    type: local_cli\n    command: []\n"},
    )
    assert reject_response.status_code == 400



def test_agent_backends_api_lists_catalog(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/backends")

    assert response.status_code == 200
    backends = response.json()
    by_type = {item["type"]: item for item in backends}
    assert set(by_type) == {"anthropic_sdk", "local_cli"}
    anthropic = by_type["anthropic_sdk"]
    assert anthropic["title"] == "Anthropic SDK"
    assert anthropic["capabilities"] == ["llm.call"]
    assert anthropic["builtin_node_key"] == "builtin:agent_implement"
    assert anthropic["example_config"] == {"type": "anthropic_sdk", "timeout_seconds": 1800}
    assert anthropic["config_schema"]["properties"]["type"]
    anthropic_timeout_schema = anthropic["config_schema"]["properties"]["timeout_seconds"]
    assert "timeout_seconds" in anthropic["config_schema"]["properties"]
    assert any(option.get("maximum") == 3600 for option in anthropic_timeout_schema["anyOf"])
    assert "builtin:agent_implement" in anthropic["workflow_example"]
    local_cli = by_type["local_cli"]
    assert local_cli["capabilities"] == ["llm.call", "process.exec"]
    assert local_cli["builtin_node_key"] == "builtin:agent_implement"
    assert local_cli["example_config"] == {
        "type": "local_cli",
        "profile": "claude_patch",
        "timeout_seconds": 600,
    }
    assert "profile" in local_cli["config_schema"]["properties"]
    assert "command" in local_cli["config_schema"]["properties"]
    assert "profile: claude_patch" in local_cli["workflow_example"]


def test_builtins_api_lists_metadata_and_config_schemas(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/builtins")

    assert response.status_code == 200
    alias_response = client.get("/builtin-nodes")
    assert alias_response.status_code == 200
    builtins = response.json()
    assert alias_response.json() == builtins
    keys = {item["key"] for item in builtins}
    assert {
        "builtin:noop",
        "builtin:switch",
        "builtin:join",
        "builtin:map",
        "builtin:suspend",
        "builtin:manual_approval",
        "builtin:debug",
        "builtin:http_request",
        "builtin:git_checkout",
        "builtin:upload_artifact",
        "builtin:download_artifact",
        "builtin:patch_set",
        "builtin:integration_arbiter",
        "builtin:git_merge_worktree_branch",
        "builtin:create_pr",
        "builtin:delivery_report",
        "builtin:run_verify",
        "builtin:run_tests",
        "builtin:run_lint",
        "builtin:run_typecheck",
        "builtin:agent_review",
    }.issubset(keys)
    http_node = next(item for item in builtins if item["key"] == "builtin:http_request")
    assert http_node["title"] == "HTTP request"
    assert http_node["capabilities"] == ["network.http"]
    assert http_node["output_artifacts"] == ["HTTP_RESPONSE"]
    assert "config_schema" in http_node
    assert "node_fn" not in http_node


def test_workflow_api_lists_validates_creates_and_gets_definitions(sqlite_path):
    client = build_client(sqlite_path)

    list_response = client.get("/workflows")
    assert list_response.status_code == 200
    listed_default = next(item for item in list_response.json() if item["id"] == "default_builtin")
    assert listed_default["category"] == "default"
    assert listed_default["pinned"] is False
    assert {item["id"] for item in list_response.json()} >= {
        "agent_implement",
        "ci_test",
        "code_quality_check",
        "default_builtin",
        "delivery_report",
        "dependency_update",
        "deploy",
        "docs_publish",
        "infra_plan_apply",
        "issue_triage",
        "development_implementation",
        "integration_merge",
        "one_sentence_to_product",
        "pr_review",
        "release",
        "requirement_breakdown",
        "scheduled_maintenance",
        "security_scan",
        "static_file_generation",
    }

    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    validate_response = client.post("/workflows/validate", json={"yaml_text": yaml_text})
    assert validate_response.status_code == 200
    assert validate_response.json()["valid"] is True
    assert validate_response.json()["workflow_id"] == "default_builtin"

    editable_response = client.get("/workflows/default_builtin")
    assert editable_response.status_code == 200
    assert editable_response.json()["active_version"] == "1"
    assert editable_response.json()["draft"] is None
    assert editable_response.json()["active"]["category"] == "default"
    assert editable_response.json()["active"]["pinned"] is False
    assert editable_response.json()["versions"][0]["category"] == "default"

    get_response = client.get("/workflows/default_builtin/versions/1")
    assert get_response.status_code == 200
    assert get_response.json()["category"] == "default"
    assert get_response.json()["pinned"] is False
    assert get_response.json()["normalized_json"]["metadata"]["id"] == "default_builtin"
    assert "category" not in get_response.json()["normalized_json"]["metadata"]
    assert "pinned" not in get_response.json()["normalized_json"]["metadata"]

    phased_response = client.get("/workflows/one_sentence_to_product/versions/1")
    assert phased_response.status_code == 200
    phased_definition = phased_response.json()["normalized_json"]
    assert [phase["id"] for phase in phased_definition["spec"]["phases"]] == [
        "understand",
        "implement",
        "integrate",
    ]
    assert {node["phase"] for node in phased_definition["spec"]["nodes"]} == {
        "understand",
        "implement",
        "integrate",
    }

    invalid_response = client.post(
        "/workflows/validate",
        json={"yaml_text": yaml_text.replace("builtin:intake", "builtin:missing")},
    )
    assert invalid_response.status_code == 200
    assert invalid_response.json()["valid"] is False

    duplicate_response = client.post("/workflows", json={"yaml_text": yaml_text})
    assert duplicate_response.status_code == 201
    display_response = client.patch(
        "/workflows/default_builtin/versions/1/display",
        json={"category": "release", "pinned": True},
    )
    assert display_response.status_code == 200
    assert display_response.json()["category"] == "release"
    assert display_response.json()["pinned"] is True
    category_only_response = client.patch(
        "/workflows/default_builtin/versions/1/display",
        json={"category": "automation"},
    )
    assert category_only_response.status_code == 200
    assert category_only_response.json()["category"] == "automation"
    assert category_only_response.json()["pinned"] is True
    pinned_only_response = client.patch(
        "/workflows/default_builtin/versions/1/display",
        json={"pinned": False},
    )
    assert pinned_only_response.status_code == 200
    assert pinned_only_response.json()["category"] == "automation"
    assert pinned_only_response.json()["pinned"] is False
    blank_category_response = client.patch(
        "/workflows/default_builtin/versions/1/display",
        json={"category": "   "},
    )
    assert blank_category_response.status_code == 200
    assert blank_category_response.json()["category"] == "default"
    assert blank_category_response.json()["pinned"] is False
    filtered_response = client.get("/workflows")
    assert filtered_response.status_code == 200
    updated_default = next(item for item in filtered_response.json() if item["id"] == "default_builtin")
    assert updated_default["category"] == "default"
    assert updated_default["pinned"] is False
    conflict_response = client.post(
        "/workflows",
        json={"yaml_text": yaml_text.replace("默认任务流程", "Changed workflow")},
    )
    assert conflict_response.status_code == 409


def test_workflow_api_exposes_builtin_and_delete_flags(sqlite_path):
    client = build_client(sqlite_path)

    response = client.get("/workflows")

    assert response.status_code == 200
    default = next(item for item in response.json() if item["id"] == "default_builtin")
    assert default["is_builtin"] is True
    assert default["can_delete"] is False


def test_workflow_api_deletes_non_builtin_workflow(sqlite_path):
    client = build_client(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8").replace(
        "id: default_builtin",
        "id: default_builtin_copy",
        1,
    ).replace(
        "name: 默认任务流程",
        "name: 默认任务流程 COPY",
        1,
    )
    create_response = client.post(
        "/workflows",
        json={"yaml_text": yaml_text, "is_active": True},
    )
    assert create_response.status_code == 201
    assert create_response.json()["is_builtin"] is False
    assert create_response.json()["can_delete"] is True
    save_draft_response = client.put(
        "/workflows/default_builtin_copy/draft",
        json={"yaml_text": yaml_text},
    )
    assert save_draft_response.status_code == 200

    delete_response = client.delete("/workflows/default_builtin_copy")

    assert delete_response.status_code == 204
    list_response = client.get("/workflows?workflow_id=default_builtin_copy")
    assert list_response.status_code == 200
    assert list_response.json() == []
    detail_response = client.get("/workflows/default_builtin_copy")
    assert detail_response.status_code == 404


def test_workflow_api_rejects_deleting_builtin_workflow(sqlite_path):
    client = build_client(sqlite_path)
    assert client.get("/workflows").status_code == 200

    response = client.delete("/workflows/default_builtin")

    assert response.status_code == 403
    assert "Built-in workflow cannot be deleted" in response.json()["detail"]


def test_workflow_api_deletes_workflow_with_runs(sqlite_path):
    client = build_client(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8").replace(
        "id: default_builtin",
        "id: default_builtin_copy",
        1,
    ).replace(
        "name: 默认任务流程",
        "name: 默认任务流程 COPY",
        1,
    )
    create_response = client.post(
        "/workflows",
        json={"yaml_text": yaml_text, "is_active": True},
    )
    assert create_response.status_code == 201
    project = client.post(
        "/projects",
        json={"name": "Copied Workflow Project", "repo_path": "/repo/copied-workflow"},
    ).json()
    task_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={
            "title": "Copied workflow",
            "description": "Run copied workflow",
            "workflow_id": "default_builtin_copy",
            "workflow_version": 1,
        },
    )
    assert task_response.status_code == 201
    start_response = client.post(f"/tasks/{task_response.json()['id']}/start")
    assert start_response.status_code == 200

    delete_response = client.delete("/workflows/default_builtin_copy")

    assert delete_response.status_code == 204
    list_response = client.get("/workflows?workflow_id=default_builtin_copy")
    assert list_response.status_code == 200
    assert list_response.json() == []
    task_detail_response = client.get(f"/tasks/{task_response.json()['id']}")
    assert task_detail_response.status_code == 200
    assert task_detail_response.json()["task"]["workflow_definition_id"] == "default_builtin_copy"


def test_workflow_draft_validate_and_publish_api(sqlite_path):
    client = build_client(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    draft_text = yaml_text.replace("version: 1", "version: 2", 1).replace(
        "默认任务流程",
        "Editable draft workflow",
    )

    save_response = client.put(
        "/workflows/default_builtin/draft",
        json={"yaml_text": draft_text},
    )
    assert save_response.status_code == 200
    assert save_response.json()["workflow_id"] == "default_builtin"
    assert "Editable draft workflow" in save_response.json()["yaml_text"]

    editable_response = client.get("/workflows/default_builtin")
    assert editable_response.status_code == 200
    assert editable_response.json()["draft"]["workflow_id"] == "default_builtin"

    validate_response = client.post("/workflows/default_builtin/validate", json={})
    assert validate_response.status_code == 200
    assert validate_response.json()["valid"] is True
    assert validate_response.json()["workflow_version"] == "2"

    mismatch_response = client.put(
        "/workflows/other/draft",
        json={"yaml_text": draft_text},
    )
    assert mismatch_response.status_code == 422

    invalid_draft = draft_text.replace("name: Editable draft workflow", "")
    invalid_save_response = client.put(
        "/workflows/default_builtin/draft",
        json={"yaml_text": invalid_draft},
    )
    assert invalid_save_response.status_code == 200
    invalid_validate_response = client.post("/workflows/default_builtin/validate", json={})
    assert invalid_validate_response.status_code == 200
    assert invalid_validate_response.json()["valid"] is False

    client.put("/workflows/default_builtin/draft", json={"yaml_text": draft_text})
    publish_response = client.post("/workflows/default_builtin/publish")
    assert publish_response.status_code == 200
    published = publish_response.json()
    assert published["id"] == "default_builtin"
    assert published["version"] == "2"
    assert published["name"] == "Editable draft workflow"
    assert published["is_active"] is True

    after_publish = client.get("/workflows/default_builtin")
    assert after_publish.status_code == 200
    assert after_publish.json()["active_version"] == "2"
    assert after_publish.json()["active"]["name"] == "Editable draft workflow"
    assert after_publish.json()["draft"] is None


def test_workflow_publish_same_version_draft_bumps_version(sqlite_path):
    client = build_client(sqlite_path)
    assert client.get("/workflows").status_code == 200
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    changed_same_version = yaml_text.replace(
        "  version: 1",
        "  version: 1\n  description: Changed same-version workflow",
        1,
    ).replace(
        "name: 默认任务流程",
        "name: Renamed same-version workflow",
        1,
    )

    save_response = client.put(
        "/workflows/default_builtin/draft",
        json={"yaml_text": changed_same_version},
    )
    publish_response = client.post("/workflows/default_builtin/publish")

    assert save_response.status_code == 200
    assert publish_response.status_code == 200
    published = publish_response.json()
    assert published["id"] == "default_builtin"
    assert published["version"] == "2"
    assert published["name"] == "Renamed same-version workflow"
    assert published["description"] == "Changed same-version workflow"
    assert published["normalized_json"]["metadata"]["name"] == "Renamed same-version workflow"
    assert published["normalized_json"]["metadata"]["version"] == 2


def test_global_task_collection_routes_require_project_scope(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Scoped", "repo_path": "D:/scoped"},
    ).json()

    create_response = client.post(
        "/tasks",
        json={"title": "Global", "description": "No project path"},
    )
    list_response = client.get("/tasks")
    missing_project_response = client.get("/tasks?project_id=missing")
    scoped_response = client.get(f"/tasks?project_id={project['id']}")

    assert create_response.status_code == 400
    assert create_response.json() == {
        "detail": "Task creation requires a project. Use /projects/{project_id}/tasks."
    }
    assert list_response.status_code == 400
    assert list_response.json() == {
        "detail": "Task listing requires project_id. Use /projects/{project_id}/tasks."
    }
    assert missing_project_response.status_code == 404
    assert scoped_response.status_code == 200
    assert scoped_response.json() == []


def test_project_task_api_accepts_workflow_selection(sqlite_path):
    client = build_client(sqlite_path)
    project = client.post(
        "/projects",
        json={"name": "Demo", "repo_path": "D:/demo"},
    ).json()

    response = client.post(
        f"/projects/{project['id']}/tasks",
        json={
            "title": "Static task",
            "description": "Generate files",
            "workflow_id": "static_file_generation",
            "workflow_version": 1,
        },
    )

    assert response.status_code == 201
    task = response.json()
    assert task["workflow_definition_id"] == "static_file_generation"
    assert task["workflow_definition_version"] == "1"
    assert task["workflow_definition_sha256"].startswith("sha256:")

    missing = client.post(
        f"/projects/{project['id']}/tasks",
        json={
            "title": "Missing workflow",
            "description": "No such workflow",
            "workflow_id": "missing",
        },
    )
    assert missing.status_code == 404


def test_task_api_cancel_running_task_cancels_temporal_and_marks_cancelled(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    _project, task = create_project_task(client)
    start_response = client.post(f"/tasks/{task['id']}/start")
    assert start_response.status_code == 200
    repository = TaskRepository(sqlite_path)
    repository.update_task_status(task["id"], TASK_STATUS_RUNNING)

    response = client.post(f"/tasks/{task['id']}/cancel", json={"reason": "operator stop"})

    assert response.status_code == 200
    assert response.json() == {
        "task_id": task["id"],
        "workflow_id": f"task-{task['id']}",
        "workflow_run_id": "fake-run-id",
        "status": TASK_STATUS_CANCELLED,
    }
    assert temporal_client.handles[f"task-{task['id']}"].cancelled is True
    assert repository.get_task(task["id"]).status == TASK_STATUS_CANCELLED


def test_task_api_cancel_created_task_returns_conflict(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    _project, task = create_project_task(client)

    response = client.post(f"/tasks/{task['id']}/cancel")

    assert response.status_code == 409
    assert response.json()["detail"] == "Task is not cancellable"


def test_task_api_cancel_missing_task_returns_404(sqlite_path):
    client = build_client(sqlite_path)

    response = client.post("/tasks/missing/cancel")

    assert response.status_code == 404



def test_task_api_create_list_get_and_start(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)

    project, task = create_project_task(client)
    assert task["status"] == "CREATED"
    assert task["project_id"] == project["id"]

    list_response = client.get(f"/tasks?project_id={project['id']}")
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
    assert len(temporal_client.calls) == 1
    args, kwargs = temporal_client.calls[0]
    assert args == (TaskWorkflow.run, task["id"])
    assert kwargs == {
        "id": f"task-{task['id']}",
        "task_queue": Settings(sqlite_path=sqlite_path).temporal_task_queue,
    }

    started_detail = client.get(f"/tasks/{task['id']}")
    assert started_detail.status_code == 200
    body = started_detail.json()
    assert body["task"]["status"] == "QUEUED"
    assert body["task"]["workflow_id"] == f"task-{task['id']}"
    assert body["task"]["workflow_run_id"] == "fake-run-id"
    assert body["events"][-1]["type"] == "WORKFLOW_STARTED"
    assert body["events"][-1]["payload"] == {
        "workflow_id": f"task-{task['id']}",
        "workflow_run_id": "fake-run-id",
    }


def test_project_tasks_batch_start_starts_selected_created_tasks(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    project, first = create_project_task(client, title="Batch One")
    second_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Batch Two", "description": "Second selected task"},
    )
    assert second_response.status_code == 201
    second = second_response.json()

    response = client.post(
        f"/projects/{project['id']}/tasks/start",
        json={"taskIds": [first["id"], second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["projectId"] == project["id"]
    assert body["requestedTaskIds"] == [first["id"], second["id"]]
    assert body["startedTaskIds"] == [first["id"], second["id"]]
    assert body["failed"] == []
    assert body["counts"] == {"requested": 2, "started": 2, "failed": 0}
    assert len(temporal_client.calls) == 2
    for task_id, call in zip(body["startedTaskIds"], temporal_client.calls, strict=True):
        args, kwargs = call
        assert args == (TaskWorkflow.run, task_id)
        assert kwargs["id"] == f"task-{task_id}"
        assert TaskRepository(sqlite_path).get_task(task_id).status == TASK_STATUS_QUEUED



def test_project_tasks_batch_start_reports_partial_conflicts(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    project, first = create_project_task(client, title="Batch Partial")
    second_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Already queued", "description": "Cannot start again"},
    )
    assert second_response.status_code == 201
    second = second_response.json()
    TaskRepository(sqlite_path).update_task_status(second["id"], TASK_STATUS_QUEUED)

    response = client.post(
        f"/projects/{project['id']}/tasks/start",
        json={"taskIds": [first["id"], second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["startedTaskIds"] == [first["id"]]
    assert body["counts"] == {"requested": 2, "started": 1, "failed": 1}
    assert body["failed"] == [
        {
            "taskId": second["id"],
            "code": "conflict",
            "statusCode": 409,
            "message": "Task is already started",
        }
    ]
    assert len(temporal_client.calls) == 1



def test_project_tasks_batch_start_rejects_cross_project_task(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    first_project, first = create_project_task(client, title="Batch Scope A")
    _, second = create_project_task(client, title="Batch Scope B")

    response = client.post(
        f"/projects/{first_project['id']}/tasks/start",
        json={"taskIds": [first["id"], second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["startedTaskIds"] == [first["id"]]
    assert body["failed"] == [
        {
            "taskId": second["id"],
            "code": "not_in_project",
            "statusCode": 404,
            "message": "Task not found in project",
        }
    ]
    assert len(temporal_client.calls) == 1
    assert TaskRepository(sqlite_path).get_task(second["id"]).status == TASK_STATUS_CREATED



def test_project_tasks_batch_start_empty_task_ids_returns_422(sqlite_path):
    client = build_client(sqlite_path)
    project, _ = create_project_task(client, title="Batch Empty")

    response = client.post(
        f"/projects/{project['id']}/tasks/start",
        json={"taskIds": []},
    )

    assert response.status_code == 422



def test_project_tasks_batch_delete_deletes_selected_created_tasks(sqlite_path):
    client = build_client(sqlite_path)
    project, first = create_project_task(client, title="Delete Batch One")
    second_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Delete Batch Two", "description": "Second selected task"},
    )
    assert second_response.status_code == 201
    second = second_response.json()

    response = client.post(
        f"/projects/{project['id']}/tasks/delete",
        json={"taskIds": [first["id"], second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["projectId"] == project["id"]
    assert body["requestedTaskIds"] == [first["id"], second["id"]]
    assert body["deletedTaskIds"] == [first["id"], second["id"]]
    assert body["failed"] == []
    assert body["counts"] == {"requested": 2, "deleted": 2, "failed": 0}
    assert TaskRepository(sqlite_path).get_task(first["id"]) is None
    assert TaskRepository(sqlite_path).get_task(second["id"]) is None



def test_project_tasks_batch_delete_reports_partial_conflicts(sqlite_path):
    client = build_client(sqlite_path)
    project, first = create_project_task(client, title="Delete Partial")
    second_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Already queued", "description": "Cannot delete after start"},
    )
    assert second_response.status_code == 201
    second = second_response.json()
    TaskRepository(sqlite_path).update_task_status(second["id"], TASK_STATUS_QUEUED)

    response = client.post(
        f"/projects/{project['id']}/tasks/delete",
        json={"taskIds": [first["id"], second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["deletedTaskIds"] == [first["id"]]
    assert body["counts"] == {"requested": 2, "deleted": 1, "failed": 1}
    assert body["failed"] == [
        {
            "taskId": second["id"],
            "code": "conflict",
            "statusCode": 409,
            "message": "Only CREATED tasks with no workflow execution can be deleted",
        }
    ]
    assert TaskRepository(sqlite_path).get_task(first["id"]) is None
    assert TaskRepository(sqlite_path).get_task(second["id"]).status == TASK_STATUS_QUEUED



def test_project_tasks_batch_delete_rejects_cross_project_task(sqlite_path):
    client = build_client(sqlite_path)
    first_project, first = create_project_task(client, title="Delete Scope A")
    _, second = create_project_task(client, title="Delete Scope B")

    response = client.post(
        f"/projects/{first_project['id']}/tasks/delete",
        json={"taskIds": [first["id"], second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["deletedTaskIds"] == [first["id"]]
    assert body["failed"] == [
        {
            "taskId": second["id"],
            "code": "not_in_project",
            "statusCode": 404,
            "message": "Task not found in project",
        }
    ]
    assert TaskRepository(sqlite_path).get_task(first["id"]) is None
    assert TaskRepository(sqlite_path).get_task(second["id"]).status == TASK_STATUS_CREATED



def test_project_tasks_batch_delete_reports_missing_task(sqlite_path):
    client = build_client(sqlite_path)
    project, task = create_project_task(client, title="Delete Missing")

    response = client.post(
        f"/projects/{project['id']}/tasks/delete",
        json={"taskIds": [task["id"], "missing-task"]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["deletedTaskIds"] == [task["id"]]
    assert body["counts"] == {"requested": 2, "deleted": 1, "failed": 1}
    assert body["failed"] == [
        {
            "taskId": "missing-task",
            "code": "not_found",
            "statusCode": 404,
            "message": "Task not found",
        }
    ]
    assert TaskRepository(sqlite_path).get_task(task["id"]) is None



def test_project_tasks_batch_delete_empty_task_ids_returns_422(sqlite_path):
    client = build_client(sqlite_path)
    project, _ = create_project_task(client, title="Delete Empty")

    response = client.post(
        f"/projects/{project['id']}/tasks/delete",
        json={"taskIds": []},
    )

    assert response.status_code == 422



def test_project_tasks_batch_delete_deduplicates_task_ids(sqlite_path):
    client = build_client(sqlite_path)
    project, first = create_project_task(client, title="Delete Dedup One")
    second_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Delete Dedup Two", "description": "Second selected task"},
    )
    assert second_response.status_code == 201
    second = second_response.json()

    response = client.post(
        f"/projects/{project['id']}/tasks/delete",
        json={"taskIds": [first["id"], first["id"], second["id"]]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["requestedTaskIds"] == [first["id"], second["id"]]
    assert body["deletedTaskIds"] == [first["id"], second["id"]]
    assert body["counts"] == {"requested": 2, "deleted": 2, "failed": 0}



def test_task_api_deletes_created_task(sqlite_path):
    client = build_client(sqlite_path)
    project, task = create_project_task(client)

    delete_response = client.delete(f"/tasks/{task['id']}")

    assert delete_response.status_code == 204
    assert client.get(f"/tasks/{task['id']}").status_code == 404
    list_response = client.get(f"/projects/{project['id']}/tasks")
    assert list_response.status_code == 200
    assert [item["id"] for item in list_response.json()] == []


def test_task_api_delete_started_task_returns_409(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    _, task = create_project_task(client)
    assert client.post(f"/tasks/{task['id']}/start").status_code == 200

    delete_response = client.delete(f"/tasks/{task['id']}")

    assert delete_response.status_code == 409
    assert delete_response.json() == {
        "detail": "Only CREATED tasks with no workflow execution can be deleted"
    }
    detail_response = client.get(f"/tasks/{task['id']}")
    assert detail_response.status_code == 200
    assert detail_response.json()["task"]["status"] == TASK_STATUS_QUEUED


def test_task_api_second_start_does_not_start_second_workflow(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    _, task = create_project_task(client)

    first_start_response = client.post(f"/tasks/{task['id']}/start")
    second_start_response = client.post(f"/tasks/{task['id']}/start")

    assert first_start_response.status_code == 200
    assert second_start_response.status_code == 409
    assert len(temporal_client.calls) == 1
    detail = TaskRepository(sqlite_path).get_task_detail(task["id"])
    assert detail is not None
    assert detail.task.status == TASK_STATUS_QUEUED
    assert detail.task.workflow_id == f"task-{task['id']}"
    assert detail.task.workflow_run_id == "fake-run-id"
    assert [event.type for event in detail.events].count("WORKFLOW_STARTED") == 1


@pytest.mark.parametrize(
    "task_status",
    [TASK_STATUS_QUEUED, TASK_STATUS_RUNNING, TASK_STATUS_SUCCEEDED],
)
def test_task_api_start_rejects_non_startable_statuses(sqlite_path, task_status):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Already in progress")
    repository.update_task_status(task.id, task_status)

    response = client.post(f"/tasks/{task.id}/start")

    assert response.status_code == 409
    assert len(temporal_client.calls) == 0
    assert workflow_started_events(sqlite_path, task.id) == []


def test_task_api_failed_task_with_workflow_metadata_rejects_restart(sqlite_path):
    temporal_client = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Failed after starting")
    repository.set_workflow_metadata(
        task.id,
        workflow_id=f"task-{task.id}",
        workflow_run_id="old-run-id",
        status=TASK_STATUS_FAILED,
    )

    response = client.post(f"/tasks/{task.id}/start")

    assert response.status_code == 409
    assert len(temporal_client.calls) == 0
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_FAILED
    assert detail.task.workflow_id == f"task-{task.id}"
    assert detail.task.workflow_run_id == "old-run-id"


def test_task_api_workflow_already_started_keeps_prepared_start_intent(
    sqlite_path,
    monkeypatch,
):
    class FakeWorkflowAlreadyStartedError(Exception):
        pass

    monkeypatch.setattr(
        task_starter,
        "WorkflowAlreadyStartedError",
        FakeWorkflowAlreadyStartedError,
    )
    temporal_client = RecordingTemporalClient(exc=FakeWorkflowAlreadyStartedError())
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    _, task = create_project_task(client)

    response = client.post(f"/tasks/{task['id']}/start")

    assert response.status_code == 200
    assert response.json() == {
        "task_id": task["id"],
        "workflow_id": f"task-{task['id']}",
        "status": TASK_STATUS_QUEUED,
    }
    assert len(temporal_client.calls) == 1
    detail = TaskRepository(sqlite_path).get_task_detail(task["id"])
    assert detail is not None
    assert detail.task.status == TASK_STATUS_QUEUED
    assert detail.task.workflow_id == f"task-{task['id']}"
    assert detail.task.workflow_run_id is None
    assert [event.type for event in detail.events][-3:] == [
        "WORKFLOW_START_REQUESTED",
        "WORKFLOW_ALREADY_STARTED",
        "WORKFLOW_STARTED",
    ]


def test_task_api_start_workflow_failure_records_failed_start_intent(
    sqlite_path,
):
    temporal_client = RecordingTemporalClient(exc=RuntimeError("Temporal unavailable"))
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal_client)
    _, task = create_project_task(client)

    response = client.post(f"/tasks/{task['id']}/start")

    assert response.status_code == 503
    assert response.json() == {"detail": "Failed to start Temporal workflow: Temporal unavailable"}
    assert len(temporal_client.calls) == 1
    detail = TaskRepository(sqlite_path).get_task_detail(task["id"])
    assert detail is not None
    assert detail.task.status == TASK_STATUS_RETRY_LATER
    assert detail.task.workflow_id == f"task-{task['id']}"
    assert detail.task.workflow_run_id is None
    assert detail.workflow_runs[0].status == WORKFLOW_RUN_RETRY_LATER
    assert [event.type for event in detail.events][-2:] == [
        "WORKFLOW_START_REQUESTED",
        "WORKFLOW_START_FAILED",
    ]


def test_task_api_detail_returns_persisted_artifacts(sqlite_path):
    client = build_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Persist artifact metadata")
    artifact = repository.create_artifact(
        task.id,
        "EXPLORE_REPORT",
        "Explore report",
        {
            "schema_version": 1,
            "stage": "EXPLORE",
            "stage_status": "COMPLETED",
            "summary": "Explored the task",
        },
        idempotency_key="artifact:demo:explore",
    )

    response = client.get(f"/tasks/{task.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["artifacts"] == [
        {
            "id": artifact.id,
            "type": "EXPLORE_REPORT",
            "name": "Explore report",
            "payload": {
                "schema_version": 1,
                "stage": "EXPLORE",
                "stage_status": "COMPLETED",
                "summary": "Explored the task",
            },
            "workflow_run_id": None,
            "node_run_id": None,
            "idempotency_key": "artifact:demo:explore",
            "created_at": artifact.created_at,
        }
    ]
    artifact_event = body["events"][-1]
    assert artifact_event["type"] == "ARTIFACT_CREATED"
    assert artifact_event["payload"] == {
        "artifact_id": artifact.id,
        "type": "EXPLORE_REPORT",
        "name": "Explore report",
        "schema_version": 1,
        "stage": "EXPLORE",
        "stage_status": "COMPLETED",
    }


def test_task_api_status_filter(sqlite_path):
    client = build_client(sqlite_path)

    project, queued_task = create_project_task(
        client,
        title="Queued",
        description="Start this task",
    )
    created_task_response = client.post(
        f"/projects/{project['id']}/tasks",
        json={"title": "Created", "description": "Keep this task created"},
    )
    assert created_task_response.status_code == 201
    created_task = created_task_response.json()
    start_response = client.post(f"/tasks/{queued_task['id']}/start")
    assert start_response.status_code == 200

    queued_response = client.get(f"/tasks?project_id={project['id']}&status=QUEUED")
    created_response = client.get(f"/tasks?project_id={project['id']}&status=CREATED")
    unscoped_response = client.get("/tasks?status=CREATED")

    assert queued_response.status_code == 200
    assert created_response.status_code == 200
    assert unscoped_response.status_code == 400
    assert [task["id"] for task in queued_response.json()] == [queued_task["id"]]
    assert [task["id"] for task in created_response.json()] == [created_task["id"]]


def test_task_api_filters_by_work_item(sqlite_path):
    client = build_client(sqlite_path, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Task WorkItem Filter", "repo_path": "/repo/task-work-item-filter"},
    ).json()
    other_project = client.post(
        "/projects",
        json={"name": "Other Task WorkItem Filter", "repo_path": "/repo/other-task-work-item-filter"},
    ).json()

    def materialize_work_item(project_id: str, title: str) -> tuple[dict, list[str]]:
        work_item = client.post(
            f"/projects/{project_id}/work-items",
            json={"title": title, "description": f"Materialize {title}"},
        ).json()
        detail = client.post(
            f"/projects/{project_id}/work-items/{work_item['id']}/plans/generate"
        ).json()
        plan_id = detail["plan"]["id"]
        assert client.post(
            f"/projects/{project_id}/work-items/{work_item['id']}/plans/{plan_id}/approve",
            json={"decided_by": "api-test"},
        ).status_code == 200
        materialized = client.post(
            f"/projects/{project_id}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
        ).json()
        return work_item, materialized["task_ids"]

    first_work_item, first_task_ids = materialize_work_item(project["id"], "First WorkItem")
    second_work_item, second_task_ids = materialize_work_item(project["id"], "Second WorkItem")
    other_work_item, _ = materialize_work_item(other_project["id"], "Other WorkItem")
    TaskRepository(sqlite_path).update_task_status(first_task_ids[0], TASK_STATUS_RUNNING)

    project_response = client.get(
        f"/projects/{project['id']}/tasks?work_item_id={first_work_item['id']}"
    )
    global_response = client.get(
        f"/tasks?project_id={project['id']}&work_item_id={first_work_item['id']}"
    )
    running_response = client.get(
        f"/projects/{project['id']}/tasks?work_item_id={first_work_item['id']}&status={TASK_STATUS_RUNNING}"
    )
    second_created_response = client.get(
        f"/projects/{project['id']}/tasks?work_item_id={second_work_item['id']}&status={TASK_STATUS_CREATED}"
    )
    cross_project_response = client.get(
        f"/projects/{project['id']}/tasks?work_item_id={other_work_item['id']}"
    )

    assert project_response.status_code == 200
    assert global_response.status_code == 200
    assert running_response.status_code == 200
    assert second_created_response.status_code == 200
    assert cross_project_response.status_code == 404
    assert {task["id"] for task in project_response.json()} == set(first_task_ids)
    assert {task["id"] for task in global_response.json()} == set(first_task_ids)
    assert [task["id"] for task in running_response.json()] == [first_task_ids[0]]
    assert {task["id"] for task in second_created_response.json()} == set(second_task_ids)


def test_task_api_missing_task_returns_404(sqlite_path):
    client = build_client(sqlite_path)

    assert client.get("/tasks/missing").status_code == 404
    assert client.delete("/tasks/missing").status_code == 404
    assert client.post("/tasks/missing/start").status_code == 404


async def test_task_api_temporal_connect_failure_returns_503(sqlite_path, monkeypatch):
    async def fail_connect(*args, **kwargs):
        raise RuntimeError("Temporal unavailable")

    monkeypatch.setattr(temporal_client_module.Client, "connect", fail_connect)
    client = build_client(sqlite_path, override_temporal=False)
    _, task = create_project_task(client)

    start_response = client.post(f"/tasks/{task['id']}/start")

    assert start_response.status_code == 503
    assert start_response.json() == {
        "detail": "Failed to connect to Temporal server: Temporal unavailable"
    }

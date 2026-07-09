import json

from app.graph import task_graph
from app.graph.task_graph import run_task_graph

SUCCESS_PAYLOAD = {
    "command": "python -m pytest",
    "argv": ["python", "-m", "pytest"],
    "cwd": "/repo",
    "stdout": "1 passed",
    "stderr": "",
    "exit_code": 0,
    "passed": True,
    "duration_ms": 12.3,
    "timed_out": False,
}


FAILURE_PAYLOAD = {
    "command": "python -m pytest",
    "argv": ["python", "-m", "pytest"],
    "cwd": "/repo",
    "stdout": "",
    "stderr": "1 failed",
    "exit_code": 1,
    "passed": False,
    "duration_ms": 12.3,
    "timed_out": False,
}


def test_graph_returns_succeeded_with_real_verify_payload(monkeypatch):
    monkeypatch.setattr(task_graph, "run_verification_command", lambda: SUCCESS_PAYLOAD)

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
    )

    assert result.status == "SUCCEEDED"
    assert [artifact.type for artifact in result.artifacts] == [
        "INTAKE_SUMMARY",
        "EXPLORE_REPORT",
        "IMPLEMENT_PLAN",
        "VERIFY_RESULT",
        "DELIVERY_REPORT",
    ]
    assert [artifact.stage for artifact in result.artifacts] == [
        "INTAKE",
        "EXPLORE",
        "PLAN",
        "VERIFY",
        "DELIVER",
    ]
    assert [artifact.sequence for artifact in result.artifacts] == [1, 2, 3, 4, 5]
    verify_artifact = result.artifacts[3]
    for key, value in SUCCESS_PAYLOAD.items():
        assert verify_artifact.payload[key] == value
    assert verify_artifact.stage_status == "COMPLETED"
    assert verify_artifact.payload["stage_status"] == "COMPLETED"
    assert result.artifacts[-1].payload["status"] == "SUCCEEDED"
    assert result.artifacts[-1].payload["task_status"] == "SUCCEEDED"
    for artifact in result.artifacts:
        assert artifact.schema_version == 1
        assert artifact.payload["schema_version"] == 1
        assert artifact.payload["stage"] == artifact.stage
        assert artifact.payload["ui"]["preview_fields"]
        json.dumps(artifact.payload)


def test_graph_returns_failed_when_verify_fails(monkeypatch):
    monkeypatch.setattr(task_graph, "run_verification_command", lambda: FAILURE_PAYLOAD)

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
    )

    assert result.status == "FAILED"
    assert result.artifacts[3].type == "VERIFY_RESULT"
    assert result.artifacts[3].stage == "VERIFY"
    assert result.artifacts[3].stage_status == "FAILED"
    assert result.artifacts[3].payload["stdout"] == ""
    assert result.artifacts[3].payload["stderr"] == "1 failed"
    assert result.artifacts[3].payload["exit_code"] == 1
    assert result.artifacts[3].payload["passed"] is False
    assert result.artifacts[3].payload["stage_status"] == "FAILED"
    assert result.artifacts[-1].stage == "DELIVER"
    assert result.artifacts[-1].payload["status"] == "FAILED"
    assert result.artifacts[-1].payload["task_status"] == "FAILED"

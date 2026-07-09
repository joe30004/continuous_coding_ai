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
    verify_artifact = result.artifacts[3]
    assert verify_artifact.payload == SUCCESS_PAYLOAD
    assert result.artifacts[-1].payload["status"] == "SUCCEEDED"
    for artifact in result.artifacts:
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
    assert result.artifacts[3].payload["stdout"] == ""
    assert result.artifacts[3].payload["stderr"] == "1 failed"
    assert result.artifacts[3].payload["exit_code"] == 1
    assert result.artifacts[3].payload["passed"] is False
    assert result.artifacts[-1].payload["status"] == "FAILED"

import json
import subprocess

import pytest

from app.graph import task_graph
from app.graph.task_graph import GraphCallbacks, GraphStepEvent, run_task_graph
from app.platform_nodes.builtins import platform
from app.workflows.loader import load_workflow_yaml_text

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


PROJECT_CONTEXT = {
    "id": "project-1",
    "name": "Task Manager",
    "repo_path": "/repo/project",
    "default_branch": "main",
    "verify_command": "python -m pytest",
    "verify_timeout_seconds": 600.0,
}


def test_graph_stops_at_human_gate_before_deliver():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: human-gate-test
  version: 1
  name: Human Gate Test
spec:
  entrypoint: intake
  nodes:
    - id: intake
      uses: builtin:intake
    - id: gate
      uses: builtin:human_gate
      needs: [intake]
      with:
        gate_type: requirement_confirmation
        title: Confirm requirements
        prompt: Confirm requirements?
    - id: deliver
      uses: builtin:deliver
      needs: [gate]
"""
    )

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        workflow=workflow,
    )

    assert result.status == "WAITING_FOR_APPROVAL"
    assert [artifact.type for artifact in result.artifacts] == [
        "INTAKE_SUMMARY",
        "HUMAN_GATE_REQUEST",
    ]


def test_graph_resumes_after_human_gate_and_delivers():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: human-gate-test
  version: 1
  name: Human Gate Test
spec:
  entrypoint: intake
  nodes:
    - id: intake
      uses: builtin:intake
    - id: gate
      uses: builtin:human_gate
      needs: [intake]
      with:
        gate_type: requirement_confirmation
        title: Confirm requirements
        prompt: Confirm requirements?
    - id: deliver
      uses: builtin:deliver
      needs: [gate]
"""
    )

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        workflow=workflow,
        entrypoint="deliver",
        initial_status="SUCCEEDED",
        initial_artifacts=[
            {
                "schema_version": 1,
                "stage": "INTAKE",
                "stage_status": "COMPLETED",
                "sequence": 1,
                "type": "INTAKE_SUMMARY",
                "name": "Intake summary",
                "payload": {"summary": "Captured task requirement."},
            },
            {
                "schema_version": 1,
                "stage": "PLAN",
                "stage_status": "COMPLETED",
                "sequence": 2,
                "type": "HUMAN_GATE_REQUEST",
                "name": "Confirm requirements",
                "payload": {"summary": "Human gate requested."},
            },
        ],
    )

    assert result.status == "SUCCEEDED"
    assert [artifact.type for artifact in result.artifacts] == [
        "INTAKE_SUMMARY",
        "HUMAN_GATE_REQUEST",
        "DELIVERY_REPORT",
    ]
    assert result.artifacts[-1].payload["task_status"] == "SUCCEEDED"


def test_pr_delivery_workflow_creates_pr_and_delivers(tmp_path, monkeypatch):
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: pr-delivery-test
  version: 1
  name: PR Delivery Test
spec:
  entrypoint: create_pr
  permissions:
    commands:
      allow:
        - argv: ["git"]
        - argv: ["gh"]
  nodes:
    - id: create_pr
      uses: builtin:create_pr
      with:
        cwd: "{{ project.repo_path }}"
        base_branch: "{{ project.default_branch }}"
    - id: deliver
      uses: builtin:deliver
      needs: [create_pr]
"""
    )

    def fake_run(argv, **kwargs):
        if argv[:3] == ["git", "branch", "--show-current"]:
            return subprocess.CompletedProcess(argv, 0, stdout="feature/task\n", stderr="")
        if argv[:3] == ["gh", "pr", "create"]:
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout="https://github.com/example/repo/pull/12\n",
                stderr="",
            )
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="unexpected")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        project={"repo_path": str(tmp_path), "default_branch": "main"},
        workflow=workflow,
        initial_artifacts=[
            {
                "sequence": 1,
                "stage": "VERIFY",
                "stage_status": "COMPLETED",
                "type": "DIFF_REVIEW_PACKAGE",
                "name": "Diff review package",
                "payload": {
                    "summary": "Prepared diff review package.",
                    "changed_files": ["app/demo.py"],
                    "test_results": {"status": "SUCCEEDED"},
                },
            }
        ],
    )

    assert result.status == "SUCCEEDED"
    assert [artifact.type for artifact in result.artifacts] == [
        "DIFF_REVIEW_PACKAGE",
        "PR_RESULT",
        "DELIVERY_REPORT",
    ]
    assert result.artifacts[1].payload["pr_url"] == "https://github.com/example/repo/pull/12"


def test_delivery_report_workflow_generates_rich_report(tmp_path):
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: delivery-report-test
  version: 1
  name: Delivery Report Test
spec:
  entrypoint: build_delivery_report
  nodes:
    - id: build_delivery_report
      uses: builtin:delivery_report
"""
    )

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        project={
            "repo_path": str(tmp_path),
            "default_branch": "main",
            "human_gate_decisions": [
                {"gate_type": "diff_review", "decision": "APPROVED", "decided_by": "alice"}
            ],
        },
        workflow=workflow,
        initial_artifacts=[
            {
                "sequence": 1,
                "stage": "PLAN",
                "stage_status": "COMPLETED",
                "type": "REQUIREMENT_PACKAGE",
                "name": "Requirement package",
                "payload": {"package": "Ship the feature"},
            },
            {
                "sequence": 2,
                "stage": "PLAN",
                "stage_status": "COMPLETED",
                "type": "IMPLEMENTATION_PLAN",
                "name": "Implementation plan",
                "payload": {"plan": "Build it safely"},
            },
            {
                "sequence": 3,
                "stage": "IMPLEMENT",
                "stage_status": "COMPLETED",
                "type": "DIFF_SUMMARY",
                "name": "Diff summary",
                "payload": {"changed_files": ["app/demo.py"]},
            },
            {
                "sequence": 4,
                "stage": "VERIFY",
                "stage_status": "COMPLETED",
                "type": "VERIFY_RESULT",
                "name": "Verify result",
                "payload": {"passed": True, "accepted": True, "stage_status": "COMPLETED"},
            },
            {
                "sequence": 5,
                "stage": "VERIFY",
                "stage_status": "COMPLETED",
                "type": "DIFF_REVIEW_PACKAGE",
                "name": "Diff review package",
                "payload": {"changed_files": ["app/demo.py"], "recommendation": "approve_for_pr"},
            },
        ],
    )

    assert result.status == "SUCCEEDED"
    payload = result.artifacts[-1].payload
    assert result.artifacts[-1].type == "DELIVERY_REPORT"
    assert payload["requirement_summary"] == "Ship the feature"
    assert payload["implementation_summary"] == "Build it safely"
    assert payload["changed_files"] == ["app/demo.py"]
    assert payload["human_gate_decisions"][0]["gate_type"] == "diff_review"



def test_pr_delivery_workflow_stops_on_pr_failure(tmp_path, monkeypatch):
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: pr-delivery-failure-test
  version: 1
  name: PR Delivery Failure Test
spec:
  entrypoint: create_pr
  permissions:
    commands:
      allow:
        - argv: ["gh"]
  nodes:
    - id: create_pr
      uses: builtin:create_pr
      with:
        base_branch: main
        head_branch: feature/task
    - id: deliver
      uses: builtin:deliver
      needs: [create_pr]
"""
    )

    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            1,
            stdout="",
            stderr="branch is not pushed",
        ),
    )

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        project={"repo_path": str(tmp_path), "default_branch": "main"},
        workflow=workflow,
    )

    assert result.status == "FAILED"
    assert [artifact.type for artifact in result.artifacts] == ["PR_RESULT"]
    assert result.artifacts[0].payload["created"] is False
    assert result.artifacts[0].payload["stderr"] == "branch is not pushed"


def test_verification_autofix_workflow_succeeds_and_delivers(tmp_path, monkeypatch):
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: verification-autofix-test
  version: 1
  name: Verification Autofix Test
spec:
  entrypoint: verification_autofix
  permissions:
    commands:
      allow:
        - argv: ["python"]
  nodes:
    - id: verification_autofix
      uses: builtin:verification_autofix
      with:
        argv: ["python", "-m", "pytest"]
    - id: deliver
      uses: builtin:deliver
      needs: [verification_autofix]
"""
    )
    monkeypatch.setattr(
        "app.platform_nodes.builtins.platform.subprocess.run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr=""),
    )

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run verification autofix",
        project={"repo_path": str(tmp_path)},
        workflow=workflow,
    )

    assert result.status == "SUCCEEDED"
    assert [artifact.type for artifact in result.artifacts] == [
        "VERIFY_RESULT",
        "DELIVERY_REPORT",
    ]
    assert result.artifacts[0].payload["node_id"] == "verification_autofix"
    assert result.artifacts[0].payload["node_type"] == "builtin:verification_autofix"


def test_verification_autofix_workflow_failure_waits_for_human_gate(tmp_path, monkeypatch):
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: verification-autofix-test
  version: 1
  name: Verification Autofix Test
spec:
  entrypoint: verification_autofix
  permissions:
    commands:
      allow:
        - argv: ["python"]
  nodes:
    - id: verification_autofix
      uses: builtin:verification_autofix
      with:
        argv: ["python", "-m", "pytest"]
    - id: deliver
      uses: builtin:deliver
      needs: [verification_autofix]
"""
    )
    monkeypatch.setattr(
        "app.platform_nodes.builtins.platform.subprocess.run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, stdout="", stderr="1 failed\n"),
    )

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run verification autofix",
        project={"repo_path": str(tmp_path)},
        workflow=workflow,
    )

    assert result.status == "WAITING_FOR_APPROVAL"
    assert [artifact.type for artifact in result.artifacts] == [
        "VERIFY_RESULT",
        "FAILURE_ANALYSIS",
        "REPAIR_PLAN",
        "FIX_ATTEMPT_LOG",
        "HUMAN_GATE_REQUEST",
    ]
    assert result.artifacts[-1].payload["gate_type"] == "manual_intervention"
    assert all(artifact.payload["node_id"] == "verification_autofix" for artifact in result.artifacts)
    assert all(
        artifact.payload["node_type"] == "builtin:verification_autofix"
        for artifact in result.artifacts
    )


def test_diff_review_workflow_builds_package_then_waits_for_human_gate():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: diff-review-test
  version: 1
  name: Diff Review Test
spec:
  entrypoint: build_diff_review_package
  nodes:
    - id: build_diff_review_package
      uses: builtin:diff_review_package
    - id: diff_review_gate
      uses: builtin:human_gate
      needs: [build_diff_review_package]
      with:
        gate_type: diff_review
        title: Confirm diff
        prompt: Confirm diff review?
        risk_level: high
        display_artifacts:
          - node: build_diff_review_package
            artifact_type: DIFF_REVIEW_PACKAGE
    - id: deliver
      uses: builtin:deliver
      needs: [diff_review_gate]
"""
    )

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run diff review",
        workflow=workflow,
    )

    assert result.status == "WAITING_FOR_APPROVAL"
    assert [artifact.type for artifact in result.artifacts] == [
        "DIFF_REVIEW_PACKAGE",
        "HUMAN_GATE_REQUEST",
    ]
    assert result.artifacts[0].payload["recommendation"] == "manual_review"
    assert result.artifacts[-1].payload["gate_type"] == "diff_review"



def test_graph_returns_succeeded_with_real_verify_payload(monkeypatch):
    captured = {}

    def fake_verify(command=None, *, cwd=None, timeout_seconds=None):
        captured.update({
            "command": command,
            "cwd": cwd,
            "timeout_seconds": timeout_seconds,
        })
        return SUCCESS_PAYLOAD

    monkeypatch.setattr(task_graph, "run_verification_command", fake_verify)

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        project=PROJECT_CONTEXT,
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
    assert captured == {
        "command": "python -m pytest",
        "cwd": "/repo/project",
        "timeout_seconds": 600.0,
    }
    assert result.artifacts[0].payload["project"] == {
        "id": "project-1",
        "name": "Task Manager",
        "repo_path": "/repo/project",
        "default_branch": "main",
    }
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
    monkeypatch.setattr(
        task_graph,
        "run_verification_command",
        lambda *args, **kwargs: FAILURE_PAYLOAD,
    )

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
    assert [artifact.type for artifact in result.artifacts] == [
        "INTAKE_SUMMARY",
        "EXPLORE_REPORT",
        "IMPLEMENT_PLAN",
        "VERIFY_RESULT",
    ]


def test_graph_invokes_callbacks_for_each_node_in_order(monkeypatch):
    monkeypatch.setattr(
        task_graph,
        "run_verification_command",
        lambda *args, **kwargs: SUCCESS_PAYLOAD,
    )
    events = []

    def record_started(event: GraphStepEvent) -> None:
        events.append(("started", event.stage, event.sequence, event.artifact_type))

    def record_completed(artifact) -> None:
        events.append(("completed", artifact.stage, artifact.sequence, artifact.type))

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        callbacks=GraphCallbacks(
            on_step_started=record_started,
            on_artifact_completed=record_completed,
        ),
    )

    assert result.status == "SUCCEEDED"
    assert events == [
        ("started", "INTAKE", 1, "INTAKE_SUMMARY"),
        ("completed", "INTAKE", 1, "INTAKE_SUMMARY"),
        ("started", "EXPLORE", 2, "EXPLORE_REPORT"),
        ("completed", "EXPLORE", 2, "EXPLORE_REPORT"),
        ("started", "PLAN", 3, "IMPLEMENT_PLAN"),
        ("completed", "PLAN", 3, "IMPLEMENT_PLAN"),
        ("started", "VERIFY", 4, "VERIFY_RESULT"),
        ("completed", "VERIFY", 4, "VERIFY_RESULT"),
        ("started", "DELIVER", 5, "DELIVERY_REPORT"),
        ("completed", "DELIVER", 5, "DELIVERY_REPORT"),
    ]


def test_graph_callback_reports_verify_failed_artifact(monkeypatch):
    monkeypatch.setattr(
        task_graph,
        "run_verification_command",
        lambda *args, **kwargs: FAILURE_PAYLOAD,
    )
    completed = []

    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the graph",
        callbacks=GraphCallbacks(on_artifact_completed=completed.append),
    )

    assert result.status == "FAILED"
    verify_artifact = next(
        artifact for artifact in completed if artifact.type == "VERIFY_RESULT"
    )
    assert verify_artifact.stage == "VERIFY"
    assert verify_artifact.stage_status == "FAILED"


def test_graph_callback_reports_node_exception(monkeypatch):
    def fail_explore(state):
        raise RuntimeError("explore failed")

    monkeypatch.setattr(
        task_graph,
        "NODE_DEFINITIONS",
        (
            ("intake", "INTAKE", "INTAKE_SUMMARY", task_graph.intake),
            ("explore", "EXPLORE", "EXPLORE_REPORT", fail_explore),
            ("plan", "PLAN", "IMPLEMENT_PLAN", task_graph.plan),
            ("verify", "VERIFY", "VERIFY_RESULT", task_graph.verify),
            ("deliver", "DELIVER", "DELIVERY_REPORT", task_graph.deliver),
        ),
    )
    failed_events = []

    with pytest.raises(RuntimeError, match="explore failed"):
        run_task_graph(
            task_id="task-1",
            title="Demo task",
            description="Run the graph",
            callbacks=GraphCallbacks(
                on_step_failed=lambda event, exc: failed_events.append((event, exc)),
            ),
        )

    assert len(failed_events) == 1
    event, exc = failed_events[0]
    assert event.stage == "EXPLORE"
    assert event.stage_status == "FAILED"
    assert event.sequence == 2
    assert event.artifact_type == "EXPLORE_REPORT"
    assert str(exc) == "explore failed"

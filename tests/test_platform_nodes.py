import subprocess
from pathlib import Path

import pytest

from app.platform_nodes.builtins import generic, platform


def make_state(tmp_path):
    return {
        "task_id": "task-1",
        "title": "Demo",
        "description": "Generate files",
        "project": {
            "id": "project-1",
            "name": "Demo Project",
            "repo_path": str(tmp_path),
        },
        "current_stage": "START",
        "artifacts": [],
        "status": "RUNNING",
    }


def test_control_nodes_emit_checkpoint_artifacts(tmp_path):
    state = make_state(tmp_path)
    state = platform.noop(state, platform.NoopConfig(), {})
    state = platform.switch(state, platform.SwitchConfig(condition="{{ task.title }}"), {})
    state = platform.join(state, platform.JoinConfig(expected_inputs=["a", "b"]), {})
    state = platform.map_items(state, platform.MapConfig(items=[1, 2, 3]), {})
    state = platform.suspend(state, platform.SuspendConfig(reason="pause"), {})

    assert state["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in state["artifacts"]] == [
        "NOOP_RESULT",
        "SWITCH_RESULT",
        "JOIN_RESULT",
        "MAP_RESULT",
        "SUSPEND_REQUEST",
    ]
    assert state["artifacts"][1]["payload"]["routing_applied"] is False
    assert state["artifacts"][2]["payload"]["fan_in_applied"] is False
    assert state["artifacts"][3]["payload"]["fan_out_applied"] is False
    assert state["artifacts"][4]["payload"]["resume_supported"] is False


def test_manual_approval_fails_until_approved(tmp_path):
    pending = platform.manual_approval(
        make_state(tmp_path),
        platform.ManualApprovalConfig(prompt="Ship?"),
        {},
    )
    approved = platform.manual_approval(
        make_state(tmp_path),
        platform.ManualApprovalConfig(prompt="Ship?", approved=True),
        {},
    )

    assert pending["status"] == "FAILED"
    assert pending["artifacts"][0]["type"] == "MANUAL_APPROVAL_REQUEST"
    assert pending["artifacts"][0]["payload"]["approved"] is False
    assert approved["status"] == "SUCCEEDED"
    assert approved["artifacts"][0]["payload"]["approved"] is True


@pytest.mark.parametrize(
    ("gate_type", "node_id", "artifact_type"),
    [
        ("requirement_confirmation", "requirement_breakdown", "REQUIREMENT_PACKAGE"),
        ("design_review", "plan_implementation", "IMPLEMENTATION_PLAN"),
        ("diff_review", "build_diff_review_package", "DIFF_REVIEW_PACKAGE"),
    ],
)
def test_human_gate_emits_blocking_request(tmp_path, gate_type, node_id, artifact_type):
    result = platform.human_gate(
        make_state(tmp_path),
        platform.HumanGateConfig(
            gate_type=gate_type,
            title="确认需求分析结果",
            prompt="请确认需求分析结果是否准确。",
            display_artifacts=[
                platform.HumanGateDisplayArtifact(
                    node=node_id,
                    artifact_type=artifact_type,
                )
            ],
        ),
        {},
    )

    assert result["status"] == "WAITING_FOR_APPROVAL"
    artifact = result["artifacts"][0]
    assert artifact["type"] == "HUMAN_GATE_REQUEST"
    assert artifact["name"] == "确认需求分析结果"
    assert artifact["payload"]["gate_type"] == gate_type
    assert artifact["payload"]["blocking"] is True
    assert artifact["payload"]["resume_supported"] is True
    assert artifact["payload"]["allowed_actions"] == ["approve", "request_changes", "reject"]
    assert artifact["payload"]["display_artifacts"] == [
        {"node": node_id, "artifact_type": artifact_type}
    ]


def test_diff_review_package_aggregates_artifacts(tmp_path):
    diff = "--- a/app/foo.py\n+++ b/app/foo.py\n@@ -1 +1 @@\n-old\n+new\n"
    state = make_state(tmp_path)
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "REQUIREMENT_PACKAGE",
            "name": "Requirement package",
            "payload": {"package": "Ship the feature"},
        },
        {
            "sequence": 2,
            "type": "IMPLEMENTATION_PLAN",
            "name": "Implementation plan",
            "payload": {"plan": "Update app/foo.py and add tests"},
        },
        {
            "sequence": 3,
            "type": "DIFF_SUMMARY",
            "name": "Diff summary",
            "payload": {
                "changed_files": ["app/foo.py", "tests/test_foo.py"],
                "notable_changes": ["Updated foo behavior"],
                "risk_notes": [],
                "patch": diff,
            },
        },
        {
            "sequence": 4,
            "type": "VERIFY_RESULT",
            "name": "Verification result",
            "stage_status": "COMPLETED",
            "payload": {
                "command": "python -m pytest",
                "argv": ["python", "-m", "pytest"],
                "cwd": str(tmp_path),
                "exit_code": 0,
                "passed": True,
                "accepted": True,
                "stage_status": "COMPLETED",
            },
        },
    ]

    result = platform.diff_review_package(state, platform.DiffReviewPackageConfig(), {})

    assert result["status"] == "SUCCEEDED"
    artifact = result["artifacts"][-1]
    assert artifact["type"] == "DIFF_REVIEW_PACKAGE"
    assert artifact["stage"] == "VERIFY"
    payload = artifact["payload"]
    assert payload["changed_files"] == ["app/foo.py", "tests/test_foo.py"]
    assert payload["notable_diffs"] == ["Updated foo behavior"]
    assert payload["test_results"]["status"] == "SUCCEEDED"
    assert payload["test_results"]["commands"][0]["artifact_type"] == "VERIFY_RESULT"
    assert payload["risk_notes"] == []
    assert payload["unresolved_issues"] == []
    assert payload["recommendation"] == "approve_for_pr"
    assert payload["source_artifacts"]["DIFF_SUMMARY"] == 3
    assert payload["diff_preview"] == diff



def test_diff_review_package_failed_verification_requests_changes(tmp_path):
    state = make_state(tmp_path)
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "DIFF_SUMMARY",
            "name": "Diff summary",
            "payload": {"changed_files": ["app/foo.py"]},
        },
        {
            "sequence": 2,
            "type": "VERIFY_RESULT",
            "name": "Verification result",
            "stage_status": "FAILED",
            "payload": {
                "exit_code": 1,
                "passed": False,
                "accepted": False,
                "stage_status": "FAILED",
            },
        },
    ]

    result = platform.diff_review_package(state, platform.DiffReviewPackageConfig(), {})

    payload = result["artifacts"][-1]["payload"]
    assert payload["test_results"]["status"] == "FAILED"
    assert payload["recommendation"] == "request_changes"
    assert "One or more verification/test commands failed or were not accepted." in payload[
        "unresolved_issues"
    ]



def test_diff_review_package_tolerates_missing_artifacts(tmp_path):
    result = platform.diff_review_package(make_state(tmp_path), platform.DiffReviewPackageConfig(), {})

    payload = result["artifacts"][-1]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert payload["test_results"]["status"] == "UNKNOWN"
    assert payload["recommendation"] == "manual_review"
    assert payload["source_artifacts"]["VERIFY_RESULT"] is None
    assert "No DIFF_SUMMARY artifact was available." in payload["unresolved_issues"]



def test_patch_set_node_emits_patch_set_artifact(tmp_path):
    state = make_state(tmp_path)
    state["project"].update(
        {
            "work_item_id": "wi-1",
            "plan_id": "plan-1",
            "work_package_id": "pkg-api",
            "spec_freeze_id": "spec-plan-1-v1",
            "spec_version": 1,
        }
    )
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "WORKTREE_CREATED",
            "name": "Worktree",
            "payload": {"base_commit": "abc123"},
        },
        {
            "sequence": 2,
            "type": "IMPLEMENT_RESULT",
            "name": "Implementation",
            "payload": {
                "node_id": "implement",
                "diff": "--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1 @@\n+route\n",
                "files_touched": ["app/api/routes.py", "tests/test_api_tasks.py"],
            },
        },
        {
            "sequence": 3,
            "type": "VERIFY_RESULT",
            "name": "Verify",
            "payload": {"node_id": "verify", "command": "python -m pytest tests/test_api_tasks.py", "passed": True},
        },
    ]

    result = platform.patch_set(
        state,
        platform.PatchSetConfig(source_node="implement", verify_node="verify"),
        {},
    )

    artifact = result["artifacts"][-1]
    patch = artifact["payload"]["patchSet"]
    assert artifact["type"] == "PATCH_SET"
    assert patch["workItemId"] == "wi-1"
    assert patch["planId"] == "plan-1"
    assert patch["workPackageId"] == "pkg-api"
    assert patch["baseCommit"] == "abc123"
    assert patch["diff"].startswith("--- a/app/api/routes.py\n+++ b/app/api/routes.py\n")
    assert patch["affectedPaths"] == ["app/api/routes.py", "tests/test_api_tasks.py"]
    assert patch["addedTests"] == ["tests/test_api_tasks.py"]
    assert patch["verificationResult"]["passed"] is True


def test_patch_set_node_canonicalizes_bare_diff_paths(tmp_path):
    state = make_state(tmp_path)
    state["project"].update(
        {
            "work_item_id": "wi-1",
            "plan_id": "plan-1",
            "work_package_id": "pkg-api",
            "base_commit": "abc123",
        }
    )
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "IMPLEMENT_RESULT",
            "name": "Implementation",
            "payload": {
                "diff": "--- src/app.py\n+++ src/app.py\n@@ -0,0 +1 @@\n+print('ok')\n",
                "files_touched": ["src/app.py"],
            },
        }
    ]

    result = platform.patch_set(state, platform.PatchSetConfig(), {})

    patch = result["artifacts"][-1]["payload"]["patchSet"]
    assert patch["diff"].startswith("--- a/src/app.py\n+++ b/src/app.py\n")
    assert patch["affectedPaths"] == ["src/app.py"]



def test_patch_set_node_rejects_missing_base_commit(tmp_path):
    state = make_state(tmp_path)
    state["project"].update({"work_item_id": "wi-1", "plan_id": "plan-1", "work_package_id": "pkg-api"})
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "IMPLEMENT_RESULT",
            "name": "Implementation",
            "payload": {"diff": "--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1 @@\n+route\n", "files_touched": ["app/api/routes.py"]},
        }
    ]

    with pytest.raises(ValueError, match="Invalid PatchSet"):
        platform.patch_set(state, platform.PatchSetConfig(), {})


def test_patch_set_node_rejects_malformed_inline_diff(tmp_path):
    state = make_state(tmp_path)
    state["project"].update(
        {
            "work_item_id": "wi-1",
            "plan_id": "plan-1",
            "work_package_id": "pkg-api",
            "base_commit": "abc123",
        }
    )
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "IMPLEMENT_RESULT",
            "name": "Implementation",
            "payload": {
                "diff": "--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1,2 @@\n+route\n",
                "files_touched": ["app/api/routes.py"],
            },
        }
    ]

    with pytest.raises(ValueError, match="invalid_diff"):
        platform.patch_set(state, platform.PatchSetConfig(), {})


def test_integration_arbiter_node_emits_report(tmp_path):
    state = make_state(tmp_path)
    state["project"].update({"work_item_id": "wi-1", "plan_id": "plan-1"})
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "PATCH_SET",
            "name": "API PatchSet",
            "payload": {
                "schemaVersion": 1,
                "artifactType": "PATCH_SET",
                "patchSet": {
                    "id": "patch-api",
                    "workItemId": "wi-1",
                    "planId": "plan-1",
                    "workPackageId": "pkg-api",
                    "producingTaskId": "task-api",
                    "baseCommit": "abc123",
                    "status": "pending",
                    "diff": "--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1 @@\n+route\n",
                    "diffArtifactPath": None,
                    "affectedPaths": ["app/api/routes.py"],
                    "addedTests": ["tests/test_api_tasks.py"],
                    "verificationCommands": ["python -m pytest tests/test_api_tasks.py"],
                    "verificationResult": {"passed": True},
                    "assumptions": [],
                    "integrationNotes": "API route patch.",
                    "riskLevel": "medium",
                    "specFreezeId": "spec-plan-1-v1",
                    "specVersion": 1,
                    "declaredSpecDrift": False,
                    "declaredSpecDriftReason": None,
                },
            },
        }
    ]

    result = platform.integration_arbiter(state, platform.IntegrationArbiterConfig(), {})

    artifact = result["artifacts"][-1]
    assert artifact["type"] == "INTEGRATION_ARBITER_REPORT"
    assert artifact["payload"]["recommendedApplyOrder"] == ["patch-api"]
    assert artifact["payload"]["targetedVerification"] == [
        {"afterPatchSetId": "patch-api", "commands": ["python -m pytest tests/test_api_tasks.py"]}
    ]


def test_delivery_report_aggregates_required_artifacts(tmp_path):
    state = make_state(tmp_path)
    state["project"]["human_gate_decisions"] = [
        {
            "gate_type": "diff_review",
            "decision": "APPROVED",
            "decided_by": "alice",
            "decision_reason": "Looks good",
            "decided_at": "2026-07-14T10:00:00+08:00",
            "linked_artifact": {"artifact_id": 42},
        }
    ]
    state["artifacts"] = [
        {"sequence": 1, "type": "REQUIREMENT_PACKAGE", "name": "Requirement", "payload": {"package": "Ship reports"}},
        {"sequence": 2, "type": "IMPLEMENTATION_PLAN", "name": "Plan", "payload": {"plan": ["Add node", "Add tests"]}},
        {"sequence": 3, "type": "DIFF_SUMMARY", "name": "Diff", "payload": {"changed_files": ["app/foo.py"], "notable_changes": ["Added report"]}},
        {"sequence": 4, "type": "VERIFY_RESULT", "name": "Verify", "stage_status": "COMPLETED", "payload": {"command": "pytest", "passed": True, "accepted": True, "stage_status": "COMPLETED"}},
        {"sequence": 5, "type": "DIFF_REVIEW_PACKAGE", "name": "Review", "payload": {"changed_files": ["app/foo.py"], "test_results": {"status": "SUCCEEDED", "commands": []}, "recommendation": "approve_for_pr"}},
        {"sequence": 6, "type": "WORKTREE_CREATED", "name": "Worktree", "payload": {"repo_path": str(tmp_path), "worktree_path": str(tmp_path / "wt"), "branch_name": "agent/project-1/task-1-demo", "base_ref": "origin/main", "base_commit": "base123", "head_commit": "base123", "status": "READY"}},
        {"sequence": 7, "type": "GIT_COMMIT_CREATED", "name": "Commit", "payload": {"cwd": str(tmp_path / "wt"), "branch_name": "agent/project-1/task-1-demo", "commit_sha": "head456", "changed_files": ["app/foo.py"]}},
        {"sequence": 8, "type": "PR_RESULT", "name": "PR", "payload": {"created": True, "pr_url": "https://github.com/example/repo/pull/1", "base_branch": "main", "head_branch": "agent/project-1/task-1-demo"}},
    ]

    result = platform.delivery_report(state, platform.DeliveryReportConfig(), {})

    assert result["status"] == "SUCCEEDED"
    artifact = result["artifacts"][-1]
    assert artifact["type"] == "DELIVERY_REPORT"
    payload = artifact["payload"]
    assert payload["requirement_summary"] == "Ship reports"
    assert payload["changed_files"] == ["app/foo.py"]
    assert payload["test_results"]["status"] == "SUCCEEDED"
    assert payload["human_gate_decisions"][0]["gate_type"] == "diff_review"
    assert payload["worktree"]["worktree_path"] == str(tmp_path / "wt")
    assert payload["branch"] == {
        "base_ref": "origin/main",
        "base_commit": "base123",
        "head_branch": "agent/project-1/task-1-demo",
        "head_commit": "head456",
    }
    assert payload["git_commit"]["commit_sha"] == "head456"
    assert payload["pr_link"] == "https://github.com/example/repo/pull/1"
    assert payload["artifact_refs"]["requirement_package"]["sequence"] == 1
    assert payload["artifact_refs"]["worktree"]["sequence"] == 6
    assert payload["artifact_refs"]["git_commit"]["sequence"] == 7
    assert payload["artifact_refs"]["pr_result"]["sequence"] == 8



def test_delivery_report_uses_commit_changed_files_without_diff_summary(tmp_path):
    state = make_state(tmp_path)
    state["artifacts"] = [
        {"sequence": 1, "type": "REQUIREMENT_PACKAGE", "name": "Requirement", "payload": {"summary": "Need report"}},
        {"sequence": 2, "type": "IMPLEMENTATION_PLAN", "name": "Plan", "payload": {"summary": "Build report"}},
        {"sequence": 3, "type": "VERIFY_RESULT", "name": "Verify", "stage_status": "COMPLETED", "payload": {"passed": True, "accepted": True, "stage_status": "COMPLETED"}},
        {"sequence": 4, "type": "DIFF_REVIEW_PACKAGE", "name": "Review", "payload": {"test_results": {"status": "SUCCEEDED", "commands": []}}},
        {"sequence": 5, "type": "GIT_COMMIT_CREATED", "name": "Commit", "payload": {"commit_sha": "head456", "branch_name": "agent/project-1/task-1-demo", "changed_files": ["app/foo.py"]}},
    ]

    payload = platform.delivery_report(state, platform.DeliveryReportConfig(), {})["artifacts"][-1]["payload"]

    assert payload["changed_files"] == ["app/foo.py"]
    assert payload["branch"]["head_commit"] == "head456"
    assert "Missing DIFF_SUMMARY artifact; using commit or diff preview changed-files fallback." in payload[
        "report_generation_warnings"
    ]



def test_delivery_report_tolerates_missing_optional_artifacts(tmp_path):
    state = make_state(tmp_path)
    state["artifacts"] = [
        {"sequence": 1, "type": "REQUIREMENT_PACKAGE", "name": "Requirement", "payload": {"summary": "Need report"}},
        {"sequence": 2, "type": "IMPLEMENTATION_PLAN", "name": "Plan", "payload": {"summary": "Build report"}},
        {"sequence": 3, "type": "DIFF_SUMMARY", "name": "Diff", "payload": {"changed_files": ["app/foo.py"]}},
        {"sequence": 4, "type": "VERIFY_RESULT", "name": "Verify", "stage_status": "COMPLETED", "payload": {"passed": True, "accepted": True, "stage_status": "COMPLETED"}},
        {"sequence": 5, "type": "DIFF_REVIEW_PACKAGE", "name": "Review", "payload": {"changed_files": ["app/foo.py"], "test_results": {"status": "SUCCEEDED", "commands": []}}},
    ]

    payload = platform.delivery_report(state, platform.DeliveryReportConfig(), {})["artifacts"][-1]["payload"]

    assert payload["pr_link"] is None
    assert payload["pr_result"] is None
    assert payload["merge_result"] is None
    assert payload["deployment_result"] is None
    assert payload["report_generation_warnings"] == []



def test_delivery_report_supports_analysis_only_required_artifacts(tmp_path):
    state = make_state(tmp_path)
    state["project"]["human_gate_decisions"] = [
        {
            "gate_type": "requirement_analysis_review",
            "decision": "APPROVED",
            "decided_by": "alice",
        }
    ]
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "REQUIREMENT_PACKAGE",
            "name": "Requirement",
            "payload": {"package": "Build a simple landing page"},
        }
    ]

    result = platform.delivery_report(
        state,
        platform.DeliveryReportConfig(
            input_artifacts=["REQUIREMENT_PACKAGE"],
            required_artifacts=["REQUIREMENT_PACKAGE"],
        ),
        {},
    )

    assert result["status"] == "SUCCEEDED"
    artifact = result["artifacts"][-1]
    assert artifact["type"] == "DELIVERY_REPORT"
    payload = artifact["payload"]
    assert payload["task_summary"] == "Task completed with requirement analysis result."
    assert payload["requirement_summary"] == "Build a simple landing page"
    assert payload["human_gate_decisions"][0]["gate_type"] == "requirement_analysis_review"
    assert payload["report_generation_warnings"] == []
    assert payload["known_issues"] == []
    assert payload["artifact_refs"]["requirement_package"]["sequence"] == 1



def test_delivery_report_records_known_issues_for_failed_verification(tmp_path):
    state = make_state(tmp_path)
    state["artifacts"] = [
        {"sequence": 1, "type": "VERIFY_RESULT", "name": "Verify", "stage_status": "FAILED", "payload": {"command": "pytest", "passed": False, "accepted": False, "stage_status": "FAILED"}},
        {"sequence": 2, "type": "DIFF_REVIEW_PACKAGE", "name": "Review", "payload": {"unresolved_issues": ["Tests failed"], "risk_notes": ["Needs fix"], "recommendation": "request_changes"}},
    ]

    payload = platform.delivery_report(state, platform.DeliveryReportConfig(), {})["artifacts"][-1]["payload"]

    assert payload["test_results"]["status"] == "FAILED"
    assert "Tests failed" in payload["known_issues"]
    assert "Verification or test result failed." in payload["known_issues"]
    assert "Fix failing verification or test commands and rerun verification." in payload["follow_up_recommendations"]



def test_debug_redacts_sensitive_values(tmp_path):
    state = make_state(tmp_path)
    state["project"]["api_key"] = "secret-value"

    result = platform.debug(state, platform.DebugConfig(), {})

    assert result["status"] == "SUCCEEDED"
    payload = result["artifacts"][0]["payload"]
    assert payload["project"]["api_key"] == "[REDACTED]"


def test_upload_artifact_reads_allowed_file(tmp_path):
    (tmp_path / "report.txt").write_text("hello", encoding="utf-8")

    result = platform.upload_artifact(
        make_state(tmp_path),
        platform.UploadArtifactConfig(path="report.txt"),
        {"permissions": {"filesystem": {"read": ["report.txt"]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["type"] == "ARTIFACT_UPLOAD_RESULT"
    assert payload["content"]["encoding"] == "text"
    assert payload["content"]["content"] == "hello"


@pytest.mark.parametrize("path", ["../secret.txt", ".git/config"])
def test_upload_artifact_rejects_unsafe_paths(tmp_path, path):
    with pytest.raises(generic.PermissionError):
        platform.upload_artifact(
            make_state(tmp_path),
            platform.UploadArtifactConfig.model_construct(path=path),
            {"permissions": {"filesystem": {"read": ["**/*"]}}},
        )


def test_download_artifact_writes_selected_payload(tmp_path):
    state = make_state(tmp_path)
    state["artifacts"].append(
        {
            "sequence": 1,
            "type": "DEBUG_INFO",
            "name": "Debug info",
            "payload": {"summary": "ok", "data": {"value": "hello"}},
        }
    )

    result = platform.download_artifact(
        state,
        platform.DownloadArtifactConfig(
            path="out.txt",
            artifact_sequence=1,
            payload_field="data.value",
        ),
        {"permissions": {"filesystem": {"write": ["out.txt"]}}},
    )

    assert result["status"] == "SUCCEEDED"
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "hello"
    assert result["artifacts"][-1]["type"] == "ARTIFACT_DOWNLOAD_RESULT"


def test_http_request_redacts_headers_and_enforces_allowlist(tmp_path, monkeypatch):
    class FakeHeaders(dict):
        def items(self):
            return [("Set-Cookie", "secret"), ("Content-Type", "text/plain")]

    class FakeResponse:
        status = 200
        headers = FakeHeaders()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, _size):
            return b"ok"

    class FakeOpener:
        def open(self, request, timeout):
            assert request.type == "https"
            assert timeout == 30
            return FakeResponse()

    monkeypatch.setattr(platform.urllib.request, "build_opener", lambda *args: FakeOpener())

    result = platform.http_request(
        make_state(tmp_path),
        platform.HttpRequestConfig(
            url="https://api.example.com/status",
            headers={"Authorization": "Bearer secret"},
        ),
        {"permissions": {"network": {"http": {"allow": ["*.example.com"]}}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert payload["request_headers"]["Authorization"] == "[REDACTED]"
    assert payload["response_headers"]["Set-Cookie"] == "[REDACTED]"
    assert payload["response_body"] == "ok"


def test_http_request_rejects_disallowed_scheme(tmp_path):
    with pytest.raises(generic.PermissionError, match="http or https"):
        platform.http_request(
            make_state(tmp_path),
            platform.HttpRequestConfig(url="file:///etc/passwd"),
            {"permissions": {"network": {"http": {"allow": ["*"]}}}},
        )


def test_run_verify_uses_project_verify_command_by_default(tmp_path, monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args[0], 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)
    state = make_state(tmp_path)
    state["project"]["verify_command"] = "python -m pytest tests/test_demo.py"

    result = platform.run_verify(
        state,
        platform.RunVerifyConfig(),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["type"] == "VERIFY_RESULT"
    assert payload["argv"] == ["python", "-m", "pytest", "tests/test_demo.py"]
    assert calls[0][1]["shell"] is False


def test_run_verify_accepts_pytest_no_tests_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            5,
            stdout="collected 0 items\n",
            stderr="no tests ran\n",
        ),
    )

    result = platform.run_verify(
        make_state(tmp_path),
        platform.RunVerifyConfig(),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "SUCCEEDED"
    artifact = result["artifacts"][0]
    assert artifact["type"] == "VERIFY_RESULT"
    assert artifact["stage_status"] == "SKIPPED"
    assert artifact["payload"]["accepted"] is True
    assert artifact["payload"]["exit_code"] == 5


def test_verification_autofix_passes_without_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr=""),
    )

    result = platform.verification_autofix(
        make_state(tmp_path),
        platform.VerificationAutofixConfig(),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == ["VERIFY_RESULT"]
    assert result["artifacts"][0]["payload"]["accepted"] is True


def test_verification_autofix_failure_requests_manual_intervention(tmp_path, monkeypatch):
    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            1,
            stdout="",
            stderr="1 failed\n",
        ),
    )

    result = platform.verification_autofix(
        make_state(tmp_path),
        platform.VerificationAutofixConfig(),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "WAITING_FOR_APPROVAL"
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "VERIFY_RESULT",
        "FAILURE_ANALYSIS",
        "REPAIR_PLAN",
        "FIX_ATTEMPT_LOG",
        "HUMAN_GATE_REQUEST",
    ]
    verify_payload = result["artifacts"][0]["payload"]
    analysis_payload = result["artifacts"][1]["payload"]
    repair_payload = result["artifacts"][2]["payload"]
    fix_payload = result["artifacts"][3]["payload"]
    gate_payload = result["artifacts"][4]["payload"]
    assert verify_payload["exit_code"] == 1
    assert analysis_payload["source_artifact_type"] == "VERIFY_RESULT"
    assert analysis_payload["exit_code"] == 1
    assert repair_payload["source_artifact_type"] == "VERIFY_RESULT"
    assert repair_payload["exit_code"] == 1
    assert repair_payload["status"] == "needs_human"
    assert repair_payload["max_attempts"] == 0
    assert fix_payload["status"] == "not_attempted"
    assert fix_payload["attempts"] == 0
    assert gate_payload["gate_type"] == "manual_intervention"
    assert gate_payload["risk_level"] == "high"
    assert gate_payload["allowed_actions"] == ["request_changes", "reject"]
    assert "cancel" not in gate_payload["allowed_actions"]
    assert gate_payload["display_artifacts"] == [
        {"node": "verification_autofix", "artifact_type": "VERIFY_RESULT"},
        {"node": "verification_autofix", "artifact_type": "FAILURE_ANALYSIS"},
        {"node": "verification_autofix", "artifact_type": "REPAIR_PLAN"},
        {"node": "verification_autofix", "artifact_type": "FIX_ATTEMPT_LOG"},
    ]


def test_verification_autofix_timeout_analysis_records_timeout(tmp_path, monkeypatch):
    def fake_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=kwargs["timeout"], output="partial", stderr="slow")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)

    result = platform.verification_autofix(
        make_state(tmp_path),
        platform.VerificationAutofixConfig(argv=["python", "-m", "pytest"]),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "WAITING_FOR_APPROVAL"
    analysis_payload = result["artifacts"][1]["payload"]
    repair_payload = result["artifacts"][2]["payload"]
    assert analysis_payload["timed_out"] is True
    assert analysis_payload["exit_code"] is None
    assert analysis_payload["summary"] == "Verification command timed out."
    assert repair_payload["timed_out"] is True
    assert repair_payload["status"] == "needs_human"


def test_run_tests_uses_shell_false_and_command_permissions(tmp_path, monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args[0], 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)

    result = platform.run_tests(
        make_state(tmp_path),
        platform.RunTestsConfig(argv=["python", "-c", "print('ok')"]),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["type"] == "TEST_RESULT"
    assert calls[0][1]["shell"] is False



def test_run_tests_accepts_pytest_no_tests_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            5,
            stdout="collected 0 items\n",
            stderr="no tests ran\n",
        ),
    )

    result = platform.run_tests(
        make_state(tmp_path),
        platform.RunTestsConfig(argv=["python", "-m", "pytest"]),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "SUCCEEDED"
    artifact = result["artifacts"][0]
    assert artifact["type"] == "TEST_RESULT"
    assert artifact["stage_status"] == "SKIPPED"
    assert artifact["payload"]["passed"] is False
    assert artifact["payload"]["accepted"] is True
    assert artifact["payload"]["allowed_exit_code"] is True
    assert artifact["payload"]["exit_code"] == 5
    assert artifact["payload"]["stage_status"] == "SKIPPED"


def test_run_tests_rejects_exit_code_five_without_no_tests_output(tmp_path, monkeypatch):
    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            5,
            stdout="internal pytest error\n",
            stderr="traceback\n",
        ),
    )

    result = platform.run_tests(
        make_state(tmp_path),
        platform.RunTestsConfig(argv=["python", "-m", "pytest"]),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "FAILED"
    artifact = result["artifacts"][0]
    assert artifact["type"] == "TEST_RESULT"
    assert artifact["stage_status"] == "FAILED"
    assert artifact["payload"]["passed"] is False
    assert artifact["payload"]["accepted"] is False
    assert artifact["payload"]["allowed_exit_code"] is False
    assert artifact["payload"]["exit_code"] == 5


def test_run_tests_can_reject_pytest_no_tests(tmp_path, monkeypatch):
    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            5,
            stdout="collected 0 items\n",
            stderr="no tests ran\n",
        ),
    )

    result = platform.run_tests(
        make_state(tmp_path),
        platform.RunTestsConfig(argv=["python", "-m", "pytest"], allow_no_tests=False),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    assert result["status"] == "FAILED"
    artifact = result["artifacts"][0]
    assert artifact["type"] == "TEST_RESULT"
    assert artifact["stage_status"] == "FAILED"
    assert artifact["payload"]["passed"] is False
    assert artifact["payload"]["accepted"] is False
    assert artifact["payload"]["allowed_exit_code"] is False
    assert artifact["payload"]["exit_code"] == 5
    assert artifact["payload"]["stage_status"] == "FAILED"


def test_git_checkout_rejects_unsafe_ref(tmp_path):
    with pytest.raises(generic.PermissionError, match="ref cannot start"):
        platform.git_checkout(
            make_state(tmp_path),
            platform.GitCheckoutConfig(ref="--help", paths=["src/app.py"]),
            {
                "permissions": {
                    "commands": {"allow": [{"argv": ["git"]}]},
                    "filesystem": {"write": ["src/**"]},
                }
            },
        )


def test_render_template_supports_project_integration_base(tmp_path):
    state = make_state(tmp_path)
    state["project"].update(
        {
            "base_ref": "task-manager/integration/wi/plan",
            "base_commit": "abc123",
            "original_default_branch": "main",
            "integration_run_id": "run-1",
        }
    )

    rendered = generic._render_template(
        "{{ project.base_ref }} {{ project.base_commit }} {{ project.original_default_branch }} {{ project.integration_run_id }}",
        state,
    )

    assert rendered == "task-manager/integration/wi/plan abc123 main run-1"


@pytest.mark.parametrize(
    "raw_path",
    [
        ".task-manager/worktrees",
        "./.task-manager/worktrees",
        ".task-manager\\worktrees",
    ],
)
def test_resolve_worktree_dir_allows_only_managed_internal_root(tmp_path, raw_path):
    expected = tmp_path / ".task-manager" / "worktrees"

    assert platform._resolve_worktree_dir(tmp_path, raw_path) == expected


@pytest.mark.parametrize(
    "raw_path",
    [
        ".task-manager",
        ".task-manager/worktrees/custom",
        ".task-manager/other",
        ".git/worktrees",
        "../worktrees",
    ],
)
def test_resolve_worktree_dir_rejects_other_protected_paths(tmp_path, raw_path):
    with pytest.raises(generic.PermissionError):
        platform._resolve_worktree_dir(tmp_path, raw_path)


def test_resolve_worktree_dir_does_not_relax_generic_path_protection(tmp_path):
    with pytest.raises(generic.PermissionError, match=r"protected path \.task-manager"):
        generic._resolve_project_path(tmp_path, ".task-manager/worktrees")


def test_resolve_worktree_dir_rejects_managed_root_symlink(tmp_path):
    external = tmp_path.parent / f"{tmp_path.name}-external-worktrees"
    external.mkdir()
    managed_parent = tmp_path / ".task-manager"
    managed_parent.mkdir()
    managed_root = managed_parent / "worktrees"
    try:
        managed_root.symlink_to(external, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Directory symlinks are unavailable: {exc}")

    with pytest.raises(generic.PermissionError, match="Invalid worktree_dir"):
        platform._resolve_worktree_dir(tmp_path, ".task-manager/worktrees")


def test_git_worktree_create_emits_worktree_artifact(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[:3] == ["git", "rev-parse", "origin/main"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "branch", "--show-current"]:
            return subprocess.CompletedProcess(argv, 0, stdout="agent/project-1/task-1-demo\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)
    state = make_state(tmp_path)
    state["project"]["default_branch"] = "main"
    state["project"]["base_ref"] = "origin/main"

    result = platform.git_worktree_create(
        state,
        platform.GitWorktreeCreateConfig(base_branch="{{ project.base_ref }}"),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["type"] == "WORKTREE_CREATED"
    assert payload["branch_name"].startswith("agent/project-1/task-1-demo")
    assert payload["base_branch"] == "origin/main"
    assert payload["base_ref"] == "origin/main"
    assert payload["base_commit"] == "base123"
    assert payload["head_commit"] == "base123"
    assert payload["status"] == "READY"
    assert Path(payload["worktree_path"]).name == "task-1-demo"
    assert any(call[0][:4] == ["git", "worktree", "add", "-b"] for call in calls)
    assert not any(call[0][:3] == ["git", "status", "--porcelain"] for call in calls)


def test_git_worktree_create_allows_dirty_primary_repository(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(argv, 0, stdout=" M app.py\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "origin/main"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "branch", "--show-current"]:
            return subprocess.CompletedProcess(argv, 0, stdout="agent/project-1/task-1-demo\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)

    result = platform.git_worktree_create(
        make_state(tmp_path),
        platform.GitWorktreeCreateConfig(base_branch="origin/{{ project.default_branch }}"),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
    )

    assert result["status"] == "SUCCEEDED"
    assert any(call[0][:4] == ["git", "worktree", "add", "-b"] for call in calls)
    assert not any(call[0][:3] == ["git", "status", "--porcelain"] for call in calls)


def test_git_worktree_create_falls_back_to_local_branch_when_origin_ref_is_missing(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[:3] == ["git", "rev-parse", "origin/main"]:
            return subprocess.CompletedProcess(argv, 128, stdout="", stderr="unknown revision")
        if argv[:3] == ["git", "rev-parse", "main"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "branch", "--show-current"]:
            return subprocess.CompletedProcess(argv, 0, stdout="agent/project-1/task-1-demo\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)
    state = make_state(tmp_path)
    state["project"]["default_branch"] = "main"
    state["project"]["base_ref"] = "origin/main"

    result = platform.git_worktree_create(
        state,
        platform.GitWorktreeCreateConfig(base_branch="{{ project.base_ref }}"),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert payload["base_branch"] == "main"
    assert payload["base_ref"] == "main"
    assert payload["base_commit"] == "base123"
    assert any(call[0][:3] == ["git", "rev-parse", "origin/main"] for call in calls)
    assert any(call[0][:3] == ["git", "rev-parse", "main"] for call in calls)
    assert any(call[0][-1] == "main" for call in calls if call[0][:4] == ["git", "worktree", "add", "-b"])


def test_git_worktree_create_removes_stale_generated_worktree_and_branch(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[:3] == ["git", "rev-parse", "origin/main"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "--verify"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, stdout="base123\n", stderr="")
        if argv[:3] == ["git", "branch", "--show-current"]:
            return subprocess.CompletedProcess(argv, 0, stdout="agent/project-1/task-1-demo\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)
    state = make_state(tmp_path)
    state["project"]["default_branch"] = "main"
    worktree_path = tmp_path / ".task-manager" / "worktrees" / "task-1-demo"
    worktree_path.mkdir(parents=True)

    result = platform.git_worktree_create(
        state,
        platform.GitWorktreeCreateConfig(),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
    )

    assert result["status"] == "SUCCEEDED"
    assert any(call[0][:4] == ["git", "worktree", "remove", "--force"] for call in calls)
    assert any(call[0][:3] == ["git", "branch", "-D"] for call in calls)
    assert any(call[0][:4] == ["git", "worktree", "add", "-b"] for call in calls)


def test_git_merge_worktree_branch_merges_source_branch(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:3] == ["git", "rev-parse", "--verify"]:
            return subprocess.CompletedProcess(argv, 0, stdout="abc123\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, stdout="merge123\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)
    state = make_state(tmp_path)
    state["project"]["default_branch"] = "main"

    result = platform.git_merge_worktree_branch(
        state,
        platform.GitMergeWorktreeBranchConfig(
            target_branch="{{ project.default_branch }}",
            source_branch="feature/task",
        ),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["type"] == "MERGE_RESULT"
    assert payload["merged"] is True
    assert payload["target_branch"] == "main"
    assert payload["source_branch"] == "feature/task"
    assert payload["merge_commit_sha"] == "merge123"
    assert [call[0][:2] for call in calls] == [
        ["git", "status"],
        ["git", "rev-parse"],
        ["git", "checkout"],
        ["git", "merge"],
        ["git", "rev-parse"],
    ]


def test_git_merge_worktree_branch_records_conflicts_and_aborts(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:3] == ["git", "rev-parse", "--verify"]:
            return subprocess.CompletedProcess(argv, 0, stdout="abc123\n", stderr="")
        if argv[:2] == ["git", "merge"] and argv[2:3] != ["--abort"]:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="conflict")
        if argv[:3] == ["git", "diff", "--name-only"]:
            return subprocess.CompletedProcess(argv, 0, stdout="app/demo.py\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)

    result = platform.git_merge_worktree_branch(
        make_state(tmp_path),
        platform.GitMergeWorktreeBranchConfig(target_branch="main", source_branch="feature/task"),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "FAILED"
    assert payload["merged"] is False
    assert payload["conflicts"] == ["app/demo.py"]
    assert payload["aborted"] is True
    assert ["git", "merge", "--abort"] in [call[0] for call in calls]


def test_git_merge_worktree_branch_rejects_dirty_target(tmp_path, monkeypatch):
    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout=" M app.py\n", stderr=""),
    )

    with pytest.raises(RuntimeError, match="dirty repository"):
        platform.git_merge_worktree_branch(
            make_state(tmp_path),
            platform.GitMergeWorktreeBranchConfig(target_branch="main", source_branch="feature/task"),
            {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
        )


def test_git_merge_worktree_branch_rejects_unsafe_branch(tmp_path):
    with pytest.raises(generic.PermissionError, match="cannot start"):
        platform.git_merge_worktree_branch(
            make_state(tmp_path),
            platform.GitMergeWorktreeBranchConfig(target_branch="--help", source_branch="feature/task"),
            {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
        )


def test_git_commit_commits_changes_and_emits_artifact(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(argv, 0, stdout=" M src/hello.py\n", stderr="")
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, stdout="abc123\n", stderr="")
        if argv[:3] == ["git", "branch", "--show-current"]:
            return subprocess.CompletedProcess(argv, 0, stdout="feature/task\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)

    result = platform.git_commit(
        make_state(tmp_path),
        platform.GitCommitConfig(message="Implement {{ task.title }}"),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["type"] == "GIT_COMMIT_CREATED"
    assert payload["commit_sha"] == "abc123"
    assert payload["branch_name"] == "feature/task"
    assert payload["message"] == "Implement Demo"
    assert [call[0][:2] for call in calls] == [
        ["git", "status"],
        ["git", "add"],
        ["git", "commit"],
        ["git", "rev-parse"],
        ["git", "branch"],
    ]


def test_human_gate_accepts_critical_risk_level(tmp_path):
    result = platform.human_gate(
        make_state(tmp_path),
        platform.HumanGateConfig(
            gate_type="deployment_approval",
            title="确认生产发布",
            prompt="请确认是否允许发布到生产环境。",
            allowed_actions=["approve", "reject"],
            risk_level="critical",
        ),
        {},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "WAITING_FOR_APPROVAL"
    assert payload["gate_type"] == "deployment_approval"
    assert payload["risk_level"] == "critical"
    assert payload["allowed_actions"] == ["approve", "reject"]


def test_create_pr_creates_pr_result_artifact(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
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
    state = make_state(tmp_path)
    state["project"]["default_branch"] = "main"
    state["artifacts"].append(
        {
            "sequence": 1,
            "type": "DIFF_REVIEW_PACKAGE",
            "name": "Diff review package",
            "payload": {
                "summary": "Prepared diff review package.",
                "changed_files": ["app/demo.py"],
                "test_results": {"status": "SUCCEEDED"},
                "recommendation": "approve_for_pr",
            },
        }
    )

    result = platform.create_pr(
        state,
        platform.CreatePrConfig(base_branch="{{ project.default_branch }}", title="Ship {{ task.title }}"),
        {"permissions": {"commands": {"allow": [{"argv": ["git"]}, {"argv": ["gh"]}]}}},
    )

    payload = result["artifacts"][-1]["payload"]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][-1]["type"] == "PR_RESULT"
    assert payload["created"] is True
    assert payload["pr_url"] == "https://github.com/example/repo/pull/12"
    assert payload["pr_link"] == payload["pr_url"]
    assert payload["base_branch"] == "main"
    assert payload["head_branch"] == "feature/task"
    assert payload["title"] == "Ship Demo"
    assert payload["source_artifacts"]["DIFF_REVIEW_PACKAGE"] == 1
    assert [call[0][:3] for call in calls] == [
        ["git", "branch", "--show-current"],
        ["gh", "pr", "create"],
    ]


def test_create_pr_records_failed_result(tmp_path, monkeypatch):
    def fake_run(argv, **kwargs):
        if argv[:3] == ["gh", "pr", "create"]:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="branch is not pushed")
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="unexpected")

    monkeypatch.setattr(platform.subprocess, "run", fake_run)

    result = platform.create_pr(
        make_state(tmp_path),
        platform.CreatePrConfig(base_branch="main", head_branch="feature/task"),
        {"permissions": {"commands": {"allow": [{"argv": ["gh"]}]}}},
    )

    payload = result["artifacts"][-1]["payload"]
    assert result["status"] == "FAILED"
    assert result["artifacts"][-1]["stage_status"] == "FAILED"
    assert payload["created"] is False
    assert payload["pr_url"] is None
    assert payload["stderr"] == "branch is not pushed"
    assert payload["exit_code"] == 1


def test_create_pr_requires_gh_permission(tmp_path):
    with pytest.raises(generic.PermissionError, match="gh"):
        platform.create_pr(
            make_state(tmp_path),
            platform.CreatePrConfig(base_branch="main", head_branch="feature/task"),
            {"permissions": {"commands": {"allow": [{"argv": ["git"]}]}}},
        )

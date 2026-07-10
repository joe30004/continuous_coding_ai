import pytest

from app.platform_nodes.builtins import agent, generic
from app.workflows.compiler import compile_workflow
from app.workflows.models import WorkflowDefinition


def make_state(tmp_path):
    return {
        "task_id": "task-1",
        "title": "Demo",
        "description": "Update greeting",
        "project": {
            "id": "project-1",
            "name": "Demo Project",
            "repo_path": str(tmp_path),
        },
        "current_stage": "START",
        "artifacts": [],
        "status": "RUNNING",
    }


def make_workflow(nodes, permissions):
    return WorkflowDefinition.model_validate(
        {
            "apiVersion": "task-manager/v1",
            "kind": "Workflow",
            "metadata": {"id": "test", "version": 1, "name": "Test"},
            "spec": {
                "entrypoint": nodes[0]["id"],
                "permissions": permissions,
                "nodes": nodes,
            },
        }
    )


def patch_response(text: str) -> agent.AgentPatchResponse:
    return agent.AgentPatchResponse(text=text, request_id="req_test")


def stub_patch(monkeypatch, text: str) -> None:
    monkeypatch.setattr(
        agent,
        "_invoke_claude_for_patch",
        lambda _prompt, _config: patch_response(text),
    )


def review_response(text: str) -> agent.AgentReviewResponse:
    return agent.AgentReviewResponse(text=text, request_id="req_review")


def stub_review(monkeypatch, text: str) -> None:
    monkeypatch.setattr(
        agent,
        "_invoke_claude_for_review",
        lambda _prompt, _config: review_response(text),
    )


def test_agent_review_emits_review_artifact_without_writing(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("print('old')\n", encoding="utf-8")
    stub_review(monkeypatch, "Looks safe.")

    result = agent.agent_review(
        make_state(tmp_path),
        agent.AgentReviewConfig(include_paths=["src/hello.py"]),
        {"permissions": {"filesystem": {"read": ["src/**"]}}},
    )

    assert source.read_text(encoding="utf-8") == "print('old')\n"
    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == ["AGENT_REVIEW_RESULT"]
    payload = result["artifacts"][0]["payload"]
    assert payload["review"] == "Looks safe."
    assert payload["model"] == "claude-opus-4-8"
    assert payload["request_id"] == "req_review"


def test_agent_implement_generates_patch_artifacts_without_writing(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("print('old')\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-print('old')\n+print('new')\n"
    stub_patch(monkeypatch, diff)

    result = agent.agent_implement(
        make_state(tmp_path),
        agent.AgentImplementConfig(allowed_paths=["src/**"]),
        {"permissions": {"filesystem": {"write": ["src/**"]}}},
    )

    assert source.read_text(encoding="utf-8") == "print('old')\n"
    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "DIFF_PREVIEW",
        "IMPLEMENT_RESULT",
    ]
    diff_payload = result["artifacts"][0]["payload"]
    assert diff_payload["diff"] == diff
    assert diff_payload["files"] == ["src/hello.py"]
    assert diff_payload["applied"] is False
    assert diff_payload["source"] == "agent_implement"
    result_payload = result["artifacts"][1]["payload"]
    assert result_payload["status"] == "patch_generated"
    assert result_payload["applied"] is False
    assert result_payload["files_touched"] == ["src/hello.py"]


def test_agent_implement_accepts_fenced_diff(tmp_path, monkeypatch):
    source = tmp_path / "tests" / "test_demo.py"
    source.parent.mkdir()
    source.write_text("assert False\n", encoding="utf-8")
    diff = (
        "--- a/tests/test_demo.py\n"
        "+++ b/tests/test_demo.py\n"
        "@@ -1 +1 @@\n"
        "-assert False\n"
        "+assert True\n"
    )
    stub_patch(monkeypatch, f"```diff\n{diff}```")

    result = agent.agent_implement(
        make_state(tmp_path),
        agent.AgentImplementConfig(allowed_paths=["tests/**"]),
        {"permissions": {"filesystem": {"write": ["tests/**"]}}},
    )

    assert result["artifacts"][0]["payload"]["files"] == ["tests/test_demo.py"]
    assert source.read_text(encoding="utf-8") == "assert False\n"


def test_agent_implement_rejects_response_without_diff(tmp_path, monkeypatch):
    stub_patch(monkeypatch, "No patch here")

    with pytest.raises(ValueError, match="unified diff"):
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig(allowed_paths=["src/**"]),
            {"permissions": {"filesystem": {"write": ["src/**"]}}},
        )


def test_agent_implement_rejects_path_outside_allowed_paths(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "hello.py").write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)

    with pytest.raises(generic.PermissionError, match="allowed_paths"):
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig(allowed_paths=["tests/**"]),
            {"permissions": {"filesystem": {"write": ["src/**", "tests/**"]}}},
        )


def test_agent_implement_rejects_path_outside_workflow_permissions(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "hello.py").write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)

    with pytest.raises(generic.PermissionError, match="filesystem.write"):
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig(allowed_paths=["src/**"]),
            {"permissions": {"filesystem": {"write": ["tests/**"]}}},
        )


def test_agent_implement_rejects_unsafe_allowed_paths(tmp_path, monkeypatch):
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)

    with pytest.raises(generic.PermissionError, match="cannot contain"):
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig.model_construct(allowed_paths=["../src/**"]),
            {"permissions": {"filesystem": {"write": ["src/**"]}}},
        )


def test_agent_node_runs_from_compiled_workflow(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)
    workflow = make_workflow(
        [
            {
                "id": "implement",
                "uses": "builtin:agent_implement",
                "with": {"allowed_paths": ["src/**"]},
            },
        ],
        {"llm": {"allow": True}, "filesystem": {"write": ["src/**"]}},
    )

    from app.platform_nodes.builtins.current_graph import build_default_registry

    result = compile_workflow(workflow, build_default_registry()).invoke(make_state(tmp_path))

    assert result["status"] == "SUCCEEDED"
    assert source.read_text(encoding="utf-8") == "old\n"
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "DIFF_PREVIEW",
        "IMPLEMENT_RESULT",
    ]

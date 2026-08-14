import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.graph.task_graph import GraphCallbacks
from app.platform_nodes.agent_backends import base, local_cli
from app.platform_nodes.agent_backends import profiles as backend_profiles
from app.platform_nodes.agent_backends import registry as backend_registry
from app.platform_nodes.agent_backends.anthropic_sdk import AnthropicSdkBackend
from app.platform_nodes.agent_backends.config import (
    AnthropicSdkBackendConfig,
    LocalCliBackendConfig,
)
from app.platform_nodes.agent_backends.profiles import resolve_local_cli_backend_config
from app.platform_nodes.builtins import agent, generic
from app.platform_nodes.registry import EmptyNodeConfig, NodeRegistry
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


def make_workflow(nodes, permissions, defaults=None):
    spec = {
        "entrypoint": nodes[0]["id"],
        "permissions": permissions,
        "nodes": nodes,
    }
    if defaults is not None:
        spec["defaults"] = defaults
    return WorkflowDefinition.model_validate(
        {
            "apiVersion": "task-manager/v1",
            "kind": "Workflow",
            "metadata": {"id": "test", "version": 1, "name": "Test"},
            "spec": spec,
        }
    )


def patch_response(text: str) -> agent.AgentPatchResponse:
    return agent.AgentPatchResponse(text=text, request_id="req_test")


def stub_patch(monkeypatch, text: str) -> None:
    class StubBackend:
        def generate_patch(self, *, prompt, repo_root):
            return patch_response(text)

    monkeypatch.setattr(
        agent,
        "build_agent_patch_backend",
        lambda _config, **_kwargs: StubBackend(),
    )


def init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "checkout", "-b", "main"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=path, check=True, capture_output=True, text=True)


def git_commit_all(path: Path, message: str) -> str:
    subprocess.run(["git", "add", "--all"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", message], cwd=path, check=True, capture_output=True, text=True)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def stub_patch_sequence(monkeypatch, texts: list[str]) -> list[str]:
    prompts = []
    responses = list(texts)

    class StubBackend:
        def generate_patch(self, *, prompt, repo_root):
            prompts.append(prompt)
            return agent.AgentPatchResponse(
                text=responses.pop(0),
                request_id=f"req_{len(prompts)}",
            )

    monkeypatch.setattr(
        agent,
        "build_agent_patch_backend",
        lambda _config, **_kwargs: StubBackend(),
    )
    return prompts


def review_response(text: str) -> agent.AgentReviewResponse:
    return agent.AgentReviewResponse(text=text, request_id="req_review")


def stub_text(monkeypatch, text: str) -> None:
    class StubBackend:
        def generate(self, *, prompt, repo_root):
            return review_response(text)

    monkeypatch.setattr(
        agent,
        "build_agent_text_backend",
        lambda _config, **_kwargs: StubBackend(),
    )


def test_agent_explore_emits_report_without_writing(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("print('old')\n", encoding="utf-8")
    stub_text(monkeypatch, "Relevant file: src/hello.py")

    result = agent.agent_explore(
        make_state(tmp_path),
        agent.AgentExploreConfig(backend={"type": "anthropic_sdk"}),
        {"permissions": {"filesystem": {"read": ["src/**"]}}},
    )

    assert source.read_text(encoding="utf-8") == "print('old')\n"
    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == ["EXPLORE_REPORT"]
    payload = result["artifacts"][0]["payload"]
    assert payload["report"] == "Relevant file: src/hello.py"
    assert payload["backend_type"] == "anthropic_sdk"
    assert payload["request_id"] == "req_review"



def test_agent_review_emits_review_artifact_without_writing(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("print('old')\n", encoding="utf-8")
    stub_text(monkeypatch, "Looks safe.")

    result = agent.agent_review(
        make_state(tmp_path),
        agent.AgentReviewConfig(
            include_paths=["src/hello.py"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"read": ["src/**"]}}},
    )

    assert source.read_text(encoding="utf-8") == "print('old')\n"
    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == ["AGENT_REVIEW_RESULT"]
    payload = result["artifacts"][0]["payload"]
    assert payload["review"] == "Looks safe."
    assert payload["model"] == "claude-opus-4-8"
    assert payload["request_id"] == "req_review"
    assert payload["include_paths"] == ["src/hello.py"]
    assert payload["deny_paths"] == []
    assert payload["scope_source"] == "workflow_fallback"


def test_agent_review_expands_materialized_scope_and_filters_denies(tmp_path, monkeypatch):
    allowed = tmp_path / "frontend" / "src" / "game" / "main.js"
    denied = tmp_path / "frontend" / "src" / "game" / "generated" / "secret.js"
    allowed.parent.mkdir(parents=True)
    denied.parent.mkdir(parents=True)
    allowed.write_text("export const ok = true;\n", encoding="utf-8")
    denied.write_text("export const secret = true;\n", encoding="utf-8")
    captured = []

    class StubBackend:
        def generate(self, *, prompt, repo_root):
            captured.append(prompt)
            return review_response("Looks safe.")

    monkeypatch.setattr(agent, "build_agent_text_backend", lambda *_args, **_kwargs: StubBackend())
    scope = {
        "required": True,
        "source": "materialized_work_package",
        "write_allow": ["frontend/src/game/**"],
        "write_deny": ["frontend/src/game/generated/**"],
        "review_allow": ["frontend/src/game/**"],
        "review_deny": ["frontend/src/game/generated/**"],
    }

    result = agent.agent_review(
        make_state(tmp_path),
        agent.AgentReviewConfig(include_paths=["src/**"], backend={"type": "anthropic_sdk"}),
        {
            "permissions": {
                "filesystem": {
                    "read": scope["review_allow"],
                    "read_deny": scope["review_deny"],
                }
            },
            "execution_scope": scope,
        },
    )

    assert "frontend/src/game/main.js" in captured[0]
    assert "generated/secret.js" not in captured[0]
    payload = result["artifacts"][0]["payload"]
    assert payload["include_paths"] == ["frontend/src/game/**"]
    assert payload["deny_paths"] == ["frontend/src/game/generated/**"]
    assert payload["scope_source"] == "materialized_work_package"


def test_agent_usage_metadata_includes_token_and_cli_fields():
    usage = base.AgentUsage(
        backend="anthropic_sdk",
        model="claude-opus-4-8",
        effort="high",
        max_tokens=1000,
        input_tokens=10,
        output_tokens=5,
        cache_creation_tokens=2,
        cache_read_tokens=3,
        request_id="req-usage",
        latency_seconds=1.25,
    )

    assert usage.total_tokens == 15
    assert usage.to_metadata() == {
        "backend": "anthropic_sdk",
        "model": "claude-opus-4-8",
        "effort": "high",
        "max_tokens": 1000,
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_creation_tokens": 2,
        "cache_read_tokens": 3,
        "total_tokens": 15,
        "request_id": "req-usage",
        "latency_seconds": 1.25,
    }


def test_local_cli_logs_sanitized_command_and_content_free_failure(tmp_path, monkeypatch):
    events = []
    stderr = "secret-line-" + ("x" * 5000)

    def fake_run(command, **kwargs):
        assert "PROMPT" in command
        return subprocess.CompletedProcess(command, 2, stdout="", stderr=stderr)

    monkeypatch.setattr(local_cli, "_run_with_executable_fallback", fake_run)
    monkeypatch.setattr(local_cli, "log_event", lambda _logger, event, **fields: events.append((event, fields)))
    backend = local_cli.LocalCliBackend(
        command=["agent-cli", "--prompt", "{prompt}"],
        timeout_seconds=30,
        system_prompt="SYSTEM",
    )

    with pytest.raises(base.AgentBackendError, match="Agent CLI failed"):
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    started = next(fields for event, fields in events if event == "agent.local_cli.started")
    failed = next(fields for event, fields in events if event == "agent.local_cli.failed")
    assert started["command"] == ["agent-cli", "--prompt", "{prompt}"]
    assert "PROMPT" not in repr(events)
    assert failed["failure_source"] == "stderr"
    assert "secret-line" not in repr(events)
    assert "failure_tail" not in failed


def test_agent_implement_local_cli_failure_attaches_preflight_metadata(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("print('old')\n", encoding="utf-8")

    class TimeoutBackend:
        def generate_patch(self, *, prompt, repo_root):
            raise base.AgentBackendTimeoutError(
                "Agent CLI timed out",
                diagnostics={"failure_kind": "local_cli_timeout_no_output"},
            )

    monkeypatch.setattr(
        agent,
        "build_agent_patch_backend",
        lambda _config, **_kwargs: TimeoutBackend(),
    )

    with pytest.raises(base.AgentBackendTimeoutError) as caught:
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig(
                allowed_paths=["src/**"],
                backend={"type": "local_cli", "command": ["agent"], "timeout_seconds": 2},
            ),
            {
                "permissions": {
                    "commands": {"allow": [{"argv": ["agent"]}]},
                    "filesystem": {"write": ["src/**"]},
                }
            },
        )

    preflight = caught.value.diagnostics["preflight"]
    assert preflight["backend_type"] == "local_cli"
    assert preflight["command"] == ["agent"]
    assert preflight["effective_timeout_seconds"] == 2
    assert preflight["repo_root"] == str(tmp_path.resolve())
    assert preflight["allowed_paths"] == ["src/**"]
    assert preflight["denied_paths"] == []
    assert preflight["scope_source"] == "workflow_fallback"
    assert preflight["worktree_snapshot"]["file_count"] >= 2
    assert preflight["worktree_snapshot"]["digest"]
    assert "print('old')" not in repr(preflight)


def test_agent_implement_generates_patch_artifacts_without_writing(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("print('old')\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-print('old')\n+print('new')\n"
    stub_patch(monkeypatch, diff)

    result = agent.agent_implement(
        make_state(tmp_path),
        agent.AgentImplementConfig(
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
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
    assert diff_payload["backend_type"] == "anthropic_sdk"
    result_payload = result["artifacts"][1]["payload"]
    assert result_payload["status"] == "patch_generated"
    assert result_payload["applied"] is False
    assert result_payload["files_touched"] == ["src/hello.py"]
    assert result_payload["diff"] == diff
    assert result_payload["backend_type"] == "anthropic_sdk"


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
        agent.AgentImplementConfig(
            allowed_paths=["tests/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"write": ["tests/**"]}}},
    )

    assert result["artifacts"][0]["payload"]["files"] == ["tests/test_demo.py"]
    assert source.read_text(encoding="utf-8") == "assert False\n"


def test_agent_implement_rejects_response_without_diff(tmp_path, monkeypatch):
    prompts = stub_patch_sequence(monkeypatch, ["No patch here", "Still no patch"])

    with pytest.raises(agent.NodeFailedWithState) as exc_info:
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig(
                allowed_paths=["src/**"],
                backend={"type": "anthropic_sdk"},
            ),
            {"permissions": {"filesystem": {"write": ["src/**"]}}},
        )

    assert len(prompts) == 2
    failed_state = exc_info.value.state
    assert failed_state["status"] == "RUNNING"
    assert [artifact["type"] for artifact in failed_state["artifacts"]] == ["IMPLEMENT_RESULT"]
    artifact = failed_state["artifacts"][0]
    assert artifact["stage_status"] == "FAILED"
    payload = artifact["payload"]
    assert payload["status"] == "diff_extraction_failed"
    assert payload["initial_raw_response"] == {
        "text": "No patch here",
        "char_count": 13,
        "truncated": False,
    }
    assert payload["retry_raw_response"] == {
        "text": "Still no patch",
        "char_count": 14,
        "truncated": False,
    }
    assert payload["initial_extraction_error"] == "Agent response did not contain a unified diff"
    assert payload["retry_extraction_error"] == "Agent response did not contain a unified diff"
    assert payload["retry_attempted"] is True
    assert payload["retry_succeeded"] is False


def test_agent_implement_retries_non_diff_response_once(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    prompts = stub_patch_sequence(monkeypatch, ["I can do that.", diff])

    result = agent.agent_implement(
        make_state(tmp_path),
        agent.AgentImplementConfig(
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"write": ["src/**"]}}},
    )

    assert len(prompts) == 2
    assert "Rejected response:" in prompts[1]
    assert "I can do that." in prompts[1]
    assert "raw unified diff only" in prompts[1]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["payload"]["diff"] == diff
    result_payload = result["artifacts"][1]["payload"]
    assert result_payload["diff_extraction_retry_attempted"] is True
    assert result_payload["diff_extraction_retry_succeeded"] is True
    assert result_payload["initial_request_id"] == "req_1"
    assert result_payload["retry_request_id"] == "req_2"


@pytest.mark.parametrize(
    ("declared_count", "body_count"),
    [(53, 52), (15, 16)],
)
def test_agent_implement_normalizes_generated_hunk_counts_without_retry(
    tmp_path,
    monkeypatch,
    declared_count,
    body_count,
):
    additions = "".join(f"+line {index}\n" for index in range(body_count))
    malformed = (
        "--- /dev/null\n"
        "+++ b/src/generated.txt\n"
        f"@@ -0,0 +1,{declared_count} @@\n"
        f"{additions}"
    )
    prompts = stub_patch_sequence(monkeypatch, [malformed])

    result = agent.agent_implement(
        make_state(tmp_path),
        agent.AgentImplementConfig(
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"write": ["src/**"]}}},
    )

    assert len(prompts) == 1
    assert result["status"] == "SUCCEEDED"
    assert f"@@ -0,0 +1,{body_count} @@" in result["artifacts"][0]["payload"]["diff"]
    result_payload = result["artifacts"][1]["payload"]
    assert result_payload["diff_extraction_retry_attempted"] is False
    assert result_payload["diff_extraction_retry_succeeded"] is False


def test_agent_implement_retries_irreparable_diff_once(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    malformed = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ invalid @@\n-old\n+new\n"
    valid = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    prompts = stub_patch_sequence(monkeypatch, [malformed, valid])

    result = agent.agent_implement(
        make_state(tmp_path),
        agent.AgentImplementConfig(
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"write": ["src/**"]}}},
    )

    assert len(prompts) == 2
    assert "Invalid unified diff hunk header" in prompts[1]
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][0]["payload"]["diff"] == valid
    result_payload = result["artifacts"][1]["payload"]
    assert result_payload["diff_extraction_retry_attempted"] is True
    assert result_payload["diff_extraction_retry_succeeded"] is True


def test_agent_implement_fails_after_irreparable_diff_retry(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    malformed = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ invalid @@\n-old\n+new\n"
    prompts = stub_patch_sequence(monkeypatch, [malformed, malformed])

    with pytest.raises(agent.NodeFailedWithState) as exc_info:
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig(
                allowed_paths=["src/**"],
                backend={"type": "anthropic_sdk"},
            ),
            {"permissions": {"filesystem": {"write": ["src/**"]}}},
        )

    assert len(prompts) == 2
    failed_state = exc_info.value.state
    assert [artifact["type"] for artifact in failed_state["artifacts"]] == ["IMPLEMENT_RESULT"]
    artifact = failed_state["artifacts"][0]
    assert artifact["stage_status"] == "FAILED"
    payload = artifact["payload"]
    assert payload["status"] == "diff_extraction_failed"
    assert "Invalid unified diff hunk header" in payload["initial_extraction_error"]
    assert "Invalid unified diff hunk header" in payload["retry_extraction_error"]


def test_agent_implement_logs_patch_generation_without_response_body(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch_sequence(monkeypatch, ["I can do that.", diff])
    events = []
    monkeypatch.setattr(agent, "log_event", lambda _logger, event, **fields: events.append((event, fields)))

    result = agent.agent_implement(
        make_state(tmp_path),
        agent.AgentImplementConfig(
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"write": ["src/**"]}}},
    )

    event_names = [event for event, _fields in events]
    assert result["status"] == "SUCCEEDED"
    assert "agent.patch_generation.started" in event_names
    assert "agent.patch_extraction.initial_failed" in event_names
    assert "agent.patch_extraction.retry_completed" in event_names
    completed = next(fields for event, fields in events if event == "agent.patch_generation.completed")
    assert completed["retry_attempted"] is True
    assert completed["retry_succeeded"] is True
    assert completed["touched_file_count"] == 1
    logged_text = repr(events)
    assert diff not in logged_text
    assert "I can do that." not in logged_text
    assert "Update greeting" not in logged_text


def test_compiled_workflow_logs_node_lifecycle_without_state_payload(tmp_path, monkeypatch):
    events = []
    workflow = make_workflow(
        [
            {
                "id": "stub",
                "uses": "builtin:stub",
                "with": {},
            }
        ],
        {"llm": {"allow": False}},
    )
    registry = NodeRegistry()

    def node_fn(state, config, runtime):
        return {
            **state,
            "artifacts": [
                *state["artifacts"],
                {
                    "schema_version": 1,
                    "stage": "PLAN",
                    "stage_status": "COMPLETED",
                    "sequence": 1,
                    "type": "IMPLEMENT_PLAN",
                    "name": "Plan",
                    "payload": {"secret_payload": "do-not-log"},
                },
            ],
            "status": "SUCCEEDED",
        }

    registry.register(
        key="builtin:stub",
        stage="PLAN",
        artifact_type="IMPLEMENT_PLAN",
        node_fn=node_fn,
    )
    monkeypatch.setattr(
        "app.workflows.compiler.log_event",
        lambda _logger, event, **fields: events.append((event, fields)),
    )

    graph = compile_workflow(workflow, registry)
    result = graph.invoke(make_state(tmp_path))

    assert result["status"] == "SUCCEEDED"
    event_names = [event for event, _fields in events]
    assert "graph.node.started" in event_names
    assert "graph.node.completed" in event_names
    completed = next(fields for event, fields in events if event == "graph.node.completed")
    assert completed["task_id"] == "task-1"
    assert completed["node_id"] == "stub"
    assert completed["new_artifact_count"] == 1
    assert "do-not-log" not in repr(events)
    assert "Update greeting" not in repr(events)


def test_compiled_workflow_persists_failed_artifact_before_failing(tmp_path, monkeypatch):
    prompts = stub_patch_sequence(monkeypatch, ["No patch here", "Still no patch"])
    artifacts = []
    failures = []
    workflow = make_workflow(
        [
            {
                "id": "implement",
                "uses": "builtin:agent_implement",
                "with": {
                    "allowed_paths": ["src/**"],
                    "backend": {"type": "anthropic_sdk"},
                },
            }
        ],
        {
            "llm": {"allow": True},
            "filesystem": {"write": ["src/**"]},
        },
    )

    from app.platform_nodes.builtins.current_graph import build_default_registry

    graph = compile_workflow(
        workflow,
        build_default_registry(),
        callbacks=GraphCallbacks(
            on_artifact_completed=artifacts.append,
            on_step_failed=lambda event, exc: failures.append((event, exc)),
        ),
    )

    with pytest.raises(ValueError, match="unified diff"):
        graph.invoke(make_state(tmp_path))

    assert len(prompts) == 2
    assert len(artifacts) == 1
    assert artifacts[0].type == "IMPLEMENT_RESULT"
    assert artifacts[0].stage_status == "FAILED"
    assert artifacts[0].payload["status"] == "diff_extraction_failed"
    assert len(failures) == 1
    assert failures[0][0].stage_status == "FAILED"
    assert isinstance(failures[0][1], ValueError)


def test_agent_implement_rejects_path_outside_allowed_paths(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "hello.py").write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)

    with pytest.raises(generic.PermissionError, match="allowed_paths"):
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig(
                allowed_paths=["tests/**"],
                backend={"type": "anthropic_sdk"},
            ),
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
            agent.AgentImplementConfig(
                allowed_paths=["src/**"],
                backend={"type": "anthropic_sdk"},
            ),
            {"permissions": {"filesystem": {"write": ["tests/**"]}}},
        )


def test_agent_implement_rejects_unsafe_allowed_paths(tmp_path, monkeypatch):
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)

    with pytest.raises(generic.PermissionError, match="cannot contain"):
        agent.agent_implement(
            make_state(tmp_path),
            agent.AgentImplementConfig.model_construct(
                allowed_paths=["../src/**"],
                backend=agent.LocalCliBackendConfig(),
            ),
            {"permissions": {"filesystem": {"write": ["src/**"]}}},
        )


def test_requirement_breakdown_emits_requirement_package(tmp_path, monkeypatch):
    stub_text(monkeypatch, "Goal: ship it")

    result = agent.requirement_breakdown(
        make_state(tmp_path),
        agent.RequirementBreakdownConfig(
            instruction="Break it down",
            backend={"type": "anthropic_sdk"},
        ),
        {},
    )

    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == ["REQUIREMENT_PACKAGE"]
    payload = result["artifacts"][0]["payload"]
    assert payload["package"] == "Goal: ship it"
    assert payload["model"] == "claude-opus-4-8"


def test_agent_plan_emits_implementation_plan(tmp_path, monkeypatch):
    stub_text(monkeypatch, "Summary: implement it safely")
    state = make_state(tmp_path)
    state["artifacts"] = [
        {
            "type": "REQUIREMENT_PACKAGE",
            "name": "Requirement package",
            "payload": {"node_id": "requirement_breakdown", "package": "Goal: ship it"},
        }
    ]

    result = agent.agent_plan(
        state,
        agent.AgentPlanConfig(
            instruction="Plan it",
            backend={"type": "anthropic_sdk"},
        ),
        {},
    )

    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "REQUIREMENT_PACKAGE",
        "IMPLEMENTATION_PLAN",
    ]
    payload = result["artifacts"][1]["payload"]
    assert payload["plan"] == "Summary: implement it safely"
    assert payload["model"] == "claude-opus-4-8"
    assert payload["backend_type"] == "anthropic_sdk"


def test_agent_implement_in_worktree_applies_patch_inside_worktree(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    source = worktree / "src" / "hello.py"
    source.parent.mkdir(parents=True)
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)

    result = agent.agent_implement_in_worktree(
        make_state(tmp_path),
        agent.AgentImplementInWorktreeConfig(
            worktree_path=str(worktree),
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"write": ["src/**"]}}},
    )

    assert result["status"] == "SUCCEEDED"
    assert source.read_text(encoding="utf-8") == "new\n"
    assert result["artifacts"][0]["payload"]["applied"] is True
    assert result["artifacts"][0]["payload"]["worktree_path"] == str(worktree.resolve())


def test_agent_implement_in_worktree_uses_materialized_frontend_scope(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    source = worktree / "frontend" / "src" / "game" / "config.mjs"
    source.parent.mkdir(parents=True)
    source.write_text("old\n", encoding="utf-8")
    diff = (
        "--- a/frontend/src/game/config.mjs\n"
        "+++ b/frontend/src/game/config.mjs\n"
        "@@ -1 +1 @@\n-old\n+new\n"
    )
    stub_patch(monkeypatch, diff)
    execution_scope = {
        "required": True,
        "source": "materialized_work_package",
        "write_allow": ["frontend/src/game/**"],
        "write_deny": ["frontend/src/game/generated/**"],
        "review_paths": ["frontend/src/game/**"],
    }

    result = agent.agent_implement_in_worktree(
        make_state(tmp_path),
        agent.AgentImplementInWorktreeConfig(
            worktree_path=str(worktree),
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {
            "permissions": {
                "filesystem": {
                    "write": execution_scope["write_allow"],
                    "write_deny": execution_scope["write_deny"],
                }
            },
            "workflow_permissions": {"filesystem": {"write": ["**/*"]}},
            "execution_scope": execution_scope,
        },
    )

    assert result["status"] == "SUCCEEDED"
    assert source.read_text(encoding="utf-8") == "new\n"
    assert result["artifacts"][1]["payload"]["allowed_paths"] == ["frontend/src/game/**"]


def test_agent_implement_in_worktree_scope_preflight_runs_before_backend(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    calls = []
    monkeypatch.setattr(
        agent,
        "build_agent_patch_backend",
        lambda *_args, **_kwargs: calls.append("backend"),
    )

    with pytest.raises(generic.PermissionError, match="exceeds workflow"):
        agent.agent_implement_in_worktree(
            make_state(tmp_path),
            agent.AgentImplementInWorktreeConfig(
                worktree_path=str(worktree),
                allowed_paths=["src/**"],
                backend={"type": "anthropic_sdk"},
            ),
            {
                "permissions": {"filesystem": {"write": ["frontend/**"]}},
                "workflow_permissions": {"filesystem": {"write": ["src/**"]}},
                "execution_scope": {
                    "required": True,
                    "source": "materialized_work_package",
                    "write_allow": ["frontend/**"],
                    "write_deny": [],
                    "review_paths": ["frontend/**"],
                },
            },
        )

    assert calls == []


def test_agent_implement_in_worktree_rejects_backend_direct_mutation(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    allowed = worktree / "src" / "hello.py"
    denied = worktree / "secrets.txt"
    allowed.parent.mkdir(parents=True)
    allowed.write_text("old\n", encoding="utf-8")

    class MutatingBackend:
        def generate_patch(self, *, prompt, repo_root):
            denied.write_text("leaked\n", encoding="utf-8")
            return agent.AgentPatchResponse(
                text="--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
            )

    monkeypatch.setattr(
        agent,
        "build_agent_patch_backend",
        lambda *_args, **_kwargs: MutatingBackend(),
    )

    with pytest.raises(generic.PermissionError, match="modified the worktree directly"):
        agent.agent_implement_in_worktree(
            make_state(tmp_path),
            agent.AgentImplementInWorktreeConfig(
                worktree_path=str(worktree),
                allowed_paths=["src/**"],
                backend={"type": "anthropic_sdk"},
            ),
            {"permissions": {"filesystem": {"write": ["src/**"]}}},
        )

    assert allowed.read_text(encoding="utf-8") == "old\n"


def test_agent_implement_in_worktree_records_git_canonical_diff(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    init_git_repo(worktree)
    source = worktree / "src" / "hello.py"
    source.parent.mkdir(parents=True)
    source.write_text("old\n", encoding="utf-8")
    git_commit_all(worktree, "initial")
    diff = "--- src/hello.py\n+++ src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    stub_patch(monkeypatch, diff)

    result = agent.agent_implement_in_worktree(
        make_state(tmp_path),
        agent.AgentImplementInWorktreeConfig(
            worktree_path=str(worktree),
            allowed_paths=["src/**"],
            backend={"type": "anthropic_sdk"},
        ),
        {"permissions": {"filesystem": {"write": ["src/**"]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert source.read_text(encoding="utf-8") == "new\n"
    assert payload["diff"].startswith("diff --git a/src/hello.py b/src/hello.py\n")
    assert "--- a/src/hello.py\n+++ b/src/hello.py\n" in payload["diff"]
    assert payload["files"] == ["src/hello.py"]
    assert result["artifacts"][1]["payload"]["diff"] == payload["diff"]


def test_diff_summary_emits_stage_three_contract_from_implement_result(tmp_path):
    diff = "--- a/auth/login.py\n+++ b/auth/login.py\n@@ -1 +1 @@\n-old\n+new\n"
    state = make_state(tmp_path)
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "IMPLEMENT_RESULT",
            "name": "Agent worktree implementation result",
            "payload": {
                "node_id": "implement",
                "status": "patch_applied",
                "applied": True,
                "files_touched": ["auth/login.py"],
                "diff": diff,
                "worktree_path": str(tmp_path / "worktree"),
                "backend_type": "anthropic_sdk",
                "model": "claude-opus-4-8",
                "effort": "high",
                "request_id": "req_impl",
                "usage": {"total_tokens": 10},
            },
        }
    ]

    result = agent.diff_summary(
        state,
        agent.DiffSummaryConfig(source_node="implement"),
        {},
    )

    assert result["status"] == "SUCCEEDED"
    artifact = result["artifacts"][-1]
    assert artifact["type"] == "DIFF_SUMMARY"
    payload = artifact["payload"]
    assert payload["files_changed"] == ["auth/login.py"]
    assert payload["changed_files"] == ["auth/login.py"]
    assert payload["patch"] == diff
    assert payload["diff_preview"] == diff
    assert payload["diff_truncated"] is False
    assert payload["implementation_log"]["worktree_path"] == str(tmp_path / "worktree")
    assert payload["implementation_log"]["applied"] is True
    assert payload["implementation_log"]["status"] == "patch_applied"
    assert payload["implementation_log"]["request_id"] == "req_impl"
    assert payload["risk_notes"] == ["Touches high-risk area(s): auth."]
    assert payload["test_recommendations"] == [
        "Run project verification and targeted tests for changed files."
    ]


def test_diff_summary_falls_back_to_diff_preview(tmp_path):
    diff = "--- a/tests/test_demo.py\n+++ b/tests/test_demo.py\n@@ -1 +1 @@\n-0\n+1\n"
    state = make_state(tmp_path)
    state["artifacts"] = [
        {
            "sequence": 1,
            "type": "DIFF_PREVIEW",
            "name": "Agent patch",
            "payload": {
                "node_id": "implement",
                "applied": False,
                "files": ["tests/test_demo.py"],
                "diff": diff,
            },
        }
    ]

    result = agent.diff_summary(
        state,
        agent.DiffSummaryConfig(source_node="implement", max_diff_chars=10),
        {},
    )

    payload = result["artifacts"][-1]["payload"]
    assert payload["files_changed"] == ["tests/test_demo.py"]
    assert payload["patch"] == diff
    assert payload["diff_preview"] == diff[:10]
    assert payload["diff_truncated"] is True
    assert payload["implementation_log"]["source_artifact_type"] == "DIFF_PREVIEW"
    assert payload["test_recommendations"] == ["Run the updated test suite."]


def test_diff_summary_requires_implementation_artifact(tmp_path):
    with pytest.raises(ValueError, match="No implementation artifact found"):
        agent.diff_summary(
            make_state(tmp_path),
            agent.DiffSummaryConfig(),
            {},
        )


def test_agent_configs_default_to_local_cli_backend():
    implement = agent.AgentImplementConfig(allowed_paths=["src/**"])
    implement_cli = agent.AgentImplementCliConfig(allowed_paths=["src/**"])
    review = agent.AgentReviewConfig()
    requirement = agent.RequirementBreakdownConfig()
    plan = agent.AgentPlanConfig()

    assert implement.backend.type == "local_cli"
    assert implement.backend.profile == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE
    assert implement_cli.backend.profile == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE
    resolved = resolve_local_cli_backend_config(implement.backend)
    assert resolved.command == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND
    assert resolved.timeout_seconds == 600
    assert review.backend.type == "local_cli"
    assert review.backend.profile == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE
    assert requirement.backend.type == "local_cli"
    assert requirement.backend.profile is None
    assert plan.backend.type == "local_cli"
    assert plan.backend.profile is None
    review_resolved = resolve_local_cli_backend_config(review.backend)
    assert review_resolved.command == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND


def test_builtin_backend_profiles_include_general_and_patch_profiles():
    config = backend_profiles.builtin_backend_profiles()

    claude_code = config.profiles[backend_profiles.DEFAULT_LOCAL_CLI_PROFILE]
    claude_patch = config.profiles[backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE]
    assert claude_code.command == backend_profiles.DEFAULT_LOCAL_CLI_COMMAND
    assert claude_patch.command == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND
    assert "--permission-mode" in claude_code.command
    assert "--permission-mode" not in claude_patch.command
    assert claude_patch.command[-2:] == ["--output-format", "text"]


def test_local_cli_patch_profile_resolves_without_profile_file(tmp_path):
    settings = Settings(agent_backend_profiles_path=str(tmp_path / "missing-profiles.yaml"))

    resolved = resolve_local_cli_backend_config(
        LocalCliBackendConfig(profile=backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE),
        settings=settings,
    )

    assert resolved.profile == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE
    assert resolved.command == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND
    assert resolved.timeout_seconds == backend_profiles.DEFAULT_LOCAL_CLI_TIMEOUT_SECONDS


def test_local_cli_profile_timeout_can_inherit_global_default(tmp_path):
    settings = Settings(agent_backend_profiles_path=str(tmp_path / "missing-profiles.yaml"))

    resolved = resolve_local_cli_backend_config(
        LocalCliBackendConfig(profile=backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE),
        settings=settings,
        default_timeout_seconds=1800,
    )

    assert resolved.command == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND
    assert resolved.timeout_seconds == 1800


def test_local_cli_profile_timeout_precedence_uses_node_then_profile_then_global(tmp_path):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        """version: 1
profiles:
  claude_patch:
    type: local_cli
    command:
      - custom-agent
    timeout_seconds: 222
""",
        encoding="utf-8",
    )
    settings = Settings(agent_backend_profiles_path=str(profiles_path))

    profile_resolved = resolve_local_cli_backend_config(
        LocalCliBackendConfig(profile=backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE),
        settings=settings,
        default_timeout_seconds=1800,
    )
    node_resolved = resolve_local_cli_backend_config(
        LocalCliBackendConfig(
            profile=backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE,
            timeout_seconds=333,
        ),
        settings=settings,
        default_timeout_seconds=1800,
    )

    assert profile_resolved.timeout_seconds == 222
    assert node_resolved.timeout_seconds == 333


def test_local_cli_patch_profile_can_be_overridden_by_profile_file(tmp_path):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        """version: 1
profiles:
  claude_patch:
    type: local_cli
    command:
      - custom-agent
      - patch
    timeout_seconds: 222
""",
        encoding="utf-8",
    )
    settings = Settings(agent_backend_profiles_path=str(profiles_path))

    resolved = resolve_local_cli_backend_config(
        LocalCliBackendConfig(profile=backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE),
        settings=settings,
    )

    assert resolved.command == ["custom-agent", "patch"]
    assert resolved.timeout_seconds == 222


def test_local_cli_patch_profile_uses_builtin_when_existing_file_omits_it(tmp_path):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        """version: 1
profiles:
  claude_code:
    type: local_cli
    command:
      - claude
      - -p
""",
        encoding="utf-8",
    )
    settings = Settings(agent_backend_profiles_path=str(profiles_path))

    resolved = resolve_local_cli_backend_config(
        LocalCliBackendConfig(profile=backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE),
        settings=settings,
    )

    assert resolved.command == backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND


def test_local_cli_profile_resolution_rejects_malformed_profile_file(tmp_path):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        "version: 1\nprofiles:\n  claude_patch:\n    type: local_cli\n    command: []\n",
        encoding="utf-8",
    )
    settings = Settings(agent_backend_profiles_path=str(profiles_path))

    with pytest.raises(base.AgentBackendError, match="Invalid local CLI backend profiles config"):
        resolve_local_cli_backend_config(
            LocalCliBackendConfig(profile=backend_profiles.DEFAULT_PATCH_LOCAL_CLI_PROFILE),
            settings=settings,
        )


def test_agent_implement_config_accepts_explicit_anthropic_sdk_backend():
    config = agent.AgentImplementConfig.model_validate(
        {
            "allowed_paths": ["src/**"],
            "backend": {"type": "anthropic_sdk"},
        }
    )

    assert config.backend.type == "anthropic_sdk"


@pytest.mark.parametrize("config_cls", [AnthropicSdkBackendConfig, LocalCliBackendConfig])
def test_agent_backend_timeout_bounds(config_cls):
    assert config_cls(timeout_seconds=3600).timeout_seconds == 3600
    with pytest.raises(ValidationError):
        config_cls(timeout_seconds=0)
    with pytest.raises(ValidationError):
        config_cls(timeout_seconds=3601)


def test_local_cli_profile_timeout_is_optional_and_bounded():
    profile = backend_profiles.LocalCliProfileConfig(command=["claude", "-p"])
    assert profile.timeout_seconds is None
    assert backend_profiles.LocalCliProfileConfig(
        command=["claude", "-p"],
        timeout_seconds=3600,
    ).timeout_seconds == 3600
    with pytest.raises(ValidationError):
        backend_profiles.LocalCliProfileConfig(command=["claude", "-p"], timeout_seconds=3601)


def test_build_agent_text_backend_uses_global_runtime_limit_for_local_cli(monkeypatch):
    captured = {}

    class StubLocalCliBackend:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(backend_registry, "LocalCliBackend", StubLocalCliBackend)
    monkeypatch.setattr(
        backend_registry,
        "resolve_runtime_limits",
        lambda: SimpleNamespace(agent_backend_timeout_seconds=1444),
    )
    config = SimpleNamespace(
        backend=LocalCliBackendConfig(command=["agent-cli"]),
        model="claude-opus-4-8",
        effort="high",
        max_tokens=1000,
    )

    backend_registry.build_agent_text_backend(
        config,
        system_prompt="SYSTEM",
        output_label="patch",
    )

    assert captured["command"] == ["agent-cli"]
    assert captured["timeout_seconds"] == 1444



def test_anthropic_sdk_backend_passes_timeout_and_disables_retries(tmp_path, monkeypatch):
    captured = {}

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def get_final_message(self):
            return SimpleNamespace(
                _request_id="req-sdk",
                usage={"input_tokens": 3, "output_tokens": 5},
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text="done")],
            )

    class FakeMessages:
        def stream(self, **kwargs):
            captured["stream"] = kwargs
            return FakeStream()

    class FakeAnthropicClient:
        def __init__(self, **kwargs):
            captured["client"] = kwargs
            self.messages = FakeMessages()

    fake_anthropic = SimpleNamespace(
        Anthropic=FakeAnthropicClient,
        APITimeoutError=TimeoutError,
    )
    monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic)

    response = AnthropicSdkBackend(
        model="claude-opus-4-8",
        effort="high",
        max_tokens=1000,
        system_prompt="SYSTEM",
        output_label="patch",
        timeout_seconds=77,
    ).generate(prompt="PROMPT", repo_root=tmp_path)

    assert captured["client"] == {"timeout": 77.0, "max_retries": 0}
    assert captured["stream"]["model"] == "claude-opus-4-8"
    assert response.text == "done"
    assert response.usage.timeout_seconds == 77


def test_anthropic_sdk_backend_converts_timeout(tmp_path, monkeypatch):
    class FakeMessages:
        def stream(self, **kwargs):
            raise TimeoutError("timeout")

    class FakeAnthropicClient:
        def __init__(self, **kwargs):
            self.messages = FakeMessages()

    fake_anthropic = SimpleNamespace(
        Anthropic=FakeAnthropicClient,
        APITimeoutError=TimeoutError,
    )
    monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic)

    backend = AnthropicSdkBackend(
        model="claude-opus-4-8",
        effort="high",
        max_tokens=1000,
        system_prompt="SYSTEM",
        output_label="patch",
        timeout_seconds=77,
    )

    with pytest.raises(base.AgentBackendTimeoutError, match="timed out after 77 seconds"):
        backend.generate(prompt="PROMPT", repo_root=tmp_path)



def test_agent_implement_cli_generates_patch_artifacts_without_writing(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=diff, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)

    result = agent.agent_implement_cli(
        make_state(tmp_path),
        agent.AgentImplementCliConfig(
            allowed_paths=["src/**"],
            backend={"type": "local_cli", "command": ["claude", "-p"], "timeout_seconds": 123},
        ),
        {
            "permissions": {
                "commands": {"allow": [{"argv": ["claude"]}]},
                "filesystem": {"write": ["src/**"]},
            }
        },
    )

    assert captured["argv"] == ["claude", "-p", "--append-system-prompt", agent.SYSTEM_PROMPT]
    assert "Return raw unified diff only" in captured["input"]
    assert "System instructions:" not in captured["input"]
    assert captured["cwd"] == str(tmp_path)
    assert captured["shell"] is False
    assert captured["timeout"] == 123
    assert source.read_text(encoding="utf-8") == "old\n"
    diff_payload = result["artifacts"][0]["payload"]
    assert diff_payload["source"] == "agent_implement_cli"
    assert diff_payload["backend_type"] == "local_cli"
    assert diff_payload["files"] == ["src/hello.py"]
    result_payload = result["artifacts"][1]["payload"]
    assert result_payload["status"] == "patch_generated"
    assert result_payload["files_touched"] == ["src/hello.py"]
    assert result_payload["usage"]["backend"] == "local_cli"
    assert result_payload["usage"]["command"] == ["claude", "-p"]
    assert result_payload["usage"]["timeout_seconds"] == 123
    assert result_payload["usage"]["exit_code"] == 0
    assert result_payload["usage"]["stdout_bytes"] == len(diff.encode("utf-8"))
    assert result_payload["usage"]["stderr_bytes"] == 0


def test_agent_implement_cli_rejects_unallowlisted_command(tmp_path):
    with pytest.raises(generic.PermissionError, match="Command is not allowed"):
        agent.agent_implement_cli(
            make_state(tmp_path),
            agent.AgentImplementCliConfig(
                allowed_paths=["src/**"],
                backend={"type": "local_cli", "command": ["claude", "-p"]},
            ),
            {
                "permissions": {
                    "commands": {"allow": [{"argv": ["codex"]}]},
                    "filesystem": {"write": ["src/**"]},
                }
            },
        )


def test_agent_implement_cli_inherits_default_backend_from_compiled_workflow(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=diff, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    workflow = make_workflow(
        [
            {
                "id": "implement",
                "uses": "builtin:agent_implement_cli",
                "with": {"allowed_paths": ["src/**"]},
            },
        ],
        {
            "llm": {"allow": True},
            "commands": {"allow": [{"argv": ["claude"]}]},
            "filesystem": {"write": ["src/**"]},
        },
        {
            "agent_backend": {
                "type": "local_cli",
                "command": ["claude", "-p"],
                "timeout_seconds": 321,
            }
        },
    )

    from app.platform_nodes.builtins.current_graph import build_default_registry

    result = compile_workflow(workflow, build_default_registry()).invoke(make_state(tmp_path))

    assert result["status"] == "SUCCEEDED"
    assert captured["argv"][0:2] == ["claude", "-p"]
    assert captured["timeout"] == 321
    assert source.read_text(encoding="utf-8") == "old\n"
    assert result["artifacts"][0]["payload"]["backend_type"] == "local_cli"


def test_agent_implement_cli_backend_overrides_default_backend(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=diff, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    workflow = make_workflow(
        [
            {
                "id": "implement",
                "uses": "builtin:agent_implement_cli",
                "with": {
                    "allowed_paths": ["src/**"],
                    "backend": {"type": "local_cli", "command": ["codex", "exec"]},
                },
            },
        ],
        {
            "llm": {"allow": True},
            "commands": {"allow": [{"argv": ["codex"]}]},
            "filesystem": {"write": ["src/**"]},
        },
        {
            "agent_backend": {
                "type": "local_cli",
                "command": ["claude", "-p"],
                "timeout_seconds": 321,
            }
        },
    )

    from app.platform_nodes.builtins.current_graph import build_default_registry

    compile_workflow(workflow, build_default_registry()).invoke(make_state(tmp_path))

    assert captured["argv"][0:2] == ["codex", "exec"]
    assert captured["timeout"] == 321


def test_agent_implement_cli_without_backend_uses_default_local_cli(tmp_path, monkeypatch):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=diff, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    workflow = make_workflow(
        [
            {
                "id": "implement",
                "uses": "builtin:agent_implement_cli",
                "with": {"allowed_paths": ["src/**"]},
            },
        ],
        {
            "llm": {"allow": True},
            "commands": {"allow": [{"argv": ["claude"]}]},
            "filesystem": {"write": ["src/**"]},
        },
    )

    from app.platform_nodes.builtins.current_graph import build_default_registry

    result = compile_workflow(workflow, build_default_registry()).invoke(make_state(tmp_path))

    assert result["status"] == "SUCCEEDED"
    assert captured["argv"][0:2] == ["claude", "-p"]
    assert result["artifacts"][0]["payload"]["backend_type"] == "local_cli"


def test_agent_implement_honors_default_local_cli_backend(tmp_path, monkeypatch):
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
        {
            "llm": {"allow": True},
            "commands": {"allow": [{"argv": ["claude"]}]},
            "filesystem": {"write": ["src/**"]},
        },
        {"agent_backend": {"type": "local_cli", "command": ["claude", "-p"]}},
    )

    from app.platform_nodes.builtins.current_graph import build_default_registry

    result = compile_workflow(workflow, build_default_registry()).invoke(make_state(tmp_path))

    assert result["artifacts"][0]["payload"]["backend_type"] == "local_cli"


def test_workflow_default_agent_backend_uses_default_command():
    workflow = make_workflow(
        [
            {
                "id": "implement",
                "uses": "builtin:agent_implement_cli",
                "with": {"allowed_paths": ["src/**"]},
            },
        ],
        {
            "llm": {"allow": True},
            "commands": {"allow": [{"argv": ["claude"]}]},
            "filesystem": {"write": ["src/**"]},
        },
        {"agent_backend": {"type": "local_cli"}},
    )

    resolved = resolve_local_cli_backend_config(workflow.spec.defaults.agent_backend)
    assert resolved.command == backend_profiles.DEFAULT_LOCAL_CLI_COMMAND


def test_agent_implement_cli_uses_profile_backend_config(tmp_path, monkeypatch):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        """version: 1
profiles:
  claude_code:
    type: local_cli
    command:
      - claude.cmd
      - -p
    timeout_seconds: 222
""",
        encoding="utf-8",
    )
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=diff, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    monkeypatch.setattr(
        backend_profiles,
        "get_settings",
        lambda: Settings(agent_backend_profiles_path=str(profiles_path)),
    )

    result = agent.agent_implement_cli(
        make_state(tmp_path),
        agent.AgentImplementCliConfig(
            allowed_paths=["src/**"],
            backend={"type": "local_cli", "profile": "claude_code"},
        ),
        {
            "permissions": {
                "commands": {"allow": [{"profile": "claude_code"}]},
                "filesystem": {"write": ["src/**"]},
            }
        },
    )

    assert result["status"] == "SUCCEEDED"
    assert captured["argv"][0:2] == ["claude.cmd", "-p"]
    assert captured["timeout"] == 222


def test_agent_implement_cli_profile_timeout_can_be_overridden(tmp_path, monkeypatch):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        """version: 1
profiles:
  claude_code:
    type: local_cli
    command:
      - claude
      - -p
    timeout_seconds: 222
""",
        encoding="utf-8",
    )
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=diff, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    monkeypatch.setattr(
        backend_profiles,
        "get_settings",
        lambda: Settings(agent_backend_profiles_path=str(profiles_path)),
    )

    agent.agent_implement_cli(
        make_state(tmp_path),
        agent.AgentImplementCliConfig(
            allowed_paths=["src/**"],
            backend={"type": "local_cli", "profile": "claude_code", "timeout_seconds": 333},
        ),
        {
            "permissions": {
                "commands": {"allow": [{"profile": "claude_code"}]},
                "filesystem": {"write": ["src/**"]},
            }
        },
    )

    assert captured["timeout"] == 333


def test_agent_implement_cli_profile_can_use_argv_permission(tmp_path, monkeypatch):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        """version: 1
profiles:
  claude_code:
    type: local_cli
    command:
      - claude
      - -p
""",
        encoding="utf-8",
    )
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    monkeypatch.setattr(
        local_cli.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout=diff, stderr=""),
    )
    monkeypatch.setattr(
        backend_profiles,
        "get_settings",
        lambda: Settings(agent_backend_profiles_path=str(profiles_path)),
    )

    result = agent.agent_implement_cli(
        make_state(tmp_path),
        agent.AgentImplementCliConfig(
            allowed_paths=["src/**"],
            backend={"type": "local_cli", "profile": "claude_code"},
        ),
        {
            "permissions": {
                "commands": {"allow": [{"argv": ["claude"]}]},
                "filesystem": {"write": ["src/**"]},
            }
        },
    )

    assert result["status"] == "SUCCEEDED"


def test_agent_implement_cli_default_patch_profile_can_use_profile_permission(
    tmp_path, monkeypatch
):
    source = tmp_path / "src" / "hello.py"
    source.parent.mkdir()
    source.write_text("old\n", encoding="utf-8")
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=diff, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)

    result = agent.agent_implement_cli(
        make_state(tmp_path),
        agent.AgentImplementCliConfig(allowed_paths=["src/**"]),
        {
            "permissions": {
                "commands": {"allow": [{"profile": "claude_patch"}]},
                "filesystem": {"write": ["src/**"]},
            }
        },
    )

    assert result["status"] == "SUCCEEDED"
    assert captured["argv"] == [
        *backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND,
        "--append-system-prompt",
        agent.SYSTEM_PROMPT,
    ]
    assert "Return raw unified diff only" in captured["input"]


def test_agent_implement_cli_default_patch_profile_rejects_other_profile_permission(tmp_path):
    with pytest.raises(generic.PermissionError, match="Command is not allowed"):
        agent.agent_implement_cli(
            make_state(tmp_path),
            agent.AgentImplementCliConfig(allowed_paths=["src/**"]),
            {
                "permissions": {
                    "commands": {"allow": [{"profile": "claude_code"}]},
                    "filesystem": {"write": ["src/**"]},
                }
            },
        )


def test_agent_review_default_patch_profile_can_use_profile_permission(tmp_path, monkeypatch):
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="Looks safe.\n", stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)

    result = agent.agent_review(
        make_state(tmp_path),
        agent.AgentReviewConfig(),
        {
            "permissions": {
                "commands": {"allow": [{"profile": "claude_patch"}]},
                "filesystem": {"read": ["**/*"]},
            }
        },
    )

    assert result["status"] == "SUCCEEDED"
    assert captured["argv"] == [
        *backend_profiles.DEFAULT_PATCH_LOCAL_CLI_COMMAND,
        "--append-system-prompt",
        agent.REVIEW_SYSTEM_PROMPT,
    ]
    assert result["artifacts"][0]["type"] == "AGENT_REVIEW_RESULT"
    assert result["artifacts"][0]["payload"]["review"] == "Looks safe."


def test_local_cli_backend_extracts_json_result(tmp_path, monkeypatch):
    diff = "--- a/src/hello.py\n+++ b/src/hello.py\n@@ -1 +1 @@\n-old\n+new\n"
    payload = '{"type":"result","result":"' + diff.replace("\n", "\\n") + '"}'

    def fake_run(argv, **kwargs):
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"
        return subprocess.CompletedProcess(argv, 0, stdout=payload, stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    backend = local_cli.LocalCliBackend(
        command=["claude", "-p", "--output-format", "json"],
        timeout_seconds=123,
        system_prompt="system",
    )

    result = backend.generate_patch(prompt="prompt", repo_root=tmp_path)

    assert result.text == diff.rstrip()


def test_local_cli_backend_handles_missing_output_streams(tmp_path, monkeypatch):
    monkeypatch.setattr(
        local_cli.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, stdout=None, stderr=None),
    )
    backend = local_cli.LocalCliBackend(
        command=["agent"],
        timeout_seconds=123,
        system_prompt="system",
    )

    with pytest.raises(base.AgentBackendError, match="Agent CLI failed: exit 1"):
        backend.generate(prompt="prompt", repo_root=tmp_path)


def test_local_cli_backend_adds_claude_system_prompt_flag(tmp_path, monkeypatch):
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    backend = local_cli.LocalCliBackend(
        command=["claude", "-p", "--input-format", "text", "--output-format", "text"],
        timeout_seconds=123,
        system_prompt="PATCH CONTRACT",
    )

    backend.generate(prompt="Build snake game", repo_root=tmp_path)

    assert captured["argv"] == [
        "claude",
        "-p",
        "--input-format",
        "text",
        "--output-format",
        "text",
        "--append-system-prompt",
        "PATCH CONTRACT",
    ]
    assert captured["input"] == "Build snake game"
    assert "System instructions:" not in captured["input"]


def test_local_cli_backend_does_not_duplicate_claude_system_prompt_flag(
    tmp_path, monkeypatch
):
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    backend = local_cli.LocalCliBackend(
        command=["claude", "-p", "--append-system-prompt", "existing"],
        timeout_seconds=123,
        system_prompt="system",
    )

    backend.generate(prompt="prompt", repo_root=tmp_path)

    assert captured["argv"] == [
        "claude",
        "-p",
        "--append-system-prompt",
        "existing",
    ]
    assert captured["input"] == "prompt"
    assert captured["argv"].count("--append-system-prompt") == 1


def test_local_cli_backend_replaces_prompt_placeholders(tmp_path, monkeypatch):
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    backend = local_cli.LocalCliBackend(
        command=["agent", "--system", "{system_prompt}", "--prompt", "{prompt}", "--json"],
        timeout_seconds=123,
        system_prompt="system",
    )

    backend.generate(prompt="prompt", repo_root=tmp_path)

    assert captured["argv"] == [
        "agent",
        "--system",
        "system",
        "--prompt",
        "prompt",
        "--json",
    ]


def test_local_cli_backend_uses_neutral_labels_for_non_claude_fallback(
    tmp_path, monkeypatch
):
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    backend = local_cli.LocalCliBackend(
        command=["agent", "exec"],
        timeout_seconds=123,
        system_prompt="system",
    )

    backend.generate(prompt="prompt", repo_root=tmp_path)

    assert captured["argv"] == [
        "agent",
        "exec",
        "Role and output contract:\n\nsystem\n\nTask request:\n\nprompt",
    ]
    assert "System instructions:" not in captured["argv"][-1]
    assert "User prompt:" not in captured["argv"][-1]


def test_local_cli_backend_does_not_fallback_to_claude_cmd(tmp_path, monkeypatch):
    attempts = []

    def fake_run(argv, **kwargs):
        attempts.append(argv)
        raise FileNotFoundError("claude")

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    backend = local_cli.LocalCliBackend(
        command=["claude", "-p"],
        timeout_seconds=123,
        system_prompt="system",
    )

    with pytest.raises(base.AgentBackendError, match="Agent CLI failed to start"):
        backend.generate(prompt="prompt", repo_root=tmp_path)

    assert [attempt[0:2] for attempt in attempts] == [["claude", "-p"]]


def test_local_cli_backend_does_not_fallback_for_other_commands(tmp_path, monkeypatch):
    attempts = []

    def fake_run(argv, **kwargs):
        attempts.append(argv)
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(local_cli.subprocess, "run", fake_run)
    backend = local_cli.LocalCliBackend(
        command=["codex", "exec"],
        timeout_seconds=123,
        system_prompt="system",
    )

    with pytest.raises(base.AgentBackendError, match="Agent CLI failed to start"):
        backend.generate(prompt="prompt", repo_root=tmp_path)

    assert [attempt[0:2] for attempt in attempts] == [["codex", "exec"]]


def test_agent_implement_cli_profile_rejects_unknown_profile(tmp_path, monkeypatch):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text("version: 1\nprofiles: {}\n", encoding="utf-8")
    monkeypatch.setattr(
        backend_profiles,
        "get_settings",
        lambda: Settings(agent_backend_profiles_path=str(profiles_path)),
    )

    with pytest.raises(base.AgentBackendError, match="profile not found: missing"):
        agent.agent_implement_cli(
            make_state(tmp_path),
            agent.AgentImplementCliConfig(
                allowed_paths=["src/**"],
                backend={"type": "local_cli", "profile": "missing"},
            ),
            {
                "permissions": {
                    "commands": {"allow": [{"profile": "missing"}]},
                    "filesystem": {"write": ["src/**"]},
                }
            },
        )


def test_agent_implement_cli_profile_override_command_requires_argv_permission(
    tmp_path, monkeypatch
):
    profiles_path = tmp_path / "profiles.yaml"
    profiles_path.write_text(
        """version: 1
profiles:
  claude_code:
    type: local_cli
    command:
      - claude
      - -p
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        backend_profiles,
        "get_settings",
        lambda: Settings(agent_backend_profiles_path=str(profiles_path)),
    )

    with pytest.raises(generic.PermissionError, match="Command is not allowed"):
        agent.agent_implement_cli(
            make_state(tmp_path),
            agent.AgentImplementCliConfig(
                allowed_paths=["src/**"],
                backend={
                    "type": "local_cli",
                    "profile": "claude_code",
                    "command": ["evil"],
                },
            ),
            {
                "permissions": {
                    "commands": {"allow": [{"profile": "claude_code"}]},
                    "filesystem": {"write": ["src/**"]},
                }
            },
        )


def test_local_cli_backend_raises_on_failures(tmp_path, monkeypatch):
    backend = local_cli.LocalCliBackend(
        command=["agent"],
        timeout_seconds=10,
        system_prompt="system",
    )

    monkeypatch.setattr(
        local_cli.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, stdout="", stderr="boom"),
    )
    with pytest.raises(base.AgentBackendError, match="Agent CLI failed: exit 1"):
        backend.generate_patch(prompt="prompt", repo_root=tmp_path)

    monkeypatch.setattr(
        local_cli.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout="", stderr=""),
    )
    with pytest.raises(base.AgentBackendEmptyOutputError, match="empty"):
        backend.generate_patch(prompt="prompt", repo_root=tmp_path)

    def raise_timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=10)

    monkeypatch.setattr(local_cli.subprocess, "run", raise_timeout)
    with pytest.raises(base.AgentBackendTimeoutError, match="timed out"):
        backend.generate_patch(prompt="prompt", repo_root=tmp_path)


def test_compiled_workflow_stops_after_failed_return_state(tmp_path):
    calls = []
    failures = []
    completions = []
    registry = NodeRegistry()

    def first_node(state, _config, _runtime):
        calls.append("first")
        return {**state, "status": "SUCCEEDED"}

    def failed_node(state, _config, _runtime):
        calls.append("failed")
        return {**state, "status": "FAILED"}

    def final_node(state, _config, _runtime):
        calls.append("final")
        return {**state, "status": "SUCCEEDED"}

    registry.register(
        key="test:first",
        stage="INTAKE",
        artifact_type="INTAKE_SUMMARY",
        node_fn=first_node,
        config_schema=EmptyNodeConfig,
    )
    registry.register(
        key="test:failed",
        stage="VERIFY",
        artifact_type="VERIFY_RESULT",
        node_fn=failed_node,
        config_schema=EmptyNodeConfig,
    )
    registry.register(
        key="test:final",
        stage="DELIVER",
        artifact_type="DELIVERY_REPORT",
        node_fn=final_node,
        config_schema=EmptyNodeConfig,
    )
    workflow = make_workflow(
        [
            {"id": "first", "uses": "test:first"},
            {"id": "failed", "uses": "test:failed", "needs": ["first"]},
            {"id": "final", "uses": "test:final", "needs": ["failed"]},
        ],
        {},
    )

    result = compile_workflow(
        workflow,
        registry,
        callbacks=GraphCallbacks(
            on_step_failed=lambda event, exc: failures.append((event, exc)),
            on_step_completed=completions.append,
        ),
    ).invoke(make_state(tmp_path))

    assert result["status"] == "FAILED"
    assert calls == ["first", "failed"]
    assert [event.node_id for event in completions] == ["first"]
    assert len(failures) == 1
    assert failures[0][0].node_id == "failed"
    assert failures[0][0].stage_status == "FAILED"
    assert str(failures[0][1]) == "Workflow node returned FAILED status"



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
        {
            "llm": {"allow": True},
            "commands": {"allow": [{"argv": ["claude"]}]},
            "filesystem": {"write": ["src/**"]},
        },
    )

    from app.platform_nodes.builtins.current_graph import build_default_registry

    result = compile_workflow(workflow, build_default_registry()).invoke(make_state(tmp_path))

    assert result["status"] == "SUCCEEDED"
    assert source.read_text(encoding="utf-8") == "old\n"
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "DIFF_PREVIEW",
        "IMPLEMENT_RESULT",
    ]

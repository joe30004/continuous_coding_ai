import pytest
from pydantic import ValidationError

from app.platform_nodes.builtins.current_graph import build_default_registry
from app.workflows.loader import (
    BUILTIN_WORKFLOW_PATHS,
    DEFAULT_WORKFLOW_PATH,
    load_default_workflow,
    load_workflow_yaml,
    load_workflow_yaml_text,
    workflow_normalized_json,
    workflow_sha256,
)
from app.workflows.validator import WorkflowValidationError, validate_workflow


def test_load_workflow_yaml_text_and_hash_helpers_match_file_loader():
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")

    from_text = load_workflow_yaml_text(yaml_text)
    from_file = load_default_workflow()

    assert from_text == from_file
    assert workflow_normalized_json(from_text) == workflow_normalized_json(from_file)
    assert workflow_sha256(from_text).startswith("sha256:")
    assert workflow_sha256(from_text) == workflow_sha256(from_file)


def test_default_workflow_yaml_matches_current_builtin_flow():
    workflow = load_default_workflow()

    assert workflow.api_version == "task-manager/v1"
    assert workflow.kind == "Workflow"
    assert workflow.metadata.id == "default_builtin"
    assert workflow.metadata.version == 1
    assert workflow.spec.entrypoint == "intake"
    assert [(node.id, node.uses, node.needs) for node in workflow.spec.nodes] == [
        ("intake", "builtin:intake", []),
        ("explore", "builtin:explore", ["intake"]),
        ("plan", "builtin:plan", ["explore"]),
        ("verify", "builtin:verify", ["plan"]),
        ("deliver", "builtin:deliver", ["verify"]),
    ]


def test_default_workflow_validates_against_builtin_registry():
    validate_workflow(load_default_workflow(), build_default_registry())


def test_default_registry_includes_generic_stage_2_nodes():
    registry = build_default_registry()

    assert "builtin:write_files" in registry.keys()
    assert "builtin:apply_patch" in registry.keys()
    assert "builtin:run_command" in registry.keys()
    assert "builtin:agent_implement" in registry.keys()
    assert "builtin:agent_implement_cli" in registry.keys()
    assert registry.get("builtin:write_files").capabilities == ("filesystem.write",)
    assert registry.get("builtin:run_command").capabilities == ("process.exec",)
    assert registry.get("builtin:agent_implement").capabilities == ("llm.call",)
    assert registry.get("builtin:agent_implement_cli").capabilities == (
        "llm.call",
        "process.exec",
    )


def test_default_registry_includes_buildin_nodes_with_metadata():
    registry = build_default_registry()
    expected = {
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
        "builtin:run_tests",
        "builtin:run_lint",
        "builtin:run_typecheck",
        "builtin:agent_review",
    }

    assert expected.issubset(set(registry.keys()))
    http_node = registry.get("builtin:http_request")
    assert http_node.title == "HTTP request"
    assert http_node.capabilities == ("network.http",)
    assert http_node.output_artifacts == ("HTTP_RESPONSE",)
    upload_node = registry.get("builtin:upload_artifact")
    assert upload_node.capabilities == ("filesystem.read",)


def test_static_file_generation_workflow_validates_against_builtin_registry():
    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name("static_file_generation_v1.yaml"))

    validate_workflow(workflow, build_default_registry())
    assert [(node.id, node.uses, node.needs) for node in workflow.spec.nodes] == [
        ("intake", "builtin:intake", []),
        ("implement", "builtin:write_files", ["intake"]),
        ("verify", "builtin:run_command", ["implement"]),
        ("deliver", "builtin:deliver", ["verify"]),
    ]


def test_agent_implement_preview_workflow_validates_against_builtin_registry():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )

    validate_workflow(workflow, build_default_registry())
    assert [(node.id, node.uses, node.needs) for node in workflow.spec.nodes] == [
        ("intake", "builtin:intake", []),
        ("plan", "builtin:plan", ["intake"]),
        ("implement", "builtin:agent_implement", ["plan"]),
        ("deliver", "builtin:deliver", ["implement"]),
    ]


@pytest.mark.parametrize(
    ("filename", "workflow_id", "expected_nodes"),
    [
        (
            "code_quality_check_v1.yaml",
            "code_quality_check",
            [
                ("intake", "builtin:intake", []),
                ("lint", "builtin:run_lint", ["intake"]),
                ("typecheck", "builtin:run_typecheck", ["lint"]),
                ("test", "builtin:run_tests", ["typecheck"]),
                ("deliver", "builtin:deliver", ["test"]),
            ],
        ),
        (
            "ci_test_v1.yaml",
            "ci_test",
            [
                ("intake", "builtin:intake", []),
                ("install", "builtin:run_command", ["intake"]),
                ("lint", "builtin:run_lint", ["install"]),
                ("typecheck", "builtin:run_typecheck", ["lint"]),
                ("test", "builtin:run_tests", ["typecheck"]),
                ("deliver", "builtin:deliver", ["test"]),
            ],
        ),
        (
            "agent_implement_v1.yaml",
            "agent_implement",
            [
                ("intake", "builtin:intake", []),
                ("explore", "builtin:explore", ["intake"]),
                ("plan", "builtin:plan", ["explore"]),
                ("implement", "builtin:agent_implement", ["plan"]),
                ("verify", "builtin:run_tests", ["implement"]),
                ("review", "builtin:agent_review", ["verify"]),
                ("deliver", "builtin:deliver", ["review"]),
            ],
        ),
        (
            "pr_review_v1.yaml",
            "pr_review",
            [
                ("intake", "builtin:intake", []),
                ("explore", "builtin:explore", ["intake"]),
                ("targeted_verify", "builtin:run_tests", ["explore"]),
                ("review", "builtin:agent_review", ["targeted_verify"]),
                ("deliver", "builtin:deliver", ["review"]),
            ],
        ),
        (
            "release_v1.yaml",
            "release",
            [
                ("intake", "builtin:intake", []),
                ("version_check", "builtin:run_command", ["intake"]),
                ("changelog", "builtin:run_command", ["version_check"]),
                ("full_test", "builtin:run_tests", ["changelog"]),
                ("build", "builtin:run_command", ["full_test"]),
                ("approval", "builtin:manual_approval", ["build"]),
                ("deliver", "builtin:deliver", ["approval"]),
            ],
        ),
    ],
)
def test_priority_software_workflows_validate_against_builtin_registry(
    filename, workflow_id, expected_nodes
):
    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name(filename))

    validate_workflow(workflow, build_default_registry())
    assert workflow.metadata.id == workflow_id
    assert [(node.id, node.uses, node.needs) for node in workflow.spec.nodes] == expected_nodes


def test_builtin_workflow_catalog_paths_exist_and_validate():
    registry = build_default_registry()
    for workflow_path in BUILTIN_WORKFLOW_PATHS:
        assert workflow_path.exists()
        validate_workflow(load_workflow_yaml(workflow_path), registry)


def test_agent_implement_cli_workflow_validates_with_command_permissions():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: cli-agent
  version: 1
  name: CLI Agent
spec:
  entrypoint: implement
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "src/**"
    commands:
      allow:
        - argv: ["claude"]
  nodes:
    - id: implement
      uses: builtin:agent_implement_cli
      with:
        allowed_paths:
          - "src/**"
        backend:
          type: local_cli
          command: ["claude", "-p"]
          timeout_seconds: 600
"""
    )

    validate_workflow(workflow, build_default_registry())


def test_workflow_validation_requires_llm_permission_for_agent_node():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )
    workflow.spec.permissions = {"filesystem": {"write": ["src/**", "tests/**"]}}

    with pytest.raises(WorkflowValidationError, match="llm.allow"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_requires_command_permission_for_agent_cli_node():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: cli-agent
  version: 1
  name: CLI Agent
spec:
  entrypoint: implement
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "src/**"
  nodes:
    - id: implement
      uses: builtin:agent_implement_cli
      with:
        allowed_paths:
          - "src/**"
        backend:
          type: local_cli
          command: ["claude", "-p"]
"""
    )

    with pytest.raises(WorkflowValidationError, match="commands.allow"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_invalid_agent_node_config():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )
    workflow.spec.nodes[2].config = {"allowed_paths": ["src/**"], "unknown": True}

    with pytest.raises(WorkflowValidationError, match="Invalid config"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_local_cli_backend_on_sdk_agent_node():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )
    workflow.spec.nodes[2].config = {
        "allowed_paths": ["src/**"],
        "backend": {"type": "local_cli", "command": ["claude", "-p"]},
    }

    with pytest.raises(WorkflowValidationError, match="Invalid config"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_invalid_agent_cli_node_config():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: cli-agent
  version: 1
  name: CLI Agent
spec:
  entrypoint: implement
  permissions:
    llm:
      allow: true
    commands:
      allow:
        - argv: ["claude"]
  nodes:
    - id: implement
      uses: builtin:agent_implement_cli
      with:
        allowed_paths:
          - "src/**"
        backend:
          type: local_cli
          command: []
"""
    )

    with pytest.raises(WorkflowValidationError, match="Invalid config"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_invalid_generic_node_config():
    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name("static_file_generation_v1.yaml"))
    workflow.spec.nodes[1].config = {"files": [{"path": "index.html"}]}

    with pytest.raises(WorkflowValidationError, match="Invalid config"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_requires_permissions_for_side_effect_nodes():
    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name("static_file_generation_v1.yaml"))
    workflow.spec.permissions = {"commands": {"allow": [{"argv": ["python"]}]}}

    with pytest.raises(WorkflowValidationError, match="filesystem.write"):
        validate_workflow(workflow, build_default_registry())

    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name("static_file_generation_v1.yaml"))
    workflow.spec.permissions = {"filesystem": {"write": ["index.html"]}}

    with pytest.raises(WorkflowValidationError, match="commands.allow"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_requires_new_buildin_permissions():
    registry = build_default_registry()
    cases = [
        (
            "builtin:http_request",
            {"url": "https://example.com"},
            {},
            "network.http.allow",
        ),
        (
            "builtin:upload_artifact",
            {"path": "report.txt"},
            {},
            "filesystem.read",
        ),
        (
            "builtin:download_artifact",
            {"path": "out.txt", "artifact_type": "DEBUG_INFO"},
            {},
            "filesystem.write",
        ),
        (
            "builtin:run_tests",
            {},
            {},
            "commands.allow",
        ),
        (
            "builtin:agent_review",
            {},
            {},
            "llm.allow",
        ),
        (
            "builtin:agent_implement_cli",
            {"allowed_paths": ["src/**"], "backend": {"command": ["claude"]}},
            {"llm": {"allow": True}},
            "commands.allow",
        ),
    ]
    for uses, config, permissions, expected_error in cases:
        workflow = load_workflow_yaml_text(
            "\n".join(
                [
                    "apiVersion: task-manager/v1",
                    "kind: Workflow",
                    "metadata:",
                    "  id: test",
                    "  version: 1",
                    "  name: Test",
                    "spec:",
                    "  entrypoint: step",
                    f"  permissions: {permissions}",
                    "  nodes:",
                    "    - id: step",
                    f"      uses: {uses}",
                    f"      with: {config}",
                ]
            )
        )
        with pytest.raises(WorkflowValidationError, match=expected_error):
            validate_workflow(workflow, registry)


def test_workflow_validation_rejects_unknown_node_type():
    workflow = load_default_workflow().model_copy(deep=True)
    workflow.spec.nodes[0].uses = "builtin:missing"

    with pytest.raises(WorkflowValidationError, match="Unknown node type"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_missing_dependency():
    workflow = load_default_workflow().model_copy(deep=True)
    workflow.spec.nodes[1].needs = ["missing"]

    with pytest.raises(WorkflowValidationError, match="depends on missing nodes"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_cycles():
    workflow = load_default_workflow().model_copy(deep=True)
    workflow.spec.nodes[0].needs = ["deliver"]

    with pytest.raises(WorkflowValidationError, match="acyclic"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_branching_until_parallel_runtime_exists():
    workflow = load_default_workflow().model_copy(deep=True)
    workflow.spec.nodes[2].needs = ["intake"]

    with pytest.raises(WorkflowValidationError, match="serial node chains"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_node_rejects_executable_yaml_fields():
    workflow = load_default_workflow().model_dump(by_alias=True)
    workflow["spec"]["nodes"][0]["python"] = "print('nope')"

    with pytest.raises(ValidationError):
        load_default_workflow().model_validate(workflow)

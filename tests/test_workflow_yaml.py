import pytest
from pydantic import ValidationError

from app.platform_nodes.builtins.current_graph import build_default_registry
from app.workflows.loader import (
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
    assert registry.get("builtin:write_files").capabilities == ("filesystem.write",)
    assert registry.get("builtin:run_command").capabilities == ("process.exec",)
    assert registry.get("builtin:agent_implement").capabilities == ("llm.call",)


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


def test_workflow_validation_requires_llm_permission_for_agent_node():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )
    workflow.spec.permissions = {"filesystem": {"write": ["src/**", "tests/**"]}}

    with pytest.raises(WorkflowValidationError, match="llm.allow"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_invalid_agent_node_config():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )
    workflow.spec.nodes[2].config = {"allowed_paths": ["src/**"], "unknown": True}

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

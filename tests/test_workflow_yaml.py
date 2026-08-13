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
from app.workflows.validator import WorkflowValidationError, resolve_node_config, validate_workflow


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
    assert workflow.metadata.category == "default"
    assert workflow.metadata.pinned is False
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


def test_workflow_metadata_accepts_display_fields_without_changing_hash():
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    baseline = load_workflow_yaml_text(yaml_text)
    with_display = load_workflow_yaml_text(
        yaml_text.replace(
            "  name: 默认任务流程",
            "  name: 默认任务流程\n  category: engineering\n  pinned: true",
            1,
        )
    )
    blank_category = load_workflow_yaml_text(
        yaml_text.replace("  name: 默认任务流程", "  name: 默认任务流程\n  category: ' '", 1)
    )

    assert with_display.metadata.category == "engineering"
    assert with_display.metadata.pinned is True
    assert blank_category.metadata.category == "default"
    assert workflow_sha256(with_display) == workflow_sha256(baseline)
    assert workflow_normalized_json(with_display) == workflow_normalized_json(baseline)


def test_default_registry_includes_generic_stage_2_nodes():
    registry = build_default_registry()

    assert "builtin:write_files" in registry.keys()
    assert "builtin:apply_patch" in registry.keys()
    assert "builtin:run_command" in registry.keys()
    assert "builtin:agent_implement" in registry.keys()
    assert "builtin:agent_implement_cli" in registry.keys()
    assert "builtin:requirement_breakdown" in registry.keys()
    assert "builtin:agent_explore" in registry.keys()
    assert "builtin:agent_implement_in_worktree" in registry.keys()
    assert "builtin:diff_summary" in registry.keys()
    assert "builtin:diff_review_package" in registry.keys()
    assert "builtin:delivery_report" in registry.keys()
    assert "builtin:git_worktree_create" in registry.keys()
    assert "builtin:git_merge_worktree_branch" in registry.keys()
    assert "builtin:git_commit" in registry.keys()
    assert "builtin:create_pr" in registry.keys()
    assert "builtin:run_verify" in registry.keys()
    assert "builtin:verification_autofix" in registry.keys()
    assert registry.get("builtin:write_files").capabilities == ("filesystem.write",)
    assert registry.get("builtin:run_command").capabilities == ("process.exec",)
    assert registry.get("builtin:agent_implement").capabilities == ("llm.call", "filesystem.write")
    assert registry.get("builtin:diff_summary").capabilities == ()
    assert registry.get("builtin:diff_summary").output_artifacts == ("DIFF_SUMMARY",)
    assert registry.get("builtin:diff_review_package").output_artifacts == (
        "DIFF_REVIEW_PACKAGE",
    )
    assert registry.get("builtin:create_pr").artifact_type == "PR_RESULT"
    assert registry.get("builtin:create_pr").output_artifacts == ("PR_RESULT",)
    assert registry.get("builtin:agent_implement_cli").capabilities == (
        "llm.call",
        "process.exec",
        "filesystem.write",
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
                ("apply_patch", "builtin:apply_patch", ["implement"]),
                ("verify", "builtin:run_tests", ["apply_patch"]),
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
                ("approval", "builtin:human_gate", ["build"]),
                ("deliver", "builtin:deliver", ["approval"]),
            ],
        ),
        (
            "security_scan_v1.yaml",
            "security_scan",
            [
                ("intake", "builtin:intake", []),
                ("dependency_scan", "builtin:run_command", ["intake"]),
                ("secret_scan", "builtin:run_command", ["dependency_scan"]),
                ("sast", "builtin:run_command", ["secret_scan"]),
                ("license_check", "builtin:run_command", ["sast"]),
                ("security_report", "builtin:noop", ["license_check"]),
                ("deliver", "builtin:deliver", ["security_report"]),
            ],
        ),
        (
            "dependency_update_v1.yaml",
            "dependency_update",
            [
                ("scheduled_intake", "builtin:intake", []),
                ("check_outdated", "builtin:run_command", ["scheduled_intake"]),
                ("update_deps", "builtin:noop", ["check_outdated"]),
                ("test", "builtin:run_tests", ["update_deps"]),
                ("approval", "builtin:human_gate", ["test"]),
                ("open_pr", "builtin:noop", ["approval"]),
                ("deliver", "builtin:deliver", ["open_pr"]),
            ],
        ),
        (
            "deploy_v1.yaml",
            "deploy",
            [
                ("intake", "builtin:intake", []),
                ("build", "builtin:run_command", ["intake"]),
                ("verify", "builtin:run_tests", ["build"]),
                ("deploy_staging", "builtin:noop", ["verify"]),
                ("smoke_test", "builtin:run_command", ["deploy_staging"]),
                ("approval", "builtin:human_gate", ["smoke_test"]),
                ("deploy_prod", "builtin:noop", ["approval"]),
                ("deliver", "builtin:deliver", ["deploy_prod"]),
            ],
        ),
        (
            "infra_plan_apply_v1.yaml",
            "infra_plan_apply",
            [
                ("intake", "builtin:intake", []),
                ("validate_iac", "builtin:run_command", ["intake"]),
                ("plan_infra", "builtin:run_command", ["validate_iac"]),
                ("review_approval", "builtin:manual_approval", ["plan_infra"]),
                ("apply", "builtin:noop", ["review_approval"]),
                ("deliver", "builtin:deliver", ["apply"]),
            ],
        ),
        (
            "issue_triage_v1.yaml",
            "issue_triage",
            [
                ("intake", "builtin:intake", []),
                ("classify", "builtin:noop", ["intake"]),
                ("duplicate_check", "builtin:noop", ["classify"]),
                ("label", "builtin:noop", ["duplicate_check"]),
                ("assign", "builtin:noop", ["label"]),
                ("respond", "builtin:noop", ["assign"]),
                ("deliver", "builtin:deliver", ["respond"]),
            ],
        ),
        (
            "docs_publish_v1.yaml",
            "docs_publish",
            [
                ("intake", "builtin:intake", []),
                ("doc_build", "builtin:run_command", ["intake"]),
                ("link_check", "builtin:run_command", ["doc_build"]),
                ("spell_check", "builtin:run_command", ["link_check"]),
                ("publish_docs", "builtin:noop", ["spell_check"]),
                ("deliver", "builtin:deliver", ["publish_docs"]),
            ],
        ),
        (
            "scheduled_maintenance_v1.yaml",
            "scheduled_maintenance",
            [
                ("scheduled_intake", "builtin:intake", []),
                ("run_maintenance", "builtin:run_command", ["scheduled_intake"]),
                ("verify", "builtin:run_command", ["run_maintenance"]),
                ("notify", "builtin:noop", ["verify"]),
                ("deliver", "builtin:deliver", ["notify"]),
            ],
        ),
        (
            "one_sentence_to_product_v1.yaml",
            "one_sentence_to_product",
            [
                ("intake", "builtin:intake", []),
                ("requirement_breakdown", "builtin:requirement_breakdown", ["intake"]),
                ("create_worktree", "builtin:git_worktree_create", ["requirement_breakdown"]),
                (
                    "implement_in_worktree",
                    "builtin:agent_implement_in_worktree",
                    ["create_worktree"],
                ),
                ("verify_in_worktree", "builtin:run_tests", ["implement_in_worktree"]),
                ("review", "builtin:agent_review", ["verify_in_worktree"]),
                ("commit_feature_branch", "builtin:git_commit", ["review"]),
                ("deliver", "builtin:deliver", ["commit_feature_branch"]),
            ],
        ),
        (
            "requirement_breakdown_v1.yaml",
            "requirement_breakdown",
            [
                ("intake", "builtin:intake", []),
                ("requirement_breakdown", "builtin:requirement_breakdown", ["intake"]),
                ("deliver", "builtin:deliver", ["requirement_breakdown"]),
            ],
        ),
        (
            "requirement_analysis_with_human_gate_v1.yaml",
            "requirement_analysis_with_human_gate",
            [
                ("intake", "builtin:intake", []),
                ("requirement_breakdown", "builtin:requirement_breakdown", ["intake"]),
                ("confirm_requirements", "builtin:human_gate", ["requirement_breakdown"]),
                ("deliver", "builtin:deliver", ["confirm_requirements"]),
            ],
        ),
        (
            "requirement_analysis_delivery_v1.yaml",
            "requirement_analysis_delivery",
            [
                ("intake", "builtin:intake", []),
                ("requirement_breakdown", "builtin:requirement_breakdown", ["intake"]),
                ("review_requirements", "builtin:human_gate", ["requirement_breakdown"]),
                (
                    "deliver_analysis_result",
                    "builtin:delivery_report",
                    ["review_requirements"],
                ),
            ],
        ),
        (
            "implementation_planning_v1.yaml",
            "implementation_planning",
            [
                ("plan_implementation", "builtin:agent_plan", []),
                ("design_gate", "builtin:human_gate", ["plan_implementation"]),
                ("deliver", "builtin:deliver", ["design_gate"]),
            ],
        ),
        (
            "agent_implementation_v1.yaml",
            "agent_implementation",
            [
                ("implement", "builtin:agent_implement_in_worktree", []),
                ("summarize_diff", "builtin:diff_summary", ["implement"]),
            ],
        ),
        (
            "development_implementation_v1.yaml",
            "development_implementation",
            [
                ("create_worktree", "builtin:git_worktree_create", []),
                (
                    "implement_in_worktree",
                    "builtin:agent_implement_in_worktree",
                    ["create_worktree"],
                ),
                ("verify_in_worktree", "builtin:run_verify", ["implement_in_worktree"]),
                ("review", "builtin:agent_review", ["verify_in_worktree"]),
                ("produce_patch_set", "builtin:patch_set", ["review"]),
            ],
        ),
        (
            "integration_merge_v1.yaml",
            "integration_merge",
            [
                ("arbiter", "builtin:integration_arbiter", []),
            ],
        ),
        (
            "real_agent_execution_v1.yaml",
            "real_agent_execution",
            [
                ("explore", "builtin:agent_explore", []),
                ("plan", "builtin:agent_plan", ["explore"]),
                ("create_worktree", "builtin:git_worktree_create", ["plan"]),
                (
                    "implement_in_worktree",
                    "builtin:agent_implement_in_worktree",
                    ["create_worktree"],
                ),
                ("repair_or_gate", "builtin:verification_autofix", ["implement_in_worktree"]),
                ("review", "builtin:agent_review", ["repair_or_gate"]),
                ("produce_patch_set", "builtin:patch_set", ["review"]),
                ("deliver", "builtin:delivery_report", ["produce_patch_set"]),
            ],
        ),
        (
            "verification_autofix_v1.yaml",
            "verification_autofix",
            [
                ("verification_autofix", "builtin:verification_autofix", []),
                ("deliver", "builtin:deliver", ["verification_autofix"]),
            ],
        ),
        (
            "diff_review_with_human_gate_v1.yaml",
            "diff_review_with_human_gate",
            [
                ("build_diff_review_package", "builtin:diff_review_package", []),
                ("diff_review_gate", "builtin:human_gate", ["build_diff_review_package"]),
                ("deliver", "builtin:deliver", ["diff_review_gate"]),
            ],
        ),
        (
            "pr_delivery_v1.yaml",
            "pr_delivery",
            [
                ("create_pr", "builtin:create_pr", []),
                ("deliver", "builtin:deliver", ["create_pr"]),
            ],
        ),
        (
            "delivery_report_v1.yaml",
            "delivery_report",
            [
                ("build_delivery_report", "builtin:delivery_report", []),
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
    if filename == "agent_implement_v1.yaml":
        nodes_by_id = {node.id: node for node in workflow.spec.nodes}
        assert nodes_by_id["apply_patch"].config["patch"] == "{{ artifacts.implement.diff }}"
        assert nodes_by_id["verify"].needs == ["apply_patch"]
    if filename == "requirement_analysis_delivery_v1.yaml":
        nodes_by_id = {node.id: node for node in workflow.spec.nodes}
        assert nodes_by_id["deliver_analysis_result"].config["input_artifacts"] == [
            "REQUIREMENT_PACKAGE"
        ]
        assert nodes_by_id["deliver_analysis_result"].config["required_artifacts"] == [
            "REQUIREMENT_PACKAGE"
        ]


def test_builtin_workflow_catalog_paths_exist_and_validate():
    registry = build_default_registry()
    for workflow_path in BUILTIN_WORKFLOW_PATHS:
        assert workflow_path.exists()
        validate_workflow(load_workflow_yaml(workflow_path), registry)


def test_workflow_isolation_metadata_accepts_capability_locks():
    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name("dependency_update_v1.yaml"))

    assert workflow.spec.isolation is not None
    assert workflow.spec.isolation.task_type == "dependency"
    assert workflow.spec.isolation.code_modification is True
    assert workflow.spec.isolation.capability_locks == ["dependencies"]
    assert workflow.spec.isolation.human_gate_required is True


def test_workflow_isolation_affected_paths_parse_normalize_and_dedupe():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: affected-paths
  version: 1
  name: Affected Paths
spec:
  entrypoint: intake
  isolation:
    task_type: code
    affected_paths:
      - ./app/workflows/models.py
      - app//workflows//models.py
      - tests/test_workflow_yaml.py
  nodes:
    - id: intake
      uses: builtin:intake
"""
    )

    assert workflow.spec.isolation.affected_paths == [
        "app/workflows/models.py",
        "tests/test_workflow_yaml.py",
    ]


@pytest.mark.parametrize("path", ["/absolute.py", "C:/repo/file.py", "../escape.py", "https://example.com/a.py", "app/*/x.py"])
def test_workflow_isolation_rejects_unsafe_affected_paths(path):
    with pytest.raises(ValidationError):
        load_workflow_yaml_text(
            f"""
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: bad-affected-path
  version: 1
  name: Bad Affected Path
spec:
  entrypoint: intake
  isolation:
    task_type: code
    affected_paths:
      - {path}
  nodes:
    - id: intake
      uses: builtin:intake
"""
        )


def _write_workflow(*, maximum: str, allowed: str):
    return load_workflow_yaml_text(
        f"""
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: write-scope
  version: 1
  name: Write Scope
spec:
  entrypoint: implement
  permissions:
    filesystem:
      write: ["{maximum}"]
    llm:
      allow: true
  nodes:
    - id: implement
      uses: builtin:agent_implement_in_worktree
      with:
        worktree_path: .worktree
        allowed_paths: ["{allowed}"]
        backend:
          type: anthropic_sdk
"""
    )


def test_repository_wide_pattern_is_static_maximum_not_node_fallback():
    validate_workflow(_write_workflow(maximum="**/*", allowed="frontend/**"), build_default_registry())

    with pytest.raises(WorkflowValidationError, match="repository-wide fallback"):
        validate_workflow(_write_workflow(maximum="**/*", allowed="**/*"), build_default_registry())


def test_node_fallback_must_be_contained_by_static_write_maximum():
    with pytest.raises(WorkflowValidationError, match="exceeds spec.permissions.filesystem.write"):
        validate_workflow(_write_workflow(maximum="src/**", allowed="frontend/**"), build_default_registry())


def test_agent_implement_preview_fallback_is_write_bounded():
    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml"))
    workflow.spec.permissions["filesystem"]["write"] = ["src/**"]

    with pytest.raises(WorkflowValidationError, match="exceeds spec.permissions.filesystem.write"):
        validate_workflow(workflow, build_default_registry())


@pytest.mark.parametrize(
    "maximum",
    [
        "../escape.py",
        ".git/**",
        ".GIT/**",
        ".task-manager/**",
        "C:relative.py",
        "src/*",
        "frontend/src/**/Snake3D*",
    ],
)
def test_static_write_maximum_rejects_unsafe_patterns(maximum):
    with pytest.raises(WorkflowValidationError, match="filesystem.write"):
        validate_workflow(_write_workflow(maximum=maximum, allowed="src/**"), build_default_registry())


@pytest.mark.parametrize(
    "read_pattern",
    [
        "../escape.py",
        ".git/**",
        ".task-manager/**",
        "C:relative.py",
        "src/*",
        "frontend/src/**/Snake3D*",
    ],
)
def test_static_read_maximum_rejects_unsafe_patterns(read_pattern):
    workflow = _write_workflow(maximum="src/**", allowed="src/**")
    workflow.spec.permissions["filesystem"]["read"] = [read_pattern]

    with pytest.raises(WorkflowValidationError, match="filesystem.read"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_isolation_rejects_unknown_capability():
    with pytest.raises(ValidationError):
        load_workflow_yaml_text(
            """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: bad-capability
  version: 1
  name: Bad Capability
spec:
  entrypoint: intake
  isolation:
    task_type: code
    capability_locks:
      - unknown_domain
  nodes:
    - id: intake
      uses: builtin:intake
"""
        )


def test_workflow_isolation_requires_human_gate_for_gated_capabilities():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: release-no-gate
  version: 1
  name: Release No Gate
spec:
  entrypoint: intake
  isolation:
    task_type: release
    capability_locks:
      - release
    human_gate_required: true
  nodes:
    - id: intake
      uses: builtin:intake
"""
    )

    with pytest.raises(WorkflowValidationError, match="builtin:human_gate"):
        validate_workflow(workflow, build_default_registry())


def test_one_sentence_to_product_workflow_declares_three_phases():
    workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name("one_sentence_to_product_v1.yaml"))

    assert [phase.id for phase in workflow.spec.phases] == ["understand", "implement", "integrate"]
    assert [phase.name for phase in workflow.spec.phases] == ["需求理解", "开发实现", "集成合并"]
    assert [phase.order for phase in workflow.spec.phases] == [1, 2, 3]
    assert all(phase.description for phase in workflow.spec.phases)
    assert {node.phase for node in workflow.spec.nodes} == {"understand", "implement", "integrate"}
    assert workflow.metadata.category == "engineering"
    assert workflow.metadata.pinned is True


def test_pipeline_workflows_are_engineering_pinned_workflows():
    for filename, phase_ids in [
        ("requirement_breakdown_v1.yaml", ["understand"]),
        ("requirement_analysis_with_human_gate_v1.yaml", ["understand", "gate"]),
        ("requirement_analysis_delivery_v1.yaml", ["analyze", "review", "deliver"]),
        ("implementation_planning_v1.yaml", ["plan", "gate"]),
        ("agent_implementation_v1.yaml", ["implement", "summarize"]),
        ("development_implementation_v1.yaml", ["implement"]),
        ("integration_merge_v1.yaml", ["integrate"]),
        ("diff_review_with_human_gate_v1.yaml", ["review", "gate"]),
        ("pr_delivery_v1.yaml", ["pr", "deliver"]),
        ("delivery_report_v1.yaml", ["deliver"]),
    ]:
        workflow = load_workflow_yaml(DEFAULT_WORKFLOW_PATH.with_name(filename))

        assert workflow.metadata.category == "engineering"
        assert workflow.metadata.pinned is True
        assert [phase.id for phase in workflow.spec.phases] == phase_ids
        assert {node.phase for node in workflow.spec.nodes} == set(phase_ids)


def test_workflow_validation_rejects_duplicate_phase_ids():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: duplicate-phases
  version: 1
  name: Duplicate phases
spec:
  entrypoint: intake
  phases:
    - id: plan
      name: Plan
    - id: plan
      name: Plan again
  nodes:
    - id: intake
      uses: builtin:intake
      phase: plan
"""
    )

    with pytest.raises(WorkflowValidationError, match="Duplicate workflow phase id: plan"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_node_phase_without_phase_definitions():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: missing-phase-definitions
  version: 1
  name: Missing phase definitions
spec:
  entrypoint: intake
  nodes:
    - id: intake
      uses: builtin:intake
      phase: plan
"""
    )

    with pytest.raises(WorkflowValidationError, match="require spec.phases definitions"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_rejects_unknown_node_phase():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: unknown-node-phase
  version: 1
  name: Unknown node phase
spec:
  entrypoint: intake
  phases:
    - id: plan
      name: Plan
  nodes:
    - id: intake
      uses: builtin:intake
      phase: missing
"""
    )

    with pytest.raises(WorkflowValidationError, match="reference missing phases: missing"):
        validate_workflow(workflow, build_default_registry())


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
    workflow.spec.permissions = {
        "commands": {"allow": [{"argv": ["claude"]}]},
        "filesystem": {"write": ["src/**", "tests/**"]},
    }

    with pytest.raises(WorkflowValidationError, match="llm.allow"):
        validate_workflow(workflow, build_default_registry())


@pytest.mark.parametrize(
    ("uses", "config"),
    [
        ("builtin:agent_implement", {"allowed_paths": ["src/**"]}),
        ("builtin:agent_implement_cli", {"allowed_paths": ["src/**"]}),
        (
            "builtin:agent_implement_in_worktree",
            {"allowed_paths": ["src/**"], "worktree_path": "{{ task.project.repo_path }}"},
        ),
        ("builtin:agent_review", {}),
        ("builtin:requirement_breakdown", {}),
    ],
)
def test_workflow_validation_requires_command_permission_for_local_cli_agent_nodes(uses, config):
    workflow = load_workflow_yaml_text(
        "\n".join(
            [
                "apiVersion: task-manager/v1",
                "kind: Workflow",
                "metadata:",
                "  id: cli-agent",
                "  version: 1",
                "  name: CLI Agent",
                "spec:",
                "  entrypoint: step",
                "  permissions:",
                "    llm:",
                "      allow: true",
                "    filesystem:",
                "      write:",
                "        - \"src/**\"",
                "  nodes:",
                "    - id: step",
                f"      uses: {uses}",
                f"      with: {config}",
            ]
        )
    )

    with pytest.raises(WorkflowValidationError, match="commands.allow"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_accepts_backend_timeout_overrides():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: timeout-overrides
  version: 1
  name: Timeout Overrides
spec:
  entrypoint: implement
  defaults:
    agent_backend:
      type: anthropic_sdk
      timeout_seconds: 1800
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "src/**"
  nodes:
    - id: implement
      uses: builtin:agent_implement
      with:
        allowed_paths:
          - "src/**"
        backend:
          type: anthropic_sdk
          timeout_seconds: 2400
"""
    )

    validate_workflow(workflow, build_default_registry())
    resolved = resolve_node_config(workflow, workflow.spec.nodes[0])
    assert resolved["backend"] == {"type": "anthropic_sdk", "timeout_seconds": 2400}


@pytest.mark.parametrize("timeout_seconds", [0, 3601])
def test_workflow_validation_rejects_invalid_backend_timeout(timeout_seconds):
    workflow = load_workflow_yaml_text(
        f"""
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: invalid-timeout
  version: 1
  name: Invalid Timeout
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
      uses: builtin:agent_implement
      with:
        allowed_paths:
          - "src/**"
        backend:
          type: anthropic_sdk
          timeout_seconds: {timeout_seconds}
"""
    )

    with pytest.raises(WorkflowValidationError, match="timeout_seconds"):
        validate_workflow(workflow, build_default_registry())



def test_workflow_validation_rejects_invalid_agent_node_config():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )
    workflow.spec.nodes[2].config = {"allowed_paths": ["src/**"], "unknown": True}

    with pytest.raises(WorkflowValidationError, match="Invalid config"):
        validate_workflow(workflow, build_default_registry())


def test_workflow_validation_accepts_local_cli_backend_on_agent_node():
    workflow = load_workflow_yaml(
        DEFAULT_WORKFLOW_PATH.with_name("agent_implement_preview_v1.yaml")
    )
    workflow.spec.nodes[2].config = {
        "allowed_paths": ["src/**"],
        "backend": {"type": "local_cli", "command": ["claude", "-p"]},
    }
    workflow.spec.permissions = {
        "llm": {"allow": True},
        "commands": {"allow": [{"argv": ["claude"]}]},
        "filesystem": {"write": ["src/**"]},
    }

    validate_workflow(workflow, build_default_registry())


def test_workflow_default_agent_backend_merges_into_backend_aware_nodes():
    registry = build_default_registry()
    cases = [
        ("builtin:agent_implement", {"allowed_paths": ["src/**"]}),
        ("builtin:agent_implement_cli", {"allowed_paths": ["src/**"]}),
        (
            "builtin:agent_implement_in_worktree",
            {"allowed_paths": ["src/**"], "worktree_path": "{{ task.project.repo_path }}"},
        ),
        ("builtin:agent_review", {}),
        ("builtin:requirement_breakdown", {}),
    ]
    for uses, config in cases:
        workflow = load_workflow_yaml_text(
            "\n".join(
                [
                    "apiVersion: task-manager/v1",
                    "kind: Workflow",
                    "metadata:",
                    "  id: default-backend",
                    "  version: 1",
                    "  name: Default Backend",
                    "spec:",
                    "  entrypoint: step",
                    "  defaults:",
                    "    agent_backend:",
                    "      type: local_cli",
                    "      command: [\"codex\", \"exec\"]",
                    "      timeout_seconds: 321",
                    "  permissions:",
                    "    llm:",
                    "      allow: true",
                    "    commands:",
                    "      allow:",
                    "        - argv: [\"codex\"]",
                    "    filesystem:",
                    "      write:",
                    "        - \"src/**\"",
                    "  nodes:",
                    "    - id: step",
                    f"      uses: {uses}",
                    f"      with: {config}",
                ]
            )
        )

        validate_workflow(workflow, registry)


def test_workflow_default_agent_backend_profile_merges_into_backend_aware_nodes():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: profile-default
  version: 1
  name: Profile Default
spec:
  entrypoint: implement
  defaults:
    agent_backend:
      type: local_cli
      profile: claude_code
  permissions:
    llm:
      allow: true
    commands:
      allow:
        - profile: claude_code
    filesystem:
      write:
        - "src/**"
  nodes:
    - id: implement
      uses: builtin:agent_implement_cli
      with:
        allowed_paths:
          - "src/**"
"""
    )

    validate_workflow(workflow, build_default_registry())
    assert workflow.spec.defaults.agent_backend.profile == "claude_code"


def test_workflow_default_agent_backend_merges_into_agent_review_config():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: review-default
  version: 1
  name: Review Default
spec:
  entrypoint: review
  defaults:
    agent_backend:
      type: local_cli
      profile: claude_patch
      timeout_seconds: 321
  permissions:
    llm:
      allow: true
    commands:
      allow:
        - profile: claude_patch
    filesystem:
      read:
        - "**/*"
  nodes:
    - id: review
      uses: builtin:agent_review
      with: {}
"""
    )

    validate_workflow(workflow, build_default_registry())
    resolved = resolve_node_config(workflow, workflow.spec.nodes[0])
    assert resolved["backend"] == {
        "type": "local_cli",
        "profile": "claude_patch",
        "command": None,
        "timeout_seconds": 321,
    }



def test_workflow_validation_accepts_agent_review_with_profile_permission():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: review-profile
  version: 1
  name: Review Profile
spec:
  entrypoint: review
  permissions:
    llm:
      allow: true
    commands:
      allow:
        - profile: claude_patch
    filesystem:
      read:
        - "**/*"
  nodes:
    - id: review
      uses: builtin:agent_review
      with: {}
"""
    )

    validate_workflow(workflow, build_default_registry())



def test_workflow_node_backend_profile_can_override_default_profile():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: profile-override
  version: 1
  name: Profile Override
spec:
  entrypoint: implement
  defaults:
    agent_backend:
      type: local_cli
      profile: claude_code
      timeout_seconds: 321
  permissions:
    llm:
      allow: true
    commands:
      allow:
        - profile: codex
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
          profile: codex
"""
    )

    validate_workflow(workflow, build_default_registry())


def test_workflow_node_backend_type_override_skips_default_backend_merge():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: sdk-override
  version: 1
  name: SDK Override
spec:
  entrypoint: implement
  defaults:
    agent_backend:
      type: local_cli
      command: ["claude", "-p"]
      timeout_seconds: 321
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "src/**"
  nodes:
    - id: implement
      uses: builtin:agent_implement
      with:
        allowed_paths:
          - "src/**"
        backend:
          type: anthropic_sdk
"""
    )

    validate_workflow(workflow, build_default_registry())


def test_workflow_anthropic_sdk_default_backend_does_not_require_command_permission():
    workflow = load_workflow_yaml_text(
        """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: sdk-default
  version: 1
  name: SDK Default
spec:
  entrypoint: implement
  defaults:
    agent_backend:
      type: anthropic_sdk
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "src/**"
  nodes:
    - id: implement
      uses: builtin:agent_implement
      with:
        allowed_paths:
          - "src/**"
"""
    )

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
            {"backend": {"type": "anthropic_sdk"}},
            {},
            "llm.allow",
        ),
        (
            "builtin:agent_implement_cli",
            {"allowed_paths": ["src/**"], "backend": {"command": ["claude"]}},
            {"llm": {"allow": True}, "filesystem": {"write": ["src/**"]}},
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

from requirement_planning.core import (
    ComplexityAssessment,
    PlanDecomposition,
    PlanDraft,
    PlanningContext,
    PlanStepDraft,
    RequirementAnalysis,
    RequirementInput,
    apply_prediction_hints_to_plan,
    build_rule_prediction_bundle,
    default_planning_policy,
    merge_prediction_bundles,
)
from requirement_planning.core.predictions import (
    AUTOMATION_IMPACT_HINTS_KEY,
    AffectedAreaHint,
    AffectedPathHint,
    AutomationPredictionBundle,
    CapabilityLockHint,
    HumanGateHint,
    IsolationHint,
    TaskSplitHint,
    VerificationHint,
    prediction_bundle_to_automation_impact_hints,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def _complexity(size: str = "M") -> ComplexityAssessment:
    return ComplexityAssessment(
        size=size,
        score=6,
        dimension_scores={dimension: 1 for dimension in COMPLEXITY_DIMENSIONS},
    )


def _analysis() -> RequirementAnalysis:
    return RequirementAnalysis(
        normalized_goal="Plan automation impact",
        in_scope=["database migration", "auth permissions"],
        out_of_scope=[],
        assumptions=[],
        unclear_points=[],
        acceptance_criteria=["Hints are advisory"],
        risk_signals=["database", "auth", "deployment"],
        suggested_context_needs=["api"],
    )


def test_rule_prediction_bundle_derives_advisory_areas_paths_capabilities_and_gates():
    context = PlanningContext(
        affected_areas=["frontend"],
        constraints=["Do not acquire locks during planning."],
        metadata={
            "project": {
                "pathOwnershipCatalog": [
                    {"area": "api", "path": "app/api/**"},
                    {"area": "frontend", "path": "frontend/src/**"},
                ]
            }
        },
    )
    bundle = build_rule_prediction_bundle(
        RequirementInput(
            title="Add database auth deployment UI planning",
            description="database migration auth permission deploy frontend page",
        ),
        context,
        _analysis(),
        _complexity(),
        default_planning_policy(),
    )

    areas = {hint.area for hint in bundle.affected_areas}
    paths = {hint.path for hint in bundle.affected_paths}
    capabilities = {hint.capability for hint in bundle.capability_lock_hints}
    verification = {hint.strategy for hint in bundle.verification}

    assert {"db", "auth", "deployment", "frontend", "api"}.issubset(areas)
    assert {"app/db/**", "app/api/**", "frontend/src/**"}.issubset(paths)
    assert {"database_schema", "auth", "deployment"}.issubset(capabilities)
    assert {"migration", "security", "ui"}.issubset(verification)
    assert bundle.requires_human_review is True
    assert any(gate.stage == "before_execution" for gate in bundle.human_gate_hints)
    assert "rule" in bundle.sources


def test_prediction_bundle_to_automation_impact_hints_emits_stable_ownership_shape():
    hints = prediction_bundle_to_automation_impact_hints(
        AutomationPredictionBundle(
            affected_paths=[AffectedPathHint(path="frontend/src/**", area="frontend")],
            task_split=TaskSplitHint(recommended=True, max_parallel_tasks=4, suggested_task_type="multi_task"),
            sources=["rule"],
        )
    )

    assert {
        "taskSplit",
        "affectedPaths",
        "ownedPaths",
        "readOnlyPaths",
        "mustNotModify",
        "resourceLockHints",
    } <= set(hints)
    assert hints["ownedPaths"] == []
    assert hints["readOnlyPaths"] == []
    assert hints["mustNotModify"] == []


def test_apply_prediction_hints_to_plan_adds_versioned_step_metadata_without_execution_side_effects():
    predictions = AutomationPredictionBundle(
        affected_areas=[AffectedAreaHint(area="db")],
        capability_lock_hints=[CapabilityLockHint(capability="database_schema", reason="Schema change")],
        human_gate_hints=[HumanGateHint(stage="before_execution", reason="Review schema impact")],
        verification=[VerificationHint(strategy="migration", reason="Schema change")],
        requires_human_review=True,
        sources=["rule"],
    )
    draft = PlanDraft(
        requirement_summary="Update schema",
        complexity=_complexity(),
        decomposition=PlanDecomposition(
            strategy="process_phase",
            steps=[
                PlanStepDraft(
                    id="step-1",
                    title="Update schema",
                    description="Update schema safely.",
                    order=1,
                    expected_output="Schema updated.",
                    acceptance_criteria=["Reviewed"],
                )
            ],
        ),
    )

    updated = apply_prediction_hints_to_plan(draft, predictions)
    step = updated.decomposition.steps[0]
    impact_hints = step.metadata[AUTOMATION_IMPACT_HINTS_KEY]

    assert updated.prediction_hints is predictions
    assert step.affected_areas == ["db"]
    assert step.verification_strategy == ["migration"]
    assert step.risk_level == "high"
    assert step.human_gate_required is True
    assert impact_hints["schemaVersion"] == 1
    assert impact_hints["requiredCapabilities"] == ["database_schema"]
    assert impact_hints["requiresHumanReview"] is True


def test_apply_prediction_hints_assigns_matching_paths_to_implementation_ownership():
    predictions = AutomationPredictionBundle(
        affected_paths=[
            AffectedPathHint(path="app/db/**", area="db"),
            AffectedPathHint(path="app/api/**", area="api"),
        ],
        sources=["rule"],
    )
    draft = PlanDraft(
        requirement_summary="Implement persistence",
        complexity=_complexity("L"),
        decomposition=PlanDecomposition(
            strategy="delivery_then_process_phase",
            steps=[
                PlanStepDraft(
                    id="step-impl",
                    title="Implement the minimum viable version",
                    description="Implement the approved requirement.",
                    order=1,
                    expected_output="The implementation is complete.",
                    acceptance_criteria=["Reviewed"],
                    metadata={"workPackageRole": "implementation"},
                ),
                PlanStepDraft(
                    id="step-verify",
                    title="Verify delivery",
                    description="Verify the approved requirement.",
                    order=2,
                    expected_output="Verification is complete.",
                    acceptance_criteria=["Reviewed"],
                    metadata={"workPackageRole": "verification"},
                ),
            ],
        ),
    )

    updated = apply_prediction_hints_to_plan(draft, predictions)
    implementation_hints = updated.decomposition.steps[0].metadata[
        AUTOMATION_IMPACT_HINTS_KEY
    ]
    verification_hints = updated.decomposition.steps[1].metadata[
        AUTOMATION_IMPACT_HINTS_KEY
    ]

    assert implementation_hints["ownedPaths"] == ["app/db/**", "app/api/**"]
    assert verification_hints["ownedPaths"] == []


def test_apply_prediction_hints_to_plan_preserves_explicit_automation_ownership_hints():
    predictions = AutomationPredictionBundle(
        affected_areas=[AffectedAreaHint(area="frontend")],
        affected_paths=[AffectedPathHint(path="frontend/src/**", area="frontend")],
        verification=[VerificationHint(strategy="ui", reason="Frontend change")],
        task_split=TaskSplitHint(recommended=True, max_parallel_tasks=2, suggested_task_type="multi_task"),
        sources=["rule"],
    )
    explicit_hints = {
        "schemaVersion": 1,
        "affectedPaths": [{"path": "frontend/src/panel.tsx", "area": "frontend"}],
        "ownedPaths": ["frontend/src/panel.tsx"],
        "readOnlyPaths": ["frontend/src/shared/**"],
        "mustNotModify": ["frontend/package.json"],
        "resourceLockHints": [],
        "taskSplit": {"recommended": True, "max_parallel_tasks": 4, "suggested_task_type": "multi_task"},
        "sources": ["rule_generator"],
    }
    draft = PlanDraft(
        requirement_summary="Update frontend",
        complexity=_complexity(),
        decomposition=PlanDecomposition(
            strategy="process_phase",
            steps=[
                PlanStepDraft(
                    id="step-ui",
                    title="Implement frontend panel",
                    description="Update the browser UI.",
                    order=1,
                    expected_output="UI updated.",
                    acceptance_criteria=["Reviewed"],
                    metadata={AUTOMATION_IMPACT_HINTS_KEY: explicit_hints},
                )
            ],
        ),
    )

    updated = apply_prediction_hints_to_plan(draft, predictions)
    hints = updated.decomposition.steps[0].metadata[AUTOMATION_IMPACT_HINTS_KEY]

    assert hints["ownedPaths"] == ["frontend/src/panel.tsx"]
    assert hints["readOnlyPaths"] == ["frontend/src/shared/**"]
    assert hints["mustNotModify"] == ["frontend/package.json"]
    assert hints["taskSplit"]["max_parallel_tasks"] == 4
    assert [item["path"] for item in hints["affectedPaths"]] == ["frontend/src/**", "frontend/src/panel.tsx"]
    assert set(hints["sources"]) == {"rule", "rule_generator"}
    assert updated.decomposition.steps[0].verification_strategy == ["ui"]


def test_scheduler_observability_prediction_provides_scoped_service_path():
    bundle = build_rule_prediction_bundle(
        RequirementInput(
            title="Implement WorkItem observability and scheduling signal",
            description="Expose overview, progress, and scheduler signals.",
        ),
        PlanningContext(),
        RequirementAnalysis(
            normalized_goal="Implement scheduling observability",
            in_scope=[],
            out_of_scope=[],
            assumptions=[],
            unclear_points=[],
            acceptance_criteria=[],
            risk_signals=[],
            suggested_context_needs=[],
        ),
        _complexity("L"),
        default_planning_policy(),
    )

    assert "app/services/**" in {hint.path for hint in bundle.affected_paths}


def test_ui_prediction_does_not_imply_api_path_without_api_terms():
    bundle = build_rule_prediction_bundle(
        RequirementInput(title="Change settings page button", description="Update frontend UI copy."),
        PlanningContext(),
        RequirementAnalysis(
            normalized_goal="Update UI",
            in_scope=[],
            out_of_scope=[],
            assumptions=[],
            unclear_points=[],
            acceptance_criteria=[],
            risk_signals=[],
            suggested_context_needs=[],
        ),
        _complexity(),
        default_planning_policy(),
    )

    paths = {hint.path for hint in bundle.affected_paths}
    assert "frontend/src/**" in paths
    assert "app/api/**" not in paths



def test_medium_frontend_prediction_recommends_parallel_task_split():
    bundle = build_rule_prediction_bundle(
        RequirementInput(title="Add dashboard page", description="Build frontend UI page and component tests."),
        PlanningContext(),
        RequirementAnalysis(
            normalized_goal="Add dashboard page",
            in_scope=["frontend UI"],
            out_of_scope=[],
            assumptions=[],
            unclear_points=[],
            acceptance_criteria=[],
            risk_signals=["workflow_or_system_impact", "advanced_verification_needed"],
            suggested_context_needs=["verification"],
        ),
        _complexity("M"),
        default_planning_policy(),
    )

    assert bundle.task_split.recommended is True
    assert bundle.task_split.max_parallel_tasks is not None
    assert bundle.task_split.max_parallel_tasks >= 3
    assert bundle.task_split.suggested_task_type == "multi_task"


def test_work_package_wording_does_not_trigger_dependency_capability():
    bundle = build_rule_prediction_bundle(
        RequirementInput(title="Split work packages", description="Create execution package dependencies between tasks."),
        PlanningContext(),
        RequirementAnalysis(
            normalized_goal="Split work packages",
            in_scope=[],
            out_of_scope=[],
            assumptions=[],
            unclear_points=[],
            acceptance_criteria=[],
            risk_signals=[],
            suggested_context_needs=[],
        ),
        _complexity(),
        default_planning_policy(),
    )

    assert "dependencies" not in {hint.capability for hint in bundle.capability_lock_hints}


def test_dependency_manifest_wording_triggers_dependency_capability():
    bundle = build_rule_prediction_bundle(
        RequirementInput(title="Add package.json dependency", description="Run npm install and update package-lock.json."),
        PlanningContext(),
        RequirementAnalysis(
            normalized_goal="Add rendering dependency",
            in_scope=[],
            out_of_scope=[],
            assumptions=[],
            unclear_points=[],
            acceptance_criteria=[],
            risk_signals=[],
            suggested_context_needs=[],
        ),
        _complexity(),
        default_planning_policy(),
    )

    assert "dependencies" in {hint.capability for hint in bundle.capability_lock_hints}



def test_apply_prediction_hints_scopes_paths_and_capabilities_to_matching_steps():
    predictions = AutomationPredictionBundle(
        affected_areas=[AffectedAreaHint(area="frontend"), AffectedAreaHint(area="db"), AffectedAreaHint(area="dependencies")],
        affected_paths=[
            AffectedPathHint(path="frontend/src/**", area="frontend"),
            AffectedPathHint(path="app/db/**", area="db"),
            AffectedPathHint(path="package.json", area="dependencies"),
        ],
        capability_lock_hints=[
            CapabilityLockHint(capability="database_schema", reason="Schema change"),
            CapabilityLockHint(capability="dependencies", reason="Manifest change"),
        ],
        human_gate_hints=[HumanGateHint(stage="before_execution", reason="Review schema impact")],
        verification=[VerificationHint(strategy="migration", reason="Schema change")],
        requires_human_review=True,
        sources=["rule"],
    )
    draft = PlanDraft(
        requirement_summary="Update UI and schema",
        complexity=_complexity(),
        decomposition=PlanDecomposition(
            strategy="process_phase",
            steps=[
                PlanStepDraft(
                    id="step-ui",
                    title="Implement frontend page",
                    description="Update the browser UI.",
                    order=1,
                    expected_output="UI updated.",
                    acceptance_criteria=["Reviewed"],
                ),
                PlanStepDraft(
                    id="step-db",
                    title="Update database schema",
                    description="Add a migration.",
                    order=2,
                    expected_output="Schema updated.",
                    acceptance_criteria=["Reviewed"],
                ),
                PlanStepDraft(
                    id="step-deps",
                    title="Add rendering dependency",
                    description="Update package.json and package-lock.json.",
                    order=3,
                    expected_output="Dependency installed.",
                    acceptance_criteria=["Reviewed"],
                ),
            ],
        ),
    )

    updated = apply_prediction_hints_to_plan(draft, predictions)
    ui_hints = updated.decomposition.steps[0].metadata[AUTOMATION_IMPACT_HINTS_KEY]
    db_step = updated.decomposition.steps[1]
    db_hints = db_step.metadata[AUTOMATION_IMPACT_HINTS_KEY]
    deps_step = updated.decomposition.steps[2]
    deps_hints = deps_step.metadata[AUTOMATION_IMPACT_HINTS_KEY]

    assert [item["path"] for item in ui_hints["affectedPaths"]] == ["frontend/src/**"]
    assert ui_hints["requiredCapabilities"] == []
    assert db_hints["requiredCapabilities"] == ["database_schema"]
    assert deps_hints["requiredCapabilities"] == ["dependencies"]
    assert db_step.human_gate_required is True
    assert deps_step.human_gate_required is True
    assert updated.human_gates



def test_merge_prediction_bundles_preserves_rule_hints_and_chooses_conservative_isolation():
    rule = AutomationPredictionBundle(
        affected_areas=[AffectedAreaHint(area="db", source="rule")],
        capability_lock_hints=[CapabilityLockHint(capability="database_schema", source="rule")],
        isolation=IsolationHint(worktree_required=False, branch_recommended=False, source="rule"),
        sources=["rule"],
    )
    agent = AutomationPredictionBundle(
        affected_areas=[AffectedAreaHint(area="frontend", source="agent")],
        isolation=IsolationHint(worktree_required=True, branch_recommended=True, source="agent", confidence=0.7),
        sources=["agent"],
    )

    merged = merge_prediction_bundles(rule, agent)

    assert merged is not None
    assert {hint.area for hint in merged.affected_areas} == {"db", "frontend"}
    assert [hint.capability for hint in merged.capability_lock_hints] == ["database_schema"]
    assert merged.isolation.worktree_required is True
    assert merged.isolation.branch_recommended is True
    assert merged.requires_human_review is True
    assert {conflict.kind for conflict in merged.conflicts} == {
        "isolation.worktree_required",
        "isolation.branch_recommended",
    }

import pytest

from requirement_planning.agents.conversion import (
    canonicalize_payload,
    plan_draft_from_payload,
    requirement_analysis_from_payload,
    review_plan_output_from_payload,
)
from requirement_planning.agents.runtime import PlanningAgentInvalidOutputError
from requirement_planning.agents.schema_validation import (
    SchemaValidationError,
    validate_json_schema_instance,
)
from requirement_planning.agents.schemas import (
    COMPLEXITY_ASSESSMENT_SCHEMA,
    PLAN_DRAFT_SCHEMA,
    PLAN_REVIEW_SCHEMA,
    REQUIREMENT_ANALYSIS_SCHEMA,
)
from requirement_planning.core import ComplexityAssessment
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def _complexity(size: str = "M") -> ComplexityAssessment:
    return ComplexityAssessment(
        size=size,
        score=6,
        dimension_scores={dimension: 1 for dimension in COMPLEXITY_DIMENSIONS},
    )


def test_snake_case_analyzer_payload_converts_to_requirement_analysis():
    payload = {
        "normalized_goal": "Build planning runtime",
        "in_scope": ["Runtime"],
        "out_of_scope": ["Persistence"],
        "assumptions": ["Python-first"],
        "unclear_points": [],
        "acceptance_criteria": ["Plan is valid"],
        "risk_signals": ["workflow_or_system_impact"],
        "suggested_context_needs": ["Core planning"],
    }

    validate_json_schema_instance(payload, REQUIREMENT_ANALYSIS_SCHEMA)
    analysis = requirement_analysis_from_payload(payload)

    assert analysis.normalized_goal == "Build planning runtime"
    assert analysis.in_scope == ["Runtime"]
    assert analysis.suggested_context_needs == ["Core planning"]


def test_camel_case_analyzer_payload_is_canonicalized_and_converted():
    payload = canonicalize_payload(
        {
            "normalizedGoal": "Build planning runtime",
            "inScope": ["Runtime"],
            "outOfScope": [],
            "unclearPoints": [],
            "acceptanceCriteria": ["Plan is valid"],
            "riskSignals": [],
            "suggestedContextNeeds": [],
        }
    )

    validate_json_schema_instance(payload, REQUIREMENT_ANALYSIS_SCHEMA)
    analysis = requirement_analysis_from_payload(payload)

    assert analysis.normalized_goal == "Build planning runtime"
    assert analysis.in_scope == ["Runtime"]


def test_missing_complexity_dimension_is_rejected():
    payload = {
        "size": "M",
        "score": 6,
        "dimension_scores": {dimension: 1 for dimension in COMPLEXITY_DIMENSIONS if dimension != "clarity"},
    }

    with pytest.raises(SchemaValidationError):
        validate_json_schema_instance(payload, COMPLEXITY_ASSESSMENT_SCHEMA)


def test_invalid_size_enum_is_rejected():
    payload = {
        "size": "XXL",
        "score": 99,
        "dimension_scores": {dimension: 1 for dimension in COMPLEXITY_DIMENSIONS},
    }

    with pytest.raises(SchemaValidationError):
        validate_json_schema_instance(payload, COMPLEXITY_ASSESSMENT_SCHEMA)


def test_plan_draft_nested_payload_converts_to_core_dataclasses():
    payload = {
        "requirement_summary": "Build runtime",
        "decomposition": {
            "strategy": "process_phase",
            "delivery_phases": [],
            "process_phases": [
                {"id": "process-1", "name": "Analysis", "order": 1, "goal": "Analyze"}
            ],
            "steps": [
                {
                    "id": "step-1",
                    "title": "Analyze",
                    "description": "Analyze requirement.",
                    "order": 1,
                    "expected_output": "Analysis output.",
                    "acceptance_criteria": ["Analyzed"],
                    "dependencies": [],
                    "process_phase_id": "process-1",
                    "risk_level": "medium",
                    "metadata": {"automationImpactHints": {"schemaVersion": 1}},
                }
            ],
        },
        "open_questions": [],
        "risks": ["Risk"],
        "human_gates": [
            {
                "required": True,
                "reason": "Review required.",
                "stage": "before_plan_acceptance",
                "related_step_ids": ["step-1"],
            }
        ],
    }

    validate_json_schema_instance(payload, PLAN_DRAFT_SCHEMA)
    plan = plan_draft_from_payload(payload, _complexity())

    assert plan.decomposition.process_phases[0].id == "process-1"
    assert plan.decomposition.steps[0].process_phase_id == "process-1"
    assert plan.decomposition.steps[0].risk_level == "medium"
    assert plan.decomposition.steps[0].metadata["automationImpactHints"]["schemaVersion"] == 1
    assert plan.human_gates[0].related_step_ids == ["step-1"]


def test_agent_step_automation_impact_hints_survive_conversion():
    payload = {
        "requirement_summary": "Build frontend panel",
        "decomposition": {
            "strategy": "process_phase",
            "steps": [
                {
                    "id": "step-1",
                    "title": "Implement frontend panel",
                    "description": "Build the panel.",
                    "order": 1,
                    "expected_output": "Panel implemented.",
                    "metadata": {
                        "workPackageRole": "implementation",
                        "automationImpactHints": {
                            "schemaVersion": 1,
                            "taskSplit": {"recommended": True, "maxParallelTasks": 4},
                            "affectedPaths": [{"path": "frontend/src/panel.tsx", "area": "frontend"}],
                            "ownedPaths": ["frontend/src/panel.tsx"],
                            "readOnlyPaths": ["frontend/src/shared/**"],
                            "mustNotModify": ["frontend/package.json"],
                            "resourceLockHints": [],
                        },
                    },
                }
            ],
        },
    }

    validate_json_schema_instance(payload, PLAN_DRAFT_SCHEMA)
    plan = plan_draft_from_payload(payload, _complexity())
    hints = plan.decomposition.steps[0].metadata["automationImpactHints"]

    assert hints["ownedPaths"] == ["frontend/src/panel.tsx"]
    assert hints["readOnlyPaths"] == ["frontend/src/shared/**"]
    assert hints["mustNotModify"] == ["frontend/package.json"]
    assert hints["resourceLockHints"] == []


def test_agent_step_automation_impact_hints_reject_interior_glob():
    payload = {
        "requirement_summary": "Build frontend panel",
        "decomposition": {
            "strategy": "process_phase",
            "steps": [
                {
                    "id": "step-1",
                    "title": "Implement frontend panel",
                    "description": "Build the panel.",
                    "order": 1,
                    "expected_output": "Panel implemented.",
                    "metadata": {
                        "automationImpactHints": {
                            "ownedPaths": ["frontend/src/**/Snake3D*"],
                        }
                    },
                }
            ],
        },
    }

    with pytest.raises(
        PlanningAgentInvalidOutputError,
        match=r"step-1.*ownedPaths\[0\].*terminal 'dir/\*\*' subtree",
    ):
        plan_draft_from_payload(payload, _complexity())


    payload = canonicalize_payload(
        {
            "requirementSummary": "Build runtime",
            "decomposition": {
                "strategy": "process_phase",
                "steps": [
                    {
                        "id": "step-1",
                        "title": "Analyze",
                        "description": "Analyze requirement.",
                        "order": 1,
                        "expectedOutput": "Analysis output.",
                    }
                ],
            },
            "predictionHints": {
                "affectedAreas": [{"area": "db", "confidence": 0.8}],
                "affectedPaths": [{"path": "app/db/**", "area": "db"}],
                "resourceLockHints": [{"capability": "database_schema", "reason": "Schema change"}],
                "requiredCapabilities": ["auth"],
                "isolationHints": {"worktreeRequired": True, "branchRecommended": True, "confidence": 0.7},
                "humanGateHints": [{"stage": "before_execution", "reason": "Review required"}],
                "verification": [{"strategy": "migration"}],
                "taskSplit": {"recommended": True, "maxParallelTasks": 2, "suggestedTaskType": "multi_task"},
                "requiresHumanReview": True,
                "sources": ["agent"],
            },
        }
    )

    validate_json_schema_instance(payload, PLAN_DRAFT_SCHEMA)
    plan = plan_draft_from_payload(payload, _complexity())

    assert plan.prediction_hints is not None
    assert plan.prediction_hints.affected_areas[0].area == "db"
    assert plan.prediction_hints.affected_paths[0].path == "app/db/**"
    assert {hint.capability for hint in plan.prediction_hints.capability_lock_hints} == {
        "database_schema",
        "auth",
    }
    assert plan.prediction_hints.isolation.worktree_required is True
    assert plan.prediction_hints.task_split.max_parallel_tasks == 2
    assert plan.prediction_hints.requires_human_review is True


def test_additional_properties_false_rejects_unknown_fields():
    payload = {"normalized_goal": "Goal", "unexpected": True}

    with pytest.raises(SchemaValidationError):
        validate_json_schema_instance(payload, REQUIREMENT_ANALYSIS_SCHEMA)


def test_reviewer_payload_converts_to_review_output():
    payload = {
        "approved": False,
        "issues": ["Missing gate"],
        "suggestions": ["Add review gate"],
        "confidence": 0.7,
    }

    validate_json_schema_instance(payload, PLAN_REVIEW_SCHEMA)
    review = review_plan_output_from_payload(payload)

    assert review.approved is False
    assert review.issues == ["Missing gate"]
    assert review.confidence == 0.7

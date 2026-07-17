import pytest

from requirement_planning.agents.conversion import (
    canonicalize_payload,
    plan_draft_from_payload,
    requirement_analysis_from_payload,
    review_plan_output_from_payload,
)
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
    assert plan.human_gates[0].related_step_ids == ["step-1"]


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

from dataclasses import asdict, is_dataclass
from typing import Any, cast

from requirement_planning.core import (
    AgentPlanMetadata,
    ComplexityAssessment,
    DeliveryPhaseDraft,
    FinalPlan,
    HumanGateDraft,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    ProcessPhaseDraft,
    RequirementAnalysis,
)
from requirement_planning.core.types import (
    COMPLEXITY_DIMENSIONS,
    DECOMPOSITION_STRATEGIES,
    REQUIREMENT_SIZES,
    ComplexityDimension,
    DecompositionStrategy,
    HumanGateStage,
    RequirementSize,
    RiskLevel,
)

from .runtime import PlanningAgentInvalidOutputError, ReviewPlanOutput

_ALIASES = {
    "normalizedGoal": "normalized_goal",
    "inScope": "in_scope",
    "outOfScope": "out_of_scope",
    "unclearPoints": "unclear_points",
    "acceptanceCriteria": "acceptance_criteria",
    "riskSignals": "risk_signals",
    "suggestedContextNeeds": "suggested_context_needs",
    "dimensionScores": "dimension_scores",
    "requiresAgent": "requires_agent",
    "requiresHumanReview": "requires_human_review",
    "requirementSummary": "requirement_summary",
    "deliveryPhases": "delivery_phases",
    "processPhases": "process_phases",
    "humanGates": "human_gates",
    "expectedOutput": "expected_output",
    "deliveryPhaseId": "delivery_phase_id",
    "processPhaseId": "process_phase_id",
    "suggestedTaskType": "suggested_task_type",
    "affectedAreas": "affected_areas",
    "verificationStrategy": "verification_strategy",
    "riskLevel": "risk_level",
    "humanGateRequired": "human_gate_required",
    "relatedStepIds": "related_step_ids",
}


def to_json_safe(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return to_json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): to_json_safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [to_json_safe(item) for item in value]
    return value


def canonicalize_payload(value: Any) -> Any:
    if isinstance(value, list):
        return [canonicalize_payload(item) for item in value]
    if not isinstance(value, dict):
        return value

    result: dict[str, Any] = {}
    for key, item in value.items():
        canonical_key = _ALIASES.get(str(key), str(key))
        result[canonical_key] = canonicalize_payload(item)
    return result


def _list(payload: dict[str, Any], key: str) -> list[str]:
    value = payload.get(key, [])
    if value is None:
        return []
    if not isinstance(value, list):
        raise PlanningAgentInvalidOutputError(f"Expected list for {key}")
    return [str(item) for item in value]


def _optional_str(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    return None if value is None else str(value)


def _require_enum(value: Any, allowed: tuple[str, ...], field: str) -> str:
    if value not in allowed:
        raise PlanningAgentInvalidOutputError(f"Invalid {field}: {value}")
    return str(value)


def requirement_analysis_from_payload(payload: dict[str, Any]) -> RequirementAnalysis:
    data = canonicalize_payload(payload)
    if not isinstance(data, dict):
        raise PlanningAgentInvalidOutputError("Requirement analysis payload must be an object")
    return RequirementAnalysis(
        normalized_goal=str(data["normalized_goal"]),
        in_scope=_list(data, "in_scope"),
        out_of_scope=_list(data, "out_of_scope"),
        assumptions=_list(data, "assumptions"),
        unclear_points=_list(data, "unclear_points"),
        acceptance_criteria=_list(data, "acceptance_criteria"),
        risk_signals=_list(data, "risk_signals"),
        suggested_context_needs=_list(data, "suggested_context_needs"),
    )


def complexity_assessment_from_payload(payload: dict[str, Any]) -> ComplexityAssessment:
    data = canonicalize_payload(payload)
    if not isinstance(data, dict):
        raise PlanningAgentInvalidOutputError("Complexity assessment payload must be an object")

    raw_dimensions = data.get("dimension_scores")
    if not isinstance(raw_dimensions, dict):
        raise PlanningAgentInvalidOutputError("dimension_scores must be an object")
    missing = [dimension for dimension in COMPLEXITY_DIMENSIONS if dimension not in raw_dimensions]
    if missing:
        raise PlanningAgentInvalidOutputError("Missing complexity dimensions: " + ", ".join(missing))
    dimensions = {
        cast(ComplexityDimension, dimension): int(raw_dimensions[dimension])
        for dimension in COMPLEXITY_DIMENSIONS
    }
    size = cast(RequirementSize, _require_enum(data.get("size"), REQUIREMENT_SIZES, "size"))
    return ComplexityAssessment(
        size=size,
        score=int(data["score"]),
        dimension_scores=dimensions,
        reasons=_list(data, "reasons"),
        requires_agent=bool(data.get("requires_agent", False)),
        requires_human_review=bool(data.get("requires_human_review", False)),
        confidence=float(data.get("confidence", 1.0)),
    )


def _delivery_phase_from_payload(payload: dict[str, Any]) -> DeliveryPhaseDraft:
    return DeliveryPhaseDraft(
        id=str(payload["id"]),
        name=str(payload["name"]),
        order=int(payload["order"]),
        goal=str(payload["goal"]),
        acceptance_criteria=_list(payload, "acceptance_criteria"),
    )


def _process_phase_from_payload(payload: dict[str, Any]) -> ProcessPhaseDraft:
    return ProcessPhaseDraft(
        id=str(payload["id"]),
        name=str(payload["name"]),
        order=int(payload["order"]),
        goal=str(payload["goal"]),
        delivery_phase_id=_optional_str(payload, "delivery_phase_id"),
    )


def _step_from_payload(payload: dict[str, Any]) -> PlanStepDraft:
    risk_level = cast(RiskLevel, _require_enum(payload.get("risk_level", "low"), ("low", "medium", "high"), "risk_level"))
    return PlanStepDraft(
        id=str(payload["id"]),
        title=str(payload["title"]),
        description=str(payload["description"]),
        order=int(payload["order"]),
        expected_output=str(payload["expected_output"]),
        acceptance_criteria=_list(payload, "acceptance_criteria"),
        dependencies=_list(payload, "dependencies"),
        delivery_phase_id=_optional_str(payload, "delivery_phase_id"),
        process_phase_id=_optional_str(payload, "process_phase_id"),
        suggested_task_type=_optional_str(payload, "suggested_task_type"),
        affected_areas=_list(payload, "affected_areas"),
        verification_strategy=_list(payload, "verification_strategy"),
        risk_level=risk_level,
        human_gate_required=bool(payload.get("human_gate_required", False)),
    )


def _human_gate_from_payload(payload: dict[str, Any]) -> HumanGateDraft:
    stage = cast(
        HumanGateStage,
        _require_enum(
            payload.get("stage"),
            (
                "before_plan_acceptance",
                "before_materialization",
                "before_execution",
                "before_external_side_effect",
            ),
            "stage",
        ),
    )
    return HumanGateDraft(
        required=bool(payload["required"]),
        reason=str(payload["reason"]),
        stage=stage,
        related_step_ids=_list(payload, "related_step_ids"),
    )


def plan_draft_from_payload(
    payload: dict[str, Any],
    complexity: ComplexityAssessment,
    agent: AgentPlanMetadata | None = None,
) -> PlanDraft:
    data = canonicalize_payload(payload)
    if not isinstance(data, dict):
        raise PlanningAgentInvalidOutputError("Plan payload must be an object")
    decomposition = data.get("decomposition")
    if not isinstance(decomposition, dict):
        raise PlanningAgentInvalidOutputError("Plan decomposition must be an object")
    strategy = cast(
        DecompositionStrategy,
        _require_enum(decomposition.get("strategy"), DECOMPOSITION_STRATEGIES, "strategy"),
    )
    return PlanDraft(
        requirement_summary=str(data["requirement_summary"]),
        complexity=complexity,
        decomposition=PlanDecomposition(
            strategy=strategy,
            delivery_phases=[
                _delivery_phase_from_payload(item)
                for item in decomposition.get("delivery_phases", [])
            ],
            process_phases=[
                _process_phase_from_payload(item)
                for item in decomposition.get("process_phases", [])
            ],
            steps=[_step_from_payload(item) for item in decomposition.get("steps", [])],
        ),
        open_questions=_list(data, "open_questions"),
        risks=_list(data, "risks"),
        human_gates=[_human_gate_from_payload(item) for item in data.get("human_gates", [])],
        agent=agent,
    )


def review_plan_output_from_payload(payload: dict[str, Any]) -> ReviewPlanOutput:
    data = canonicalize_payload(payload)
    if not isinstance(data, dict):
        raise PlanningAgentInvalidOutputError("Review payload must be an object")
    return ReviewPlanOutput(
        approved=bool(data["approved"]),
        issues=_list(data, "issues"),
        suggestions=_list(data, "suggestions"),
        confidence=float(data.get("confidence", 1.0)),
    )


def final_plan_to_plan_draft(plan: FinalPlan) -> PlanDraft:
    return PlanDraft(
        requirement_summary=plan.requirement_summary,
        complexity=plan.complexity,
        decomposition=plan.decomposition,
        open_questions=plan.open_questions,
        risks=plan.risks,
        human_gates=plan.human_gates,
        agent=plan.agent,
    )

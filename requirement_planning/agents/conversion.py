from dataclasses import asdict, is_dataclass
from typing import Any, cast

from requirement_planning.core import (
    AgentPlanMetadata,
    AutomationPredictionBundle,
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
from requirement_planning.core.predictions import (
    AffectedAreaHint,
    AffectedPathHint,
    CapabilityLockHint,
    HumanGateHint,
    IsolationHint,
    PredictionConflict,
    TaskSplitHint,
    VerificationHint,
)
from requirement_planning.core.repository_paths import (
    REPOSITORY_PATH_EXPECTATION,
    is_path_like_constraint,
    normalize_repository_path,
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
    "predictionHints": "prediction_hints",
    "affectedPaths": "affected_paths",
    "capabilityLockHints": "capability_lock_hints",
    "resourceLockHints": "capability_lock_hints",
    "humanGateHints": "human_gate_hints",
    "isolationHints": "isolation",
    "worktreeRequired": "worktree_required",
    "branchRecommended": "branch_recommended",
    "taskSplit": "task_split",
    "maxParallelTasks": "max_parallel_tasks",
    "requiredCapabilities": "required_capabilities",
    "requiredCapability": "capability",
    "schemaVersion": "schema_version",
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
        result[canonical_key] = dict(item) if canonical_key == "metadata" and isinstance(item, dict) else canonicalize_payload(item)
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


def _dict(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PlanningAgentInvalidOutputError(f"Expected object for {key}")
    return dict(value)


def _float(payload: dict[str, Any], key: str, default: float = 0.0) -> float:
    value = payload.get(key, default)
    return float(value) if value is not None else default


def _bool(payload: dict[str, Any], key: str, default: bool = False) -> bool:
    value = payload.get(key, default)
    return bool(value)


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


def _validated_step_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    metadata = _dict(payload, "metadata")
    hints = metadata.get("automationImpactHints")
    if not isinstance(hints, dict):
        return metadata
    step_id = str(payload.get("id") or "")
    for field in ("affectedPaths", "ownedPaths", "readOnlyPaths", "integrationOnlyPaths", "mustNotModify"):
        values = hints.get(field)
        if not isinstance(values, list):
            continue
        for index, item in enumerate(values):
            value = (
                item.get("path") or item.get("glob") or item.get("value") or item.get("area")
                if field == "affectedPaths" and isinstance(item, dict)
                else item
            )
            if value is None or (field == "mustNotModify" and not is_path_like_constraint(value)):
                continue
            if normalize_repository_path(value) is None:
                raise PlanningAgentInvalidOutputError(
                    "Invalid plan path at "
                    f"decomposition.steps.{step_id}.metadata.automationImpactHints.{field}[{index}]: "
                    f"{value!r}; {REPOSITORY_PATH_EXPECTATION}"
                )
    return metadata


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
        metadata=_validated_step_metadata(payload),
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


def _hint_source(payload: dict[str, Any]) -> str:
    return str(payload.get("source", "agent"))


def _affected_area_hint_from_payload(payload: dict[str, Any]) -> AffectedAreaHint:
    return AffectedAreaHint(
        area=str(payload.get("area") or payload.get("name") or payload.get("value") or ""),
        source=_hint_source(payload),
        confidence=_float(payload, "confidence", 0.6),
        reason=str(payload.get("reason", "")),
    )


def _affected_path_hint_from_payload(payload: dict[str, Any]) -> AffectedPathHint:
    return AffectedPathHint(
        path=str(payload.get("path") or payload.get("glob") or payload.get("value") or ""),
        area=_optional_str(payload, "area"),
        source=_hint_source(payload),
        confidence=_float(payload, "confidence", 0.6),
        reason=str(payload.get("reason", "")),
    )


def _capability_hint_from_payload(payload: dict[str, Any]) -> CapabilityLockHint:
    return CapabilityLockHint(
        capability=str(payload.get("capability") or payload.get("name") or payload.get("value") or ""),
        source=_hint_source(payload),
        confidence=_float(payload, "confidence", 0.6),
        reason=str(payload.get("reason", "")),
    )


def _human_gate_hint_from_payload(payload: dict[str, Any]) -> HumanGateHint:
    stage = cast(
        HumanGateStage,
        _require_enum(
            payload.get("stage", "before_plan_acceptance"),
            ("before_plan_acceptance", "before_materialization", "before_execution", "before_external_side_effect"),
            "stage",
        ),
    )
    return HumanGateHint(
        stage=stage,
        reason=str(payload.get("reason", "")),
        required=_bool(payload, "required", True),
        related_step_ids=_list(payload, "related_step_ids"),
        source=_hint_source(payload),
        confidence=_float(payload, "confidence", 0.6),
    )


def _verification_hint_from_payload(payload: dict[str, Any]) -> VerificationHint:
    return VerificationHint(
        strategy=str(payload.get("strategy") or payload.get("name") or payload.get("value") or ""),
        source=_hint_source(payload),
        confidence=_float(payload, "confidence", 0.6),
        reason=str(payload.get("reason", "")),
    )


def _prediction_conflict_from_payload(payload: dict[str, Any]) -> PredictionConflict:
    return PredictionConflict(
        kind=str(payload.get("kind", "prediction_conflict")),
        rule_value=str(payload.get("rule_value", "")),
        agent_value=str(payload.get("agent_value", "")),
        resolution=str(payload.get("resolution", "")),
        reason=str(payload.get("reason", "")),
    )


def _prediction_bundle_from_payload(payload: Any) -> AutomationPredictionBundle | None:
    if payload is None:
        return None
    data = canonicalize_payload(payload)
    if not isinstance(data, dict):
        raise PlanningAgentInvalidOutputError("prediction_hints must be an object")
    required_capabilities = [
        CapabilityLockHint(capability=str(capability), source="agent", confidence=0.55, reason="Agent listed required capability.")
        for capability in data.get("required_capabilities", [])
    ]
    isolation = data.get("isolation") or {}
    if not isinstance(isolation, dict):
        isolation = {}
    task_split = data.get("task_split") or {}
    if not isinstance(task_split, dict):
        task_split = {}
    return AutomationPredictionBundle(
        affected_areas=[_affected_area_hint_from_payload(item) for item in data.get("affected_areas", []) if isinstance(item, dict)],
        affected_paths=[_affected_path_hint_from_payload(item) for item in data.get("affected_paths", []) if isinstance(item, dict)],
        capability_lock_hints=[
            *[_capability_hint_from_payload(item) for item in data.get("capability_lock_hints", []) if isinstance(item, dict)],
            *required_capabilities,
        ],
        isolation=IsolationHint(
            worktree_required=_bool(isolation, "worktree_required", False),
            branch_recommended=_bool(isolation, "branch_recommended", False),
            source=_hint_source(isolation),
            confidence=_float(isolation, "confidence", 0.0),
            reason=str(isolation.get("reason", "")),
        ),
        human_gate_hints=[_human_gate_hint_from_payload(item) for item in data.get("human_gate_hints", []) if isinstance(item, dict)],
        verification=[_verification_hint_from_payload(item) for item in data.get("verification", []) if isinstance(item, dict)],
        task_split=TaskSplitHint(
            recommended=_bool(task_split, "recommended", False),
            reason=str(task_split.get("reason", "")),
            max_parallel_tasks=(int(task_split["max_parallel_tasks"]) if task_split.get("max_parallel_tasks") is not None else None),
            suggested_task_type=_optional_str(task_split, "suggested_task_type"),
            source=_hint_source(task_split),
            confidence=_float(task_split, "confidence", 0.0),
        ),
        conflicts=[_prediction_conflict_from_payload(item) for item in data.get("conflicts", []) if isinstance(item, dict)],
        requires_human_review=_bool(data, "requires_human_review", False),
        sources=_list(data, "sources") or ["agent"],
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
        prediction_hints=_prediction_bundle_from_payload(data.get("prediction_hints")),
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
        prediction_hints=plan.prediction_hints,
    )

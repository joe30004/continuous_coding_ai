from collections import defaultdict, deque

from .planning_policy import default_planning_policy
from .types import (
    COMPLEXITY_DIMENSIONS,
    DECOMPOSITION_STRATEGIES,
    HUMAN_GATE_STAGES,
    REQUIREMENT_SIZES,
    HumanGateDraft,
    PlanDraft,
    PlanningPolicy,
    PlanStepDraft,
    ValidationIssue,
    ValidationResult,
)


class PlanValidationError(ValueError):
    pass


def _error(code: str, message: str, path: str = "") -> ValidationIssue:
    return ValidationIssue(code=code, message=message, path=path)


def validate_plan(plan: PlanDraft, policy: PlanningPolicy | None = None) -> ValidationResult:
    resolved_policy = policy or default_planning_policy()
    errors: list[ValidationIssue] = []
    _ensure_required_fields(plan, errors)
    _ensure_valid_enums(plan, errors)
    _ensure_step_fields(plan.decomposition.steps, errors)
    _ensure_dependency_references(plan.decomposition.steps, errors)
    _ensure_acyclic(plan.decomposition.steps, errors)
    _ensure_phase_references(plan, errors)
    _ensure_phase_orders_unique(plan, errors)
    _ensure_policy_by_size(plan, resolved_policy, errors)
    _ensure_human_gate_policy(plan.human_gates, plan.decomposition.steps, errors)
    return ValidationResult(ok=not errors, errors=errors, warnings=[])


def raise_for_invalid(result: ValidationResult) -> None:
    if result.ok:
        return
    details = "; ".join(issue.message for issue in result.errors)
    raise PlanValidationError(details)


def _ensure_required_fields(plan: PlanDraft, errors: list[ValidationIssue]) -> None:
    if not plan.requirement_summary.strip():
        errors.append(_error("missing_requirement_summary", "Plan requirementSummary is required", "requirement_summary"))
    if not plan.decomposition.steps:
        errors.append(_error("missing_steps", "Plan must define at least one step", "decomposition.steps"))


def _ensure_valid_enums(plan: PlanDraft, errors: list[ValidationIssue]) -> None:
    if plan.complexity.size not in REQUIREMENT_SIZES:
        errors.append(_error("invalid_size", f"Invalid complexity size: {plan.complexity.size}", "complexity.size"))
    if plan.decomposition.strategy not in DECOMPOSITION_STRATEGIES:
        errors.append(
            _error(
                "invalid_strategy",
                f"Invalid decomposition strategy: {plan.decomposition.strategy}",
                "decomposition.strategy",
            )
        )
    missing_dimensions = [
        dimension for dimension in COMPLEXITY_DIMENSIONS if dimension not in plan.complexity.dimension_scores
    ]
    if missing_dimensions:
        errors.append(
            _error(
                "missing_dimension_scores",
                "Complexity dimension scores are missing: " + ", ".join(missing_dimensions),
                "complexity.dimension_scores",
            )
        )


def _ensure_step_fields(steps: list[PlanStepDraft], errors: list[ValidationIssue]) -> None:
    seen_ids: set[str] = set()
    for index, step in enumerate(steps):
        path = f"decomposition.steps[{index}]"
        if not step.id.strip():
            errors.append(_error("missing_step_id", "Step id is required", f"{path}.id"))
        elif step.id in seen_ids:
            errors.append(_error("duplicate_step_id", f"Duplicate step id: {step.id}", f"{path}.id"))
        seen_ids.add(step.id)
        if not step.title.strip():
            errors.append(_error("missing_step_title", "Step title is required", f"{path}.title"))
        if not step.expected_output.strip():
            errors.append(
                _error("missing_expected_output", "Step expectedOutput is required", f"{path}.expected_output")
            )
        if not step.acceptance_criteria:
            errors.append(
                _error(
                    "missing_acceptance_criteria",
                    "Step must define at least one acceptance criterion",
                    f"{path}.acceptance_criteria",
                )
            )


def _ensure_dependency_references(steps: list[PlanStepDraft], errors: list[ValidationIssue]) -> None:
    step_ids = {step.id for step in steps}
    for step in steps:
        missing = [dependency for dependency in step.dependencies if dependency not in step_ids]
        if missing:
            errors.append(
                _error(
                    "missing_dependency",
                    f"Step {step.id} depends on missing steps: {', '.join(missing)}",
                    f"decomposition.steps.{step.id}.dependencies",
                )
            )


def _ensure_acyclic(steps: list[PlanStepDraft], errors: list[ValidationIssue]) -> None:
    step_ids = {step.id for step in steps}
    dependency_count = {step.id: len([dependency for dependency in step.dependencies if dependency in step_ids]) for step in steps}
    dependents: dict[str, list[str]] = defaultdict(list)
    for step in steps:
        for dependency in step.dependencies:
            if dependency in step_ids:
                dependents[dependency].append(step.id)

    ready = deque(step_id for step_id, count in dependency_count.items() if count == 0)
    visited = 0
    while ready:
        step_id = ready.popleft()
        visited += 1
        for dependent in dependents[step_id]:
            dependency_count[dependent] -= 1
            if dependency_count[dependent] == 0:
                ready.append(dependent)

    if visited != len(steps):
        errors.append(_error("cyclic_dependencies", "Plan step dependencies must be acyclic", "decomposition.steps"))


def _ensure_phase_references(plan: PlanDraft, errors: list[ValidationIssue]) -> None:
    delivery_ids = {phase.id for phase in plan.decomposition.delivery_phases}
    process_ids = {phase.id for phase in plan.decomposition.process_phases}
    for phase in plan.decomposition.process_phases:
        if phase.delivery_phase_id and phase.delivery_phase_id not in delivery_ids:
            errors.append(
                _error(
                    "missing_delivery_phase",
                    f"Process phase {phase.id} references missing delivery phase: {phase.delivery_phase_id}",
                    f"decomposition.process_phases.{phase.id}.delivery_phase_id",
                )
            )
    for step in plan.decomposition.steps:
        if step.delivery_phase_id and step.delivery_phase_id not in delivery_ids:
            errors.append(
                _error(
                    "missing_delivery_phase",
                    f"Step {step.id} references missing delivery phase: {step.delivery_phase_id}",
                    f"decomposition.steps.{step.id}.delivery_phase_id",
                )
            )
        if step.process_phase_id and step.process_phase_id not in process_ids:
            errors.append(
                _error(
                    "missing_process_phase",
                    f"Step {step.id} references missing process phase: {step.process_phase_id}",
                    f"decomposition.steps.{step.id}.process_phase_id",
                )
            )


def _ensure_phase_orders_unique(plan: PlanDraft, errors: list[ValidationIssue]) -> None:
    delivery_orders: dict[int, str] = {}
    for phase in plan.decomposition.delivery_phases:
        if phase.order in delivery_orders:
            errors.append(
                _error(
                    "duplicate_delivery_order",
                    f"Duplicate delivery phase order: {phase.order}",
                    "decomposition.delivery_phases",
                )
            )
        delivery_orders[phase.order] = phase.id

    process_orders: dict[str | None, set[int]] = defaultdict(set)
    for phase in plan.decomposition.process_phases:
        group = phase.delivery_phase_id
        if phase.order in process_orders[group]:
            errors.append(
                _error(
                    "duplicate_process_order",
                    f"Duplicate process phase order: {phase.order}",
                    "decomposition.process_phases",
                )
            )
        process_orders[group].add(phase.order)


def _ensure_policy_by_size(
    plan: PlanDraft,
    policy: PlanningPolicy,
    errors: list[ValidationIssue],
) -> None:
    size = plan.complexity.size
    delivery_count = len(plan.decomposition.delivery_phases)
    process_count = len(plan.decomposition.process_phases)
    required_human_gates = [gate for gate in plan.human_gates if gate.required]

    if size in ("XS", "S"):
        if delivery_count:
            errors.append(_error("phase_not_allowed", f"{size} plans must not define delivery phases", "decomposition.delivery_phases"))
        if process_count:
            errors.append(_error("phase_not_allowed", f"{size} plans must not define process phases", "decomposition.process_phases"))
    if size == "L" and (delivery_count == 0 or process_count == 0):
        errors.append(
            _error(
                "phase_required",
                "L plans must define at least one delivery phase and one process phase",
                "decomposition",
            )
        )
    if size == "L" and not required_human_gates:
        errors.append(_error("human_gate_required", "L plans must define at least one required human gate", "human_gates"))
    if size == "XL":
        if delivery_count < 2:
            errors.append(_error("multiple_delivery_required", "XL plans must define multiple delivery phases", "decomposition.delivery_phases"))
        if not required_human_gates:
            errors.append(_error("human_gate_required", "XL plans must define at least one required human gate", "human_gates"))

    expected_strategy = policy.size_strategy_map.get(size)
    if expected_strategy and plan.decomposition.strategy not in (expected_strategy, "clarification_first"):
        errors.append(
            _error(
                "unexpected_strategy",
                f"{size} plans should use {expected_strategy} strategy",
                "decomposition.strategy",
            )
        )


def _ensure_human_gate_policy(
    human_gates: list[HumanGateDraft],
    steps: list[PlanStepDraft],
    errors: list[ValidationIssue],
) -> None:
    step_ids = {step.id for step in steps}
    for index, gate in enumerate(human_gates):
        path = f"human_gates[{index}]"
        if gate.stage not in HUMAN_GATE_STAGES:
            errors.append(_error("invalid_human_gate_stage", f"Invalid human gate stage: {gate.stage}", f"{path}.stage"))
        if gate.required and not gate.reason.strip():
            errors.append(_error("missing_human_gate_reason", "Required human gate must include a reason", f"{path}.reason"))
        missing_steps = [step_id for step_id in gate.related_step_ids if step_id not in step_ids]
        if missing_steps:
            errors.append(
                _error(
                    "missing_human_gate_step",
                    "Human gate references missing steps: " + ", ".join(missing_steps),
                    f"{path}.related_step_ids",
                )
            )

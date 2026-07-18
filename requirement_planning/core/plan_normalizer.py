from dataclasses import replace

from .human_gate_policy import apply_human_gate_policy, merge_human_gates
from .localization import planning_messages
from .plan_validator import raise_for_invalid, validate_plan
from .planning_policy import default_planning_policy
from .types import (
    DeliveryPhaseDraft,
    FinalPlan,
    PlanDecomposition,
    PlanDraft,
    PlanningPolicy,
    PlanStepDraft,
    ProcessPhaseDraft,
)


def _dedupe(values: list[str] | tuple[str, ...] | None) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values or []:
        cleaned = value.strip() if isinstance(value, str) else str(value).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _default_criteria(plan: PlanDraft, language: str | None) -> list[str]:
    criteria: list[str] = []
    for step in plan.decomposition.steps:
        criteria.extend(step.acceptance_criteria)
    criteria = _dedupe(criteria)
    return criteria or [planning_messages(language).default_acceptance_criteria]


def _merge_metadata(steps: list[PlanStepDraft]) -> dict[str, object]:
    merged: dict[str, object] = {}
    automation_hints: list[object] = []
    for step in steps:
        for key, value in (step.metadata or {}).items():
            if key == "automationImpactHints":
                automation_hints.append(value)
            elif key not in merged:
                merged[key] = value
    if automation_hints:
        merged["automationImpactHints"] = automation_hints[0] if len(automation_hints) == 1 else {"schemaVersion": 1, "mergedStepHints": automation_hints}
    return merged


def _max_risk_level(steps: list[PlanStepDraft]) -> str:
    ranks = {"low": 0, "medium": 1, "high": 2}
    return max((step.risk_level for step in steps), key=lambda risk: ranks.get(risk, 0), default="low")


def _merged_affected_areas(steps: list[PlanStepDraft]) -> list[str]:
    values: list[str] = []
    for step in steps:
        values.extend(step.affected_areas)
    return _dedupe(values)


def _merged_verification_strategy(steps: list[PlanStepDraft]) -> list[str]:
    values: list[str] = []
    for step in steps:
        values.extend(step.verification_strategy)
    return _dedupe(values)


def _normalize_delivery_phases(phases: list[DeliveryPhaseDraft]) -> list[DeliveryPhaseDraft]:
    return [
        replace(
            phase,
            id=phase.id or f"delivery-{index}",
            order=index,
            acceptance_criteria=_dedupe(phase.acceptance_criteria),
        )
        for index, phase in enumerate(phases or [], start=1)
    ]


def _normalize_process_phases(phases: list[ProcessPhaseDraft]) -> list[ProcessPhaseDraft]:
    counters: dict[str | None, int] = {}
    normalized: list[ProcessPhaseDraft] = []
    for index, phase in enumerate(phases or [], start=1):
        group = phase.delivery_phase_id
        counters[group] = counters.get(group, 0) + 1
        normalized.append(
            replace(
                phase,
                id=phase.id or f"process-{index}",
                order=counters[group],
            )
        )
    return normalized


def _normalize_steps(plan: PlanDraft, policy: PlanningPolicy, language: str | None) -> list[PlanStepDraft]:
    steps = plan.decomposition.steps or []
    default_verification = [planning_messages(language).default_verification_strategy]
    normalized: list[PlanStepDraft] = []
    for index, step in enumerate(steps, start=1):
        normalized.append(
            replace(
                step,
                id=step.id or f"step-{index}",
                order=index,
                acceptance_criteria=_dedupe(step.acceptance_criteria),
                dependencies=_dedupe(step.dependencies),
                affected_areas=_dedupe(step.affected_areas),
                verification_strategy=_dedupe(step.verification_strategy) or default_verification,
            )
        )
    return normalized


def _compress_xs(plan: PlanDraft, steps: list[PlanStepDraft], criteria: list[str], language: str | None) -> list[PlanStepDraft]:
    first = steps[0]
    messages = planning_messages(language)
    return [
        replace(
            first,
            id="step-1",
            title=first.title or messages.xs_title,
            description=first.description or plan.requirement_summary,
            order=1,
            expected_output=first.expected_output or messages.xs_expected_output,
            acceptance_criteria=criteria,
            dependencies=[],
            delivery_phase_id=None,
            process_phase_id=None,
            affected_areas=_merged_affected_areas(steps),
            verification_strategy=_merged_verification_strategy(steps) or first.verification_strategy,
            risk_level=_max_risk_level(steps),
            human_gate_required=any(step.human_gate_required for step in steps),
            metadata=_merge_metadata(steps),
        )
    ]


def _compress_s(plan: PlanDraft, steps: list[PlanStepDraft], criteria: list[str], language: str | None) -> list[PlanStepDraft]:
    if len(steps) <= 3:
        return steps
    messages = planning_messages(language)
    default_verification = _merged_verification_strategy(steps) or steps[-1].verification_strategy
    affected_areas = _merged_affected_areas(steps)
    risk_level = _max_risk_level(steps)
    human_gate_required = any(step.human_gate_required for step in steps)
    metadata = _merge_metadata(steps)
    return [
        PlanStepDraft(
            id="step-1",
            title=messages.s_confirm_title,
            description=messages.s_confirm_description,
            order=1,
            expected_output=messages.s_confirm_expected_output,
            acceptance_criteria=criteria,
            affected_areas=affected_areas,
            verification_strategy=default_verification,
            risk_level=risk_level,  # type: ignore[arg-type]
            human_gate_required=human_gate_required,
            metadata=metadata,
        ),
        PlanStepDraft(
            id="step-2",
            title=messages.s_implement_title,
            description=messages.s_implement_description,
            order=2,
            expected_output=messages.s_implement_expected_output,
            acceptance_criteria=criteria,
            dependencies=["step-1"],
            affected_areas=affected_areas,
            verification_strategy=default_verification,
            risk_level=risk_level,  # type: ignore[arg-type]
            human_gate_required=human_gate_required,
            metadata=metadata,
        ),
        PlanStepDraft(
            id="step-3",
            title=messages.s_verify_title,
            description=messages.s_verify_description,
            order=3,
            expected_output=messages.s_verify_expected_output,
            acceptance_criteria=criteria,
            dependencies=["step-2"],
            affected_areas=affected_areas,
            verification_strategy=default_verification,
            risk_level=risk_level,  # type: ignore[arg-type]
            human_gate_required=human_gate_required,
            metadata=metadata,
        ),
    ]


def _compress_small_tasks(
    plan: PlanDraft,
    steps: list[PlanStepDraft],
    policy: PlanningPolicy,
    language: str | None,
) -> list[PlanStepDraft]:
    if not steps:
        return steps
    criteria = _default_criteria(plan, language)
    if plan.complexity.size == "XS" and len(steps) > 1:
        return _compress_xs(plan, steps, criteria, language)
    if plan.complexity.size == "S" and len(steps) > policy.compress_small_task_threshold:
        return _compress_s(plan, steps, criteria, language)
    return steps


def normalize_plan(
    plan: PlanDraft,
    policy: PlanningPolicy | None = None,
    *,
    language: str | None = None,
) -> FinalPlan:
    resolved_policy = policy or default_planning_policy()
    delivery_phases = _normalize_delivery_phases(plan.decomposition.delivery_phases)
    process_phases = _normalize_process_phases(plan.decomposition.process_phases)
    steps = _normalize_steps(plan, resolved_policy, language)
    steps = _compress_small_tasks(plan, steps, resolved_policy, language)

    if plan.complexity.size in ("XS", "S"):
        delivery_phases = []
        process_phases = []
        steps = [replace(step, delivery_phase_id=None, process_phase_id=None) for step in steps]

    draft = replace(
        plan,
        open_questions=_dedupe(plan.open_questions),
        risks=_dedupe(plan.risks),
        human_gates=merge_human_gates(
            [
                replace(gate, related_step_ids=_dedupe(gate.related_step_ids))
                for gate in plan.human_gates or []
            ]
        ),
        decomposition=PlanDecomposition(
            strategy=plan.decomposition.strategy,
            delivery_phases=delivery_phases,
            process_phases=process_phases,
            steps=steps,
        ),
    )
    draft = apply_human_gate_policy(draft, resolved_policy, language=language)
    validation = validate_plan(draft, resolved_policy)
    raise_for_invalid(validation)
    return FinalPlan(
        requirement_summary=draft.requirement_summary,
        complexity=draft.complexity,
        decomposition=draft.decomposition,
        open_questions=draft.open_questions,
        risks=draft.risks,
        human_gates=draft.human_gates,
        agent=draft.agent,
        prediction_hints=draft.prediction_hints,
        validation=validation,
    )

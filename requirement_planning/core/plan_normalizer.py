from dataclasses import replace

from .human_gate_policy import apply_human_gate_policy, merge_human_gates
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


def _default_criteria(plan: PlanDraft) -> list[str]:
    criteria: list[str] = []
    for step in plan.decomposition.steps:
        criteria.extend(step.acceptance_criteria)
    criteria = _dedupe(criteria)
    return criteria or ["The requested requirement is implemented and verified."]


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


def _normalize_steps(plan: PlanDraft, policy: PlanningPolicy) -> list[PlanStepDraft]:
    steps = plan.decomposition.steps or []
    default_verification = list(policy.default_verification_strategy)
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


def _compress_xs(plan: PlanDraft, steps: list[PlanStepDraft], criteria: list[str]) -> list[PlanStepDraft]:
    first = steps[0]
    return [
        replace(
            first,
            id="step-1",
            title=first.title or "Complete the requirement",
            description=first.description or plan.requirement_summary,
            order=1,
            expected_output=first.expected_output or "Implemented and verified requirement result.",
            acceptance_criteria=criteria,
            dependencies=[],
            delivery_phase_id=None,
            process_phase_id=None,
        )
    ]


def _compress_s(plan: PlanDraft, steps: list[PlanStepDraft], criteria: list[str]) -> list[PlanStepDraft]:
    if len(steps) <= 3:
        return steps
    default_verification = steps[-1].verification_strategy
    return [
        PlanStepDraft(
            id="step-1",
            title="Confirm scope",
            description="Locate and confirm the requested change scope.",
            order=1,
            expected_output="Confirmed scope and implementation target.",
            acceptance_criteria=criteria,
            verification_strategy=default_verification,
        ),
        PlanStepDraft(
            id="step-2",
            title="Implement change",
            description="Make the requested implementation change.",
            order=2,
            expected_output="Updated implementation matching the requirement.",
            acceptance_criteria=criteria,
            dependencies=["step-1"],
            verification_strategy=default_verification,
        ),
        PlanStepDraft(
            id="step-3",
            title="Verify result",
            description="Verify the implementation satisfies acceptance criteria.",
            order=3,
            expected_output="Verification result for the requested change.",
            acceptance_criteria=criteria,
            dependencies=["step-2"],
            verification_strategy=default_verification,
        ),
    ]


def _compress_small_tasks(
    plan: PlanDraft,
    steps: list[PlanStepDraft],
    policy: PlanningPolicy,
) -> list[PlanStepDraft]:
    if not steps:
        return steps
    criteria = _default_criteria(plan)
    if plan.complexity.size == "XS" and len(steps) > 1:
        return _compress_xs(plan, steps, criteria)
    if plan.complexity.size == "S" and len(steps) > policy.compress_small_task_threshold:
        return _compress_s(plan, steps, criteria)
    return steps


def normalize_plan(plan: PlanDraft, policy: PlanningPolicy | None = None) -> FinalPlan:
    resolved_policy = policy or default_planning_policy()
    delivery_phases = _normalize_delivery_phases(plan.decomposition.delivery_phases)
    process_phases = _normalize_process_phases(plan.decomposition.process_phases)
    steps = _normalize_steps(plan, resolved_policy)
    steps = _compress_small_tasks(plan, steps, resolved_policy)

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
    draft = apply_human_gate_policy(draft, resolved_policy)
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
        validation=validation,
    )

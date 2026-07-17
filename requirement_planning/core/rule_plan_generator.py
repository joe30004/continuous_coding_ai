from .strategy_selector import select_strategy
from .types import (
    ComplexityAssessment,
    DeliveryPhaseDraft,
    HumanGateDraft,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    ProcessPhaseDraft,
    RequirementAnalysis,
    RequirementInput,
)


def _criteria(analysis: RequirementAnalysis) -> list[str]:
    return list(analysis.acceptance_criteria or ["The requested requirement is implemented and verified."])


def _step(
    index: int,
    title: str,
    description: str,
    expected_output: str,
    analysis: RequirementAnalysis,
    *,
    delivery_phase_id: str | None = None,
    process_phase_id: str | None = None,
    dependencies: list[str] | None = None,
    risk_level: str = "low",
    human_gate_required: bool = False,
) -> PlanStepDraft:
    return PlanStepDraft(
        id=f"step-{index}",
        title=title,
        description=description,
        order=index,
        expected_output=expected_output,
        acceptance_criteria=_criteria(analysis),
        dependencies=list(dependencies or []),
        delivery_phase_id=delivery_phase_id,
        process_phase_id=process_phase_id,
        affected_areas=list(analysis.suggested_context_needs),
        verification_strategy=["Verify the step output against its acceptance criteria."],
        risk_level=risk_level,  # type: ignore[arg-type]
        human_gate_required=human_gate_required,
    )


def _process_phases(delivery_phase_id: str | None = None, *, start: int = 1) -> list[ProcessPhaseDraft]:
    names = ("Analysis", "Design", "Implementation", "Verification")
    return [
        ProcessPhaseDraft(
            id=f"process-{start + index}",
            delivery_phase_id=delivery_phase_id,
            name=name,
            order=index + 1,
            goal=f"{name} work for the planned requirement.",
        )
        for index, name in enumerate(names)
    ]


def _xs_steps(analysis: RequirementAnalysis) -> list[PlanStepDraft]:
    return [
        _step(
            1,
            "Complete the requirement",
            analysis.normalized_goal,
            "Implemented and verified requirement result.",
            analysis,
        )
    ]


def _s_steps(analysis: RequirementAnalysis) -> list[PlanStepDraft]:
    return [
        _step(
            1,
            "Confirm scope",
            "Locate and confirm the requested change scope.",
            "Confirmed scope and implementation target.",
            analysis,
        ),
        _step(
            2,
            "Implement change",
            "Make the requested implementation change.",
            "Updated implementation matching the requirement.",
            analysis,
            dependencies=["step-1"],
        ),
        _step(
            3,
            "Verify result",
            "Verify the implementation satisfies acceptance criteria.",
            "Verification result for the requested change.",
            analysis,
            dependencies=["step-2"],
        ),
    ]


def _m_decomposition(analysis: RequirementAnalysis) -> PlanDecomposition:
    phases = _process_phases()
    steps = [
        _step(1, "Analyze requirement", "Analyze scope, constraints, and risks.", "Requirement analysis summary.", analysis, process_phase_id="process-1"),
        _step(2, "Design implementation", "Design the implementation approach.", "Implementation design.", analysis, process_phase_id="process-2", dependencies=["step-1"]),
        _step(3, "Implement plan", "Implement the designed change.", "Implemented change.", analysis, process_phase_id="process-3", dependencies=["step-2"], risk_level="medium"),
        _step(4, "Verify plan", "Verify behavior and regressions.", "Verification evidence.", analysis, process_phase_id="process-4", dependencies=["step-3"]),
    ]
    return PlanDecomposition(strategy="process_phase", process_phases=phases, steps=steps)


def _l_decomposition(analysis: RequirementAnalysis) -> PlanDecomposition:
    delivery = [
        DeliveryPhaseDraft("delivery-1", "MVP", 1, "Deliver the minimum useful planning capability.", _criteria(analysis)),
        DeliveryPhaseDraft("delivery-2", "Enhancement", 2, "Refine and harden the planning capability.", _criteria(analysis)),
    ]
    phases = _process_phases("delivery-1", start=1) + _process_phases("delivery-2", start=5)
    steps = [
        _step(1, "Analyze MVP", "Analyze MVP scope and constraints.", "MVP analysis.", analysis, delivery_phase_id="delivery-1", process_phase_id="process-1"),
        _step(2, "Implement MVP", "Implement MVP capability.", "MVP implementation.", analysis, delivery_phase_id="delivery-1", process_phase_id="process-3", dependencies=["step-1"], risk_level="medium"),
        _step(3, "Verify MVP", "Verify MVP behavior.", "MVP verification.", analysis, delivery_phase_id="delivery-1", process_phase_id="process-4", dependencies=["step-2"]),
        _step(4, "Enhance solution", "Implement enhancement phase work.", "Enhanced solution.", analysis, delivery_phase_id="delivery-2", process_phase_id="process-7", dependencies=["step-3"], risk_level="medium"),
        _step(5, "Verify delivery", "Run final delivery verification.", "Delivery verification evidence.", analysis, delivery_phase_id="delivery-2", process_phase_id="process-8", dependencies=["step-4"]),
    ]
    return PlanDecomposition(
        strategy="delivery_then_process_phase",
        delivery_phases=delivery,
        process_phases=phases,
        steps=steps,
    )


def _xl_decomposition(analysis: RequirementAnalysis) -> PlanDecomposition:
    names = ("Discovery", "MVP", "Multi-task Materialization", "Automation", "Observability", "Optimization")
    delivery = [
        DeliveryPhaseDraft(
            id=f"delivery-{index + 1}",
            name=name,
            order=index + 1,
            goal=f"Complete {name} delivery scope.",
            acceptance_criteria=_criteria(analysis),
        )
        for index, name in enumerate(names)
    ]
    steps: list[PlanStepDraft] = []
    previous: list[str] = []
    for index, phase in enumerate(delivery, start=1):
        step_id = f"step-{index}"
        steps.append(
            _step(
                index,
                f"Deliver {phase.name}",
                phase.goal,
                f"{phase.name} delivery output.",
                analysis,
                delivery_phase_id=phase.id,
                dependencies=previous,
                risk_level="high" if index >= 3 else "medium",
                human_gate_required=index in (1, 3),
            )
        )
        previous = [step_id]
    return PlanDecomposition(strategy="multi_delivery_phase", delivery_phases=delivery, steps=steps)


def generate_rule_plan(
    input: RequirementInput,
    analysis: RequirementAnalysis,
    complexity: ComplexityAssessment,
) -> PlanDraft:
    strategy = select_strategy(complexity, analysis=analysis)
    human_gates: list[HumanGateDraft] = []
    if strategy == "direct_task":
        decomposition = PlanDecomposition(strategy=strategy, steps=_xs_steps(analysis))
    elif strategy == "steps_only":
        decomposition = PlanDecomposition(strategy=strategy, steps=_s_steps(analysis))
    elif strategy == "process_phase":
        decomposition = _m_decomposition(analysis)
    elif strategy == "delivery_then_process_phase":
        decomposition = _l_decomposition(analysis)
    elif strategy == "multi_delivery_phase":
        decomposition = _xl_decomposition(analysis)
        human_gates = [
            HumanGateDraft(True, "XL plans require human review before acceptance.", "before_plan_acceptance"),
            HumanGateDraft(True, "XL plans require human review before materialization.", "before_materialization"),
        ]
    else:
        decomposition = PlanDecomposition(strategy="clarification_first", steps=_xs_steps(analysis))
        human_gates = [
            HumanGateDraft(True, "Unclear points must be resolved before plan acceptance.", "before_plan_acceptance")
        ]

    return PlanDraft(
        requirement_summary=input.title,
        complexity=complexity,
        decomposition=decomposition,
        open_questions=list(analysis.unclear_points),
        risks=list(analysis.risk_signals),
        human_gates=human_gates,
    )

from .localization import PlanningMessages, planning_messages, resolve_planning_language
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


def _criteria(analysis: RequirementAnalysis, messages: PlanningMessages) -> list[str]:
    return list(analysis.acceptance_criteria or [messages.default_acceptance_criteria])


def _step(
    index: int,
    title: str,
    description: str,
    expected_output: str,
    analysis: RequirementAnalysis,
    messages: PlanningMessages,
    *,
    delivery_phase_id: str | None = None,
    process_phase_id: str | None = None,
    dependencies: list[str] | None = None,
    risk_level: str = "low",
    human_gate_required: bool = False,
    metadata: dict[str, object] | None = None,
) -> PlanStepDraft:
    return PlanStepDraft(
        id=f"step-{index}",
        title=title,
        description=description,
        order=index,
        expected_output=expected_output,
        acceptance_criteria=_criteria(analysis, messages),
        dependencies=list(dependencies or []),
        delivery_phase_id=delivery_phase_id,
        process_phase_id=process_phase_id,
        affected_areas=list(analysis.suggested_context_needs),
        verification_strategy=[messages.default_verification_strategy],
        risk_level=risk_level,  # type: ignore[arg-type]
        human_gate_required=human_gate_required,
        metadata=dict(metadata or {}),
    )


def _process_phases(
    messages: PlanningMessages,
    delivery_phase_id: str | None = None,
    *,
    start: int = 1,
) -> list[ProcessPhaseDraft]:
    return [
        ProcessPhaseDraft(
            id=f"process-{start + index}",
            delivery_phase_id=delivery_phase_id,
            name=name,
            order=index + 1,
            goal=messages.process_phase_goal_template.format(name=name),
        )
        for index, name in enumerate(messages.process_phase_names)
    ]


def _xs_steps(analysis: RequirementAnalysis, messages: PlanningMessages) -> list[PlanStepDraft]:
    return [
        _step(
            1,
            messages.xs_title,
            analysis.normalized_goal,
            messages.xs_expected_output,
            analysis,
            messages,
        )
    ]


def _s_steps(analysis: RequirementAnalysis, messages: PlanningMessages) -> list[PlanStepDraft]:
    return [
        _step(
            1,
            messages.s_confirm_title,
            messages.s_confirm_description,
            messages.s_confirm_expected_output,
            analysis,
            messages,
        ),
        _step(
            2,
            messages.s_implement_title,
            messages.s_implement_description,
            messages.s_implement_expected_output,
            analysis,
            messages,
            dependencies=["step-1"],
        ),
        _step(
            3,
            messages.s_verify_title,
            messages.s_verify_description,
            messages.s_verify_expected_output,
            analysis,
            messages,
            dependencies=["step-2"],
        ),
    ]


def _m_decomposition(analysis: RequirementAnalysis, messages: PlanningMessages) -> PlanDecomposition:
    phases = _process_phases(messages)
    steps = [
        _step(
            1,
            messages.m_analyze_title,
            messages.m_analyze_description,
            messages.m_analyze_expected_output,
            analysis,
            messages,
            process_phase_id="process-1",
            metadata={"workPackageRole": "contract"},
        ),
        _step(
            2,
            messages.m_implement_title,
            messages.m_implement_description,
            messages.m_implement_expected_output,
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-1"],
            risk_level="medium",
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            3,
            messages.m_verify_title,
            messages.m_verify_description,
            messages.m_verify_expected_output,
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=["step-1"],
            metadata={"workPackageRole": "verification"},
        ),
        _step(
            4,
            messages.l_verify_delivery_title,
            messages.l_verify_delivery_description,
            messages.l_verify_delivery_expected_output,
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=["step-2", "step-3"],
            metadata={"workPackageRole": "integration"},
        ),
    ]
    return PlanDecomposition(strategy="process_phase", process_phases=phases, steps=steps)


def _l_decomposition(analysis: RequirementAnalysis, messages: PlanningMessages) -> PlanDecomposition:
    delivery = [
        DeliveryPhaseDraft("delivery-1", messages.l_mvp_name, 1, messages.l_mvp_goal, _criteria(analysis, messages)),
        DeliveryPhaseDraft("delivery-2", messages.l_enhancement_name, 2, messages.l_enhancement_goal, _criteria(analysis, messages)),
    ]
    phases = _process_phases(messages, "delivery-1", start=1) + _process_phases(messages, "delivery-2", start=5)
    steps = [
        _step(
            1,
            messages.l_analyze_mvp_title,
            messages.l_analyze_mvp_description,
            messages.l_analyze_mvp_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-1",
            process_phase_id="process-1",
            metadata={"workPackageRole": "contract"},
        ),
        _step(
            2,
            messages.l_implement_mvp_title,
            messages.l_implement_mvp_description,
            messages.l_implement_mvp_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-1",
            process_phase_id="process-3",
            dependencies=["step-1"],
            risk_level="medium",
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            3,
            messages.l_verify_mvp_title,
            messages.l_verify_mvp_description,
            messages.l_verify_mvp_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-1",
            process_phase_id="process-4",
            dependencies=["step-1"],
            metadata={"workPackageRole": "verification"},
        ),
        _step(
            4,
            messages.l_enhance_title,
            messages.l_enhance_description,
            messages.l_enhance_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-2",
            process_phase_id="process-7",
            dependencies=["step-1"],
            risk_level="medium",
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            5,
            messages.l_verify_delivery_title,
            messages.l_verify_delivery_description,
            messages.l_verify_delivery_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-2",
            process_phase_id="process-8",
            dependencies=["step-2", "step-3", "step-4"],
            metadata={"workPackageRole": "integration"},
        ),
    ]
    return PlanDecomposition(
        strategy="delivery_then_process_phase",
        delivery_phases=delivery,
        process_phases=phases,
        steps=steps,
    )


def _xl_decomposition(analysis: RequirementAnalysis, messages: PlanningMessages) -> PlanDecomposition:
    delivery = [
        DeliveryPhaseDraft(
            id=f"delivery-{index + 1}",
            name=name,
            order=index + 1,
            goal=messages.xl_delivery_goal_template.format(name=name),
            acceptance_criteria=_criteria(analysis, messages),
        )
        for index, name in enumerate(messages.xl_delivery_names)
    ]
    steps: list[PlanStepDraft] = []
    final_index = len(delivery)
    for index, phase in enumerate(delivery, start=1):
        if index == 1:
            dependencies: list[str] = []
        elif index == final_index:
            dependencies = [f"step-{dependency_index}" for dependency_index in range(2, final_index)] or ["step-1"]
        else:
            dependencies = ["step-1"]
        role = "contract" if index == 1 else "integration" if index == final_index else "implementation"
        steps.append(
            _step(
                index,
                messages.xl_deliver_title_template.format(name=phase.name),
                phase.goal,
                messages.xl_deliver_expected_output_template.format(name=phase.name),
                analysis,
                messages,
                delivery_phase_id=phase.id,
                dependencies=dependencies,
                risk_level="high" if index >= 3 else "medium",
                human_gate_required=index in (1, 3),
                metadata={"workPackageRole": role},
            )
        )
    return PlanDecomposition(strategy="multi_delivery_phase", delivery_phases=delivery, steps=steps)


def generate_rule_plan(
    input: RequirementInput,
    analysis: RequirementAnalysis,
    complexity: ComplexityAssessment,
    *,
    language: str | None = None,
) -> PlanDraft:
    resolved_language = language or resolve_planning_language(input.metadata)
    messages = planning_messages(resolved_language)
    strategy = select_strategy(complexity, analysis=analysis)
    human_gates: list[HumanGateDraft] = []
    if strategy == "direct_task":
        decomposition = PlanDecomposition(strategy=strategy, steps=_xs_steps(analysis, messages))
    elif strategy == "steps_only":
        decomposition = PlanDecomposition(strategy=strategy, steps=_s_steps(analysis, messages))
    elif strategy == "process_phase":
        decomposition = _m_decomposition(analysis, messages)
    elif strategy == "delivery_then_process_phase":
        decomposition = _l_decomposition(analysis, messages)
    elif strategy == "multi_delivery_phase":
        decomposition = _xl_decomposition(analysis, messages)
        human_gates = [
            HumanGateDraft(True, messages.xl_acceptance_reason, "before_plan_acceptance"),
            HumanGateDraft(True, messages.xl_materialization_reason, "before_materialization"),
        ]
    else:
        decomposition = PlanDecomposition(strategy="clarification_first", steps=_xs_steps(analysis, messages))
        human_gates = [
            HumanGateDraft(True, messages.unclear_acceptance_reason, "before_plan_acceptance")
        ]

    return PlanDraft(
        requirement_summary=input.title,
        complexity=complexity,
        decomposition=decomposition,
        open_questions=list(analysis.unclear_points),
        risks=list(analysis.risk_signals),
        human_gates=human_gates,
    )

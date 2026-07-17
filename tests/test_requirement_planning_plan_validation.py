from dataclasses import replace

from requirement_planning.core import (
    ComplexityAssessment,
    DeliveryPhaseDraft,
    HumanGateDraft,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    ProcessPhaseDraft,
    validate_plan,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def _assessment(size: str) -> ComplexityAssessment:
    return ComplexityAssessment(
        size=size,
        score=0,
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
    )


def _step(step_id: str = "step-1", dependencies: list[str] | None = None) -> PlanStepDraft:
    return PlanStepDraft(
        id=step_id,
        title="Do work",
        description="Do the planned work.",
        order=1,
        expected_output="Completed work.",
        acceptance_criteria=["Work is complete."],
        dependencies=dependencies or [],
    )


def _plan(size: str, decomposition: PlanDecomposition, human_gates=None) -> PlanDraft:
    return PlanDraft(
        requirement_summary="Requirement",
        complexity=_assessment(size),
        decomposition=decomposition,
        human_gates=human_gates or [],
    )


def test_xs_and_s_plans_reject_phases():
    delivery = [DeliveryPhaseDraft("delivery-1", "MVP", 1, "Goal", ["Done"])]
    process = [ProcessPhaseDraft("process-1", "Analysis", 1, "Goal")]

    for size, strategy in (("XS", "direct_task"), ("S", "steps_only")):
        result = validate_plan(
            _plan(
                size,
                PlanDecomposition(
                    strategy=strategy,
                    delivery_phases=delivery,
                    process_phases=process,
                    steps=[_step()],
                ),
            )
        )

        assert result.ok is False
        assert [error.code for error in result.errors].count("phase_not_allowed") == 2


def test_l_plan_requires_delivery_and_process_phases():
    result = validate_plan(
        _plan("L", PlanDecomposition(strategy="delivery_then_process_phase", steps=[_step()]))
    )

    assert result.ok is False
    assert any(error.code == "phase_required" for error in result.errors)


def test_xl_plan_requires_multiple_delivery_phases_and_human_gate():
    result = validate_plan(
        _plan(
            "XL",
            PlanDecomposition(
                strategy="multi_delivery_phase",
                delivery_phases=[DeliveryPhaseDraft("delivery-1", "Discovery", 1, "Goal", ["Done"])],
                steps=[_step()],
            ),
        )
    )

    assert result.ok is False
    assert any(error.code == "multiple_delivery_required" for error in result.errors)
    assert any(error.code == "human_gate_required" for error in result.errors)


def test_xl_plan_with_multiple_delivery_phases_and_human_gate_passes_policy():
    delivery = [
        DeliveryPhaseDraft("delivery-1", "Discovery", 1, "Goal", ["Done"]),
        DeliveryPhaseDraft("delivery-2", "MVP", 2, "Goal", ["Done"]),
    ]
    result = validate_plan(
        _plan(
            "XL",
            PlanDecomposition(strategy="multi_delivery_phase", delivery_phases=delivery, steps=[_step()]),
            human_gates=[HumanGateDraft(True, "Review XL plan.", "before_plan_acceptance")],
        )
    )

    assert result.ok is True


def test_missing_step_dependency_fails_validation():
    result = validate_plan(
        _plan(
            "XS",
            PlanDecomposition(strategy="direct_task", steps=[_step(dependencies=["missing-step"])]),
        )
    )

    assert result.ok is False
    assert any(error.code == "missing_dependency" for error in result.errors)


def test_cyclic_step_dependencies_fail_validation():
    first = replace(_step("step-1"), dependencies=["step-2"])
    second = replace(_step("step-2"), order=2, dependencies=["step-1"])

    result = validate_plan(
        _plan("S", PlanDecomposition(strategy="steps_only", steps=[first, second]))
    )

    assert result.ok is False
    assert any(error.code == "cyclic_dependencies" for error in result.errors)

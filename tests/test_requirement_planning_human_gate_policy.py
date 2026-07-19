from dataclasses import replace

from requirement_planning.core import (
    ComplexityAssessment,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    apply_human_gate_policy,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS, HumanGateDraft


def _complexity(size: str, *, human_review: bool = False) -> ComplexityAssessment:
    score_by_size = {"XS": 0, "S": 3, "M": 6, "L": 10, "XL": 15}
    return ComplexityAssessment(
        size=size,
        score=score_by_size[size],
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
        requires_human_review=human_review,
    )


def _step(**kwargs) -> PlanStepDraft:
    return PlanStepDraft(
        id="step-1",
        title="Implement",
        description="Implement the change.",
        order=1,
        expected_output="Done.",
        acceptance_criteria=["Accepted."],
        **kwargs,
    )


def _plan(size: str, **kwargs) -> PlanDraft:
    return PlanDraft(
        requirement_summary="Requirement",
        complexity=_complexity(size, human_review=kwargs.pop("human_review", False)),
        decomposition=PlanDecomposition(strategy="direct_task", steps=[_step()]),
        **kwargs,
    )


def test_xs_and_s_do_not_require_human_gate_by_default():
    for size in ("XS", "S"):
        plan = apply_human_gate_policy(_plan(size))
        assert plan.human_gates == []


def test_always_skip_clears_all_human_gates():
    base = _plan(
        "XL",
        open_questions=["Which API?"],
        human_gates=[
            HumanGateDraft(
                required=True,
                reason="Model requested review.",
                stage="before_execution",
                related_step_ids=["step-1"],
            )
        ],
    )
    risky_step = replace(
        base.decomposition.steps[0],
        description="Change database schema and deploy to production.",
        risk_level="high",
        human_gate_required=True,
    )

    plan = apply_human_gate_policy(
        replace(base, decomposition=replace(base.decomposition, steps=[risky_step])),
        human_gate_mode="always_skip",
        materialization_requested=True,
        fallback_used="rule_only",
        normalizer_auto_fixes=["fixed"],
    )

    assert plan.human_gates == []


def test_m_with_open_questions_requires_plan_acceptance_gate():
    plan = apply_human_gate_policy(_plan("M", open_questions=["Which API?"]))

    assert any(gate.stage == "before_plan_acceptance" and gate.required for gate in plan.human_gates)


def test_l_and_xl_require_acceptance_and_materialization_gates():
    for size in ("L", "XL"):
        plan = apply_human_gate_policy(_plan(size))
        stages = {gate.stage for gate in plan.human_gates if gate.required}
        assert "before_plan_acceptance" in stages
        assert "before_materialization" in stages


def test_fallback_to_rule_only_for_m_plus_requires_human_review():
    plan = apply_human_gate_policy(_plan("M"), fallback_used="rule_only", fallback_reason_code="agent_timeout")

    assert any("agent_timeout" in gate.reason for gate in plan.human_gates)


def test_risky_steps_add_execution_gate_with_related_steps():
    base = _plan("S")
    risky_step = replace(base.decomposition.steps[0], risk_level="high", human_gate_required=True)
    plan = apply_human_gate_policy(
        replace(base, decomposition=replace(base.decomposition, steps=[risky_step]))
    )

    execution_gates = [gate for gate in plan.human_gates if gate.stage == "before_execution"]
    assert execution_gates
    assert execution_gates[0].related_step_ids == ["step-1"]


def test_policy_based_risk_keywords_add_gate():
    base = _plan("S")
    risky_step = replace(
        base.decomposition.steps[0],
        description="Update database migration and deploy release config.",
    )

    plan = apply_human_gate_policy(replace(base, decomposition=replace(base.decomposition, steps=[risky_step])))

    stages = {gate.stage for gate in plan.human_gates if gate.required}
    assert "before_execution" in stages
    assert "before_external_side_effect" in stages


def test_always_require_adds_acceptance_and_materialization_to_low_risk_plan():
    plan = apply_human_gate_policy(_plan("XS"), human_gate_mode="always_require")

    stages = {gate.stage for gate in plan.human_gates if gate.required}
    assert "before_plan_acceptance" in stages
    assert "before_materialization" in stages

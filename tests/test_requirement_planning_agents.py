
from requirement_planning.agents import (
    MockAgentRuntime,
    ReviewPlanOutput,
    plan_requirement_with_runtime,
)
from requirement_planning.core import (
    ComplexityAssessment,
    PlanDecomposition,
    PlanDraft,
    RequirementInput,
    plan_requirement_rule_only,
    validate_plan,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def _complexity(size: str) -> ComplexityAssessment:
    score_by_size = {"XS": 0, "S": 3, "M": 6, "L": 10, "XL": 15}
    return ComplexityAssessment(
        size=size,
        score=score_by_size[size],
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
        requires_agent=size in ("M", "L", "XL"),
        requires_human_review=size in ("L", "XL"),
    )


def _m_requirement() -> RequirementInput:
    return RequirementInput(
        title="Add scheduler workflow API planning",
        description="workflow scheduler api persistence",
    )


def _l_requirement() -> RequirementInput:
    return RequirementInput(
        title="Add database workflow recovery",
        description="database migration lock recovery workflow api",
    )


def _invalid_plan() -> PlanDraft:
    return PlanDraft(
        requirement_summary="Invalid",
        complexity=_complexity("M"),
        decomposition=PlanDecomposition(strategy="process_phase", steps=[]),
    )


def test_xs_and_s_routes_do_not_call_runtime():
    runtime = MockAgentRuntime()

    for requirement in (
        RequirementInput(title="Fix typo", description="typo"),
        RequirementInput(title="Add small setting", description="Add a setting with UI verification"),
    ):
        result = plan_requirement_with_runtime(requirement, runtime=runtime)
        assert result.used_agent is False
        assert result.fallback_reason is None

    assert runtime.calls == []


def test_m_route_calls_analyzer_and_plan_generator_only():
    runtime = MockAgentRuntime()

    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)

    assert result.used_agent is True
    assert runtime.calls == ["requirement_analyzer", "plan_generator"]
    assert result.final_plan.complexity.size == "M"
    assert validate_plan(result.final_plan).ok is True


def test_l_route_calls_all_agent_roles():
    runtime = MockAgentRuntime()

    result = plan_requirement_with_runtime(_l_requirement(), runtime=runtime)

    assert result.used_agent is True
    assert runtime.calls == [
        "requirement_analyzer",
        "complexity_judge",
        "plan_generator",
        "plan_reviewer",
    ]
    assert result.review is not None
    assert validate_plan(result.final_plan).ok is True


def test_runtime_error_falls_back_to_rule_only():
    runtime = MockAgentRuntime(fail_on={"plan_generator"})

    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)
    rule_plan = plan_requirement_rule_only(_m_requirement())

    assert result.used_agent is True
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_execution_failed"
    assert result.final_plan.agent is not None
    assert result.final_plan.agent.metadata["fallback_used"] == "rule_only"
    assert result.final_plan.decomposition.strategy == rule_plan.decomposition.strategy


def test_invalid_agent_plan_falls_back_to_rule_only():
    runtime = MockAgentRuntime(plan=_invalid_plan())

    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)

    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "plan_validation_failed"
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True
    assert result.final_plan.decomposition.steps


def test_l_review_rejection_falls_back_to_rule_only():
    runtime = MockAgentRuntime(
        review=ReviewPlanOutput(approved=False, issues=["Blocking issue"], suggestions=[])
    )

    result = plan_requirement_with_runtime(_l_requirement(), runtime=runtime)

    assert result.fallback_reason is not None
    assert "Blocking issue" in result.fallback_reason
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True


def test_successful_agent_plan_is_normalized_and_valid():
    runtime = MockAgentRuntime()
    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)

    assert result.fallback_reason is None
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True
    assert [step.order for step in result.final_plan.decomposition.steps] == sorted(
        step.order for step in result.final_plan.decomposition.steps
    )


def test_rule_only_behavior_does_not_regress():
    requirement = RequirementInput(title="Fix typo in settings label", description="修改文案 typo")

    direct = plan_requirement_rule_only(requirement)
    assisted = plan_requirement_with_runtime(requirement, runtime=MockAgentRuntime()).final_plan

    assert assisted.agent is None
    assert assisted.decomposition.strategy == direct.decomposition.strategy
    assert assisted.complexity.size == direct.complexity.size

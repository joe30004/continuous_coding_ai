from requirement_planning.core import (
    ComplexityAssessment,
    RequirementAnalysis,
    default_planning_policy,
    select_strategy,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def _assessment(size: str) -> ComplexityAssessment:
    return ComplexityAssessment(
        size=size,
        score=0,
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
    )


def test_strategy_selector_uses_size_defaults():
    assert select_strategy(_assessment("XS")) == "direct_task"
    assert select_strategy(_assessment("S")) == "steps_only"
    assert select_strategy(_assessment("M")) == "process_phase"
    assert select_strategy(_assessment("L")) == "delivery_then_process_phase"
    assert select_strategy(_assessment("XL")) == "multi_delivery_phase"


def test_default_policy_generates_execution_plans_for_non_xs_sizes():
    policy = default_planning_policy()

    assert policy.execution_plan_sizes == ("S", "M", "L", "XL")
    assert dict(policy.default_execution_plan_parallelism) == {
        "S": 2,
        "M": 2,
        "L": 4,
        "XL": 6,
    }


def test_strategy_selector_uses_clarification_first_for_unclear_requirements():
    analysis = RequirementAnalysis(
        normalized_goal="Add unclear feature",
        unclear_points=["Acceptance is unclear."],
    )

    assert select_strategy(_assessment("M"), analysis=analysis) == "clarification_first"

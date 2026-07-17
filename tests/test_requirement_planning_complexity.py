from requirement_planning.core import (
    ComplexityAssessment,
    default_planning_policy,
    reconcile_complexity,
    score_complexity,
    size_for_score,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS, RequirementAnalysis


def _dimension_scores(total: int) -> dict:
    scores = {dimension: 0 for dimension in COMPLEXITY_DIMENSIONS}
    remaining = total
    for dimension in COMPLEXITY_DIMENSIONS:
        value = min(3, remaining)
        scores[dimension] = value
        remaining -= value
        if remaining <= 0:
            break
    return scores


def _assessment(score: int) -> ComplexityAssessment:
    return ComplexityAssessment(
        size=size_for_score(score),
        score=score,
        dimension_scores=_dimension_scores(score),
        reasons=[f"score {score}"],
    )


def test_complexity_score_boundaries_map_to_sizes():
    cases = [(0, "XS"), (2, "XS"), (3, "S"), (5, "S"), (6, "M"), (9, "M"), (10, "L"), (14, "L"), (15, "XL"), (21, "XL")]

    for score, expected_size in cases:
        assert size_for_score(score) == expected_size


def test_rule_scorer_detects_workflow_medium_complexity():
    analysis = RequirementAnalysis(
        normalized_goal="Add scheduler workflow API planning",
        assumptions=["The description provides the intended implementation scope."],
        risk_signals=["workflow_or_system_impact"],
        suggested_context_needs=["Workflow, scheduler, API, or persistence context"],
    )

    assessment = score_complexity(analysis)

    assert assessment.size == "M"
    assert assessment.requires_agent is True
    assert assessment.dimension_scores["moduleImpact"] == 2


def test_reconciler_returns_rule_result_without_agent_result():
    rule = _assessment(4)

    assert reconcile_complexity(rule, None) == rule


def test_reconciler_conservative_policy_selects_higher_complexity():
    rule = _assessment(4)
    agent = _assessment(12)

    reconciled = reconcile_complexity(rule, agent, default_planning_policy())

    assert reconciled.size == "L"
    assert reconciled.score == 12
    assert reconciled.requires_human_review is False
    assert any("Conservative sizing" in reason for reason in reconciled.reasons)

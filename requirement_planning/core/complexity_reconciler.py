from dataclasses import replace

from .complexity_scorer import higher_complexity, size_for_score
from .planning_policy import default_planning_policy
from .types import ComplexityAssessment, ComplexityDimension, PlanningPolicy


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _merge_dimension_scores(
    rule_result: ComplexityAssessment,
    agent_result: ComplexityAssessment,
    rule_weight: float,
    agent_weight: float,
) -> dict[ComplexityDimension, int]:
    dimensions = set(rule_result.dimension_scores) | set(agent_result.dimension_scores)
    merged: dict[ComplexityDimension, int] = {}
    for dimension in dimensions:
        rule_score = rule_result.dimension_scores.get(dimension, 0)
        agent_score = agent_result.dimension_scores.get(dimension, 0)
        merged[dimension] = max(0, min(3, round(rule_score * rule_weight + agent_score * agent_weight)))
    return merged


def reconcile_complexity(
    rule_result: ComplexityAssessment,
    agent_result: ComplexityAssessment | None,
    policy: PlanningPolicy | None = None,
) -> ComplexityAssessment:
    if agent_result is None:
        return rule_result

    resolved_policy = policy or default_planning_policy()
    complexity_policy = resolved_policy.complexity_policy
    score_delta = abs(rule_result.score - agent_result.score)
    if score_delta >= complexity_policy.large_difference_threshold:
        chosen = higher_complexity(rule_result, agent_result)
        return replace(
            chosen,
            reasons=_dedupe(
                rule_result.reasons
                + agent_result.reasons
                + [f"Rule and agent assessments diverged by {score_delta}; selected higher complexity and requires human review."]
            ),
            requires_human_review=True,
            requires_agent=rule_result.requires_agent or agent_result.requires_agent,
            confidence=min(rule_result.confidence, agent_result.confidence),
        )

    if complexity_policy.prefer_conservative_sizing:
        chosen = higher_complexity(rule_result, agent_result)
        return replace(
            chosen,
            reasons=_dedupe(rule_result.reasons + agent_result.reasons + ["Conservative sizing selected the higher complexity assessment."]),
            requires_human_review=rule_result.requires_human_review or agent_result.requires_human_review,
            requires_agent=rule_result.requires_agent or agent_result.requires_agent,
            confidence=min(rule_result.confidence, agent_result.confidence),
        )

    if score_delta <= complexity_policy.small_difference_threshold:
        dimensions = _merge_dimension_scores(
            rule_result,
            agent_result,
            complexity_policy.rule_weight,
            complexity_policy.agent_weight,
        )
        score = sum(dimensions.values())
        size = size_for_score(score, resolved_policy)
        return ComplexityAssessment(
            size=size,
            score=score,
            dimension_scores=dimensions,
            reasons=_dedupe(rule_result.reasons + agent_result.reasons + ["Rule and agent assessments were merged."]),
            requires_agent=size in resolved_policy.requires_agent_sizes,
            requires_human_review=(
                size in resolved_policy.human_review_sizes
                or rule_result.requires_human_review
                or agent_result.requires_human_review
            ),
            confidence=round((rule_result.confidence + agent_result.confidence) / 2, 2),
        )

    chosen = higher_complexity(rule_result, agent_result)
    return replace(
        chosen,
        reasons=_dedupe(rule_result.reasons + agent_result.reasons + ["Rule and agent assessments diverged; selected higher complexity."]),
        requires_human_review=True,
        requires_agent=rule_result.requires_agent or agent_result.requires_agent,
        confidence=min(rule_result.confidence, agent_result.confidence),
    )

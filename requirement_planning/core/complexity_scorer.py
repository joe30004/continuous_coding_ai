from .planning_policy import default_planning_policy
from .types import (
    COMPLEXITY_DIMENSIONS,
    ComplexityAssessment,
    ComplexityDimension,
    PlanningPolicy,
    RequirementAnalysis,
    RequirementSize,
)

_SIZE_RANK: dict[RequirementSize, int] = {"XS": 0, "S": 1, "M": 2, "L": 3, "XL": 4}


def clamp_dimension_score(value: int) -> int:
    return max(0, min(3, value))


def size_for_score(score: int, policy: PlanningPolicy | None = None) -> RequirementSize:
    resolved_policy = policy or default_planning_policy()
    for minimum, maximum, size in resolved_policy.score_size_ranges:
        if score >= minimum and (maximum is None or score <= maximum):
            return size
    return "XL"


def _score_from_signals(analysis: RequirementAnalysis) -> dict[ComplexityDimension, int]:
    signals = set(analysis.risk_signals)
    dimensions: dict[ComplexityDimension, int] = {dimension: 0 for dimension in COMPLEXITY_DIMENSIONS}

    if analysis.unclear_points:
        dimensions["clarity"] = 3
    elif "title_only" in signals:
        dimensions["clarity"] = 1

    broad_signals = {"broad_product_creation", "cross_layer_impact"}
    if "workflow_or_system_impact" in signals or signals & broad_signals:
        dimensions["moduleImpact"] = 2
        dimensions["scopeSize"] = 2
        dimensions["verification"] = max(dimensions["verification"], 2)
    if (
        "three_d_rendering" in signals or "realtime_interaction" in signals
    ) and "broad_product_creation" in signals:
        dimensions["dependency"] = max(dimensions["dependency"], 2)
        dimensions["verification"] = max(dimensions["verification"], 2)
    if "cross_layer_impact" in signals:
        dimensions["dependency"] = max(dimensions["dependency"], 2)
        dimensions["deliverySpan"] = max(dimensions["deliverySpan"], 2)
    if "insufficient_context" in signals:
        dimensions["clarity"] = max(dimensions["clarity"], 2)
    if "state_or_data_risk" in signals:
        dimensions["stateRisk"] = 3
        dimensions["verification"] = max(dimensions["verification"], 3)
    if "multi_stage_delivery" in signals:
        dimensions["deliverySpan"] = 3
        dimensions["dependency"] = max(dimensions["dependency"], 1)
    if "advanced_verification_needed" in signals:
        dimensions["verification"] = max(dimensions["verification"], 3)
    if "low_scope_change" in signals and not signals & broad_signals:
        dimensions["scopeSize"] = min(dimensions["scopeSize"], 1)
        dimensions["moduleImpact"] = min(dimensions["moduleImpact"], 1)

    if len(analysis.suggested_context_needs) >= 3:
        dimensions["dependency"] = max(dimensions["dependency"], 2)
    elif analysis.suggested_context_needs:
        dimensions["dependency"] = max(dimensions["dependency"], 1)

    return {dimension: clamp_dimension_score(score) for dimension, score in dimensions.items()}


def _reasons_for_scores(
    analysis: RequirementAnalysis,
    dimension_scores: dict[ComplexityDimension, int],
) -> list[str]:
    reasons: list[str] = []
    if analysis.unclear_points:
        reasons.append("Requirement has unclear points that may block acceptance.")
    if analysis.risk_signals:
        reasons.append("Rule analysis detected risk signals: " + ", ".join(analysis.risk_signals))
    for dimension, score in dimension_scores.items():
        if score >= 2:
            reasons.append(f"{dimension} scored {score}.")
    if not reasons:
        reasons.append("Requirement appears narrow and clear by rule analysis.")
    return reasons


def score_complexity(
    analysis: RequirementAnalysis,
    policy: PlanningPolicy | None = None,
) -> ComplexityAssessment:
    resolved_policy = policy or default_planning_policy()
    dimension_scores = _score_from_signals(analysis)
    score = sum(dimension_scores.values())
    size = size_for_score(score, resolved_policy)
    confidence = 0.9
    if analysis.unclear_points:
        confidence -= 0.35
    if analysis.risk_signals:
        confidence -= min(0.25, len(analysis.risk_signals) * 0.05)
    confidence = max(0.2, round(confidence, 2))

    return ComplexityAssessment(
        size=size,
        score=score,
        dimension_scores=dimension_scores,
        reasons=_reasons_for_scores(analysis, dimension_scores),
        requires_agent=size in resolved_policy.requires_agent_sizes,
        requires_human_review=(
            size in resolved_policy.human_review_sizes
            or bool(analysis.unclear_points)
            or dimension_scores["stateRisk"] >= 3
        ),
        confidence=confidence,
    )


def higher_complexity(left: ComplexityAssessment, right: ComplexityAssessment) -> ComplexityAssessment:
    if _SIZE_RANK[right.size] > _SIZE_RANK[left.size]:
        return right
    if _SIZE_RANK[right.size] < _SIZE_RANK[left.size]:
        return left
    return right if right.score > left.score else left

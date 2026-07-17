from .planning_policy import default_planning_policy
from .types import ComplexityAssessment, DecompositionStrategy, PlanningPolicy, RequirementAnalysis


def select_strategy(
    assessment: ComplexityAssessment,
    policy: PlanningPolicy | None = None,
    analysis: RequirementAnalysis | None = None,
) -> DecompositionStrategy:
    if analysis is not None and analysis.unclear_points:
        return "clarification_first"
    resolved_policy = policy or default_planning_policy()
    return resolved_policy.size_strategy_map[assessment.size]

from dataclasses import dataclass, replace

from requirement_planning.core import (
    AgentPlanMetadata,
    FinalPlan,
    PlanningContext,
    PlanningPolicy,
    RequirementInput,
    analyze_requirement,
    default_planning_policy,
    normalize_plan,
    normalize_requirement,
    plan_requirement_rule_only,
    reconcile_complexity,
    score_complexity,
)
from requirement_planning.core.plan_validator import PlanValidationError

from .routing import AgentRoutingPolicy, route_for_size
from .runtime import (
    AnalyzeRequirementInput,
    AssessComplexityInput,
    PlanningAgentError,
    PlanningAgentRuntime,
    ProposePlanInput,
    ReviewPlanInput,
    ReviewPlanOutput,
)


@dataclass(frozen=True)
class AgentPlanningResult:
    final_plan: FinalPlan
    used_agent: bool
    fallback_reason: str | None = None
    review: ReviewPlanOutput | None = None


def _fallback(
    requirement: RequirementInput,
    context: PlanningContext,
    policy: PlanningPolicy,
    reason: str,
) -> AgentPlanningResult:
    return AgentPlanningResult(
        final_plan=plan_requirement_rule_only(requirement, context, policy),
        used_agent=True,
        fallback_reason=reason,
    )


def plan_requirement_with_runtime(
    input: RequirementInput,
    context: PlanningContext | None = None,
    policy: PlanningPolicy | None = None,
    runtime: PlanningAgentRuntime | None = None,
    routing_policy: AgentRoutingPolicy | None = None,
) -> AgentPlanningResult:
    resolved_policy = policy or default_planning_policy()
    resolved_context = context or PlanningContext()

    normalized = normalize_requirement(input)
    rule_analysis = analyze_requirement(normalized, resolved_context)
    rule_complexity = score_complexity(rule_analysis, resolved_policy)
    route = route_for_size(rule_complexity.size, routing_policy)

    if runtime is None or not route.use_agent:
        return AgentPlanningResult(
            final_plan=plan_requirement_rule_only(normalized, resolved_context, resolved_policy),
            used_agent=False,
        )

    try:
        analysis = rule_analysis
        if route.requirement_analyzer:
            analysis = runtime.analyze_requirement(
                AnalyzeRequirementInput(normalized, resolved_context, resolved_policy, rule_analysis)
            )

        complexity = rule_complexity
        if route.complexity_judge:
            agent_complexity = runtime.assess_complexity(
                AssessComplexityInput(normalized, resolved_context, resolved_policy, analysis, rule_complexity)
            )
            complexity = reconcile_complexity(rule_complexity, agent_complexity, resolved_policy)

        draft = runtime.propose_plan(
            ProposePlanInput(normalized, resolved_context, resolved_policy, analysis, complexity)
        )
        if draft.agent is None:
            draft = replace(
                draft,
                agent=AgentPlanMetadata(provider=runtime.__class__.__name__),
            )
        draft = replace(draft, complexity=complexity)

        review: ReviewPlanOutput | None = None
        if route.plan_reviewer:
            review = runtime.review_plan(
                ReviewPlanInput(normalized, resolved_context, resolved_policy, analysis, complexity, draft)
            )
            if not review.approved:
                return _fallback(
                    normalized,
                    resolved_context,
                    resolved_policy,
                    "plan review rejected agent plan: " + "; ".join(review.issues),
                )

        final_plan = normalize_plan(draft, resolved_policy)
        return AgentPlanningResult(final_plan=final_plan, used_agent=True, review=review)
    except (PlanningAgentError, PlanValidationError, ValueError, TypeError, KeyError) as exc:
        return _fallback(normalized, resolved_context, resolved_policy, str(exc))

from dataclasses import dataclass, replace

from requirement_planning.core import (
    AgentPlanMetadata,
    FinalPlan,
    PlanningContext,
    PlanningPolicy,
    RequirementInput,
    analyze_requirement,
    apply_human_gate_policy,
    default_planning_policy,
    normalize_plan,
    apply_prediction_hints_to_plan,
    build_rule_prediction_bundle,
    merge_prediction_bundles,
    normalize_requirement,
    plan_requirement_rule_only,
    reconcile_complexity,
    score_complexity,
)
from requirement_planning.core.plan_validator import PlanValidationError

from .routing import AgentRoutingPolicy, route_for_size
from .runtime import (
    AgentRunTrace,
    AnalyzeRequirementInput,
    AssessComplexityInput,
    PlanningAgentError,
    PlanningAgentInvalidOutputError,
    PlanningAgentParseError,
    PlanningAgentRuntime,
    PlanningAgentSchemaValidationError,
    PlanningAgentTimeoutError,
    PlanningAgentUnavailableError,
    ProposePlanInput,
    ReviewPlanInput,
    ReviewPlanOutput,
)


@dataclass(frozen=True)
class AgentPlanningResult:
    final_plan: FinalPlan
    used_agent: bool
    fallback_reason: str | None = None
    fallback_reason_code: str | None = None
    review: ReviewPlanOutput | None = None
    traces: list[AgentRunTrace] | None = None


def _drain_traces(runtime: PlanningAgentRuntime | None) -> list[AgentRunTrace]:
    drain = getattr(runtime, "drain_traces", None)
    if callable(drain):
        return list(drain())
    return []


def fallback_code_for_exception(exc: Exception) -> str:
    if isinstance(exc, PlanningAgentTimeoutError):
        return "agent_timeout"
    if isinstance(exc, PlanningAgentUnavailableError):
        return "agent_unavailable"
    if isinstance(exc, PlanningAgentParseError):
        return "json_parse_failed"
    if isinstance(exc, PlanningAgentSchemaValidationError):
        return "schema_validation_failed"
    if isinstance(exc, PlanningAgentInvalidOutputError):
        return "agent_invalid_output"
    if isinstance(exc, PlanValidationError):
        return "plan_validation_failed"
    if isinstance(exc, PlanningAgentError):
        return "agent_execution_failed"
    return "agent_conversion_failed"


def _with_fallback_metadata(
    final_plan: FinalPlan,
    *,
    reason: str,
    reason_code: str,
    original_provider: str,
    policy: PlanningPolicy,
) -> FinalPlan:
    agent = AgentPlanMetadata(
        provider="rule_only",
        metadata={
            "fallback_used": "rule_only",
            "fallback_reason_code": reason_code,
            "fallback_reason_summary": reason,
            "original_agent_provider": original_provider,
            "original_agent_status": "failed",
        },
    )
    draft = replace(final_plan, agent=agent, validation=None)
    draft = apply_human_gate_policy(
        draft,
        policy,
        fallback_used="rule_only",
        fallback_reason_code=reason_code,
    )
    return replace(final_plan, human_gates=draft.human_gates, agent=agent)


def _fallback(
    requirement: RequirementInput,
    context: PlanningContext,
    policy: PlanningPolicy,
    reason: str,
    *,
    reason_code: str,
    runtime: PlanningAgentRuntime | None,
) -> AgentPlanningResult:
    original_provider = runtime.__class__.__name__ if runtime is not None else "unknown"
    final_plan = plan_requirement_rule_only(requirement, context, policy)
    final_plan = _with_fallback_metadata(
        final_plan,
        reason=reason,
        reason_code=reason_code,
        original_provider=original_provider,
        policy=policy,
    )
    return AgentPlanningResult(
        final_plan=final_plan,
        used_agent=True,
        fallback_reason=reason,
        fallback_reason_code=reason_code,
        traces=_drain_traces(runtime),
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
            traces=[],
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

        rule_predictions = build_rule_prediction_bundle(
            normalized,
            resolved_context,
            analysis,
            complexity,
            resolved_policy,
        )
        draft = runtime.propose_plan(
            ProposePlanInput(normalized, resolved_context, resolved_policy, analysis, complexity, rule_predictions)
        )
        if draft.agent is None:
            draft = replace(
                draft,
                agent=AgentPlanMetadata(provider=runtime.__class__.__name__),
            )
        merged_predictions = merge_prediction_bundles(rule_predictions, draft.prediction_hints, resolved_policy)
        draft = replace(draft, complexity=complexity)
        draft = apply_prediction_hints_to_plan(draft, merged_predictions)
        draft = apply_human_gate_policy(draft, resolved_policy)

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
                    reason_code="plan_review_rejected",
                    runtime=runtime,
                )

        final_plan = normalize_plan(draft, resolved_policy)
        return AgentPlanningResult(final_plan=final_plan, used_agent=True, review=review, traces=_drain_traces(runtime))
    except (PlanningAgentError, PlanValidationError, ValueError, TypeError, KeyError) as exc:
        return _fallback(
            normalized,
            resolved_context,
            resolved_policy,
            str(exc),
            reason_code=fallback_code_for_exception(exc),
            runtime=runtime,
        )

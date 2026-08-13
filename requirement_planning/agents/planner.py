from collections.abc import Callable
from dataclasses import dataclass, replace

from requirement_planning.core import (
    AgentGenerationStatus,
    AgentPlanMetadata,
    FinalPlan,
    PlanGenerationOutcome,
    PlanningContext,
    PlanningPolicy,
    RequirementInput,
    SemanticQualityResult,
    analyze_requirement,
    apply_human_gate_policy,
    apply_prediction_hints_to_plan,
    build_rule_prediction_bundle,
    default_planning_policy,
    generate_rule_plan,
    merge_prediction_bundles,
    normalize_plan,
    normalize_requirement,
    plan_requirement_rule_only,
    reconcile_complexity,
    resolve_planning_language,
    score_complexity,
    validate_fallback_plan_quality,
)
from requirement_planning.core.plan_validator import PlanValidationError

from .routing import AgentRoutingPolicy, route_for_size
from .runtime import (
    AgentRunTrace,
    AnalyzeRequirementInput,
    AssessComplexityInput,
    PlanningAgentCancelledError,
    PlanningAgentDeadlineExceededError,
    PlanningAgentError,
    PlanningAgentInvalidOutputError,
    PlanningAgentParseError,
    PlanningAgentRuntime,
    PlanningAgentSchemaValidationError,
    PlanningAgentTimeoutError,
    PlanningAgentUnavailableError,
    PlanningExecutionBudget,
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
    outcome: PlanGenerationOutcome | None = None
    agent_generation_status: AgentGenerationStatus | None = None
    semantic_quality: SemanticQualityResult | None = None


PlanningProgressCallback = Callable[[str, dict[str, object]], None]


def _budget_progress(budget: PlanningExecutionBudget | None) -> dict[str, object]:
    if budget is None:
        return {}
    return {
        "elapsed_seconds": budget.elapsed_seconds(),
        "remaining_seconds": budget.remaining_seconds(),
        "deadline_at": budget.deadline_at_iso,
    }


def _emit_progress(
    progress_callback: PlanningProgressCallback | None,
    event_type: str,
    **data: object,
) -> None:
    if progress_callback is None:
        return
    try:
        progress_callback(event_type, data)
    except Exception:
        return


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


def agent_generation_status_for_fallback_code(reason_code: str) -> AgentGenerationStatus:
    if reason_code == "agent_timeout":
        return "timed_out"
    if reason_code == "agent_unavailable":
        return "unavailable"
    if reason_code in {
        "json_parse_failed",
        "schema_validation_failed",
        "agent_invalid_output",
        "plan_validation_failed",
    }:
        return "invalid_output"
    return "failed"


def _semantic_metadata(
    outcome: PlanGenerationOutcome,
    agent_status: AgentGenerationStatus,
    quality: SemanticQualityResult,
) -> dict[str, object]:
    return {
        "generation_outcome": outcome,
        "agent_generation_status": agent_status,
        "semantic_quality_status": quality.status,
        "semantic_quality_issues": [
            {"code": issue.code, "message": issue.message, "path": issue.path}
            for issue in quality.issues
        ],
    }


def _fallback_outcome(
    agent_status: AgentGenerationStatus,
    quality: SemanticQualityResult,
) -> PlanGenerationOutcome:
    if agent_status == "timed_out" or not quality.passed:
        return "degraded_fallback"
    return "succeeded_rule_only"


def _with_generation_metadata(
    final_plan: FinalPlan,
    outcome: PlanGenerationOutcome,
    agent_status: AgentGenerationStatus,
    quality: SemanticQualityResult,
) -> FinalPlan:
    existing = final_plan.agent
    if existing is None:
        return final_plan
    metadata = dict(existing.metadata)
    metadata.update(_semantic_metadata(outcome, agent_status, quality))
    return replace(final_plan, agent=replace(existing, metadata=metadata))


def _with_fallback_metadata(
    final_plan: FinalPlan,
    *,
    reason: str,
    reason_code: str,
    original_provider: str,
    policy: PlanningPolicy,
    language: str | None = None,
) -> FinalPlan:
    metadata = {
        "fallback_used": "rule_only",
        "fallback_reason_code": reason_code,
        "fallback_reason_summary": reason,
        "original_agent_provider": original_provider,
        "original_agent_status": "failed",
    }
    if language is not None:
        metadata["planning_language"] = language
    agent = AgentPlanMetadata(
        provider="rule_only",
        metadata=metadata,
    )
    draft = replace(final_plan, agent=agent, validation=None)
    draft = apply_human_gate_policy(
        draft,
        policy,
        fallback_used="rule_only",
        fallback_reason_code=reason_code,
        language=language,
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
    language: str | None = None,
) -> AgentPlanningResult:
    original_provider = runtime.__class__.__name__ if runtime is not None else "unknown"
    final_plan = plan_requirement_rule_only(requirement, context, policy)
    final_plan = _with_fallback_metadata(
        final_plan,
        reason=reason,
        reason_code=reason_code,
        original_provider=original_provider,
        policy=policy,
        language=language,
    )
    quality = validate_fallback_plan_quality(requirement, final_plan, agent_failure=True)
    agent_status = agent_generation_status_for_fallback_code(reason_code)
    outcome = _fallback_outcome(agent_status, quality)
    final_plan = _with_generation_metadata(final_plan, outcome, agent_status, quality)
    return AgentPlanningResult(
        final_plan=final_plan,
        used_agent=True,
        fallback_reason=reason,
        fallback_reason_code=reason_code,
        traces=_drain_traces(runtime),
        outcome=outcome,
        agent_generation_status=agent_status,
        semantic_quality=quality,
    )


def _complexity_metadata(
    *,
    source: str,
    rule_complexity: object,
    agent_complexity: object | None = None,
    final_complexity: object | None = None,
    fallback_reason: str | None = None,
    fallback_reason_code: str | None = None,
    original_provider: str | None = None,
) -> dict[str, object]:
    metadata: dict[str, object] = {
        "complexity_source": source,
        "rule_complexity_size": rule_complexity.size,
        "rule_complexity_score": rule_complexity.score,
    }
    if agent_complexity is not None:
        metadata.update(
            {
                "agent_complexity_size": agent_complexity.size,
                "agent_complexity_score": agent_complexity.score,
            }
        )
    if final_complexity is not None:
        metadata.update(
            {
                "final_complexity_size": final_complexity.size,
                "final_complexity_score": final_complexity.score,
                "complexity_reconciled": True,
            }
        )
    if fallback_reason is not None:
        metadata.update(
            {
                "fallback_used": "rule_only",
                "fallback_stage": "complexity_judge",
                "fallback_reason_summary": fallback_reason,
                "fallback_reason_code": fallback_reason_code or "agent_execution_failed",
                "original_agent_provider": original_provider or "unknown",
                "original_agent_status": "failed",
            }
        )
    return metadata


def _annotate_traces(
    traces: list[AgentRunTrace],
    *,
    rule_complexity: object,
    agent_complexity: object | None,
    final_complexity: object,
    fallback_used: str | None = None,
) -> list[AgentRunTrace]:
    return [
        replace(
            trace,
            rule_score=rule_complexity,
            agent_score=agent_complexity,
            final_score=final_complexity,
            fallback_used=fallback_used,
        )
        for trace in traces
    ]


def _work_item_plan_metadata(
    *,
    provider: str,
    plan_source: str,
    complexity_source: str,
    rule_complexity: object,
    agent_complexity: object | None = None,
    final_complexity: object | None = None,
    existing: AgentPlanMetadata | None = None,
    fallback_stage: str | None = None,
    fallback_reason: str | None = None,
    fallback_reason_code: str | None = None,
    original_provider: str | None = None,
    planning_language: str | None = None,
) -> AgentPlanMetadata:
    metadata = dict(existing.metadata) if existing is not None else {}
    metadata.update(
        _complexity_metadata(
            source=complexity_source,
            rule_complexity=rule_complexity,
            agent_complexity=agent_complexity,
            final_complexity=final_complexity,
        )
    )
    metadata["plan_source"] = plan_source
    if planning_language is not None:
        metadata["planning_language"] = planning_language
    if fallback_reason is not None:
        metadata.update(
            {
                "fallback_used": "rule_only",
                "fallback_stage": fallback_stage or "plan_generator",
                "fallback_reason_summary": fallback_reason,
                "fallback_reason_code": fallback_reason_code or "agent_execution_failed",
                "original_agent_provider": original_provider or "unknown",
                "original_agent_status": "failed",
            }
        )
    return AgentPlanMetadata(
        provider=provider,
        model=existing.model if existing is not None else None,
        raw_output_reference=existing.raw_output_reference if existing is not None else None,
        metadata=metadata,
    )


def _work_item_rule_fallback(
    requirement: RequirementInput,
    context: PlanningContext,
    policy: PlanningPolicy,
    analysis: object,
    complexity: object,
    *,
    rule_complexity: object,
    agent_complexity: object | None,
    runtime: PlanningAgentRuntime | None,
    fallback_stage: str,
    reason: str,
    reason_code: str,
    language: str | None = None,
) -> AgentPlanningResult:
    predictions = build_rule_prediction_bundle(
        requirement,
        context,
        analysis,
        complexity,
        policy,
    )
    draft = generate_rule_plan(requirement, analysis, complexity, language=language)
    draft = apply_prediction_hints_to_plan(draft, predictions)
    draft = apply_human_gate_policy(draft, policy, language=language)
    draft = replace(
        draft,
        agent=_work_item_plan_metadata(
            provider="rule_only",
            plan_source="rule_only",
            complexity_source="rule_only" if fallback_stage == "complexity_judge" else "claude_cli",
            rule_complexity=rule_complexity,
            agent_complexity=agent_complexity,
            final_complexity=complexity,
            fallback_stage=fallback_stage,
            fallback_reason=reason,
            fallback_reason_code=reason_code,
            original_provider=runtime.__class__.__name__ if runtime is not None else "unknown",
            planning_language=language,
        ),
    )
    final_plan = normalize_plan(draft, policy, language=language)
    quality = validate_fallback_plan_quality(requirement, final_plan, agent_failure=True)
    agent_status = agent_generation_status_for_fallback_code(reason_code)
    outcome = _fallback_outcome(agent_status, quality)
    final_plan = _with_generation_metadata(final_plan, outcome, agent_status, quality)
    return AgentPlanningResult(
        final_plan=final_plan,
        used_agent=runtime is not None,
        fallback_reason=reason,
        fallback_reason_code=reason_code,
        traces=_annotate_traces(
            _drain_traces(runtime),
            rule_complexity=rule_complexity,
            agent_complexity=agent_complexity,
            final_complexity=complexity,
            fallback_used="rule_only",
        ),
        outcome=outcome,
        agent_generation_status=agent_status,
        semantic_quality=quality,
    )


def plan_work_item_with_runtime(
    input: RequirementInput,
    context: PlanningContext | None = None,
    policy: PlanningPolicy | None = None,
    runtime: PlanningAgentRuntime | None = None,
    progress_callback: PlanningProgressCallback | None = None,
    budget: PlanningExecutionBudget | None = None,
) -> AgentPlanningResult:
    resolved_policy = policy or default_planning_policy()
    resolved_context = context or PlanningContext()
    if budget is not None:
        budget.raise_if_stopped()

    normalized = normalize_requirement(input)
    language = resolve_planning_language(normalized.metadata, resolved_context.metadata)
    _emit_progress(progress_callback, "rule_analysis_started")
    analysis = analyze_requirement(normalized, resolved_context, language=language)
    rule_complexity = score_complexity(analysis, resolved_policy)
    _emit_progress(
        progress_callback,
        "rule_analysis_completed",
        rule_complexity_size=rule_complexity.size,
        rule_complexity_score=rule_complexity.score,
    )
    complexity = rule_complexity
    agent_complexity = None
    used_agent = runtime is not None

    if runtime is None:
        final_plan = plan_requirement_rule_only(normalized, resolved_context, resolved_policy)
        quality = validate_fallback_plan_quality(normalized, final_plan, agent_failure=False)
        outcome: PlanGenerationOutcome = "succeeded_rule_only" if quality.passed else "degraded_rule_only"
        final_plan = _with_generation_metadata(final_plan, outcome, "not_requested", quality)
        return AgentPlanningResult(
            final_plan=final_plan,
            used_agent=False,
            traces=[],
            outcome=outcome,
            agent_generation_status="not_requested",
            semantic_quality=quality,
        )

    try:
        _emit_progress(
            progress_callback, "complexity_started", **_budget_progress(budget)
        )
        if budget is not None:
            budget.raise_if_stopped()
        agent_complexity = runtime.assess_complexity(
            AssessComplexityInput(
                normalized,
                resolved_context,
                resolved_policy,
                analysis,
                rule_complexity,
                budget,
            )
        )
        if budget is not None:
            budget.raise_if_stopped()
        complexity = reconcile_complexity(rule_complexity, agent_complexity, resolved_policy)
        _emit_progress(
            progress_callback,
            "complexity_completed",
            agent_complexity_size=agent_complexity.size,
            agent_complexity_score=agent_complexity.score,
            final_complexity_size=complexity.size,
            final_complexity_score=complexity.score,
        )
    except PlanningAgentCancelledError:
        raise
    except PlanningAgentDeadlineExceededError as exc:
        reason_code = fallback_code_for_exception(exc)
        _emit_progress(
            progress_callback,
            "complexity_failed",
            error=str(exc),
            fallback_reason_code=reason_code,
            language=language,
        )
        return _work_item_rule_fallback(
            normalized,
            resolved_context,
            resolved_policy,
            analysis,
            rule_complexity,
            rule_complexity=rule_complexity,
            agent_complexity=None,
            runtime=runtime,
            fallback_stage="complexity_judge",
            reason=str(exc),
            reason_code=reason_code,
            language=language,
        )
    except (PlanningAgentError, ValueError, TypeError, KeyError) as exc:
        reason_code = fallback_code_for_exception(exc)
        _emit_progress(
            progress_callback,
            "complexity_failed",
            error=str(exc),
            fallback_reason_code=reason_code,
            language=language,
        )
        return _work_item_rule_fallback(
            normalized,
            resolved_context,
            resolved_policy,
            analysis,
            rule_complexity,
            rule_complexity=rule_complexity,
            agent_complexity=None,
            runtime=runtime,
            fallback_stage="complexity_judge",
            reason=str(exc),
            reason_code=reason_code,
            language=language,
        )

    rule_predictions = build_rule_prediction_bundle(
        normalized,
        resolved_context,
        analysis,
        complexity,
        resolved_policy,
    )
    try:
        _emit_progress(
            progress_callback, "plan_generation_started", **_budget_progress(budget)
        )
        if budget is not None:
            budget.raise_if_stopped()
        draft = runtime.propose_plan(
            ProposePlanInput(
                normalized,
                resolved_context,
                resolved_policy,
                analysis,
                complexity,
                rule_predictions,
                budget,
            )
        )
        if budget is not None:
            budget.raise_if_stopped()
        _emit_progress(progress_callback, "plan_generation_completed")
        existing_agent = draft.agent
        merged_predictions = merge_prediction_bundles(rule_predictions, draft.prediction_hints, resolved_policy)
        draft = replace(
            draft,
            complexity=complexity,
            agent=_work_item_plan_metadata(
                provider=existing_agent.provider if existing_agent is not None else runtime.__class__.__name__,
                plan_source="claude_cli",
                complexity_source="claude_cli",
                rule_complexity=rule_complexity,
                agent_complexity=agent_complexity,
                final_complexity=complexity,
                existing=existing_agent,
                planning_language=language,
            ),
        )
        draft = apply_prediction_hints_to_plan(draft, merged_predictions)
        draft = apply_human_gate_policy(draft, resolved_policy, language=language)
        if budget is not None:
            budget.raise_if_stopped()
        final_plan = normalize_plan(draft, resolved_policy, language=language)
        if budget is not None:
            budget.raise_if_stopped()
    except PlanningAgentCancelledError:
        raise
    except PlanningAgentDeadlineExceededError as exc:
        reason_code = fallback_code_for_exception(exc)
        _emit_progress(
            progress_callback,
            "plan_generation_failed",
            error=str(exc),
            fallback_reason_code=reason_code,
            language=language,
        )
        return _work_item_rule_fallback(
            normalized,
            resolved_context,
            resolved_policy,
            analysis,
            complexity,
            rule_complexity=rule_complexity,
            agent_complexity=agent_complexity,
            runtime=runtime,
            fallback_stage="plan_generator",
            reason=str(exc),
            reason_code=reason_code,
            language=language,
        )
    except (PlanningAgentError, PlanValidationError, ValueError, TypeError, KeyError) as exc:
        reason_code = fallback_code_for_exception(exc)
        _emit_progress(
            progress_callback,
            "plan_generation_failed",
            error=str(exc),
            fallback_reason_code=reason_code,
            language=language,
        )
        return _work_item_rule_fallback(
            normalized,
            resolved_context,
            resolved_policy,
            analysis,
            complexity,
            rule_complexity=rule_complexity,
            agent_complexity=agent_complexity,
            runtime=runtime,
            fallback_stage="plan_generator",
            reason=str(exc),
            reason_code=reason_code,
            language=language,
        )

    if budget is not None:
        budget.raise_if_stopped()
    final_plan = _with_generation_metadata(
        final_plan,
        "succeeded_agent",
        "succeeded",
        SemanticQualityResult(status="passed"),
    )
    return AgentPlanningResult(
        final_plan=final_plan,
        used_agent=used_agent,
        traces=_annotate_traces(
            _drain_traces(runtime),
            rule_complexity=rule_complexity,
            agent_complexity=agent_complexity,
            final_complexity=complexity,
        ),
        outcome="succeeded_agent",
        agent_generation_status="succeeded",
        semantic_quality=SemanticQualityResult(status="passed"),
    )



def plan_requirement_with_runtime_complexity(
    input: RequirementInput,
    context: PlanningContext | None = None,
    policy: PlanningPolicy | None = None,
    runtime: PlanningAgentRuntime | None = None,
) -> AgentPlanningResult:
    resolved_policy = policy or default_planning_policy()
    resolved_context = context or PlanningContext()

    normalized = normalize_requirement(input)
    language = resolve_planning_language(normalized.metadata, resolved_context.metadata)
    analysis = analyze_requirement(normalized, resolved_context, language=language)
    rule_complexity = score_complexity(analysis, resolved_policy)
    complexity = rule_complexity
    agent_complexity = None
    fallback_reason = None
    fallback_reason_code = None
    used_agent = runtime is not None

    if runtime is not None:
        try:
            agent_complexity = runtime.assess_complexity(
                AssessComplexityInput(normalized, resolved_context, resolved_policy, analysis, rule_complexity)
            )
            complexity = reconcile_complexity(rule_complexity, agent_complexity, resolved_policy)
        except (PlanningAgentError, ValueError, TypeError, KeyError) as exc:
            fallback_reason = str(exc)
            fallback_reason_code = fallback_code_for_exception(exc)
            complexity = rule_complexity

    predictions = build_rule_prediction_bundle(
        normalized,
        resolved_context,
        analysis,
        complexity,
        resolved_policy,
    )
    draft = generate_rule_plan(normalized, analysis, complexity, language=language)
    draft = apply_prediction_hints_to_plan(draft, predictions)
    draft = apply_human_gate_policy(draft, resolved_policy, language=language)

    if runtime is not None and fallback_reason is None:
        draft = replace(
            draft,
            agent=AgentPlanMetadata(
                provider=runtime.__class__.__name__,
                metadata=_complexity_metadata(
                    source="claude_cli",
                    rule_complexity=rule_complexity,
                    agent_complexity=agent_complexity,
                    final_complexity=complexity,
                ) | {"planning_language": language},
            ),
        )
    elif fallback_reason is not None:
        draft = replace(
            draft,
            agent=AgentPlanMetadata(
                provider="rule_only",
                metadata=_complexity_metadata(
                    source="rule_only",
                    rule_complexity=rule_complexity,
                    final_complexity=complexity,
                    fallback_reason=fallback_reason,
                    fallback_reason_code=fallback_reason_code,
                    original_provider=runtime.__class__.__name__ if runtime is not None else "unknown",
                ) | {"planning_language": language},
            ),
        )

    final_plan = normalize_plan(draft, resolved_policy, language=language)
    if fallback_reason is not None:
        quality = validate_fallback_plan_quality(normalized, final_plan, agent_failure=True)
        agent_status = agent_generation_status_for_fallback_code(
            fallback_reason_code or "agent_execution_failed"
        )
        outcome = _fallback_outcome(agent_status, quality)
    elif runtime is None:
        quality = validate_fallback_plan_quality(normalized, final_plan, agent_failure=False)
        agent_status = "not_requested"
        outcome = "succeeded_rule_only" if quality.passed else "degraded_rule_only"
    else:
        quality = SemanticQualityResult(status="passed")
        agent_status = "succeeded"
        outcome = "succeeded_agent"
    final_plan = _with_generation_metadata(final_plan, outcome, agent_status, quality)
    traces = _annotate_traces(
        _drain_traces(runtime),
        rule_complexity=rule_complexity,
        agent_complexity=agent_complexity,
        final_complexity=complexity,
        fallback_used="rule_only" if fallback_reason is not None else None,
    )
    return AgentPlanningResult(
        final_plan=final_plan,
        used_agent=used_agent,
        fallback_reason=fallback_reason,
        fallback_reason_code=fallback_reason_code,
        traces=traces,
        outcome=outcome,
        agent_generation_status=agent_status,
        semantic_quality=quality,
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
    language = resolve_planning_language(normalized.metadata, resolved_context.metadata)
    rule_analysis = analyze_requirement(normalized, resolved_context, language=language)
    rule_complexity = score_complexity(rule_analysis, resolved_policy)
    route = route_for_size(rule_complexity.size, routing_policy)

    if runtime is None or not route.use_agent:
        final_plan = plan_requirement_rule_only(normalized, resolved_context, resolved_policy)
        quality = validate_fallback_plan_quality(normalized, final_plan, agent_failure=False)
        outcome: PlanGenerationOutcome = (
            "succeeded_rule_only" if quality.passed else "degraded_rule_only"
        )
        final_plan = _with_generation_metadata(final_plan, outcome, "not_requested", quality)
        return AgentPlanningResult(
            final_plan=final_plan,
            used_agent=False,
            traces=[],
            outcome=outcome,
            agent_generation_status="not_requested",
            semantic_quality=quality,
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
        draft = apply_human_gate_policy(draft, resolved_policy, language=language)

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
                    language=language,
                )

        final_plan = normalize_plan(draft, resolved_policy, language=language)
        quality = SemanticQualityResult(status="passed")
        final_plan = _with_generation_metadata(
            final_plan, "succeeded_agent", "succeeded", quality
        )
        return AgentPlanningResult(
            final_plan=final_plan,
            used_agent=True,
            review=review,
            traces=_drain_traces(runtime),
            outcome="succeeded_agent",
            agent_generation_status="succeeded",
            semantic_quality=quality,
        )
    except (PlanningAgentError, PlanValidationError, ValueError, TypeError, KeyError) as exc:
        return _fallback(
            normalized,
            resolved_context,
            resolved_policy,
            str(exc),
            reason_code=fallback_code_for_exception(exc),
            runtime=runtime,
            language=language,
        )

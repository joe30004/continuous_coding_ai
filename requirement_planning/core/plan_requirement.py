from .complexity_scorer import score_complexity
from .localization import resolve_planning_language
from .plan_normalizer import normalize_plan
from .plan_validator import PlanValidationError
from .planning_policy import default_planning_policy
from .predictions import apply_prediction_hints_to_plan, build_rule_prediction_bundle
from .requirement_normalizer import normalize_requirement
from .rule_analyzer import analyze_requirement
from .rule_plan_generator import generate_rule_plan
from .types import (
    FinalPlan,
    PlanningContext,
    PlanningPolicy,
    RequirementInput,
    ValidationIssue,
    ValidationResult,
)


def plan_requirement_rule_only(
    input: RequirementInput,
    context: PlanningContext | None = None,
    policy: PlanningPolicy | None = None,
) -> FinalPlan:
    resolved_policy = policy or default_planning_policy()
    normalized = normalize_requirement(input)
    resolved_context = context or PlanningContext()
    language = resolve_planning_language(normalized.metadata, resolved_context.metadata)
    analysis = analyze_requirement(normalized, resolved_context, language=language)
    complexity = score_complexity(analysis, resolved_policy)
    predictions = build_rule_prediction_bundle(normalized, resolved_context, analysis, complexity, resolved_policy)
    draft = generate_rule_plan(normalized, analysis, complexity, language=language)
    draft = apply_prediction_hints_to_plan(draft, predictions)
    return normalize_plan(draft, resolved_policy, language=language)


def try_plan_requirement_rule_only(
    input: RequirementInput,
    context: PlanningContext | None = None,
    policy: PlanningPolicy | None = None,
) -> tuple[FinalPlan | None, ValidationResult]:
    try:
        final_plan = plan_requirement_rule_only(input, context, policy)
    except PlanValidationError as exc:
        return None, ValidationResult(
            ok=False,
            errors=[ValidationIssue(code="plan_validation_failed", message=str(exc))],
        )
    validation = final_plan.validation or ValidationResult(ok=True)
    return final_plan, validation

from requirement_planning.core import (
    apply_prediction_hints_to_plan,
    generate_rule_plan,
    resolve_planning_language,
    validate_plan,
)

from .runtime import (
    AnalyzeRequirementInput,
    AssessComplexityInput,
    ProposePlanInput,
    ReviewPlanInput,
    ReviewPlanOutput,
)


class RuleOnlyAgentRuntime:
    def analyze_requirement(self, input: AnalyzeRequirementInput):
        return input.rule_analysis

    def assess_complexity(self, input: AssessComplexityInput):
        return input.rule_complexity

    def propose_plan(self, input: ProposePlanInput):
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)
        return apply_prediction_hints_to_plan(
            generate_rule_plan(input.requirement, input.analysis, input.complexity, language=language),
            input.rule_predictions,
        )

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput:
        validation = validate_plan(input.plan, input.policy)
        return ReviewPlanOutput(
            approved=validation.ok,
            issues=[issue.message for issue in validation.errors],
            suggestions=[warning.message for warning in validation.warnings],
        )

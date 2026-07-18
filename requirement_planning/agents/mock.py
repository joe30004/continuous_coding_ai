from dataclasses import dataclass, field

from requirement_planning.core import ComplexityAssessment, PlanDraft, RequirementAnalysis

from .runtime import (
    AnalyzeRequirementInput,
    AssessComplexityInput,
    PlanningAgentError,
    ProposePlanInput,
    ReviewPlanInput,
    ReviewPlanOutput,
)


@dataclass
class MockAgentRuntime:
    analysis: RequirementAnalysis | None = None
    complexity: ComplexityAssessment | None = None
    plan: PlanDraft | None = None
    review: ReviewPlanOutput | None = None
    fail_on: set[str] = field(default_factory=set)
    calls: list[str] = field(default_factory=list)

    def _record(self, role: str) -> None:
        self.calls.append(role)
        if role in self.fail_on:
            raise PlanningAgentError(f"Mock failure for {role}")

    def analyze_requirement(self, input: AnalyzeRequirementInput) -> RequirementAnalysis:
        self._record("requirement_analyzer")
        return self.analysis or input.rule_analysis

    def assess_complexity(self, input: AssessComplexityInput) -> ComplexityAssessment:
        self._record("complexity_judge")
        return self.complexity or input.rule_complexity

    def propose_plan(self, input: ProposePlanInput) -> PlanDraft:
        self._record("plan_generator")
        if self.plan is None:
            from requirement_planning.core import apply_prediction_hints_to_plan, generate_rule_plan

            return apply_prediction_hints_to_plan(
                generate_rule_plan(input.requirement, input.analysis, input.complexity),
                input.rule_predictions,
            )
        return self.plan

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput:
        self._record("plan_reviewer")
        return self.review or ReviewPlanOutput(approved=True, issues=[], suggestions=[])

from dataclasses import dataclass
from typing import Protocol

from requirement_planning.core import (
    ComplexityAssessment,
    PlanDraft,
    PlanningContext,
    PlanningPolicy,
    RequirementAnalysis,
    RequirementInput,
)


@dataclass(frozen=True)
class AnalyzeRequirementInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    rule_analysis: RequirementAnalysis


@dataclass(frozen=True)
class AssessComplexityInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    analysis: RequirementAnalysis
    rule_complexity: ComplexityAssessment


@dataclass(frozen=True)
class ProposePlanInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    analysis: RequirementAnalysis
    complexity: ComplexityAssessment


@dataclass(frozen=True)
class ReviewPlanInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    analysis: RequirementAnalysis
    complexity: ComplexityAssessment
    plan: PlanDraft


@dataclass(frozen=True)
class ReviewPlanOutput:
    approved: bool
    issues: list[str]
    suggestions: list[str]
    confidence: float = 1.0


class PlanningAgentError(Exception):
    """Base error raised by adapter-neutral planning agent runtimes."""


class PlanningAgentUnavailableError(PlanningAgentError):
    """Raised when an agent runtime cannot be started or found."""


class PlanningAgentTimeoutError(PlanningAgentError):
    """Raised when an agent runtime exceeds its timeout."""


class PlanningAgentInvalidOutputError(PlanningAgentError):
    """Raised when an agent runtime returns unparsable or invalid output."""


class PlanningAgentRuntime(Protocol):
    def analyze_requirement(self, input: AnalyzeRequirementInput) -> RequirementAnalysis: ...

    def assess_complexity(self, input: AssessComplexityInput) -> ComplexityAssessment: ...

    def propose_plan(self, input: ProposePlanInput) -> PlanDraft: ...

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput: ...

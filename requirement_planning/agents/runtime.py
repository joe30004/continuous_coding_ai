from dataclasses import dataclass
from typing import Protocol

from requirement_planning.core import (
    AutomationPredictionBundle,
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
    rule_predictions: AutomationPredictionBundle | None = None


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


class PlanningAgentParseError(PlanningAgentInvalidOutputError):
    """Raised when an agent runtime output cannot be parsed as JSON."""


class PlanningAgentSchemaValidationError(PlanningAgentInvalidOutputError):
    """Raised when an agent runtime output fails schema validation."""


@dataclass(frozen=True)
class AgentRunTrace:
    run_id: str
    agent_provider: str
    agent_role: str
    prompt_template_version: str | None
    input_hash: str
    context_hash: str | None
    output_hash: str | None
    command: str | None
    working_directory: str | None
    permission_mode: str | None
    started_at: str
    finished_at: str
    duration_ms: int
    exit_code: int | None
    parse_status: str
    schema_validation_status: str
    rule_score: ComplexityAssessment | None = None
    agent_score: ComplexityAssessment | None = None
    final_score: ComplexityAssessment | None = None
    fallback_used: str | None = None
    error_summary: str | None = None
    input_summary: str | None = None
    context_summary: str | None = None
    output_summary: str | None = None


class TraceablePlanningAgentRuntime(Protocol):
    def drain_traces(self) -> list[AgentRunTrace]: ...


class PlanningAgentRuntime(Protocol):
    def analyze_requirement(self, input: AnalyzeRequirementInput) -> RequirementAnalysis: ...

    def assess_complexity(self, input: AssessComplexityInput) -> ComplexityAssessment: ...

    def propose_plan(self, input: ProposePlanInput) -> PlanDraft: ...

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput: ...

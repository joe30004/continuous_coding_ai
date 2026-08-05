import math
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from requirement_planning.core import (
    AutomationPredictionBundle,
    ComplexityAssessment,
    PlanDraft,
    PlanningContext,
    PlanningPolicy,
    RequirementAnalysis,
    RequirementInput,
)


class PlanningExecutionBudget:
    """One monotonic, thread-safe budget shared by a planning job."""

    def __init__(self, total_timeout_seconds: float):
        if not math.isfinite(total_timeout_seconds) or total_timeout_seconds <= 0:
            raise ValueError("total_timeout_seconds must be greater than zero")
        self.total_timeout_seconds = float(total_timeout_seconds)
        self.started_monotonic = time.monotonic()
        self.deadline_monotonic = self.started_monotonic + self.total_timeout_seconds
        self.started_at = datetime.now(UTC)
        self.deadline_at = self.started_at + timedelta(seconds=self.total_timeout_seconds)
        self._cancelled = threading.Event()
        self._reason: str | None = None
        self._lock = threading.Lock()

    @property
    def deadline_at_iso(self) -> str:
        return self.deadline_at.isoformat()

    @property
    def cancellation_reason(self) -> str | None:
        with self._lock:
            return self._reason

    def elapsed_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.started_monotonic)

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline_monotonic - time.monotonic())

    def timeout_for(self, requested_seconds: float) -> float:
        self.raise_if_stopped()
        return min(float(requested_seconds), self.remaining_seconds())

    def cancel(self, reason: str | None = None) -> bool:
        with self._lock:
            if self._cancelled.is_set():
                return False
            self._reason = reason or "planning job cancelled"
            self._cancelled.set()
            return True

    def raise_if_stopped(self) -> None:
        if self._cancelled.is_set():
            raise PlanningAgentCancelledError(
                self.cancellation_reason or "planning job cancelled"
            )
        if self.remaining_seconds() <= 0:
            raise PlanningAgentDeadlineExceededError(
                "planning job exceeded its total execution deadline"
            )


@dataclass(frozen=True)
class AnalyzeRequirementInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    rule_analysis: RequirementAnalysis
    budget: PlanningExecutionBudget | None = None


@dataclass(frozen=True)
class AssessComplexityInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    analysis: RequirementAnalysis
    rule_complexity: ComplexityAssessment
    budget: PlanningExecutionBudget | None = None


@dataclass(frozen=True)
class ProposePlanInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    analysis: RequirementAnalysis
    complexity: ComplexityAssessment
    rule_predictions: AutomationPredictionBundle | None = None
    budget: PlanningExecutionBudget | None = None


@dataclass(frozen=True)
class ReviewPlanInput:
    requirement: RequirementInput
    context: PlanningContext
    policy: PlanningPolicy
    analysis: RequirementAnalysis
    complexity: ComplexityAssessment
    plan: PlanDraft
    budget: PlanningExecutionBudget | None = None


@dataclass(frozen=True)
class ReviewPlanOutput:
    approved: bool
    issues: list[str]
    suggestions: list[str]
    confidence: float = 1.0


class PlanningAgentError(Exception):
    """Base error raised by adapter-neutral planning agent runtimes."""

    def __init__(self, *args: object):
        super().__init__(*args)
        self.attempt_evidence: tuple[AgentRunAttemptEvidence, ...] = ()

    def attach_attempt_evidence(
        self,
        attempts: tuple["AgentRunAttemptEvidence", ...] | list["AgentRunAttemptEvidence"],
    ) -> "PlanningAgentError":
        self.attempt_evidence = tuple(attempts)
        return self


class PlanningAgentUnavailableError(PlanningAgentError):
    """Raised when an agent runtime cannot be started or found."""


class PlanningAgentTimeoutError(PlanningAgentError):
    """Raised when an agent runtime exceeds its timeout."""


class PlanningAgentDeadlineExceededError(PlanningAgentTimeoutError):
    """Raised when the shared planning job budget is exhausted."""


class PlanningAgentCancelledError(PlanningAgentError):
    """Raised when planning is cooperatively cancelled."""


class PlanningAgentExecutionTimeoutError(PlanningAgentTimeoutError):
    """Raised when execution times out and bounded cleanup completes."""


class PlanningAgentTerminationTimeoutError(PlanningAgentTimeoutError):
    """Raised when process-tree or pipe cleanup exceeds its grace periods."""


class PlanningAgentInvalidOutputError(PlanningAgentError):
    """Raised when an agent runtime returns unparsable or invalid output."""


class PlanningAgentParseError(PlanningAgentInvalidOutputError):
    """Raised when an agent runtime output cannot be parsed as JSON."""


class PlanningAgentSchemaValidationError(PlanningAgentInvalidOutputError):
    """Raised when an agent runtime output fails schema validation."""


@dataclass(frozen=True)
class AgentLifecycleEvent:
    sequence: int
    name: str
    observed_at: str
    elapsed_ms: int
    observation: str = "observed"
    details: dict[str, Any] | None = None


@dataclass(frozen=True)
class AgentRunAttemptEvidence:
    schema_version: int
    attempt_id: str
    role_attempt_number: int
    candidate_attempt_number: int
    physical_attempt_number: int
    requested_executable: str | None
    resolved_executable: str | None
    argv: tuple[str, ...]
    pid: int | None
    process_group_id: str | None
    job_id: str | None
    configured_timeout_seconds: float
    attempt_deadline_at: str | None
    whole_job_remaining_budget_seconds: float | None
    process_start_requested_at: str
    process_started_at: str | None
    first_stdout_at: str | None
    first_stderr_at: str | None
    timeout_fired_at: str | None
    terminate_started_at: str | None
    terminate_finished_at: str | None
    force_kill_started_at: str | None
    force_kill_finished_at: str | None
    pipe_drain_started_at: str | None
    pipe_drain_finished_at: str | None
    finished_at: str
    duration_ms: int
    exit_code: int | None
    outcome: str
    timeout_phase: str | None
    termination_status: str
    stdout_bytes: int
    stderr_bytes: int
    stdout_summary: str | None
    stderr_summary: str | None
    lifecycle_events: tuple[AgentLifecycleEvent, ...]
    observation_limitations: tuple[str, ...]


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
    attempt_evidence: AgentRunAttemptEvidence | None = None


class TraceablePlanningAgentRuntime(Protocol):
    def drain_traces(self) -> list[AgentRunTrace]: ...


class PlanningAgentRuntime(Protocol):
    def analyze_requirement(self, input: AnalyzeRequirementInput) -> RequirementAnalysis: ...

    def assess_complexity(self, input: AssessComplexityInput) -> ComplexityAssessment: ...

    def propose_plan(self, input: ProposePlanInput) -> PlanDraft: ...

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput: ...

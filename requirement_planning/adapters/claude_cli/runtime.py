import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, TypeVar

from requirement_planning.agents import (
    AgentRunTrace,
    AnalyzeRequirementInput,
    AssessComplexityInput,
    PlanningAgentInvalidOutputError,
    PlanningAgentParseError,
    PlanningAgentRuntime,
    PlanningAgentSchemaValidationError,
    ProposePlanInput,
    ReviewPlanInput,
    ReviewPlanOutput,
)
from requirement_planning.agents.conversion import (
    complexity_assessment_from_payload,
    plan_draft_from_payload,
    requirement_analysis_from_payload,
    review_plan_output_from_payload,
    to_json_safe,
)
from requirement_planning.agents.prompts import (
    build_analyze_requirement_prompt,
    build_assess_complexity_prompt,
    build_propose_plan_prompt,
    build_repair_prompt,
    build_review_plan_prompt,
)
from requirement_planning.agents.schemas import (
    COMPLEXITY_ASSESSMENT_SCHEMA,
    PLAN_DRAFT_SCHEMA,
    PLAN_REVIEW_SCHEMA,
    REQUIREMENT_ANALYSIS_SCHEMA,
)
from requirement_planning.agents.sensitive import (
    canonical_json,
    redacted_summary,
    sha256_json,
    sha256_text,
)
from requirement_planning.core import (
    AgentPlanMetadata,
    ComplexityAssessment,
    PlanDraft,
    RequirementAnalysis,
    resolve_planning_language,
)

from .config import ClaudeCliAgentConfig
from .output_parser import parse_claude_cli_output
from .run_directory import COMPLEXITY_MODEL_TEXT, PLANNING_POLICY_TEXT, create_run_directory
from .runner import run_claude_cli

T = TypeVar("T")
PROMPT_TEMPLATE_VERSION = "phase05.v2"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _permission_mode(command: tuple[str, ...]) -> str | None:
    for index, value in enumerate(command):
        if value == "--permission-mode" and index + 1 < len(command):
            return command[index + 1]
    return None


def _status_for_exception(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, PlanningAgentParseError):
        return "failed", "failed"
    if isinstance(exc, PlanningAgentSchemaValidationError):
        return "success", "failed"
    if isinstance(exc, PlanningAgentInvalidOutputError):
        return "failed", "failed"
    return "success", "failed"


class ClaudeCliAgentRuntime(PlanningAgentRuntime):
    def __init__(self, config: ClaudeCliAgentConfig | None = None):
        self.config = config or ClaudeCliAgentConfig()
        self._traces: list[AgentRunTrace] = []

    def drain_traces(self) -> list[AgentRunTrace]:
        traces = list(self._traces)
        self._traces.clear()
        return traces

    def analyze_requirement(self, input: AnalyzeRequirementInput) -> RequirementAnalysis:
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)
        return self._invoke_role(
            role="requirement_analyzer",
            prompt=build_analyze_requirement_prompt(language),
            schema=REQUIREMENT_ANALYSIS_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "rule_analysis": input.rule_analysis,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=requirement_analysis_from_payload,
        )

    def assess_complexity(self, input: AssessComplexityInput) -> ComplexityAssessment:
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)
        return self._invoke_role(
            role="complexity_judge",
            prompt=build_assess_complexity_prompt(language),
            schema=COMPLEXITY_ASSESSMENT_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "rule_complexity": input.rule_complexity,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=complexity_assessment_from_payload,
        )

    def propose_plan(self, input: ProposePlanInput) -> PlanDraft:
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)

        def convert(payload: dict[str, Any]) -> PlanDraft:
            plan = plan_draft_from_payload(
                payload,
                input.complexity,
                AgentPlanMetadata(provider="claude_cli", raw_output_reference=None),
            )
            return replace(plan, complexity=input.complexity)

        return self._invoke_role(
            role="plan_generator",
            prompt=build_propose_plan_prompt(language),
            schema=PLAN_DRAFT_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "complexity": input.complexity,
                "rulePredictions": input.rule_predictions,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=convert,
        )

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput:
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)
        return self._invoke_role(
            role="plan_reviewer",
            prompt=build_review_plan_prompt(language),
            schema=PLAN_REVIEW_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "complexity": input.complexity,
                "plan": input.plan,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=review_plan_output_from_payload,
        )

    def _append_trace(
        self,
        *,
        run_id: str,
        role: str,
        input_payload: dict[str, Any],
        context_payload: dict[str, Any],
        output_text: str | None,
        started_at: str,
        finished_at: str,
        duration_ms: int,
        exit_code: int | None,
        parse_status: str,
        schema_validation_status: str,
        working_directory: str | None,
        error: Exception | None = None,
    ) -> None:
        self._traces.append(
            AgentRunTrace(
                run_id=run_id,
                agent_provider="claude_cli",
                agent_role=role,
                prompt_template_version=PROMPT_TEMPLATE_VERSION,
                input_hash=sha256_json(input_payload),
                context_hash=sha256_json(context_payload),
                output_hash=sha256_text(output_text) if output_text is not None else None,
                command=" ".join(self.config.command),
                working_directory=working_directory,
                permission_mode=_permission_mode(self.config.command),
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=duration_ms,
                exit_code=exit_code,
                parse_status=parse_status,
                schema_validation_status=schema_validation_status,
                error_summary=redacted_summary(str(error)) if error is not None else None,
                input_summary=redacted_summary(canonical_json(input_payload)),
                context_summary=redacted_summary(canonical_json(context_payload)),
                output_summary=redacted_summary(output_text) if output_text is not None else None,
            )
        )

    def _invoke_role(
        self,
        *,
        role: str,
        prompt: str,
        schema: dict[str, Any],
        input_payload: dict[str, Any],
        context_payload: dict[str, Any],
        converter: Callable[[dict[str, Any]], T],
    ) -> T:
        run_directory = create_run_directory(self.config.run_root)
        run_directory.write_json("input.json", to_json_safe(input_payload))
        run_directory.write_json("context.json", to_json_safe(context_payload))
        run_directory.write_text("planning-policy.md", PLANNING_POLICY_TEXT)
        run_directory.write_text("complexity-model.md", COMPLEXITY_MODEL_TEXT)
        run_directory.write_json("output-schema.json", schema)
        run_directory.write_text("prompt.md", prompt)
        run_directory.append_trace(f"run_id={run_directory.run_id} role={role} cwd={run_directory.path}")
        run_directory.append_trace("command=" + " ".join(self.config.command))

        current_prompt = prompt
        attempts = 0
        while True:
            attempts += 1
            run_directory.append_trace(f"attempt={attempts} status=started")
            started_at = _utc_now()
            started_monotonic = time.monotonic()
            try:
                result = run_claude_cli(
                    self.config.command,
                    current_prompt,
                    run_directory.path,
                    self.config.timeout_seconds,
                )
            except Exception as exc:
                finished_at = _utc_now()
                self._append_trace(
                    run_id=run_directory.run_id,
                    role=role,
                    input_payload=input_payload,
                    context_payload=context_payload,
                    output_text=None,
                    started_at=started_at,
                    finished_at=finished_at,
                    duration_ms=int((time.monotonic() - started_monotonic) * 1000),
                    exit_code=None,
                    parse_status="failed",
                    schema_validation_status="failed",
                    working_directory=str(run_directory.path),
                    error=exc,
                )
                raise
            run_directory.write_text("result.json", result.stdout)
            run_directory.append_trace(
                f"attempt={attempts} exit_code={result.returncode} stdout_bytes={len(result.stdout.encode('utf-8'))} stderr_bytes={len(result.stderr.encode('utf-8'))}"
            )
            try:
                parsed = parse_claude_cli_output(result.stdout, schema)
                converted = converter(parsed)
                run_directory.append_trace(f"attempt={attempts} status=success")
                self._append_trace(
                    run_id=run_directory.run_id,
                    role=role,
                    input_payload=input_payload,
                    context_payload=context_payload,
                    output_text=result.stdout,
                    started_at=result.started_at,
                    finished_at=result.finished_at,
                    duration_ms=result.duration_ms,
                    exit_code=result.returncode,
                    parse_status="success",
                    schema_validation_status="success",
                    working_directory=str(run_directory.path),
                )
                return converted
            except (PlanningAgentInvalidOutputError, ValueError, TypeError, KeyError) as exc:
                run_directory.append_trace(f"attempt={attempts} status=invalid_output error={exc}")
                if attempts > self.config.max_retries:
                    parse_status, schema_status = _status_for_exception(exc)
                    self._append_trace(
                        run_id=run_directory.run_id,
                        role=role,
                        input_payload=input_payload,
                        context_payload=context_payload,
                        output_text=result.stdout,
                        started_at=result.started_at,
                        finished_at=result.finished_at,
                        duration_ms=result.duration_ms,
                        exit_code=result.returncode,
                        parse_status=parse_status,
                        schema_validation_status=schema_status,
                        working_directory=str(run_directory.path),
                        error=exc,
                    )
                    raise PlanningAgentInvalidOutputError(str(exc)) from exc
                current_prompt = build_repair_prompt(prompt, exc, schema)
                run_directory.write_text("prompt.md", current_prompt)

import os
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Any, TypeVar

from requirement_planning.agents import (
    AgentLifecycleEvent,
    AgentRunAttemptEvidence,
    AgentRunTrace,
    AnalyzeRequirementInput,
    AssessComplexityInput,
    PlanningAgentError,
    PlanningAgentInvalidOutputError,
    PlanningAgentParseError,
    PlanningAgentRuntime,
    PlanningAgentSchemaValidationError,
    PlanningExecutionBudget,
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

from .config import ClaudeCliAgentConfig, ClaudeCliTimeoutPolicy
from .output_parser import parse_claude_cli_output
from .run_directory import COMPLEXITY_MODEL_TEXT, PLANNING_POLICY_TEXT, create_run_directory
from .runner import run_claude_cli
from .workspace import PlanningWorkspace, create_planning_workspace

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


def _stage_artifact(source: Path, destination: Path) -> None:
    """Atomically stage one regular file without following destination symlinks."""
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
            temporary_path = temporary.name
            temporary.write(source.read_bytes())
        os.replace(temporary_path, destination)
        temporary_path = None
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass


class ClaudeCliAgentRuntime(PlanningAgentRuntime):
    def __init__(self, config: ClaudeCliAgentConfig | None = None):
        self.config = config or ClaudeCliAgentConfig()
        self._traces: list[AgentRunTrace] = []
        self._planning_workspace: PlanningWorkspace | None = None
        self._planning_workspace_lock = RLock()

    @contextmanager
    def planning_attempt(self) -> Iterator[None]:
        """Share one disposable detached Git worktree across one plan attempt."""
        if self.config.working_directory_mode == "temporary":
            yield
            return
        with self._planning_workspace_lock:
            if self._planning_workspace is not None:
                raise RuntimeError("Claude CLI planning runtime is already in use")
            workspace = create_planning_workspace(
                source_root=self.config.project_root,
                mode=self.config.working_directory_mode,
                workspace_root=self.config.workspace_root or self.config.run_root,
            )
            self._planning_workspace = workspace
        try:
            yield
        finally:
            workspace.cleanup()
            with self._planning_workspace_lock:
                self._planning_workspace = None

    def drain_traces(self) -> list[AgentRunTrace]:
        traces = list(self._traces)
        self._traces.clear()
        return traces

    def analyze_requirement(self, input: AnalyzeRequirementInput) -> RequirementAnalysis:
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)
        return self._invoke_role(
            role="requirement_analyzer",
            prompt=build_analyze_requirement_prompt(
                language,
                project_aware=self.config.working_directory_mode != "temporary",
            ),
            schema=REQUIREMENT_ANALYSIS_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "rule_analysis": input.rule_analysis,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=requirement_analysis_from_payload,
            budget=input.budget,
        )

    def assess_complexity(self, input: AssessComplexityInput) -> ComplexityAssessment:
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)
        return self._invoke_role(
            role="complexity_judge",
            prompt=build_assess_complexity_prompt(
                language,
                project_aware=self.config.working_directory_mode != "temporary",
            ),
            schema=COMPLEXITY_ASSESSMENT_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "rule_complexity": input.rule_complexity,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=complexity_assessment_from_payload,
            budget=input.budget,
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
            prompt=build_propose_plan_prompt(
                language,
                project_aware=self.config.working_directory_mode != "temporary",
            ),
            schema=PLAN_DRAFT_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "complexity": input.complexity,
                "rulePredictions": input.rule_predictions,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=convert,
            budget=input.budget,
        )

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput:
        language = resolve_planning_language(input.requirement.metadata, input.context.metadata)
        return self._invoke_role(
            role="plan_reviewer",
            prompt=build_review_plan_prompt(
                language,
                project_aware=self.config.working_directory_mode != "temporary",
            ),
            schema=PLAN_REVIEW_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "complexity": input.complexity,
                "plan": input.plan,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=review_plan_output_from_payload,
            budget=input.budget,
        )

    def _append_trace(
        self,
        *,
        run_id: str,
        role: str,
        input_payload: dict[str, Any],
        context_payload: dict[str, Any],
        output_text: str | None,
        parse_status: str,
        schema_validation_status: str,
        working_directory: str | None,
        attempt_evidence: AgentRunAttemptEvidence | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
        duration_ms: int | None = None,
        exit_code: int | None = None,
        error: Exception | None = None,
    ) -> None:
        if attempt_evidence is not None:
            started_at = attempt_evidence.process_start_requested_at
            finished_at = attempt_evidence.finished_at
            duration_ms = attempt_evidence.duration_ms
            exit_code = attempt_evidence.exit_code
            command = " ".join(attempt_evidence.argv)
        else:
            command = " ".join(self.config.command)
        assert started_at is not None
        assert finished_at is not None
        assert duration_ms is not None
        self._traces.append(
            AgentRunTrace(
                run_id=run_id,
                agent_provider="claude_cli",
                agent_role=role,
                prompt_template_version=PROMPT_TEMPLATE_VERSION,
                input_hash=sha256_json(input_payload),
                context_hash=sha256_json(context_payload),
                output_hash=sha256_text(output_text) if output_text is not None else None,
                command=command,
                working_directory=working_directory,
                permission_mode=_permission_mode(
                    attempt_evidence.argv if attempt_evidence is not None else self.config.command
                ),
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
                attempt_evidence=attempt_evidence,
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
        budget: PlanningExecutionBudget | None = None,
    ) -> T:
        run_directory = create_run_directory(self.config.run_root)
        workspace = self._planning_workspace
        owns_workspace = workspace is None and self.config.working_directory_mode != "temporary"
        if workspace is None:
            workspace = (
                PlanningWorkspace(source_root=None, path=run_directory.path, mode="temporary")
                if self.config.working_directory_mode == "temporary"
                else create_planning_workspace(
                    source_root=self.config.project_root,
                    mode=self.config.working_directory_mode,
                    workspace_root=self.config.workspace_root or self.config.run_root,
                )
            )
        cli_cwd = workspace.path

        def cleanup_workspace() -> None:
            if not owns_workspace or workspace.mode == "temporary":
                return
            workspace.cleanup()

        try:
            run_directory.write_json("input.json", to_json_safe(input_payload))
            run_directory.write_json("context.json", to_json_safe(context_payload))
            run_directory.write_text("planning-policy.md", PLANNING_POLICY_TEXT)
            run_directory.write_text("complexity-model.md", COMPLEXITY_MODEL_TEXT)
            run_directory.write_json("output-schema.json", schema)
            run_directory.write_text("prompt.md", prompt)
            for name in (
                "input.json",
                "context.json",
                "planning-policy.md",
                "complexity-model.md",
                "output-schema.json",
                "prompt.md",
            ):
                _stage_artifact(run_directory.path / name, workspace.path / name)
            run_directory.append_trace(
                f"run_id={run_directory.run_id} role={role} cwd={cli_cwd}"
            )
            run_directory.append_trace(f"artifact_dir={run_directory.path}")
            run_directory.append_trace(
                f"workspace_mode={workspace.mode} source_root={workspace.source_root or ''} "
                f"worktree_path={workspace.path} revision={workspace.revision or ''} "
                f"source_dirty={workspace.source_dirty if workspace.source_dirty is not None else ''} "
                f"creation_status={workspace.creation_status} "
                f"cleanup_status={workspace.cleanup_status}"
            )
            workspace.add_trace_sink(run_directory.append_trace)
            run_directory.append_trace("command=" + " ".join(self.config.command))
            run_directory.append_trace(f"timeout_seconds={self.config.timeout_seconds}")
        except Exception:
            cleanup_workspace()
            raise

        current_prompt = prompt
        attempts = 0
        physical_attempt = 1
        role_evidence: list[AgentRunAttemptEvidence] = []

        def record_event(attempt_id: str, event: AgentLifecycleEvent) -> None:
            run_directory.append_trace(
                canonical_json(
                    {
                        "attempt_id": attempt_id,
                        "event": asdict(event),
                    }
                )
            )

        def append_attempt_trace(
            evidence: AgentRunAttemptEvidence,
            *,
            output_text: str | None,
            parse_status: str,
            schema_status: str,
            error: Exception | None = None,
        ) -> None:
            self._append_trace(
                run_id=run_directory.run_id,
                role=role,
                input_payload=input_payload,
                context_payload=context_payload,
                output_text=output_text,
                parse_status=parse_status,
                schema_validation_status=schema_status,
                working_directory=str(cli_cwd),
                attempt_evidence=evidence,
                error=error,
            )

        while True:
            attempts += 1
            configured_timeout = (
                self.config.timeout_for_role(role)
                if attempts == 1
                else self.config.repair_timeout()
            )
            effective_timeout = (
                budget.timeout_for(configured_timeout)
                if budget is not None
                else configured_timeout
            )
            run_directory.append_trace(
                f"attempt={attempts} status=started configured_timeout_seconds={configured_timeout} "
                f"effective_timeout_seconds={effective_timeout} "
                f"remaining_budget_seconds={budget.remaining_seconds() if budget else 'unbounded'}"
            )
            started_at = _utc_now()
            started_monotonic = time.monotonic()
            try:
                result = run_claude_cli(
                    self.config.command,
                    current_prompt,
                    cli_cwd,
                    effective_timeout,
                    artifact_dir=run_directory.path,
                    timeout_policy=ClaudeCliTimeoutPolicy(
                        execution_timeout_seconds=effective_timeout,
                        terminate_grace_seconds=self.config.terminate_grace_seconds,
                        kill_grace_seconds=self.config.kill_grace_seconds,
                        pipe_drain_grace_seconds=self.config.pipe_drain_grace_seconds,
                    ),
                    event_sink=record_event,
                    role_attempt_number=attempts,
                    physical_attempt_start=physical_attempt,
                    budget=budget,
                )
            except Exception as exc:
                cleanup_workspace()
                evidence_items = tuple(getattr(exc, "attempt_evidence", ()))
                if evidence_items:
                    role_evidence.extend(evidence_items)
                    for evidence in evidence_items:
                        append_attempt_trace(
                            evidence,
                            output_text=evidence.stdout_summary,
                            parse_status="not_attempted",
                            schema_status="not_attempted",
                            error=exc,
                        )
                else:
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
                        parse_status="not_attempted",
                        schema_validation_status="not_attempted",
                        working_directory=str(cli_cwd),
                        error=exc,
                    )
                if isinstance(exc, PlanningAgentError):
                    exc.attach_attempt_evidence(role_evidence)
                raise

            physical_attempt += len(result.attempts)
            role_evidence.extend(result.attempts)
            for evidence in result.attempts[:-1]:
                append_attempt_trace(
                    evidence,
                    output_text=evidence.stdout_summary,
                    parse_status="not_attempted",
                    schema_status="not_attempted",
                )

            run_directory.write_text("result.json", result.stdout)
            run_directory.append_trace(
                f"attempt={attempts} exit_code={result.returncode} stdout_bytes={len(result.stdout.encode('utf-8'))} stderr_bytes={len(result.stderr.encode('utf-8'))}"
            )
            try:
                parsed = parse_claude_cli_output(result.stdout, schema)
            except (PlanningAgentParseError, PlanningAgentSchemaValidationError) as exc:
                run_directory.append_trace(f"attempt={attempts} status=invalid_output error={exc}")
                parse_status, schema_status = _status_for_exception(exc)
                outcome = "parse_failed" if parse_status == "failed" else "schema_failed"
                failed_evidence = replace(result.selected_attempt, outcome=outcome)
                append_attempt_trace(
                    failed_evidence,
                    output_text=result.stdout,
                    parse_status=parse_status,
                    schema_status=schema_status,
                    error=exc,
                )
                role_evidence[-1] = failed_evidence
                if attempts > self.config.invalid_output_repairs():
                    error = type(exc)(str(exc))
                    cleanup_workspace()
                    raise error.attach_attempt_evidence(role_evidence) from exc
                current_prompt = build_repair_prompt(prompt, exc, schema)
                run_directory.write_text("prompt.md", current_prompt)
                try:
                    _stage_artifact(
                        run_directory.path / "prompt.md", workspace.path / "prompt.md"
                    )
                except Exception:
                    cleanup_workspace()
                    raise
                continue

            try:
                converted = converter(parsed)
            except Exception:
                cleanup_workspace()
                raise
            run_directory.append_trace(f"attempt={attempts} status=success")
            append_attempt_trace(
                replace(result.selected_attempt, outcome="success"),
                output_text=result.stdout,
                parse_status="success",
                schema_status="success",
            )
            cleanup_workspace()
            return converted

import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from process_runtime import (
    SubprocessCleanupTimeoutError,
    SubprocessExecutionTimeoutError,
    SubprocessStoppedError,
    SubprocessTimeoutPolicy,
    run_owned_subprocess,
)
from requirement_planning.agents import (
    AgentLifecycleEvent,
    AgentRunAttemptEvidence,
    PlanningAgentCancelledError,
    PlanningAgentDeadlineExceededError,
    PlanningAgentError,
    PlanningAgentExecutionTimeoutError,
    PlanningAgentTerminationTimeoutError,
    PlanningAgentUnavailableError,
    PlanningExecutionBudget,
)

from .config import ClaudeCliTimeoutPolicy

_MAX_SUMMARY_CHARS = 4000
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|authorization|bearer|token|password|secret)(\s*[:=]\s*|\s+)([^\s,;]+)"
)
_BASE_LIMITATIONS = ("whole_job_budget_not_available",)

LifecycleEventSink = Callable[[str, AgentLifecycleEvent], None]


@dataclass(frozen=True)
class ClaudeCliRunResult:
    argv: tuple[str, ...]
    stdout: str
    stderr: str
    returncode: int
    started_at: str
    finished_at: str
    duration_ms: int
    selected_attempt: AgentRunAttemptEvidence
    attempts: tuple[AgentRunAttemptEvidence, ...]


@dataclass
class _AttemptTimestamps:
    process_started_at: str | None = None
    first_stdout_at: str | None = None
    first_stderr_at: str | None = None
    timeout_fired_at: str | None = None
    terminate_started_at: str | None = None
    terminate_finished_at: str | None = None
    force_kill_started_at: str | None = None
    force_kill_finished_at: str | None = None
    pipe_drain_started_at: str | None = None
    pipe_drain_finished_at: str | None = None


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _candidate_commands(command: tuple[str, ...]) -> list[tuple[str, ...]]:
    # Do not silently invoke the Windows batch shim. It can leave cmd.exe
    # waiting for confirmation after a timeout and hide the real CLI stderr.
    return [command]


def _resolve_claude_command(command: tuple[str, ...]) -> tuple[str, ...]:
    """Bypass the Windows batch shim and invoke the installed CLI entry directly."""
    if os.name != "nt" or not command or Path(command[0]).name.lower() != "claude":
        return command
    entrypoint = os.environ.get("CLAUDE_CLI_ENTRYPOINT")
    node = os.environ.get("CLAUDE_CLI_NODE") or shutil.which("node.exe") or shutil.which("node")
    wrapper = shutil.which("claude.cmd")
    install_roots = [Path(wrapper).parent] if wrapper else []
    appdata = os.environ.get("APPDATA")
    if appdata:
        install_roots.append(Path(appdata) / "npm")
    install_roots.extend(
        [
            Path.home() / ".npm-global" / "lib",
            Path.home() / "AppData" / "Roaming" / "npm",
        ]
    )
    if not entrypoint:
        native_candidates = [
            root / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            for root in install_roots
        ]
        native = next((path for path in native_candidates if path.is_file()), None)
        if native is not None:
            return (str(native), *command[1:])
        script_candidates = [
            root / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
            for root in install_roots
        ]
        entrypoint = next((str(path) for path in script_candidates if path.is_file()), None)
    if node and entrypoint and Path(entrypoint).is_file():
        return (node, entrypoint, *command[1:])
    return command


def _bounded_summary(value: str) -> str | None:
    if not value:
        return None
    cleaned = _ANSI_ESCAPE_RE.sub("", value).replace("\x00", "")
    cleaned = _SECRET_RE.sub(lambda match: f"{match.group(1)}{match.group(2)}[redacted]", cleaned)
    if len(cleaned) <= _MAX_SUMMARY_CHARS:
        return cleaned
    omitted = len(cleaned) - _MAX_SUMMARY_CHARS
    return f"[truncated {omitted} chars] ...{cleaned[-_MAX_SUMMARY_CHARS:]}"


def _resolved_executable(executable: str, cwd: Path) -> str | None:
    path = Path(executable)
    if path.is_absolute() and path.exists():
        return str(path.resolve())
    if path.parent != Path("."):
        candidate = (cwd / path).resolve()
        return str(candidate) if candidate.exists() else None
    return shutil.which(executable)


def _attach_attempts(
    error: PlanningAgentError, attempts: list[AgentRunAttemptEvidence]
) -> PlanningAgentError:
    return error.attach_attempt_evidence(attempts)


def _event_emitter(
    *,
    attempt_id: str,
    events: list[AgentLifecycleEvent],
    started_monotonic: float,
    event_sink: LifecycleEventSink | None,
) -> Callable[..., str]:
    lock = threading.Lock()

    def emit(name: str, *, observation: str = "observed", details: dict | None = None) -> str:
        observed_at = _utc_now()
        with lock:
            event = AgentLifecycleEvent(
                sequence=len(events) + 1,
                name=name,
                observed_at=observed_at,
                elapsed_ms=int((time.monotonic() - started_monotonic) * 1000),
                observation=observation,
                details=details,
            )
            events.append(event)
            if event_sink is not None:
                event_sink(attempt_id, event)
        return observed_at

    return emit


def run_claude_cli(
    command: tuple[str, ...],
    prompt: str,
    cwd: Path,
    timeout_seconds: int | float,
    *,
    timeout_policy: ClaudeCliTimeoutPolicy | None = None,
    event_sink: LifecycleEventSink | None = None,
    role_attempt_number: int = 1,
    physical_attempt_start: int = 1,
    budget: PlanningExecutionBudget | None = None,
    artifact_dir: Path | None = None,
) -> ClaudeCliRunResult:
    policy = timeout_policy or ClaudeCliTimeoutPolicy(
        execution_timeout_seconds=float(timeout_seconds)
    )
    output_directory = artifact_dir or cwd
    output_directory.mkdir(parents=True, exist_ok=True)
    attempts: list[AgentRunAttemptEvidence] = []
    last_error: OSError | None = None

    for candidate_index, configured_candidate in enumerate(_candidate_commands(command), start=1):
        candidate = _resolve_claude_command(configured_candidate)
        whole_job_remaining = None
        effective_timeout = policy.execution_timeout_seconds
        if budget is not None:
            effective_timeout = budget.timeout_for(effective_timeout)
            whole_job_remaining = budget.remaining_seconds()
        attempt_id = str(uuid4())
        started_at = _utc_now()
        started_monotonic = time.monotonic()
        deadline_at = (
            datetime.now(UTC) + timedelta(seconds=effective_timeout)
        ).isoformat()
        events: list[AgentLifecycleEvent] = []
        emit = _event_emitter(
            attempt_id=attempt_id,
            events=events,
            started_monotonic=started_monotonic,
            event_sink=event_sink,
        )
        emit(
            "cli_start_requested",
            details={
                "requested_executable": configured_candidate[0] if configured_candidate else None,
                "resolved_executable": _resolved_executable(candidate[0], cwd) if candidate else None,
                "argv": list(candidate),
                "resolution_changed_argv": candidate != configured_candidate,
                "configured_timeout_seconds": effective_timeout,
                "attempt_deadline_at": deadline_at,
            },
        )

        timestamps = _AttemptTimestamps()
        stdout = ""
        stderr = ""
        exit_code: int | None = None
        identifiers = None
        outcome = "success"
        timeout_phase: str | None = None
        termination_status = "not_required"
        error: PlanningAgentError | None = None

        stop_errors: list[PlanningAgentError] = []

        def stop_check(
            *,
            current_budget=budget,
            current_stop_errors=stop_errors,
        ) -> PlanningAgentError | None:
            if current_budget is None:
                return None
            try:
                current_budget.raise_if_stopped()
            except (PlanningAgentDeadlineExceededError, PlanningAgentCancelledError) as exc:
                current_stop_errors.append(exc)
                return exc
            return None

        def lifecycle(
            name: str,
            details: dict | None,
            *,
            current_timestamps=timestamps,
            current_emit=emit,
            current_stop_errors=stop_errors,
            current_timeout=effective_timeout,
        ) -> None:
            nonlocal timeout_phase
            if name == "started":
                current_timestamps.process_started_at = current_emit("cli_started", details=details)
            elif name == "stdin_closed":
                current_emit("cli_stdin_closed")
            elif name == "first_stdout":
                current_timestamps.first_stdout_at = _utc_now()
            elif name == "first_stderr":
                current_timestamps.first_stderr_at = _utc_now()
            elif name == "timeout_fired":
                reason = current_stop_errors[-1] if current_stop_errors else None
                timeout_phase = (
                    "whole_job_deadline"
                    if isinstance(reason, PlanningAgentDeadlineExceededError)
                    else "cancelled"
                    if isinstance(reason, PlanningAgentCancelledError)
                    else "execution"
                )
                current_timestamps.timeout_fired_at = current_emit(
                    "cli_timeout_fired",
                    details={"timeout_seconds": current_timeout, "phase": timeout_phase},
                )
            elif name == "terminate_started":
                current_timestamps.terminate_started_at = current_emit("cli_terminate_started")
            elif name == "terminate_completed":
                current_timestamps.terminate_finished_at = current_emit(
                    "cli_terminate_completed", details=details
                )
            elif name == "force_kill_started":
                current_timestamps.force_kill_started_at = current_emit("cli_force_kill_started")
            elif name == "force_kill_completed":
                current_timestamps.force_kill_finished_at = current_emit(
                    "cli_force_kill_completed", details=details
                )
            elif name == "pipe_drain_started":
                current_timestamps.pipe_drain_started_at = current_emit("cli_pipe_drain_started")
            elif name == "pipe_drain_completed":
                current_timestamps.pipe_drain_finished_at = current_emit("cli_pipe_drain_completed")
            elif name == "pipe_drain_timed_out":
                current_emit("cli_pipe_drain_timed_out")

        runtime_policy = SubprocessTimeoutPolicy(
            execution_timeout_seconds=effective_timeout,
            terminate_grace_seconds=policy.terminate_grace_seconds,
            kill_grace_seconds=policy.kill_grace_seconds,
            pipe_drain_grace_seconds=policy.pipe_drain_grace_seconds,
        )
        runtime_error = None
        try:
            result = run_owned_subprocess(
                candidate,
                cwd=cwd,
                stdin_text=prompt,
                timeout_policy=runtime_policy,
                lifecycle_sink=lifecycle,
                stop_check=stop_check if budget is not None else None,
            )
        except (SubprocessExecutionTimeoutError, SubprocessStoppedError) as exc:
            runtime_error = exc
            result = exc.result
            outcome = "timed_out"
            reason = exc.reason if isinstance(exc, SubprocessStoppedError) else None
            if isinstance(reason, PlanningAgentError):
                error = reason
            else:
                error = PlanningAgentExecutionTimeoutError(
                    f"Claude CLI timed out after {effective_timeout} seconds"
                )
        except SubprocessCleanupTimeoutError as exc:
            runtime_error = exc
            result = exc.result
            outcome = "termination_timed_out"
            error = PlanningAgentTerminationTimeoutError(
                "Claude CLI process-tree cleanup exceeded its bounded grace periods"
            )
        except FileNotFoundError as exc:
            last_error = exc
            result = None
            outcome = "start_failed"
            termination_status = "start_failed"
        except OSError as exc:
            result = None
            outcome = "start_failed"
            termination_status = "start_failed"
            error = PlanningAgentUnavailableError(f"Claude CLI failed to start: {exc}")

        if result is not None:
            stdout = result.stdout
            stderr = result.stderr
            exit_code = result.returncode
            identifiers = result.identifiers
            termination_status = result.termination_status
            if runtime_error is not None and timeout_phase is None:
                timeout_phase = result.timeout_phase
            if error is None and exit_code != 0:
                outcome = "exited_nonzero"
                detail = _bounded_summary(stderr or stdout) or f"exit {exit_code}"
                error = PlanningAgentError(f"Claude CLI failed: {detail.strip()}")

        try:
            (output_directory / "stdout.raw").write_bytes(stdout.encode("utf-8"))
            (output_directory / "stderr.raw").write_bytes(stderr.encode("utf-8"))
        except OSError:
            pass

        finished_at = emit(
            "cli_completed",
            details={"outcome": outcome, "exit_code": exit_code, "timeout_phase": timeout_phase},
        )
        duration_ms = int((time.monotonic() - started_monotonic) * 1000)
        evidence = AgentRunAttemptEvidence(
            schema_version=1,
            attempt_id=attempt_id,
            role_attempt_number=role_attempt_number,
            candidate_attempt_number=candidate_index,
            physical_attempt_number=physical_attempt_start + candidate_index - 1,
            requested_executable=(configured_candidate[0] if configured_candidate else None),
            resolved_executable=_resolved_executable(candidate[0], cwd) if candidate else None,
            argv=tuple(candidate),
            pid=identifiers.pid if identifiers else None,
            process_group_id=identifiers.process_group_id if identifiers else None,
            job_id=identifiers.job_id if identifiers else None,
            configured_timeout_seconds=float(effective_timeout),
            attempt_deadline_at=deadline_at,
            whole_job_remaining_budget_seconds=whole_job_remaining,
            process_start_requested_at=started_at,
            process_started_at=timestamps.process_started_at,
            first_stdout_at=timestamps.first_stdout_at,
            first_stderr_at=timestamps.first_stderr_at,
            timeout_fired_at=timestamps.timeout_fired_at,
            terminate_started_at=timestamps.terminate_started_at,
            terminate_finished_at=timestamps.terminate_finished_at,
            force_kill_started_at=timestamps.force_kill_started_at,
            force_kill_finished_at=timestamps.force_kill_finished_at,
            pipe_drain_started_at=timestamps.pipe_drain_started_at,
            pipe_drain_finished_at=timestamps.pipe_drain_finished_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            exit_code=exit_code,
            outcome=outcome,
            timeout_phase=timeout_phase,
            termination_status=termination_status,
            stdout_bytes=len(stdout.encode("utf-8")),
            stderr_bytes=len(stderr.encode("utf-8")),
            stdout_summary=_bounded_summary(stdout),
            stderr_summary=_bounded_summary(stderr),
            lifecycle_events=tuple(events),
            observation_limitations=(
                tuple(item for item in _BASE_LIMITATIONS if item != "whole_job_budget_not_available")
                if budget is not None
                else _BASE_LIMITATIONS
            ),
        )
        attempts.append(evidence)

        if outcome == "start_failed" and error is None:
            continue
        if error is not None:
            raise _attach_attempts(error, attempts)
        assert result is not None
        assert exit_code is not None
        return ClaudeCliRunResult(
            argv=tuple(candidate),
            stdout=stdout,
            stderr=stderr,
            returncode=exit_code,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            selected_attempt=evidence,
            attempts=tuple(attempts),
        )

    raise _attach_attempts(
        PlanningAgentUnavailableError(f"Claude CLI executable not found: {last_error}"), attempts
    )

import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from uuid import uuid4

from requirement_planning.agents import (
    AgentLifecycleEvent,
    AgentRunAttemptEvidence,
    PlanningAgentError,
    PlanningAgentInvalidOutputError,
    PlanningAgentTimeoutError,
    PlanningAgentUnavailableError,
)

_MAX_SUMMARY_CHARS = 4000
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|authorization|bearer|token|password|secret)(\s*[:=]\s*|\s+)([^\s,;]+)"
)
_BASE_LIMITATIONS = (
    "pid_not_exposed_by_subprocess_run",
    "process_group_not_owned",
    "job_object_not_owned",
    "process_start_confirmation_not_exposed",
    "first_output_timing_not_exposed",
    "terminate_timing_not_exposed",
    "force_kill_timing_not_exposed",
    "pipe_drain_start_not_exposed",
    "whole_job_budget_not_available",
)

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


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _candidate_commands(command: tuple[str, ...]) -> list[tuple[str, ...]]:
    if command and command[0] == "claude":
        return [command, ("claude.cmd", *command[1:])]
    return [command]


def _normalize_output(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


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


def _attach_attempts(error: PlanningAgentError, attempts: list[AgentRunAttemptEvidence]) -> PlanningAgentError:
    return error.attach_attempt_evidence(attempts)


def _event_emitter(
    *,
    attempt_id: str,
    events: list[AgentLifecycleEvent],
    started_monotonic: float,
    event_sink: LifecycleEventSink | None,
) -> Callable[..., str]:
    def emit(name: str, *, observation: str = "observed", details: dict | None = None) -> str:
        observed_at = _utc_now()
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
    timeout_seconds: int,
    *,
    event_sink: LifecycleEventSink | None = None,
    role_attempt_number: int = 1,
    physical_attempt_start: int = 1,
) -> ClaudeCliRunResult:
    attempts: list[AgentRunAttemptEvidence] = []
    last_error: OSError | None = None

    for candidate_index, candidate in enumerate(_candidate_commands(command), start=1):
        attempt_id = str(uuid4())
        started_at = _utc_now()
        started_monotonic = time.monotonic()
        deadline_at = (datetime.now(UTC) + timedelta(seconds=timeout_seconds)).isoformat()
        events: list[AgentLifecycleEvent] = []
        emit = _event_emitter(
            attempt_id=attempt_id,
            events=events,
            started_monotonic=started_monotonic,
            event_sink=event_sink,
        )

        emit(
            "cli_started",
            details={
                "requested_executable": candidate[0] if candidate else None,
                "resolved_executable": _resolved_executable(candidate[0], cwd) if candidate else None,
                "argv": list(candidate),
                "configured_timeout_seconds": timeout_seconds,
                "attempt_deadline_at": deadline_at,
            },
        )

        completed: CompletedProcess[str] | None = None
        stdout = ""
        stderr = ""
        exit_code: int | None = None
        outcome = "success"
        timeout_phase: str | None = None
        termination_status = "not_required"
        timeout_fired_at: str | None = None
        pipe_drain_finished_at: str | None = None
        error: PlanningAgentError | None = None

        try:
            completed = subprocess.run(
                list(candidate),
                input=prompt,
                cwd=str(cwd),
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                check=False,
            )
            stdout = completed.stdout or ""
            stderr = completed.stderr or ""
            exit_code = completed.returncode
            pipe_drain_finished_at = emit("cli_pipe_drain_completed", observation="inferred")
            if completed.returncode != 0:
                outcome = "exited_nonzero"
                detail = (stderr or stdout or f"exit {completed.returncode}").strip()
                error = PlanningAgentError(f"Claude CLI failed: {detail}")
            elif not stdout.strip():
                outcome = "empty_output"
                error = PlanningAgentInvalidOutputError("Claude CLI returned empty output")
        except FileNotFoundError as exc:
            last_error = exc
            outcome = "start_failed"
            termination_status = "not_observed"
        except TimeoutExpired as exc:
            stdout = _normalize_output(exc.stdout)
            stderr = _normalize_output(exc.stderr)
            outcome = "timed_out"
            timeout_phase = "subprocess_run_wait"
            termination_status = "delegated_to_subprocess_run_unobserved"
            timeout_fired_at = emit(
                "cli_timeout_fired",
                observation="inferred",
                details={"timeout_seconds": timeout_seconds},
            )
            error = PlanningAgentTimeoutError(
                f"Claude CLI timed out after {timeout_seconds} seconds"
            )
        except OSError as exc:
            outcome = "start_failed"
            termination_status = "not_observed"
            error = PlanningAgentUnavailableError(f"Claude CLI failed to start: {exc}")

        finished_at = emit(
            "cli_completed",
            details={
                "outcome": outcome,
                "exit_code": exit_code,
                "timeout_phase": timeout_phase,
            },
        )
        duration_ms = int((time.monotonic() - started_monotonic) * 1000)
        limitations = list(_BASE_LIMITATIONS)
        if outcome == "timed_out":
            limitations.append("timeout_observed_after_subprocess_run_cleanup")
        evidence = AgentRunAttemptEvidence(
            schema_version=1,
            attempt_id=attempt_id,
            role_attempt_number=role_attempt_number,
            candidate_attempt_number=candidate_index,
            physical_attempt_number=physical_attempt_start + candidate_index - 1,
            requested_executable=candidate[0] if candidate else None,
            resolved_executable=_resolved_executable(candidate[0], cwd) if candidate else None,
            argv=tuple(candidate),
            pid=None,
            process_group_id=None,
            job_id=None,
            configured_timeout_seconds=float(timeout_seconds),
            attempt_deadline_at=deadline_at,
            whole_job_remaining_budget_seconds=None,
            process_start_requested_at=started_at,
            process_started_at=None,
            first_stdout_at=None,
            first_stderr_at=None,
            timeout_fired_at=timeout_fired_at,
            terminate_started_at=None,
            terminate_finished_at=None,
            force_kill_started_at=None,
            force_kill_finished_at=None,
            pipe_drain_started_at=None,
            pipe_drain_finished_at=pipe_drain_finished_at,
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
            observation_limitations=tuple(limitations),
        )
        attempts.append(evidence)

        if outcome == "start_failed" and error is None:
            continue
        if error is not None:
            raise _attach_attempts(error, attempts)

        assert completed is not None
        return ClaudeCliRunResult(
            argv=tuple(candidate),
            stdout=stdout.strip(),
            stderr=stderr,
            returncode=completed.returncode,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            selected_attempt=evidence,
            attempts=tuple(attempts),
        )

    raise _attach_attempts(
        PlanningAgentUnavailableError(f"Claude CLI executable not found: {last_error}"),
        attempts,
    )

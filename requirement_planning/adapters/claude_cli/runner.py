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
from .process_control import OwnedProcess, spawn_owned_process

_MAX_SUMMARY_CHARS = 4000
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|authorization|bearer|token|password|secret)(\s*[:=]\s*|\s+)([^\s,;]+)"
)
_BASE_LIMITATIONS = ("whole_job_budget_not_available",)
_POLL_INTERVAL_SECONDS = 0.01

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
    # Do not silently invoke the Windows batch shim.  It can leave cmd.exe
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


def _attach_attempts(error: PlanningAgentError, attempts: list[AgentRunAttemptEvidence]) -> PlanningAgentError:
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


def _wait_for_tree_exit(owned: OwnedProcess, deadline: float) -> bool:
    while True:
        if owned.tree_has_exited():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return owned.tree_has_exited()
        time.sleep(min(_POLL_INTERVAL_SECONDS, remaining))


def _close_pipe(pipe: object | None) -> None:
    if pipe is None:
        return
    try:
        pipe.close()  # type: ignore[attr-defined]
    except (OSError, ValueError):
        pass


def _start_pipe_workers(
    owned: OwnedProcess,
    prompt: str,
    timestamps: _AttemptTimestamps,
    emit: Callable[..., str],
) -> tuple[list[bytearray], tuple[threading.Thread, threading.Thread, threading.Thread]]:
    stdout_chunks = bytearray()
    stderr_chunks = bytearray()
    timestamp_lock = threading.Lock()

    def write_stdin() -> None:
        try:
            assert owned.process.stdin is not None
            owned.process.stdin.write(prompt.encode("utf-8"))
            owned.process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            _close_pipe(owned.process.stdin)
            emit("cli_stdin_closed")

    def read_pipe(stream: object, chunks: bytearray, timestamp_name: str) -> None:
        while True:
            try:
                chunk = stream.read1(65536)  # type: ignore[attr-defined]
            except (OSError, ValueError):
                break
            if not chunk:
                break
            with timestamp_lock:
                if getattr(timestamps, timestamp_name) is None:
                    setattr(timestamps, timestamp_name, _utc_now())
            chunks.extend(chunk)
        _close_pipe(stream)

    assert owned.process.stdout is not None
    assert owned.process.stderr is not None
    writer = threading.Thread(target=write_stdin, name=f"claude-stdin-{owned.process.pid}", daemon=True)
    stdout_reader = threading.Thread(
        target=read_pipe,
        args=(owned.process.stdout, stdout_chunks, "first_stdout_at"),
        name=f"claude-stdout-{owned.process.pid}",
        daemon=True,
    )
    stderr_reader = threading.Thread(
        target=read_pipe,
        args=(owned.process.stderr, stderr_chunks, "first_stderr_at"),
        name=f"claude-stderr-{owned.process.pid}",
        daemon=True,
    )
    stdout_reader.start()
    stderr_reader.start()
    writer.start()
    return [stdout_chunks, stderr_chunks], (writer, stdout_reader, stderr_reader)


def _drain_workers(
    owned: OwnedProcess,
    workers: tuple[threading.Thread, ...],
    grace_seconds: float,
) -> bool:
    _close_pipe(owned.process.stdin)
    deadline = time.monotonic() + grace_seconds
    for worker in workers:
        worker.join(timeout=max(0.0, deadline - time.monotonic()))
    return not any(worker.is_alive() for worker in workers)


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
    policy = timeout_policy or ClaudeCliTimeoutPolicy(execution_timeout_seconds=float(timeout_seconds))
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
        owned: OwnedProcess | None = None
        output_chunks = [bytearray(), bytearray()]
        workers: tuple[threading.Thread, ...] = ()
        exit_code: int | None = None
        outcome = "success"
        timeout_phase: str | None = None
        termination_status = "not_required"
        error: PlanningAgentError | None = None
        cleanup_complete = True
        stdout = ""
        stderr = ""

        try:
            owned = spawn_owned_process(candidate, cwd=cwd)
            timestamps.process_started_at = emit(
                "cli_started",
                details={
                    "pid": owned.identifiers.pid,
                    "process_group_id": owned.identifiers.process_group_id,
                    "job_id": owned.identifiers.job_id,
                },
            )
            output_chunks, workers = _start_pipe_workers(owned, prompt, timestamps, emit)
            execution_deadline = started_monotonic + effective_timeout
            stop_error: PlanningAgentError | None = None
            while not owned.tree_has_exited():
                if budget is not None:
                    try:
                        budget.raise_if_stopped()
                    except (PlanningAgentDeadlineExceededError, PlanningAgentCancelledError) as exc:
                        stop_error = exc
                        break
                remaining = execution_deadline - time.monotonic()
                if remaining <= 0:
                    stop_error = PlanningAgentExecutionTimeoutError(
                        f"Claude CLI timed out after {effective_timeout} seconds"
                    )
                    break
                time.sleep(min(_POLL_INTERVAL_SECONDS, remaining))
            execution_completed = stop_error is None

            if not execution_completed:
                outcome = "timed_out"
                timeout_phase = (
                    "whole_job_deadline"
                    if isinstance(stop_error, PlanningAgentDeadlineExceededError)
                    else "cancelled"
                    if isinstance(stop_error, PlanningAgentCancelledError)
                    else "execution"
                )
                timestamps.timeout_fired_at = emit(
                    "cli_timeout_fired",
                    details={"timeout_seconds": effective_timeout, "phase": timeout_phase},
                )
                owned.close_stdin()
                timestamps.terminate_started_at = emit("cli_terminate_started")
                termination_status = owned.request_termination()
                terminated = _wait_for_tree_exit(
                    owned, time.monotonic() + policy.terminate_grace_seconds
                )
                timestamps.terminate_finished_at = emit(
                    "cli_terminate_completed", details={"tree_exited": terminated}
                )
                if terminated:
                    termination_status = "graceful_terminated"
                else:
                    timeout_phase = "terminate_grace"
                    timestamps.force_kill_started_at = emit("cli_force_kill_started")
                    termination_status = owned.force_kill()
                    killed = _wait_for_tree_exit(
                        owned, time.monotonic() + policy.kill_grace_seconds
                    )
                    timestamps.force_kill_finished_at = emit(
                        "cli_force_kill_completed", details={"tree_exited": killed}
                    )
                    if killed:
                        termination_status = "force_killed"
                    else:
                        outcome = "termination_timed_out"
                        timeout_phase = "force_kill_grace"
                        termination_status = "cleanup_incomplete"
                        cleanup_complete = False

            exit_code = owned.process.poll()
            timestamps.pipe_drain_started_at = emit("cli_pipe_drain_started")
            pipes_drained = _drain_workers(owned, workers, policy.pipe_drain_grace_seconds)
            if pipes_drained:
                timestamps.pipe_drain_finished_at = emit("cli_pipe_drain_completed")
            else:
                outcome = "termination_timed_out"
                timeout_phase = "pipe_drain"
                termination_status = "cleanup_incomplete"
                cleanup_complete = False
                emit("cli_pipe_drain_timed_out")

            stdout = bytes(output_chunks[0]).decode("utf-8", errors="replace")
            stderr = bytes(output_chunks[1]).decode("utf-8", errors="replace")
            if outcome == "timed_out" and cleanup_complete:
                error = stop_error or PlanningAgentExecutionTimeoutError(
                    f"Claude CLI timed out after {effective_timeout} seconds"
                )
            elif outcome == "termination_timed_out":
                error = PlanningAgentTerminationTimeoutError(
                    "Claude CLI process-tree cleanup exceeded its bounded grace periods"
                )
            elif exit_code != 0:
                outcome = "exited_nonzero"
                detail = _bounded_summary(stderr or stdout) or f"exit {exit_code}"
                error = PlanningAgentError(f"Claude CLI failed: {detail.strip()}")
        except FileNotFoundError as exc:
            last_error = exc
            outcome = "start_failed"
            termination_status = "start_failed"
        except OSError as exc:
            outcome = "start_failed"
            termination_status = "start_failed"
            error = PlanningAgentUnavailableError(f"Claude CLI failed to start: {exc}")
        finally:
            # Preserve raw streams even when startup fails before normal result assembly.
            try:
                (output_directory / "stdout.raw").write_bytes(bytes(output_chunks[0]))
                (output_directory / "stderr.raw").write_bytes(bytes(output_chunks[1]))
            except OSError:
                pass
            if owned is not None:
                if workers and any(worker.is_alive() for worker in workers):
                    _close_pipe(owned.process.stdin)
                owned.close()

        stdout_bytes = len(output_chunks[0])
        stderr_bytes = len(output_chunks[1])
        finished_at = emit(
            "cli_completed",
            details={"outcome": outcome, "exit_code": exit_code, "timeout_phase": timeout_phase},
        )
        duration_ms = int((time.monotonic() - started_monotonic) * 1000)
        identifiers = owned.identifiers if owned is not None else None
        evidence = AgentRunAttemptEvidence(
            schema_version=1,
            attempt_id=attempt_id,
            role_attempt_number=role_attempt_number,
            candidate_attempt_number=candidate_index,
            physical_attempt_number=physical_attempt_start + candidate_index - 1,
            requested_executable=(
                configured_candidate[0] if configured_candidate else None
            ),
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
            stdout_bytes=stdout_bytes,
            stderr_bytes=stderr_bytes,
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
        assert owned is not None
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

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .process_control import OwnedProcessIdentifiers, spawn_owned_process

_POLL_INTERVAL_SECONDS = 0.01
LifecycleSink = Callable[[str, dict[str, Any] | None], None]
StopCheck = Callable[[], object | None]


@dataclass(frozen=True)
class SubprocessTimeoutPolicy:
    execution_timeout_seconds: float
    terminate_grace_seconds: float = 5.0
    kill_grace_seconds: float = 5.0
    pipe_drain_grace_seconds: float = 3.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.execution_timeout_seconds) or self.execution_timeout_seconds <= 0:
            raise ValueError("execution_timeout_seconds must be finite and greater than zero")
        for name in (
            "terminate_grace_seconds",
            "kill_grace_seconds",
            "pipe_drain_grace_seconds",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")


@dataclass(frozen=True)
class SubprocessRunResult:
    argv: tuple[str, ...]
    stdout: str
    stderr: str
    returncode: int | None
    identifiers: OwnedProcessIdentifiers
    outcome: str
    timeout_phase: str | None
    termination_status: str
    cleanup_complete: bool


class SubprocessRuntimeError(RuntimeError):
    def __init__(self, message: str, result: SubprocessRunResult):
        super().__init__(message)
        self.result = result


class SubprocessExecutionTimeoutError(SubprocessRuntimeError):
    pass


class SubprocessStoppedError(SubprocessRuntimeError):
    def __init__(self, result: SubprocessRunResult, reason: object):
        super().__init__("Subprocess execution was stopped", result)
        self.reason = reason


class SubprocessCleanupTimeoutError(SubprocessRuntimeError):
    pass


def _emit(sink: LifecycleSink | None, name: str, details: dict[str, Any] | None = None) -> None:
    if sink is None:
        return
    try:
        sink(name, details)
    except Exception:
        # Diagnostics are observational and must not alter subprocess ownership or cleanup.
        pass


def _close_pipe(pipe: object | None) -> None:
    if pipe is None:
        return
    try:
        pipe.close()  # type: ignore[attr-defined]
    except (OSError, ValueError):
        pass


def _wait_for_tree_exit(owned, deadline: float) -> bool:
    while True:
        if owned.tree_has_exited():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return owned.tree_has_exited()
        time.sleep(min(_POLL_INTERVAL_SECONDS, remaining))


def _start_pipe_workers(owned, stdin_text: str | None, sink: LifecycleSink | None):
    stdout_chunks = bytearray()
    stderr_chunks = bytearray()
    first_output_lock = threading.Lock()
    first_output = {"stdout": False, "stderr": False}

    def write_stdin() -> None:
        try:
            if stdin_text is not None:
                assert owned.process.stdin is not None
                owned.process.stdin.write(stdin_text.encode("utf-8"))
                owned.process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            _close_pipe(owned.process.stdin)
            _emit(sink, "stdin_closed")

    def read_pipe(stream: object, chunks: bytearray, stream_name: str) -> None:
        while True:
            try:
                chunk = stream.read1(65536)  # type: ignore[attr-defined]
            except (OSError, ValueError):
                break
            if not chunk:
                break
            with first_output_lock:
                if not first_output[stream_name]:
                    first_output[stream_name] = True
                    _emit(sink, f"first_{stream_name}")
            chunks.extend(chunk)
        _close_pipe(stream)

    assert owned.process.stdout is not None
    assert owned.process.stderr is not None
    writer = threading.Thread(target=write_stdin, name=f"process-stdin-{owned.process.pid}", daemon=True)
    stdout_reader = threading.Thread(
        target=read_pipe,
        args=(owned.process.stdout, stdout_chunks, "stdout"),
        name=f"process-stdout-{owned.process.pid}",
        daemon=True,
    )
    stderr_reader = threading.Thread(
        target=read_pipe,
        args=(owned.process.stderr, stderr_chunks, "stderr"),
        name=f"process-stderr-{owned.process.pid}",
        daemon=True,
    )
    stdout_reader.start()
    stderr_reader.start()
    writer.start()
    return (stdout_chunks, stderr_chunks), (writer, stdout_reader, stderr_reader)


def _drain_workers(owned, workers: tuple[threading.Thread, ...], grace_seconds: float) -> bool:
    deadline = time.monotonic() + grace_seconds
    for worker in workers:
        worker.join(timeout=max(0.0, deadline - time.monotonic()))
    return not any(worker.is_alive() for worker in workers)


def _start_async_reaper(owned, workers: tuple[threading.Thread, ...]) -> None:
    # Job close is a final tree-wide kill boundary and does not acquire Python
    # buffered-stream locks. Once the blocked workers observe EOF, the reaper
    # releases the remaining streams and process handle without delaying return.
    if owned._job_handle is not None:
        from .process_control import _close_job

        _close_job(owned._job_handle)
        owned._job_handle = None

    def reap() -> None:
        for worker in workers:
            worker.join()
        owned.close()

    threading.Thread(
        target=reap,
        name=f"process-reaper-{owned.process.pid}",
        daemon=True,
    ).start()


def _result(
    *,
    argv: tuple[str, ...],
    owned,
    output_chunks: tuple[bytearray, bytearray],
    outcome: str,
    timeout_phase: str | None,
    termination_status: str,
    cleanup_complete: bool,
) -> SubprocessRunResult:
    return SubprocessRunResult(
        argv=argv,
        stdout=bytes(output_chunks[0]).decode("utf-8", errors="replace"),
        stderr=bytes(output_chunks[1]).decode("utf-8", errors="replace"),
        returncode=owned.process.poll(),
        identifiers=owned.identifiers,
        outcome=outcome,
        timeout_phase=timeout_phase,
        termination_status=termination_status,
        cleanup_complete=cleanup_complete,
    )


def run_owned_subprocess(
    argv: tuple[str, ...],
    *,
    cwd: Path,
    stdin_text: str | None,
    timeout_policy: SubprocessTimeoutPolicy,
    lifecycle_sink: LifecycleSink | None = None,
    stop_check: StopCheck | None = None,
) -> SubprocessRunResult:
    started_monotonic = time.monotonic()
    owned = spawn_owned_process(argv, cwd=cwd)
    output_chunks = (bytearray(), bytearray())
    workers: tuple[threading.Thread, ...] = ()
    stop_reason: object | None = None
    outcome = "success"
    timeout_phase: str | None = None
    termination_status = "not_required"
    cleanup_complete = True

    try:
        _emit(
            lifecycle_sink,
            "started",
            {
                "pid": owned.identifiers.pid,
                "process_group_id": owned.identifiers.process_group_id,
                "job_id": owned.identifiers.job_id,
            },
        )
        output_chunks, workers = _start_pipe_workers(owned, stdin_text, lifecycle_sink)
        execution_deadline = started_monotonic + timeout_policy.execution_timeout_seconds
        while not owned.tree_has_exited():
            if stop_check is not None and (reason := stop_check()) is not None:
                stop_reason = reason
                timeout_phase = "stopped"
                break
            remaining = execution_deadline - time.monotonic()
            if remaining <= 0:
                timeout_phase = "execution"
                break
            time.sleep(min(_POLL_INTERVAL_SECONDS, remaining))

        if timeout_phase is not None:
            outcome = "timed_out"
            _emit(
                lifecycle_sink,
                "timeout_fired",
                {
                    "timeout_seconds": timeout_policy.execution_timeout_seconds,
                    "phase": timeout_phase,
                },
            )
            # Kill the tree before touching stdin from this thread. A writer may
            # be blocked while holding the buffered pipe lock if the child never
            # reads a large prompt; closing stdin first would make timeout cleanup
            # unbounded.
            _emit(lifecycle_sink, "terminate_started")
            termination_status = owned.request_termination()
            terminated = _wait_for_tree_exit(
                owned, time.monotonic() + timeout_policy.terminate_grace_seconds
            )
            _emit(lifecycle_sink, "terminate_completed", {"tree_exited": terminated})
            if terminated:
                termination_status = "graceful_terminated"
            else:
                timeout_phase = "terminate_grace"
                _emit(lifecycle_sink, "force_kill_started")
                termination_status = owned.force_kill()
                killed = _wait_for_tree_exit(
                    owned, time.monotonic() + timeout_policy.kill_grace_seconds
                )
                _emit(lifecycle_sink, "force_kill_completed", {"tree_exited": killed})
                if killed:
                    termination_status = "force_killed"
                else:
                    outcome = "cleanup_timed_out"
                    timeout_phase = "force_kill_grace"
                    termination_status = "cleanup_incomplete"
                    cleanup_complete = False

        _emit(lifecycle_sink, "pipe_drain_started")
        pipes_drained = _drain_workers(owned, workers, timeout_policy.pipe_drain_grace_seconds)
        if pipes_drained:
            _emit(lifecycle_sink, "pipe_drain_completed")
        else:
            outcome = "cleanup_timed_out"
            timeout_phase = "pipe_drain"
            termination_status = "cleanup_incomplete"
            cleanup_complete = False
            _emit(lifecycle_sink, "pipe_drain_timed_out")

        result = _result(
            argv=argv,
            owned=owned,
            output_chunks=output_chunks,
            outcome=outcome,
            timeout_phase=timeout_phase,
            termination_status=termination_status,
            cleanup_complete=cleanup_complete,
        )
        if not cleanup_complete:
            raise SubprocessCleanupTimeoutError(
                "Subprocess process-tree cleanup exceeded its bounded grace periods",
                result,
            )
        if stop_reason is not None:
            raise SubprocessStoppedError(result, stop_reason)
        if timeout_phase is not None:
            raise SubprocessExecutionTimeoutError(
                f"Subprocess timed out after {timeout_policy.execution_timeout_seconds} seconds",
                result,
            )
        return result
    finally:
        # Closing buffered pipes from another thread can itself wait on an internal
        # lock. If draining exceeded its bound, transfer cleanup to a daemon reaper
        # after closing the authoritative Job Object kill boundary.
        if workers and any(worker.is_alive() for worker in workers):
            _start_async_reaper(owned, workers)
        else:
            owned.close()

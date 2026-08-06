from __future__ import annotations

import ctypes
import inspect
import json
import math
import multiprocessing
import os
import queue
import signal
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

EventSink = Callable[[dict[str, Any]], None]

_PROBE_EXPECTED = {"ok": True, "probe": "claude_cli_self_check"}
_PROBE_PROMPT = (
    "Do not read a repository, inspect files, call tools, use MCP, or start subagents. "
    "Return exactly this JSON object and no markdown or explanation: "
    '{"ok":true,"probe":"claude_cli_self_check"}'
)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _safe_value(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _safe_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_value(item) for item in value]
    return str(value)


def _emit(sink: EventSink | None, event: str, **fields: Any) -> dict[str, Any]:
    payload = {"timestamp": _utc_now(), "event": event, **_safe_value(fields)}
    if sink is not None:
        sink(payload)
    return payload


def _exception_evidence(exc: Exception) -> dict[str, Any]:
    attempts = getattr(exc, "attempt_evidence", ())
    return {
        "exception_type": f"{type(exc).__module__}.{type(exc).__name__}",
        "message": str(exc),
        "attempt_evidence": [
            _safe_value(asdict(attempt) if is_dataclass(attempt) else attempt) for attempt in attempts
        ],
    }


def _result_evidence(result: Any) -> dict[str, Any]:
    return {
        "argv": list(getattr(result, "argv", ())),
        "returncode": getattr(result, "returncode", None),
        "duration_ms": getattr(result, "duration_ms", None),
        "stdout": getattr(result, "stdout", ""),
        "stderr": getattr(result, "stderr", ""),
        "started_at": getattr(result, "started_at", None),
        "finished_at": getattr(result, "finished_at", None),
    }


def _runner_event_adapter(send: Callable[[dict[str, Any]], None]) -> Callable[..., None]:
    def event_sink(*args: Any, **kwargs: Any) -> None:
        if len(args) == 1 and isinstance(args[0], Mapping):
            detail = dict(args[0])
        elif args and isinstance(args[0], str):
            detail = {"attempt_id": args[0]}
            if len(args) > 1:
                event = args[1]
                detail["runner_event"] = getattr(event, "name", type(event).__name__)
                detail["event_detail"] = {
                    key: getattr(event, key)
                    for key in (
                        "sequence",
                        "name",
                        "observed_at",
                        "elapsed_ms",
                        "observation",
                        "details",
                    )
                    if hasattr(event, key)
                }
            detail.update(kwargs)
        else:
            detail = {"args": list(args), **kwargs}
        send({"timestamp": _utc_now(), "event": "runner_event", "detail": _safe_value(detail)})

    return event_sink


def _invoke_production_runner(
    *,
    command: tuple[str, ...],
    prompt: str,
    cwd: Path,
    timeout_seconds: int,
    send: Callable[[dict[str, Any]], None],
    role_attempt_number: int,
) -> Any:
    # Imported only inside the disposable worker. This keeps diagnostics independent
    # of application repositories and permits the runner API to evolve separately.
    from requirement_planning.adapters.claude_cli.runner import run_claude_cli

    parameters = inspect.signature(run_claude_cli).parameters
    optional: dict[str, Any] = {
        "event_sink": _runner_event_adapter(send),
        "role_attempt_number": role_attempt_number,
        "physical_attempt_start": role_attempt_number,
    }
    supported = {key: value for key, value in optional.items() if key in parameters}
    return run_claude_cli(command, prompt, cwd, timeout_seconds, **supported)


def _extract_probe_value(stdout: str) -> tuple[dict[str, Any] | None, str]:
    try:
        outer = json.loads(stdout)
    except (TypeError, json.JSONDecodeError):
        return None, "runner stdout is not JSON"

    candidates: list[Any] = [outer]
    if isinstance(outer, Mapping):
        candidates.extend(outer.get(key) for key in ("result", "content", "output"))

    for candidate in candidates:
        if isinstance(candidate, Mapping) and dict(candidate) == _PROBE_EXPECTED:
            return dict(candidate), "exact structured probe found"
        if isinstance(candidate, str):
            try:
                decoded = json.loads(candidate.strip())
            except json.JSONDecodeError:
                continue
            if isinstance(decoded, Mapping) and dict(decoded) == _PROBE_EXPECTED:
                return dict(decoded), "exact structured probe found in CLI result"
    return None, "expected structured probe was not found"


def _worker_main(
    event_queue: Any,
    start_gate: Any,
    command: tuple[str, ...],
    timeout_seconds: int,
) -> None:
    def send(payload: dict[str, Any]) -> None:
        event_queue.put(("event", payload))

    evidence: dict[str, Any] = {"worker_pid": os.getpid(), "checks": []}
    try:
        send({"timestamp": _utc_now(), "event": "worker_started", "pid": os.getpid()})
        if not start_gate.wait(timeout=10):
            raise RuntimeError("diagnostic worker start gate timed out")
        with TemporaryDirectory(prefix="claude-cli-self-check-") as raw_cwd:
            cwd = Path(raw_cwd)
            evidence["temporary_cwd"] = raw_cwd
            send(
                {
                    "timestamp": _utc_now(),
                    "event": "temporary_directory_created",
                    "cwd": raw_cwd,
                }
            )

            version_timeout = max(1, min(10, timeout_seconds))
            version_command = (command[0], "--version")
            send(
                {
                    "timestamp": _utc_now(),
                    "event": "check_started",
                    "check": "version",
                    "command": list(version_command),
                    "timeout_seconds": version_timeout,
                }
            )
            try:
                version_result = _invoke_production_runner(
                    command=version_command,
                    prompt="",
                    cwd=cwd,
                    timeout_seconds=version_timeout,
                    send=send,
                    role_attempt_number=1,
                )
                version_evidence = {
                    "check": "version",
                    "outcome": "passed",
                    **_result_evidence(version_result),
                }
            except Exception as exc:
                version_evidence = {
                    "check": "version",
                    "outcome": "failed",
                    **_exception_evidence(exc),
                }
            evidence["checks"].append(version_evidence)
            send(
                {
                    "timestamp": _utc_now(),
                    "event": "check_finished",
                    **version_evidence,
                }
            )

            if version_evidence["outcome"] == "passed":
                send(
                    {
                        "timestamp": _utc_now(),
                        "event": "check_started",
                        "check": "structured_probe",
                        "command": list(command),
                        "timeout_seconds": timeout_seconds,
                    }
                )
                try:
                    probe_result = _invoke_production_runner(
                        command=command,
                        prompt=_PROBE_PROMPT,
                        cwd=cwd,
                        timeout_seconds=timeout_seconds,
                        send=send,
                        role_attempt_number=2,
                    )
                    probe_value, validation = _extract_probe_value(probe_result.stdout)
                    probe_evidence = {
                        "check": "structured_probe",
                        "outcome": "passed" if probe_value is not None else "failed",
                        "validation": validation,
                        "probe": probe_value,
                        **_result_evidence(probe_result),
                    }
                except Exception as exc:
                    probe_evidence = {
                        "check": "structured_probe",
                        "outcome": "failed",
                        **_exception_evidence(exc),
                    }
                evidence["checks"].append(probe_evidence)
                send(
                    {
                        "timestamp": _utc_now(),
                        "event": "check_finished",
                        **probe_evidence,
                    }
                )
            else:
                evidence["checks"].append(
                    {
                        "check": "structured_probe",
                        "outcome": "skipped",
                        "reason": "version check failed",
                    }
                )
        event_queue.put(("result", evidence))
    except BaseException as exc:
        event_queue.put(
            (
                "error",
                {
                    **evidence,
                    "exception_type": f"{type(exc).__module__}.{type(exc).__name__}",
                    "message": str(exc),
                },
            )
        )


def _windows_process_table() -> dict[int, int]:
    if os.name != "nt":
        return {}

    from ctypes import wintypes

    class ProcessEntry32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    invalid_handle = ctypes.c_void_p(-1).value
    if snapshot == invalid_handle:
        return {}
    table: dict[int, int] = {}
    entry = ProcessEntry32()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        success = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while success:
            table[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            success = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return table


def _posix_process_table() -> dict[int, int]:
    if os.name == "nt" or not Path("/proc").is_dir():
        return {}
    table: dict[int, int] = {}
    for child in Path("/proc").iterdir():
        if not child.name.isdigit():
            continue
        try:
            stat = (child / "stat").read_text(encoding="utf-8")
            closing = stat.rfind(")")
            fields = stat[closing + 2 :].split()
            table[int(child.name)] = int(fields[1])
        except (OSError, ValueError, IndexError):
            continue
    return table


def _process_table() -> dict[int, int]:
    return _windows_process_table() if os.name == "nt" else _posix_process_table()


def _descendants(root_pid: int, table: Mapping[int, int] | None = None) -> set[int]:
    parents = dict(table if table is not None else _process_table())
    found: set[int] = set()
    frontier = {root_pid}
    while frontier:
        children = {pid for pid, parent in parents.items() if parent in frontier and pid not in found}
        found.update(children)
        frontier = children
    return found


def _create_windows_kill_on_close_job(worker_pid: int) -> int | None:
    if os.name != "nt":
        return None

    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    process = None
    try:
        limits = ExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = 0x00002000
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        process = kernel32.OpenProcess(0x0001 | 0x0100 | 0x1000, False, worker_pid)
        if not process:
            raise OSError(ctypes.get_last_error(), "OpenProcess failed for diagnostic worker")
        if not kernel32.AssignProcessToJobObject(job, process):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        return int(job)
    except Exception:
        kernel32.CloseHandle(job)
        raise
    finally:
        if process:
            kernel32.CloseHandle(process)


def _terminate_windows_job(job_handle: int) -> bool:
    if os.name != "nt":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    return bool(kernel32.TerminateJobObject(job_handle, 1))


def _close_windows_handle(handle: int | None) -> None:
    if os.name != "nt" or handle is None:
        return
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(handle)


def _terminate_pid(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    if os.name != "nt":
        try:
            os.kill(pid, signal.SIGTERM)
            return True
        except (ProcessLookupError, PermissionError):
            return False

    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x0001, False, pid)
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def _cleanup_worker_tree(
    worker: multiprocessing.Process,
    observed: set[int],
    *,
    windows_job_handle: int | None = None,
) -> list[int]:
    # A Windows Job Object gives stable ownership across wrapper exits and PID reuse.
    if windows_job_handle is not None:
        terminated = sorted(_descendants(worker.pid or -1))
        _terminate_windows_job(windows_job_handle)
        worker.join(timeout=0.5)
        return terminated

    # Re-snapshot before every pass to catch grandchildren created during cleanup.
    terminated: list[int] = []
    worker_pid = worker.pid or -1
    for _ in range(3):
        table = _process_table()
        current = _descendants(worker_pid, table)
        # Revalidate every previously observed PID against the worker's current tree before
        # termination. This avoids targeting a PID that exited and was later reused.
        targets = current | {pid for pid in observed if pid in current}
        depths: dict[int, int] = {}
        for pid in targets:
            depth = 0
            parent = table.get(pid)
            while parent is not None and parent != worker_pid and depth <= len(table):
                depth += 1
                parent = table.get(parent)
            depths[pid] = depth
        for pid in sorted(targets, key=lambda value: (depths[value], value), reverse=True):
            if _terminate_pid(pid):
                terminated.append(pid)
        if worker.is_alive():
            worker.terminate()
        worker.join(timeout=0.25)
        if not worker.is_alive() and not _descendants(worker.pid or -1):
            break
    if worker.is_alive():
        worker.kill()
        worker.join(timeout=0.5)
    return sorted(set(terminated))


def _environment_diagnostics() -> dict[str, Any]:
    """Return credential/transport metadata without exposing secret values."""
    names = (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_PROFILE",
        "ANTHROPIC_BASE_URL",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
    )
    present = {name: bool(os.environ.get(name)) for name in names}
    sources = [
        name
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")
        if present[name]
    ]
    return {
        "present": present,
        "credential_sources": sources,
        "precedence_conflict": present["ANTHROPIC_API_KEY"] and (
            present["ANTHROPIC_AUTH_TOKEN"] or present["ANTHROPIC_PROFILE"]
        ),
    }


def classify_evidence(
    evidence: Mapping[str, Any] | None,
    *,
    watchdog_expired: bool = False,
    worker_exitcode: int | None = None,
    runner_events: Sequence[Mapping[str, Any]] = (),
    remaining_descendant_pids: Sequence[int] = (),
) -> dict[str, Any]:
    if watchdog_expired:
        supervisor_deadline_seen = any(
            event.get("event") == "supervisor_attempt_deadline_reached" for event in runner_events
        )
        per_attempt: dict[str, list[str]] = {}
        for event in runner_events:
            if event.get("event") != "runner_event":
                continue
            detail = event.get("detail", {})
            attempt_id = str(detail.get("attempt_id", ""))
            per_attempt.setdefault(attempt_id, []).append(str(detail.get("runner_event", "")))
        active_names = next(reversed(per_attempt.values()), [])
        if "cli_timeout_fired" in active_names and "cli_completed" not in active_names:
            classification = "post_timeout_cleanup_or_pipe_drain"
        elif "cli_started" in active_names and "cli_completed" not in active_names:
            if supervisor_deadline_seen and not remaining_descendant_pids:
                classification = "post_timeout_pipe_drain_or_cleanup"
            elif remaining_descendant_pids:
                classification = "model_api_wrapper_or_child_stall"
            else:
                classification = "pipe_drain_or_subprocess_cleanup"
        else:
            classification = "unknown"
        return {
            "status": "failed",
            "classification": classification,
            "watchdog_expired": True,
        }
    if evidence is None:
        return {
            "status": "failed",
            "classification": "worker_crashed" if worker_exitcode else "internal_error",
        }
    if evidence.get("exception_type"):
        return {"status": "failed", "classification": "internal_error"}

    checks = evidence.get("checks", [])
    failed = next(
        (check for check in checks if isinstance(check, Mapping) and check.get("outcome") == "failed"),
        None,
    )
    if failed is None:
        passed = {check.get("check") for check in checks if check.get("outcome") == "passed"}
        if {"version", "structured_probe"}.issubset(passed):
            return {"status": "passed", "classification": "healthy"}
        return {"status": "failed", "classification": "incomplete"}

    exception_type = str(failed.get("exception_type", ""))
    attempt_evidence = failed.get("attempt_evidence", ())
    if exception_type.endswith(("PlanningAgentTimeoutError", "PlanningAgentExecutionTimeoutError")):
        first_attempt = attempt_evidence[0] if attempt_evidence and isinstance(attempt_evidence[0], Mapping) else {}
        if not first_attempt.get("first_stdout_at") and not first_attempt.get("first_stderr_at"):
            classification = "unresponsive_startup"
        else:
            classification = "runner_timeout"
    elif exception_type.endswith("PlanningAgentTerminationTimeoutError"):
        classification = "post_timeout_cleanup_or_pipe_drain"
    elif exception_type.endswith("PlanningAgentUnavailableError"):
        classification = "cli_unavailable"
    elif exception_type.endswith("PlanningAgentInvalidOutputError") or failed.get("validation"):
        classification = "invalid_output"
    elif exception_type.endswith("PlanningAgentError"):
        message = str(failed.get("message", "")).lower()
        if any(marker in message for marker in ("authentication", "unauthorized", "invalid api key", "401")):
            classification = "auth_failed"
        elif any(marker in message for marker in ("proxy", "connect", "network", "502", "503")):
            classification = "proxy_or_transport_failed"
        else:
            classification = "cli_error"
    else:
        classification = "internal_error"
    return {"status": "failed", "classification": classification, "failed_check": failed.get("check")}


def run_self_check(
    *,
    command: Sequence[str] = (
        "claude",
        "-p",
        "--input-format",
        "text",
        "--output-format",
        "json",
    ),
    timeout_seconds: int = 60,
    grace_seconds: float = 2.0,
    tolerance_seconds: float = 1.0,
    event_sink: EventSink | None = None,
) -> dict[str, Any]:
    if not command or not all(isinstance(part, str) and part for part in command):
        raise ValueError("command must contain non-empty strings")
    durations = (float(timeout_seconds), float(grace_seconds), float(tolerance_seconds))
    if not all(math.isfinite(value) for value in durations):
        raise ValueError("timeout, grace, and tolerance must be finite")
    if timeout_seconds <= 0 or grace_seconds < 0 or tolerance_seconds < 0:
        raise ValueError("timeouts must be positive and grace/tolerance must be non-negative")

    started = time.monotonic()
    version_timeout_seconds = max(1, min(10, timeout_seconds))
    watchdog_seconds = version_timeout_seconds + timeout_seconds + grace_seconds + tolerance_seconds
    _emit(
        event_sink,
        "self_check_started",
        command=list(command),
        environment=_environment_diagnostics(),
        timeout_seconds=timeout_seconds,
        watchdog_seconds=watchdog_seconds,
    )

    context = multiprocessing.get_context("spawn")
    event_queue = context.Queue()
    start_gate = context.Event()
    worker = context.Process(
        target=_worker_main,
        args=(event_queue, start_gate, tuple(command), timeout_seconds),
        name="claude-cli-self-check-worker",
    )
    worker.start()
    windows_job_handle: int | None = None
    try:
        windows_job_handle = _create_windows_kill_on_close_job(worker.pid or -1)
    except OSError as exc:
        worker.terminate()
        worker.join(timeout=1)
        raise RuntimeError(f"failed to create isolated diagnostic process job: {exc}") from exc
    start_gate.set()
    _emit(
        event_sink,
        "worker_spawned",
        pid=worker.pid,
        windows_job_owned=windows_job_handle is not None,
    )

    evidence: dict[str, Any] | None = None
    runner_events: list[dict[str, Any]] = []
    observed: set[int] = set()
    watchdog_expired = False
    deadline = started + watchdog_seconds
    active_check: str | None = None
    active_check_deadline: float | None = None
    active_check_abort_at: float | None = None
    supervisor_timeout_emitted = False
    last_observed: set[int] = set()

    while time.monotonic() < deadline:
        descendants = _descendants(worker.pid or -1)
        observed.update(descendants)
        if descendants != last_observed:
            _emit(event_sink, "worker_descendants_observed", worker_pid=worker.pid, pids=sorted(descendants))
            last_observed = descendants
        try:
            kind, payload = event_queue.get(timeout=0.05)
        except queue.Empty:
            if not worker.is_alive():
                break
            if active_check_abort_at is not None and time.monotonic() >= active_check_abort_at:
                watchdog_expired = True
                _emit(
                    event_sink,
                    "check_cleanup_grace_expired",
                    check=active_check,
                    descendant_pids=sorted(descendants),
                )
                break
            if (
                active_check_deadline is not None
                and time.monotonic() >= active_check_deadline
                and not supervisor_timeout_emitted
            ):
                supervisor_event = _emit(
                    event_sink,
                    "supervisor_attempt_deadline_reached",
                    check=active_check,
                    descendant_pids=sorted(descendants),
                )
                runner_events.append(supervisor_event)
                supervisor_timeout_emitted = True
            continue
        if kind == "event":
            runner_events.append(payload)
            if payload.get("event") == "check_started":
                active_check = str(payload.get("check"))
                check_timeout = float(payload.get("timeout_seconds", timeout_seconds))
                active_check_deadline = time.monotonic() + check_timeout
                active_check_abort_at = active_check_deadline + grace_seconds + tolerance_seconds
                supervisor_timeout_emitted = False
            elif payload.get("event") == "check_finished":
                active_check = None
                active_check_deadline = None
                active_check_abort_at = None
            if event_sink is not None:
                event_sink(payload)
        else:
            evidence = payload
            break

    if evidence is None and worker.is_alive() and time.monotonic() >= deadline:
        watchdog_expired = True
        _emit(event_sink, "watchdog_expired", elapsed_ms=int((time.monotonic() - started) * 1000))

    remaining_before_cleanup = sorted(_descendants(worker.pid or -1))
    terminated = _cleanup_worker_tree(
        worker,
        observed,
        windows_job_handle=windows_job_handle,
    )
    if terminated or watchdog_expired:
        _emit(
            event_sink,
            "worker_cleanup_finished",
            worker_pid=worker.pid,
            terminated_descendant_pids=terminated,
            worker_exitcode=worker.exitcode,
        )
    else:
        worker.join(timeout=0.5)

    residual_descendants = sorted(_descendants(worker.pid or -1))
    _close_windows_handle(windows_job_handle)
    classification = classify_evidence(
        evidence,
        watchdog_expired=watchdog_expired,
        worker_exitcode=worker.exitcode,
        runner_events=runner_events,
        remaining_descendant_pids=remaining_before_cleanup,
    )
    if classification.get("status") == "passed" and (terminated or residual_descendants):
        classification = {
            "status": "failed",
            "classification": "cleanup_required_or_descendants_remaining",
        }
    result = {
        "schema_version": 1,
        **classification,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "watchdog_seconds": watchdog_seconds,
        "worker_exitcode": worker.exitcode,
        "evidence": evidence,
        "runner_events": runner_events,
        "observed_descendant_pids": sorted(observed),
        "remaining_descendant_pids_at_grace": remaining_before_cleanup,
        "terminated_descendant_pids": terminated,
        "residual_descendant_pids_after_cleanup": residual_descendants,
    }
    _emit(event_sink, "classification", **classification)
    _emit(event_sink, "self_check_finished", **result)
    return result

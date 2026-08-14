import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import process_runtime.process_control as process_control
from process_runtime import (
    OwnedProcessIdentifiers,
    SubprocessExecutionTimeoutError,
    SubprocessTimeoutPolicy,
    run_owned_subprocess,
)
from process_runtime.process_control import OwnedProcess

FIXTURE = Path(__file__).parent / "helpers" / "claude_cli_blocking_fixture.py"


def _command(mode: str) -> tuple[str, ...]:
    return sys.executable, str(FIXTURE), "--mode", mode


def _policy(execution: float = 0.2) -> SubprocessTimeoutPolicy:
    return SubprocessTimeoutPolicy(
        execution_timeout_seconds=execution,
        terminate_grace_seconds=0.2,
        kill_grace_seconds=0.5,
        pipe_drain_grace_seconds=0.5,
    )


def _owned_process(process) -> OwnedProcess:
    return OwnedProcess(
        process=process,
        identifiers=OwnedProcessIdentifiers(pid=123, process_group_id="123", job_id="456"),
        _job_handle=456,
    )


def test_job_tree_exit_synchronizes_root_returncode(monkeypatch):
    wait_calls = []
    process = SimpleNamespace(returncode=None)

    def wait(*, timeout):
        wait_calls.append(timeout)
        process.returncode = 23
        return process.returncode

    process.wait = wait
    monkeypatch.setattr(process_control, "_active_job_processes", lambda _handle: 0)

    assert _owned_process(process).tree_has_exited() is True
    assert wait_calls == [0]
    assert process.returncode == 23


def test_job_tree_exit_waits_for_root_exit_code(monkeypatch):
    process = SimpleNamespace(returncode=None)

    def wait(*, timeout):
        raise subprocess.TimeoutExpired("agent", timeout=timeout)

    process.wait = wait
    monkeypatch.setattr(process_control, "_active_job_processes", lambda _handle: 0)

    assert _owned_process(process).tree_has_exited() is False
    assert process.returncode is None


def test_job_tree_exit_keeps_active_descendants_authoritative(monkeypatch):
    process = SimpleNamespace(returncode=None)

    def wait(*, timeout):
        pytest.fail(f"wait should not be called while the job is active: {timeout}")

    process.wait = wait
    monkeypatch.setattr(process_control, "_active_job_processes", lambda _handle: 1)

    assert _owned_process(process).tree_has_exited() is False


def test_owned_subprocess_closes_stdin_and_drains_both_streams(tmp_path):
    result = run_owned_subprocess(
        _command("success"),
        cwd=tmp_path,
        stdin_text="PROMPT",
        timeout_policy=_policy(2),
    )

    assert result.returncode == 0
    assert result.stdout.replace("\r\n", "\n") == "prompt=PROMPT\n"
    assert result.stderr.replace("\r\n", "\n") == "diagnostic stderr\n"
    assert result.cleanup_complete is True


def test_owned_subprocess_lifecycle_callback_failures_are_observational(tmp_path):
    events = []

    def lifecycle(name, details):
        events.append((name, details))
        if name == "first_stdout":
            raise RuntimeError("diagnostic sink failed")

    result = run_owned_subprocess(
        _command("success"),
        cwd=tmp_path,
        stdin_text="PROMPT",
        timeout_policy=_policy(2),
        lifecycle_sink=lifecycle,
    )

    assert result.returncode == 0
    assert "started" in [name for name, _details in events]
    assert "first_stdout" in [name for name, _details in events]
    assert "pipe_drain_completed" in [name for name, _details in events]


def test_owned_subprocess_drains_large_stdout_and_stderr(tmp_path):
    result = run_owned_subprocess(
        _command("large-output"),
        cwd=tmp_path,
        stdin_text="PROMPT",
        timeout_policy=_policy(3),
    )

    assert len(result.stdout.rstrip("\r\n")) == 200_000
    assert len(result.stderr.strip()) == 200_000


def test_timeout_kills_descendant_holding_inherited_pipes_within_bound(tmp_path):
    started = time.monotonic()
    with pytest.raises(SubprocessExecutionTimeoutError) as error_info:
        run_owned_subprocess(
            _command("blocking-child"),
            cwd=tmp_path,
            stdin_text="PROMPT",
            timeout_policy=_policy(1.0),
        )

    assert time.monotonic() - started <= 2.8
    result = error_info.value.result
    assert "wrapper_pid=" in result.stdout
    assert result.cleanup_complete is True
    assert result.termination_status in {"graceful_terminated", "force_killed"}


def test_timeout_remains_bounded_when_child_never_reads_large_stdin(tmp_path):
    started = time.monotonic()
    with pytest.raises(SubprocessExecutionTimeoutError) as error_info:
        run_owned_subprocess(
            _command("no-stdin-read"),
            cwd=tmp_path,
            stdin_text="x" * 2_000_000,
            timeout_policy=_policy(1.0),
        )

    assert time.monotonic() - started <= 2.8
    assert "stdin-unread" in error_info.value.result.stdout
    assert error_info.value.result.cleanup_complete is True

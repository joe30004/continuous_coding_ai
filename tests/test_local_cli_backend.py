import sys
import time
from pathlib import Path

import pytest

import app.platform_nodes.agent_backends.local_cli as local_cli
from app.platform_nodes.agent_backends.base import (
    AgentBackendCleanupTimeoutError,
    AgentBackendEmptyOutputError,
    AgentBackendError,
    AgentBackendTimeoutError,
)
from app.platform_nodes.agent_backends.local_cli import LocalCliBackend
from process_runtime import (
    OwnedProcessIdentifiers,
    SubprocessCleanupTimeoutError,
    SubprocessExecutionTimeoutError,
    SubprocessRunResult,
)

FIXTURE = Path(__file__).parent / "helpers" / "claude_cli_blocking_fixture.py"


def test_local_cli_backend_timeout_kills_descendant_and_returns_within_cleanup_bound(
    tmp_path,
    monkeypatch,
):
    original_policy = local_cli.SubprocessTimeoutPolicy

    def short_policy(*, execution_timeout_seconds):
        return original_policy(
            execution_timeout_seconds=execution_timeout_seconds,
            terminate_grace_seconds=0.2,
            kill_grace_seconds=0.5,
            pipe_drain_grace_seconds=0.5,
        )

    monkeypatch.setattr(local_cli, "SubprocessTimeoutPolicy", short_policy)
    backend = LocalCliBackend(
        command=[sys.executable, str(FIXTURE), "--mode", "blocking-child", "{prompt}"],
        timeout_seconds=0.2,
        system_prompt="SYSTEM",
    )

    started = time.monotonic()
    with pytest.raises(AgentBackendTimeoutError, match="timed out after 0.2 seconds") as caught:
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    assert time.monotonic() - started <= 1.8
    diagnostics = caught.value.diagnostics
    assert diagnostics["backend_type"] == "local_cli"
    assert diagnostics["timeout_seconds"] == 0.2
    assert diagnostics["retryable"] is False
    assert diagnostics["no_output"] is False
    assert diagnostics["stalled_before_first_output"] is False
    assert diagnostics["stdout_bytes"] > 0
    assert diagnostics["stderr_bytes"] == 0
    assert diagnostics["cleanup_complete"] is True
    assert diagnostics["termination_status"]
    assert "PROMPT" not in repr(diagnostics)


def test_local_cli_backend_reports_content_free_process_lifecycle(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        local_cli,
        "log_event",
        lambda _logger, event, **fields: events.append((event, fields)),
    )
    backend = LocalCliBackend(
        command=[sys.executable, str(FIXTURE), "--mode", "success", "{prompt}"],
        timeout_seconds=2,
        system_prompt="SYSTEM-SECRET",
    )

    result = backend.generate(prompt="PROMPT-SECRET", repo_root=tmp_path)

    assert result.text == "prompt="
    names = [event for event, _fields in events]
    assert "agent.local_cli.process.started" in names
    assert "agent.local_cli.process.stdin_closed" in names
    assert "agent.local_cli.process.first_stdout" in names
    assert "agent.local_cli.process.pipe_drain_completed" in names
    assert "PROMPT-SECRET" not in repr(events)
    assert "SYSTEM-SECRET" not in repr(events)
    assert "diagnostic stderr" not in repr(events)


def test_local_cli_backend_missing_exit_code_reports_content_free_invariant(
    tmp_path,
    monkeypatch,
):
    completed = SubprocessRunResult(
        argv=("agent",),
        stdout="prompt secret output",
        stderr="token=secret-value",
        returncode=None,
        identifiers=OwnedProcessIdentifiers(pid=123, process_group_id="123", job_id="job-1"),
        outcome="success",
        timeout_phase=None,
        termination_status="not_required",
        cleanup_complete=True,
    )
    events = []
    monkeypatch.setattr(local_cli, "_run_with_executable_fallback", lambda *_args, **_kwargs: completed)
    monkeypatch.setattr(
        local_cli,
        "log_event",
        lambda _logger, event, **fields: events.append((event, fields)),
    )
    backend = LocalCliBackend(
        command=["agent"],
        timeout_seconds=2,
        system_prompt="SYSTEM-SECRET",
    )

    with pytest.raises(AgentBackendError, match="missing process exit code") as caught:
        backend.generate(prompt="PROMPT-SECRET", repo_root=tmp_path)

    assert "exit None" not in str(caught.value)
    diagnostics = caught.value.diagnostics
    assert diagnostics["failure_kind"] == "local_cli_missing_exit_code"
    assert diagnostics["exit_code"] is None
    assert diagnostics["stdout_bytes"] == len("prompt secret output")
    assert diagnostics["stderr_bytes"] == len("token=secret-value")
    assert diagnostics["cleanup_complete"] is True
    assert diagnostics["retryable"] is False
    names = [event for event, _fields in events]
    assert "agent.local_cli.runtime_invariant_failed" in names
    assert "agent.local_cli.completed" not in names
    assert "agent.local_cli.failed" not in names
    for secret in (
        "PROMPT-SECRET",
        "SYSTEM-SECRET",
        "prompt secret output",
        "token=secret-value",
    ):
        assert secret not in str(caught.value)
        assert secret not in repr(diagnostics)
        assert secret not in repr(events)


def test_local_cli_backend_nonzero_log_omits_stream_content(tmp_path, monkeypatch):
    completed = SubprocessRunResult(
        argv=("agent",),
        stdout="prompt secret output",
        stderr="token=secret-value",
        returncode=7,
        identifiers=OwnedProcessIdentifiers(pid=123, process_group_id=None, job_id="job-1"),
        outcome="exited",
        timeout_phase=None,
        termination_status="not_required",
        cleanup_complete=True,
    )
    events = []
    monkeypatch.setattr(local_cli, "_run_with_executable_fallback", lambda *_args, **_kwargs: completed)
    monkeypatch.setattr(
        local_cli,
        "log_event",
        lambda _logger, event, **fields: events.append((event, fields)),
    )
    backend = LocalCliBackend(command=["agent"], timeout_seconds=2, system_prompt="SYSTEM")

    with pytest.raises(AgentBackendError):
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    failed = next(fields for event, fields in events if event == "agent.local_cli.failed")
    assert failed["failure_source"] == "stderr"
    assert "prompt secret output" not in repr(events)
    assert "secret-value" not in repr(events)


def test_local_cli_backend_distinguishes_cleanup_timeout(tmp_path, monkeypatch):
    result = SubprocessRunResult(
        argv=("agent",),
        stdout="partial secret output",
        stderr="secret diagnostic",
        returncode=None,
        identifiers=OwnedProcessIdentifiers(pid=123, process_group_id=None, job_id="job-1"),
        outcome="cleanup_timed_out",
        timeout_phase="pipe_drain",
        termination_status="cleanup_incomplete",
        cleanup_complete=False,
    )

    def fail_cleanup(*_args, **_kwargs):
        raise SubprocessCleanupTimeoutError("cleanup failed", result)

    events = []
    monkeypatch.setattr(local_cli, "_run_with_executable_fallback", fail_cleanup)
    monkeypatch.setattr(
        local_cli,
        "log_event",
        lambda _logger, event, **fields: events.append((event, fields)),
    )
    backend = LocalCliBackend(command=["agent"], timeout_seconds=2, system_prompt="SYSTEM")

    with pytest.raises(AgentBackendCleanupTimeoutError, match="pipe_drain") as caught:
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    cleanup = next(fields for event, fields in events if event == "agent.local_cli.cleanup_timeout")
    assert cleanup["timeout_phase"] == "pipe_drain"
    assert cleanup["cleanup_complete"] is False
    assert cleanup["stdout_bytes"] == len("partial secret output")
    diagnostics = caught.value.diagnostics
    assert diagnostics["failure_kind"] == "local_cli_cleanup_timeout"
    assert diagnostics["timeout_phase"] == "pipe_drain"
    assert diagnostics["cleanup_complete"] is False
    assert diagnostics["stdout_bytes"] == len("partial secret output")
    assert diagnostics["stderr_bytes"] == len("secret diagnostic")
    assert diagnostics["retryable"] is False
    assert "partial secret output" not in repr(events)
    assert "secret diagnostic" not in repr(events)
    assert "partial secret output" not in repr(diagnostics)
    assert "secret diagnostic" not in repr(diagnostics)


def test_local_cli_backend_no_output_timeout_is_classified_non_retryable(tmp_path, monkeypatch):
    result = SubprocessRunResult(
        argv=("agent",),
        stdout="",
        stderr="",
        returncode=None,
        identifiers=OwnedProcessIdentifiers(pid=123, process_group_id=None, job_id="job-1"),
        outcome="execution_timed_out",
        timeout_phase="execution",
        termination_status="graceful_terminated",
        cleanup_complete=True,
    )

    def fail_timeout(*_args, **_kwargs):
        raise SubprocessExecutionTimeoutError("timed out", result)

    monkeypatch.setattr(local_cli, "_run_with_executable_fallback", fail_timeout)
    backend = LocalCliBackend(command=["agent"], timeout_seconds=2, system_prompt="SYSTEM")

    with pytest.raises(AgentBackendTimeoutError) as caught:
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    diagnostics = caught.value.diagnostics
    assert diagnostics["failure_kind"] == "local_cli_timeout_no_output"
    assert diagnostics["stdout_bytes"] == 0
    assert diagnostics["stderr_bytes"] == 0
    assert diagnostics["no_output"] is True
    assert diagnostics["stalled_before_first_output"] is True
    assert diagnostics["retryable"] is False


def test_local_cli_backend_empty_output_has_content_free_diagnostics(tmp_path, monkeypatch):
    completed = SubprocessRunResult(
        argv=("agent",),
        stdout="   ",
        stderr="diagnostic secret",
        returncode=0,
        identifiers=OwnedProcessIdentifiers(pid=123, process_group_id=None, job_id="job-1"),
        outcome="exited",
        timeout_phase=None,
        termination_status="not_required",
        cleanup_complete=True,
    )
    monkeypatch.setattr(local_cli, "_run_with_executable_fallback", lambda *_args, **_kwargs: completed)
    backend = LocalCliBackend(command=["agent"], timeout_seconds=2, system_prompt="SYSTEM")

    with pytest.raises(AgentBackendEmptyOutputError, match="empty output") as caught:
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    diagnostics = caught.value.diagnostics
    assert diagnostics["failure_kind"] == "local_cli_empty_output"
    assert diagnostics["exit_code"] == 0
    assert diagnostics["stdout_bytes"] == len("   ")
    assert diagnostics["stderr_bytes"] == len("diagnostic secret")
    assert diagnostics["retryable"] is False
    assert diagnostics["no_output"] is False
    assert "diagnostic secret" not in repr(diagnostics)


def test_local_cli_backend_uses_bounded_runtime_for_real_process(tmp_path):
    backend = LocalCliBackend(
        command=[sys.executable, str(FIXTURE), "--mode", "success", "{prompt}"],
        timeout_seconds=2,
        system_prompt="SYSTEM",
    )

    result = backend.generate(prompt="PROMPT", repo_root=tmp_path)

    assert result.text == "prompt="
    assert result.usage is not None
    assert result.usage.exit_code == 0

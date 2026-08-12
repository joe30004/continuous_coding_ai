import sys
import time
from pathlib import Path

import pytest

import app.platform_nodes.agent_backends.local_cli as local_cli
from app.platform_nodes.agent_backends.base import (
    AgentBackendCleanupTimeoutError,
    AgentBackendError,
    AgentBackendTimeoutError,
)
from app.platform_nodes.agent_backends.local_cli import LocalCliBackend
from process_runtime import (
    OwnedProcessIdentifiers,
    SubprocessCleanupTimeoutError,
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
    with pytest.raises(AgentBackendTimeoutError, match="timed out after 0.2 seconds"):
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    assert time.monotonic() - started <= 1.8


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

    with pytest.raises(AgentBackendCleanupTimeoutError, match="pipe_drain"):
        backend.generate(prompt="PROMPT", repo_root=tmp_path)

    cleanup = next(fields for event, fields in events if event == "agent.local_cli.cleanup_timeout")
    assert cleanup["timeout_phase"] == "pipe_drain"
    assert cleanup["cleanup_complete"] is False
    assert cleanup["stdout_bytes"] == len("partial secret output")
    assert "partial secret output" not in repr(events)
    assert "secret diagnostic" not in repr(events)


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

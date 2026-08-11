import sys
import time
from pathlib import Path

import pytest

import app.platform_nodes.agent_backends.local_cli as local_cli
from app.platform_nodes.agent_backends.base import AgentBackendTimeoutError
from app.platform_nodes.agent_backends.local_cli import LocalCliBackend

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

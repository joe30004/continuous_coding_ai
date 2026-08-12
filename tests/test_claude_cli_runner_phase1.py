from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import pytest

from requirement_planning.adapters.claude_cli import ClaudeCliTimeoutPolicy
from requirement_planning.adapters.claude_cli.runner import run_claude_cli
from requirement_planning.agents import (
    PlanningAgentCancelledError,
    PlanningAgentDeadlineExceededError,
    PlanningAgentError,
    PlanningAgentExecutionTimeoutError,
    PlanningAgentTimeoutError,
    PlanningExecutionBudget,
)

FIXTURE = Path(__file__).parent / "helpers" / "claude_cli_blocking_fixture.py"


def _command(mode: str) -> tuple[str, ...]:
    return sys.executable, str(FIXTURE), "--mode", mode


def _short_policy(execution: float = 0.2) -> ClaudeCliTimeoutPolicy:
    return ClaudeCliTimeoutPolicy(
        execution_timeout_seconds=execution,
        terminate_grace_seconds=0.2,
        kill_grace_seconds=0.5,
        pipe_drain_grace_seconds=0.5,
    )


def test_timeout_policy_rejects_invalid_values():
    with pytest.raises(ValueError):
        ClaudeCliTimeoutPolicy(execution_timeout_seconds=0)
    with pytest.raises(ValueError):
        ClaudeCliTimeoutPolicy(execution_timeout_seconds=1, kill_grace_seconds=float("inf"))
    with pytest.raises(ValueError):
        ClaudeCliTimeoutPolicy(execution_timeout_seconds=1, pipe_drain_grace_seconds=-1)


def test_runner_closes_stdin_and_reads_stdout_and_stderr(tmp_path):
    result = run_claude_cli(_command("success"), "PROMPT", tmp_path, 2)

    assert result.stdout.replace("\r\n", "\n") == "prompt=PROMPT\n"
    assert (tmp_path / "stdout.raw").read_bytes().decode().replace("\r\n", "\n") == "prompt=PROMPT\n"
    assert (tmp_path / "stderr.raw").read_bytes().decode().replace("\r\n", "\n") == "diagnostic stderr\n"
    assert result.stderr.replace("\r\n", "\n") == "diagnostic stderr\n"
    assert result.selected_attempt.pid is not None
    assert result.selected_attempt.process_started_at is not None
    assert result.selected_attempt.first_stdout_at is not None
    assert result.selected_attempt.first_stderr_at is not None
    assert result.selected_attempt.pipe_drain_started_at is not None
    assert result.selected_attempt.pipe_drain_finished_at is not None
    assert [event.name for event in result.selected_attempt.lifecycle_events] == [
        "cli_start_requested",
        "cli_started",
        "cli_stdin_closed",
        "cli_pipe_drain_started",
        "cli_pipe_drain_completed",
        "cli_completed",
    ]


def test_runner_writes_raw_streams_only_to_artifact_directory(tmp_path):
    cwd = tmp_path / "cwd"
    artifact_dir = tmp_path / "artifacts"
    cwd.mkdir()

    result = run_claude_cli(
        _command("success"),
        "PROMPT",
        cwd,
        2,
        artifact_dir=artifact_dir,
    )

    assert result.stdout.replace("\r\n", "\n") == "prompt=PROMPT\n"
    assert (artifact_dir / "stdout.raw").read_bytes().decode().replace("\r\n", "\n") == "prompt=PROMPT\n"
    assert (artifact_dir / "stderr.raw").read_bytes().decode().replace("\r\n", "\n") == "diagnostic stderr\n"
    assert not (cwd / "stdout.raw").exists()
    assert not (cwd / "stderr.raw").exists()


def test_runner_consumes_large_stdout_and_stderr_without_deadlock(tmp_path):
    result = run_claude_cli(_command("large-output"), "PROMPT", tmp_path, 3)

    assert len(result.stdout.rstrip("\r\n")) == 200_000
    assert len(result.stderr.strip()) == 200_000


def test_nonzero_exit_preserves_evidence(tmp_path):
    with pytest.raises(PlanningAgentError, match="fixture failed") as error_info:
        run_claude_cli(_command("nonzero"), "PROMPT", tmp_path, 2)

    evidence = error_info.value.attempt_evidence[0]
    assert evidence.exit_code == 7
    assert evidence.outcome == "exited_nonzero"
    assert evidence.stderr_summary.replace("\r\n", "\n") == "fixture failed\n"


def test_timeout_is_bounded_cleans_tree_and_preserves_partial_output(tmp_path):
    started = time.monotonic()
    with pytest.raises(PlanningAgentExecutionTimeoutError) as error_info:
        run_claude_cli(
            _command("partial-output"),
            "PROMPT",
            tmp_path,
            10,
            timeout_policy=_short_policy(execution=1.0),
        )
    elapsed = time.monotonic() - started

    assert elapsed <= 2.8
    assert isinstance(error_info.value, PlanningAgentTimeoutError)
    evidence = error_info.value.attempt_evidence[0]
    assert evidence.outcome == "timed_out"
    assert evidence.timeout_fired_at is not None
    assert evidence.terminate_started_at is not None
    assert evidence.terminate_finished_at is not None
    assert evidence.pipe_drain_started_at is not None
    assert evidence.pipe_drain_finished_at is not None
    assert evidence.stdout_summary.startswith("[truncated ")
    assert evidence.stderr_summary.replace("\r\n", "\n") == "token=[redacted]\n"
    assert evidence.process_group_id is not None or evidence.job_id is not None

    if os.name != "nt":
        for line in evidence.stdout_summary.splitlines():
            if line.startswith("child_pid="):
                pytest.fail("partial-output mode should not have spawned a child")


def test_whole_job_deadline_is_distinct_and_bounded(tmp_path):
    budget = PlanningExecutionBudget(0.05)
    started = time.monotonic()

    with pytest.raises(PlanningAgentDeadlineExceededError) as error_info:
        run_claude_cli(
            _command("partial-output"),
            "PROMPT",
            tmp_path,
            10,
            timeout_policy=_short_policy(execution=10),
            budget=budget,
        )

    assert time.monotonic() - started <= 1.8
    evidence = error_info.value.attempt_evidence[0]
    assert evidence.timeout_phase == "whole_job_deadline"
    assert evidence.whole_job_remaining_budget_seconds is not None
    assert evidence.configured_timeout_seconds <= 0.051
    assert "whole_job_budget_not_available" not in evidence.observation_limitations


def test_explicit_budget_cancellation_stops_running_process(tmp_path):
    budget = PlanningExecutionBudget(10)

    def cancel_budget():
        time.sleep(0.05)
        budget.cancel("cancelled by runner test")

    canceller = threading.Thread(target=cancel_budget)
    canceller.start()
    try:
        with pytest.raises(PlanningAgentCancelledError, match="cancelled by runner test") as error_info:
            run_claude_cli(
                _command("partial-output"),
                "PROMPT",
                tmp_path,
                10,
                timeout_policy=_short_policy(execution=10),
                budget=budget,
            )
    finally:
        canceller.join()

    assert error_info.value.attempt_evidence[0].timeout_phase == "cancelled"


def test_timeout_kills_descendant_holding_inherited_pipes(tmp_path):
    started = time.monotonic()
    with pytest.raises(PlanningAgentExecutionTimeoutError) as error_info:
        run_claude_cli(
            _command("blocking-child"),
            "PROMPT",
            tmp_path,
            10,
            timeout_policy=_short_policy(execution=1.0),
        )

    assert time.monotonic() - started <= 2.8
    evidence = error_info.value.attempt_evidence[0]
    assert "wrapper_pid=" in (evidence.stdout_summary or "")
    assert evidence.pipe_drain_finished_at is not None
    assert evidence.termination_status in {"graceful_terminated", "force_killed"}

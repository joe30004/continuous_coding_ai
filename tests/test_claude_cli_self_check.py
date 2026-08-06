from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from requirement_planning.adapters.claude_cli.diagnostics import (
    _descendants,
    _extract_probe_value,
    classify_evidence,
    run_self_check,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "claude_cli_self_check.py"
BLOCKING_FIXTURE = ROOT / "tests" / "helpers" / "claude_cli_blocking_fixture.py"


def test_extract_probe_value_accepts_direct_and_claude_result_envelopes():
    expected = {"ok": True, "probe": "claude_cli_self_check"}

    assert _extract_probe_value(json.dumps(expected))[0] == expected
    assert _extract_probe_value(json.dumps({"result": json.dumps(expected)}))[0] == expected
    assert _extract_probe_value("not-json") == (None, "runner stdout is not JSON")


def test_classification_is_evidence_based():
    healthy = {
        "checks": [
            {"check": "version", "outcome": "passed"},
            {"check": "structured_probe", "outcome": "passed"},
        ]
    }
    unavailable = {
        "checks": [
            {
                "check": "version",
                "outcome": "failed",
                "exception_type": "requirement_planning.agents.PlanningAgentUnavailableError",
            }
        ]
    }

    timeout_without_output = {
        "checks": [
            {
                "check": "structured_probe",
                "outcome": "failed",
                "exception_type": "requirement_planning.agents.PlanningAgentExecutionTimeoutError",
                "attempt_evidence": [
                    {"first_stdout_at": None, "first_stderr_at": None},
                ],
            }
        ]
    }

    assert classify_evidence(healthy) == {"status": "passed", "classification": "healthy"}
    assert classify_evidence(timeout_without_output)["classification"] == "unresponsive_startup"
    assert classify_evidence(unavailable) == {
        "status": "failed",
        "classification": "cli_unavailable",
        "failed_check": "version",
    }
    assert classify_evidence(None, watchdog_expired=True) == {
        "status": "failed",
        "classification": "unknown",
        "watchdog_expired": True,
    }
    timeout_events = [
        {
            "event": "runner_event",
            "detail": {"attempt_id": "attempt-1", "runner_event": "cli_started"},
        },
        {
            "event": "runner_event",
            "detail": {"attempt_id": "attempt-1", "runner_event": "cli_timeout_fired"},
        },
    ]
    assert classify_evidence(
        None,
        watchdog_expired=True,
        runner_events=timeout_events,
    )["classification"] == "post_timeout_cleanup_or_pipe_drain"


def test_descendants_are_scoped_to_selected_root():
    table = {2: 1, 3: 2, 4: 3, 5: 99, 6: 5}

    assert _descendants(1, table) == {2, 3, 4}
    assert _descendants(99, table) == {5, 6}


def test_blocking_fixture_is_bounded_and_cleans_owned_process_tree():
    result = run_self_check(
        command=(sys.executable, str(BLOCKING_FIXTURE)),
        timeout_seconds=1,
        grace_seconds=1,
        tolerance_seconds=0.5,
    )

    assert result["status"] == "failed"
    assert result["classification"] == "runner_timeout"
    assert result["elapsed_ms"] <= 5000
    assert result["residual_descendant_pids_after_cleanup"] == []
    evidence = result["evidence"]["checks"][1]["attempt_evidence"][0]
    assert evidence["outcome"] == "timed_out"
    assert evidence["termination_status"] in {"graceful_terminated", "force_killed"}
    assert evidence["pipe_drain_finished_at"] is not None
    assert not any(
        event["event"] == "supervisor_attempt_deadline_reached"
        for event in result["runner_events"]
    )


def test_script_reports_unavailable_cli_as_json_lines(tmp_path):
    missing = tmp_path / "definitely-missing-claude-cli"
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--timeout-seconds",
            "2",
            "--grace-seconds",
            "0.5",
            "--tolerance-seconds",
            "0.5",
            "--command",
            str(missing),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=False,
    )

    assert completed.returncode == 1
    assert completed.stderr == ""
    events = [json.loads(line) for line in completed.stdout.splitlines()]
    assert events[0]["event"] == "self_check_started"
    assert events[-2]["event"] == "classification"
    assert events[-2]["status"] == "failed"
    assert events[-2]["classification"] == "cli_unavailable"
    assert events[-2]["failed_check"] == "version"
    assert events[-1]["event"] == "self_check_finished"
    assert events[-1]["classification"] == "cli_unavailable"
    evidence = events[-1]["evidence"]
    assert evidence["temporary_cwd"] != str(ROOT)
    assert evidence["checks"][1] == {
        "check": "structured_probe",
        "outcome": "skipped",
        "reason": "version check failed",
    }

import os

import pytest

from requirement_planning.adapters.claude_cli.diagnostics import run_self_check

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_REAL_CLAUDE_CLI_TESTS") != "1",
    reason="set RUN_REAL_CLAUDE_CLI_TESTS=1 to run real Claude CLI diagnostics",
)


def test_real_claude_cli_returns_structured_json_with_bounded_supervision():
    timeout_seconds = 20
    grace_seconds = 5.0
    tolerance_seconds = 2.0

    result = run_self_check(
        timeout_seconds=timeout_seconds,
        grace_seconds=grace_seconds,
        tolerance_seconds=tolerance_seconds,
    )

    version_timeout_seconds = min(10, timeout_seconds)
    assert result["elapsed_ms"] <= (
        version_timeout_seconds + timeout_seconds + grace_seconds + tolerance_seconds + 2
    ) * 1000
    assert result["status"] == "passed", result
    assert result["classification"] == "healthy"
    assert result["evidence"]["checks"][0]["check"] == "version"
    assert result["evidence"]["checks"][0]["outcome"] == "passed"
    assert result["evidence"]["checks"][1]["check"] == "structured_probe"
    assert result["evidence"]["checks"][1]["outcome"] == "passed"
    assert result["terminated_descendant_pids"] == []

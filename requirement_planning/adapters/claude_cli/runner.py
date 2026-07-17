import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

from requirement_planning.agents import (
    PlanningAgentError,
    PlanningAgentInvalidOutputError,
    PlanningAgentTimeoutError,
    PlanningAgentUnavailableError,
)


@dataclass(frozen=True)
class ClaudeCliRunResult:
    argv: tuple[str, ...]
    stdout: str
    stderr: str
    returncode: int
    started_at: str
    finished_at: str
    duration_ms: int


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _candidate_commands(command: tuple[str, ...]) -> list[tuple[str, ...]]:
    if command and command[0] == "claude":
        return [command, ("claude.cmd", *command[1:])]
    return [command]


def run_claude_cli(
    command: tuple[str, ...],
    prompt: str,
    cwd: Path,
    timeout_seconds: int,
) -> ClaudeCliRunResult:
    last_error: OSError | None = None
    for candidate in _candidate_commands(command):
        started_at = _utc_now()
        started_monotonic = time.monotonic()
        try:
            completed: CompletedProcess[str] = subprocess.run(
                list(candidate),
                input=prompt,
                cwd=str(cwd),
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                check=False,
            )
        except FileNotFoundError as exc:
            last_error = exc
            continue
        except TimeoutExpired as exc:
            raise PlanningAgentTimeoutError(
                f"Claude CLI timed out after {timeout_seconds} seconds"
            ) from exc
        except OSError as exc:
            raise PlanningAgentUnavailableError(f"Claude CLI failed to start: {exc}") from exc

        finished_at = _utc_now()
        duration_ms = int((time.monotonic() - started_monotonic) * 1000)
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or f"exit {completed.returncode}").strip()
            raise PlanningAgentError(f"Claude CLI failed: {detail}")
        stdout = (completed.stdout or "").strip()
        if not stdout:
            raise PlanningAgentInvalidOutputError("Claude CLI returned empty output")
        return ClaudeCliRunResult(
            argv=tuple(candidate),
            stdout=stdout,
            stderr=completed.stderr or "",
            returncode=completed.returncode,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
        )

    raise PlanningAgentUnavailableError(f"Claude CLI executable not found: {last_error}")

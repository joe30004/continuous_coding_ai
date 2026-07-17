import subprocess
from dataclasses import dataclass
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
        )

    raise PlanningAgentUnavailableError(f"Claude CLI executable not found: {last_error}")

import subprocess
from pathlib import Path

from app.platform_nodes.agent_backends.base import (
    AgentBackendEmptyOutputError,
    AgentBackendError,
    AgentBackendTimeoutError,
    AgentPatchResponse,
    AgentTextResponse,
)

_MAX_ERROR_CHARS = 4000


def _limit_message(text: str) -> str:
    stripped = text.strip()
    if len(stripped) <= _MAX_ERROR_CHARS:
        return stripped
    return stripped[:_MAX_ERROR_CHARS] + "... [truncated]"


def _combine_system_and_user_prompt(system_prompt: str, prompt: str) -> str:
    return "\n\n".join(
        [
            "System instructions:",
            system_prompt,
            "User prompt:",
            prompt,
        ]
    )


def _candidate_commands(command: list[str]) -> list[list[str]]:
    if command and command[0] == "claude":
        return [command, ["claude.cmd", *command[1:]]]
    return [command]


def _run_with_executable_fallback(
    command: list[str],
    **kwargs,
) -> subprocess.CompletedProcess[str]:
    last_error: FileNotFoundError | None = None
    for candidate in _candidate_commands(command):
        try:
            return subprocess.run(candidate, **kwargs)
        except FileNotFoundError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise FileNotFoundError(command[0] if command else "")


class LocalCliBackend:
    def __init__(
        self,
        *,
        command: list[str],
        timeout_seconds: int,
        system_prompt: str,
    ) -> None:
        self.command = command
        self.timeout_seconds = timeout_seconds
        self.system_prompt = system_prompt

    def generate(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentTextResponse:
        full_prompt = _combine_system_and_user_prompt(self.system_prompt, prompt)
        try:
            completed = _run_with_executable_fallback(
                [*self.command, full_prompt],
                cwd=str(repo_root),
                text=True,
                capture_output=True,
                timeout=self.timeout_seconds,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise AgentBackendTimeoutError(
                f"Agent CLI timed out after {self.timeout_seconds} seconds"
            ) from exc
        except OSError as exc:
            message = _limit_message(str(exc))
            raise AgentBackendError(f"Agent CLI failed to start: {message}") from exc

        if completed.returncode != 0:
            error_text = completed.stderr.strip() or completed.stdout.strip()
            message = _limit_message(error_text) or f"exit {completed.returncode}"
            raise AgentBackendError("Agent CLI failed: " + message)

        text = completed.stdout.strip()
        if not text:
            raise AgentBackendEmptyOutputError("Agent CLI returned empty output")

        return AgentTextResponse(text=text)

    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        return self.generate(prompt=prompt, repo_root=repo_root)

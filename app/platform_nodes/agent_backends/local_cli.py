import json
import subprocess as _subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from app.observability.logging import bounded_text_tail, get_logger, log_event
from app.platform_nodes.agent_backends.base import (
    AgentBackendEmptyOutputError,
    AgentBackendError,
    AgentBackendTimeoutError,
    AgentPatchResponse,
    AgentTextResponse,
    AgentUsage,
)
from process_runtime import (
    SubprocessCleanupTimeoutError,
    SubprocessExecutionTimeoutError,
    SubprocessTimeoutPolicy,
    run_owned_subprocess,
)

_MAX_ERROR_CHARS = 4000

# Keep the module-level name as a compatibility seam for existing backend tests.
subprocess = _subprocess
_STDLIB_SUBPROCESS_RUN = _subprocess.run

logger = get_logger(__name__)


def _duration_ms(started_at: float) -> float:
    return round((time.monotonic() - started_at) * 1000, 3)


def _limit_message(text: str) -> str:
    stripped = text.strip()
    if len(stripped) <= _MAX_ERROR_CHARS:
        return stripped
    return stripped[:_MAX_ERROR_CHARS] + "... [truncated]"


def _combine_system_and_user_prompt(system_prompt: str, prompt: str) -> str:
    return "\n\n".join(
        [
            "Role and output contract:",
            system_prompt,
            "Task request:",
            prompt,
        ]
    )


def _is_claude_command(command: list[str]) -> bool:
    return bool(command) and Path(command[0]).name in {"claude", "claude.cmd"}


def _has_system_prompt_flag(command: list[str]) -> bool:
    return "--system-prompt" in command or "--append-system-prompt" in command


def _has_prompt_placeholder(command: list[str]) -> bool:
    return "{prompt}" in command or "{system_prompt}" in command


def _replace_prompt_placeholders(
    command: list[str],
    *,
    prompt: str,
    system_prompt: str,
) -> list[str]:
    return [
        part.replace("{prompt}", prompt).replace("{system_prompt}", system_prompt)
        for part in command
    ]


@dataclass(frozen=True)
class CliInvocation:
    command: list[str]
    stdin: str | None = None


def _build_invocation(
    command: list[str], *, prompt: str, system_prompt: str
) -> CliInvocation:
    if _has_prompt_placeholder(command):
        return CliInvocation(
            _replace_prompt_placeholders(
                command,
                prompt=prompt,
                system_prompt=system_prompt,
            )
        )
    if _is_claude_command(command):
        if _has_system_prompt_flag(command):
            return CliInvocation(command=[*command], stdin=prompt)
        return CliInvocation(
            command=[*command, "--append-system-prompt", system_prompt],
            stdin=prompt,
        )
    full_prompt = _combine_system_and_user_prompt(system_prompt, prompt)
    return CliInvocation([*command, full_prompt])


def _output_text(stdout: str) -> str:
    stripped = stdout.strip()
    if not stripped:
        return ""
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return stripped
    if isinstance(payload, dict) and isinstance(payload.get("result"), str):
        return payload["result"].strip()
    return stripped


def _candidate_commands(command: list[str]) -> list[list[str]]:
    if command and command[0] == "claude":
        return [command, ["claude.cmd", *command[1:]]]
    return [command]


def _run_with_executable_fallback(
    command: list[str],
    *,
    input: str | None,
    cwd: str,
    timeout: int,
    **legacy_kwargs,
):
    if subprocess.run is not _STDLIB_SUBPROCESS_RUN:
        last_error: FileNotFoundError | None = None
        for candidate in _candidate_commands(command):
            try:
                return subprocess.run(
                    candidate,
                    input=input,
                    cwd=cwd,
                    timeout=timeout,
                    **legacy_kwargs,
                )
            except FileNotFoundError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise FileNotFoundError(command[0] if command else "")
    last_error = None
    policy = SubprocessTimeoutPolicy(execution_timeout_seconds=float(timeout))
    for candidate in _candidate_commands(command):
        try:
            return run_owned_subprocess(
                tuple(candidate),
                cwd=Path(cwd),
                stdin_text=input,
                timeout_policy=policy,
            )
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
        invocation = _build_invocation(
            self.command,
            prompt=prompt,
            system_prompt=self.system_prompt,
        )
        started_at = time.monotonic()
        log_event(
            logger,
            "agent.local_cli.started",
            command=self.command,
            cwd=str(repo_root),
            timeout_seconds=self.timeout_seconds,
            stdin_provided=invocation.stdin is not None,
        )
        try:
            completed = _run_with_executable_fallback(
                invocation.command,
                input=invocation.stdin,
                cwd=str(repo_root),
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=self.timeout_seconds,
                shell=False,
                check=False,
            )
        except (
            SubprocessExecutionTimeoutError,
            SubprocessCleanupTimeoutError,
            subprocess.TimeoutExpired,
        ) as exc:
            log_event(
                logger,
                "agent.local_cli.timeout",
                level="warning",
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                duration_ms=_duration_ms(started_at),
            )
            raise AgentBackendTimeoutError(
                f"Agent CLI timed out after {self.timeout_seconds} seconds"
            ) from exc
        except OSError as exc:
            message = _limit_message(str(exc))
            log_event(
                logger,
                "agent.local_cli.start_failed",
                level="warning",
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                error_type=type(exc).__name__,
                error=message,
                duration_ms=_duration_ms(started_at),
            )
            raise AgentBackendError(f"Agent CLI failed to start: {message}") from exc
        latency_seconds = time.monotonic() - started_at
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        usage = AgentUsage(
            backend="local_cli",
            command=self.command,
            timeout_seconds=self.timeout_seconds,
            exit_code=completed.returncode,
            stdout_bytes=len(stdout.encode("utf-8")),
            stderr_bytes=len(stderr.encode("utf-8")),
            latency_seconds=latency_seconds,
        )

        log_event(
            logger,
            "agent.local_cli.completed",
            command=self.command,
            cwd=str(repo_root),
            timeout_seconds=self.timeout_seconds,
            exit_code=completed.returncode,
            stdout_bytes=usage.stdout_bytes,
            stderr_bytes=usage.stderr_bytes,
            duration_ms=round(latency_seconds * 1000, 3),
        )

        if completed.returncode != 0:
            error_text = stderr.strip() or stdout.strip()
            message = _limit_message(error_text) or f"exit {completed.returncode}"
            log_event(
                logger,
                "agent.local_cli.failed",
                level="warning",
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                exit_code=completed.returncode,
                stdout_bytes=usage.stdout_bytes,
                stderr_bytes=usage.stderr_bytes,
                failure_tail=bounded_text_tail(error_text, max_chars=_MAX_ERROR_CHARS),
                duration_ms=round(latency_seconds * 1000, 3),
            )
            raise AgentBackendError("Agent CLI failed: " + message)

        text = _output_text(stdout)
        if not text:
            log_event(
                logger,
                "agent.local_cli.empty_output",
                level="warning",
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                exit_code=completed.returncode,
                stdout_bytes=usage.stdout_bytes,
                stderr_bytes=usage.stderr_bytes,
                duration_ms=round(latency_seconds * 1000, 3),
            )
            raise AgentBackendEmptyOutputError("Agent CLI returned empty output")

        return AgentTextResponse(text=text, usage=usage)

    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        return self.generate(prompt=prompt, repo_root=repo_root)

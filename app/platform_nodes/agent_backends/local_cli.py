import json
import subprocess as _subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.observability.logging import get_logger, log_event
from app.platform_nodes.agent_backends.base import (
    AgentBackendCleanupTimeoutError,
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
    resolve_claude_command,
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
    return bool(command) and Path(command[0]).name.lower() in {"claude", "claude.cmd"}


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
    return [command]


def _run_with_executable_fallback(
    command: list[str],
    *,
    input: str | None,
    cwd: str,
    timeout: int,
    lifecycle_sink=None,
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
        resolution = resolve_claude_command(tuple(candidate))
        try:
            return run_owned_subprocess(
                resolution.command,
                cwd=Path(cwd),
                stdin_text=input,
                timeout_policy=policy,
                lifecycle_sink=lifecycle_sink,
            )
        except FileNotFoundError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise FileNotFoundError(command[0] if command else "")


def _runtime_diagnostics(result) -> dict:
    if result is None:
        return {}
    identifiers = result.identifiers
    return {
        "pid": identifiers.pid,
        "process_group_id": identifiers.process_group_id,
        "job_id": identifiers.job_id,
        "exit_code": result.returncode,
        "stdout_bytes": len(result.stdout.encode("utf-8")),
        "stderr_bytes": len(result.stderr.encode("utf-8")),
        "timeout_phase": result.timeout_phase,
        "termination_status": result.termination_status,
        "cleanup_complete": result.cleanup_complete,
    }


def _failure_diagnostics(
    *,
    command: list[str],
    cwd: Path,
    timeout_seconds: int,
    duration_ms: float,
    failure_kind: str,
    runtime: dict | None = None,
) -> dict:
    diagnostics = {
        "backend_type": "local_cli",
        "command": list(command),
        "cwd": str(cwd),
        "timeout_seconds": timeout_seconds,
        "duration_ms": duration_ms,
        "failure_kind": failure_kind,
        "retryable": False,
    }
    diagnostics.update(runtime or {})
    stdout_bytes = int(diagnostics.get("stdout_bytes") or 0)
    stderr_bytes = int(diagnostics.get("stderr_bytes") or 0)
    diagnostics["no_output"] = stdout_bytes == 0 and stderr_bytes == 0
    diagnostics["stalled_before_first_output"] = (
        failure_kind.startswith("local_cli_timeout") and diagnostics["no_output"]
    )
    if failure_kind == "local_cli_timeout" and diagnostics["no_output"]:
        diagnostics["failure_kind"] = "local_cli_timeout_no_output"
    return diagnostics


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
        call_id = str(uuid4())
        resolution = resolve_claude_command(tuple(invocation.command))

        def lifecycle(name: str, details: dict | None) -> None:
            log_event(
                logger,
                f"agent.local_cli.process.{name}",
                level="warning" if name in {"timeout_fired", "pipe_drain_timed_out"} else "debug",
                call_id=call_id,
                **(details or {}),
            )

        log_event(
            logger,
            "agent.local_cli.started",
            call_id=call_id,
            command=self.command,
            cwd=str(repo_root),
            timeout_seconds=self.timeout_seconds,
            stdin_provided=invocation.stdin is not None,
            requested_executable=resolution.requested_executable,
            resolved_executable=resolution.resolved_executable,
            resolution_mode=resolution.mode,
            resolution_changed_command=resolution.command != tuple(invocation.command),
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
                lifecycle_sink=lifecycle,
            )
        except SubprocessCleanupTimeoutError as exc:
            runtime_diagnostics = _runtime_diagnostics(exc.result)
            duration_ms = _duration_ms(started_at)
            diagnostics = _failure_diagnostics(
                command=self.command,
                cwd=repo_root,
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                failure_kind="local_cli_cleanup_timeout",
                runtime=runtime_diagnostics,
            )
            log_event(
                logger,
                "agent.local_cli.cleanup_timeout",
                level="warning",
                call_id=call_id,
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                **runtime_diagnostics,
            )
            raise AgentBackendCleanupTimeoutError(
                "Agent CLI process-tree cleanup exceeded its bounded grace periods "
                f"during {exc.result.timeout_phase or 'cleanup'}",
                diagnostics=diagnostics,
            ) from exc
        except SubprocessExecutionTimeoutError as exc:
            runtime_diagnostics = _runtime_diagnostics(exc.result)
            duration_ms = _duration_ms(started_at)
            diagnostics = _failure_diagnostics(
                command=self.command,
                cwd=repo_root,
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                failure_kind="local_cli_timeout",
                runtime=runtime_diagnostics,
            )
            log_event(
                logger,
                "agent.local_cli.timeout",
                level="warning",
                call_id=call_id,
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                **runtime_diagnostics,
            )
            raise AgentBackendTimeoutError(
                f"Agent CLI timed out after {self.timeout_seconds} seconds "
                f"(cleanup_complete={exc.result.cleanup_complete}, "
                f"termination_status={exc.result.termination_status})",
                diagnostics=diagnostics,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            duration_ms = _duration_ms(started_at)
            runtime_diagnostics = {"timeout_phase": "execution"}
            diagnostics = _failure_diagnostics(
                command=self.command,
                cwd=repo_root,
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                failure_kind="local_cli_timeout",
                runtime=runtime_diagnostics,
            )
            log_event(
                logger,
                "agent.local_cli.timeout",
                level="warning",
                call_id=call_id,
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                timeout_phase="execution",
            )
            raise AgentBackendTimeoutError(
                f"Agent CLI timed out after {self.timeout_seconds} seconds",
                diagnostics=diagnostics,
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
        if completed.returncode is None:
            duration_ms = round(latency_seconds * 1000, 3)
            runtime_diagnostics = _runtime_diagnostics(completed)
            diagnostics = _failure_diagnostics(
                command=self.command,
                cwd=repo_root,
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                failure_kind="local_cli_missing_exit_code",
                runtime=runtime_diagnostics,
            )
            log_event(
                logger,
                "agent.local_cli.runtime_invariant_failed",
                level="warning",
                call_id=call_id,
                command=self.command,
                cwd=str(repo_root),
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                **runtime_diagnostics,
            )
            raise AgentBackendError(
                "Agent CLI runtime invariant violated: missing process exit code",
                diagnostics=diagnostics,
            )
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
            failure_source = "stderr" if stderr.strip() else "stdout" if stdout.strip() else "none"
            message = f"exit {completed.returncode}"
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
                failure_source=failure_source,
                duration_ms=round(latency_seconds * 1000, 3),
            )
            raise AgentBackendError("Agent CLI failed: " + message)

        text = _output_text(stdout)
        if not text:
            duration_ms = round(latency_seconds * 1000, 3)
            diagnostics = _failure_diagnostics(
                command=self.command,
                cwd=repo_root,
                timeout_seconds=self.timeout_seconds,
                duration_ms=duration_ms,
                failure_kind="local_cli_empty_output",
                runtime={
                    "exit_code": completed.returncode,
                    "stdout_bytes": usage.stdout_bytes,
                    "stderr_bytes": usage.stderr_bytes,
                },
            )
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
                duration_ms=duration_ms,
            )
            raise AgentBackendEmptyOutputError(
                "Agent CLI returned empty output",
                diagnostics=diagnostics,
            )

        return AgentTextResponse(text=text, usage=usage)

    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        return self.generate(prompt=prompt, repo_root=repo_root)

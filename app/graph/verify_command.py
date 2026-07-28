import os
import shlex
import subprocess
import sys
from pathlib import Path
from time import perf_counter
from typing import Any

from app.config import get_settings

VERIFY_ACTIVE_ENV = "TASK_MANAGER_VERIFY_ACTIVE"


def find_project_root(start: Path | None = None) -> Path:
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent

    for path in (current, *current.parents):
        if (path / "pyproject.toml").exists():
            return path
    return Path.cwd()


def command_to_argv(command: str) -> list[str]:
    argv = shlex.split(command)
    if argv and argv[0] in {"python", "python3"}:
        return [sys.executable, *argv[1:]]
    return argv


def _stringify_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _failed_payload(
    *,
    command: str,
    argv: list[str],
    cwd: Path,
    stderr: str,
    duration_ms: float = 0.0,
    timed_out: bool = False,
) -> dict[str, Any]:
    return {
        "command": command,
        "argv": argv,
        "cwd": str(cwd),
        "stdout": "",
        "stderr": stderr,
        "exit_code": None,
        "passed": False,
        "duration_ms": duration_ms,
        "timed_out": timed_out,
    }


def run_verification_command(
    command: str | None = None,
    *,
    cwd: str | Path | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    command_text = settings.verify_command if command is None else command
    timeout = timeout_seconds if timeout_seconds is not None else settings.verify_timeout_seconds
    argv = command_to_argv(command_text)
    working_directory = Path(cwd).resolve() if cwd is not None else find_project_root()
    if not working_directory.exists() or not working_directory.is_dir():
        return _failed_payload(
            command=command_text,
            argv=argv,
            cwd=working_directory,
            stderr=f"Verification cwd is not a directory: {working_directory}",
        )
    if not argv:
        return _failed_payload(
            command=command_text,
            argv=argv,
            cwd=working_directory,
            stderr="Verification command is empty",
        )
    if os.environ.get(VERIFY_ACTIVE_ENV) == "1":
        return _failed_payload(
            command=command_text,
            argv=argv,
            cwd=working_directory,
            stderr=f"Verification command refused recursive execution because {VERIFY_ACTIVE_ENV} is already set.",
        )

    started = perf_counter()
    env = {**os.environ, VERIFY_ACTIVE_ENV: "1"}

    try:
        completed = subprocess.run(
            argv,
            cwd=str(working_directory),
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        duration_ms = round((perf_counter() - started) * 1000, 3)
        return {
            "command": command_text,
            "argv": argv,
            "cwd": str(working_directory),
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "exit_code": completed.returncode,
            "passed": completed.returncode == 0,
            "duration_ms": duration_ms,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        duration_ms = round((perf_counter() - started) * 1000, 3)
        return {
            "command": command_text,
            "argv": argv,
            "cwd": str(working_directory),
            "stdout": _stringify_output(exc.stdout),
            "stderr": _stringify_output(exc.stderr),
            "exit_code": None,
            "passed": False,
            "duration_ms": duration_ms,
            "timed_out": True,
        }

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


def run_verification_command(
    command: str | None = None,
    *,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    command_text = settings.verify_command if command is None else command
    timeout = timeout_seconds if timeout_seconds is not None else settings.verify_timeout_seconds
    argv = command_to_argv(command_text)
    cwd = find_project_root()
    if not argv:
        return {
            "command": command_text,
            "argv": argv,
            "cwd": str(cwd),
            "stdout": "",
            "stderr": "Verification command is empty",
            "exit_code": None,
            "passed": False,
            "duration_ms": 0.0,
            "timed_out": False,
        }

    started = perf_counter()
    env = {**os.environ, VERIFY_ACTIVE_ENV: "1"}

    try:
        completed = subprocess.run(
            argv,
            cwd=str(cwd),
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
            "cwd": str(cwd),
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
            "cwd": str(cwd),
            "stdout": _stringify_output(exc.stdout),
            "stderr": _stringify_output(exc.stderr),
            "exit_code": None,
            "passed": False,
            "duration_ms": duration_ms,
            "timed_out": True,
        }

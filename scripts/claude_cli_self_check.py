from __future__ import annotations

import argparse
import json
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from requirement_planning.adapters.claude_cli.diagnostics import run_self_check

DEFAULT_COMMAND = (
    "claude",
    "-p",
    "--input-format",
    "text",
    "--output-format",
    "json",
)


def _json_line(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)


def _split_command(value: str) -> tuple[str, ...]:
    if sys.platform != "win32":
        return tuple(shlex.split(value))
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL
    argc = ctypes.c_int()
    argv = shell32.CommandLineToArgvW(value, ctypes.byref(argc))
    if not argv:
        raise OSError(ctypes.get_last_error(), "CommandLineToArgvW failed")
    try:
        return tuple(argv[index] for index in range(argc.value))
    finally:
        kernel32.LocalFree(argv)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run an isolated, bounded diagnostic through the production Claude CLI runner."
    )
    parser.add_argument("--timeout-seconds", type=int, default=60)
    parser.add_argument("--grace-seconds", type=float, default=2.0)
    parser.add_argument("--tolerance-seconds", type=float, default=1.0)
    parser.add_argument(
        "--command",
        help=(
            "Claude CLI command string. Defaults to the production structured-output command; "
            "quote paths or arguments containing spaces."
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        command = _split_command(args.command) if args.command else DEFAULT_COMMAND
        result = run_self_check(
            command=command,
            timeout_seconds=args.timeout_seconds,
            grace_seconds=args.grace_seconds,
            tolerance_seconds=args.tolerance_seconds,
            event_sink=_json_line,
        )
    except (ValueError, OSError) as exc:
        _json_line(
            {
                "schema_version": 1,
                "event": "argument_error",
                "status": "failed",
                "classification": "invalid_arguments",
                "exception_type": f"{type(exc).__module__}.{type(exc).__name__}",
                "message": str(exc),
            }
        )
        return 2
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

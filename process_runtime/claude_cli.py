import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ClaudeCommandResolution:
    command: tuple[str, ...]
    requested_executable: str | None
    resolved_executable: str | None
    mode: str


def resolve_claude_command(command: tuple[str, ...]) -> ClaudeCommandResolution:
    """Resolve Claude Code without invoking the Windows batch shim."""
    requested = command[0] if command else None
    if (
        os.name != "nt"
        or not command
        or Path(command[0]).name.lower() not in {"claude", "claude.cmd"}
    ):
        return ClaudeCommandResolution(
            command=command,
            requested_executable=requested,
            resolved_executable=requested,
            mode="unchanged",
        )

    entrypoint = os.environ.get("CLAUDE_CLI_ENTRYPOINT")
    node = os.environ.get("CLAUDE_CLI_NODE") or shutil.which("node.exe") or shutil.which("node")
    wrapper = shutil.which("claude.cmd")
    requested_path = Path(command[0])
    install_roots = []
    if requested_path.parent != Path("."):
        install_roots.append(requested_path.parent)
    if wrapper:
        install_roots.append(Path(wrapper).parent)
    appdata = os.environ.get("APPDATA")
    if appdata:
        install_roots.append(Path(appdata) / "npm")
    install_roots.extend(
        [
            Path.home() / ".npm-global" / "lib",
            Path.home() / "AppData" / "Roaming" / "npm",
        ]
    )

    if not entrypoint:
        native_candidates = [
            root / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            for root in install_roots
        ]
        native = next((path for path in native_candidates if path.is_file()), None)
        if native is not None:
            resolved = (str(native), *command[1:])
            return ClaudeCommandResolution(
                command=resolved,
                requested_executable=requested,
                resolved_executable=str(native),
                mode="native_executable",
            )
        script_candidates = [
            root / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
            for root in install_roots
        ]
        entrypoint = next((str(path) for path in script_candidates if path.is_file()), None)

    if node and entrypoint and Path(entrypoint).is_file():
        resolved = (node, entrypoint, *command[1:])
        return ClaudeCommandResolution(
            command=resolved,
            requested_executable=requested,
            resolved_executable=node,
            mode="node_entrypoint",
        )

    unresolved = ("claude", *command[1:])
    return ClaudeCommandResolution(
        command=unresolved,
        requested_executable=requested,
        resolved_executable=None,
        mode="unresolved",
    )

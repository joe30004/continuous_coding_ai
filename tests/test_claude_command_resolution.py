from pathlib import Path

import process_runtime.claude_cli as claude_cli


def test_non_windows_command_is_unchanged(monkeypatch):
    monkeypatch.setattr(claude_cli.os, "name", "posix")

    resolution = claude_cli.resolve_claude_command(("claude", "-p"))

    assert resolution.command == ("claude", "-p")
    assert resolution.mode == "unchanged"


def test_windows_claude_uses_explicit_node_entrypoint(tmp_path, monkeypatch):
    entrypoint = tmp_path / "cli.js"
    entrypoint.write_text("", encoding="utf-8")
    monkeypatch.setattr(claude_cli.os, "name", "nt")
    monkeypatch.setenv("CLAUDE_CLI_ENTRYPOINT", str(entrypoint))
    monkeypatch.setenv("CLAUDE_CLI_NODE", "C:/node.exe")

    resolution = claude_cli.resolve_claude_command(("claude.cmd", "-p"))

    assert resolution.command == ("C:/node.exe", str(entrypoint), "-p")
    assert resolution.mode == "node_entrypoint"
    assert resolution.requested_executable == "claude.cmd"


def test_windows_claude_prefers_native_executable(tmp_path, monkeypatch):
    npm_root = tmp_path / "npm"
    wrapper = npm_root / "claude.cmd"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text("", encoding="utf-8")
    native = npm_root / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    native.parent.mkdir(parents=True)
    native.write_text("", encoding="utf-8")
    monkeypatch.setattr(claude_cli.os, "name", "nt")
    monkeypatch.delenv("CLAUDE_CLI_ENTRYPOINT", raising=False)
    monkeypatch.delenv("CLAUDE_CLI_NODE", raising=False)
    monkeypatch.setattr(
        claude_cli.shutil,
        "which",
        lambda executable: str(wrapper) if executable == "claude.cmd" else None,
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))

    resolution = claude_cli.resolve_claude_command(("claude", "-p"))

    assert resolution.command == (str(native), "-p")
    assert resolution.mode == "native_executable"


def test_windows_claude_uses_explicit_wrapper_install_root(tmp_path, monkeypatch):
    npm_root = tmp_path / "custom-npm"
    wrapper = npm_root / "claude.cmd"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text("", encoding="utf-8")
    entrypoint = npm_root / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
    entrypoint.parent.mkdir(parents=True)
    entrypoint.write_text("", encoding="utf-8")
    monkeypatch.setattr(claude_cli.os, "name", "nt")
    monkeypatch.delenv("CLAUDE_CLI_ENTRYPOINT", raising=False)
    monkeypatch.setenv("CLAUDE_CLI_NODE", "C:/node.exe")
    monkeypatch.setattr(claude_cli.shutil, "which", lambda _executable: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))

    resolution = claude_cli.resolve_claude_command((str(wrapper), "-p"))

    assert resolution.command == ("C:/node.exe", str(entrypoint), "-p")
    assert resolution.mode == "node_entrypoint"


def test_unresolved_windows_claude_never_returns_cmd_shim(monkeypatch):
    monkeypatch.setattr(claude_cli.os, "name", "nt")
    monkeypatch.delenv("CLAUDE_CLI_ENTRYPOINT", raising=False)
    monkeypatch.delenv("CLAUDE_CLI_NODE", raising=False)
    monkeypatch.setattr(claude_cli.shutil, "which", lambda _executable: None)

    resolution = claude_cli.resolve_claude_command(("claude.cmd", "-p"))

    assert resolution.command == ("claude", "-p")
    assert resolution.mode == "unresolved"

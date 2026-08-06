from pathlib import Path

import pytest

from requirement_planning.adapters.claude_cli.workspace import (
    PlanningWorkspaceError,
    create_planning_workspace,
)


def test_snapshot_includes_project_context_and_excludes_sensitive_content(tmp_path: Path) -> None:
    source = tmp_path / "project"
    source.mkdir()
    (source / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (source / "CLAUDE.md").write_text("Read-only project guidance\n", encoding="utf-8")
    (source / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
    (source / ".git").mkdir()
    (source / ".git" / "config").write_text("private\n", encoding="utf-8")
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "app.pyc").write_bytes(b"cache")

    workspace = create_planning_workspace(
        source_root=source,
        mode="project_aware",
        workspace_root=tmp_path / "workspaces",
    )
    try:
        assert (workspace.path / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
        assert (workspace.path / "CLAUDE.md").exists()
        assert not (workspace.path / ".env").exists()
        assert not (workspace.path / ".git").exists()
        assert not (workspace.path / "__pycache__").exists()
        assert workspace.copied_files == 2
    finally:
        workspace.cleanup()

    assert not workspace.path.exists()


def test_snapshot_rejects_missing_project(tmp_path: Path) -> None:
    with pytest.raises(PlanningWorkspaceError, match="not a directory"):
        create_planning_workspace(
            source_root=tmp_path / "missing",
            mode="project_aware",
            workspace_root=tmp_path,
        )


def test_temporary_workspace_does_not_require_project_root(tmp_path: Path) -> None:
    workspace = create_planning_workspace(
        source_root=None,
        mode="temporary",
        workspace_root=tmp_path,
    )
    assert workspace.path.exists()
    workspace.cleanup()
    assert workspace.path.exists()

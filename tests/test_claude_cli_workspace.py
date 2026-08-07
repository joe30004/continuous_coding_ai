import subprocess
from pathlib import Path

import pytest

from requirement_planning.adapters.claude_cli import workspace as workspace_module
from requirement_planning.adapters.claude_cli.workspace import (
    PlanningWorkspaceError,
    create_planning_workspace,
)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        text=True,
        capture_output=True,
        timeout=10,
        shell=False,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _init_repo(path: Path) -> str:
    path.mkdir()
    _git(path, "init")
    _git(path, "config", "user.email", "tests@example.invalid")
    _git(path, "config", "user.name", "Tests")
    (path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (path / "CLAUDE.md").write_text("Read-only project guidance\n", encoding="utf-8")
    _git(path, "add", "app.py", "CLAUDE.md")
    _git(path, "commit", "-m", "initial")
    return _git(path, "rev-parse", "HEAD")


@pytest.mark.parametrize("mode", ["project_aware", "isolated_snapshot"])
def test_git_worktree_uses_committed_head_and_records_dirty_state(
    tmp_path: Path, mode: str
) -> None:
    source = tmp_path / "project"
    revision = _init_repo(source)
    (source / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    (source / "untracked.txt").write_text("not committed\n", encoding="utf-8")
    status_before = _git(source, "status", "--porcelain")

    workspace = create_planning_workspace(
        source_root=source,
        mode=mode,
        workspace_root=tmp_path / "workspaces",
    )
    workspace_path = workspace.path

    assert workspace.source_root == source.resolve()
    assert workspace.revision == revision
    assert workspace.source_dirty is True
    assert workspace.worktree_registered is True
    assert workspace.creation_status == "created"
    assert workspace.cleanup_status == "pending"
    assert (workspace.path / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    assert not (workspace.path / "untracked.txt").exists()
    assert (workspace.path / ".git").is_file()
    assert _git(workspace.path, "rev-parse", "HEAD") == revision
    assert Path(_git(workspace.path, "rev-parse", "--show-toplevel")) == workspace.path
    assert _git(workspace.path, "branch", "--show-current") == ""

    workspace.cleanup()
    workspace.cleanup()

    assert workspace.cleaned_up is True
    assert workspace.cleanup_status == "cleaned"
    assert not workspace_path.exists()
    assert str(workspace_path) not in _git(source, "worktree", "list", "--porcelain")
    assert _git(source, "status", "--porcelain") == status_before


def test_git_worktree_rejects_project_subdirectory(tmp_path: Path) -> None:
    source = tmp_path / "project"
    _init_repo(source)
    subdirectory = source / "package"
    subdirectory.mkdir()

    with pytest.raises(PlanningWorkspaceError, match="target Git repository root"):
        create_planning_workspace(
            source_root=subdirectory,
            mode="project_aware",
            workspace_root=tmp_path / "workspaces",
        )


def test_worktree_rejects_missing_and_non_git_projects(tmp_path: Path) -> None:
    with pytest.raises(PlanningWorkspaceError, match="not a directory"):
        create_planning_workspace(
            source_root=tmp_path / "missing",
            mode="project_aware",
            workspace_root=tmp_path,
        )

    non_git = tmp_path / "not-git"
    non_git.mkdir()
    with pytest.raises(PlanningWorkspaceError) as error_info:
        create_planning_workspace(
            source_root=non_git,
            mode="isolated_snapshot",
            workspace_root=tmp_path,
        )
    assert "identify planning Git repository" in str(error_info.value)


def test_failed_partial_add_retains_registered_directory_when_remove_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "project"
    _init_repo(source)
    real_run_git = workspace_module._run_git
    original = PlanningWorkspaceError("original creation failure")
    created_path: Path | None = None

    def partial_add(args: list[str], **kwargs):
        nonlocal created_path
        if args[:3] == ["worktree", "add", "--detach"]:
            created_path = Path(args[3])
            real_run_git(args, **kwargs)
            raise original
        if args[:3] == ["worktree", "remove", "--force"]:
            return subprocess.CompletedProcess(["git", *args], 1, "", "remove failed")
        return real_run_git(args, **kwargs)

    monkeypatch.setattr(workspace_module, "_run_git", partial_add)

    try:
        with pytest.raises(PlanningWorkspaceError) as error_info:
            create_planning_workspace(
                source_root=source,
                mode="project_aware",
                workspace_root=tmp_path / "workspaces",
            )
        assert error_info.value is original
        assert created_path is not None and created_path.exists()
        registered_paths = {
            Path(line.removeprefix("worktree ")).resolve()
            for line in _git(source, "worktree", "list", "--porcelain").splitlines()
            if line.startswith("worktree ")
        }
        assert created_path.resolve() in registered_paths
    finally:
        monkeypatch.setattr(workspace_module, "_run_git", real_run_git)
        if created_path is not None:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(created_path)],
                cwd=source,
                check=False,
                capture_output=True,
            )


def test_failed_creation_preserves_original_when_residual_delete_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "project"
    _init_repo(source)
    real_run_git = workspace_module._run_git
    original = PlanningWorkspaceError("original creation failure")

    def fail_add(args: list[str], **kwargs):
        if args[:3] == ["worktree", "add", "--detach"]:
            raise original
        return real_run_git(args, **kwargs)

    def fail_rmtree(*_args, **_kwargs):
        raise OSError("token=secret residual delete failed")

    monkeypatch.setattr(workspace_module, "_run_git", fail_add)
    monkeypatch.setattr(workspace_module.shutil, "rmtree", fail_rmtree)

    with pytest.raises(PlanningWorkspaceError) as error_info:
        create_planning_workspace(
            source_root=source,
            mode="project_aware",
            workspace_root=tmp_path / "workspaces",
        )

    assert error_info.value is original
    notes = getattr(original, "__notes__", [])
    assert notes and "secret" not in " ".join(notes)


def test_cleanup_failure_is_recorded_and_retry_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "project"
    _init_repo(source)
    workspace = create_planning_workspace(
        source_root=source,
        mode="project_aware",
        workspace_root=tmp_path / "workspaces",
    )
    real_run_git = workspace_module._run_git
    calls = 0

    def fail_once(args: list[str], **kwargs):
        nonlocal calls
        if args[:3] == ["worktree", "remove", "--force"] and calls == 0:
            calls += 1
            return subprocess.CompletedProcess(
                ["git", *args],
                1,
                stdout="",
                stderr="password=hunter2 cleanup failed",
            )
        return real_run_git(args, **kwargs)

    monkeypatch.setattr(workspace_module, "_run_git", fail_once)
    workspace.cleanup()

    assert workspace.cleaned_up is False
    assert workspace.cleanup_status == "failed"
    assert workspace.cleanup_error is not None
    assert "hunter2" not in workspace.cleanup_error
    assert workspace.path.exists()

    workspace.cleanup()
    workspace.cleanup()

    assert workspace.cleaned_up is True
    assert workspace.cleanup_error is None
    assert workspace.cleanup_status == "cleaned"
    assert not workspace.path.exists()


def test_cleanup_trace_sink_failure_does_not_escape(tmp_path: Path) -> None:
    source = tmp_path / "project"
    _init_repo(source)
    workspace = create_planning_workspace(
        source_root=source,
        mode="project_aware",
        workspace_root=tmp_path / "workspaces",
    )
    workspace.add_trace_sink(lambda _message: (_ for _ in ()).throw(RuntimeError("trace failed")))

    workspace.cleanup()

    assert workspace.cleaned_up is True
    assert not workspace.path.exists()


def test_temporary_workspace_does_not_require_project_root(tmp_path: Path) -> None:
    workspace = create_planning_workspace(
        source_root=None,
        mode="temporary",
        workspace_root=tmp_path,
    )
    assert workspace.path.exists()
    assert workspace.cleanup_status == "not_required"
    workspace.cleanup()
    assert workspace.path.exists()

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from requirement_planning.agents.sensitive import redacted_summary

_GIT_TIMEOUT_SECONDS = 30.0
_GIT_WORKTREE_MODES = frozenset({"project_aware", "isolated_snapshot"})


class PlanningWorkspaceError(RuntimeError):
    """Raised when an isolated planning workspace cannot be prepared."""


@dataclass
class PlanningWorkspace:
    source_root: Path | None
    path: Path
    mode: str
    revision: str | None = None
    source_dirty: bool | None = None
    worktree_registered: bool = False
    creation_status: str = "ready"
    cleanup_error: str | None = None
    cleaned_up: bool = False
    trace_sinks: list[Any] = field(default_factory=list, repr=False)
    _path_identity: os.stat_result | None = field(default=None, repr=False)

    @property
    def cleanup_status(self) -> str:
        if self.mode == "temporary":
            return "not_required"
        if self.cleanup_error:
            return "failed"
        if self.cleaned_up:
            return "cleaned"
        return "pending"

    def add_trace_sink(self, sink: Any) -> None:
        if sink not in self.trace_sinks:
            self.trace_sinks.append(sink)

    def _trace_cleanup(self) -> None:
        message = f"workspace_cleanup_status={self.cleanup_status}"
        if self.cleanup_error:
            message += f" cleanup_error={self.cleanup_error}"
        for sink in self.trace_sinks:
            try:
                sink(message)
            except Exception:
                # Trace callbacks are observational and must never change cleanup behavior.
                continue

    def cleanup(self) -> None:
        if self.cleaned_up or self.mode == "temporary":
            return
        self.cleanup_error = None
        try:
            if self.source_root is not None and self.worktree_registered:
                result = _run_git(
                    ["worktree", "remove", "--force", str(self.path)],
                    cwd=self.source_root,
                    operation="remove planning worktree",
                    check=False,
                )
                if result.returncode == 0:
                    self.worktree_registered = False
                elif not _worktree_is_registered(self.source_root, self.path):
                    self.worktree_registered = False
                else:
                    raise PlanningWorkspaceError(
                        _git_failure_message("remove planning worktree", result)
                    )
            try:
                self.path.lstat()
            except FileNotFoundError:
                pass
            else:
                if self._path_identity is not None and not _path_is_owned(
                    self.path, self._path_identity
                ):
                    raise PlanningWorkspaceError(
                        "Planning worktree path ownership changed; residual path was retained"
                    )
                shutil.rmtree(self.path, onerror=_remove_readonly)
        except (OSError, PlanningWorkspaceError) as exc:
            self.cleanup_error = redacted_summary(str(exc))
            self._trace_cleanup()
            return
        self.cleaned_up = True
        self._trace_cleanup()


def _validate_source_root(source_root: Path | str) -> Path:
    resolved = Path(source_root).expanduser().resolve()
    if not resolved.is_dir():
        raise PlanningWorkspaceError(f"Planning project root is not a directory: {resolved}")
    return resolved


def _remove_readonly(func: object, path: str, _exc_info: object) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _git_failure_message(operation: str, result: subprocess.CompletedProcess[str]) -> str:
    detail = redacted_summary(result.stderr or result.stdout or "no Git output")
    return f"Unable to {operation} (git exit code {result.returncode}): {detail}"


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    operation: str,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            text=True,
            capture_output=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PlanningWorkspaceError(
            f"Unable to {operation}: Git timed out after {_GIT_TIMEOUT_SECONDS:g} seconds"
        ) from exc
    except (FileNotFoundError, OSError) as exc:
        raise PlanningWorkspaceError(
            f"Unable to {operation}: {redacted_summary(str(exc))}"
        ) from exc
    if check and result.returncode != 0:
        raise PlanningWorkspaceError(_git_failure_message(operation, result))
    return result


def _resolve_repository_root(source_root: Path) -> Path:
    result = _run_git(
        ["rev-parse", "--show-toplevel"],
        cwd=source_root,
        operation="identify planning Git repository",
    )
    repository_root = Path(result.stdout.strip()).expanduser().resolve()
    if not repository_root.is_dir():
        raise PlanningWorkspaceError("Git returned an invalid planning repository root")
    if repository_root != source_root:
        raise PlanningWorkspaceError(
            "Planning project root must be the target Git repository root; "
            "refusing to use an ambient parent repository"
        )
    return repository_root


def _worktree_parent(workspace_root: Path | None) -> Path:
    parent = (
        workspace_root.expanduser().resolve()
        if workspace_root is not None
        else Path(tempfile.gettempdir()).resolve() / "task-manager-planning-worktrees"
    )
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PlanningWorkspaceError(
            f"Unable to create planning worktree parent: {redacted_summary(str(exc))}"
        ) from exc
    return parent


def _reserve_worktree_path(parent: Path) -> Path:
    try:
        # Git accepts an existing empty directory. Keeping it in place preserves
        # exclusive ownership instead of reopening a remove-and-recreate race.
        return Path(tempfile.mkdtemp(prefix="planning-worktree-", dir=parent))
    except OSError as exc:
        raise PlanningWorkspaceError(
            f"Unable to reserve planning worktree path: {redacted_summary(str(exc))}"
        ) from exc


def _worktree_is_registered(source_root: Path, path: Path) -> bool:
    result = _run_git(
        ["worktree", "list", "--porcelain"],
        cwd=source_root,
        operation="inspect planning worktrees",
        check=False,
    )
    if result.returncode != 0:
        raise PlanningWorkspaceError(_git_failure_message("inspect planning worktrees", result))
    expected = os.path.normcase(str(path.resolve()))
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            candidate = os.path.normcase(str(Path(line.removeprefix("worktree ")).resolve()))
            if candidate == expected:
                return True
    return False


def _path_is_owned(path: Path, identity: os.stat_result) -> bool:
    try:
        return os.path.samestat(identity, path.lstat()) and not path.is_symlink()
    except OSError:
        return False


def _cleanup_failed_creation(
    source_root: Path,
    path: Path,
    identity: os.stat_result,
) -> list[str]:
    """Best-effort cleanup that never raises or deletes an unowned path."""
    errors: list[str] = []
    try:
        result = _run_git(
            ["worktree", "remove", "--force", str(path)],
            cwd=source_root,
            operation="remove incomplete planning worktree",
            check=False,
        )
    except Exception as exc:
        errors.append(redacted_summary(str(exc)))
        result = None

    registered: bool | None = False if result is not None and result.returncode == 0 else None
    if registered is None:
        try:
            registered = _worktree_is_registered(source_root, path)
        except Exception as exc:
            errors.append(redacted_summary(str(exc)))
            return errors
    if registered:
        if result is not None:
            errors.append(redacted_summary(_git_failure_message("remove planning worktree", result)))
        return errors

    try:
        path.lstat()
    except FileNotFoundError:
        return errors
    except OSError as exc:
        errors.append(redacted_summary(str(exc)))
        return errors
    if not _path_is_owned(path, identity):
        errors.append("Planning worktree path ownership changed; residual path was retained")
        return errors
    try:
        shutil.rmtree(path, onerror=_remove_readonly)
    except OSError as exc:
        errors.append(redacted_summary(str(exc)))
    return errors


def create_planning_workspace(
    *,
    source_root: Path | str | None,
    mode: str,
    workspace_root: Path | None,
) -> PlanningWorkspace:
    if mode == "temporary":
        path = Path(tempfile.mkdtemp(prefix="planning-workspace-", dir=workspace_root))
        return PlanningWorkspace(source_root=None, path=path, mode=mode)
    if mode not in _GIT_WORKTREE_MODES:
        raise PlanningWorkspaceError(f"Unsupported planning workspace mode: {mode}")
    if source_root is None:
        raise PlanningWorkspaceError("Git-backed planning requires a project root")

    configured_root = _validate_source_root(source_root)
    repository_root = _resolve_repository_root(configured_root)
    revision_result = _run_git(
        ["rev-parse", "HEAD"],
        cwd=repository_root,
        operation="resolve planning revision",
    )
    revision = revision_result.stdout.strip()
    if not revision:
        raise PlanningWorkspaceError("Git returned an empty planning revision")
    status_result = _run_git(
        ["status", "--porcelain", "--untracked-files=normal"],
        cwd=repository_root,
        operation="inspect planning repository state",
    )
    source_dirty = bool(status_result.stdout.strip())

    path = _reserve_worktree_path(_worktree_parent(workspace_root))
    try:
        identity = path.lstat()
    except OSError as exc:
        raise PlanningWorkspaceError(
            f"Unable to inspect reserved planning worktree path: {redacted_summary(str(exc))}"
        ) from exc
    try:
        _run_git(
            ["worktree", "add", "--detach", str(path), revision],
            cwd=repository_root,
            operation="create detached planning worktree",
        )
    except Exception as exc:
        for cleanup_error in _cleanup_failed_creation(repository_root, path, identity):
            exc.add_note(f"Planning worktree cleanup failed: {cleanup_error}")
        raise
    return PlanningWorkspace(
        source_root=repository_root,
        path=path,
        mode=mode,
        revision=revision,
        source_dirty=source_dirty,
        worktree_registered=True,
        creation_status="created",
        _path_identity=identity,
    )

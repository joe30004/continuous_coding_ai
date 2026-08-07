from __future__ import annotations

import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_IGNORED_DIRECTORIES = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        "node_modules",
        "dist",
        "build",
        ".mypy_cache",
        ".ruff_cache",
    }
)
_DEFAULT_SECRET_NAMES = frozenset({".env", ".env.local", ".env.production", ".env.development"})


class PlanningWorkspaceError(RuntimeError):
    """Raised when an isolated planning workspace cannot be prepared."""


@dataclass
class PlanningWorkspace:
    source_root: Path | None
    path: Path
    mode: str
    copied_files: int = 0
    cleanup_error: str | None = None
    cleaned_up: bool = False

    def cleanup(self) -> None:
        if self.cleaned_up or self.mode == "temporary":
            return
        try:
            shutil.rmtree(self.path, onerror=_remove_readonly)
        except FileNotFoundError:
            self.cleaned_up = True
            return
        except OSError as exc:
            self.cleanup_error = str(exc)
            return
        self.cleaned_up = True


def _validate_source_root(source_root: Path | str) -> Path:
    resolved = Path(source_root).expanduser().resolve()
    if not resolved.is_dir():
        raise PlanningWorkspaceError(f"Planning project root is not a directory: {resolved}")
    return resolved


def _ignore_names(directory: str, names: list[str]) -> set[str]:
    ignored = set()
    for name in names:
        if (
            name in _DEFAULT_IGNORED_DIRECTORIES
            or name in _DEFAULT_SECRET_NAMES
            or os.path.islink(os.path.join(directory, name))
        ):
            ignored.add(name)
    return ignored


def _remove_readonly(func: object, path: str, _exc_info: object) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _copy_snapshot(source_root: Path, destination: Path) -> int:
    try:
        shutil.copytree(
            source_root,
            destination,
            ignore=_ignore_names,
            symlinks=False,
            dirs_exist_ok=True,
        )
    except OSError as exc:
        raise PlanningWorkspaceError(f"Unable to snapshot planning project: {exc}") from exc
    return sum(1 for path in destination.rglob("*") if path.is_file())


def create_planning_workspace(
    *,
    source_root: Path | str | None,
    mode: str,
    workspace_root: Path | None,
) -> PlanningWorkspace:
    if mode == "temporary":
        path = Path(tempfile.mkdtemp(prefix="planning-workspace-", dir=workspace_root))
        return PlanningWorkspace(source_root=None, path=path, mode=mode)
    if mode not in {"project_aware", "isolated_snapshot"}:
        raise PlanningWorkspaceError(f"Unsupported planning workspace mode: {mode}")
    if source_root is None:
        raise PlanningWorkspaceError("project_aware planning requires a project root")
    root = _validate_source_root(source_root)
    if workspace_root is not None:
        workspace_root.mkdir(parents=True, exist_ok=True)
    try:
        path = Path(tempfile.mkdtemp(prefix="planning-workspace-", dir=workspace_root))
    except OSError as exc:
        raise PlanningWorkspaceError(f"Unable to create planning workspace: {exc}") from exc
    try:
        count = _copy_snapshot(root, path)
    except Exception:
        shutil.rmtree(path, onerror=_remove_readonly)
        raise
    return PlanningWorkspace(source_root=root, path=path, mode=mode, copied_files=count)

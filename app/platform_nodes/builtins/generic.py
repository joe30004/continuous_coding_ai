import difflib
import fnmatch
import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from time import perf_counter
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.graph.schemas import STAGE_STATUS_COMPLETED, STAGE_STATUS_FAILED
from app.graph.task_graph import TaskGraphState, _append_artifact, _artifact_payload, preview_field
from app.graph.verify_command import VERIFY_ACTIVE_ENV


class WriteFileConfig(BaseModel):
    path: str
    content: str | None = None
    content_ref: str | None = None

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def require_one_content_source(self) -> "WriteFileConfig":
        if (self.content is None) == (self.content_ref is None):
            raise ValueError("Exactly one of content or content_ref is required")
        return self


class WriteFilesConfig(BaseModel):
    files: list[WriteFileConfig] = Field(min_length=1)
    overwrite: bool = False

    model_config = ConfigDict(extra="forbid")


class ApplyPatchConfig(BaseModel):
    patch: str

    model_config = ConfigDict(extra="forbid")


class RunCommandConfig(BaseModel):
    argv: list[str] = Field(min_length=1)
    cwd: str | None = None
    timeout_seconds: float = Field(default=30, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class PermissionError(ValueError):
    pass


def write_files(
    state: TaskGraphState,
    config: WriteFilesConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = _project_root(state)
    permissions = runtime.get("permissions", {})
    prepared_files = []

    for file_config in config.files:
        relative_path, target_path = _resolve_project_path(repo_root, file_config.path)
        _ensure_write_allowed(relative_path, permissions)
        if target_path.exists() and not config.overwrite:
            raise PermissionError(
                "Refusing to overwrite existing file without overwrite=true: "
                f"{relative_path}"
            )
        content = _resolve_content(file_config)
        old_content = target_path.read_text(encoding="utf-8") if target_path.exists() else ""
        prepared_files.append((relative_path, target_path, old_content, content))

    diff_text = "".join(
        _diff_text(relative_path, old_content, new_content)
        for relative_path, _target_path, old_content, new_content in prepared_files
    )
    diff_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="DIFF_PREVIEW",
        name="Diff preview",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Prepared changes for {len(prepared_files)} file(s).",
            ui_title="Diff preview",
            values={
                "diff": diff_text,
                "files": [relative_path for relative_path, *_ in prepared_files],
            },
            preview_fields=[
                preview_field("Files", len(prepared_files)),
                preview_field("Diff lines", len(diff_text.splitlines())),
            ],
        ),
    )

    for _relative_path, target_path, _old_content, new_content in prepared_files:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(new_content, encoding="utf-8")

    result_state = _append_artifact(
        diff_state,
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        name="Write files result",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Wrote {len(prepared_files)} file(s).",
            ui_title="Write files result",
            values={
                "written_files": [relative_path for relative_path, *_ in prepared_files],
            },
            preview_fields=[preview_field("Written files", len(prepared_files))],
        ),
    )
    return {**result_state, "status": "SUCCEEDED"}


def apply_patch(
    state: TaskGraphState,
    config: ApplyPatchConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = _project_root(state)
    permissions = runtime.get("permissions", {})
    patch_text = _render_template(config.patch, state)
    patched_files = _parse_unified_patch(patch_text, repo_root)

    prepared_files = []
    for relative_path, patched_content in patched_files.items():
        _ensure_write_allowed(relative_path, permissions)
        _relative_path, target_path = _resolve_project_path(repo_root, relative_path)
        old_content = target_path.read_text(encoding="utf-8") if target_path.exists() else ""
        prepared_files.append((relative_path, target_path, old_content, patched_content))

    for _relative_path, target_path, _old_content, patched_content in prepared_files:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(patched_content, encoding="utf-8")

    diff_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="DIFF_PREVIEW",
        name="Patch preview",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Applied patch to {len(prepared_files)} file(s).",
            ui_title="Patch preview",
            values={
                "diff": patch_text,
                "files": [relative_path for relative_path, *_ in prepared_files],
            },
            preview_fields=[preview_field("Patched files", len(prepared_files))],
        ),
    )
    result_state = _append_artifact(
        diff_state,
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        name="Apply patch result",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Applied patch to {len(prepared_files)} file(s).",
            ui_title="Apply patch result",
            values={
                "patched_files": [relative_path for relative_path, *_ in prepared_files],
            },
            preview_fields=[preview_field("Patched files", len(prepared_files))],
        ),
    )
    return {**result_state, "status": "SUCCEEDED"}


def run_command(
    state: TaskGraphState,
    config: RunCommandConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = _project_root(state)
    permissions = runtime.get("permissions", {})
    rendered_argv = [_render_template(value, state) for value in config.argv]
    cwd_text = _render_template(config.cwd, state) if config.cwd is not None else str(repo_root)
    cwd = _resolve_cwd(repo_root, cwd_text)
    _ensure_command_allowed(rendered_argv, permissions)

    executable_argv = _normalize_executable(rendered_argv)
    started = perf_counter()
    env = {**os.environ, VERIFY_ACTIVE_ENV: "1"}
    timed_out = False
    try:
        completed = subprocess.run(
            executable_argv,
            cwd=str(cwd),
            env=env,
            text=True,
            capture_output=True,
            timeout=config.timeout_seconds,
            shell=False,
            check=False,
        )
        stdout = completed.stdout
        stderr = completed.stderr
        exit_code = completed.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = _stringify_output(exc.stdout)
        stderr = _stringify_output(exc.stderr)
        exit_code = None

    duration_ms = round((perf_counter() - started) * 1000, 3)
    passed = exit_code == 0 and not timed_out
    stage_status = STAGE_STATUS_COMPLETED if passed else STAGE_STATUS_FAILED
    payload = _artifact_payload(
        stage="VERIFY",
        stage_status=stage_status,
        summary="Command completed successfully." if passed else "Command failed.",
        ui_title="Command output",
        values={
            "command": " ".join(rendered_argv),
            "argv": rendered_argv,
            "cwd": str(cwd),
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
            "passed": passed,
            "duration_ms": duration_ms,
            "timed_out": timed_out,
        },
        preview_fields=[
            preview_field("Passed", passed),
            preview_field("Exit code", exit_code),
            preview_field("Command", " ".join(rendered_argv)),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="VERIFY",
        stage_status=stage_status,
        artifact_type="COMMAND_OUTPUT",
        name="Command output",
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED" if passed else "FAILED"}


def _project_root(state: TaskGraphState) -> Path:
    repo_path = state["project"].get("repo_path")
    if not repo_path:
        raise PermissionError("Project repo_path is required for filesystem and command nodes")
    root = Path(repo_path).resolve()
    if not root.exists() or not root.is_dir():
        raise PermissionError(f"Project repo_path is not a directory: {root}")
    return root


def _resolve_project_path(repo_root: Path, raw_path: str) -> tuple[str, Path]:
    normalized_text = str(raw_path).replace("\\", "/")
    if normalized_text == "**/*":
        return ".", repo_root
    if not raw_path or Path(raw_path).is_absolute():
        raise PermissionError(f"Project path must be relative: {raw_path}")
    if raw_path.startswith("/") or re.match(r"^[A-Za-z]:", str(raw_path)):
        raise PermissionError(f"Project path must be relative: {raw_path}")
    normalized = PurePosixPath(normalized_text)
    if ".." in normalized.parts:
        raise PermissionError(f"Project path cannot contain '..': {raw_path}")
    protected_parts = {part.lower() for part in normalized.parts}
    protected = protected_parts & {".git", ".task-manager"}
    if protected:
        name = sorted(protected)[0]
        raise PermissionError(f"Refusing to modify protected path {name}: {raw_path}")
    relative_path = normalized.as_posix()
    root = repo_root.resolve()
    target = (root / Path(*normalized.parts)).resolve()
    if not _is_relative_to(target, root):
        raise PermissionError(f"Project path escapes repo_path: {raw_path}")
    for protected_name in (".git", ".task-manager"):
        protected_root = (root / protected_name).resolve()
        if target == protected_root or _is_relative_to(target, protected_root):
            raise PermissionError(
                f"Refusing to modify protected path {protected_name} through resolved alias: "
                f"{raw_path}"
            )
    return relative_path, target


def _resolve_cwd(repo_root: Path, raw_cwd: str) -> Path:
    cwd = (
        Path(raw_cwd).resolve()
        if Path(raw_cwd).is_absolute()
        else (repo_root / raw_cwd).resolve()
    )
    if not _is_relative_to(cwd, repo_root):
        raise PermissionError(f"Command cwd escapes repo_path: {raw_cwd}")
    if not cwd.exists() or not cwd.is_dir():
        raise PermissionError(f"Command cwd is not a directory: {cwd}")
    return cwd


def _ensure_write_allowed(relative_path: str, permissions: dict[str, Any]) -> None:
    filesystem = permissions.get("filesystem", {})
    write_patterns = filesystem.get("write", [])
    write_denies = filesystem.get("write_deny", [])
    case_sensitive = bool(filesystem.get("case_sensitive", True))
    if _matches_any(relative_path, write_denies, case_sensitive=case_sensitive):
        raise PermissionError(
            "Path is denied by task execution scope: "
            f"{relative_path}"
        )
    if not write_patterns:
        raise PermissionError("Workflow does not allow filesystem writes")
    if not _matches_any(relative_path, write_patterns, case_sensitive=case_sensitive):
        raise PermissionError(
            "Path is not allowed by workflow filesystem.write permissions: "
            f"{relative_path}"
        )


def _ensure_command_allowed(argv: list[str], permissions: dict[str, Any]) -> None:
    command_allows = permissions.get("commands", {}).get("allow", [])
    if not command_allows:
        raise PermissionError("Workflow does not allow command execution")
    command = argv[0]
    normalized_command = _normalize_executable([command])[0]
    allowed = False
    for entry in command_allows:
        allowed_argv = entry.get("argv") if isinstance(entry, dict) else None
        if not allowed_argv:
            continue
        allowed_command = str(allowed_argv[0])
        normalized_allowed = _normalize_executable([allowed_command])[0]
        if command == allowed_command or normalized_command == normalized_allowed:
            allowed = True
            break
    if not allowed:
        raise PermissionError(f"Command is not allowed by workflow permissions: {command}")


def _matches_any(
    relative_path: str,
    patterns: list[str],
    *,
    case_sensitive: bool = True,
) -> bool:
    path = relative_path.replace("\\", "/")
    if not case_sensitive:
        path = path.lower()
    for pattern in patterns:
        normalized = str(pattern).replace("\\", "/")
        if not case_sensitive:
            normalized = normalized.lower()
        if normalized == "**/*":
            return True
        if fnmatch.fnmatchcase(path, normalized):
            return True
        if normalized.endswith("/**"):
            prefix = normalized[:-3].rstrip("/")
            if path == prefix or path.startswith(prefix + "/"):
                return True
    return False


def _resolve_content(file_config: WriteFileConfig) -> str:
    if file_config.content is not None:
        return file_config.content
    assert file_config.content_ref is not None
    content_ref = PurePosixPath(file_config.content_ref.replace("\\", "/"))
    if content_ref.is_absolute() or ".." in content_ref.parts:
        raise PermissionError(
            "content_ref must be a relative platform template path: "
            f"{file_config.content_ref}"
        )
    root = Path(__file__).resolve().parents[2] / "workflows"
    template_path = (root / Path(*content_ref.parts)).resolve()
    if not _is_relative_to(template_path, root) or not template_path.is_file():
        raise PermissionError(f"content_ref template not found: {file_config.content_ref}")
    return template_path.read_text(encoding="utf-8")


def _diff_text(relative_path: str, old_content: str, new_content: str) -> str:
    return "".join(
        difflib.unified_diff(
            old_content.splitlines(keepends=True),
            new_content.splitlines(keepends=True),
            fromfile=f"a/{relative_path}",
            tofile=f"b/{relative_path}",
        )
    )


@dataclass(frozen=True)
class CanonicalPatch:
    diff: str
    affected_paths: list[str]


@dataclass(frozen=True)
class WorktreeSnapshot:
    digest: str
    paths: tuple[str, ...]


def snapshot_worktree(repo_root: Path) -> WorktreeSnapshot:
    root = repo_root.resolve()
    digest = hashlib.sha256()
    paths: list[str] = []
    excluded_roots = {".git", ".task-manager"}
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        relative_path = path.relative_to(root).as_posix()
        if relative_path.split("/", 1)[0] in excluded_roots:
            continue
        paths.append(relative_path)
        digest.update(relative_path.encode("utf-8", errors="surrogatepass"))
        digest.update(b"\0")
        if path.is_symlink():
            digest.update(b"symlink\0")
            digest.update(os.readlink(path).encode("utf-8", errors="surrogatepass"))
        elif path.is_file():
            digest.update(b"file\0")
            digest.update(path.read_bytes())
        elif path.is_dir():
            digest.update(b"dir\0")
        else:
            digest.update(b"other\0")
        digest.update(b"\0")
    return WorktreeSnapshot(digest=digest.hexdigest(), paths=tuple(paths))


def canonicalize_unified_patch(patch_text: str, *, repo_root: Path | None = None) -> CanonicalPatch:
    _validate_unified_patch_syntax(patch_text)
    lines = patch_text.splitlines(keepends=True)
    output: list[str] = []
    affected_paths: list[str] = []
    index = 0
    while index < len(lines):
        if not _is_patch_file_header(lines, index):
            output.append(lines[index])
            index += 1
            continue
        old_header = lines[index]
        new_header = lines[index + 1]
        old_path = _patch_path(old_header[4:].strip())
        new_path = _patch_path(new_header[4:].strip())
        relative_path = new_path if new_path != "/dev/null" else old_path
        if relative_path != "/dev/null":
            safe_path = _validate_patch_relative_path(relative_path, repo_root)
            if safe_path not in affected_paths:
                affected_paths.append(safe_path)
        else:
            safe_path = relative_path
        output.append(f"--- {_canonical_patch_header_path(old_path, 'a')}\n")
        output.append(f"+++ {_canonical_patch_header_path(new_path, 'b')}\n")
        index += 2
    canonical = "".join(output).rstrip() + "\n"
    _validate_unified_patch_syntax(canonical)
    return CanonicalPatch(diff=canonical, affected_paths=affected_paths)


def git_worktree_diff(repo_root: Path, *, base_ref: str | None = None, include_untracked: bool = True) -> CanonicalPatch:
    root = repo_root.resolve()
    run_options = {
        "cwd": str(root),
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "capture_output": True,
        "check": False,
    }
    top_level = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        **run_options,
    )
    top_level_stdout = _stringify_output(top_level.stdout)
    top_level_stderr = _stringify_output(top_level.stderr)
    if top_level.returncode != 0:
        raise ValueError(top_level_stderr.strip() or top_level_stdout.strip() or "not a git worktree")
    git_root = Path(top_level_stdout.strip()).resolve()
    if git_root != root:
        raise ValueError(f"worktree path is not the git root: {root}")
    if include_untracked:
        add_intent = subprocess.run(
            ["git", "add", "--intent-to-add", "--all"],
            **run_options,
        )
        add_intent_stdout = _stringify_output(add_intent.stdout)
        add_intent_stderr = _stringify_output(add_intent.stderr)
        if add_intent.returncode != 0:
            raise ValueError(
                add_intent_stderr.strip()
                or add_intent_stdout.strip()
                or "git add --intent-to-add failed"
            )
    argv = [
        "git",
        "-c",
        "core.quotePath=false",
        "diff",
        "--binary",
        "--src-prefix=a/",
        "--dst-prefix=b/",
    ]
    if base_ref:
        argv.append(str(base_ref))
    completed = subprocess.run(argv, **run_options)
    stdout = _stringify_output(completed.stdout)
    stderr = _stringify_output(completed.stderr)
    if completed.returncode != 0:
        raise ValueError(stderr.strip() or stdout.strip() or "git diff failed")
    if not stdout.strip():
        raise ValueError("Worktree did not produce a diff")
    return canonicalize_unified_patch(stdout, repo_root=root)


def _canonical_patch_header_path(path: str, prefix: str) -> str:
    if path == "/dev/null":
        return "/dev/null"
    normalized = _validate_patch_relative_path(path)
    return f"{prefix}/{normalized}"


def _validate_patch_relative_path(raw_path: str, repo_root: Path | None = None) -> str:
    normalized = PurePosixPath(raw_path.replace("\\", "/"))
    if not raw_path or Path(raw_path).is_absolute() or raw_path.startswith("/"):
        raise ValueError(f"Patch path must be relative: {raw_path}")
    if ".." in normalized.parts:
        raise ValueError(f"Patch path cannot contain '..': {raw_path}")
    protected = {part.lower() for part in normalized.parts} & {".git", ".task-manager"}
    if protected:
        name = sorted(protected)[0]
        raise ValueError(f"Patch path cannot modify {name}: {raw_path}")
    relative_path = normalized.as_posix()
    if repo_root is not None:
        _resolve_project_path(repo_root, relative_path)
    return relative_path


def _parse_unified_patch(patch_text: str, repo_root: Path) -> dict[str, str]:
    patch_text = canonicalize_unified_patch(patch_text, repo_root=repo_root).diff
    lines = patch_text.splitlines(keepends=True)
    index = 0
    patched: dict[str, str] = {}
    while index < len(lines):
        if not _is_patch_file_header(lines, index):
            index += 1
            continue
        old_header = lines[index]
        new_header = lines[index + 1]
        old_path = _patch_path(old_header[4:].strip())
        relative_path = _patch_path(new_header[4:].strip())
        creates_file = old_path == "/dev/null"
        if relative_path == "/dev/null":
            relative_path = old_path
        _safe_relative_path, target_path = _resolve_project_path(repo_root, relative_path)
        if creates_file and target_path.exists():
            raise ValueError(f"Patch creates existing file: {relative_path}")
        original_lines = (
            target_path.read_text(encoding="utf-8").splitlines(keepends=True)
            if target_path.exists()
            else []
        )
        dominant_eol = _dominant_eol(original_lines)
        output_lines: list[str] = []
        source_position = 0
        index += 2
        while index < len(lines) and not _is_patch_file_header(lines, index):
            if not lines[index].startswith("@@"):
                index += 1
                continue
            hunk_header = lines[index].strip()
            old_start, old_count, _new_start, _new_count = _parse_hunk_header(lines[index])
            if old_start == 0 and old_count == 0 and original_lines:
                raise ValueError(f"Patch creates existing file: {relative_path}")
            hunk_start = max(old_start - 1, 0)
            index += 1
            hunk_lines: list[str] = []
            while (
                index < len(lines)
                and not lines[index].startswith("@@")
                and not _is_patch_file_header(lines, index)
            ):
                hunk_lines.append(lines[index])
                index += 1
            _validate_hunk_line_counts(relative_path, hunk_header, old_count, _new_count, hunk_lines)

            matched_start = _find_hunk_start(
                original_lines,
                hunk_lines,
                hunk_start,
                source_position,
                relative_path,
                hunk_header,
            )
            output_lines.extend(original_lines[source_position:matched_start])
            source_position = matched_start
            source_position = _apply_hunk_lines(
                original_lines,
                output_lines,
                hunk_lines,
                source_position,
                relative_path,
                hunk_header,
                dominant_eol,
            )
        output_lines.extend(original_lines[source_position:])
        patched[relative_path] = "".join(output_lines)
    if not patched:
        raise ValueError("Patch did not contain any file changes")
    return patched


_HUNK_HEADER_PATTERN = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _normalize_unified_patch_hunk_counts(patch_text: str) -> str:
    lines = patch_text.splitlines(keepends=True)
    index = 0
    while index < len(lines):
        if not _is_patch_file_header(lines, index):
            index += 1
            continue
        old_path = _patch_path(lines[index][4:].strip())
        relative_path = _patch_path(lines[index + 1][4:].strip())
        if relative_path == "/dev/null":
            relative_path = old_path
        index += 2
        while index < len(lines) and not _is_patch_file_header(lines, index):
            if not lines[index].startswith("@@"):
                index += 1
                continue
            header_index = index
            hunk_header = lines[index].strip()
            match = _HUNK_HEADER_PATTERN.match(lines[index])
            if match is None:
                raise ValueError(f"Invalid unified diff hunk header: {hunk_header}")
            index += 1
            hunk_lines: list[str] = []
            while (
                index < len(lines)
                and not lines[index].startswith("@@")
                and not _is_patch_file_header(lines, index)
            ):
                hunk_lines.append(lines[index])
                index += 1
            old_count, new_count = _hunk_line_counts(relative_path, hunk_header, hunk_lines)
            old_range = _format_hunk_range(int(match.group(1)), old_count, match.group(2) is not None)
            new_range = _format_hunk_range(int(match.group(3)), new_count, match.group(4) is not None)
            lines[header_index] = (
                f"@@ -{old_range} +{new_range} @@" + lines[header_index][match.end() :]
            )
    return "".join(lines)


def _format_hunk_range(start: int, count: int, count_was_explicit: bool) -> str:
    if count == 1 and not count_was_explicit:
        return str(start)
    return f"{start},{count}"


def _validate_unified_patch_syntax(patch_text: str) -> None:
    lines = patch_text.splitlines(keepends=True)
    index = 0
    file_count = 0
    while index < len(lines):
        if not _is_patch_file_header(lines, index):
            index += 1
            continue
        file_count += 1
        old_path = _patch_path(lines[index][4:].strip())
        relative_path = _patch_path(lines[index + 1][4:].strip())
        if relative_path == "/dev/null":
            relative_path = old_path
        if relative_path != "/dev/null":
            _validate_patch_relative_path(relative_path)
        index += 2
        hunk_count = 0
        while index < len(lines) and not _is_patch_file_header(lines, index):
            if not lines[index].startswith("@@"):
                index += 1
                continue
            hunk_header = lines[index].strip()
            _old_start, old_count, _new_start, new_count = _parse_hunk_header(lines[index])
            index += 1
            hunk_lines: list[str] = []
            while (
                index < len(lines)
                and not lines[index].startswith("@@")
                and not _is_patch_file_header(lines, index)
            ):
                hunk_lines.append(lines[index])
                index += 1
            _validate_hunk_line_counts(relative_path, hunk_header, old_count, new_count, hunk_lines)
            hunk_count += 1
        if hunk_count == 0:
            raise ValueError(f"Patch file section has no hunks: {relative_path}")
    if file_count == 0:
        raise ValueError("Patch did not contain any file changes")


def _parse_hunk_header(line: str) -> tuple[int, int, int, int]:
    hunk_header = line.strip()
    match = _HUNK_HEADER_PATTERN.match(line)
    if match is None:
        raise ValueError(f"Invalid unified diff hunk header: {hunk_header}")
    old_start = int(match.group(1))
    old_count = int(match.group(2) or "1")
    new_start = int(match.group(3))
    new_count = int(match.group(4) or "1")
    return old_start, old_count, new_start, new_count


def _hunk_line_counts(
    relative_path: str,
    hunk_header: str,
    hunk_lines: list[str],
) -> tuple[int, int]:
    actual_old_count = 0
    actual_new_count = 0
    for line in hunk_lines:
        if line.startswith(" "):
            actual_old_count += 1
            actual_new_count += 1
        elif line.startswith("-"):
            actual_old_count += 1
        elif line.startswith("+"):
            actual_new_count += 1
        elif line.startswith("\\ No newline at end of file"):
            continue
        else:
            raise ValueError(f"Unsupported patch line for {relative_path} at {hunk_header}: {line!r}")
    return actual_old_count, actual_new_count


def _validate_hunk_line_counts(
    relative_path: str,
    hunk_header: str,
    old_count: int,
    new_count: int,
    hunk_lines: list[str],
) -> None:
    actual_old_count, actual_new_count = _hunk_line_counts(
        relative_path,
        hunk_header,
        hunk_lines,
    )
    if actual_old_count != old_count or actual_new_count != new_count:
        raise ValueError(
            f"Patch hunk line count mismatch for {relative_path} at {hunk_header}: "
            f"header declares -{old_count} +{new_count}, "
            f"body has -{actual_old_count} +{actual_new_count}"
        )


def _is_patch_file_header(lines: list[str], index: int) -> bool:
    return (
        index + 1 < len(lines)
        and lines[index].startswith("--- ")
        and lines[index + 1].startswith("+++ ")
    )


def _split_eol(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    if line.endswith("\r"):
        return line[:-1], "\r"
    return line, ""


def _line_body(line: str) -> str:
    return _split_eol(line)[0]


def _dominant_eol(lines: list[str]) -> str:
    counts = {"\r\n": 0, "\n": 0, "\r": 0}
    for line in lines:
        _body, eol = _split_eol(line)
        if eol:
            counts[eol] += 1
    return max(counts, key=counts.get) if any(counts.values()) else "\n"


def _hunk_old_pattern(hunk_lines: list[str]) -> list[str]:
    pattern: list[str] = []
    for line in hunk_lines:
        if line.startswith((" ", "-")):
            pattern.append(_line_body(line[1:]))
    return pattern


def _find_hunk_start(
    original_lines: list[str],
    hunk_lines: list[str],
    hunk_start: int,
    source_position: int,
    relative_path: str,
    hunk_header: str,
) -> int:
    pattern = _hunk_old_pattern(hunk_lines)
    if not pattern:
        if hunk_start < source_position:
            raise ValueError(f"Overlapping patch hunk for {relative_path} at {hunk_header}")
        return hunk_start
    if _old_pattern_matches(original_lines, pattern, hunk_start):
        if hunk_start < source_position:
            raise ValueError(f"Overlapping patch hunk for {relative_path} at {hunk_header}")
        return hunk_start

    candidates = [
        position
        for position in range(source_position, len(original_lines) - len(pattern) + 1)
        if _old_pattern_matches(original_lines, pattern, position)
    ]
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        raise ValueError(
            f"Patch hunk is ambiguous for {relative_path} at {hunk_header}: "
            f"matched {len(candidates)} locations"
        )
    return max(hunk_start, source_position)


def _old_pattern_matches(original_lines: list[str], pattern: list[str], position: int) -> bool:
    if position < 0 or position + len(pattern) > len(original_lines):
        return False
    return all(_line_body(original_lines[position + offset]) == expected for offset, expected in enumerate(pattern))


def _apply_hunk_lines(
    original_lines: list[str],
    output_lines: list[str],
    hunk_lines: list[str],
    source_position: int,
    relative_path: str,
    hunk_header: str,
    dominant_eol: str,
) -> int:
    previous_output_kind: str | None = None
    for line in hunk_lines:
        if line.startswith(" "):
            expected = _line_body(line[1:])
            if source_position >= len(original_lines) or _line_body(original_lines[source_position]) != expected:
                raise ValueError(
                    _patch_mismatch_message(
                        "context",
                        relative_path,
                        hunk_header,
                        source_position,
                        expected,
                        original_lines,
                    )
                )
            output_lines.append(original_lines[source_position])
            source_position += 1
            previous_output_kind = "context"
        elif line.startswith("-"):
            expected = _line_body(line[1:])
            if source_position >= len(original_lines) or _line_body(original_lines[source_position]) != expected:
                raise ValueError(
                    _patch_mismatch_message(
                        "removal",
                        relative_path,
                        hunk_header,
                        source_position,
                        expected,
                        original_lines,
                    )
                )
            source_position += 1
            previous_output_kind = "remove"
        elif line.startswith("+"):
            body, eol = _split_eol(line[1:])
            output_lines.append(body + (dominant_eol if eol else ""))
            previous_output_kind = "add"
        elif line.startswith("\\ No newline at end of file"):
            if previous_output_kind == "add" and output_lines:
                output_lines[-1] = _line_body(output_lines[-1])
        else:
            raise ValueError(f"Unsupported patch line for {relative_path} at {hunk_header}: {line!r}")
    return source_position


def _patch_mismatch_message(
    kind: str,
    relative_path: str,
    hunk_header: str,
    source_position: int,
    expected: str,
    original_lines: list[str],
) -> str:
    actual = _line_body(original_lines[source_position]) if source_position < len(original_lines) else "<EOF>"
    return (
        f"Patch {kind} does not match for {relative_path} at {hunk_header} "
        f"near line {source_position + 1}: expected {_short_preview(expected)!r}, "
        f"found {_short_preview(actual)!r}"
    )


def _short_preview(value: str, limit: int = 120) -> str:
    return value if len(value) <= limit else value[: limit - 3] + "..."


def _patch_path(raw_path: str) -> str:
    path = raw_path.split("\t", 1)[0].strip()
    if path in {"/dev/null", "dev/null"}:
        return "/dev/null"
    if path.startswith("a/") or path.startswith("b/"):
        path = path[2:]
    return PurePosixPath(path.replace("\\", "/")).as_posix()


def _render_template(value: str | None, state: TaskGraphState) -> str:
    if value is None:
        return ""
    replacements = {
        "task.id": state["task_id"],
        "task.title": state["title"],
        "task.description": state["description"],
        "project.repo_path": state["project"].get("repo_path", ""),
        "project.id": state["project"].get("id", ""),
        "project.name": state["project"].get("name", ""),
        "project.default_branch": state["project"].get("default_branch", ""),
        "project.base_ref": state["project"].get("base_ref", ""),
        "project.base_commit": state["project"].get("base_commit", ""),
        "project.original_default_branch": state["project"].get("original_default_branch", ""),
        "project.integration_run_id": state["project"].get("integration_run_id", ""),
        "project.work_item_id": state["project"].get("work_item_id", ""),
        "project.plan_id": state["project"].get("plan_id", ""),
        "project.work_package_id": state["project"].get("work_package_id", ""),
        "project.work_package_role": state["project"].get("work_package_role", ""),
        "project.spec_freeze_id": state["project"].get("spec_freeze_id", ""),
        "project.spec_version": state["project"].get("spec_version", ""),
    }

    def replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        if key in replacements:
            return str(replacements[key])
        if key.startswith("artifacts."):
            return str(_resolve_artifact_template(key, state))
        raise ValueError(f"Unsupported template variable: {key}")

    return re.sub(r"\{\{\s*([^}]+?)\s*\}\}", replace, value)


def _resolve_artifact_template(key: str, state: TaskGraphState) -> Any:
    parts = key.split(".")
    if len(parts) < 3:
        raise ValueError(f"Unsupported template variable: {key}")
    _prefix, node_id_or_type, *path = parts
    for artifact in reversed(state["artifacts"]):
        payload = artifact.get("payload", {})
        if not isinstance(payload, dict):
            continue
        if payload.get("node_id") != node_id_or_type and artifact.get("type") != node_id_or_type:
            continue
        if path and path[0] == "payload":
            path = path[1:]
        return _resolve_mapping_path(payload, path, key)
    raise ValueError(f"Artifact not found for template variable: {key}")


def _resolve_mapping_path(value: Any, path: list[str], key: str) -> Any:
    current = value
    for part in path:
        if not isinstance(current, dict) or part not in current:
            raise ValueError(f"Unsupported template variable: {key}")
        current = current[part]
    return current


def _normalize_executable(argv: list[str]) -> list[str]:
    if argv and argv[0] in {"python", "python3"}:
        return [sys.executable, *argv[1:]]
    return argv


def _stringify_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False

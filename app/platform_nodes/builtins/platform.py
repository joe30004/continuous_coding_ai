import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from time import perf_counter
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.graph.schemas import STAGE_STATUS_COMPLETED, STAGE_STATUS_FAILED
from app.graph.task_graph import TaskGraphState, _append_artifact, _artifact_payload, preview_field
from app.graph.verify_command import VERIFY_ACTIVE_ENV
from app.platform_nodes.builtins import generic

SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "password",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
)


class NoopConfig(BaseModel):
    message: str | None = None

    model_config = ConfigDict(extra="forbid")


class SwitchConfig(BaseModel):
    condition: str | None = None
    cases: dict[str, Any] = Field(default_factory=dict)
    default: str = "default"
    selected: str | None = None

    model_config = ConfigDict(extra="forbid")


class JoinConfig(BaseModel):
    label: str | None = None
    expected_inputs: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class MapConfig(BaseModel):
    label: str | None = None
    items: list[Any] = Field(default_factory=list)
    source: str | None = None

    model_config = ConfigDict(extra="forbid")


class SuspendConfig(BaseModel):
    reason: str | None = None

    model_config = ConfigDict(extra="forbid")


class ManualApprovalConfig(BaseModel):
    prompt: str | None = None
    approver: str | None = None
    approved: bool = False

    model_config = ConfigDict(extra="forbid")


class DebugConfig(BaseModel):
    include_artifacts: bool = True
    include_full_payloads: bool = False
    artifact_limit: int = Field(default=20, ge=0, le=100)

    model_config = ConfigDict(extra="forbid")


class HttpRequestConfig(BaseModel):
    url: str
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"] = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = None
    timeout_seconds: float = Field(default=30, gt=0, le=120)
    max_response_bytes: int = Field(default=1_048_576, gt=0, le=5_242_880)
    expected_statuses: list[int] = Field(default_factory=list)
    follow_redirects: bool = False

    model_config = ConfigDict(extra="forbid")


class GitCheckoutConfig(BaseModel):
    ref: str
    paths: list[str] = Field(min_length=1)
    cwd: str | None = None
    timeout_seconds: float = Field(default=300, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class GitWorktreeCreateConfig(BaseModel):
    branch_prefix: str = "feature"
    base_branch: str | None = None
    worktree_dir: str = ".task-manager/worktrees"
    timeout_seconds: float = Field(default=300, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class GitCommitConfig(BaseModel):
    cwd: str | None = None
    message: str
    timeout_seconds: float = Field(default=300, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class UploadArtifactConfig(BaseModel):
    path: str
    artifact_name: str | None = None
    include_content: bool = True
    max_bytes: int = Field(default=262_144, gt=0, le=1_048_576)

    model_config = ConfigDict(extra="forbid")


class DownloadArtifactConfig(BaseModel):
    path: str
    artifact_sequence: int | None = Field(default=None, gt=0)
    artifact_type: str | None = None
    artifact_name: str | None = None
    payload_field: str | None = None
    overwrite: bool = False

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def require_selector(self) -> "DownloadArtifactConfig":
        if self.artifact_sequence is None and not self.artifact_name and not self.artifact_type:
            raise ValueError("One artifact selector is required")
        return self


class CommandWrapperConfig(BaseModel):
    argv: list[str] | None = None
    cwd: str | None = None
    timeout_seconds: float = Field(default=300, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class RunTestsConfig(CommandWrapperConfig):
    pass


class RunLintConfig(CommandWrapperConfig):
    pass


class RunTypecheckConfig(CommandWrapperConfig):
    pass


def noop(state: TaskGraphState, config: NoopConfig, _runtime: dict[str, Any]) -> TaskGraphState:
    message = (
        generic._render_template(config.message, state)
        if config.message
        else "No-op checkpoint completed."
    )
    return {
        **_checkpoint(state, "NOOP_RESULT", "No-op result", message, {"message": message}),
        "status": "SUCCEEDED",
    }


def switch(state: TaskGraphState, config: SwitchConfig, _runtime: dict[str, Any]) -> TaskGraphState:
    selected = (
        generic._render_template(config.selected, state) if config.selected else config.default
    )
    values = {
        "condition": generic._render_template(config.condition, state)
        if config.condition
        else None,
        "cases": config.cases,
        "default": config.default,
        "selected": selected,
        "routing_applied": False,
    }
    next_state = _checkpoint(
        state,
        "SWITCH_RESULT",
        "Switch checkpoint",
        f"Recorded switch selection: {selected}.",
        values,
    )
    return {**next_state, "status": "SUCCEEDED"}


def join(state: TaskGraphState, config: JoinConfig, _runtime: dict[str, Any]) -> TaskGraphState:
    label = generic._render_template(config.label, state) if config.label else "Join checkpoint"
    values = {"label": label, "expected_inputs": config.expected_inputs, "fan_in_applied": False}
    next_state = _checkpoint(
        state, "JOIN_RESULT", "Join checkpoint", "Recorded join checkpoint without fan-in.", values
    )
    return {**next_state, "status": "SUCCEEDED"}


def map_items(state: TaskGraphState, config: MapConfig, _runtime: dict[str, Any]) -> TaskGraphState:
    label = generic._render_template(config.label, state) if config.label else "Map checkpoint"
    source = generic._render_template(config.source, state) if config.source else None
    values = {
        "label": label,
        "source": source,
        "items": config.items,
        "item_count": len(config.items),
        "fan_out_applied": False,
    }
    next_state = _checkpoint(
        state,
        "MAP_RESULT",
        "Map checkpoint",
        f"Recorded {len(config.items)} map item(s) without fan-out.",
        values,
    )
    return {**next_state, "status": "SUCCEEDED"}


def suspend(
    state: TaskGraphState, config: SuspendConfig, _runtime: dict[str, Any]
) -> TaskGraphState:
    reason = (
        generic._render_template(config.reason, state) if config.reason else "Suspend requested."
    )
    values = {"reason": reason, "resume_supported": False, "blocking": False}
    next_state = _checkpoint(
        state,
        "SUSPEND_REQUEST",
        "Suspend request",
        "Recorded suspend request without pausing execution.",
        values,
    )
    return {**next_state, "status": "SUCCEEDED"}


def manual_approval(
    state: TaskGraphState,
    config: ManualApprovalConfig,
    _runtime: dict[str, Any],
) -> TaskGraphState:
    prompt = (
        generic._render_template(config.prompt, state)
        if config.prompt
        else "Manual approval requested."
    )
    approved = config.approved is True
    status = STAGE_STATUS_COMPLETED if approved else STAGE_STATUS_FAILED
    approval_status = "approved" if approved else "requested"
    payload = _artifact_payload(
        stage="PLAN",
        stage_status=status,
        summary="Manual approval was approved."
        if approved
        else "Manual approval is required but not approved.",
        ui_title="Manual approval request",
        values={
            "prompt": prompt,
            "approver": config.approver,
            "approved": approved,
            "approval_status": approval_status,
            "blocking": False,
            "resume_supported": False,
        },
        preview_fields=[
            preview_field("Approved", approved),
            preview_field("Approver", config.approver or "Not specified"),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="PLAN",
        stage_status=status,
        artifact_type="MANUAL_APPROVAL_REQUEST",
        name="Manual approval request",
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED" if approved else "FAILED"}


def debug(state: TaskGraphState, config: DebugConfig, _runtime: dict[str, Any]) -> TaskGraphState:
    artifacts = state["artifacts"][-config.artifact_limit :] if config.include_artifacts else []
    artifact_summaries = []
    for artifact in artifacts:
        payload = artifact.get("payload", {})
        summary = {
            "sequence": artifact.get("sequence"),
            "type": artifact.get("type"),
            "name": artifact.get("name"),
            "stage": artifact.get("stage"),
            "stage_status": artifact.get("stage_status"),
            "summary": payload.get("summary") if isinstance(payload, dict) else None,
        }
        if config.include_full_payloads:
            summary["payload"] = _redact(payload)
        artifact_summaries.append(summary)
    values = {
        "task": _redact(
            {"id": state["task_id"], "title": state["title"], "description": state["description"]}
        ),
        "project": _redact(state["project"]),
        "current_stage": state["current_stage"],
        "status": state["status"],
        "artifact_count": len(state["artifacts"]),
        "artifacts": artifact_summaries,
    }
    next_state = _append_artifact(
        state,
        stage="VERIFY",
        artifact_type="DEBUG_INFO",
        name="Debug info",
        payload=_artifact_payload(
            stage="VERIFY",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Captured redacted debug snapshot.",
            ui_title="Debug info",
            values=values,
            preview_fields=[
                preview_field("Artifacts", len(artifact_summaries)),
                preview_field("Full payloads", config.include_full_payloads),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def http_request(
    state: TaskGraphState,
    config: HttpRequestConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    permissions = runtime.get("permissions", {})
    url = generic._render_template(config.url, state)
    parsed = _ensure_http_allowed(url, permissions)
    headers = {key: generic._render_template(value, state) for key, value in config.headers.items()}
    body = (
        generic._render_template(config.body, state).encode("utf-8")
        if config.body is not None
        else None
    )
    request = urllib.request.Request(url, data=body, headers=headers, method=config.method)
    opener = (
        urllib.request.build_opener(_NoRedirectHandler)
        if not config.follow_redirects
        else urllib.request.build_opener()
    )
    started = perf_counter()
    status_code: int | None = None
    response_headers: dict[str, str] = {}
    response_body = b""
    error: str | None = None
    try:
        with opener.open(request, timeout=config.timeout_seconds) as response:
            status_code = int(response.status)
            response_headers = dict(response.headers.items())
            response_body = response.read(config.max_response_bytes + 1)
    except urllib.error.HTTPError as exc:
        status_code = int(exc.code)
        response_headers = dict(exc.headers.items()) if exc.headers else {}
        response_body = exc.read(config.max_response_bytes + 1)
    except urllib.error.URLError as exc:
        error = str(exc.reason)
    duration_ms = round((perf_counter() - started) * 1000, 3)
    truncated = len(response_body) > config.max_response_bytes
    if truncated:
        response_body = response_body[: config.max_response_bytes]
    expected = config.expected_statuses or list(range(200, 300))
    passed = error is None and status_code in expected and not truncated
    body_text = response_body.decode("utf-8", errors="replace")
    stage_status = STAGE_STATUS_COMPLETED if passed else STAGE_STATUS_FAILED
    payload = _artifact_payload(
        stage="IMPLEMENT",
        stage_status=stage_status,
        summary="HTTP request completed successfully." if passed else "HTTP request failed.",
        ui_title="HTTP response",
        values={
            "url": url,
            "host": parsed.hostname,
            "method": config.method,
            "status_code": status_code,
            "expected_statuses": expected,
            "request_headers": _redact_headers(headers),
            "response_headers": _redact_headers(response_headers),
            "response_body": body_text,
            "truncated": truncated,
            "duration_ms": duration_ms,
            "error": error,
            "passed": passed,
        },
        preview_fields=[
            preview_field("Status", status_code),
            preview_field("Passed", passed),
            preview_field("Host", parsed.hostname),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        stage_status=stage_status,
        artifact_type="HTTP_RESPONSE",
        name="HTTP response",
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED" if passed else "FAILED"}


def git_checkout(
    state: TaskGraphState,
    config: GitCheckoutConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    if config.ref.startswith("-"):
        raise generic.PermissionError("git_checkout ref cannot start with '-'")
    relative_paths = []
    for raw_path in config.paths:
        relative_path, _target_path = generic._resolve_project_path(repo_root, raw_path)
        generic._ensure_write_allowed(relative_path, permissions)
        relative_paths.append(relative_path)
    argv = ["git", "checkout", generic._render_template(config.ref, state), "--", *relative_paths]
    return _run_command_artifact(
        state,
        argv=argv,
        cwd=config.cwd,
        timeout_seconds=config.timeout_seconds,
        runtime=runtime,
        artifact_type="GIT_CHECKOUT_RESULT",
        name="Git checkout result",
        ui_title="Git checkout result",
        success_summary="Git checkout completed successfully.",
        failure_summary="Git checkout failed.",
        stage="IMPLEMENT",
    )


def git_worktree_create(
    state: TaskGraphState,
    config: GitWorktreeCreateConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    base_branch = generic._render_template(config.base_branch, state) if config.base_branch else None
    branch_prefix = _sanitize_branch_segment(generic._render_template(config.branch_prefix, state))
    slug = _slugify_branch_segment(state["title"] or state["task_id"])
    branch_name = f"{branch_prefix}/{state['task_id']}-{slug}"[:100].rstrip("-/")
    worktree_root = _resolve_worktree_dir(repo_root, config.worktree_dir)
    worktree_path = worktree_root / _slugify_path_segment(f"{state['task_id']}-{slug}")

    _ensure_command_allowed_by_name("git", permissions)
    _ensure_clean_git_worktree(repo_root, config.timeout_seconds)
    worktree_root.mkdir(parents=True, exist_ok=True)

    argv = ["git", "worktree", "add", "-b", branch_name, str(worktree_path)]
    if base_branch:
        argv.append(base_branch)
    result = _run_subprocess(argv, cwd=repo_root, timeout_seconds=config.timeout_seconds)
    passed = result["exit_code"] == 0 and not result["timed_out"]
    if not passed:
        raise RuntimeError(result["stderr"] or result["stdout"] or "git worktree add failed")

    payload = _artifact_payload(
        stage="IMPLEMENT",
        stage_status=STAGE_STATUS_COMPLETED,
        summary=f"Created worktree branch {branch_name}.",
        ui_title="Git worktree created",
        values={
            "type": "WORKTREE_CREATED",
            "repo_path": str(repo_root),
            "worktree_path": str(worktree_path.resolve()),
            "branch_name": branch_name,
            "base_branch": base_branch,
            "command": " ".join(argv),
            **result,
        },
        preview_fields=[
            preview_field("Branch", branch_name),
            preview_field("Worktree", str(worktree_path)),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="WORKTREE_CREATED",
        name="Git worktree created",
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED"}


def git_commit(
    state: TaskGraphState,
    config: GitCommitConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    cwd_text = generic._render_template(config.cwd, state) if config.cwd is not None else str(repo_root)
    cwd = _resolve_git_cwd(repo_root, cwd_text)
    message = generic._render_template(config.message, state)
    _ensure_command_allowed_by_name("git", permissions)

    status_result = _run_subprocess(
        ["git", "status", "--porcelain"], cwd=cwd, timeout_seconds=config.timeout_seconds
    )
    if status_result["exit_code"] != 0 or status_result["timed_out"]:
        raise RuntimeError(status_result["stderr"] or "git status failed")
    changed_files = [line[3:] for line in status_result["stdout"].splitlines() if len(line) > 3]
    if not changed_files:
        raise RuntimeError("No changes to commit")

    add_result = _run_subprocess(["git", "add", "--all"], cwd=cwd, timeout_seconds=config.timeout_seconds)
    if add_result["exit_code"] != 0 or add_result["timed_out"]:
        raise RuntimeError(add_result["stderr"] or "git add failed")
    commit_result = _run_subprocess(
        ["git", "commit", "-m", message], cwd=cwd, timeout_seconds=config.timeout_seconds
    )
    if commit_result["exit_code"] != 0 or commit_result["timed_out"]:
        raise RuntimeError(commit_result["stderr"] or "git commit failed")
    sha_result = _run_subprocess(
        ["git", "rev-parse", "HEAD"], cwd=cwd, timeout_seconds=config.timeout_seconds
    )
    branch_result = _run_subprocess(
        ["git", "branch", "--show-current"], cwd=cwd, timeout_seconds=config.timeout_seconds
    )
    commit_sha = sha_result["stdout"].strip() if sha_result["exit_code"] == 0 else None
    branch_name = branch_result["stdout"].strip() if branch_result["exit_code"] == 0 else None
    payload = _artifact_payload(
        stage="DELIVER",
        stage_status=STAGE_STATUS_COMPLETED,
        summary=f"Created git commit {commit_sha or ''}.".strip(),
        ui_title="Git commit created",
        values={
            "type": "GIT_COMMIT_CREATED",
            "cwd": str(cwd),
            "branch_name": branch_name,
            "commit_sha": commit_sha,
            "message": message,
            "changed_files": changed_files,
            "stdout": commit_result["stdout"],
            "stderr": commit_result["stderr"],
        },
        preview_fields=[
            preview_field("Branch", branch_name),
            preview_field("Commit", commit_sha),
            preview_field("Files", len(changed_files)),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="DELIVER",
        artifact_type="GIT_COMMIT_CREATED",
        name="Git commit created",
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED"}


def upload_artifact(
    state: TaskGraphState,
    config: UploadArtifactConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    relative_path, target_path = generic._resolve_project_path(repo_root, config.path)
    _ensure_read_allowed(relative_path, permissions)
    if not target_path.is_file():
        raise generic.PermissionError(f"Artifact upload path is not a file: {relative_path}")
    size = target_path.stat().st_size
    if size > config.max_bytes:
        raise generic.PermissionError(f"Artifact upload exceeds max_bytes: {relative_path}")
    content_values: dict[str, Any] = {"included": config.include_content}
    if config.include_content:
        raw_content = target_path.read_bytes()
        try:
            content_values.update({"encoding": "text", "content": raw_content.decode("utf-8")})
        except UnicodeDecodeError:
            content_values.update(
                {
                    "encoding": "base64",
                    "content": base64.b64encode(raw_content).decode("ascii"),
                }
            )
    values = {
        "path": relative_path,
        "size_bytes": size,
        "max_bytes": config.max_bytes,
        "truncated": False,
        "content": content_values,
    }
    next_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="ARTIFACT_UPLOAD_RESULT",
        name=config.artifact_name or f"Artifact upload: {relative_path}",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Uploaded artifact content from {relative_path}.",
            ui_title="Artifact upload result",
            values=values,
            preview_fields=[
                preview_field("Path", relative_path),
                preview_field("Bytes", size),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def download_artifact(
    state: TaskGraphState,
    config: DownloadArtifactConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    relative_path, target_path = generic._resolve_project_path(repo_root, config.path)
    generic._ensure_write_allowed(relative_path, permissions)
    if target_path.exists() and not config.overwrite:
        raise generic.PermissionError(
            f"Refusing to overwrite existing file without overwrite=true: {relative_path}"
        )
    artifact = _select_artifact(state["artifacts"], config)
    payload = artifact.get("payload", {})
    value = (
        _extract_payload_field(payload, config.payload_field) if config.payload_field else payload
    )
    content = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(content, encoding="utf-8")
    next_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="ARTIFACT_DOWNLOAD_RESULT",
        name="Artifact download result",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Downloaded artifact data to {relative_path}.",
            ui_title="Artifact download result",
            values={
                "path": relative_path,
                "artifact_sequence": artifact.get("sequence"),
                "artifact_type": artifact.get("type"),
                "artifact_name": artifact.get("name"),
                "payload_field": config.payload_field,
                "bytes_written": len(content.encode("utf-8")),
            },
            preview_fields=[
                preview_field("Path", relative_path),
                preview_field("Artifact", artifact.get("type")),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def run_tests(
    state: TaskGraphState, config: RunTestsConfig, runtime: dict[str, Any]
) -> TaskGraphState:
    return _run_quality_command(
        state,
        config,
        runtime,
        default_argv=["python", "-m", "pytest"],
        artifact_type="TEST_RESULT",
        name="Test result",
        ui_title="Test result",
    )


def run_lint(
    state: TaskGraphState, config: RunLintConfig, runtime: dict[str, Any]
) -> TaskGraphState:
    return _run_quality_command(
        state,
        config,
        runtime,
        default_argv=["python", "-m", "ruff", "check", "."],
        artifact_type="LINT_RESULT",
        name="Lint result",
        ui_title="Lint result",
    )


def run_typecheck(
    state: TaskGraphState,
    config: RunTypecheckConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    return _run_quality_command(
        state,
        config,
        runtime,
        default_argv=["python", "-m", "mypy", "."],
        artifact_type="TYPECHECK_RESULT",
        name="Typecheck result",
        ui_title="Typecheck result",
    )


def _checkpoint(
    state: TaskGraphState,
    artifact_type: str,
    name: str,
    summary: str,
    values: dict[str, Any],
) -> TaskGraphState:
    return _append_artifact(
        state,
        stage="PLAN",
        artifact_type=artifact_type,
        name=name,
        payload=_artifact_payload(
            stage="PLAN",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=summary,
            ui_title=name,
            values=values,
            preview_fields=[preview_field("Status", "recorded")],
        ),
    )


def _run_quality_command(
    state: TaskGraphState,
    config: CommandWrapperConfig,
    runtime: dict[str, Any],
    *,
    default_argv: list[str],
    artifact_type: str,
    name: str,
    ui_title: str,
) -> TaskGraphState:
    return _run_command_artifact(
        state,
        argv=config.argv or default_argv,
        cwd=config.cwd,
        timeout_seconds=config.timeout_seconds,
        runtime=runtime,
        artifact_type=artifact_type,
        name=name,
        ui_title=ui_title,
        success_summary=f"{ui_title} completed successfully.",
        failure_summary=f"{ui_title} failed.",
        stage="VERIFY",
    )


def _ensure_command_allowed_by_name(command: str, permissions: dict[str, Any]) -> None:
    generic._ensure_command_allowed([command], permissions)


def _resolve_worktree_dir(repo_root: Path, raw_path: str) -> Path:
    if not raw_path:
        raise generic.PermissionError("worktree_dir is required")
    if Path(raw_path).is_absolute():
        raise generic.PermissionError(f"worktree_dir must be relative: {raw_path}")
    relative_path, target_path = generic._resolve_project_path(repo_root, raw_path)
    if relative_path == "." or ".git" in relative_path.split("/"):
        raise generic.PermissionError(f"Invalid worktree_dir: {raw_path}")
    return target_path


def _resolve_git_cwd(repo_root: Path, raw_cwd: str) -> Path:
    return generic._resolve_cwd(repo_root, raw_cwd)


def _ensure_clean_git_worktree(repo_root: Path, timeout_seconds: float) -> None:
    result = _run_subprocess(
        ["git", "status", "--porcelain"], cwd=repo_root, timeout_seconds=timeout_seconds
    )
    if result["exit_code"] != 0 or result["timed_out"]:
        raise RuntimeError(result["stderr"] or "git status failed")
    if result["stdout"].strip():
        raise RuntimeError("Refusing to create a worktree from a dirty repository")


def _run_subprocess(argv: list[str], *, cwd: Path, timeout_seconds: float) -> dict[str, Any]:
    executable_argv = generic._normalize_executable(argv)
    env = {**os.environ, VERIFY_ACTIVE_ENV: "1"}
    timed_out = False
    try:
        completed = subprocess.run(
            executable_argv,
            cwd=str(cwd),
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
        stdout = completed.stdout
        stderr = completed.stderr
        exit_code = completed.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = generic._stringify_output(exc.stdout)
        stderr = generic._stringify_output(exc.stderr)
        exit_code = None
    return {
        "argv": argv,
        "stdout": stdout,
        "stderr": stderr,
        "exit_code": exit_code,
        "passed": exit_code == 0 and not timed_out,
        "timed_out": timed_out,
    }


def _sanitize_branch_segment(value: str) -> str:
    segment = _slugify_branch_segment(value)
    if segment.startswith("-"):
        raise generic.PermissionError(f"Branch segment cannot start with '-': {value}")
    return segment


def _slugify_branch_segment(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._/-]+", "-", value.strip()).strip("-/.").lower()
    return slug or "feature"


def _slugify_path_segment(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-.").lower()
    return slug or "task"


def _run_command_artifact(
    state: TaskGraphState,
    *,
    argv: list[str],
    cwd: str | None,
    timeout_seconds: float,
    runtime: dict[str, Any],
    artifact_type: str,
    name: str,
    ui_title: str,
    success_summary: str,
    failure_summary: str,
    stage: Literal["IMPLEMENT", "VERIFY"],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    rendered_argv = [generic._render_template(value, state) for value in argv]
    cwd_text = generic._render_template(cwd, state) if cwd is not None else str(repo_root)
    resolved_cwd = generic._resolve_cwd(repo_root, cwd_text)
    generic._ensure_command_allowed(rendered_argv, permissions)
    executable_argv = generic._normalize_executable(rendered_argv)
    started = perf_counter()
    env = {**os.environ, VERIFY_ACTIVE_ENV: "1"}
    timed_out = False
    try:
        completed = subprocess.run(
            executable_argv,
            cwd=str(resolved_cwd),
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
        stdout = completed.stdout
        stderr = completed.stderr
        exit_code = completed.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = generic._stringify_output(exc.stdout)
        stderr = generic._stringify_output(exc.stderr)
        exit_code = None
    duration_ms = round((perf_counter() - started) * 1000, 3)
    passed = exit_code == 0 and not timed_out
    stage_status = STAGE_STATUS_COMPLETED if passed else STAGE_STATUS_FAILED
    payload = _artifact_payload(
        stage=stage,
        stage_status=stage_status,
        summary=success_summary if passed else failure_summary,
        ui_title=ui_title,
        values={
            "command": " ".join(rendered_argv),
            "argv": rendered_argv,
            "cwd": str(resolved_cwd),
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
        stage=stage,
        stage_status=stage_status,
        artifact_type=artifact_type,
        name=name,
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED" if passed else "FAILED"}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _ensure_read_allowed(relative_path: str, permissions: dict[str, Any]) -> None:
    read_patterns = permissions.get("filesystem", {}).get("read", [])
    if not read_patterns:
        raise generic.PermissionError("Workflow does not allow filesystem reads")
    if not generic._matches_any(relative_path, read_patterns):
        raise generic.PermissionError(
            f"Path is not allowed by workflow filesystem.read permissions: {relative_path}"
        )


def _ensure_http_allowed(url: str, permissions: dict[str, Any]):
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise generic.PermissionError(f"HTTP URL must use http or https with a host: {url}")
    allowed_hosts = permissions.get("network", {}).get("http", {}).get("allow", [])
    if not allowed_hosts:
        raise generic.PermissionError("Workflow does not allow HTTP requests")
    host = parsed.hostname.lower()
    for pattern in allowed_hosts:
        normalized = str(pattern).lower()
        if normalized == "*" or normalized == host:
            return parsed
        if normalized.startswith("*.") and host.endswith(normalized[1:]):
            return parsed
    raise generic.PermissionError(f"HTTP host is not allowed by workflow permissions: {host}")


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if _is_sensitive_key(str(key)) else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _redact_headers(headers: dict[str, str]) -> dict[str, str]:
    return {
        key: "[REDACTED]" if _is_sensitive_key(key) else value for key, value in headers.items()
    }


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def _select_artifact(
    artifacts: list[dict[str, Any]], config: DownloadArtifactConfig
) -> dict[str, Any]:
    candidates = list(artifacts)
    if config.artifact_sequence is not None:
        candidates = [
            artifact
            for artifact in candidates
            if artifact.get("sequence") == config.artifact_sequence
        ]
    if config.artifact_name:
        candidates = [
            artifact for artifact in candidates if artifact.get("name") == config.artifact_name
        ]
    if config.artifact_type:
        candidates = [
            artifact for artifact in candidates if artifact.get("type") == config.artifact_type
        ]
    if not candidates:
        raise ValueError("No matching workflow artifact found")
    return candidates[-1]


def _extract_payload_field(payload: dict[str, Any], field_path: str | None) -> Any:
    if not field_path:
        return payload
    value: Any = payload
    for part in field_path.split("."):
        if not isinstance(value, dict) or part not in value:
            raise ValueError(f"Artifact payload field not found: {field_path}")
        value = value[part]
    return value

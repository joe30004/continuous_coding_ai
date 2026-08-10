import base64
import json
import os
import re
import shlex
import subprocess
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from time import perf_counter
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.graph.schemas import (
    STAGE_STATUS_COMPLETED,
    STAGE_STATUS_FAILED,
    STAGE_STATUS_SKIPPED,
)
from app.graph.task_graph import TaskGraphState, _append_artifact, _artifact_payload, preview_field
from app.graph.verify_command import VERIFY_ACTIVE_ENV
from app.platform_nodes.builtins import generic
from app.services.patch_queue import (
    INTEGRATION_ARBITER_REPORT_ARTIFACT_TYPE,
    PATCH_SET_ARTIFACT_TYPE,
    PATCH_SET_SCHEMA_VERSION,
    build_integration_arbiter_report,
    validate_patch_set_artifact,
)

SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "password",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
)

RiskLevel = Literal["low", "medium", "high", "critical"]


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


class HumanGateDisplayArtifact(BaseModel):
    node: str
    artifact_type: str

    model_config = ConfigDict(extra="forbid")


class HumanGateConfig(BaseModel):
    gate_type: str
    title: str
    prompt: str
    required_decision: Literal["single"] = "single"
    allowed_actions: list[Literal["approve", "request_changes", "reject"]] = Field(
        default_factory=lambda: ["approve", "request_changes", "reject"]
    )
    on_approve: Literal["continue"] = "continue"
    on_request_changes: Literal["needs_human"] = "needs_human"
    on_reject: Literal["needs_human", "cancel"] = "needs_human"
    risk_level: RiskLevel = "medium"
    display_artifacts: list[HumanGateDisplayArtifact] = Field(default_factory=list)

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
    branch_prefix: str = "agent/{{ project.id }}"
    base_branch: str | None = None
    worktree_dir: str = ".task-manager/worktrees"
    timeout_seconds: float = Field(default=300, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class GitCommitConfig(BaseModel):
    cwd: str | None = None
    message: str
    timeout_seconds: float = Field(default=300, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class GitMergeWorktreeBranchConfig(BaseModel):
    target_branch: str
    source_branch: str | None = None
    worktree_path: str | None = None
    message: str | None = None
    abort_on_conflict: bool = True
    timeout_seconds: float = Field(default=300, gt=0, le=600)

    model_config = ConfigDict(extra="forbid")


class CreatePrConfig(BaseModel):
    cwd: str | None = None
    title: str | None = None
    body: str | None = None
    base_branch: str | None = None
    head_branch: str | None = None
    draft: bool = False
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


class RunVerifyConfig(CommandWrapperConfig):
    pass


class RunTestsConfig(CommandWrapperConfig):
    allow_no_tests: bool = True


class RunLintConfig(CommandWrapperConfig):
    pass


class RunTypecheckConfig(CommandWrapperConfig):
    pass


class VerificationAutofixConfig(CommandWrapperConfig):
    max_fix_attempts: int = Field(default=0, ge=0, le=10)
    gate_type: str = "manual_intervention"
    gate_title: str = "验证失败，需要人工介入"
    gate_prompt: str = "Agent 已尝试自动修复但仍未通过验证，请确认下一步。"
    risk_level: RiskLevel = "high"
    allowed_actions: list[Literal["approve", "request_changes", "reject"]] = Field(
        default_factory=lambda: ["request_changes", "reject"]
    )
    display_node: str = "verification_autofix"

    model_config = ConfigDict(extra="forbid")


class DiffReviewPackageConfig(BaseModel):
    input_artifacts: list[str] = Field(
        default_factory=lambda: [
            "REQUIREMENT_PACKAGE",
            "IMPLEMENTATION_PLAN",
            "DIFF_SUMMARY",
            "CHANGED_FILES",
            "VERIFY_RESULT",
            "TEST_RESULT",
        ]
    )
    max_notable_diffs: int = Field(default=20, ge=1, le=100)
    max_diff_chars: int = Field(default=12000, ge=0, le=50000)

    model_config = ConfigDict(extra="forbid")


class PatchSetConfig(BaseModel):
    source_node: str | None = None
    verify_node: str | None = None
    review_node: str | None = None
    work_package_id: str | None = None
    plan_id: str | None = None
    spec_freeze_id: str | None = None
    spec_version: int | None = None
    base_commit: str | None = None
    status: Literal["pending", "ready_to_apply", "needs_repair", "rejected"] = "pending"
    risk_level: Literal["low", "medium", "high"] = "medium"
    verification_commands: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    integration_notes: str | None = None
    declared_spec_drift: bool = False
    declared_spec_drift_reason: str | None = None

    model_config = ConfigDict(extra="forbid")


class IntegrationArbiterConfig(BaseModel):
    plan_id: str | None = None
    spec_freeze_id: str | None = None
    frozen_path_patterns: list[str] = Field(default_factory=list)
    require_same_base_commit: bool = True
    automated: bool = True
    stop_on_first_repair: bool = True
    full_verification_commands: list[str] = Field(default_factory=lambda: ["pytest"])

    model_config = ConfigDict(extra="forbid")


_DELIVERY_CORE_ARTIFACTS = (
    "REQUIREMENT_PACKAGE",
    "IMPLEMENTATION_PLAN",
    "DIFF_SUMMARY",
    "VERIFY_RESULT",
    "DIFF_REVIEW_PACKAGE",
)


class DeliveryReportConfig(BaseModel):
    input_artifacts: list[str] = Field(
        default_factory=lambda: [
            "REQUIREMENT_PACKAGE",
            "IMPLEMENTATION_PLAN",
            "DIFF_SUMMARY",
            "DIFF_PREVIEW",
            "VERIFY_RESULT",
            "DIFF_REVIEW_PACKAGE",
            "WORKTREE_CREATED",
            "EXPLORE_REPORT",
            "REPAIR_PLAN",
            "PATCH_SET",
            "AGENT_REVIEW_RESULT",
            "GIT_COMMIT_CREATED",
            "PR_RESULT",
            "MERGE_RESULT",
            "DEPLOYMENT_RESULT",
        ]
    )
    required_artifacts: list[str] = Field(default_factory=lambda: list(_DELIVERY_CORE_ARTIFACTS))
    max_changed_files: int = Field(default=200, ge=1, le=1000)
    max_known_issues: int = Field(default=100, ge=0, le=500)

    model_config = ConfigDict(extra="forbid")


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


def human_gate(
    state: TaskGraphState,
    config: HumanGateConfig,
    _runtime: dict[str, Any],
) -> TaskGraphState:
    title = generic._render_template(config.title, state)
    prompt = generic._render_template(config.prompt, state)
    allowed_actions = list(dict.fromkeys(config.allowed_actions))
    display_artifacts = [artifact.model_dump(mode="json") for artifact in config.display_artifacts]
    payload = _artifact_payload(
        stage="PLAN",
        stage_status=STAGE_STATUS_COMPLETED,
        summary=f"Human gate requested: {title}",
        ui_title=title,
        values={
            "gate_type": config.gate_type,
            "title": title,
            "prompt": prompt,
            "risk_level": config.risk_level,
            "required_decision": config.required_decision,
            "allowed_actions": allowed_actions,
            "display_artifacts": display_artifacts,
            "blocking": True,
            "resume_supported": True,
            "on_approve": config.on_approve,
            "on_request_changes": config.on_request_changes,
            "on_reject": config.on_reject,
        },
        preview_fields=[
            preview_field("Gate type", config.gate_type),
            preview_field("Risk level", config.risk_level),
            preview_field("Actions", ", ".join(allowed_actions)),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="PLAN",
        artifact_type="HUMAN_GATE_REQUEST",
        name=title,
        payload=payload,
    )
    return {**next_state, "status": "WAITING_FOR_APPROVAL"}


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
    rendered_base = generic._render_template(config.base_branch, state) if config.base_branch else ""
    default_base = f"origin/{state['project'].get('default_branch') or 'main'}"
    base_ref = (rendered_base or default_base).strip()
    branch_prefix = _sanitize_branch_name(generic._render_template(config.branch_prefix, state))
    slug = _slugify_branch_segment(state["title"] or state["task_id"])
    branch_name = f"{branch_prefix}/{state['task_id']}-{slug}"[:100].rstrip("-/")
    worktree_root = _resolve_worktree_dir(repo_root, config.worktree_dir)
    worktree_path = worktree_root / _slugify_path_segment(f"{state['task_id']}-{slug}")

    _ensure_command_allowed_by_name("git", permissions)
    base_commit_result = _run_subprocess(
        ["git", "rev-parse", base_ref], cwd=repo_root, timeout_seconds=config.timeout_seconds
    )
    if base_commit_result["exit_code"] != 0 or base_commit_result["timed_out"]:
        fallback_ref = ""
        if base_ref.startswith("origin/"):
            fallback_ref = base_ref.removeprefix("origin/")
        if fallback_ref and fallback_ref != base_ref:
            fallback_result = _run_subprocess(
                ["git", "rev-parse", fallback_ref], cwd=repo_root, timeout_seconds=config.timeout_seconds
            )
            if fallback_result["exit_code"] == 0 and not fallback_result["timed_out"]:
                base_ref = fallback_ref
                base_commit_result = fallback_result
        if base_commit_result["exit_code"] != 0 or base_commit_result["timed_out"]:
            raise RuntimeError(base_commit_result["stderr"] or f"git rev-parse failed for {base_ref}")
    base_commit = base_commit_result["stdout"].strip()
    worktree_root.mkdir(parents=True, exist_ok=True)
    if worktree_path.exists():
        remove_result = _run_subprocess(
            ["git", "worktree", "remove", "--force", str(worktree_path)],
            cwd=repo_root,
            timeout_seconds=config.timeout_seconds,
        )
        if remove_result["exit_code"] != 0 or remove_result["timed_out"]:
            raise RuntimeError(remove_result["stderr"] or remove_result["stdout"] or "git worktree remove failed")
    branch_exists_result = _run_subprocess(
        ["git", "rev-parse", "--verify", f"refs/heads/{branch_name}"],
        cwd=repo_root,
        timeout_seconds=config.timeout_seconds,
    )
    if branch_exists_result["exit_code"] == 0 and not branch_exists_result["timed_out"]:
        delete_result = _run_subprocess(
            ["git", "branch", "-D", branch_name],
            cwd=repo_root,
            timeout_seconds=config.timeout_seconds,
        )
        if delete_result["exit_code"] != 0 or delete_result["timed_out"]:
            raise RuntimeError(delete_result["stderr"] or delete_result["stdout"] or "git branch delete failed")

    argv = ["git", "worktree", "add", "-b", branch_name, str(worktree_path), base_ref]
    result = _run_subprocess(argv, cwd=repo_root, timeout_seconds=config.timeout_seconds)
    passed = result["exit_code"] == 0 and not result["timed_out"]
    if not passed:
        raise RuntimeError(result["stderr"] or result["stdout"] or "git worktree add failed")

    head_result = _run_subprocess(
        ["git", "rev-parse", "HEAD"], cwd=worktree_path, timeout_seconds=config.timeout_seconds
    )
    branch_result = _run_subprocess(
        ["git", "branch", "--show-current"], cwd=worktree_path, timeout_seconds=config.timeout_seconds
    )
    head_commit = head_result["stdout"].strip() if head_result["exit_code"] == 0 else None
    actual_branch_name = branch_result["stdout"].strip() if branch_result["exit_code"] == 0 else branch_name

    payload = _artifact_payload(
        stage="IMPLEMENT",
        stage_status=STAGE_STATUS_COMPLETED,
        summary=f"Created worktree branch {actual_branch_name}.",
        ui_title="Git worktree created",
        values={
            "type": "WORKTREE_CREATED",
            "project_id": state["project"].get("id"),
            "repo_path": str(repo_root),
            "worktree_path": str(worktree_path.resolve()),
            "branch_name": actual_branch_name,
            "base_branch": base_ref,
            "base_ref": base_ref,
            "base_commit": base_commit,
            "head_commit": head_commit,
            "status": "READY",
            "command": " ".join(shlex.quote(part) for part in argv),
            **result,
        },
        preview_fields=[
            preview_field("Branch", actual_branch_name),
            preview_field("Base", base_ref),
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


def git_merge_worktree_branch(
    state: TaskGraphState,
    config: GitMergeWorktreeBranchConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    target_branch = _sanitize_branch_name(generic._render_template(config.target_branch, state))
    source_branch = (
        _sanitize_branch_name(generic._render_template(config.source_branch, state))
        if config.source_branch
        else None
    )
    worktree_path_text = (
        generic._render_template(config.worktree_path, state) if config.worktree_path else None
    )
    worktree_path = _resolve_git_cwd(repo_root, worktree_path_text) if worktree_path_text else None
    message = (
        generic._render_template(config.message, state)
        if config.message
        else f"Merge {source_branch or 'feature branch'} into {target_branch}"
    )
    _ensure_command_allowed_by_name("git", permissions)
    _ensure_clean_git_worktree(repo_root, config.timeout_seconds)

    if source_branch is None:
        if worktree_path is None:
            raise generic.PermissionError("source_branch or worktree_path is required")
        branch_result = _run_subprocess(
            ["git", "branch", "--show-current"],
            cwd=worktree_path,
            timeout_seconds=config.timeout_seconds,
        )
        if branch_result["exit_code"] != 0 or branch_result["timed_out"]:
            raise RuntimeError(branch_result["stderr"] or "git branch --show-current failed")
        source_branch = _sanitize_branch_name(branch_result["stdout"].strip())
        message = (
            generic._render_template(config.message, state)
            if config.message
            else f"Merge {source_branch} into {target_branch}"
        )

    verify_source = _run_subprocess(
        ["git", "rev-parse", "--verify", source_branch],
        cwd=repo_root,
        timeout_seconds=config.timeout_seconds,
    )
    if verify_source["exit_code"] != 0 or verify_source["timed_out"]:
        raise RuntimeError(verify_source["stderr"] or f"Source branch not found: {source_branch}")

    checkout_result = _run_subprocess(
        ["git", "checkout", target_branch],
        cwd=repo_root,
        timeout_seconds=config.timeout_seconds,
    )
    if checkout_result["exit_code"] != 0 or checkout_result["timed_out"]:
        raise RuntimeError(checkout_result["stderr"] or f"git checkout failed: {target_branch}")

    merge_result = _run_subprocess(
        ["git", "merge", "--no-ff", source_branch, "-m", message],
        cwd=repo_root,
        timeout_seconds=config.timeout_seconds,
    )
    merged = merge_result["exit_code"] == 0 and not merge_result["timed_out"]
    conflicts: list[str] = []
    aborted = False
    merge_commit_sha = None
    if merged:
        sha_result = _run_subprocess(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, timeout_seconds=config.timeout_seconds
        )
        merge_commit_sha = sha_result["stdout"].strip() if sha_result["exit_code"] == 0 else None
    else:
        conflict_result = _run_subprocess(
            ["git", "diff", "--name-only", "--diff-filter=U"],
            cwd=repo_root,
            timeout_seconds=config.timeout_seconds,
        )
        if conflict_result["exit_code"] == 0 and not conflict_result["timed_out"]:
            conflicts = [line for line in conflict_result["stdout"].splitlines() if line.strip()]
        if config.abort_on_conflict:
            abort_result = _run_subprocess(
                ["git", "merge", "--abort"], cwd=repo_root, timeout_seconds=config.timeout_seconds
            )
            aborted = abort_result["exit_code"] == 0 and not abort_result["timed_out"]

    stage_status = STAGE_STATUS_COMPLETED if merged else STAGE_STATUS_FAILED
    payload = _artifact_payload(
        stage="DELIVER",
        stage_status=stage_status,
        summary="Merged feature branch into target branch." if merged else "Git merge failed.",
        ui_title="Git merge result",
        values={
            "type": "MERGE_RESULT",
            "merged": merged,
            "target_branch": target_branch,
            "source_branch": source_branch,
            "merge_commit_sha": merge_commit_sha,
            "worktree_path": str(worktree_path) if worktree_path else None,
            "conflicts": conflicts,
            "aborted": aborted,
            "message": message,
            "stdout": merge_result["stdout"],
            "stderr": merge_result["stderr"],
            "exit_code": merge_result["exit_code"],
            "timed_out": merge_result["timed_out"],
        },
        preview_fields=[
            preview_field("Merged", merged),
            preview_field("Source", source_branch),
            preview_field("Target", target_branch),
            preview_field("Conflicts", len(conflicts)),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="DELIVER",
        stage_status=stage_status,
        artifact_type="MERGE_RESULT",
        name="Git merge result",
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED" if merged else "FAILED"}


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


def create_pr(
    state: TaskGraphState,
    config: CreatePrConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    cwd_text = generic._render_template(config.cwd, state) if config.cwd is not None else str(repo_root)
    cwd = _resolve_git_cwd(repo_root, cwd_text)
    _ensure_command_allowed_by_name("gh", permissions)

    if config.head_branch:
        head_branch = _sanitize_branch_name(generic._render_template(config.head_branch, state))
    else:
        _ensure_command_allowed_by_name("git", permissions)
        branch_result = _run_subprocess(
            ["git", "branch", "--show-current"],
            cwd=cwd,
            timeout_seconds=config.timeout_seconds,
        )
        if branch_result["exit_code"] != 0 or branch_result["timed_out"]:
            raise RuntimeError(branch_result["stderr"] or "git branch --show-current failed")
        head_branch = _sanitize_branch_name(branch_result["stdout"].strip())

    base_text = generic._render_template(config.base_branch, state).strip() if config.base_branch else ""
    base_branch = _sanitize_branch_name(base_text or state["project"].get("default_branch") or "main")
    title = (generic._render_template(config.title, state).strip() if config.title else "") or state["title"]
    body = generic._render_template(config.body, state) if config.body is not None else _build_pr_body(state)

    argv = [
        "gh",
        "pr",
        "create",
        "--base",
        base_branch,
        "--head",
        head_branch,
        "--title",
        title,
        "--body",
        body,
    ]
    if config.draft:
        argv.append("--draft")
    result = _run_subprocess(argv, cwd=cwd, timeout_seconds=config.timeout_seconds)
    pr_url = _extract_first_url(result["stdout"])
    created = result["exit_code"] == 0 and not result["timed_out"] and pr_url is not None
    stage_status = STAGE_STATUS_COMPLETED if created else STAGE_STATUS_FAILED
    summary = f"Created pull request: {pr_url}" if created else "Pull request creation failed."
    payload = _artifact_payload(
        stage="DELIVER",
        stage_status=stage_status,
        summary=summary,
        ui_title="PR result",
        values={
            "type": "PR_RESULT",
            "created": created,
            "pr_url": pr_url,
            "pr_link": pr_url,
            "title": title,
            "body": body,
            "base_branch": base_branch,
            "head_branch": head_branch,
            "draft": config.draft,
            "command": " ".join(shlex.quote(part) for part in argv),
            "argv": argv,
            "cwd": str(cwd),
            "source_artifacts": _pr_source_artifacts(state),
            **result,
        },
        preview_fields=[
            preview_field("Created", created),
            preview_field("PR", pr_url or "Not created"),
            preview_field("Base", base_branch),
            preview_field("Head", head_branch),
            preview_field("Draft", config.draft),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="DELIVER",
        stage_status=stage_status,
        artifact_type="PR_RESULT",
        name="PR result",
        payload=payload,
    )
    return {**next_state, "status": "SUCCEEDED" if created else "FAILED"}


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


def run_verify(
    state: TaskGraphState, config: RunVerifyConfig, runtime: dict[str, Any]
) -> TaskGraphState:
    default_command = state["project"].get("verify_command") or "python -m pytest"
    default_argv = shlex.split(default_command)
    allow_no_tests = default_argv[:3] == ["python", "-m", "pytest"]
    return _run_quality_command(
        state,
        config,
        runtime,
        default_argv=default_argv,
        artifact_type="VERIFY_RESULT",
        name="Verification result",
        ui_title="Verification result",
        allow_exit_codes=(5,) if allow_no_tests else (),
        allowed_exit_markers=("collected 0 items", "no tests ran") if allow_no_tests else (),
        allowed_exit_summary="Verification command collected no tests.",
    )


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
        allow_exit_codes=(5,) if config.allow_no_tests else (),
        allowed_exit_markers=("collected 0 items", "no tests ran") if config.allow_no_tests else (),
        allowed_exit_summary="Test command collected no tests.",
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


def diff_review_package(
    state: TaskGraphState,
    config: DiffReviewPackageConfig,
    _runtime: dict[str, Any],
) -> TaskGraphState:
    source_artifacts = {
        artifact_type: (
            artifact.get("sequence")
            if (artifact := _latest_artifact_of_type(state, artifact_type)) is not None
            else None
        )
        for artifact_type in config.input_artifacts
    }
    requirement_artifact = _latest_artifact_of_type(state, "REQUIREMENT_PACKAGE")
    plan_artifact = _latest_artifact_of_type(state, "IMPLEMENTATION_PLAN")
    diff_artifact = _latest_artifact_of_type(state, "DIFF_SUMMARY")
    changed_files_artifact = _latest_artifact_of_type(state, "CHANGED_FILES")
    verify_artifact = _latest_artifact_of_type(state, "VERIFY_RESULT")
    test_artifact = _latest_artifact_of_type(state, "TEST_RESULT")
    diff_payload = _artifact_payload_dict(diff_artifact)
    changed_payload = _artifact_payload_dict(changed_files_artifact)

    changed_files = _dedupe_strings(
        [
            *_string_list(diff_payload.get("changed_files")),
            *_string_list(diff_payload.get("files_changed")),
            *_string_list(changed_payload.get("changed_files")),
            *_string_list(changed_payload.get("files_changed")),
            *_string_list(changed_payload.get("files")),
            *_string_list(changed_payload.get("paths")),
        ]
    )
    notable_diffs = _notable_diffs(diff_payload, changed_files, config.max_notable_diffs)
    test_results = _diff_review_test_results([verify_artifact, test_artifact])
    requirement_coverage = _diff_review_requirement_coverage(
        requirement_artifact,
        plan_artifact,
    )

    unresolved_issues: list[str] = []
    if diff_artifact is None:
        unresolved_issues.append("No DIFF_SUMMARY artifact was available.")
    if not changed_files:
        unresolved_issues.append("No changed files were reported.")
    if verify_artifact is None and test_artifact is None:
        unresolved_issues.append("No verification or test result artifact was available.")
    if test_results["status"] == "FAILED":
        unresolved_issues.append(
            "One or more verification/test commands failed or were not accepted."
        )
    if requirement_artifact is None:
        unresolved_issues.append("No requirement package was available for coverage comparison.")
    if plan_artifact is None:
        unresolved_issues.append("No implementation plan was available for coverage comparison.")

    risk_notes = _dedupe_strings(_string_list(diff_payload.get("risk_notes")))
    if verify_artifact is None and test_artifact is None:
        risk_notes.append("Verification/test results are incomplete.")
    if test_results["status"] == "FAILED":
        risk_notes.append("Verification/test command failed or was not accepted.")
    if not changed_files:
        risk_notes.append("No changed files were reported.")
    risk_notes = _dedupe_strings(risk_notes)

    if test_results["status"] == "FAILED":
        recommendation = "request_changes"
    elif unresolved_issues or risk_notes:
        recommendation = "manual_review"
    else:
        recommendation = "approve_for_pr"

    raw_diff = diff_payload.get("diff_preview") or diff_payload.get("patch") or ""
    diff_preview, diff_truncated = _truncate_text(str(raw_diff), config.max_diff_chars)
    summary = f"Prepared diff review package for {len(changed_files)} changed file(s)."
    next_state = _append_artifact(
        state,
        stage="VERIFY",
        artifact_type="DIFF_REVIEW_PACKAGE",
        name="Diff review package",
        payload=_artifact_payload(
            stage="VERIFY",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=summary,
            ui_title="Diff review package",
            values={
                "summary": summary,
                "requirement_coverage": requirement_coverage,
                "changed_files": changed_files,
                "notable_diffs": notable_diffs,
                "test_results": test_results,
                "risk_notes": risk_notes,
                "unresolved_issues": unresolved_issues,
                "recommendation": recommendation,
                "source_artifacts": source_artifacts,
                "diff_preview": diff_preview,
                "diff_truncated": bool(diff_payload.get("diff_truncated")) or diff_truncated,
            },
            preview_fields=[
                preview_field("Changed files", len(changed_files)),
                preview_field("Test status", test_results["status"]),
                preview_field("Risk notes", len(risk_notes)),
                preview_field("Recommendation", recommendation),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


_ARTIFACT_REF_KEYS = {
    "REQUIREMENT_PACKAGE": "requirement_package",
    "IMPLEMENTATION_PLAN": "implementation_plan",
    "DIFF_SUMMARY": "diff_summary",
    "DIFF_PREVIEW": "diff_preview",
    "VERIFY_RESULT": "verify_result",
    "DIFF_REVIEW_PACKAGE": "diff_review_package",
    "WORKTREE_CREATED": "worktree",
    "GIT_COMMIT_CREATED": "git_commit",
    "PR_RESULT": "pr_result",
    "MERGE_RESULT": "merge_result",
    "DEPLOYMENT_RESULT": "deployment_result",
}


def _artifact_ref(artifact: dict[str, Any] | None) -> dict[str, Any] | None:
    if artifact is None:
        return None
    return {
        "type": artifact.get("type"),
        "sequence": artifact.get("sequence"),
        "name": artifact.get("name"),
        "node_id": _artifact_payload_dict(artifact).get("node_id"),
    }


def _summary_from_payload(payload: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        summary = _compact_summary(payload, key)
        if summary:
            return summary
    return None


def _compact_delivery_result(artifact: dict[str, Any] | None, keys: tuple[str, ...]) -> dict[str, Any] | None:
    if artifact is None:
        return None
    payload = _artifact_payload_dict(artifact)
    return {key: payload.get(key) for key in keys if key in payload}


def patch_set(
    state: TaskGraphState,
    config: PatchSetConfig,
    _runtime: dict[str, Any],
) -> TaskGraphState:
    implementation_artifact = _latest_artifact_by_node_or_type(
        state,
        config.source_node,
        ("IMPLEMENT_RESULT", "DIFF_PREVIEW"),
    )
    verification_artifact = _latest_artifact_by_node_or_type(
        state,
        config.verify_node,
        ("VERIFY_RESULT", "TEST_RESULT"),
    )
    review_artifact = _latest_artifact_by_node_or_type(
        state,
        config.review_node,
        ("AGENT_REVIEW_RESULT", "DIFF_REVIEW_PACKAGE"),
    )
    worktree_artifact = _latest_artifact_of_type(state, "WORKTREE_CREATED")
    implementation_payload = _artifact_payload_dict(implementation_artifact)
    verification_payload = _artifact_payload_dict(verification_artifact)
    review_payload = _artifact_payload_dict(review_artifact)
    worktree_payload = _artifact_payload_dict(worktree_artifact)
    project = state.get("project", {})

    diff = implementation_payload.get("diff")
    canonical_patch = None
    if isinstance(diff, str) and diff:
        try:
            canonical_patch = generic.canonicalize_unified_patch(diff)
        except ValueError as exc:
            raise ValueError(f"Invalid PatchSet artifact: invalid_diff: {exc}") from exc
        diff = canonical_patch.diff
    affected_paths = _dedupe_strings(
        [
            *(canonical_patch.affected_paths if canonical_patch is not None else []),
            *_string_list(implementation_payload.get("files_touched")),
            *_string_list(implementation_payload.get("files")),
            *_string_list(implementation_payload.get("changed_files")),
        ]
    )
    added_tests = [
        path
        for path in affected_paths
        if path.replace("\\", "/").startswith("tests/") or Path(path).name.startswith("test_")
    ]
    command = verification_payload.get("command")
    argv = verification_payload.get("argv")
    verification_commands = list(config.verification_commands)
    if not verification_commands:
        if isinstance(command, str) and command:
            verification_commands.append(command)
        elif isinstance(argv, list) and argv:
            verification_commands.append(" ".join(str(item) for item in argv))
    verification_summary = verification_payload.get("summary")
    if not isinstance(verification_summary, str):
        verification_summary = "verification passed" if verification_payload.get("passed") else "verification result recorded"

    work_package_id = _first_non_empty(
        generic._render_template(config.work_package_id, state) if config.work_package_id else None,
        project.get("work_package_id"),
        project.get("workPackageId"),
        state["task_id"],
    )
    plan_id = _first_non_empty(
        generic._render_template(config.plan_id, state) if config.plan_id else None,
        project.get("plan_id"),
        project.get("planId"),
    )
    base_commit = _first_non_empty(
        generic._render_template(config.base_commit, state) if config.base_commit else None,
        worktree_payload.get("base_commit"),
        worktree_payload.get("baseCommit"),
        project.get("base_commit"),
    )
    spec_freeze_id = _first_non_empty(
        generic._render_template(config.spec_freeze_id, state) if config.spec_freeze_id else None,
        project.get("spec_freeze_id"),
        project.get("specFreezeId"),
    )
    spec_version = config.spec_version or _int_or_none(project.get("spec_version")) or _int_or_none(project.get("specVersion"))
    patch_set_id = f"patch-{work_package_id}-{state['task_id']}"
    payload = {
        "schemaVersion": PATCH_SET_SCHEMA_VERSION,
        "artifactType": PATCH_SET_ARTIFACT_TYPE,
        "patchSet": {
            "id": patch_set_id,
            "workItemId": _first_non_empty(project.get("work_item_id"), project.get("workItemId")) or "",
            "planId": plan_id or "",
            "workPackageId": work_package_id or "",
            "producingTaskId": state["task_id"],
            "baseCommit": base_commit or "",
            "status": config.status,
            "diff": diff if isinstance(diff, str) and diff else None,
            "diffArtifactPath": implementation_payload.get("diffArtifactPath"),
            "affectedPaths": affected_paths,
            "addedTests": added_tests,
            "verificationCommands": verification_commands,
            "verificationResult": {
                "passed": verification_payload.get("passed"),
                "summary": verification_summary,
            }
            if verification_artifact is not None
            else None,
            "assumptions": config.assumptions,
            "integrationNotes": config.integration_notes
            or review_payload.get("summary")
            or "PatchSet produced by isolated implementation worker; apply only through Integration Arbiter.",
            "riskLevel": config.risk_level,
            "specFreezeId": spec_freeze_id,
            "specVersion": spec_version,
            "declaredSpecDrift": config.declared_spec_drift,
            "declaredSpecDriftReason": config.declared_spec_drift_reason,
        },
    }
    _model, issues = validate_patch_set_artifact(payload)
    if any(issue.get("severity") == "error" for issue in issues):
        raise ValueError(f"Invalid PatchSet artifact: {issues}")
    next_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type=PATCH_SET_ARTIFACT_TYPE,
        name="PatchSet",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Produced PatchSet {patch_set_id} for Integration Arbiter.",
            ui_title="PatchSet",
            values={**payload, "validationIssues": issues},
            preview_fields=[
                preview_field("PatchSet", patch_set_id),
                preview_field("Files", len(affected_paths)),
                preview_field("Risk", config.risk_level),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def integration_arbiter(
    state: TaskGraphState,
    config: IntegrationArbiterConfig,
    _runtime: dict[str, Any],
) -> TaskGraphState:
    project = state.get("project", {})
    plan_id = _first_non_empty(
        generic._render_template(config.plan_id, state) if config.plan_id else None,
        project.get("plan_id"),
        project.get("planId"),
    )
    spec_freeze_id = _first_non_empty(
        generic._render_template(config.spec_freeze_id, state) if config.spec_freeze_id else None,
        project.get("spec_freeze_id"),
        project.get("specFreezeId"),
    )
    report = build_integration_arbiter_report(
        state["artifacts"],
        work_item_id=_first_non_empty(project.get("work_item_id"), project.get("workItemId")),
        plan_id=plan_id,
        spec_freeze_id=spec_freeze_id,
        frozen_path_patterns=config.frozen_path_patterns,
        require_same_base_commit=config.require_same_base_commit,
        stop_on_first_repair=config.stop_on_first_repair,
        max_repair_attempts=2,
    )
    next_state = _append_artifact(
        state,
        stage="VERIFY",
        artifact_type=INTEGRATION_ARBITER_REPORT_ARTIFACT_TYPE,
        name="Integration Arbiter report",
        payload=_artifact_payload(
            stage="VERIFY",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Generated integration arbiter report for {len(report['patchSets'])} PatchSet(s).",
            ui_title="Integration Arbiter report",
            values=report,
            preview_fields=[
                preview_field("PatchSets", len(report["patchSets"])),
                preview_field("Conflicts", len(report["conflicts"])),
                preview_field("Spec drift", len(report["specDrift"])),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def delivery_report(
    state: TaskGraphState,
    config: DeliveryReportConfig,
    _runtime: dict[str, Any],
) -> TaskGraphState:
    artifacts_by_type = {
        artifact_type: _latest_artifact_of_type(state, artifact_type)
        for artifact_type in config.input_artifacts
    }
    requirement_payload = _artifact_payload_dict(artifacts_by_type.get("REQUIREMENT_PACKAGE"))
    plan_payload = _artifact_payload_dict(artifacts_by_type.get("IMPLEMENTATION_PLAN"))
    diff_payload = _artifact_payload_dict(artifacts_by_type.get("DIFF_SUMMARY"))
    diff_preview_payload = _artifact_payload_dict(artifacts_by_type.get("DIFF_PREVIEW"))
    review_payload = _artifact_payload_dict(artifacts_by_type.get("DIFF_REVIEW_PACKAGE"))
    worktree_payload = _artifact_payload_dict(artifacts_by_type.get("WORKTREE_CREATED"))
    commit_payload = _artifact_payload_dict(artifacts_by_type.get("GIT_COMMIT_CREATED"))
    pr_payload = _artifact_payload_dict(artifacts_by_type.get("PR_RESULT"))

    changed_files = _dedupe_strings(
        [
            *_string_list(diff_payload.get("changed_files")),
            *_string_list(diff_payload.get("files_changed")),
            *_string_list(review_payload.get("changed_files")),
            *_string_list(commit_payload.get("changed_files")),
            *_string_list(diff_preview_payload.get("changed_files")),
            *_string_list(diff_preview_payload.get("files_touched")),
        ]
    )[: config.max_changed_files]
    test_results = _diff_review_test_results(
        [
            artifacts_by_type.get("VERIFY_RESULT"),
            _latest_artifact_of_type(state, "TEST_RESULT"),
        ]
    )
    review_test_results = review_payload.get("test_results")
    if test_results["status"] == "UNKNOWN" and isinstance(review_test_results, dict):
        test_results = review_test_results

    human_gate_decisions = state.get("project", {}).get("human_gate_decisions", [])
    if not isinstance(human_gate_decisions, list):
        human_gate_decisions = []

    report_generation_warnings = [
        f"Missing required artifact: {artifact_type}"
        for artifact_type in config.required_artifacts
        if artifacts_by_type.get(artifact_type) is None
    ]
    if artifacts_by_type.get("DIFF_SUMMARY") is None and (
        artifacts_by_type.get("GIT_COMMIT_CREATED") is not None
        or artifacts_by_type.get("DIFF_PREVIEW") is not None
    ):
        report_generation_warnings.append(
            "Missing DIFF_SUMMARY artifact; using commit or diff preview changed-files fallback."
        )
    known_issues = _dedupe_strings(
        [
            *_string_list(review_payload.get("unresolved_issues")),
            *_string_list(review_payload.get("risk_notes")),
            *report_generation_warnings,
        ]
    )
    if test_results.get("status") == "FAILED":
        known_issues.append("Verification or test result failed.")
    if pr_payload and pr_payload.get("created") is False:
        known_issues.append("Pull request creation failed.")
    merge_payload = _artifact_payload_dict(artifacts_by_type.get("MERGE_RESULT"))
    deployment_payload = _artifact_payload_dict(artifacts_by_type.get("DEPLOYMENT_RESULT"))
    if merge_payload and merge_payload.get("merged") is False:
        known_issues.append("Merge did not complete successfully.")
    if deployment_payload and deployment_payload.get("deployed") is False:
        known_issues.append("Deployment did not complete successfully.")
    known_issues = _dedupe_strings(known_issues)[: config.max_known_issues]

    follow_up_recommendations: list[str] = []
    recommendation = review_payload.get("recommendation")
    if recommendation and recommendation != "approve_for_pr":
        follow_up_recommendations.append(f"Review diff recommendation: {recommendation}.")
    if test_results.get("status") == "FAILED":
        follow_up_recommendations.append("Fix failing verification or test commands and rerun verification.")
    if pr_payload and pr_payload.get("created") is False:
        follow_up_recommendations.append("Review PR creation error and retry PR delivery.")
    if known_issues and not follow_up_recommendations:
        follow_up_recommendations.append("Review known issues before considering the task fully closed.")

    artifact_refs = {
        ref_key: _artifact_ref(artifacts_by_type.get(artifact_type))
        for artifact_type, ref_key in _ARTIFACT_REF_KEYS.items()
        if artifact_type in config.input_artifacts
    }
    pr_link = pr_payload.get("pr_link") or pr_payload.get("pr_url")
    head_commit = commit_payload.get("commit_sha") or worktree_payload.get("head_commit")
    worktree = {
        key: worktree_payload.get(key)
        for key in (
            "repo_path",
            "worktree_path",
            "branch_name",
            "base_ref",
            "base_branch",
            "base_commit",
            "head_commit",
            "status",
        )
        if key in worktree_payload
    }
    branch = {
        "base_ref": worktree_payload.get("base_ref") or worktree_payload.get("base_branch"),
        "base_commit": worktree_payload.get("base_commit"),
        "head_branch": commit_payload.get("branch_name") or worktree_payload.get("branch_name"),
        "head_commit": head_commit,
    }
    git_commit = {
        key: commit_payload.get(key)
        for key in ("cwd", "branch_name", "commit_sha", "message", "changed_files")
        if key in commit_payload
    }
    requirement_summary = _summary_from_payload(
        requirement_payload,
        ("summary", "package", "normalized_requirement", "requirement"),
    ) or state["description"].strip()
    implementation_summary = _summary_from_payload(
        plan_payload,
        ("summary", "plan", "steps"),
    ) or _summary_from_payload(diff_payload, ("summary", "notable_changes"))
    has_implementation_artifacts = any(
        artifacts_by_type.get(artifact_type)
        for artifact_type in (
            "IMPLEMENTATION_PLAN",
            "DIFF_SUMMARY",
            "DIFF_PREVIEW",
            "VERIFY_RESULT",
            "DIFF_REVIEW_PACKAGE",
            "WORKTREE_CREATED",
            "GIT_COMMIT_CREATED",
            "PR_RESULT",
            "MERGE_RESULT",
            "DEPLOYMENT_RESULT",
        )
    )
    task_summary = (
        f"Task completed with {len(changed_files)} changed file(s)."
        if has_implementation_artifacts or changed_files
        else "Task completed with requirement analysis result."
    )
    summary = "Generated delivery report."

    next_state = _append_artifact(
        state,
        stage="DELIVER",
        artifact_type="DELIVERY_REPORT",
        name="Delivery report",
        payload=_artifact_payload(
            stage="DELIVER",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=summary,
            ui_title="Delivery report",
            values={
                "status": "SUCCEEDED",
                "task_status": "SUCCEEDED",
                "task_summary": task_summary,
                "requirement_summary": requirement_summary,
                "implementation_summary": implementation_summary,
                "changed_files": changed_files,
                "test_results": test_results,
                "human_gate_decisions": human_gate_decisions,
                "worktree": worktree,
                "branch": {key: value for key, value in branch.items() if value is not None},
                "git_commit": git_commit,
                "pr_link": pr_link,
                "pr_result": _compact_delivery_result(
                    artifacts_by_type.get("PR_RESULT"),
                    ("created", "pr_url", "pr_link", "title", "base_branch", "head_branch", "draft"),
                ),
                "merge_result": _compact_delivery_result(
                    artifacts_by_type.get("MERGE_RESULT"),
                    ("merged", "target_branch", "source_branch", "commit", "summary"),
                ),
                "deployment_result": _compact_delivery_result(
                    artifacts_by_type.get("DEPLOYMENT_RESULT"),
                    ("deployed", "environment", "url", "summary"),
                ),
                "known_issues": known_issues,
                "follow_up_recommendations": _dedupe_strings(follow_up_recommendations),
                "artifact_refs": artifact_refs,
                "report_generation_warnings": report_generation_warnings,
            },
            preview_fields=[
                preview_field("Task status", "SUCCEEDED"),
                preview_field("Changed files", len(changed_files)),
                preview_field("Test status", test_results.get("status")),
                preview_field("Human gates", len(human_gate_decisions)),
                preview_field("PR", pr_link or "None"),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def verification_autofix(
    state: TaskGraphState,
    config: VerificationAutofixConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    default_command = state["project"].get("verify_command") or "python -m pytest"
    verified_state = _run_quality_command(
        state,
        config,
        runtime,
        default_argv=shlex.split(default_command),
        artifact_type="VERIFY_RESULT",
        name="Verification result",
        ui_title="Verification result",
    )
    if verified_state.get("status") == "SUCCEEDED":
        return verified_state

    analysis_state = _append_failure_analysis(verified_state)
    repair_plan_state = _append_repair_plan(
        analysis_state,
        max_fix_attempts=config.max_fix_attempts,
    )
    fix_log_state = _append_fix_attempt_log(repair_plan_state, max_fix_attempts=config.max_fix_attempts)
    gate_config = HumanGateConfig(
        gate_type=config.gate_type,
        title=config.gate_title,
        prompt=config.gate_prompt,
        allowed_actions=config.allowed_actions,
        on_request_changes="needs_human",
        on_reject="needs_human",
        risk_level=config.risk_level,
        display_artifacts=[
            HumanGateDisplayArtifact(node=config.display_node, artifact_type="VERIFY_RESULT"),
            HumanGateDisplayArtifact(node=config.display_node, artifact_type="FAILURE_ANALYSIS"),
            HumanGateDisplayArtifact(node=config.display_node, artifact_type="REPAIR_PLAN"),
            HumanGateDisplayArtifact(node=config.display_node, artifact_type="FIX_ATTEMPT_LOG"),
        ],
    )
    return human_gate(fix_log_state, gate_config, runtime)


def _append_failure_analysis(state: TaskGraphState) -> TaskGraphState:
    verify_artifact = _latest_artifact_of_type(state, "VERIFY_RESULT")
    verify_payload = verify_artifact.get("payload", {}) if verify_artifact else {}
    timed_out = bool(verify_payload.get("timed_out"))
    exit_code = verify_payload.get("exit_code")
    command = verify_payload.get("command") or "unknown"
    summary = (
        "Verification command timed out."
        if timed_out
        else f"Verification command failed with exit code {exit_code}."
    )
    values = {
        "status": "FAILED",
        "source_artifact_type": verify_artifact.get("type") if verify_artifact else None,
        "source_artifact_sequence": verify_artifact.get("sequence") if verify_artifact else None,
        "command": command,
        "argv": verify_payload.get("argv"),
        "cwd": verify_payload.get("cwd"),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "stdout": verify_payload.get("stdout", ""),
        "stderr": verify_payload.get("stderr", ""),
        "summary": summary,
        "suggested_next_steps": [
            "Review stdout and stderr from the verification result.",
            "Provide additional guidance or run a targeted fix workflow.",
        ],
    }
    return _append_artifact(
        state,
        stage="VERIFY",
        stage_status=STAGE_STATUS_FAILED,
        artifact_type="FAILURE_ANALYSIS",
        name="Failure analysis",
        payload=_artifact_payload(
            stage="VERIFY",
            stage_status=STAGE_STATUS_FAILED,
            summary=summary,
            ui_title="Failure analysis",
            values=values,
            preview_fields=[
                preview_field("Command", command),
                preview_field("Exit code", exit_code),
                preview_field("Timed out", timed_out),
            ],
        ),
    )


def _append_repair_plan(state: TaskGraphState, *, max_fix_attempts: int) -> TaskGraphState:
    verify_artifact = _latest_artifact_of_type(state, "VERIFY_RESULT")
    analysis_artifact = _latest_artifact_of_type(state, "FAILURE_ANALYSIS")
    verify_payload = verify_artifact.get("payload", {}) if verify_artifact else {}
    analysis_payload = analysis_artifact.get("payload", {}) if analysis_artifact else {}
    command = verify_payload.get("command") or analysis_payload.get("command") or "unknown"
    stdout = str(verify_payload.get("stdout") or "")
    stderr = str(verify_payload.get("stderr") or "")
    output_excerpt = (stdout + "\n" + stderr).strip()[-4000:]
    escalation_required = max_fix_attempts <= 0
    status = "needs_human" if escalation_required else "planned"
    summary = (
        "Verification failed; repair plan requires human intervention."
        if escalation_required
        else "Verification failed; generated bounded repair plan."
    )
    values = {
        "status": status,
        "source_artifact_type": verify_artifact.get("type") if verify_artifact else None,
        "source_artifact_sequence": verify_artifact.get("sequence") if verify_artifact else None,
        "failure_analysis_sequence": analysis_artifact.get("sequence") if analysis_artifact else None,
        "command": command,
        "argv": verify_payload.get("argv") or analysis_payload.get("argv"),
        "cwd": verify_payload.get("cwd") or analysis_payload.get("cwd"),
        "exit_code": verify_payload.get("exit_code") or analysis_payload.get("exit_code"),
        "timed_out": bool(verify_payload.get("timed_out") or analysis_payload.get("timed_out")),
        "current_attempt": 0,
        "max_attempts": max_fix_attempts,
        "output_excerpt": output_excerpt,
        "repair_steps": [
            "Inspect the failing verification output and identify the smallest safe code or test change.",
            "Apply any repair only in the isolated worktree or permitted paths.",
            "Run the failing verification command again after repair.",
            "Escalate to a human if the bounded repair budget is exhausted or the failure suggests drift.",
        ],
        "drift_detection": {
            "required": True,
            "status": "not_run_in_verification_autofix_mvp",
            "recommendation": "Check PatchSet base commit and changed paths before integration.",
        },
        "escalation_required": escalation_required,
        "escalation_reason": "automatic repair attempts are disabled" if escalation_required else None,
    }
    return _append_artifact(
        state,
        stage="VERIFY",
        stage_status=STAGE_STATUS_FAILED,
        artifact_type="REPAIR_PLAN",
        name="Repair plan",
        payload=_artifact_payload(
            stage="VERIFY",
            stage_status=STAGE_STATUS_FAILED,
            summary=summary,
            ui_title="Repair plan",
            values=values,
            preview_fields=[
                preview_field("Status", status),
                preview_field("Max attempts", max_fix_attempts),
                preview_field("Exit code", values["exit_code"]),
            ],
        ),
    )


def _append_fix_attempt_log(state: TaskGraphState, *, max_fix_attempts: int) -> TaskGraphState:
    values = {
        "status": "not_attempted",
        "attempts": 0,
        "max_attempts": max_fix_attempts,
        "reason": "Auto-fix loop is not enabled in MVP.",
        "verification_passed_after_fix": False,
    }
    return _append_artifact(
        state,
        stage="VERIFY",
        artifact_type="FIX_ATTEMPT_LOG",
        name="Fix attempt log",
        payload=_artifact_payload(
            stage="VERIFY",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Auto-fix loop is not enabled in MVP.",
            ui_title="Fix attempt log",
            values=values,
            preview_fields=[
                preview_field("Attempts", 0),
                preview_field("Max attempts", max_fix_attempts),
                preview_field("Status", "not_attempted"),
            ],
        ),
    )


def _latest_artifact_of_type(state: TaskGraphState, artifact_type: str) -> dict[str, Any] | None:
    for artifact in reversed(state["artifacts"]):
        if artifact.get("type") == artifact_type:
            return artifact
    return None


def _latest_artifact_by_node_or_type(
    state: TaskGraphState,
    node_id: str | None,
    artifact_types: tuple[str, ...],
) -> dict[str, Any] | None:
    for artifact in reversed(state["artifacts"]):
        payload = _artifact_payload_dict(artifact)
        if node_id and payload.get("node_id") == node_id:
            return artifact
        if artifact.get("type") in artifact_types:
            return artifact
    return None


def _first_non_empty(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None and str(value).strip() else None
    except (TypeError, ValueError):
        return None


def _pr_source_artifacts(state: TaskGraphState) -> dict[str, int | None]:
    return {
        artifact_type: (
            artifact.get("sequence")
            if (artifact := _latest_artifact_of_type(state, artifact_type)) is not None
            else None
        )
        for artifact_type in (
            "DIFF_REVIEW_PACKAGE",
            "DIFF_SUMMARY",
            "VERIFY_RESULT",
            "TEST_RESULT",
            "CHANGED_FILES",
        )
    }


def _build_pr_body(state: TaskGraphState) -> str:
    diff_review_payload = _artifact_payload_dict(_latest_artifact_of_type(state, "DIFF_REVIEW_PACKAGE"))
    diff_payload = _artifact_payload_dict(_latest_artifact_of_type(state, "DIFF_SUMMARY"))
    changed_payload = _artifact_payload_dict(_latest_artifact_of_type(state, "CHANGED_FILES"))
    changed_files = _dedupe_strings(
        [
            *_string_list(diff_review_payload.get("changed_files")),
            *_string_list(diff_payload.get("changed_files")),
            *_string_list(diff_payload.get("files_changed")),
            *_string_list(changed_payload.get("changed_files")),
            *_string_list(changed_payload.get("files_changed")),
            *_string_list(changed_payload.get("files")),
            *_string_list(changed_payload.get("paths")),
        ]
    )
    test_results = diff_review_payload.get("test_results")
    test_status = test_results.get("status") if isinstance(test_results, dict) else None
    risk_notes = _string_list(diff_review_payload.get("risk_notes"))
    unresolved_issues = _string_list(diff_review_payload.get("unresolved_issues"))
    notable_diffs = _string_list(diff_review_payload.get("notable_diffs")) or _string_list(
        diff_payload.get("notable_changes")
    )
    sections = [
        f"# {state['title']}",
        "",
        "## Requirement",
        state["description"].strip() or "No task description provided.",
        "",
        "## Change Summary",
        _compact_summary(diff_review_payload, "summary")
        or _compact_summary(diff_payload, "summary")
        or "No diff summary artifact was available.",
    ]
    if changed_files:
        sections.extend(["", "## Changed Files", *_format_markdown_items(changed_files, 30)])
    if notable_diffs:
        sections.extend(["", "## Notable Changes", *_format_markdown_items(notable_diffs, 10)])
    sections.extend(
        [
            "",
            "## Verification",
            f"Status: {test_status or 'UNKNOWN'}",
        ]
    )
    if risk_notes:
        sections.extend(["", "## Risk Notes", *_format_markdown_items(risk_notes, 10)])
    if unresolved_issues:
        sections.extend(["", "## Unresolved Issues", *_format_markdown_items(unresolved_issues, 10)])
    sections.extend(
        [
            "",
            "---",
            "Created by task-manager Stage 6 PR delivery after human-gated diff review.",
        ]
    )
    return "\n".join(sections)


def _format_markdown_items(values: list[str], limit: int) -> list[str]:
    items = [f"- {value}" for value in values[:limit]]
    if len(values) > limit:
        items.append(f"- ... and {len(values) - limit} more")
    return items


def _extract_first_url(value: str) -> str | None:
    match = re.search(r"https?://\S+", value)
    return match.group(0).rstrip(".,);]") if match else None


def _artifact_payload_dict(artifact: dict[str, Any] | None) -> dict[str, Any]:
    payload = artifact.get("payload") if artifact else None
    return payload if isinstance(payload, dict) else {}


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item is not None and str(item)]
    return [str(value)]


def _dedupe_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    deduped: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        deduped.append(value)
    return deduped


def _truncate_text(value: str, max_chars: int) -> tuple[str, bool]:
    if max_chars <= 0:
        return "", bool(value)
    if len(value) <= max_chars:
        return value, False
    return value[:max_chars], True


def _compact_summary(payload: dict[str, Any], preferred_key: str) -> str | None:
    value = payload.get(preferred_key) or payload.get("summary")
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, list):
        return "; ".join(str(item) for item in value[:5])[:500]
    if value is not None:
        return str(value)[:500]
    return None


def _diff_review_requirement_coverage(
    requirement_artifact: dict[str, Any] | None,
    plan_artifact: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    requirement_payload = _artifact_payload_dict(requirement_artifact)
    plan_payload = _artifact_payload_dict(plan_artifact)
    return [
        {
            "source": "REQUIREMENT_PACKAGE",
            "status": "available" if requirement_artifact else "missing",
            "summary": _compact_summary(requirement_payload, "package"),
        },
        {
            "source": "IMPLEMENTATION_PLAN",
            "status": "available" if plan_artifact else "missing",
            "summary": _compact_summary(plan_payload, "plan"),
        },
    ]


def _notable_diffs(
    diff_payload: dict[str, Any], changed_files: list[str], max_notable_diffs: int
) -> list[str]:
    notable = _string_list(diff_payload.get("notable_changes"))
    if not notable:
        notable = [f"Updated {path}" for path in changed_files]
    return notable[:max_notable_diffs]


def _diff_review_command_summary(artifact: dict[str, Any]) -> dict[str, Any]:
    payload = _artifact_payload_dict(artifact)
    return {
        "artifact_type": artifact.get("type"),
        "artifact_sequence": artifact.get("sequence"),
        "command": payload.get("command"),
        "argv": payload.get("argv"),
        "cwd": payload.get("cwd"),
        "exit_code": payload.get("exit_code"),
        "passed": payload.get("passed"),
        "accepted": payload.get("accepted", payload.get("passed")),
        "timed_out": payload.get("timed_out", False),
        "duration_ms": payload.get("duration_ms"),
        "summary": payload.get("summary"),
        "stage_status": payload.get("stage_status") or artifact.get("stage_status"),
    }


def _diff_review_test_results(artifacts: list[dict[str, Any] | None]) -> dict[str, Any]:
    commands = [_diff_review_command_summary(artifact) for artifact in artifacts if artifact is not None]
    if not commands:
        status = "UNKNOWN"
    elif any(
        command.get("accepted") is False or command.get("stage_status") == STAGE_STATUS_FAILED
        for command in commands
    ):
        status = "FAILED"
    elif any(command.get("stage_status") == STAGE_STATUS_SKIPPED for command in commands):
        status = "SKIPPED"
    elif all(command.get("accepted", command.get("passed")) for command in commands):
        status = "SUCCEEDED"
    else:
        status = "UNKNOWN"
    return {"status": status, "commands": commands}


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
    allow_exit_codes: tuple[int, ...] = (),
    allowed_exit_markers: tuple[str, ...] = (),
    allowed_exit_summary: str | None = None,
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
        allow_exit_codes=allow_exit_codes,
        allowed_exit_markers=allowed_exit_markers,
        allowed_exit_summary=allowed_exit_summary,
    )


def _ensure_command_allowed_by_name(command: str, permissions: dict[str, Any]) -> None:
    generic._ensure_command_allowed([command], permissions)


def _resolve_worktree_dir(repo_root: Path, raw_path: str) -> Path:
    if not raw_path:
        raise generic.PermissionError("worktree_dir is required")
    normalized_path = PurePosixPath(str(raw_path).replace("\\", "/"))
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        target_path = candidate.resolve()
        if target_path == repo_root.resolve():
            raise generic.PermissionError(f"Invalid worktree_dir: {raw_path}")
        if {part.lower() for part in target_path.parts} & {".git", ".task-manager"}:
            raise generic.PermissionError(f"Invalid worktree_dir: {raw_path}")
        return target_path
    if ".." in normalized_path.parts:
        raise generic.PermissionError(f"Invalid worktree_dir: {raw_path}")
    if normalized_path.as_posix() == ".task-manager/worktrees":
        root = repo_root.resolve()
        lexical_target = root / ".task-manager" / "worktrees"
        target_path = lexical_target.resolve()
        if target_path != lexical_target:
            raise generic.PermissionError(f"Invalid worktree_dir: {raw_path}")
        return target_path
    relative_path, target_path = generic._resolve_project_path(repo_root, normalized_path.as_posix())
    if relative_path == "." or ".git" in relative_path.split("/"):
        raise generic.PermissionError(f"Invalid worktree_dir: {raw_path}")
    return target_path


def _resolve_git_cwd(repo_root: Path, raw_cwd: str) -> Path:
    candidate = Path(raw_cwd).expanduser()
    if candidate.is_absolute():
        resolved = candidate.resolve()
        if generic._is_relative_to(resolved, repo_root.resolve()):
            return generic._resolve_cwd(repo_root, raw_cwd)
        if ".git" in resolved.parts:
            raise generic.PermissionError(f"Invalid git cwd: {raw_cwd}")
        return resolved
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


def _sanitize_branch_name(value: str) -> str:
    branch_name = value.strip()
    if not branch_name:
        raise generic.PermissionError("Git branch name is required")
    if branch_name.startswith("-"):
        raise generic.PermissionError(f"Git branch name cannot start with '-': {value}")
    if any(part in {"", ".", ".."} for part in branch_name.split("/")):
        raise generic.PermissionError(f"Invalid git branch name: {value}")
    return branch_name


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
    allow_exit_codes: tuple[int, ...] = (),
    allowed_exit_markers: tuple[str, ...] = (),
    allowed_exit_summary: str | None = None,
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
    output_text = f"{stdout}\n{stderr}"
    has_allowed_marker = not allowed_exit_markers or any(
        marker in output_text for marker in allowed_exit_markers
    )
    allowed_exit = exit_code in allow_exit_codes and has_allowed_marker and not timed_out
    accepted = passed or allowed_exit
    stage_status = (
        STAGE_STATUS_COMPLETED
        if passed
        else STAGE_STATUS_SKIPPED
        if allowed_exit
        else STAGE_STATUS_FAILED
    )
    if passed:
        summary = success_summary
    elif allowed_exit:
        summary = allowed_exit_summary or success_summary
    else:
        summary = failure_summary
    payload = _artifact_payload(
        stage=stage,
        stage_status=stage_status,
        summary=summary,
        ui_title=ui_title,
        values={
            "command": " ".join(rendered_argv),
            "argv": rendered_argv,
            "cwd": str(resolved_cwd),
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
            "passed": passed,
            "accepted": accepted,
            "allowed_exit_code": allowed_exit,
            "duration_ms": duration_ms,
            "timed_out": timed_out,
        },
        preview_fields=[
            preview_field("Passed", passed),
            preview_field("Accepted", accepted),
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
    return {**next_state, "status": "SUCCEEDED" if accepted else "FAILED"}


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

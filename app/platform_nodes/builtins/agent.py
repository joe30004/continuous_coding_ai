import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.graph.schemas import STAGE_STATUS_COMPLETED, STAGE_STATUS_FAILED
from app.graph.task_graph import TaskGraphState, _append_artifact, _artifact_payload, preview_field
from app.observability.logging import get_logger, log_event
from app.platform_nodes.agent_backends import (
    AgentBackendConfig,
    AgentBackendError,
    AgentPatchResponse,
    AgentTextResponse,
    LocalCliBackendConfig,
    build_agent_patch_backend,
    build_agent_text_backend,
)
from app.platform_nodes.agent_backends.profiles import (
    DEFAULT_PATCH_LOCAL_CLI_PROFILE,
    resolve_local_cli_backend_config,
)
from app.platform_nodes.builtins import generic
from app.platform_nodes.runtime_limits import resolve_runtime_limits
from app.workflows.compiler import NodeFailedWithState
from app.workflows.isolation import normalize_permission_patterns, patterns_cover

logger = get_logger(__name__)

EffortLevel = Literal["low", "medium", "high", "xhigh", "max"]


def _duration_ms(started_at: float) -> float:
    return round((time.monotonic() - started_at) * 1000, 3)


def _default_patch_local_cli_backend() -> LocalCliBackendConfig:
    return LocalCliBackendConfig(profile=DEFAULT_PATCH_LOCAL_CLI_PROFILE)


class AgentImplementBaseConfig(BaseModel):
    instruction: str | None = None
    allowed_paths: list[str] = Field(min_length=1)
    model: str = "claude-opus-4-8"
    effort: EffortLevel = "high"
    max_tokens: int = Field(default=64000, gt=0, le=128000)
    context_artifact_limit: int = Field(default=5, ge=0, le=20)

    model_config = ConfigDict(extra="forbid")


class RequirementBreakdownConfig(BaseModel):
    instruction: str | None = None
    model: str = "claude-opus-4-8"
    effort: EffortLevel = "high"
    max_tokens: int = Field(default=16000, gt=0, le=128000)
    context_artifact_limit: int = Field(default=5, ge=0, le=20)
    backend: AgentBackendConfig = Field(default_factory=LocalCliBackendConfig)

    model_config = ConfigDict(extra="forbid")


class AgentExploreConfig(BaseModel):
    instruction: str | None = None
    model: str = "claude-opus-4-8"
    effort: EffortLevel = "high"
    max_tokens: int = Field(default=16000, gt=0, le=128000)
    context_artifact_limit: int = Field(default=5, ge=0, le=20)
    backend: AgentBackendConfig = Field(default_factory=LocalCliBackendConfig)

    model_config = ConfigDict(extra="forbid")


class AgentPlanConfig(BaseModel):
    instruction: str | None = None
    model: str = "claude-opus-4-8"
    effort: EffortLevel = "high"
    max_tokens: int = Field(default=16000, gt=0, le=128000)
    context_artifact_limit: int = Field(default=8, ge=0, le=20)
    backend: AgentBackendConfig = Field(default_factory=LocalCliBackendConfig)

    model_config = ConfigDict(extra="forbid")


class AgentImplementConfig(AgentImplementBaseConfig):
    backend: AgentBackendConfig = Field(default_factory=_default_patch_local_cli_backend)


class AgentImplementCliConfig(AgentImplementBaseConfig):
    backend: LocalCliBackendConfig = Field(default_factory=_default_patch_local_cli_backend)


class AgentImplementInWorktreeConfig(AgentImplementConfig):
    worktree_path: str


class AgentReviewConfig(BaseModel):
    instruction: str | None = None
    cwd: str | None = None
    model: str = "claude-opus-4-8"
    effort: EffortLevel = "high"
    max_tokens: int = Field(default=64000, gt=0, le=128000)
    context_artifact_limit: int = Field(default=10, ge=0, le=20)
    include_paths: list[str] = Field(default_factory=list)
    max_file_bytes: int = Field(default=65536, gt=0, le=262144)
    backend: AgentBackendConfig = Field(default_factory=_default_patch_local_cli_backend)

    model_config = ConfigDict(extra="forbid")


class DiffSummaryConfig(BaseModel):
    source_node: str | None = None
    max_diff_chars: int = Field(default=12000, ge=0, le=100000)
    include_diff: bool = True

    model_config = ConfigDict(extra="forbid")


AgentReviewResponse = AgentTextResponse


_RAW_RESPONSE_TEXT_LIMIT = 20000


@dataclass(frozen=True)
class PatchExtractionResult:
    patch_text: str
    response: AgentPatchResponse
    initial_response: AgentPatchResponse
    retry_response: AgentPatchResponse | None
    initial_error: str | None
    retry_error: str | None

    @property
    def retry_attempted(self) -> bool:
        return self.retry_response is not None

    @property
    def retry_succeeded(self) -> bool:
        return self.retry_response is not None and self.retry_error is None


@dataclass(frozen=True)
class PatchExtractionFailure(Exception):
    initial_response: AgentPatchResponse
    retry_response: AgentPatchResponse | None
    initial_error: str
    retry_error: str | None

    def __str__(self) -> str:
        return self.retry_error or self.initial_error



def _response_usage_metadata(response: AgentTextResponse) -> dict[str, Any] | None:
    return response.usage.to_metadata() if response.usage else None


def _ensure_project_budget_available(state: TaskGraphState) -> None:
    from app.db.repository import TaskRepository, current_timestamp

    project_id = state.get("project", {}).get("id")
    if not isinstance(project_id, str) or not project_id:
        return
    repository = TaskRepository()
    agent = repository.get_project_agent_for_project(project_id)
    if agent is None or agent.daily_budget is None:
        return
    usage = repository.get_project_budget_usage(
        project_id=project_id,
        usage_date=current_timestamp()[:10],
    )
    if float(usage["cost"]) < agent.daily_budget:
        return
    raise RuntimeError(
        f"Project daily budget exhausted for {project_id}: "
        f"{usage['cost']} >= {agent.daily_budget}"
    )


SYSTEM_PROMPT = (
    "You are an implementation agent for a YAML-configured task workflow platform.\n"
    "Output raw unified diff only. Do not output prose, summaries, explanations, "
    "Markdown fences, bullets, or JSON.\n"
    "The first non-whitespace line must start with '--- '. Include '--- a/path', "
    "'+++ b/path', and at least one '@@' hunk.\n"
    "Use paths relative to the project root and only paths allowed by the task. "
    "Do not modify files directly.\n"
    "The patch will be validated and reviewed by a human before it can be applied."
)

REVIEW_SYSTEM_PROMPT = (
    "You are a read-only review agent for a YAML-configured task workflow platform.\n"
    "Return a concise review report with findings, risks, and recommended follow-ups.\n"
    "Do not produce a patch. Do not write files."
)

REQUIREMENT_BREAKDOWN_SYSTEM_PROMPT = (
    "You are a product requirement analyst for a YAML-configured task workflow platform.\n"
    "Break the user's request into a concise implementation package for downstream agents.\n"
    "Do not write code or modify files."
)

AGENT_EXPLORE_SYSTEM_PROMPT = (
    "You are a read-only repository exploration agent for a YAML-configured task workflow platform.\n"
    "Locate relevant files and symbols, summarize impact, evidence, risks, and verification ideas.\n"
    "Do not produce a patch. Do not write code or modify files."
)

AGENT_PLAN_SYSTEM_PROMPT = (
    "You are a technical implementation planner for a YAML-configured task workflow platform.\n"
    "Create a clear, reviewable implementation plan from confirmed requirements and project context.\n"
    "Do not produce a patch. Do not write code or modify files."
)


def requirement_breakdown(
    state: TaskGraphState,
    config: RequirementBreakdownConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    permissions = runtime.get("permissions", {})
    instruction = (
        generic._render_template(config.instruction, state)
        if config.instruction is not None
        else state["description"]
    )
    prompt = _build_requirement_prompt(state, config, instruction)
    _ensure_project_budget_available(state)
    response = _generate_backend_response(
        prompt,
        config,
        generic._project_root(state),
        permissions,
        system_prompt=REQUIREMENT_BREAKDOWN_SYSTEM_PROMPT,
        output_label="requirement package",
    )
    next_state = _append_artifact(
        state,
        stage="PLAN",
        artifact_type="REQUIREMENT_PACKAGE",
        name="Requirement package",
        payload=_artifact_payload(
            stage="PLAN",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Generated requirement breakdown package.",
            ui_title="Requirement package",
            values={
                "package": response.text,
                "backend_type": config.backend.type,
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "usage": _response_usage_metadata(response),
            },
            preview_fields=[
                preview_field("Backend", config.backend.type),
                preview_field("Model", config.model),
                preview_field("Effort", config.effort),
                preview_field("Package chars", len(response.text)),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def agent_explore(
    state: TaskGraphState,
    config: AgentExploreConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    permissions = runtime.get("permissions", {})
    instruction = (
        generic._render_template(config.instruction, state)
        if config.instruction is not None
        else "Explore the repository context for this task without modifying files."
    )
    prompt = _build_agent_explore_prompt(state, config, instruction)
    _ensure_project_budget_available(state)
    response = _generate_backend_response(
        prompt,
        config,
        generic._project_root(state),
        permissions,
        system_prompt=AGENT_EXPLORE_SYSTEM_PROMPT,
        output_label="explore report",
    )
    next_state = _append_artifact(
        state,
        stage="EXPLORE",
        artifact_type="EXPLORE_REPORT",
        name="Explore report",
        payload=_artifact_payload(
            stage="EXPLORE",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Generated read-only repository exploration report.",
            ui_title="Explore report",
            values={
                "report": response.text,
                "backend_type": config.backend.type,
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "usage": _response_usage_metadata(response),
            },
            preview_fields=[
                preview_field("Backend", config.backend.type),
                preview_field("Model", config.model),
                preview_field("Effort", config.effort),
                preview_field("Report chars", len(response.text)),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def agent_plan(
    state: TaskGraphState,
    config: AgentPlanConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    permissions = runtime.get("permissions", {})
    instruction = (
        generic._render_template(config.instruction, state)
        if config.instruction is not None
        else "Generate an implementation plan from the confirmed requirement package."
    )
    prompt = _build_agent_plan_prompt(state, config, instruction)
    _ensure_project_budget_available(state)
    response = _generate_backend_response(
        prompt,
        config,
        generic._project_root(state),
        permissions,
        system_prompt=AGENT_PLAN_SYSTEM_PROMPT,
        output_label="implementation plan",
    )
    next_state = _append_artifact(
        state,
        stage="PLAN",
        artifact_type="IMPLEMENTATION_PLAN",
        name="Implementation plan",
        payload=_artifact_payload(
            stage="PLAN",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Generated implementation plan.",
            ui_title="Implementation plan",
            values={
                "plan": response.text,
                "backend_type": config.backend.type,
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "usage": _response_usage_metadata(response),
            },
            preview_fields=[
                preview_field("Backend", config.backend.type),
                preview_field("Model", config.model),
                preview_field("Effort", config.effort),
                preview_field("Plan chars", len(response.text)),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def agent_implement(
    state: TaskGraphState,
    config: AgentImplementConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    return _run_agent_implement(
        state,
        config,
        runtime,
        source="agent_implement",
    )


def agent_implement_cli(
    state: TaskGraphState,
    config: AgentImplementCliConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    return _run_agent_implement(
        state,
        config,
        runtime,
        source="agent_implement_cli",
    )


def _effective_agent_paths(
    config_paths: list[str], runtime: dict[str, Any]
) -> tuple[list[str], list[str], str, bool]:
    _ensure_allowed_patterns_are_safe(config_paths)
    execution_scope = runtime.get("execution_scope")
    if not isinstance(execution_scope, dict) or not execution_scope.get("required"):
        return list(config_paths), [], "workflow_fallback", True
    case_sensitive = bool(execution_scope.get("case_sensitive", True))
    allowed = normalize_permission_patterns(
        execution_scope.get("write_allow") or [], case_sensitive=case_sensitive
    )
    denied = normalize_permission_patterns(
        execution_scope.get("write_deny") or [], case_sensitive=case_sensitive
    )
    maximums = normalize_permission_patterns(
        runtime.get("workflow_permissions", {}).get("filesystem", {}).get("write", []),
        case_sensitive=case_sensitive,
    )
    if not allowed:
        raise generic.PermissionError("Task execution scope has no writable paths")
    for pattern in allowed:
        if not patterns_cover(maximums, pattern, case_sensitive=case_sensitive):
            raise generic.PermissionError(
                f"Task execution scope exceeds workflow filesystem.write maximum: {pattern}"
            )
    return (
        allowed,
        denied,
        str(execution_scope.get("source") or "task_execution_scope"),
        case_sensitive,
    )


def _worktree_snapshot_metadata(repo_root: Path) -> dict[str, Any]:
    snapshot = generic.snapshot_worktree(repo_root)
    return {"digest": snapshot.digest, "file_count": len(snapshot.paths)}


def _local_cli_preflight_metadata(
    *,
    config: AgentImplementConfig | AgentImplementCliConfig | AgentImplementInWorktreeConfig,
    repo_root: Path,
    effective_paths: list[str],
    denied_paths: list[str],
    scope_source: str,
) -> dict[str, Any]:
    if config.backend.type != "local_cli":
        return {}
    runtime_limits = resolve_runtime_limits()
    resolved = resolve_local_cli_backend_config(
        config.backend,
        default_timeout_seconds=runtime_limits.agent_backend_timeout_seconds,
    )
    metadata: dict[str, Any] = {
        "backend_type": "local_cli",
        "profile": resolved.profile,
        "command": resolved.command,
        "effective_timeout_seconds": resolved.timeout_seconds,
        "graph_activity_timeout_seconds": runtime_limits.task_graph_activity_timeout_seconds,
        "repo_root": str(repo_root),
        "allowed_paths": list(effective_paths),
        "denied_paths": list(denied_paths),
        "scope_source": scope_source,
    }
    if not repo_root.exists() or not repo_root.is_dir():
        raise AgentBackendError(
            f"Local CLI repo root is not a directory: {repo_root}",
            diagnostics={**metadata, "failure_kind": "local_cli_preflight_failed"},
        )
    metadata["worktree_snapshot"] = _worktree_snapshot_metadata(repo_root)
    return metadata


def _attach_preflight_diagnostics(exc: BaseException, metadata: dict[str, Any]) -> None:
    if not metadata or not isinstance(exc, AgentBackendError):
        return
    diagnostics = dict(getattr(exc, "diagnostics", {}) or {})
    diagnostics.setdefault("preflight", metadata)
    exc.diagnostics = diagnostics


def agent_implement_in_worktree(
    state: TaskGraphState,
    config: AgentImplementInWorktreeConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    worktree_path = generic._render_template(config.worktree_path, state)
    worktree_root = Path(worktree_path).resolve()
    if not worktree_root.exists() or not worktree_root.is_dir():
        raise generic.PermissionError(f"Worktree path is not a directory: {worktree_root}")

    worktree_state = {**state, "project": {**state["project"], "repo_path": str(worktree_root)}}
    permissions = runtime.get("permissions", {})
    effective_paths, denied_paths, scope_source, case_sensitive = _effective_agent_paths(
        config.allowed_paths,
        runtime,
    )
    instruction = (
        generic._render_template(config.instruction, worktree_state)
        if config.instruction is not None
        else state["description"]
    )
    prompt = _build_patch_prompt(
        worktree_state,
        config,
        instruction,
        allowed_paths=effective_paths,
        denied_paths=denied_paths,
    )
    preflight = _local_cli_preflight_metadata(
        config=config,
        repo_root=worktree_root,
        effective_paths=effective_paths,
        denied_paths=denied_paths,
        scope_source=scope_source,
    )
    _ensure_project_budget_available(worktree_state)
    try:
        patch_result = _generate_extractable_patch(prompt, config, worktree_root, permissions)
    except AgentBackendError as exc:
        _attach_preflight_diagnostics(exc, preflight)
        raise
    except PatchExtractionFailure as exc:
        failed_state = _append_patch_extraction_failed_artifact(
            state,
            config,
            exc,
            source="agent_implement_in_worktree",
            applied=False,
            worktree_path=str(worktree_root),
        )
        raise NodeFailedWithState(failed_state, ValueError(str(exc))) from exc
    response = patch_result.response
    patch_text = patch_result.patch_text
    patched_files = generic._parse_unified_patch(patch_text, worktree_root)
    touched_files = sorted(patched_files)

    prepared_files = []
    for relative_path in touched_files:
        _ensure_agent_path_allowed(
            relative_path, effective_paths, case_sensitive=case_sensitive
        )
        if generic._matches_any(
            relative_path, denied_paths, case_sensitive=case_sensitive
        ):
            raise generic.PermissionError(
                f"Patch path is denied by task execution scope: {relative_path}"
            )
        generic._ensure_write_allowed(relative_path, permissions)
        _safe_relative_path, target_path = generic._resolve_project_path(
            worktree_root,
            relative_path,
        )
        prepared_files.append((relative_path, target_path, patched_files[relative_path]))

    for _relative_path, target_path, patched_content in prepared_files:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(patched_content, encoding="utf-8")

    try:
        canonical_patch = generic.git_worktree_diff(worktree_root)
        patch_text = canonical_patch.diff
        touched_files = sorted(canonical_patch.affected_paths)
    except ValueError:
        canonical_patch = generic.canonicalize_unified_patch(patch_text, repo_root=worktree_root)
        patch_text = canonical_patch.diff
        touched_files = sorted(canonical_patch.affected_paths)
    for relative_path in touched_files:
        _ensure_agent_path_allowed(
            relative_path, effective_paths, case_sensitive=case_sensitive
        )
        if generic._matches_any(
            relative_path, denied_paths, case_sensitive=case_sensitive
        ):
            raise generic.PermissionError(
                f"Patch path is denied by task execution scope: {relative_path}"
            )
        generic._ensure_write_allowed(relative_path, permissions)
        generic._resolve_project_path(worktree_root, relative_path)

    backend_type = config.backend.type
    diff_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="DIFF_PREVIEW",
        name="Agent worktree patch",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Applied agent patch in worktree for {len(touched_files)} file(s).",
            ui_title="Agent worktree patch",
            values={
                "diff": patch_text,
                "files": touched_files,
                "applied": True,
                "source": "agent_implement_in_worktree",
                "scope_source": scope_source,
                "allowed_paths": effective_paths,
                "denied_paths": denied_paths,
                "backend_type": backend_type,
                "worktree_path": str(worktree_root),
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "usage": _response_usage_metadata(response),
                "diff_extraction_retry_attempted": patch_result.retry_attempted,
                "diff_extraction_retry_succeeded": patch_result.retry_succeeded,
                "initial_request_id": patch_result.initial_response.request_id,
                "retry_request_id": patch_result.retry_response.request_id
                if patch_result.retry_response
                else None,
            },
            preview_fields=[
                preview_field("Files", len(touched_files)),
                preview_field("Applied", True),
                preview_field("Backend", backend_type),
                preview_field("Model", config.model),
            ],
        ),
    )
    result_state = _append_artifact(
        diff_state,
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        name="Agent worktree implementation result",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Applied generated patch inside the worktree.",
            ui_title="Agent worktree implementation result",
            values={
                "status": "patch_applied",
                "applied": True,
                "files_touched": touched_files,
                "allowed_paths": effective_paths,
                "denied_paths": denied_paths,
                "scope_source": scope_source,
                "diff": patch_text,
                "backend_type": backend_type,
                "worktree_path": str(worktree_root),
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "usage": _response_usage_metadata(response),
                "diff_extraction_retry_attempted": patch_result.retry_attempted,
                "diff_extraction_retry_succeeded": patch_result.retry_succeeded,
                "initial_request_id": patch_result.initial_response.request_id,
                "retry_request_id": patch_result.retry_response.request_id
                if patch_result.retry_response
                else None,
            },
            preview_fields=[
                preview_field("Status", "patch_applied"),
                preview_field("Applied", True),
                preview_field("Files touched", len(touched_files)),
            ],
        ),
    )
    return {**result_state, "status": "SUCCEEDED"}


def _run_agent_implement(
    state: TaskGraphState,
    config: AgentImplementConfig | AgentImplementCliConfig,
    runtime: dict[str, Any],
    *,
    source: str,
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    effective_paths, denied_paths, scope_source, case_sensitive = _effective_agent_paths(
        config.allowed_paths,
        runtime,
    )

    instruction = (
        generic._render_template(config.instruction, state)
        if config.instruction is not None
        else state["description"]
    )
    prompt = _build_patch_prompt(
        state,
        config,
        instruction,
        allowed_paths=effective_paths,
        denied_paths=denied_paths,
    )
    preflight = _local_cli_preflight_metadata(
        config=config,
        repo_root=repo_root,
        effective_paths=effective_paths,
        denied_paths=denied_paths,
        scope_source=scope_source,
    )
    _ensure_project_budget_available(state)
    started_at = time.monotonic()
    log_event(
        logger,
        "agent.patch_generation.started",
        task_id=state["task_id"],
        source=source,
        backend_type=config.backend.type,
        model=config.model,
        effort=config.effort,
    )
    try:
        patch_result = _generate_extractable_patch(prompt, config, repo_root, permissions)
    except AgentBackendError as exc:
        _attach_preflight_diagnostics(exc, preflight)
        raise
    except PatchExtractionFailure as exc:
        log_event(
            logger,
            "agent.patch_generation.failed",
            level="warning",
            task_id=state["task_id"],
            source=source,
            backend_type=config.backend.type,
            model=config.model,
            effort=config.effort,
            initial_request_id=exc.initial_response.request_id,
            retry_request_id=_retry_request_id(exc.retry_response),
            retry_attempted=exc.retry_response is not None,
            error_type=type(exc).__name__,
            error=str(exc),
            duration_ms=_duration_ms(started_at),
        )
        failed_state = _append_patch_extraction_failed_artifact(
            state,
            config,
            exc,
            source=source,
            applied=False,
        )
        raise NodeFailedWithState(failed_state, ValueError(str(exc))) from exc
    response = patch_result.response
    patch_text = patch_result.patch_text
    patched_files = generic._parse_unified_patch(patch_text, repo_root)
    touched_files = sorted(patched_files)
    log_event(
        logger,
        "agent.patch_generation.completed",
        task_id=state["task_id"],
        source=source,
        backend_type=config.backend.type,
        model=config.model,
        effort=config.effort,
        request_id=response.request_id,
        initial_request_id=patch_result.initial_response.request_id,
        retry_request_id=_retry_request_id(patch_result.retry_response),
        retry_attempted=patch_result.retry_attempted,
        retry_succeeded=patch_result.retry_succeeded,
        touched_file_count=len(touched_files),
        duration_ms=_duration_ms(started_at),
    )

    for relative_path in touched_files:
        _ensure_agent_path_allowed(
            relative_path, effective_paths, case_sensitive=case_sensitive
        )
        if generic._matches_any(
            relative_path, denied_paths, case_sensitive=case_sensitive
        ):
            raise generic.PermissionError(
                f"Patch path is denied by task execution scope: {relative_path}"
            )
        generic._ensure_write_allowed(relative_path, permissions)

    backend_type = config.backend.type
    diff_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="DIFF_PREVIEW",
        name="Agent patch proposal",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Generated patch proposal for {len(touched_files)} file(s).",
            ui_title="Agent patch proposal",
            values={
                "diff": patch_text,
                "files": touched_files,
                "applied": False,
                "source": source,
                "backend_type": backend_type,
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "usage": _response_usage_metadata(response),
                "diff_extraction_retry_attempted": patch_result.retry_attempted,
                "diff_extraction_retry_succeeded": patch_result.retry_succeeded,
                "initial_request_id": patch_result.initial_response.request_id,
                "retry_request_id": patch_result.retry_response.request_id
                if patch_result.retry_response
                else None,
            },
            preview_fields=[
                preview_field("Files", len(touched_files)),
                preview_field("Applied", False),
                preview_field("Backend", backend_type),
                preview_field("Model", config.model),
            ],
        ),
    )
    result_state = _append_artifact(
        diff_state,
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        name="Agent implementation result",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Generated a patch proposal. No files were modified.",
            ui_title="Agent implementation result",
            values={
                "status": "patch_generated",
                "applied": False,
                "files_touched": touched_files,
                "allowed_paths": effective_paths,
                "denied_paths": denied_paths,
                "scope_source": scope_source,
                "diff": patch_text,
                "backend_type": backend_type,
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "usage": _response_usage_metadata(response),
                "diff_extraction_retry_attempted": patch_result.retry_attempted,
                "diff_extraction_retry_succeeded": patch_result.retry_succeeded,
                "initial_request_id": patch_result.initial_response.request_id,
                "retry_request_id": patch_result.retry_response.request_id
                if patch_result.retry_response
                else None,
            },
            preview_fields=[
                preview_field("Status", "patch_generated"),
                preview_field("Applied", False),
                preview_field("Files touched", len(touched_files)),
            ],
        ),
    )
    return {**result_state, "status": "SUCCEEDED"}


def _artifact_matches_source_node(artifact: dict[str, Any], source_node: str | None) -> bool:
    if source_node is None:
        return True
    payload = artifact.get("payload")
    return isinstance(payload, dict) and payload.get("node_id") == source_node


def _latest_implementation_artifact(
    state: TaskGraphState,
    source_node: str | None,
) -> dict[str, Any]:
    for artifact_type in ("IMPLEMENT_RESULT", "DIFF_PREVIEW"):
        for artifact in reversed(state["artifacts"]):
            if artifact.get("type") == artifact_type and _artifact_matches_source_node(
                artifact,
                source_node,
            ):
                return artifact
    source = f" for node {source_node}" if source_node else ""
    raise ValueError(f"No implementation artifact found{source}.")


def _payload_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def _diff_risk_notes(files_changed: list[str]) -> list[str]:
    risk_notes: list[str] = []
    high_risk_dirs = {"migrations", "infra", "auth", "permissions"}
    touched_risk_dirs = sorted(
        {
            part
            for path in files_changed
            for part in path.replace("\\", "/").split("/")
            if part in high_risk_dirs
        }
    )
    if touched_risk_dirs:
        risk_notes.append(
            "Touches high-risk area(s): " + ", ".join(touched_risk_dirs) + "."
        )
    if len(files_changed) > 20:
        risk_notes.append(
            f"Touches {len(files_changed)} files, exceeding the 20-file review threshold."
        )
    if not files_changed:
        risk_notes.append("No files changed.")
    return risk_notes


def _test_recommendations(files_changed: list[str]) -> list[str]:
    if not files_changed:
        return ["No tests are required until implementation changes files."]
    has_non_test_changes = any(
        not path.replace("\\", "/").startswith("tests/") for path in files_changed
    )
    if has_non_test_changes:
        return ["Run project verification and targeted tests for changed files."]
    return ["Run the updated test suite."]


def diff_summary(
    state: TaskGraphState,
    config: DiffSummaryConfig,
    _runtime: dict[str, Any],
) -> TaskGraphState:
    source_artifact = _latest_implementation_artifact(state, config.source_node)
    source_payload = source_artifact.get("payload", {})
    if not isinstance(source_payload, dict):
        source_payload = {}

    patch = str(source_payload.get("diff") or "")
    files_changed = _payload_list(
        source_payload.get("files_touched") or source_payload.get("files") or []
    )
    applied = bool(source_payload.get("applied"))
    status = str(source_payload.get("status") or ("patch_applied" if applied else "diff_preview"))
    diff_preview = patch[: config.max_diff_chars] if config.include_diff else ""
    diff_truncated = config.include_diff and len(patch) > config.max_diff_chars
    summary = f"Summarized agent implementation diff touching {len(files_changed)} file(s)."
    notable_changes = [f"Updated {path}" for path in files_changed]
    if not notable_changes:
        notable_changes = ["No file-level changes were reported."]
    implementation_log = {
        "source_artifact_type": source_artifact.get("type"),
        "source_artifact_sequence": source_artifact.get("sequence"),
        "source_node_id": source_payload.get("node_id"),
        "status": status,
        "applied": applied,
        "worktree_path": source_payload.get("worktree_path"),
        "backend_type": source_payload.get("backend_type"),
        "model": source_payload.get("model"),
        "effort": source_payload.get("effort"),
        "request_id": source_payload.get("request_id"),
        "usage": source_payload.get("usage"),
    }

    next_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="DIFF_SUMMARY",
        name="Diff summary",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=summary,
            ui_title="Diff summary",
            values={
                "summary": summary,
                "files_changed": files_changed,
                "changed_files": files_changed,
                "notable_changes": notable_changes,
                "risk_notes": _diff_risk_notes(files_changed),
                "test_recommendations": _test_recommendations(files_changed),
                "patch": patch,
                "diff_preview": diff_preview,
                "diff_truncated": diff_truncated,
                "diff_char_count": len(patch),
                "implementation_log": implementation_log,
            },
            preview_fields=[
                preview_field("Files changed", len(files_changed)),
                preview_field("Applied", applied),
                preview_field("Risk notes", len(_diff_risk_notes(files_changed))),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def agent_review(
    state: TaskGraphState,
    config: AgentReviewConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    permissions = runtime.get("permissions", {})
    instruction = (
        generic._render_template(config.instruction, state)
        if config.instruction is not None
        else state["description"]
    )
    execution_scope = runtime.get("execution_scope")
    materialized_scope = isinstance(execution_scope, dict) and execution_scope.get("required")
    effective_include_paths = (
        list(execution_scope.get("review_allow") or execution_scope.get("review_paths") or [])
        if materialized_scope
        else list(config.include_paths)
    )
    effective_deny_paths = (
        list(execution_scope.get("review_deny") or []) if materialized_scope else []
    )
    scope_source = str(execution_scope.get("source")) if materialized_scope else "workflow_fallback"
    prompt = _build_review_prompt(state, config, instruction, permissions, runtime=runtime)
    _ensure_project_budget_available(_review_state(state, config))
    response = _generate_backend_response(
        prompt,
        config,
        generic._project_root(_review_state(state, config)),
        permissions,
        system_prompt=REVIEW_SYSTEM_PROMPT,
        output_label="review report",
    )
    next_state = _append_artifact(
        state,
        stage="VERIFY",
        artifact_type="AGENT_REVIEW_RESULT",
        name="Agent review result",
        payload=_artifact_payload(
            stage="VERIFY",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Generated a read-only agent review report.",
            ui_title="Agent review result",
            values={
                "review": response.text,
                "backend_type": config.backend.type,
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
                "include_paths": effective_include_paths,
                "deny_paths": effective_deny_paths,
                "scope_source": scope_source,
                "usage": _response_usage_metadata(response),
            },
            preview_fields=[
                preview_field("Backend", config.backend.type),
                preview_field("Model", config.model),
                preview_field("Effort", config.effort),
                preview_field("Paths", len(effective_include_paths)),
            ],
        ),
    )
    return {**next_state, "status": "SUCCEEDED"}


def _build_requirement_prompt(
    state: TaskGraphState,
    config: RequirementBreakdownConfig,
    instruction: str,
) -> str:
    artifacts = state["artifacts"][-config.context_artifact_limit :]
    artifact_summaries = []
    for artifact in artifacts:
        payload = artifact.get("payload", {})
        artifact_summaries.append(
            {
                "type": artifact.get("type"),
                "name": artifact.get("name"),
                "summary": payload.get("summary") if isinstance(payload, dict) else None,
            }
        )
    return "\n".join(
        [
            "Task title:",
            state["title"],
            "",
            "Task description:",
            state["description"],
            "",
            "Breakdown instruction:",
            instruction,
            "",
            "Project:",
            f"- id: {state['project'].get('id', '')}",
            f"- name: {state['project'].get('name', '')}",
            f"- repo_path: {state['project'].get('repo_path', '')}",
            f"- default_branch: {state['project'].get('default_branch', '')}",
            "",
            "Recent workflow artifacts:",
            repr(artifact_summaries),
            "",
            "Return a concise requirement package with these sections:",
            "1. Goal",
            "2. Scope",
            "3. Implementation tasks",
            "4. Verification plan",
            "5. Risks and assumptions",
        ]
    )


def _build_agent_explore_prompt(
    state: TaskGraphState,
    config: AgentExploreConfig,
    instruction: str,
) -> str:
    artifacts = state["artifacts"][-config.context_artifact_limit :]
    artifact_summaries = []
    for artifact in artifacts:
        payload = artifact.get("payload", {})
        artifact_summaries.append(
            {
                "type": artifact.get("type"),
                "name": artifact.get("name"),
                "summary": payload.get("summary") if isinstance(payload, dict) else None,
            }
        )
    return "\n".join(
        [
            "Task title:",
            state["title"],
            "",
            "Task description:",
            state["description"],
            "",
            "Exploration instruction:",
            instruction,
            "",
            "Project:",
            f"- id: {state['project'].get('id', '')}",
            f"- name: {state['project'].get('name', '')}",
            f"- repo_path: {state['project'].get('repo_path', '')}",
            f"- default_branch: {state['project'].get('default_branch', '')}",
            "",
            "Recent workflow artifacts:",
            repr(artifact_summaries),
            "",
            "Return a concise read-only explore report with these sections:",
            "1. summary",
            "2. relevant_files_and_symbols",
            "3. impact_surface",
            "4. evidence_and_search_paths",
            "5. risks_and_assumptions",
            "6. suggested_verification_commands",
            "",
            "Do not produce code, patches, or file modifications.",
        ]
    )


def _build_agent_plan_prompt(
    state: TaskGraphState,
    config: AgentPlanConfig,
    instruction: str,
) -> str:
    artifacts = state["artifacts"][-config.context_artifact_limit :]
    artifact_summaries = []
    for artifact in artifacts:
        payload = artifact.get("payload", {})
        summary: dict[str, Any] = {
            "type": artifact.get("type"),
            "name": artifact.get("name"),
            "summary": payload.get("summary") if isinstance(payload, dict) else None,
        }
        if isinstance(payload, dict):
            for key in ("package", "plan", "status"):
                value = payload.get(key)
                if value is not None:
                    summary[key] = str(value)[:4000]
        artifact_summaries.append(summary)
    return "\n".join(
        [
            "Task title:",
            state["title"],
            "",
            "Task description:",
            state["description"],
            "",
            "Planning instruction:",
            instruction,
            "",
            "Project:",
            f"- id: {state['project'].get('id', '')}",
            f"- name: {state['project'].get('name', '')}",
            f"- repo_path: {state['project'].get('repo_path', '')}",
            f"- default_branch: {state['project'].get('default_branch', '')}",
            "",
            "Recent workflow artifacts:",
            repr(artifact_summaries),
            "",
            "Return an implementation plan with these sections or JSON-compatible keys:",
            "1. summary",
            "2. scope: backend, frontend, database, tests",
            "3. files_likely_touched",
            "4. api_changes",
            "5. data_model_changes",
            "6. ui_changes",
            "7. security_considerations",
            "8. test_strategy",
            "9. rollback_plan",
            "10. execution_order",
            "11. risk_level: low | medium | high",
            "12. requires_design_review: true | false",
            "",
            "Do not produce code, patches, or file modifications.",
        ]
    )


def _build_patch_prompt(
    state: TaskGraphState,
    config: AgentImplementBaseConfig,
    instruction: str,
    *,
    allowed_paths: list[str] | None = None,
    denied_paths: list[str] | None = None,
) -> str:
    artifacts = state["artifacts"][-config.context_artifact_limit :]
    artifact_summaries = []
    effective_allowed_paths = list(allowed_paths or config.allowed_paths)
    effective_denied_paths = list(denied_paths or [])
    for artifact in artifacts:
        payload = artifact.get("payload", {})
        summary = {
            "type": artifact.get("type"),
            "name": artifact.get("name"),
            "summary": payload.get("summary"),
            "status": payload.get("status"),
        }
        for key in ("package", "plan"):
            value = payload.get(key) if isinstance(payload, dict) else None
            if value is not None:
                summary[key] = str(value)[:4000]
        artifact_summaries.append(summary)

    return "\n".join(
        [
            "Task title:",
            state["title"],
            "",
            "Task description:",
            state["description"],
            "",
            "Implementation instruction:",
            instruction,
            "",
            "Project:",
            f"- id: {state['project'].get('id', '')}",
            f"- name: {state['project'].get('name', '')}",
            f"- repo_path: {state['project'].get('repo_path', '')}",
            "",
            "Allowed patch paths:",
            "\n".join(f"- {path}" for path in effective_allowed_paths),
            "",
            "Denied patch paths:",
            "\n".join(f"- {path}" for path in effective_denied_paths) or "- None",
            "",
            "Recent workflow artifacts:",
            repr(artifact_summaries),
            "",
            "Output contract:",
            "- Return raw unified diff only.",
            "- Do not include prose, summaries, explanations, Markdown fences, bullets, or JSON.",
            "- The first non-whitespace line must start with '--- ' followed by a "
            "project-relative file path.",
            "- Include matching '+++ ' file headers and at least one '@@' hunk.",
            "- Use only paths relative to the project root and within the allowed patch paths.",
            "- Do not modify files directly.",
        ]
    )


def _build_review_prompt(
    state: TaskGraphState,
    config: AgentReviewConfig,
    instruction: str,
    permissions: dict[str, Any],
    *,
    runtime: dict[str, Any] | None = None,
) -> str:
    artifacts = state["artifacts"][-config.context_artifact_limit :]
    artifact_summaries = []
    for artifact in artifacts:
        payload = artifact.get("payload", {})
        artifact_summaries.append(
            {
                "type": artifact.get("type"),
                "name": artifact.get("name"),
                "summary": payload.get("summary") if isinstance(payload, dict) else None,
                "status": payload.get("status") if isinstance(payload, dict) else None,
            }
        )
    review_state = _review_state(state, config)
    execution_scope = (runtime or {}).get("execution_scope")
    include_paths = (
        list(execution_scope.get("review_allow") or execution_scope.get("review_paths") or [])
        if isinstance(execution_scope, dict) and execution_scope.get("required")
        else list(config.include_paths)
    )
    deny_paths = (
        list(execution_scope.get("review_deny") or [])
        if isinstance(execution_scope, dict) and execution_scope.get("required")
        else []
    )
    included_files = _read_review_files(
        review_state,
        config,
        permissions,
        include_paths=include_paths,
        deny_paths=deny_paths,
        case_sensitive=bool(
            execution_scope.get("case_sensitive", True)
            if isinstance(execution_scope, dict)
            else True
        ),
    )
    return "\n".join(
        [
            "Task title:",
            state["title"],
            "",
            "Task description:",
            state["description"],
            "",
            "Review instruction:",
            instruction,
            "",
            "Project:",
            f"- id: {review_state['project'].get('id', '')}",
            f"- name: {review_state['project'].get('name', '')}",
            f"- repo_path: {review_state['project'].get('repo_path', '')}",
            "",
            "Recent workflow artifacts:",
            repr(artifact_summaries),
            "",
            "Included files:",
            repr(included_files),
            "",
            "Return a read-only review report. Do not produce a patch. Do not write files.",
        ]
    )


def _review_state(state: TaskGraphState, config: AgentReviewConfig) -> TaskGraphState:
    if config.cwd is None:
        return state
    cwd_text = generic._render_template(config.cwd, state)
    repo_root = generic._project_root(state)
    review_root = generic._resolve_cwd(repo_root, cwd_text)
    return {**state, "project": {**state["project"], "repo_path": str(review_root)}}


def _read_review_files(
    state: TaskGraphState,
    config: AgentReviewConfig,
    permissions: dict[str, Any],
    *,
    include_paths: list[str] | None = None,
    deny_paths: list[str] | None = None,
    case_sensitive: bool = True,
) -> list[dict[str, Any]]:
    selected_paths = list(config.include_paths if include_paths is None else include_paths)
    selected_denies = list(deny_paths or [])
    if not selected_paths:
        return []
    repo_root = generic._project_root(state)
    included: list[dict[str, Any]] = []
    seen: set[str] = set()

    def append_file(relative_path: str, target_path: Path) -> None:
        if relative_path in seen or generic._matches_any(
            relative_path, selected_denies, case_sensitive=case_sensitive
        ):
            return
        if not _read_allowed(relative_path, permissions):
            return
        seen.add(relative_path)
        included.append(_read_review_file(relative_path, target_path, config))

    for raw_path in selected_paths:
        normalized = str(raw_path).replace("\\", "/")
        subtree = normalized.endswith("/**")
        root_path = normalized[:-3].rstrip("/") if subtree else normalized
        relative_path, target_path = generic._resolve_project_path(repo_root, root_path)
        if not target_path.exists():
            included.append({"path": relative_path, "skipped": "not found"})
            continue
        if subtree or target_path.is_dir():
            if target_path.is_file():
                append_file(relative_path, target_path)
                continue
            for child in sorted(path for path in target_path.rglob("*") if path.is_file()):
                relative_child = child.relative_to(repo_root).as_posix()
                if relative_child.split("/", 1)[0].lower() in {".git", ".task-manager"}:
                    continue
                append_file(relative_child, child)
            continue
        _ensure_read_allowed(relative_path, permissions)
        if generic._matches_any(
            relative_path, selected_denies, case_sensitive=case_sensitive
        ):
            continue
        if not target_path.is_file():
            included.append({"path": relative_path, "skipped": "not a file"})
            continue
        append_file(relative_path, target_path)
    return included


def _read_review_file(
    relative_path: str,
    target_path: Path,
    config: AgentReviewConfig,
) -> dict[str, Any]:
    size = target_path.stat().st_size
    if size > config.max_file_bytes:
        return {"path": relative_path, "size_bytes": size, "skipped": "too large"}
    try:
        content = target_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return {"path": relative_path, "size_bytes": size, "skipped": "binary"}
    return {"path": relative_path, "size_bytes": size, "content": content}


def _read_allowed(relative_path: str, permissions: dict[str, Any]) -> bool:
    filesystem = permissions.get("filesystem", {})
    read_patterns = filesystem.get("read", [])
    read_denies = filesystem.get("read_deny", [])
    case_sensitive = bool(filesystem.get("case_sensitive", True))
    return (
        bool(read_patterns)
        and generic._matches_any(
            relative_path, read_patterns, case_sensitive=case_sensitive
        )
        and not generic._matches_any(
            relative_path, read_denies, case_sensitive=case_sensitive
        )
    )


def _ensure_read_allowed(relative_path: str, permissions: dict[str, Any]) -> None:
    filesystem = permissions.get("filesystem", {})
    if not filesystem.get("read", []):
        raise generic.PermissionError("Workflow does not allow filesystem reads")
    if generic._matches_any(
        relative_path,
        filesystem.get("read_deny", []),
        case_sensitive=bool(filesystem.get("case_sensitive", True)),
    ):
        raise generic.PermissionError(f"Path is denied by task review scope: {relative_path}")
    if not _read_allowed(relative_path, permissions):
        raise generic.PermissionError(
            f"Path is not allowed by workflow filesystem.read permissions: {relative_path}"
        )


def _truncate_raw_response(text: str) -> dict[str, Any]:
    truncated = text[:_RAW_RESPONSE_TEXT_LIMIT]
    return {
        "text": truncated,
        "char_count": len(text),
        "truncated": len(text) > len(truncated),
    }


def _retry_request_id(response: AgentPatchResponse | None) -> str | None:
    return response.request_id if response is not None else None


def _build_patch_retry_prompt(
    original_prompt: str,
    raw_response: str,
    extraction_error: str,
) -> str:
    return "\n".join(
        [
            "The previous response was rejected because it was not a valid unified diff.",
            f"Extraction error: {extraction_error}",
            "",
            "Original task context:",
            original_prompt,
            "",
            "Rejected response:",
            raw_response,
            "",
            "Convert the intended change into raw unified diff only.",
            "Do not include prose, summaries, explanations, Markdown fences, bullets, or JSON.",
            "The first non-whitespace line must start with '--- '. Include '+++ ' "
            "and at least one '@@' hunk.",
        ]
    )


def _generate_extractable_patch(
    prompt: str,
    config: AgentImplementConfig | AgentImplementCliConfig,
    repo_root: Path,
    permissions: dict[str, Any],
) -> PatchExtractionResult:
    started_at = time.monotonic()
    log_event(
        logger,
        "agent.patch_extraction.initial_started",
        backend_type=config.backend.type,
        model=config.model,
        effort=config.effort,
    )
    initial_response = _generate_patch_response(prompt, config, repo_root, permissions)
    try:
        patch_text = _extract_unified_diff(initial_response.text)
    except ValueError as initial_exc:
        initial_error = str(initial_exc)
        log_event(
            logger,
            "agent.patch_extraction.initial_failed",
            level="warning",
            backend_type=config.backend.type,
            model=config.model,
            effort=config.effort,
            request_id=initial_response.request_id,
            error_type=type(initial_exc).__name__,
            error=initial_error,
            duration_ms=_duration_ms(started_at),
        )
    else:
        log_event(
            logger,
            "agent.patch_extraction.initial_completed",
            backend_type=config.backend.type,
            model=config.model,
            effort=config.effort,
            request_id=initial_response.request_id,
            duration_ms=_duration_ms(started_at),
        )
        return PatchExtractionResult(
            patch_text=patch_text,
            response=initial_response,
            initial_response=initial_response,
            retry_response=None,
            initial_error=None,
            retry_error=None,
        )

    log_event(
        logger,
        "agent.patch_extraction.retry_started",
        backend_type=config.backend.type,
        model=config.model,
        effort=config.effort,
        initial_request_id=initial_response.request_id,
    )
    retry_prompt = _build_patch_retry_prompt(prompt, initial_response.text, initial_error)
    retry_response = _generate_patch_response(retry_prompt, config, repo_root, permissions)
    try:
        patch_text = _extract_unified_diff(retry_response.text)
    except ValueError as retry_exc:
        retry_error = str(retry_exc)
        log_event(
            logger,
            "agent.patch_extraction.retry_failed",
            level="warning",
            backend_type=config.backend.type,
            model=config.model,
            effort=config.effort,
            initial_request_id=initial_response.request_id,
            retry_request_id=retry_response.request_id,
            error_type=type(retry_exc).__name__,
            error=retry_error,
            duration_ms=_duration_ms(started_at),
        )
        raise PatchExtractionFailure(
            initial_response=initial_response,
            retry_response=retry_response,
            initial_error=initial_error,
            retry_error=retry_error,
        ) from retry_exc

    log_event(
        logger,
        "agent.patch_extraction.retry_completed",
        backend_type=config.backend.type,
        model=config.model,
        effort=config.effort,
        initial_request_id=initial_response.request_id,
        retry_request_id=retry_response.request_id,
        duration_ms=_duration_ms(started_at),
    )
    return PatchExtractionResult(
        patch_text=patch_text,
        response=retry_response,
        initial_response=initial_response,
        retry_response=retry_response,
        initial_error=initial_error,
        retry_error=None,
    )


def _append_patch_extraction_failed_artifact(
    state: TaskGraphState,
    config: AgentImplementConfig | AgentImplementCliConfig,
    failure: PatchExtractionFailure,
    *,
    source: str,
    applied: bool,
    worktree_path: str | None = None,
) -> TaskGraphState:
    values: dict[str, Any] = {
        "status": "diff_extraction_failed",
        "applied": applied,
        "files_touched": [],
        "allowed_paths": config.allowed_paths,
        "source": source,
        "backend_type": config.backend.type,
        "model": config.model,
        "effort": config.effort,
        "initial_request_id": failure.initial_response.request_id,
        "initial_usage": _response_usage_metadata(failure.initial_response),
        "initial_raw_response": _truncate_raw_response(failure.initial_response.text),
        "initial_extraction_error": failure.initial_error,
        "retry_attempted": failure.retry_response is not None,
        "retry_succeeded": False,
        "retry_request_id": _retry_request_id(failure.retry_response),
        "retry_usage": _response_usage_metadata(failure.retry_response)
        if failure.retry_response
        else None,
        "retry_raw_response": _truncate_raw_response(failure.retry_response.text)
        if failure.retry_response
        else None,
        "retry_extraction_error": failure.retry_error,
    }
    if worktree_path is not None:
        values["worktree_path"] = worktree_path
    return _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        name="Agent implementation failed",
        stage_status=STAGE_STATUS_FAILED,
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_FAILED,
            summary="Agent response did not contain a unified diff.",
            ui_title="Agent implementation failed",
            values=values,
            preview_fields=[
                preview_field("Status", "diff_extraction_failed"),
                preview_field("Retry attempted", failure.retry_response is not None),
                preview_field("Initial chars", len(failure.initial_response.text)),
            ],
        ),
    )


def _generate_patch_response(
    prompt: str,
    config: AgentImplementConfig | AgentImplementCliConfig,
    repo_root: Path,
    permissions: dict[str, Any],
) -> AgentPatchResponse:
    started_at = time.monotonic()
    backend = build_agent_patch_backend(
        config,
        system_prompt=SYSTEM_PROMPT,
        output_label="implementation patch",
    )
    log_event(
        logger,
        "agent.patch_response.started",
        backend_type=config.backend.type,
        model=config.model,
        effort=config.effort,
    )
    before_snapshot = generic.snapshot_worktree(repo_root)
    try:
        _ensure_backend_command_allowed(config, permissions)
        response = backend.generate_patch(prompt=prompt, repo_root=repo_root)
        after_snapshot = generic.snapshot_worktree(repo_root)
        if after_snapshot != before_snapshot:
            changed_paths = sorted(set(before_snapshot.paths) ^ set(after_snapshot.paths))
            suffix = f": {', '.join(changed_paths)}" if changed_paths else ""
            raise generic.PermissionError(
                "Agent backend modified the worktree directly instead of returning only a patch"
                + suffix
            )
    except Exception as exc:
        log_event(
            logger,
            "agent.patch_response.failed",
            level="warning",
            backend_type=config.backend.type,
            model=config.model,
            effort=config.effort,
            error_type=type(exc).__name__,
            error=str(exc),
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "agent.patch_response.completed",
        backend_type=config.backend.type,
        model=config.model,
        effort=config.effort,
        request_id=response.request_id,
        duration_ms=_duration_ms(started_at),
    )
    return response


def _generate_backend_response(
    prompt: str,
    config: RequirementBreakdownConfig | AgentExploreConfig | AgentPlanConfig | AgentReviewConfig,
    repo_root: Path,
    permissions: dict[str, Any],
    *,
    system_prompt: str,
    output_label: str,
) -> AgentTextResponse:
    backend = build_agent_text_backend(
        config,
        system_prompt=system_prompt,
        output_label=output_label,
    )
    _ensure_backend_command_allowed(config, permissions)
    return backend.generate(prompt=prompt, repo_root=repo_root)


def _ensure_backend_command_allowed(config: Any, permissions: dict[str, Any]) -> None:
    backend = getattr(config, "backend", None)
    if getattr(backend, "type", None) != "local_cli":
        return
    profile = getattr(backend, "profile", None)
    if (
        profile
        and getattr(backend, "command", None) is None
        and _profile_command_allowed(profile, permissions)
    ):
        return
    resolved = resolve_local_cli_backend_config(backend)
    generic._ensure_command_allowed(resolved.command, permissions)


def _profile_command_allowed(profile: str, permissions: dict[str, Any]) -> bool:
    for entry in permissions.get("commands", {}).get("allow", []):
        if isinstance(entry, dict) and entry.get("profile") == profile:
            return True
    return False


def _extract_unified_diff(text: str) -> str:
    stripped = text.strip()
    fenced = _extract_fenced_diff(stripped)
    if fenced is not None:
        stripped = fenced.strip()

    lines = stripped.splitlines()
    for index, line in enumerate(lines):
        has_next_header = index + 1 < len(lines) and lines[index + 1].startswith("+++ ")
        if line.startswith("--- ") and has_next_header:
            patch_text = "\n".join(lines[index:]).rstrip() + "\n"
            patch_text = generic._normalize_unified_patch_hunk_counts(patch_text)
            generic._validate_unified_patch_syntax(patch_text)
            return patch_text
    raise ValueError("Agent response did not contain a unified diff")


def _extract_fenced_diff(text: str) -> str | None:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not line.strip().startswith("```"):
            continue
        language = line.strip()[3:].strip().lower()
        if language and language not in {"diff", "patch"}:
            continue
        for end_index in range(index + 1, len(lines)):
            if lines[end_index].strip() == "```":
                return "\n".join(lines[index + 1 : end_index])
    return None


def _ensure_allowed_patterns_are_safe(patterns: list[str]) -> None:
    for pattern in patterns:
        normalized = pattern.replace("\\", "/")
        if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
            raise generic.PermissionError(f"Agent allowed path must be relative: {pattern}")
        parts = normalized.split("/")
        if ".." in parts:
            raise generic.PermissionError(f"Agent allowed path cannot contain '..': {pattern}")
        protected = {part.lower() for part in parts} & {".git", ".task-manager"}
        if protected:
            name = sorted(protected)[0]
            raise generic.PermissionError(
                f"Agent allowed path cannot target protected path {name}: {pattern}"
            )


def _ensure_agent_path_allowed(
    relative_path: str,
    allowed_paths: list[str],
    *,
    case_sensitive: bool = True,
) -> None:
    if not generic._matches_any(
        relative_path, allowed_paths, case_sensitive=case_sensitive
    ):
        raise generic.PermissionError(
            f"Patch path is not allowed by agent_implement.allowed_paths: {relative_path}"
        )

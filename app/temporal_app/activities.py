import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from inspect import signature
from pathlib import Path
from typing import Any

from temporalio import activity

from app.config import get_settings
from app.db.repository import (
    APPROVAL_STATUS_APPROVED,
    APPROVAL_STATUS_PENDING,
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    FULL_VERIFICATION_STATUS_FAILED,
    FULL_VERIFICATION_STATUS_PASSED,
    INTEGRATION_RUN_STATUS_CANCELLED,
    INTEGRATION_RUN_STATUS_FAILED,
    INTEGRATION_RUN_STATUS_NEEDS_REPAIR,
    INTEGRATION_RUN_STATUS_PASSED,
    INTEGRATION_RUN_STATUS_RUNNING,
    NODE_RUN_FAILED,
    PATCH_APPLY_ATTEMPT_STATUS_APPLIED,
    PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
    PATCH_APPLY_ATTEMPT_STATUS_REJECTED,
    PATCH_APPLY_ATTEMPT_STATUS_SPEC_DRIFT,
    PATCH_APPLY_ATTEMPT_STATUS_TEST_FAILED,
    PATCH_SET_STATUS_APPLIED,
    PATCH_SET_STATUS_APPLYING,
    PATCH_SET_STATUS_NEEDS_REPAIR,
    REPAIR_PACKAGE_STATUS_EXHAUSTED,
    REPAIR_PACKAGE_STATUS_RESOLVED,
    RESOURCE_LOCK_EXCLUSIVE,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_NEEDS_HUMAN,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TASK_STATUS_WAITING_FOR_APPROVAL,
    WORK_ITEM_PLAN_EXECUTION_FAILURE_POLICY_FAIL_FAST,
    WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
    WORKFLOW_RUN_BLOCKED_BY_RESOURCE_LOCK,
    WORKFLOW_RUN_FAILED,
    WORKFLOW_RUN_RUNNING,
    WORKFLOW_RUN_SUCCEEDED,
    ResourceLockConflictError,
    TaskRepository,
    current_timestamp,
)
from app.graph.schemas import (
    ARTIFACT_STAGE_BY_TYPE,
    GRAPH_SCHEMA_VERSION,
    STAGE_STATUS_COMPLETED,
    STAGE_STATUS_FAILED,
    STAGE_STATUS_SKIPPED,
    STAGE_STATUS_STARTED,
    GraphArtifact,
)
from app.graph.simulated_runner import run_simulated_task_graph
from app.graph.task_graph import (
    GraphCallbacks,
    GraphSideEffectEvent,
    GraphStepEvent,
)
from app.graph.task_graph import (
    run_task_graph as run_langgraph_task,
)
from app.observability.logging import get_logger, log_event, log_exception
from app.platform_nodes.builtins import generic as patch_generic
from app.platform_nodes.builtins.current_graph import build_default_registry
from app.platform_nodes.runtime_limits import (
    MAX_RUNTIME_LIMIT_SECONDS,
    allows_materialized_work_item_auto_execution,
    resolve_runtime_limits,
)
from app.services.execution_run_continuation import continue_execution_runs_for_task
from app.services.materialized_dag_scheduler import select_ready_materialized_work_item_tasks
from app.services.patch_queue import build_integration_arbiter_report
from app.work_item_human_gate_config import (
    resolve_human_gate_policy_config,
    resolve_task_workflow_human_gate_mode,
)
from app.work_item_plan_integration_state import work_item_plan_integration_state_key
from app.workflows.compiler import next_node_after
from app.workflows.execution_scope import build_workflow_materialized_execution_scope
from app.workflows.isolation import (
    extract_path_tokens,
    materialized_hints_to_isolation_plan,
    normalize_materialized_execution_hints,
    resource_locks_for_isolation_plan,
)
from app.workflows.loader import load_workflow_yaml_text
from app.workflows.validator import resolve_node_config, validate_workflow

logger = get_logger(__name__)

_CODE_MODIFICATION_NODE_TYPES = {
    "builtin:git_worktree_create",
    "builtin:agent_implement_in_worktree",
    "builtin:git_commit",
    "builtin:create_pr",
}
_CODE_WRITE_LOCK_HOLDER_TYPE = "task_workflow"
_INTEGRATION_LOCK_HOLDER_TYPE = "integration_arbiter"
_DEFAULT_EXCLUSIVE_CAPABILITIES = {
    "dependencies",
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
}


def _integration_state_key(work_item_id: str, plan_id: str) -> str:
    return work_item_plan_integration_state_key(work_item_id, plan_id)


def _git_timeout_seconds(payload: dict) -> float:
    options = payload.get("options") or {}
    try:
        return float(options.get("git_timeout_seconds") or 300.0)
    except (TypeError, ValueError):
        return 300.0


def _run_git(argv: list[str], *, cwd: Path, timeout_seconds: float, input_text: str | None = None) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            ["git", *argv],
            cwd=str(cwd),
            text=True,
            input=input_text,
            capture_output=True,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
        return {
            "argv": ["git", *argv],
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "exit_code": completed.returncode,
            "passed": completed.returncode == 0,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "argv": ["git", *argv],
            "stdout": exc.stdout or "",
            "stderr": exc.stderr or "",
            "exit_code": None,
            "passed": False,
            "timed_out": True,
        }


def _git_stdout(result: dict[str, Any]) -> str:
    return str(result.get("stdout") or "").strip()


def _ensure_internal_task_manager_excluded(repo_path: Path, *, timeout_seconds: float) -> None:
    exclude_result = _run_git(["rev-parse", "--git-path", "info/exclude"], cwd=repo_path, timeout_seconds=timeout_seconds)
    if not exclude_result.get("passed"):
        return
    raw_path = _git_stdout(exclude_result)
    exclude_path = Path(raw_path)
    if not exclude_path.is_absolute():
        exclude_path = (repo_path / exclude_path).resolve()
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    lines = {line.strip() for line in existing.splitlines()}
    if ".task-manager/" in lines or ".task-manager" in lines:
        return
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    separator = "" if not existing or existing.endswith("\n") else "\n"
    exclude_path.write_text(f"{existing}{separator}.task-manager/\n", encoding="utf-8")


def _visible_git_status_lines(status_text: str) -> list[str]:
    visible: list[str] = []
    for line in status_text.splitlines():
        path = line[3:] if len(line) > 3 else line
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        normalized = path.strip().replace("\\", "/")
        if normalized == ".task-manager" or normalized.startswith(".task-manager/"):
            continue
        visible.append(line)
    return visible


def _resolve_existing_diff_path(raw_path: str, *, repo_path: Path, worktree_path: Path) -> Path:
    candidate = Path(raw_path).expanduser()
    candidates = [candidate] if candidate.is_absolute() else [repo_path / candidate, worktree_path / candidate]
    for path in candidates:
        if path.exists() and path.is_file():
            return path.resolve()
    return candidates[0].resolve()


def _safe_integration_segment(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "-" for ch in value).strip(".-") or "unknown"


def _duration_ms(started_at: float) -> float:
    return round((time.monotonic() - started_at) * 1000, 3)


def _resource_lock_ttl_seconds(plan: dict) -> int | None:
    value = plan.get("resource_lock_ttl_seconds")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _resource_lock_payload(lock, *, reason: str | None = None, capability: str | None = None) -> dict:
    payload = {
        "lock_id": lock.id,
        "project_id": lock.project_id,
        "resource_key": lock.resource_key,
        "mode": lock.mode,
        "holder_type": lock.holder_type,
        "holder_id": lock.holder_id,
        "task_id": lock.task_id,
        "workflow_run_id": lock.workflow_run_id,
        "acquired_at": lock.acquired_at,
        "released_at": lock.released_at,
        "heartbeat_at": lock.heartbeat_at,
        "expires_at": lock.expires_at,
        "status": lock.status,
    }
    if reason is not None:
        payload["reason"] = reason
    if capability is not None:
        payload["capability"] = capability
    return payload


def _workflow_run_fields(workflow_run) -> dict:
    if workflow_run is None:
        return {}
    return {
        "workflow_run_id": workflow_run.id,
        "workflow_id": workflow_run.workflow_id,
        "workflow_version": workflow_run.workflow_version,
        "pipeline_step_order": workflow_run.pipeline_step_order,
        "pipeline_step_key": workflow_run.pipeline_step_key,
        "pipeline_step_name": workflow_run.pipeline_step_name,
    }


@dataclass
class TaskWorkflowResult:
    task_id: str
    status: str
    artifact_count: int
    workflow_run_id: str | None = None


def _require_task(repository: TaskRepository, task_id: str):
    task = repository.get_task(task_id)
    if task is None:
        raise ValueError(f"Task not found: {task_id}")
    return task


def _previous_workflow_run_ids(workflow_run_input: dict | None) -> list[str]:
    previous_results = (workflow_run_input or {}).get("previous_results", [])
    if not isinstance(previous_results, list):
        return []
    workflow_run_ids = []
    for result in previous_results:
        if not isinstance(result, dict):
            continue
        workflow_run_id = result.get("workflow_run_id")
        if result.get("status") == TASK_STATUS_SUCCEEDED and isinstance(workflow_run_id, str):
            workflow_run_ids.append(workflow_run_id)
    return workflow_run_ids


def _plan_execution_payload(record) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "work_item_id": record.work_item_id,
        "plan_id": record.plan_id,
        "schema_version": record.schema_version,
        "mode": record.mode,
        "workflow_id": record.workflow_id,
        "workflow_run_id": record.workflow_run_id,
        "status": record.status,
        "failure_policy": record.failure_policy,
        "max_parallel": record.max_parallel,
        "started_at": record.started_at,
        "completed_at": record.completed_at,
        "running_task_ids": record.running_task_ids,
        "succeeded_task_ids": record.succeeded_task_ids,
        "failed_task_ids": record.failed_task_ids,
        "blocked_task_ids": record.blocked_task_ids,
        "skipped_task_ids": record.skipped_task_ids,
        "last_batch_task_ids": record.last_batch_task_ids,
        "selected_task_ids": record.selected_task_ids,
        "start_mode": record.start_mode,
        "last_error": record.last_error,
        "attempt": record.attempt,
        "counts": record.counts,
    }


def _plan_task_snapshot(repository: TaskRepository, work_item_id: str, plan_id: str) -> dict[str, list[str]]:
    context = repository.get_work_item_execution_context(work_item_id, plan_id)
    tasks = context.tasks if context else []
    running: list[str] = []
    succeeded: list[str] = []
    failed: list[str] = []
    blocked: list[str] = []
    skipped: list[str] = []
    for task in tasks:
        if task.status in {TASK_STATUS_RUNNING, TASK_STATUS_QUEUED}:
            running.append(task.id)
        elif task.status == TASK_STATUS_SUCCEEDED:
            succeeded.append(task.id)
        elif task.status in {TASK_STATUS_FAILED, TASK_STATUS_RETRY_LATER, TASK_STATUS_DEAD_LETTER, TASK_STATUS_CANCELLED}:
            failed.append(task.id)
        elif task.status in {TASK_STATUS_NEEDS_HUMAN, TASK_STATUS_WAITING_FOR_APPROVAL, TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK}:
            blocked.append(task.id)
        else:
            skipped.append(task.id)
    return {
        "running_task_ids": running,
        "succeeded_task_ids": succeeded,
        "failed_task_ids": failed,
        "blocked_task_ids": blocked,
        "skipped_task_ids": skipped,
    }


def _refresh_plan_execution_snapshot(
    repository: TaskRepository,
    work_item_id: str,
    plan_id: str,
    **overrides: Any,
) -> dict[str, Any] | None:
    snapshot = _plan_task_snapshot(repository, work_item_id, plan_id)
    snapshot.update(overrides)
    return _plan_execution_payload(
        repository.update_work_item_plan_execution_snapshot(
            work_item_id,
            plan_id,
            **snapshot,
        )
    )


@activity.defn
async def begin_work_item_plan_execution(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    record = repository.start_work_item_plan_execution_run(
        work_item_id=str(payload["work_item_id"]),
        plan_id=str(payload["plan_id"]),
        mode=str(payload.get("mode") or WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT),
        workflow_id=str(payload["workflow_id"]),
        workflow_run_id=payload.get("workflow_run_id") if isinstance(payload.get("workflow_run_id"), str) else None,
        failure_policy=str(payload.get("failure_policy") or WORK_ITEM_PLAN_EXECUTION_FAILURE_POLICY_FAIL_FAST),
        max_parallel=payload.get("max_parallel"),
        # The starter reserves the attempt. This retryable activity only attaches to it.
        force_new_attempt=False,
        selected_task_ids=payload.get("selected_task_ids") if isinstance(payload.get("selected_task_ids"), list) else None,
    )
    refreshed = _refresh_plan_execution_snapshot(repository, record.work_item_id, record.plan_id)
    return refreshed or _plan_execution_payload(record) or {}


@activity.defn
async def select_work_item_plan_ready_batch(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    settings = get_settings()
    selection = select_ready_materialized_work_item_tasks(
        project_id=str(payload["project_id"]),
        work_item_id=str(payload["work_item_id"]),
        plan_id=str(payload["plan_id"]),
        repository=repository,
        settings=settings,
        max_parallel=payload.get("max_parallel"),
        task_ids=payload.get("selected_task_ids") if isinstance(payload.get("selected_task_ids"), list) else None,
    )
    _refresh_plan_execution_snapshot(
        repository,
        selection.work_item_id,
        selection.plan_id,
        last_batch_task_ids=selection.selected_task_ids,
    )
    return {
        "work_item_id": selection.work_item_id,
        "plan_id": selection.plan_id,
        "selected_task_ids": selection.selected_task_ids,
        "blocked": [asdict(item) for item in selection.blocked],
        "skipped": [asdict(item) for item in selection.skipped],
        "remaining_ready_count": selection.remaining_ready_count,
        "max_parallel": selection.max_parallel,
        "effective_max_parallel": selection.effective_max_parallel,
        "active_count": selection.active_count,
        "capacity": selection.capacity,
        "predicted_conflicts": [asdict(item) for item in selection.predicted_conflicts],
        "execution": _plan_execution_payload(repository.get_work_item_plan_execution_run(selection.work_item_id, selection.plan_id)),
    }


@activity.defn
async def prepare_work_item_plan_child_task_start(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    task_id = str(payload["task_id"])
    workflow_id = str(payload.get("workflow_id") or f"task-{task_id}")
    task = repository.prepare_work_item_plan_child_task_start(
        work_item_id=str(payload["work_item_id"]),
        plan_id=str(payload["plan_id"]),
        task_id=task_id,
        workflow_id=workflow_id,
    )
    if task is None:
        raise ValueError(f"Task is not ready for parent child start: {task_id}")
    _refresh_plan_execution_snapshot(repository, str(payload["work_item_id"]), str(payload["plan_id"]))
    return {"task_id": task.id, "workflow_id": workflow_id, "status": task.status}


@activity.defn
async def record_work_item_plan_child_started(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    task = repository.ack_workflow_start_outbox(
        task_id=str(payload["task_id"]),
        workflow_id=str(payload["workflow_id"]),
        workflow_run_id=payload.get("workflow_run_id") if isinstance(payload.get("workflow_run_id"), str) else None,
    )
    execution = _refresh_plan_execution_snapshot(repository, str(payload["work_item_id"]), str(payload["plan_id"]))
    return {"task_id": payload["task_id"], "status": task.status if task else None, "execution": execution}


@activity.defn
async def record_work_item_plan_child_completed(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    task_id = str(payload["task_id"])
    error = payload.get("error") if isinstance(payload.get("error"), dict) else None
    task = repository.get_task(task_id)
    status = task.status if task else TASK_STATUS_FAILED
    normalized = "succeeded"
    if error or status in {TASK_STATUS_FAILED, TASK_STATUS_RETRY_LATER, TASK_STATUS_DEAD_LETTER, TASK_STATUS_CANCELLED}:
        normalized = "failed"
    elif status in {TASK_STATUS_NEEDS_HUMAN, TASK_STATUS_WAITING_FOR_APPROVAL, TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK}:
        normalized = "blocked"
    execution = _refresh_plan_execution_snapshot(
        repository,
        str(payload["work_item_id"]),
        str(payload["plan_id"]),
        last_error=error,
    )
    repository.recalculate_work_item_status(str(payload["work_item_id"]), str(payload["plan_id"]))
    return {"task_id": task_id, "status": status, "normalized_status": normalized, "error": error, "execution": execution}


@activity.defn
async def complete_work_item_plan_execution(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    work_item_id = str(payload["work_item_id"])
    plan_id = str(payload["plan_id"])
    if repository.has_unresolved_patch_sets(work_item_id, plan_id) or repository.has_active_repair_work_packages(work_item_id, plan_id):
        record = repository.block_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            error={"reason": "integration repair is still active or patch sets are unresolved"},
        )
        repository.recalculate_work_item_status(work_item_id, plan_id)
        return _plan_execution_payload(record) or {}
    record = repository.complete_work_item_plan_execution_run(work_item_id, plan_id)
    return _plan_execution_payload(record) or {}


@activity.defn
async def fail_work_item_plan_execution(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    record = repository.fail_work_item_plan_execution_run(
        str(payload["work_item_id"]),
        str(payload["plan_id"]),
        error=payload.get("error") if isinstance(payload.get("error"), dict) else None,
    )
    return _plan_execution_payload(record) or {}


@activity.defn
async def block_work_item_plan_execution(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    record = repository.block_work_item_plan_execution_run(
        str(payload["work_item_id"]),
        str(payload["plan_id"]),
        error=payload.get("error") if isinstance(payload.get("error"), dict) else None,
    )
    return _plan_execution_payload(record) or {}


@activity.defn
async def cancel_work_item_plan_execution(payload: dict[str, Any]) -> dict[str, Any]:
    repository = TaskRepository(get_settings().sqlite_path)
    record = repository.cancel_work_item_plan_execution_run(
        str(payload["work_item_id"]),
        str(payload["plan_id"]),
        cancelling=bool(payload.get("cancelling")),
        error=payload.get("error") if isinstance(payload.get("error"), dict) else None,
    )
    return _plan_execution_payload(record) or {}


def _artifact_record_to_graph_artifact(record, sequence: int) -> dict:
    payload = dict(record.payload or {})
    stage = payload.get("stage") or ARTIFACT_STAGE_BY_TYPE.get(record.type, "PLAN")
    stage_status = payload.get("stage_status") or STAGE_STATUS_COMPLETED
    return {
        "schema_version": payload.get("schema_version", GRAPH_SCHEMA_VERSION),
        "stage": stage,
        "stage_status": stage_status,
        "sequence": sequence,
        "type": record.type,
        "name": record.name,
        "payload": payload,
    }


def _artifact_records_to_graph_artifacts(records: list) -> list[dict]:
    return [
        _artifact_record_to_graph_artifact(record, sequence=index)
        for index, record in enumerate(records, start=1)
    ]


def _load_pipeline_initial_artifacts(repository: TaskRepository, workflow_run) -> list[dict]:
    workflow_run_ids = _previous_workflow_run_ids(workflow_run.input)
    records = repository.list_artifacts_for_workflow_runs(workflow_run_ids)
    return _artifact_records_to_graph_artifacts(records)


def _load_work_item_patch_queue_initial_artifacts(
    repository: TaskRepository,
    *,
    work_item_id: str | None,
    plan_id: str | None,
    start_sequence: int,
) -> list[dict]:
    if not work_item_id or not plan_id:
        return []
    context = repository.get_work_item_execution_context(work_item_id, plan_id)
    if context is None:
        return []
    records = [
        artifact
        for artifact in context.artifacts
        if artifact.type in {"PATCH_SET", "INTEGRATION_ARBITER_REPORT"}
    ]
    return [
        _artifact_record_to_graph_artifact(record, sequence=index)
        for index, record in enumerate(records, start=start_sequence)
    ]


def _load_workflow_run_artifacts(repository: TaskRepository, workflow_run_id: str) -> list[dict]:
    records = repository.list_artifacts_for_workflow_runs([workflow_run_id])
    return _artifact_records_to_graph_artifacts(records)


def _load_resume_initial_artifacts(
    repository: TaskRepository,
    workflow_run,
    gate_artifact_id: int,
) -> list[dict]:
    previous_run_ids = _previous_workflow_run_ids(workflow_run.input)
    previous_records = repository.list_artifacts_for_workflow_runs(previous_run_ids)
    current_records = repository.list_artifacts_for_workflow_runs([workflow_run.id])
    gate_index = None
    for index, record in enumerate(current_records):
        if record.id == gate_artifact_id:
            gate_index = index
            break
    if gate_index is None:
        raise RuntimeError(f"Human gate artifact not found for workflow run: {workflow_run.id}")
    return _artifact_records_to_graph_artifacts(previous_records + current_records[: gate_index + 1])


def _workflow_is_code_modification(workflow) -> bool:
    return any(node.uses in _CODE_MODIFICATION_NODE_TYPES for node in workflow.spec.nodes)


def _workflow_isolation_plan(workflow) -> dict[str, Any]:
    isolation = workflow.spec.isolation
    fallback_code_modification = _workflow_is_code_modification(workflow)
    if isolation is None:
        return {
            "task_type": "code" if fallback_code_modification else "analysis",
            "code_modification": fallback_code_modification,
            "capability_locks": [],
            "affected_paths": [],
            "human_gate_required": False,
        }
    payload = isolation.model_dump(mode="json")
    code_modification = payload.get("code_modification")
    if code_modification is None:
        code_modification = fallback_code_modification
    task_type = payload.get("task_type") or ("code" if code_modification else "analysis")
    return {
        "task_type": task_type,
        "code_modification": bool(code_modification),
        "capability_locks": list(dict.fromkeys(payload.get("capability_locks") or [])),
        "affected_paths": list(dict.fromkeys(payload.get("affected_paths") or [])),
        "human_gate_required": bool(payload.get("human_gate_required")),
    }


def _merge_isolation_plans(plans: list[dict[str, Any]]) -> dict[str, Any]:
    merged_lists = {
        field: list(
            dict.fromkeys(
                str(value)
                for plan in plans
                for value in plan.get(field, [])
            )
        )
        for field in (
            "capability_locks",
            "affected_paths",
            "owned_paths",
            "read_only_paths",
            "integration_only_paths",
            "must_not_modify",
        )
    }
    resource_lock_hints: list[dict[str, Any]] = []
    seen_hints: set[str] = set()
    for plan in plans:
        for hint in plan.get("resource_lock_hints", []):
            if not isinstance(hint, dict):
                continue
            key = repr(sorted(hint.items()))
            if key not in seen_hints:
                seen_hints.add(key)
                resource_lock_hints.append(dict(hint))
    return {
        "task_type": "pipeline",
        "code_modification": any(bool(plan.get("code_modification")) for plan in plans),
        **merged_lists,
        "capability_locks": sorted(set(merged_lists["capability_locks"])),
        "resource_lock_hints": resource_lock_hints,
        "human_gate_required": any(bool(plan.get("human_gate_required")) for plan in plans),
    }


def _merge_execution_scopes(scopes: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not scopes:
        return None
    merged = {
        key: list(dict.fromkeys(value for scope in scopes for value in scope.get(key, [])))
        for key in ("write_allow", "write_deny", "review_allow", "review_deny")
    }
    return {
        "required": True,
        "source": "materialized_pipeline",
        **merged,
        "review_paths": merged["review_allow"],
        "implementation_nodes": list(
            dict.fromkeys(
                node
                for scope in scopes
                for node in scope.get("implementation_nodes", [])
            )
        ),
    }


def _resource_locks_for_isolation(
    project_id: str,
    isolation: dict[str, Any],
    runtime_limits,
    *,
    predicted_paths: list[str] | None = None,
) -> list[dict[str, Any]]:
    isolation_config = getattr(runtime_limits, "code_task_isolation", None)
    lock_config = getattr(isolation_config, "locks", None)
    return resource_locks_for_isolation_plan(
        project_id,
        isolation,
        module_lock_roots=getattr(lock_config, "module_lock_roots", ["app"]),
        exact_path_locks=getattr(lock_config, "exact_path_locks", []),
        case_sensitive=bool(getattr(lock_config, "path_case_sensitive", False)),
        exclusive_capabilities=getattr(lock_config, "exclusive_capabilities", []) or _DEFAULT_EXCLUSIVE_CAPABILITIES,
        predicted_paths=predicted_paths or [],
        path_module_locks_enabled=bool(getattr(lock_config, "path_module_locks_enabled", True)),
    )


def _workflow_record_isolation_plan(
    repository: TaskRepository,
    workflow_id: str,
    workflow_version: str,
) -> dict[str, Any]:
    workflow_definition = repository.get_workflow_definition(workflow_id, workflow_version)
    if workflow_definition is None:
        raise ValueError(f"Workflow definition not found: {workflow_id}@{workflow_version}")
    return _workflow_isolation_plan(load_workflow_yaml_text(workflow_definition.yaml_text))


def _workflow_record_is_code_modification(repository: TaskRepository, workflow_id: str, workflow_version: str) -> bool:
    return bool(_workflow_record_isolation_plan(repository, workflow_id, workflow_version)["code_modification"])


_GRAPH_ACTIVITY_TIMEOUT_OVERHEAD_SECONDS = 90


def _timeout_seconds_from_config(value: Any) -> int | None:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    if seconds < 1:
        return None
    return seconds


def _declared_timeout_seconds_from_node_config(config: dict[str, Any]) -> list[int]:
    timeouts: list[int] = []
    node_timeout = _timeout_seconds_from_config(config.get("timeout_seconds"))
    if node_timeout is not None:
        timeouts.append(node_timeout)
    backend = config.get("backend")
    if isinstance(backend, dict):
        backend_timeout = _timeout_seconds_from_config(backend.get("timeout_seconds"))
        if backend_timeout is not None:
            timeouts.append(backend_timeout)
    return timeouts


def _workflow_record_declared_timeout_seconds(
    repository: TaskRepository,
    workflow_id: str,
    workflow_version: str,
) -> tuple[int | None, int | None]:
    workflow_definition = repository.get_workflow_definition(workflow_id, workflow_version)
    if workflow_definition is None:
        raise ValueError(f"Workflow definition not found: {workflow_id}@{workflow_version}")
    workflow = load_workflow_yaml_text(workflow_definition.yaml_text)
    registry = build_default_registry()
    validate_workflow(workflow, registry)
    timeout_budget = 0
    max_timeout: int | None = None
    for node in workflow.spec.nodes:
        node_timeouts = _declared_timeout_seconds_from_node_config(resolve_node_config(workflow, node))
        if node_timeouts:
            node_timeout = max(node_timeouts)
            timeout_budget += node_timeout
            max_timeout = max(max_timeout or 0, node_timeout)
    return timeout_budget or None, max_timeout


def _graph_timeout_with_declared_node_margin(
    configured_graph_timeout_seconds: int,
    declared_node_timeout_budget_seconds: int | None,
) -> tuple[int, str]:
    configured = max(1, min(int(configured_graph_timeout_seconds), MAX_RUNTIME_LIMIT_SECONDS))
    if declared_node_timeout_budget_seconds is None:
        return configured, "runtime_limit"
    required = min(
        MAX_RUNTIME_LIMIT_SECONDS,
        declared_node_timeout_budget_seconds + _GRAPH_ACTIVITY_TIMEOUT_OVERHEAD_SECONDS,
    )
    if required > configured:
        return required, "node_timeout_margin"
    return configured, "runtime_limit"


def _workflow_execution_scope(
    workflow,
    isolation: dict[str, Any],
    *,
    materialized: bool,
    case_sensitive: bool,
) -> dict[str, Any] | None:
    return build_workflow_materialized_execution_scope(
        workflow,
        isolation,
        materialized=materialized,
        case_sensitive=case_sensitive,
    )


def _callable_accepts_keyword(callable_object: object, keyword: str) -> bool:
    parameters = signature(callable_object).parameters
    return keyword in parameters or any(
        parameter.kind == parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )


def _workflow_record_execution_scope(
    repository: TaskRepository,
    workflow_id: str,
    workflow_version: str,
    workflow_sha256: str,
    isolation: dict[str, Any],
    *,
    materialized: bool,
    case_sensitive: bool,
) -> dict[str, Any] | None:
    workflow_definition = repository.get_workflow_definition(workflow_id, workflow_version)
    if workflow_definition is None:
        raise ValueError(f"Workflow definition not found: {workflow_id}@{workflow_version}")
    if workflow_definition.sha256 != workflow_sha256:
        raise ValueError(f"Workflow definition hash mismatch: {workflow_id}@{workflow_version}")
    workflow = load_workflow_yaml_text(workflow_definition.yaml_text)
    return _workflow_execution_scope(
        workflow,
        isolation,
        materialized=materialized,
        case_sensitive=case_sensitive,
    )


def _load_task_human_gate_decisions(repository: TaskRepository, task_id: str) -> list[dict]:
    decisions = []
    approvals = repository.list_approval_requests(task_id=task_id, limit=200)
    for approval in reversed(approvals):
        metadata = approval.metadata or {}
        if metadata.get("kind") != "HUMAN_GATE":
            continue
        decisions.append(
            {
                "approval_request_id": approval.id,
                "gate_type": metadata.get("gate_type") or "human_gate",
                "status": approval.status,
                "decision": approval.decision or approval.status,
                "decided_by": approval.approved_by,
                "decision_reason": approval.decision_reason,
                "decided_at": approval.decided_at,
                "requested_at": approval.requested_at,
                "workflow_run_id": approval.workflow_run_id,
                "linked_artifact": {
                    "artifact_id": metadata.get("artifact_id"),
                    "display_artifacts": metadata.get("display_artifacts", []),
                },
            }
        )
    return decisions


def _usage_int(metadata: dict, key: str) -> int:
    try:
        return max(0, int(metadata.get(key) or 0))
    except (TypeError, ValueError):
        return 0


def _usage_float(metadata: dict, key: str) -> float:
    try:
        return max(0.0, float(metadata.get(key) or 0))
    except (TypeError, ValueError):
        return 0.0


def _record_artifact_budget_usage(
    repository: TaskRepository,
    *,
    task_id: str,
    workflow_run_id: str | None,
    artifact_type: str,
    artifact_sequence: int,
    payload: dict,
) -> None:
    if workflow_run_id is None:
        return
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return
    task = repository.get_task(task_id)
    if task is None or task.project_id is None:
        return
    backend = usage.get("backend") or payload.get("backend_type") or "unknown"
    model = usage.get("model") or payload.get("model") or "unknown"
    usage_date = current_timestamp()[:10]
    metadata = {
        "artifact_type": artifact_type,
        "artifact_sequence": artifact_sequence,
        "workflow_run_id": workflow_run_id,
        "node_id": payload.get("node_id"),
        "node_type": payload.get("node_type"),
        "usage": usage,
    }
    repository.record_budget_usage(
        project_id=task.project_id,
        usage_date=usage_date,
        backend=str(backend),
        model=str(model),
        input_tokens=_usage_int(usage, "input_tokens"),
        output_tokens=_usage_int(usage, "output_tokens"),
        cache_creation_tokens=_usage_int(usage, "cache_creation_tokens"),
        cache_read_tokens=_usage_int(usage, "cache_read_tokens"),
        runtime_seconds=_usage_float(usage, "latency_seconds"),
        metadata=metadata,
        idempotency_key=f"budget:{workflow_run_id}:{artifact_sequence}:{artifact_type}",
    )


def _json_safe_diagnostic_value(value: Any) -> Any:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): safe_value
            for key, item in value.items()
            if (safe_value := _json_safe_diagnostic_value(item)) is not None
        }
    if isinstance(value, list | tuple | set):
        return [
            safe_value
            for item in value
            if (safe_value := _json_safe_diagnostic_value(item)) is not None
        ]
    return str(value)


def _exception_diagnostics(exc: BaseException) -> dict[str, Any]:
    diagnostics = getattr(exc, "diagnostics", None)
    if not isinstance(diagnostics, dict):
        return {}
    return _json_safe_diagnostic_value(diagnostics)


def _is_agent_backend_failure(exc: BaseException, diagnostics: dict[str, Any]) -> bool:
    return bool(diagnostics) or type(exc).__name__.startswith("AgentBackend")


def _safe_retry_assessment(
    *,
    event: GraphStepEvent,
    workflow_run_id: str | None,
    node_run_id: str | None,
) -> dict[str, Any]:
    return {
        "activity_retry_safe": False,
        "reason": "graph activity may have invoked an agent or mutated a worktree",
        "manual_retry_safe_if": [
            "worktree status inspected",
            "no unsafe direct mutations outside allowed paths",
            "existing side effects reused by idempotency key where available",
        ],
        "retry_entrypoint": event.node_id,
        "workflow_run_id": workflow_run_id,
        "node_run_id": node_run_id,
    }


class GraphProgressRecorder:
    def __init__(
        self,
        repository: TaskRepository,
        task_id: str,
        workflow_run_id: str | None = None,
    ) -> None:
        self.repository = repository
        self.task_id = task_id
        self.workflow_run_id = workflow_run_id
        self.node_runs: dict[str, str] = {}

    def _project_phase08_artifact(self, artifact_type: str, payload: dict[str, Any]) -> None:
        payload_type = payload.get("artifactType") if isinstance(payload, dict) else None
        if artifact_type == "PATCH_SET" or payload_type == "PATCH_SET":
            try:
                self.repository.create_patch_set(payload)
            except Exception as exc:
                log_exception(
                    logger,
                    "graph.persistence.phase08_patch_set_projection_failed",
                    task_id=self.task_id,
                    workflow_run_id=self.workflow_run_id,
                    artifact_type=artifact_type,
                    error_type=type(exc).__name__,
                )
        elif artifact_type == "INTEGRATION_ARBITER_REPORT" or payload_type == "INTEGRATION_ARBITER_REPORT":
            patch_sets = payload.get("patchSets") if isinstance(payload, dict) else None
            if not isinstance(patch_sets, list):
                return
            for patch in patch_sets:
                if not isinstance(patch, dict):
                    continue
                patch_set_id = patch.get("patchSetId")
                patch_status = patch.get("status")
                if not isinstance(patch_set_id, str) or not isinstance(patch_status, str):
                    continue
                try:
                    if patch_status in {"rejected", "needs_repair", "applied"}:
                        self.repository.update_patch_set_status(patch_set_id, patch_status)
                except Exception as exc:
                    log_exception(
                        logger,
                        "graph.persistence.phase08_arbiter_projection_failed",
                        task_id=self.task_id,
                        workflow_run_id=self.workflow_run_id,
                        artifact_type=artifact_type,
                        patch_set_id=patch_set_id,
                        error_type=type(exc).__name__,
                    )

    def record_step_started(self, event: GraphStepEvent) -> None:
        node_run_id = None
        if self.workflow_run_id and event.node_id and event.node_type:
            node_run = self.repository.start_workflow_node_run(
                workflow_run_id=self.workflow_run_id,
                node_id=event.node_id,
                node_type=event.node_type,
            )
            node_run_id = node_run.id
            self.node_runs[event.node_id] = node_run.id
            log_event(
                logger,
                "graph.persistence.node_run.started",
                level="debug",
                task_id=self.task_id,
                workflow_run_id=self.workflow_run_id,
                node_id=event.node_id,
                node_type=event.node_type,
                node_run_id=node_run_id,
                status=node_run.status,
            )
        payload = {
            "schema_version": GRAPH_SCHEMA_VERSION,
            "stage": event.stage,
            "stage_status": STAGE_STATUS_STARTED,
            "sequence": event.sequence,
            "artifact_type": event.artifact_type,
        }
        if self.workflow_run_id is not None:
            payload["workflow_run_id"] = self.workflow_run_id
        if event.node_id:
            payload.update(
                {
                    "node_id": event.node_id,
                    "node_type": event.node_type,
                    "node_run_id": node_run_id,
                }
            )
        event_idempotency_key = (
            f"graph-step-started:{self.workflow_run_id}:{event.node_id}:{event.sequence}"
            if self.workflow_run_id and event.node_id
            else None
        )
        self.repository.append_event(
            self.task_id,
            "GRAPH_STEP_STARTED",
            f"Graph step started: {event.stage}",
            payload,
            idempotency_key=event_idempotency_key,
        )
        log_event(
            logger,
            "graph.persistence.task_event.appended",
            level="debug",
            task_id=self.task_id,
            workflow_run_id=self.workflow_run_id,
            node_id=event.node_id,
            node_type=event.node_type,
            node_run_id=node_run_id,
            task_event_type="GRAPH_STEP_STARTED",
            idempotency_key=event_idempotency_key,
        )

    def record_artifact_completed(self, artifact: GraphArtifact) -> None:
        payload = dict(artifact.payload)
        payload.setdefault("task_id", self.task_id)
        if self.workflow_run_id is not None:
            payload.setdefault("workflow_run_id", self.workflow_run_id)
        payload.setdefault("artifact_type", artifact.type)
        payload.setdefault("validation_errors", [])
        node_id = payload.get("node_id")
        node_run_id = self.node_runs.get(node_id) if isinstance(node_id, str) else None
        artifact_key = (
            f"artifact:{self.workflow_run_id}:{node_id}:{artifact.sequence}:{artifact.type}"
            if self.workflow_run_id and isinstance(node_id, str)
            else None
        )
        persisted_artifact = self.repository.create_artifact(
            self.task_id,
            artifact.type,
            artifact.name,
            payload,
            workflow_run_id=self.workflow_run_id,
            node_run_id=node_run_id,
            idempotency_key=artifact_key,
        )
        log_event(
            logger,
            "graph.persistence.artifact.persisted",
            level="debug",
            task_id=self.task_id,
            workflow_run_id=self.workflow_run_id,
            node_id=node_id,
            node_type=payload.get("node_type"),
            node_run_id=node_run_id,
            artifact_id=persisted_artifact.id,
            artifact_type=artifact.type,
            artifact_sequence=artifact.sequence,
            idempotency_key=artifact_key,
        )
        self._project_phase08_artifact(persisted_artifact.type, persisted_artifact.payload)
        _record_artifact_budget_usage(
            self.repository,
            task_id=self.task_id,
            workflow_run_id=self.workflow_run_id,
            artifact_type=artifact.type,
            artifact_sequence=artifact.sequence,
            payload=payload,
        )
        completed_payload = {
            "schema_version": GRAPH_SCHEMA_VERSION,
            "stage": artifact.stage,
            "stage_status": artifact.stage_status,
            "sequence": artifact.sequence,
            "artifact_id": persisted_artifact.id,
            "artifact_type": artifact.type,
            "artifact_name": artifact.name,
        }
        if self.workflow_run_id is not None:
            completed_payload["workflow_run_id"] = self.workflow_run_id
        if isinstance(node_id, str):
            completed_payload.update(
                {
                    "node_id": node_id,
                    "node_type": payload.get("node_type"),
                    "node_run_id": node_run_id,
                }
            )
        event_idempotency_key = (
            f"graph-step-completed:{self.workflow_run_id}:{node_id}:{artifact.sequence}:{artifact.type}"
            if self.workflow_run_id and isinstance(node_id, str)
            else None
        )
        self.repository.append_event(
            self.task_id,
            "GRAPH_STEP_COMPLETED",
            f"Graph produced artifact: {artifact.type}",
            completed_payload,
            idempotency_key=event_idempotency_key,
        )
        log_event(
            logger,
            "graph.persistence.task_event.appended",
            level="debug",
            task_id=self.task_id,
            workflow_run_id=self.workflow_run_id,
            node_id=node_id,
            node_type=payload.get("node_type"),
            node_run_id=node_run_id,
            artifact_id=persisted_artifact.id,
            artifact_type=artifact.type,
            task_event_type="GRAPH_STEP_COMPLETED",
            idempotency_key=event_idempotency_key,
        )
        if artifact.type in {"VERIFY_RESULT", "TEST_RESULT", "LINT_RESULT", "TYPECHECK_RESULT"}:
            passed = bool(payload.get("passed"))
            accepted = bool(payload.get("accepted", passed))
            allowed_exit_code = bool(payload.get("allowed_exit_code", False))
            if passed:
                stage_status = STAGE_STATUS_COMPLETED
            elif accepted:
                stage_status = payload.get("stage_status") or artifact.stage_status
                if stage_status == STAGE_STATUS_FAILED:
                    stage_status = STAGE_STATUS_SKIPPED
            else:
                stage_status = STAGE_STATUS_FAILED
            verify_payload = {
                "schema_version": GRAPH_SCHEMA_VERSION,
                "stage": artifact.stage,
                "stage_status": stage_status,
                "artifact_id": persisted_artifact.id,
                "artifact_type": artifact.type,
                "passed": passed,
                "accepted": accepted,
                "allowed_exit_code": allowed_exit_code,
                "exit_code": payload.get("exit_code"),
                "command": payload.get("command"),
                "summary": payload.get("summary"),
            }
            if self.workflow_run_id is not None:
                verify_payload["workflow_run_id"] = self.workflow_run_id
            if isinstance(node_id, str):
                verify_payload["node_run_id"] = node_run_id
            status_label = "completed" if passed else "skipped" if accepted else "failed"
            self.repository.append_event(
                self.task_id,
                "VERIFY_COMPLETED" if accepted else "VERIFY_FAILED",
                f"Verification command {status_label}: {artifact.type}",
                verify_payload,
                idempotency_key=(
                    f"verify-completed:{self.workflow_run_id}:{node_id}:{artifact.sequence}:{artifact.type}"
                    if self.workflow_run_id and isinstance(node_id, str)
                    else None
                ),
            )

    def get_completed_side_effect(self, event: GraphSideEffectEvent) -> dict | None:
        completed = self.repository.get_completed_side_effect(event.idempotency_key)
        if completed:
            log_event(
                logger,
                "graph.persistence.side_effect.reused",
                level="debug",
                task_id=self.task_id,
                workflow_run_id=event.workflow_run_id,
                node_id=event.node_id,
                node_type=event.node_type,
                node_run_id=self.node_runs.get(event.node_id),
                side_effect_type=event.side_effect_type,
                idempotency_key=event.idempotency_key,
            )
        return completed.result if completed else None

    def record_side_effect_started(self, event: GraphSideEffectEvent) -> None:
        self.repository.start_side_effect(
            workflow_run_id=event.workflow_run_id,
            node_id=event.node_id,
            side_effect_type=event.side_effect_type,
            node_run_id=self.node_runs.get(event.node_id),
            attempt=event.attempt,
            input=event.input,
            idempotency_key=event.idempotency_key,
        )
        log_event(
            logger,
            "graph.persistence.side_effect.started",
            level="debug",
            task_id=self.task_id,
            workflow_run_id=event.workflow_run_id,
            node_id=event.node_id,
            node_type=event.node_type,
            node_run_id=self.node_runs.get(event.node_id),
            side_effect_type=event.side_effect_type,
            attempt=event.attempt,
            idempotency_key=event.idempotency_key,
        )

    def record_side_effect_completed(self, event: GraphSideEffectEvent, result: dict) -> None:
        self.repository.complete_side_effect(event.idempotency_key, result=result)
        log_event(
            logger,
            "graph.persistence.side_effect.completed",
            level="debug",
            task_id=self.task_id,
            workflow_run_id=event.workflow_run_id,
            node_id=event.node_id,
            node_type=event.node_type,
            node_run_id=self.node_runs.get(event.node_id),
            side_effect_type=event.side_effect_type,
            idempotency_key=event.idempotency_key,
        )

    def record_side_effect_failed(self, event: GraphSideEffectEvent, exc: BaseException) -> None:
        self.repository.fail_side_effect(
            event.idempotency_key,
            error={"error_type": type(exc).__name__, "error": str(exc)},
        )
        log_event(
            logger,
            "graph.persistence.side_effect.failed",
            level="warning",
            task_id=self.task_id,
            workflow_run_id=event.workflow_run_id,
            node_id=event.node_id,
            node_type=event.node_type,
            node_run_id=self.node_runs.get(event.node_id),
            side_effect_type=event.side_effect_type,
            idempotency_key=event.idempotency_key,
            error_type=type(exc).__name__,
            error=str(exc),
        )

    def record_step_completed(self, event: GraphStepEvent) -> None:
        if self.workflow_run_id and event.node_id:
            self.repository.complete_workflow_node_run(
                self.workflow_run_id,
                event.node_id,
                output={
                    "stage": event.stage,
                    "artifact_type": event.artifact_type,
                    "sequence": event.sequence,
                },
            )
            log_event(
                logger,
                "graph.persistence.node_run.completed",
                level="debug",
                task_id=self.task_id,
                workflow_run_id=self.workflow_run_id,
                node_id=event.node_id,
                node_type=event.node_type,
                node_run_id=self.node_runs.get(event.node_id),
                artifact_type=event.artifact_type,
                sequence=event.sequence,
            )

    def record_step_failed(self, event: GraphStepEvent, exc: BaseException) -> None:
        node_run_id = self.node_runs.get(event.node_id) if event.node_id else None
        diagnostics = _exception_diagnostics(exc)
        error_payload: dict[str, Any] = {"error_type": type(exc).__name__, "error": str(exc)}
        if diagnostics:
            error_payload["diagnostics"] = diagnostics
        if _is_agent_backend_failure(exc, diagnostics):
            error_payload["safe_retry"] = _safe_retry_assessment(
                event=event,
                workflow_run_id=self.workflow_run_id,
                node_run_id=node_run_id,
            )
        if self.workflow_run_id and event.node_id:
            self.repository.fail_workflow_node_run(
                self.workflow_run_id,
                event.node_id,
                error=error_payload,
            )
            log_event(
                logger,
                "graph.persistence.node_run.failed",
                level="warning",
                task_id=self.task_id,
                workflow_run_id=self.workflow_run_id,
                node_id=event.node_id,
                node_type=event.node_type,
                node_run_id=node_run_id,
                artifact_type=event.artifact_type,
                sequence=event.sequence,
                error_type=type(exc).__name__,
                error=str(exc),
            )
        failed_payload = {
            "schema_version": GRAPH_SCHEMA_VERSION,
            "stage": event.stage,
            "stage_status": STAGE_STATUS_FAILED,
            "sequence": event.sequence,
            "artifact_type": event.artifact_type,
            **error_payload,
        }
        if self.workflow_run_id is not None:
            failed_payload["workflow_run_id"] = self.workflow_run_id
        if event.node_id:
            failed_payload.update(
                {
                    "node_id": event.node_id,
                    "node_type": event.node_type,
                    "node_run_id": node_run_id,
                }
            )
        event_idempotency_key = (
            f"graph-step-failed:{self.workflow_run_id}:{event.node_id}:{event.sequence}"
            if self.workflow_run_id and event.node_id
            else None
        )
        self.repository.append_event(
            self.task_id,
            "GRAPH_STEP_FAILED",
            f"Graph step failed: {event.stage}",
            failed_payload,
            idempotency_key=event_idempotency_key,
        )
        log_event(
            logger,
            "graph.persistence.task_event.appended",
            level="debug",
            task_id=self.task_id,
            workflow_run_id=self.workflow_run_id,
            node_id=event.node_id,
            node_type=event.node_type,
            node_run_id=self.node_runs.get(event.node_id),
            artifact_type=event.artifact_type,
            task_event_type="GRAPH_STEP_FAILED",
            idempotency_key=event_idempotency_key,
        )


@activity.defn
async def mark_task_running(task_id: str) -> None:
    started_at = time.monotonic()
    log_event(logger, "activity.mark_task_running.started", task_id=task_id)
    try:
        repository = TaskRepository()
        _require_task(repository, task_id)
        repository.update_task_status(task_id, TASK_STATUS_RUNNING)
        workflow_run = repository.get_latest_workflow_run_for_task(task_id)
        if workflow_run:
            repository.mark_workflow_run_running(workflow_run.id)
        repository.mark_backlog_item_running_for_task(task_id)
        repository.append_event(task_id, "TASK_RUNNING", "Task workflow is running")
    except Exception as exc:
        log_exception(
            logger,
            "activity.mark_task_running.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.mark_task_running.completed",
        task_id=task_id,
        workflow_run_id=workflow_run.id if workflow_run else None,
        duration_ms=_duration_ms(started_at),
    )


@activity.defn
async def plan_task_execution(task_id: str) -> dict:
    started_at = time.monotonic()
    log_event(logger, "activity.plan_task_execution.started", task_id=task_id)
    try:
        repository = TaskRepository()
        context = repository.get_task_execution_context(task_id)
        if context is None:
            raise ValueError(f"Task not found: {task_id}")
        runtime_limits = resolve_runtime_limits()
        graph_timeout_seconds = runtime_limits.task_graph_activity_timeout_seconds
        declared_node_timeout_budget_seconds: int | None = None
        max_declared_node_timeout_seconds: int | None = None
        materialized_links = repository.list_materialized_task_links_for_task(task_id)
        materialized_hints = normalize_materialized_execution_hints(
            repository.get_materialized_task_execution_hints(task_id)
        )
        materialized = bool(materialized_links) or materialized_hints is not None
        if materialized_links and materialized_hints is None:
            raise ValueError(
                "Task execution scope preflight failed: materialized task execution hints are missing"
            )
        lock_config = getattr(getattr(runtime_limits, "code_task_isolation", None), "locks", None)
        path_case_sensitive = bool(getattr(lock_config, "path_case_sensitive", False))
        steps = repository.list_task_pipeline_steps(task_id)
        if steps:
            step_plans = []
            for step in steps:
                workflow_isolation = _workflow_record_isolation_plan(
                    repository,
                    step.workflow_id,
                    step.workflow_version,
                )
                step_metadata = step.metadata or {}
                raw_step_hints = step_metadata.get("materializedExecutionHints")
                step_hints = normalize_materialized_execution_hints(
                    raw_step_hints if isinstance(raw_step_hints, dict) else materialized_hints
                )
                if materialized and step_hints is None:
                    raise ValueError(
                        "Task execution scope preflight failed: materialized pipeline step "
                        f"{step.step_key} execution hints are missing"
                    )
                step_isolation = materialized_hints_to_isolation_plan(
                    step_hints,
                    fallback=workflow_isolation,
                )
                node_timeout_budget, node_timeout_max = _workflow_record_declared_timeout_seconds(
                    repository,
                    step.workflow_id,
                    step.workflow_version,
                )
                if node_timeout_budget is not None:
                    declared_node_timeout_budget_seconds = (
                        declared_node_timeout_budget_seconds or 0
                    ) + node_timeout_budget
                if node_timeout_max is not None:
                    max_declared_node_timeout_seconds = max(
                        max_declared_node_timeout_seconds or 0,
                        node_timeout_max,
                    )
                step_plans.append(
                    {
                        "step_order": step.step_order,
                        "step_key": step.step_key,
                        "step_name": step.step_name,
                        "workflow_id": step.workflow_id,
                        "workflow_version": step.workflow_version,
                        "workflow_sha256": step.workflow_sha256,
                        "is_code_modification": bool(step_isolation["code_modification"]),
                        "task_isolation": step_isolation,
                        "materialized": materialized,
                    }
                )
            task_isolation = _merge_isolation_plans([step["task_isolation"] for step in step_plans])
            if any(
                step["task_isolation"].get("source") == "materialized_work_package"
                for step in step_plans
            ):
                task_isolation["source"] = "materialized_work_package"
            step_scopes = []
            for step_plan in step_plans:
                scope = _workflow_record_execution_scope(
                    repository,
                    step_plan["workflow_id"],
                    step_plan["workflow_version"],
                    step_plan["workflow_sha256"],
                    step_plan["task_isolation"],
                    materialized=bool(step_plan.pop("materialized")),
                    case_sensitive=path_case_sensitive,
                )
                step_plan["execution_scope"] = scope
                if scope is not None:
                    step_scopes.append(scope)
            execution_scope = _merge_execution_scopes(step_scopes)
            if execution_scope is not None:
                task_isolation["execution_scope"] = execution_scope
            is_code_modification = bool(task_isolation["code_modification"])
            result = {
                "mode": "pipeline",
                "task_graph_activity_timeout_seconds": graph_timeout_seconds,
                "steps": step_plans,
                "execution_scope": execution_scope,
            }
        else:
            task = repository.ensure_task_workflow_definition(task_id)
            if not task.workflow_definition_id or not task.workflow_definition_version:
                raise ValueError(f"Task has no workflow definition: {task_id}")
            (
                declared_node_timeout_budget_seconds,
                max_declared_node_timeout_seconds,
            ) = _workflow_record_declared_timeout_seconds(
                repository,
                task.workflow_definition_id,
                task.workflow_definition_version,
            )
            task_isolation = _workflow_record_isolation_plan(
                repository,
                task.workflow_definition_id,
                task.workflow_definition_version,
            )
            task_isolation = materialized_hints_to_isolation_plan(
                materialized_hints,
                fallback=task_isolation,
            )
            execution_scope = _workflow_record_execution_scope(
                repository,
                task.workflow_definition_id,
                task.workflow_definition_version,
                task.workflow_definition_sha256 or "",
                task_isolation,
                materialized=materialized,
                case_sensitive=path_case_sensitive,
            )
            if execution_scope is not None:
                task_isolation["execution_scope"] = execution_scope
            is_code_modification = bool(task_isolation["code_modification"])
            result = {
                "mode": "single",
                "task_graph_activity_timeout_seconds": graph_timeout_seconds,
                "execution_scope": execution_scope,
            }
        graph_timeout_seconds, graph_timeout_source = _graph_timeout_with_declared_node_margin(
            graph_timeout_seconds,
            declared_node_timeout_budget_seconds,
        )
        result["task_graph_activity_timeout_seconds"] = graph_timeout_seconds
        result["task_graph_activity_timeout_source"] = graph_timeout_source
        result["task_graph_task_queue"] = get_settings().temporal_agent_task_queue
        if declared_node_timeout_budget_seconds is not None:
            result["declared_node_timeout_budget_seconds"] = declared_node_timeout_budget_seconds
        if max_declared_node_timeout_seconds is not None:
            result["max_declared_node_timeout_seconds"] = max_declared_node_timeout_seconds
        lock_config = getattr(getattr(runtime_limits, "code_task_isolation", None), "locks", None)
        configured_ttl_seconds = int(getattr(lock_config, "resource_lock_ttl_seconds", 1800) or 1800)
        heartbeat_interval_seconds = int(
            getattr(lock_config, "resource_lock_heartbeat_interval_seconds", 60) or 60
        )
        resource_lock_ttl_seconds = max(
            configured_ttl_seconds,
            int(graph_timeout_seconds) + heartbeat_interval_seconds * 2,
        )
        human_gate_lock_strategy = str(getattr(lock_config, "human_gate_lock_strategy", "hold") or "hold")
        max_predicted_paths = int(getattr(lock_config, "max_predicted_paths", 20) or 0)
        task_text = "\n".join(
            str(value)
            for value in (getattr(context.task, "title", ""), getattr(context.task, "description", ""))
            if value
        )
        predicted_paths = extract_path_tokens(
            task_text,
            max_paths=max_predicted_paths,
            case_sensitive=path_case_sensitive,
        )
        if materialized_hints and task_isolation.get("owned_paths"):
            predicted_paths = []
        resource_locks = _resource_locks_for_isolation(
            context.project.id,
            task_isolation,
            runtime_limits,
            predicted_paths=predicted_paths,
        )
        resource_key = resource_locks[0]["resource_key"] if len(resource_locks) == 1 else None
        result.update(
            {
                "project_id": context.project.id,
                "is_code_modification": is_code_modification,
                "task_isolation": task_isolation,
                "resource_locks": resource_locks,
                "resource_key": resource_key,
                "resource_lock_ttl_seconds": resource_lock_ttl_seconds,
                "resource_lock_heartbeat_interval_seconds": heartbeat_interval_seconds,
                "human_gate_lock_strategy": human_gate_lock_strategy,
            }
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.plan_task_execution.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.plan_task_execution.completed",
        task_id=task_id,
        mode=result["mode"],
        step_count=len(result.get("steps", [])),
        task_graph_activity_timeout_seconds=result.get("task_graph_activity_timeout_seconds"),
        is_code_modification=result.get("is_code_modification"),
        resource_key=result.get("resource_key"),
        resource_lock_count=len(result.get("resource_locks", [])),
        duration_ms=_duration_ms(started_at),
    )
    return result


@activity.defn
async def acquire_code_write_lock(task_id: str, plan: dict) -> dict:
    started_at = time.monotonic()
    resource_locks = list(plan.get("resource_locks") or [])
    if not resource_locks and plan.get("resource_key"):
        resource_locks = [
            {
                "resource_key": str(plan["resource_key"]),
                "mode": RESOURCE_LOCK_EXCLUSIVE,
                "reason": "legacy:code-write",
            }
        ]
    resource_locks = sorted(resource_locks, key=lambda lock: str(lock.get("resource_key") or ""))
    log_event(
        logger,
        "activity.acquire_code_write_lock.started",
        task_id=task_id,
        is_code_modification=bool(plan.get("is_code_modification")),
        resource_lock_count=len(resource_locks),
    )
    if not resource_locks:
        return {"acquired": False, "locks": [], "resource_key": None}
    repository = TaskRepository()
    ttl_seconds = _resource_lock_ttl_seconds(plan)
    human_gate_lock_strategy = str(plan.get("human_gate_lock_strategy") or "hold")
    acquired = []
    try:
        context = repository.get_task_execution_context(task_id)
        if context is None:
            raise ValueError(f"Task not found: {task_id}")
        for requested_lock in resource_locks:
            resource_key = str(requested_lock.get("resource_key") or "").strip()
            if not resource_key:
                raise ValueError("Resource lock plan contains an empty resource_key")
            mode = str(requested_lock.get("mode") or RESOURCE_LOCK_EXCLUSIVE).lower()
            lock = repository.acquire_resource_lock(
                project_id=context.project.id,
                resource_key=resource_key,
                holder_type=_CODE_WRITE_LOCK_HOLDER_TYPE,
                holder_id=task_id,
                task_id=task_id,
                mode=mode,
                ttl_seconds=ttl_seconds,
                metadata={"plan": plan, "requested_lock": requested_lock},
            )
            acquired.append(
                _resource_lock_payload(
                    lock,
                    reason=requested_lock.get("reason"),
                    capability=requested_lock.get("capability"),
                )
            )
        payload = {
            "project_id": context.project.id,
            "locks": acquired,
            "resource_keys": [lock["resource_key"] for lock in acquired],
            "lock_count": len(acquired),
            "ttl_seconds": ttl_seconds,
            "human_gate_lock_strategy": human_gate_lock_strategy,
        }
        repository.append_event(
            task_id,
            "RESOURCE_LOCK_ACQUIRED",
            f"Acquired resource locks: {len(acquired)}",
            payload,
        )
        result = {"acquired": bool(acquired), **payload}
    except ResourceLockConflictError as exc:
        if acquired:
            repository.release_resource_locks_for_holder(
                holder_type=_CODE_WRITE_LOCK_HOLDER_TYPE,
                holder_id=task_id,
                metadata={"release_reason": "acquire_conflict_rollback"},
            )
        conflict_payload = {
            "acquired": False,
            "blocked": True,
            "project_id": context.project.id,
            "resource_key": exc.resource_key,
            "requested_resource_key": exc.requested_resource_key,
            "requested_mode": exc.requested_mode,
            "blocking_resource_key": exc.blocking_resource_key,
            "blocking_mode": exc.blocking_mode,
            "blocking_lock_id": exc.active_lock.id,
            "blocking_holder_type": exc.active_lock.holder_type,
            "blocking_holder_id": exc.active_lock.holder_id,
            "blocking_task_id": exc.active_lock.task_id,
            "blocking_lock_heartbeat_at": exc.active_lock.heartbeat_at,
            "blocking_lock_expires_at": exc.active_lock.expires_at,
            "conflict_reason": exc.conflict_reason,
            "rolled_back_resource_keys": [lock["resource_key"] for lock in acquired],
            "locks": [],
        }
        repository.append_event(
            task_id,
            "RESOURCE_LOCK_CONFLICT",
            f"Resource lock conflict: {exc.requested_resource_key}",
            conflict_payload,
        )
        log_event(
            logger,
            "activity.acquire_code_write_lock.conflict",
            task_id=task_id,
            requested_resource_key=exc.requested_resource_key,
            blocking_resource_key=exc.blocking_resource_key,
            requested_mode=exc.requested_mode,
            blocking_mode=exc.blocking_mode,
            conflict_reason=exc.conflict_reason,
            blocking_holder_id=exc.active_lock.holder_id,
            duration_ms=_duration_ms(started_at),
        )
        result = conflict_payload
    except Exception as exc:
        if acquired:
            repository.release_resource_locks_for_holder(
                holder_type=_CODE_WRITE_LOCK_HOLDER_TYPE,
                holder_id=task_id,
                metadata={"release_reason": "acquire_error_rollback"},
            )
        log_exception(
            logger,
            "activity.acquire_code_write_lock.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.acquire_code_write_lock.completed",
        task_id=task_id,
        resource_lock_count=len(result.get("locks", [])),
        duration_ms=_duration_ms(started_at),
    )
    return result


@activity.defn
async def heartbeat_code_write_lock(
    task_id: str,
    reason: str = "workflow_heartbeat",
    ttl_seconds: int | None = None,
) -> dict:
    started_at = time.monotonic()
    log_event(logger, "activity.heartbeat_code_write_lock.started", task_id=task_id, reason=reason)
    try:
        if ttl_seconds is None:
            runtime_limits = resolve_runtime_limits()
            lock_config = getattr(getattr(runtime_limits, "code_task_isolation", None), "locks", None)
            ttl_seconds = int(getattr(lock_config, "resource_lock_ttl_seconds", 1800) or 1800)
        repository = TaskRepository()
        renewed = repository.heartbeat_resource_locks_for_holder(
            holder_type=_CODE_WRITE_LOCK_HOLDER_TYPE,
            holder_id=task_id,
            ttl_seconds=ttl_seconds,
            metadata={"last_heartbeat_reason": reason},
        )
        locks = [_resource_lock_payload(lock) for lock in renewed]
        payload = {
            "renewed_count": len(locks),
            "reason": reason,
            "ttl_seconds": ttl_seconds,
            "locks": locks,
        }
        repository.append_event(
            task_id,
            "RESOURCE_LOCK_RENEWED",
            "Renewed resource locks",
            payload,
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.heartbeat_code_write_lock.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.heartbeat_code_write_lock.completed",
        task_id=task_id,
        renewed_count=len(locks),
        duration_ms=_duration_ms(started_at),
    )
    return payload


@activity.defn
async def release_code_write_lock(task_id: str, reason: str = "completed") -> dict:
    started_at = time.monotonic()
    log_event(logger, "activity.release_code_write_lock.started", task_id=task_id, reason=reason)
    try:
        repository = TaskRepository()
        active_locks = repository.list_active_resource_locks_for_task(task_id)
        locks = [_resource_lock_payload(lock) for lock in active_locks]
        released_count = repository.release_resource_locks_for_holder(
            holder_type=_CODE_WRITE_LOCK_HOLDER_TYPE,
            holder_id=task_id,
            metadata={"release_reason": reason},
        )
        repository.append_event(
            task_id,
            "RESOURCE_LOCK_RELEASED",
            "Released resource locks",
            {"released_count": released_count, "reason": reason, "locks": locks},
        )
        continuation = await _enqueue_materialized_plan_continuations_for_task(
            repository,
            task_id,
            trigger="resource_lock_released",
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.release_code_write_lock.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.release_code_write_lock.completed",
        task_id=task_id,
        released_count=released_count,
        duration_ms=_duration_ms(started_at),
    )
    return {"released_count": released_count, "reason": reason, "locks": locks, "continuation": continuation}


async def _run_task_graph_for_workflow_run(
    task_id: str,
    workflow_run_id: str,
    *,
    initial_artifacts: list[dict] | None = None,
    entrypoint: str | None = None,
    initial_status: str = TASK_STATUS_RUNNING,
    planned_execution_scope: dict[str, Any] | None = None,
) -> dict:
    started_at = time.monotonic()
    log_event(
        logger,
        "activity.run_task_graph_for_workflow_run.started",
        task_id=task_id,
        workflow_run_id=workflow_run_id,
    )
    try:
        repository = TaskRepository()
        context = repository.get_task_execution_context(task_id)
        if context is None:
            raise ValueError(f"Task not found: {task_id}")
        workflow_run = repository.get_workflow_run(workflow_run_id)
        if workflow_run is None:
            raise ValueError(f"Workflow run not found: {workflow_run_id}")
        if workflow_run.task_id != task_id:
            raise ValueError(f"Workflow run {workflow_run_id} does not belong to task {task_id}")
        if workflow_run.status != WORKFLOW_RUN_RUNNING:
            workflow_run = repository.mark_workflow_run_running(workflow_run.id) or workflow_run

        settings = get_settings()
        task = context.task
        project = context.project
        workflow_definition = repository.get_workflow_definition(
            workflow_run.workflow_id,
            workflow_run.workflow_version,
        )
        if workflow_definition is None:
            raise ValueError(
                "Workflow definition not found: "
                f"{workflow_run.workflow_id}@{workflow_run.workflow_version}"
            )
        if workflow_definition.sha256 != workflow_run.workflow_sha256:
            raise ValueError(
                "Workflow definition hash mismatch: "
                f"{workflow_run.workflow_id}@{workflow_run.workflow_version}"
            )
        workflow = load_workflow_yaml_text(workflow_definition.yaml_text)
        materialized_links = repository.list_materialized_task_links_for_task(task_id)
        raw_execution_hints = repository.get_materialized_task_execution_hints(task_id)
        materialized = bool(materialized_links) or raw_execution_hints is not None
        if materialized_links and raw_execution_hints is None:
            raise ValueError(
                "Task execution scope preflight failed: materialized task execution hints are missing"
            )
        if workflow_run.pipeline_step_order is not None:
            pipeline_step = next(
                (
                    step
                    for step in repository.list_task_pipeline_steps(task_id)
                    if step.step_order == workflow_run.pipeline_step_order
                ),
                None,
            )
            step_metadata = pipeline_step.metadata if pipeline_step is not None else None
            step_hints = (
                step_metadata.get("materializedExecutionHints")
                if isinstance(step_metadata, dict)
                else None
            )
            if isinstance(step_hints, dict):
                raw_execution_hints = step_hints
        normalized_hints = normalize_materialized_execution_hints(raw_execution_hints)
        if materialized and normalized_hints is None:
            raise ValueError(
                "Task execution scope preflight failed: materialized workflow execution hints "
                "are invalid"
            )
        runtime_limits = resolve_runtime_limits()
        lock_config = getattr(getattr(runtime_limits, "code_task_isolation", None), "locks", None)
        task_isolation = materialized_hints_to_isolation_plan(
            normalized_hints,
            fallback=_workflow_isolation_plan(workflow),
        )
        execution_scope = _workflow_execution_scope(
            workflow,
            task_isolation,
            materialized=materialized,
            case_sensitive=bool(getattr(lock_config, "path_case_sensitive", False)),
        )
        if planned_execution_scope is not None and execution_scope != planned_execution_scope:
            raise ValueError(
                "Task execution scope preflight failed: runtime scope differs from the locked plan"
            )
        if planned_execution_scope is not None:
            execution_scope = planned_execution_scope
        project_context = {
            "id": project.id,
            "name": project.name,
            "repo_path": project.repo_path,
            "default_branch": project.default_branch,
            "verify_command": settings.verify_command,
            "verify_timeout_seconds": settings.verify_timeout_seconds,
            "human_gate_decisions": _load_task_human_gate_decisions(repository, task_id),
        }
        materialized_link = materialized_links[0] if materialized_links else None
        execution_hints = repository.get_materialized_task_execution_hints(task_id) or {}
        execution_plan_hints = execution_hints.get("executionPlan") if isinstance(execution_hints, dict) else None
        if not isinstance(execution_plan_hints, dict):
            execution_plan_hints = {}
        if materialized_link is not None:
            integration_state = repository.get_project_state(
                project.id,
                _integration_state_key(materialized_link.work_item_id, materialized_link.plan_id),
            )
            integration_value = integration_state.value if integration_state and isinstance(integration_state.value, dict) else {}
            project_context.update(
                {
                    "work_item_id": materialized_link.work_item_id,
                    "plan_id": materialized_link.plan_id,
                    "work_package_id": execution_hints.get("workPackageId") or execution_plan_hints.get("workPackageId"),
                    "work_package_role": execution_hints.get("workPackageRole") or execution_plan_hints.get("role"),
                    "spec_freeze_id": execution_hints.get("specFreezeId") or execution_plan_hints.get("specFreezeId"),
                    "spec_version": execution_hints.get("specVersion") or execution_plan_hints.get("specVersion"),
                    "requires_patch_queue": bool(execution_hints.get("requiresPatchQueue")),
                    "original_default_branch": project.default_branch,
                    "base_ref": integration_value.get("headRef") or f"origin/{project.default_branch or 'main'}",
                    "base_commit": integration_value.get("headCommit"),
                    "integration_run_id": integration_value.get("lastIntegrationRunId"),
                }
            )
        if workflow_run.pipeline_step_order is not None:
            project_context.update(
                {
                    "workflow_run_id": workflow_run.id,
                    "pipeline_step_order": workflow_run.pipeline_step_order,
                    "pipeline_step_key": workflow_run.pipeline_step_key,
                    "pipeline_step_name": workflow_run.pipeline_step_name,
                }
            )
        if initial_artifacts is None:
            initial_artifacts = _load_pipeline_initial_artifacts(repository, workflow_run)
            if workflow_definition.id == "integration_merge" or any(
                node.uses == "builtin:integration_arbiter" for node in workflow.spec.nodes
            ):
                initial_artifacts = [
                    *initial_artifacts,
                    *_load_work_item_patch_queue_initial_artifacts(
                        repository,
                        work_item_id=project_context.get("work_item_id"),
                        plan_id=project_context.get("plan_id"),
                        start_sequence=len(initial_artifacts) + 1,
                    ),
                ]
        log_event(
            logger,
            "activity.run_task_graph_for_workflow_run.graph_started",
            task_id=task_id,
            initial_artifact_count=len(initial_artifacts),
            entrypoint=entrypoint,
            initial_status=initial_status,
            **_workflow_run_fields(workflow_run),
        )
        recorder = GraphProgressRecorder(repository, task_id, workflow_run.id)
        callbacks = GraphCallbacks(
            on_step_started=recorder.record_step_started,
            on_artifact_completed=recorder.record_artifact_completed,
            on_step_failed=recorder.record_step_failed,
            on_step_completed=recorder.record_step_completed,
            get_completed_side_effect=recorder.get_completed_side_effect,
            on_side_effect_started=recorder.record_side_effect_started,
            on_side_effect_completed=recorder.record_side_effect_completed,
            on_side_effect_failed=recorder.record_side_effect_failed,
        )
        graph_kwargs = {
            "task_id": task.id,
            "title": task.title,
            "description": task.description,
            "project": project_context,
            "callbacks": callbacks,
        }
        runner_mode = str(getattr(settings, "task_graph_runner_mode", "real") or "real").strip().lower()
        if runner_mode == "real":
            graph_parameters = signature(run_langgraph_task).parameters
            if _callable_accepts_keyword(run_langgraph_task, "runtime_context"):
                graph_kwargs["runtime_context"] = {"execution_scope": execution_scope}
            if "workflow" in graph_parameters:
                graph_kwargs["workflow"] = workflow
            if "initial_artifacts" in graph_parameters:
                graph_kwargs["initial_artifacts"] = initial_artifacts
            if "entrypoint" in graph_parameters:
                graph_kwargs["entrypoint"] = entrypoint
            if "initial_status" in graph_parameters:
                graph_kwargs["initial_status"] = initial_status
            result = run_langgraph_task(**graph_kwargs)
        elif runner_mode == "simulated":
            if _callable_accepts_keyword(run_simulated_task_graph, "runtime_context"):
                graph_kwargs["runtime_context"] = {"execution_scope": execution_scope}
            result = await run_simulated_task_graph(
                **graph_kwargs,
                workflow=workflow,
                initial_artifacts=initial_artifacts,
                entrypoint=entrypoint,
                initial_status=initial_status,
                delay_seconds=float(getattr(settings, "task_graph_simulated_delay_seconds", 0.0) or 0.0),
                status=str(getattr(settings, "task_graph_simulated_status", "SUCCEEDED") or "SUCCEEDED"),
                failed_task_ids=str(getattr(settings, "task_graph_simulated_failed_task_ids", "") or ""),
            )
        else:
            raise ValueError(f"Unsupported task graph runner mode: {runner_mode}")

        workflow_result = asdict(
            TaskWorkflowResult(
                task_id=task_id,
                status=result.status,
                artifact_count=max(0, len(result.artifacts) - len(initial_artifacts)),
                workflow_run_id=workflow_run.id,
            )
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.run_task_graph_for_workflow_run.failed",
            task_id=task_id,
            workflow_run_id=workflow_run_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.run_task_graph_for_workflow_run.completed",
        task_id=task_id,
        status=workflow_result["status"],
        artifact_count=workflow_result["artifact_count"],
        duration_ms=_duration_ms(started_at),
        **_workflow_run_fields(workflow_run),
    )
    return workflow_result


def _workflow_for_run(repository: TaskRepository, workflow_run):
    workflow_definition = repository.get_workflow_definition(
        workflow_run.workflow_id,
        workflow_run.workflow_version,
    )
    if workflow_definition is None:
        raise ValueError(
            "Workflow definition not found: "
            f"{workflow_run.workflow_id}@{workflow_run.workflow_version}"
        )
    if workflow_definition.sha256 != workflow_run.workflow_sha256:
        raise ValueError(
            "Workflow definition hash mismatch: "
            f"{workflow_run.workflow_id}@{workflow_run.workflow_version}"
        )
    return load_workflow_yaml_text(workflow_definition.yaml_text)


def _resolve_human_gate_node_id(repository: TaskRepository, human_gate: dict) -> str:
    node_id = human_gate.get("node_id")
    if isinstance(node_id, str) and node_id:
        return node_id
    approval_request_id = human_gate.get("approval_request_id")
    if isinstance(approval_request_id, str):
        approval_request = repository.get_approval_request(approval_request_id)
        metadata = approval_request.metadata if approval_request is not None else None
        node_id = metadata.get("node_id") if isinstance(metadata, dict) else None
        if isinstance(node_id, str) and node_id:
            return node_id
    raise RuntimeError("Cannot resume human gate because gate node_id is unknown")


@activity.defn
async def resume_task_graph_after_human_gate(
    task_id: str,
    human_gate: dict,
    planned_execution_scope: dict[str, Any] | None = None,
) -> dict:
    started_at = time.monotonic()
    workflow_run_id = human_gate["workflow_run_id"]
    log_event(
        logger,
        "activity.resume_task_graph_after_human_gate.started",
        task_id=task_id,
        workflow_run_id=workflow_run_id,
        approval_request_id=human_gate.get("approval_request_id"),
    )
    try:
        repository = TaskRepository()
        _require_task(repository, task_id)
        workflow_run = repository.get_workflow_run(workflow_run_id)
        if workflow_run is None:
            raise ValueError(f"Workflow run not found: {workflow_run_id}")
        if workflow_run.task_id != task_id:
            raise ValueError(f"Workflow run {workflow_run_id} does not belong to task {task_id}")
        workflow = _workflow_for_run(repository, workflow_run)
        gate_node_id = _resolve_human_gate_node_id(repository, human_gate)
        resume_entrypoint = next_node_after(workflow, gate_node_id)
        if resume_entrypoint is None:
            result = asdict(
                TaskWorkflowResult(
                    task_id=task_id,
                    status=TASK_STATUS_SUCCEEDED,
                    artifact_count=0,
                    workflow_run_id=workflow_run.id,
                )
            )
        else:
            gate_artifact_id = human_gate.get("artifact_id")
            if gate_artifact_id is None:
                approval_request_id = human_gate.get("approval_request_id")
                approval_request = (
                    repository.get_approval_request(approval_request_id)
                    if isinstance(approval_request_id, str)
                    else None
                )
                metadata = approval_request.metadata if approval_request is not None else None
                gate_artifact_id = metadata.get("artifact_id") if isinstance(metadata, dict) else None
            if gate_artifact_id is None:
                raise RuntimeError("Cannot resume human gate because artifact_id is unknown")
            initial_artifacts = _load_resume_initial_artifacts(
                repository,
                workflow_run,
                int(gate_artifact_id),
            )
            result = await _run_task_graph_for_workflow_run(
                task_id,
                workflow_run_id,
                initial_artifacts=initial_artifacts,
                entrypoint=resume_entrypoint,
                initial_status=TASK_STATUS_SUCCEEDED,
                planned_execution_scope=planned_execution_scope,
            )
    except Exception as exc:
        log_exception(
            logger,
            "activity.resume_task_graph_after_human_gate.failed",
            task_id=task_id,
            workflow_run_id=workflow_run_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.resume_task_graph_after_human_gate.completed",
        task_id=task_id,
        workflow_run_id=workflow_run_id,
        status=result.get("status"),
        artifact_count=result.get("artifact_count"),
        duration_ms=_duration_ms(started_at),
    )
    return result


@activity.defn
async def run_task_graph_for_workflow_run(
    task_id: str,
    workflow_run_id: str,
    planned_execution_scope: dict[str, Any] | None = None,
) -> dict:
    started_at = time.monotonic()
    log_event(
        logger,
        "activity.run_task_graph_for_workflow_run.activity_started",
        task_id=task_id,
        workflow_run_id=workflow_run_id,
    )
    try:
        result = await _run_task_graph_for_workflow_run(
            task_id,
            workflow_run_id,
            planned_execution_scope=planned_execution_scope,
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.run_task_graph_for_workflow_run.activity_failed",
            task_id=task_id,
            workflow_run_id=workflow_run_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.run_task_graph_for_workflow_run.activity_completed",
        task_id=task_id,
        workflow_run_id=workflow_run_id,
        status=result.get("status"),
        artifact_count=result.get("artifact_count"),
        duration_ms=_duration_ms(started_at),
    )
    return result


@activity.defn
async def run_task_graph(
    task_id: str,
    planned_execution_scope: dict[str, Any] | None = None,
) -> dict:
    started_at = time.monotonic()
    log_event(logger, "activity.run_task_graph.started", task_id=task_id)
    try:
        repository = TaskRepository()
        context = repository.get_task_execution_context(task_id)
        if context is None:
            raise ValueError(f"Task not found: {task_id}")
        task = repository.ensure_task_workflow_definition(task_id)
        workflow_run = repository.get_or_create_workflow_run_for_task(
            task_id=task_id,
            input={
                "title": task.title,
                "description": task.description,
                "project_id": task.project_id,
            },
            status=WORKFLOW_RUN_RUNNING,
        )
        result = await _run_task_graph_for_workflow_run(
            task_id,
            workflow_run.id,
            planned_execution_scope=planned_execution_scope,
        )
        result.pop("workflow_run_id", None)
    except Exception as exc:
        log_exception(
            logger,
            "activity.run_task_graph.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.run_task_graph.completed",
        task_id=task_id,
        workflow_run_id=workflow_run.id,
        status=result.get("status"),
        artifact_count=result.get("artifact_count"),
        duration_ms=_duration_ms(started_at),
    )
    return result


def _integration_run_payload(record) -> dict[str, Any] | None:
    return record.__dict__ if record is not None else None


def _integration_verification_payload(record) -> dict[str, Any] | None:
    return record.__dict__ if record is not None else None


def _repair_package_payload(record) -> dict[str, Any] | None:
    return record.__dict__ if record is not None else None


def _patch_set_payload(record) -> dict[str, Any]:
    return {
        "id": record.id,
        "workItemId": record.work_item_id,
        "planId": record.plan_id,
        "workPackageId": record.work_package_id,
        "producingTaskId": record.producing_task_id,
        "baseCommit": record.base_commit,
        "status": record.status,
        "diffArtifactPath": record.diff_artifact_path,
        "diff": record.diff_text,
        "affectedPaths": record.affected_paths,
        "addedTests": record.added_tests,
        "verificationCommands": record.verification_commands,
        "verificationResult": record.verification_result,
        "assumptions": record.assumptions,
        "integrationNotes": record.integration_notes,
        "riskLevel": record.risk_level,
        "specFreezeId": record.spec_freeze_id,
        "declaredSpecDrift": record.declared_spec_drift,
        "supersededByPatchSetId": record.superseded_by_patch_set_id,
    }


def _attempt_payload(record) -> dict[str, Any]:
    return record.__dict__


def _repair_failure_context(payload: dict, failure: dict | None = None) -> dict[str, Any]:
    failure_payload = dict(failure or payload.get("failure") or {})
    target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
    if target:
        failure_payload.setdefault("targetHeadCommit", target.get("headCommit"))
        failure_payload.setdefault("targetBaseCommit", target.get("baseCommit"))
        failure_payload.setdefault("targetMode", target.get("mode"))
    apply_result = payload.get("apply_result") if isinstance(payload.get("apply_result"), dict) else None
    if apply_result is not None:
        failure_payload.setdefault("applyResult", apply_result)
    verification = payload.get("verification") if isinstance(payload.get("verification"), dict) else None
    if verification is not None:
        failure_payload.setdefault("verification", verification)
    delivery = payload.get("delivery") if isinstance(payload.get("delivery"), dict) else None
    if delivery is not None:
        failure_payload.setdefault("delivery", delivery)
    return failure_payload


@activity.defn
async def start_integration_arbiter_run(payload: dict) -> dict:
    repository = TaskRepository()
    run = repository.get_latest_integration_run(payload["work_item_id"], payload["plan_id"])
    if run is None or payload.get("force_new_attempt") or run.status not in {INTEGRATION_RUN_STATUS_RUNNING}:
        try:
            run = repository.start_integration_run(
                project_id=payload["project_id"],
                work_item_id=payload["work_item_id"],
                plan_id=payload["plan_id"],
                workflow_id=payload.get("workflow_id"),
                workflow_run_id=payload.get("workflow_run_id"),
                status=INTEGRATION_RUN_STATUS_RUNNING,
                force_new_attempt=bool(payload.get("force_new_attempt")),
            )
        except Exception:
            if run is None:
                raise
    else:
        run = repository.update_integration_run(
            run.id,
            workflow_id=payload.get("workflow_id"),
            workflow_run_id=payload.get("workflow_run_id"),
            status=INTEGRATION_RUN_STATUS_RUNNING,
        )
    return _integration_run_payload(run)


@activity.defn
async def acquire_integration_lock(payload: dict) -> dict:
    repository = TaskRepository()
    resource_key = f"integration:{payload['work_item_id']}:{payload['plan_id']}"
    try:
        lock = repository.acquire_resource_lock(
            project_id=payload["project_id"],
            resource_key=resource_key,
            holder_type=_INTEGRATION_LOCK_HOLDER_TYPE,
            holder_id=payload["integration_run_id"],
            workflow_run_id=None,
            mode=RESOURCE_LOCK_EXCLUSIVE,
            ttl_seconds=int((payload.get("options") or {}).get("resource_lock_ttl_seconds") or 1800),
            metadata={
                "integration_run_id": payload["integration_run_id"],
                "plan_id": payload["plan_id"],
                "temporal_workflow_run_id": payload.get("workflow_run_id"),
            },
        )
    except ResourceLockConflictError as exc:
        return {
            "acquired": False,
            "blocked": True,
            "resource_key": resource_key,
            "blocking_lock_id": exc.active_lock.id,
            "blocking_holder_id": exc.active_lock.holder_id,
            "conflict_reason": exc.conflict_reason,
        }
    repository.update_integration_run(payload["integration_run_id"], resource_lock_id=lock.id)
    return {"acquired": True, "blocked": False, "lock": _resource_lock_payload(lock), "resource_key": resource_key}


@activity.defn
async def heartbeat_integration_lock(payload: dict) -> dict:
    repository = TaskRepository()
    renewed = repository.heartbeat_resource_locks_for_holder(
        holder_type=_INTEGRATION_LOCK_HOLDER_TYPE,
        holder_id=payload["integration_run_id"],
        ttl_seconds=int((payload.get("options") or {}).get("resource_lock_ttl_seconds") or 1800),
        metadata={"last_heartbeat_reason": payload.get("reason") or "workflow_heartbeat"},
    )
    return {"renewed_count": len(renewed), "locks": [_resource_lock_payload(lock) for lock in renewed]}


@activity.defn
async def release_integration_lock(payload: dict) -> dict:
    repository = TaskRepository()
    released_count = repository.release_resource_locks_for_holder(
        holder_type=_INTEGRATION_LOCK_HOLDER_TYPE,
        holder_id=payload["integration_run_id"],
        metadata={"release_reason": payload.get("reason") or "completed"},
    )
    return {"released_count": released_count, "reason": payload.get("reason") or "completed"}


@activity.defn
async def load_integration_arbiter_context(payload: dict) -> dict:
    repository = TaskRepository()
    options = payload.get("options") or {}
    patches = repository.list_patch_sets(payload["work_item_id"], payload["plan_id"])
    producing_task_ids = [str(item) for item in (options.get("producing_task_ids") or []) if str(item)]
    producing_task_id_set = set(producing_task_ids)
    scoped_patches = [patch for patch in patches if not producing_task_id_set or patch.producing_task_id in producing_task_id_set]
    if options.get("require_patch_sets_for_task_ids"):
        present_task_ids = {patch.producing_task_id for patch in scoped_patches if patch.status in {"pending", "applying", "applied"}}
        missing = [task_id for task_id in producing_task_ids if task_id not in present_task_ids]
        if missing:
            return {
                "status": "blocked",
                "reason": "missing_patch_sets",
                "missing_producing_task_ids": missing,
                "patch_sets": [_patch_set_payload(patch) for patch in scoped_patches],
                "ordered_patch_sets": [],
                "already_applied_patch_set_ids": [patch.id for patch in scoped_patches if patch.status == "applied"],
                "arbiter_report": {"patchSets": [], "recommendedApplyOrder": []},
                "drift_approval_patch_set_ids": [],
            }
    pending = [patch for patch in scoped_patches if patch.status in {"pending", "applying"}]
    artifacts = [{"type": "PATCH_SET", "payload": {"schemaVersion": 1, "artifactType": "PATCH_SET", "patchSet": _patch_set_payload(patch)}} for patch in pending]
    report = build_integration_arbiter_report(
        artifacts,
        work_item_id=payload["work_item_id"],
        plan_id=payload["plan_id"],
    )
    order = report.get("recommendedApplyOrder") or [patch.id for patch in pending]
    by_id = {patch.id: patch for patch in pending}
    ordered = [_patch_set_payload(by_id[patch_id]) for patch_id in order if patch_id in by_id]
    approvals = repository.list_patch_set_drift_approvals(payload["work_item_id"], payload["plan_id"])
    scoped_patch_ids = {patch.id for patch in scoped_patches}
    already_applied = [patch.id for patch in scoped_patches if patch.status == "applied"]
    return {
        "status": "ok",
        "scope": options.get("scope"),
        "producing_task_ids": producing_task_ids,
        "patch_sets": [_patch_set_payload(patch) for patch in scoped_patches],
        "ordered_patch_sets": ordered,
        "already_applied_patch_set_ids": already_applied,
        "arbiter_report": report,
        "drift_approval_patch_set_ids": [approval.patch_set_id for approval in approvals if approval.patch_set_id in scoped_patch_ids],
    }


@activity.defn
async def prepare_integration_target(payload: dict) -> dict:
    options = payload.get("options") or {}
    if options.get("integration_target_mode") == "simulated":
        target = {
            "mode": "simulated_worktree",
            "worktreePath": f".integration/{payload['work_item_id']}/{payload['plan_id']}/{payload['integration_run_id']}",
            "branchName": f"integration/{payload['work_item_id']}/{payload['plan_id']}",
            "baseCommit": (payload.get("context") or {}).get("arbiter_report", {}).get("baseCommit"),
            "headCommit": (payload.get("context") or {}).get("arbiter_report", {}).get("baseCommit"),
        }
        TaskRepository().update_integration_run(
            payload["integration_run_id"],
            target_base_commit=target.get("baseCommit"),
            target_head_commit=target.get("headCommit"),
        )
        return target

    repository = TaskRepository()
    project = repository.get_project(payload["project_id"])
    if project is None:
        raise ValueError(f"Project not found: {payload['project_id']}")
    repo_path = Path(project.repo_path).expanduser().resolve()
    if not repo_path.exists():
        raise ValueError(f"Project repo path does not exist: {project.repo_path}")
    timeout = _git_timeout_seconds(payload)
    state = repository.get_project_state(
        project.id,
        _integration_state_key(payload["work_item_id"], payload["plan_id"]),
    )
    state_value = state.value if state and isinstance(state.value, dict) else {}
    default_branch = project.default_branch or "main"
    base_ref = str(state_value.get("headRef") or f"origin/{default_branch}")
    base_commit = str(state_value.get("headCommit") or "")
    if not base_commit:
        resolved = _run_git(["rev-parse", base_ref], cwd=repo_path, timeout_seconds=timeout)
        if not resolved.get("passed") and base_ref.startswith("origin/"):
            base_ref = default_branch
            resolved = _run_git(["rev-parse", base_ref], cwd=repo_path, timeout_seconds=timeout)
        if not resolved.get("passed"):
            raise RuntimeError(f"Unable to resolve integration base ref {base_ref}: {resolved.get('stderr') or resolved.get('stdout')}")
        base_commit = _git_stdout(resolved)
    head_ref = str(state_value.get("headRef") or f"task-manager/integration/{payload['work_item_id']}/{payload['plan_id']}")
    safe_work_item_id = _safe_integration_segment(payload["work_item_id"])[:12]
    safe_plan_id = _safe_integration_segment(payload["plan_id"])[:12]
    run_suffix = str(payload["integration_run_id"]).split("-")[-1]
    safe_run_id = _safe_integration_segment(run_suffix)[:12]
    worktree_path = (repo_path / ".task-manager" / "integration" / safe_work_item_id / safe_plan_id / safe_run_id).resolve()
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    if worktree_path.exists():
        removed = _run_git(["worktree", "remove", "--force", str(worktree_path)], cwd=repo_path, timeout_seconds=timeout)
        if not removed.get("passed"):
            shutil.rmtree(worktree_path)
    _run_git(["worktree", "prune"], cwd=repo_path, timeout_seconds=timeout)
    update_ref = _run_git(["update-ref", f"refs/heads/{head_ref}", base_commit], cwd=repo_path, timeout_seconds=timeout)
    if not update_ref.get("passed"):
        raise RuntimeError(f"Unable to update integration ref {head_ref}: {update_ref.get('stderr') or update_ref.get('stdout')}")
    add_worktree = _run_git(["worktree", "add", "--detach", str(worktree_path), base_commit], cwd=repo_path, timeout_seconds=timeout)
    if not add_worktree.get("passed"):
        raise RuntimeError(f"Unable to create integration worktree: {add_worktree.get('stderr') or add_worktree.get('stdout')}")
    target = {
        "mode": "git_worktree",
        "repoPath": str(repo_path),
        "worktreePath": str(worktree_path),
        "baseRef": base_ref,
        "baseCommit": base_commit,
        "headRef": head_ref,
        "headCommit": base_commit,
        "integrationRunId": payload["integration_run_id"],
    }
    repository.update_integration_run(
        payload["integration_run_id"],
        target_base_commit=target.get("baseCommit"),
        target_head_commit=target.get("headCommit"),
    )
    return target


@activity.defn
async def precheck_patch_for_integration(payload: dict) -> dict:
    patch = payload["patch_set"]
    approved = set((payload.get("context") or {}).get("drift_approval_patch_set_ids") or [])
    if patch.get("declaredSpecDrift") and patch.get("id") not in approved:
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_SPEC_DRIFT, "error": {"reason": "declared drift requires approval"}}
    return {"status": "ok"}


@activity.defn
async def mark_patch_set_applying(payload: dict) -> dict:
    repository = TaskRepository()
    patch = repository.update_patch_set_status(payload["patch_set_id"], PATCH_SET_STATUS_APPLYING)
    repository.update_integration_run(payload["integration_run_id"], current_patch_set_id=payload["patch_set_id"])
    return _patch_set_payload(patch)


@activity.defn
async def apply_patch_set_to_integration_target(payload: dict) -> dict:
    patch = payload["patch_set"]
    target = payload["target"]
    diff_artifact_path = patch.get("diffArtifactPath")
    diff_text = patch.get("diff") if isinstance(patch.get("diff"), str) and patch.get("diff") else None
    if not diff_artifact_path and not diff_text:
        return {
            "status": PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
            "conflictFiles": patch.get("affectedPaths") or [],
            "error": {"reason": "PatchSet has no diff source to apply"},
        }
    if target.get("mode") == "simulated_worktree":
        after = f"{payload['integration_run_id']}-{patch['id']}-commit"
        return {
            "status": PATCH_APPLY_ATTEMPT_STATUS_APPLIED,
            "targetCommitBefore": target.get("headCommit") or patch.get("baseCommit"),
            "targetCommitAfter": after,
            "targetRef": target.get("headRef") or target.get("branchName"),
        }
    if target.get("mode") != "git_worktree" or not str(target.get("worktreePath") or ""):
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "error": {"reason": "integration target is not isolated"}}

    repo_path = Path(str(target.get("repoPath") or "")).expanduser().resolve()
    worktree_path = Path(str(target.get("worktreePath") or "")).expanduser().resolve()
    if not worktree_path.exists():
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "error": {"reason": f"integration worktree does not exist: {worktree_path}"}}
    timeout = _git_timeout_seconds(payload)
    before_result = _run_git(["rev-parse", "HEAD"], cwd=worktree_path, timeout_seconds=timeout)
    if not before_result.get("passed"):
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "error": {"reason": before_result.get("stderr") or before_result.get("stdout")}}
    before = _git_stdout(before_result)
    if diff_text:
        try:
            diff_text = patch_generic.canonicalize_unified_patch(diff_text, repo_root=worktree_path).diff
        except ValueError as exc:
            return {
                "status": PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
                "targetCommitBefore": before,
                "conflictFiles": patch.get("affectedPaths") or [],
                "error": {"reason": str(exc), "type": "malformed_diff"},
            }
    if diff_artifact_path:
        diff_path = _resolve_existing_diff_path(str(diff_artifact_path), repo_path=repo_path, worktree_path=worktree_path)
        try:
            patch_generic.canonicalize_unified_patch(diff_path.read_text(encoding="utf-8"), repo_root=worktree_path)
        except ValueError as exc:
            return {
                "status": PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
                "targetCommitBefore": before,
                "conflictFiles": patch.get("affectedPaths") or [],
                "error": {"reason": str(exc), "type": "malformed_diff"},
            }
        check = _run_git(["apply", "-p1", "--check", str(diff_path)], cwd=worktree_path, timeout_seconds=timeout)
        if not check.get("passed"):
            return {
                "status": PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
                "targetCommitBefore": before,
                "conflictFiles": patch.get("affectedPaths") or [],
                "error": {"reason": check.get("stderr") or check.get("stdout") or "git apply --check failed"},
            }
        apply = _run_git(["apply", "-p1", str(diff_path)], cwd=worktree_path, timeout_seconds=timeout)
    else:
        check = _run_git(["apply", "-p1", "--check"], cwd=worktree_path, timeout_seconds=timeout, input_text=diff_text)
        if not check.get("passed"):
            return {
                "status": PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
                "targetCommitBefore": before,
                "conflictFiles": patch.get("affectedPaths") or [],
                "error": {"reason": check.get("stderr") or check.get("stdout") or "git apply --check failed"},
            }
        apply = _run_git(["apply", "-p1"], cwd=worktree_path, timeout_seconds=timeout, input_text=diff_text)
    if not apply.get("passed"):
        return {
            "status": PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
            "targetCommitBefore": before,
            "conflictFiles": patch.get("affectedPaths") or [],
            "error": {"reason": apply.get("stderr") or apply.get("stdout") or "git apply failed"},
        }
    add = _run_git(["add", "--all"], cwd=worktree_path, timeout_seconds=timeout)
    if not add.get("passed"):
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "targetCommitBefore": before, "error": {"reason": add.get("stderr") or add.get("stdout")}}
    status = _run_git(["status", "--porcelain"], cwd=worktree_path, timeout_seconds=timeout)
    if not status.get("passed"):
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "targetCommitBefore": before, "error": {"reason": status.get("stderr") or status.get("stdout")}}
    if not _git_stdout(status):
        after = before
    else:
        commit = _run_git(["commit", "-m", f"Apply PatchSet {patch['id']}"], cwd=worktree_path, timeout_seconds=timeout)
        if not commit.get("passed"):
            return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "targetCommitBefore": before, "error": {"reason": commit.get("stderr") or commit.get("stdout")}}
        after_result = _run_git(["rev-parse", "HEAD"], cwd=worktree_path, timeout_seconds=timeout)
        if not after_result.get("passed"):
            return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "targetCommitBefore": before, "error": {"reason": after_result.get("stderr") or after_result.get("stdout")}}
        after = _git_stdout(after_result)
    target_ref = target.get("headRef")
    if isinstance(target_ref, str) and target_ref:
        update_ref = _run_git(["update-ref", f"refs/heads/{target_ref}", after], cwd=repo_path, timeout_seconds=timeout)
        if not update_ref.get("passed"):
            return {"status": PATCH_APPLY_ATTEMPT_STATUS_REJECTED, "targetCommitBefore": before, "targetCommitAfter": after, "error": {"reason": update_ref.get("stderr") or update_ref.get("stdout")}}
    return {
        "status": PATCH_APPLY_ATTEMPT_STATUS_APPLIED,
        "targetCommitBefore": before,
        "targetCommitAfter": after,
        "targetRef": target_ref,
    }


@activity.defn
async def run_patch_targeted_verification(payload: dict) -> dict:
    patch = payload["patch_set"]
    commands = patch.get("verificationCommands") or []
    result = dict((payload.get("options") or {}).get("targeted_test_result") or {})
    if result.get("passed") is False:
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_TEST_FAILED, "testCommands": commands, "testResult": result, "error": {"reason": "targeted verification failed"}}
    return {"status": "ok", "testCommands": commands, "testResult": {"passed": True, "simulated": True}}


@activity.defn
async def detect_patch_contract_drift(payload: dict) -> dict:
    patch = payload["patch_set"]
    if patch.get("declaredSpecDrift"):
        return {"status": PATCH_APPLY_ATTEMPT_STATUS_SPEC_DRIFT, "error": {"reason": "declared drift was not approved"}}
    return {"status": "ok"}


@activity.defn
async def record_patch_apply_attempt_for_integration(payload: dict) -> dict:
    repository = TaskRepository()
    patch = payload["patch_set"]
    result = payload.get("result") or {}
    status = result.get("status") or PATCH_APPLY_ATTEMPT_STATUS_APPLIED
    if status == "ok":
        status = PATCH_APPLY_ATTEMPT_STATUS_APPLIED
    attempt = repository.record_patch_apply_attempt(
        {
            "patchSetId": patch["id"],
            "integrationTaskId": payload["integration_run_id"],
            "targetCommitBefore": result.get("targetCommitBefore") or patch.get("baseCommit") or "unknown",
            "targetCommitAfter": result.get("targetCommitAfter"),
            "status": status,
            "conflictFiles": result.get("conflictFiles") or [],
            "testCommands": result.get("testCommands") or patch.get("verificationCommands") or [],
            "testResult": result.get("testResult") if isinstance(result.get("testResult"), dict) else {},
            "error": result.get("error") if isinstance(result.get("error"), dict) else None,
        }
    )
    return _attempt_payload(attempt)


@activity.defn
async def mark_patch_set_applied(payload: dict) -> dict:
    repository = TaskRepository()
    patch = repository.update_patch_set_status(payload["patch_set_id"], PATCH_SET_STATUS_APPLIED)
    run = repository.get_integration_run(payload["integration_run_id"])
    applied = list(run.applied_patch_set_ids if run else [])
    if payload["patch_set_id"] not in applied:
        applied.append(payload["patch_set_id"])
    repository.update_integration_run(
        payload["integration_run_id"],
        applied_patch_set_ids=applied,
        target_head_commit=(payload.get("target") or {}).get("headCommit"),
    )
    return _patch_set_payload(patch)


@activity.defn
async def create_repair_work_package_for_patch(payload: dict) -> dict:
    repository = TaskRepository()
    patch = payload["patch_set"]
    failure = _repair_failure_context(payload)
    failure_status = failure.get("status")
    repository.update_patch_set_status(patch["id"], PATCH_SET_STATUS_NEEDS_REPAIR)
    repair = repository.create_repair_work_package(
        {
            "workItemId": payload["work_item_id"],
            "planId": payload["plan_id"],
            "sourcePatchSetIds": [patch["id"]],
            "appliedPatchSetIds": payload.get("applied_patch_set_ids") or [],
            "conflictFiles": failure.get("conflict_files") or failure.get("conflictFiles") or [],
            "failedTests": failure.get("failed_tests") or failure.get("failedTests") or [],
            "specFreezeId": patch.get("specFreezeId"),
            "repairGoal": f"Repair PatchSet {patch['id']} after integration failure: {failure_status}",
            "maxRepairAttempts": int((payload.get("options") or {}).get("max_repair_attempts") or 2),
            "error": failure,
        }
    )
    run = repository.get_integration_run(payload["integration_run_id"])
    repair_ids = list(run.repair_package_ids if run else [])
    if repair.id not in repair_ids:
        repair_ids.append(repair.id)
    repository.update_integration_run(
        payload["integration_run_id"],
        status=INTEGRATION_RUN_STATUS_NEEDS_REPAIR,
        blocked_patch_set_ids=[patch["id"]],
        repair_package_ids=repair_ids,
        error={"failure": failure},
        completed_at=current_timestamp(),
    )
    return {"status": INTEGRATION_RUN_STATUS_NEEDS_REPAIR, "repair_package": _repair_package_payload(repair)}


@activity.defn
async def create_repair_work_package_for_integration_failure(payload: dict) -> dict:
    repository = TaskRepository()
    failure = _repair_failure_context(payload)
    failure_status = failure.get("status") or payload.get("failure_status") or "integration_failed"
    applied_patch_set_ids = [str(item) for item in (payload.get("applied_patch_set_ids") or []) if item]
    repair = repository.create_repair_work_package(
        {
            "workItemId": payload["work_item_id"],
            "planId": payload["plan_id"],
            "sourcePatchSetIds": payload.get("source_patch_set_ids") or applied_patch_set_ids,
            "appliedPatchSetIds": applied_patch_set_ids,
            "conflictFiles": failure.get("conflict_files") or failure.get("conflictFiles") or [],
            "failedTests": failure.get("failed_tests") or failure.get("failedTests") or [],
            "repairGoal": payload.get("repair_goal") or f"Repair integrated PatchSets after integration failure: {failure_status}",
            "maxRepairAttempts": int((payload.get("options") or {}).get("max_repair_attempts") or 2),
            "error": failure,
        }
    )
    run = repository.get_integration_run(payload["integration_run_id"])
    repair_ids = list(run.repair_package_ids if run else [])
    if repair.id not in repair_ids:
        repair_ids.append(repair.id)
    repository.update_integration_run(
        payload["integration_run_id"],
        status=INTEGRATION_RUN_STATUS_NEEDS_REPAIR,
        blocked_patch_set_ids=applied_patch_set_ids,
        repair_package_ids=repair_ids,
        error={"failure": failure},
        completed_at=current_timestamp(),
    )
    return {"status": INTEGRATION_RUN_STATUS_NEEDS_REPAIR, "repair_package": _repair_package_payload(repair)}


@activity.defn
async def materialize_repair_work_package_task(payload: dict) -> dict:
    repository = TaskRepository()
    repair = repository.materialize_repair_work_package_task(
        str(payload["repair_package_id"]),
        target=payload.get("target") if isinstance(payload.get("target"), dict) else None,
        failure=payload.get("failure") if isinstance(payload.get("failure"), dict) else None,
        source=str(payload.get("source") or "integration_arbiter"),
        actor=payload.get("actor") if isinstance(payload.get("actor"), str) else None,
        workflow_id=payload.get("repair_workflow_id") if isinstance(payload.get("repair_workflow_id"), str) else None,
        workflow_version=payload.get("repair_workflow_version"),
    )
    task_id = repair.created_task_id
    return {
        "status": repair.status,
        "repair_package": _repair_package_payload(repair),
        "task_id": task_id,
        "workflow_id": f"task-{task_id}" if task_id else None,
    }


@activity.defn
async def mark_repair_work_package_running(payload: dict) -> dict:
    repository = TaskRepository()
    repair = repository.mark_repair_work_package_running(str(payload["repair_package_id"]))
    return {"status": repair.status, "repair_package": _repair_package_payload(repair)}


@activity.defn
async def resolve_repair_work_package_from_task(payload: dict) -> dict:
    repository = TaskRepository()
    package_id = str(payload["repair_package_id"])
    repair = repository.get_repair_work_package(package_id)
    if repair is None:
        raise ValueError(f"Repair WorkPackage not found: {package_id}")
    task_id = str(payload.get("task_id") or repair.created_task_id or "")
    child_result = payload.get("child_result") if isinstance(payload.get("child_result"), dict) else {}
    child_status = child_result.get("normalized_status") or child_result.get("status")
    if child_status in {"failed", "blocked"}:
        error = {"reason": "repair task did not succeed", "child_result": child_result}
        if repair.attempt_count >= repair.max_repair_attempts:
            exhausted = repository.mark_repair_work_package_exhausted(package_id, error)
            return {"status": REPAIR_PACKAGE_STATUS_EXHAUSTED, "repair_package": _repair_package_payload(exhausted), "error": error}
        return {"status": "needs_repair", "repair_package": _repair_package_payload(repair), "error": error}
    produced = repository.find_patch_set_produced_by_task(
        repair.work_item_id,
        repair.plan_id,
        task_id,
        source_patch_set_ids=repair.source_patch_set_ids,
    )
    if produced is None:
        error = {"reason": "repair task did not produce a PatchSet", "task_id": task_id}
        if repair.attempt_count >= repair.max_repair_attempts:
            exhausted = repository.mark_repair_work_package_exhausted(package_id, error)
            return {"status": REPAIR_PACKAGE_STATUS_EXHAUSTED, "repair_package": _repair_package_payload(exhausted), "error": error}
        return {"status": "needs_repair", "repair_package": _repair_package_payload(repair), "error": error}
    for source_patch_set_id in repair.source_patch_set_ids:
        source = repository.get_patch_set(source_patch_set_id)
        if source is None or source.superseded_by_patch_set_id == produced.id:
            continue
        try:
            repository.supersede_patch_set(source_patch_set_id, produced.id)
        except Exception:
            pass
    resolved = repository.mark_repair_work_package_resolved(package_id, produced.id)
    return {
        "status": REPAIR_PACKAGE_STATUS_RESOLVED,
        "repair_package": _repair_package_payload(resolved),
        "patch_set": _patch_set_payload(produced),
    }


@activity.defn
async def exhaust_repair_work_package(payload: dict) -> dict:
    repository = TaskRepository()
    repair = repository.mark_repair_work_package_exhausted(
        str(payload["repair_package_id"]),
        payload.get("error") if isinstance(payload.get("error"), dict) else {"reason": str(payload.get("error") or "repair exhausted")},
    )
    return {"status": repair.status, "repair_package": _repair_package_payload(repair)}


@activity.defn
async def run_full_integration_verification(payload: dict) -> dict:
    options = payload.get("options") or {}
    target = payload.get("target") or {}
    commands = options.get("full_verification_commands") or ["pytest"]
    result = dict(options.get("full_verification_result") or {"passed": True, "simulated": True})
    passed = bool(result.get("passed", True))
    final_commit = target.get("headCommit")
    if target.get("mode") == "git_worktree" and target.get("worktreePath"):
        worktree_path = Path(str(target.get("worktreePath"))).expanduser().resolve()
        if worktree_path.exists():
            head = _run_git(["rev-parse", "HEAD"], cwd=worktree_path, timeout_seconds=_git_timeout_seconds(payload))
            if head.get("passed"):
                final_commit = _git_stdout(head)
    if not final_commit:
        final_commit = f"{payload['integration_run_id']}-final"
    return {
        "status": FULL_VERIFICATION_STATUS_PASSED if passed else FULL_VERIFICATION_STATUS_FAILED,
        "commands": commands,
        "result": result,
        "finalCommit": final_commit,
        "deliveryAllowed": passed,
    }


@activity.defn
async def record_integration_full_verification(payload: dict) -> dict:
    repository = TaskRepository()
    verification = payload.get("verification") or {}
    record = repository.record_integration_full_verification(
        {
            "integrationRunId": payload["integration_run_id"],
            "workItemId": payload["work_item_id"],
            "planId": payload["plan_id"],
            "integrationTaskId": payload["integration_run_id"],
            "status": verification.get("status"),
            "commands": verification.get("commands") or [],
            "result": verification.get("result") if isinstance(verification.get("result"), dict) else {},
            "finalCommit": verification.get("finalCommit"),
            "deliveryAllowed": bool(verification.get("deliveryAllowed")),
            "error": verification.get("error") if isinstance(verification.get("error"), dict) else None,
        }
    )
    return _integration_verification_payload(record)


@activity.defn
async def deliver_integration_result_to_project_worktree(payload: dict) -> dict:
    verification = payload.get("verification") or {}
    target = payload.get("target") or {}
    verification_status = verification.get("status")
    delivery_allowed = bool(verification.get("delivery_allowed") or verification.get("deliveryAllowed"))
    final_commit = target.get("headCommit") or verification.get("final_commit") or verification.get("finalCommit")
    if verification_status != FULL_VERIFICATION_STATUS_PASSED or not delivery_allowed:
        return {
            "status": "rejected",
            "reason": "delivery_not_allowed",
            "verificationStatus": verification_status,
            "deliveryAllowed": delivery_allowed,
        }
    if target.get("mode") == "simulated_worktree":
        return {
            "status": "delivered",
            "mode": "simulated_worktree",
            "targetCommitBefore": target.get("baseCommit"),
            "targetCommitAfter": final_commit,
            "finalCommit": final_commit,
        }
    if target.get("mode") != "git_worktree":
        return {"status": "rejected", "reason": "integration_target_is_not_git_worktree", "targetMode": target.get("mode")}
    if not final_commit:
        return {"status": "rejected", "reason": "missing_final_commit"}

    repository = TaskRepository()
    project = repository.get_project(payload["project_id"])
    if project is None:
        return {"status": "rejected", "reason": f"project_not_found:{payload['project_id']}"}
    repo_path = Path(project.repo_path).expanduser().resolve()
    worktree_path = Path(str(target.get("worktreePath") or "")).expanduser().resolve()
    if not repo_path.exists():
        return {"status": "rejected", "reason": f"project_repo_path_missing:{repo_path}"}
    if not worktree_path.exists():
        return {"status": "rejected", "reason": f"integration_worktree_missing:{worktree_path}"}

    timeout = _git_timeout_seconds(payload)
    _ensure_internal_task_manager_excluded(repo_path, timeout_seconds=timeout)
    verify_commit = _run_git(["rev-parse", "--verify", f"{final_commit}^{{commit}}"], cwd=repo_path, timeout_seconds=timeout)
    if not verify_commit.get("passed"):
        return {"status": "rejected", "reason": verify_commit.get("stderr") or verify_commit.get("stdout") or "final commit is not valid"}
    final_commit = _git_stdout(verify_commit)
    worktree_head = _run_git(["rev-parse", "HEAD"], cwd=worktree_path, timeout_seconds=timeout)
    if not worktree_head.get("passed"):
        return {"status": "rejected", "reason": worktree_head.get("stderr") or worktree_head.get("stdout") or "unable to read integration worktree HEAD"}
    if _git_stdout(worktree_head) != final_commit:
        return {
            "status": "rejected",
            "reason": "integration_worktree_head_mismatch",
            "worktreeHead": _git_stdout(worktree_head),
            "finalCommit": final_commit,
        }

    status_result = _run_git(["status", "--porcelain", "--untracked-files=all"], cwd=repo_path, timeout_seconds=timeout)
    if not status_result.get("passed"):
        return {"status": "rejected", "reason": status_result.get("stderr") or status_result.get("stdout") or "unable to inspect target repository status"}
    dirty_lines = _visible_git_status_lines(_git_stdout(status_result))
    if dirty_lines:
        return {
            "status": "blocked",
            "reason": "target_repository_dirty",
            "targetPath": str(repo_path),
            "dirtyStatus": "\n".join(dirty_lines),
        }

    before_result = _run_git(["rev-parse", "HEAD"], cwd=repo_path, timeout_seconds=timeout)
    if not before_result.get("passed"):
        return {"status": "rejected", "reason": before_result.get("stderr") or before_result.get("stdout") or "unable to read target repository HEAD"}
    before = _git_stdout(before_result)
    if before == final_commit:
        return {
            "status": "delivered",
            "mode": "git_ff_only_merge",
            "noop": True,
            "targetPath": str(repo_path),
            "targetCommitBefore": before,
            "targetCommitAfter": before,
            "finalCommit": final_commit,
        }

    ancestor = _run_git(["merge-base", "--is-ancestor", before, final_commit], cwd=repo_path, timeout_seconds=timeout)
    if not ancestor.get("passed"):
        return {
            "status": "blocked",
            "reason": "target_not_fast_forward",
            "targetPath": str(repo_path),
            "targetCommitBefore": before,
            "finalCommit": final_commit,
        }
    merge = _run_git(["merge", "--ff-only", final_commit], cwd=repo_path, timeout_seconds=timeout)
    if not merge.get("passed"):
        return {
            "status": "blocked",
            "reason": "target_fast_forward_failed",
            "targetPath": str(repo_path),
            "targetCommitBefore": before,
            "finalCommit": final_commit,
            "error": {"reason": merge.get("stderr") or merge.get("stdout") or "git merge --ff-only failed"},
        }
    after_result = _run_git(["rev-parse", "HEAD"], cwd=repo_path, timeout_seconds=timeout)
    if not after_result.get("passed"):
        return {"status": "rejected", "reason": after_result.get("stderr") or after_result.get("stdout") or "unable to read delivered target HEAD"}
    after = _git_stdout(after_result)
    post_status = _run_git(["status", "--porcelain", "--untracked-files=all"], cwd=repo_path, timeout_seconds=timeout)
    if not post_status.get("passed"):
        return {"status": "rejected", "reason": post_status.get("stderr") or post_status.get("stdout") or "unable to inspect delivered target status"}
    dirty_after = _visible_git_status_lines(_git_stdout(post_status))
    if dirty_after:
        return {
            "status": "blocked",
            "reason": "target_repository_dirty_after_delivery",
            "targetPath": str(repo_path),
            "targetCommitBefore": before,
            "targetCommitAfter": after,
            "finalCommit": final_commit,
            "dirtyStatus": "\n".join(dirty_after),
        }
    return {
        "status": "delivered",
        "mode": "git_ff_only_merge",
        "targetPath": str(repo_path),
        "targetCommitBefore": before,
        "targetCommitAfter": after,
        "finalCommit": final_commit,
    }


@activity.defn
async def complete_integration_arbiter_run(payload: dict) -> dict:
    repository = TaskRepository()
    verification = payload.get("verification") or {}
    options = payload.get("options") or {}
    target = payload.get("target") or {}
    delivery = payload.get("delivery") if isinstance(payload.get("delivery"), dict) else None
    final_head = target.get("headCommit") or verification.get("final_commit") or verification.get("finalCommit")
    if repository.has_unresolved_patch_sets(payload["work_item_id"], payload["plan_id"]) or repository.has_active_repair_work_packages(payload["work_item_id"], payload["plan_id"]):
        run = repository.update_integration_run(
            payload["integration_run_id"],
            status=INTEGRATION_RUN_STATUS_NEEDS_REPAIR,
            delivery_allowed=False,
            error={"reason": "integration has unresolved patch sets or active repair packages"},
            completed_at=current_timestamp(),
            full_verification_id=verification.get("id"),
            target_head_commit=final_head,
        )
        repository.recalculate_work_item_status(payload["work_item_id"], payload["plan_id"])
        return _integration_run_payload(run)
    run = repository.update_integration_run(
        payload["integration_run_id"],
        status=INTEGRATION_RUN_STATUS_PASSED,
        delivery_allowed=True,
        completed_at=current_timestamp(),
        full_verification_id=verification.get("id"),
        target_head_commit=final_head,
    )
    if options.get("mark_work_item_completed") is not False:
        if repository.has_unresolved_patch_sets(payload["work_item_id"], payload["plan_id"]):
            repository.recalculate_work_item_status(payload["work_item_id"], payload["plan_id"])
        else:
            repository.update_work_item_status(payload["work_item_id"], "completed")
    if options.get("persist_integration_state"):
        state_value = {
            "headRef": target.get("headRef") or target.get("branchName"),
            "headCommit": final_head,
            "baseRef": target.get("baseRef"),
            "baseCommit": target.get("baseCommit"),
            "lastIntegrationRunId": payload["integration_run_id"],
            "appliedPatchSetIds": payload.get("applied_patch_set_ids") or run.applied_patch_set_ids,
            "batchIndex": options.get("batch_index"),
            "parentWorkflowId": options.get("parent_workflow_id"),
        }
        if delivery is not None:
            state_value["delivery"] = {
                "status": delivery.get("status"),
                "mode": delivery.get("mode"),
                "targetPath": delivery.get("targetPath"),
                "targetCommitBefore": delivery.get("targetCommitBefore"),
                "targetCommitAfter": delivery.get("targetCommitAfter"),
                "finalCommit": delivery.get("finalCommit"),
            }
        repository.upsert_project_state(
            project_id=payload["project_id"],
            key=_integration_state_key(payload["work_item_id"], payload["plan_id"]),
            value=state_value,
        )
    return _integration_run_payload(run)


@activity.defn
async def fail_integration_arbiter_run(payload: dict) -> dict:
    repository = TaskRepository()
    run = repository.update_integration_run(
        payload["integration_run_id"],
        status=INTEGRATION_RUN_STATUS_FAILED,
        error=payload.get("error") if isinstance(payload.get("error"), dict) else {"reason": str(payload.get("error"))},
        completed_at=current_timestamp(),
    )
    return _integration_run_payload(run)


@activity.defn
async def cancel_integration_arbiter_run(payload: dict) -> dict:
    repository = TaskRepository()
    run = repository.update_integration_run(
        payload["integration_run_id"],
        status=INTEGRATION_RUN_STATUS_CANCELLED,
        error=payload.get("error") if isinstance(payload.get("error"), dict) else {"reason": "cancelled"},
        completed_at=current_timestamp(),
    )
    return _integration_run_payload(run)


@activity.defn
async def start_pipeline_step(
    task_id: str,
    step_order: int,
    previous_results: list[dict] | None = None,
    workflow_attempt: dict | None = None,
) -> dict:
    started_at = time.monotonic()
    previous_result_count = len(previous_results or [])
    log_event(
        logger,
        "activity.start_pipeline_step.started",
        task_id=task_id,
        pipeline_step_order=step_order,
        previous_result_count=previous_result_count,
    )
    try:
        repository = TaskRepository()
        task = repository.get_task(task_id)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")
        workflow_attempt = workflow_attempt or {}
        temporal_workflow_id = workflow_attempt.get("workflow_id")
        temporal_run_id = workflow_attempt.get("run_id")
        workflow_run = repository.create_workflow_run_for_task_step(
            task_id=task_id,
            step_order=step_order,
            temporal_workflow_id=temporal_workflow_id if isinstance(temporal_workflow_id, str) else None,
            temporal_run_id=temporal_run_id if isinstance(temporal_run_id, str) else None,
            input={
                "title": task.title,
                "description": task.description,
                "project_id": task.project_id,
                "pipeline_step_order": step_order,
                "previous_results": previous_results or [],
                "workflow_attempt": workflow_attempt,
            },
            status=WORKFLOW_RUN_RUNNING,
        )
        if workflow_run.status != WORKFLOW_RUN_RUNNING:
            workflow_run = repository.mark_workflow_run_running(workflow_run.id) or workflow_run
        repository.append_event(
            task_id,
            "PIPELINE_STEP_STARTED",
            f"Pipeline step started: {workflow_run.pipeline_step_name or step_order}",
            {
                "workflow_run_id": workflow_run.id,
                "pipeline_step_order": workflow_run.pipeline_step_order,
                "pipeline_step_key": workflow_run.pipeline_step_key,
                "pipeline_step_name": workflow_run.pipeline_step_name,
                "workflow_id": workflow_run.workflow_id,
                "workflow_version": workflow_run.workflow_version,
            },
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.start_pipeline_step.failed",
            task_id=task_id,
            pipeline_step_order=step_order,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.start_pipeline_step.completed",
        task_id=task_id,
        duration_ms=_duration_ms(started_at),
        **_workflow_run_fields(workflow_run),
    )
    return {"workflow_run_id": workflow_run.id, "step_order": step_order}


def _latest_human_gate_artifact(repository: TaskRepository, workflow_run_id: str):
    artifacts = repository.list_artifacts_for_workflow_runs([workflow_run_id])
    human_gate_artifacts = [artifact for artifact in artifacts if artifact.type == "HUMAN_GATE_REQUEST"]
    return human_gate_artifacts[-1] if human_gate_artifacts else None


def _human_gate_decision_payload(approval_request) -> dict | None:
    metadata = approval_request.metadata or {}
    if approval_request.status == APPROVAL_STATUS_PENDING:
        return None
    return {
        "type": "human_gate_decision",
        "approval_request_id": approval_request.id,
        "task_id": approval_request.task_id,
        "workflow_run_id": approval_request.workflow_run_id,
        "action": approval_request.status,
        "reason": approval_request.decision_reason,
        "decided_by": approval_request.approved_by,
        "auto_decided": metadata.get("auto_decided") is True,
    }


def _apply_human_gate_policy_to_approval(
    repository: TaskRepository,
    approval_request,
    *,
    gate_type: str,
    risk_level: str,
):
    policy_config = resolve_human_gate_policy_config(repository.settings)
    mode = resolve_task_workflow_human_gate_mode(
        policy_config,
        gate_type=gate_type,
        risk_level=risk_level,
    )
    if mode != "always_skip":
        return approval_request
    return repository.auto_approve_human_gate_approval_request(
        approval_request.id,
        approved_by=policy_config.task_workflow.auto_decided_by,
        reason=policy_config.task_workflow.auto_decision_reason,
        metadata={
            "auto_decided": True,
            "policy_mode": mode,
            "policy_source": "human_gate_policy.yaml",
        },
    ) or approval_request


def _create_or_get_human_gate_approval(repository: TaskRepository, task, workflow_run, artifact):
    payload = artifact.payload or {}
    gate_type = str(payload.get("gate_type") or "human_gate")
    risk_level = str(payload.get("risk_level") or "medium")
    existing = repository.find_human_gate_approval(
        task_id=task.id,
        workflow_run_id=workflow_run.id,
        artifact_id=artifact.id,
        gate_type=gate_type,
    )
    if existing is not None:
        return _apply_human_gate_policy_to_approval(
            repository,
            existing,
            gate_type=gate_type,
            risk_level=risk_level,
        )
    metadata = {
        "kind": "HUMAN_GATE",
        "gate_type": gate_type,
        "task_id": task.id,
        "workflow_run_id": workflow_run.id,
        "node_id": payload.get("node_id"),
        "artifact_id": artifact.id,
        "resume_target": "task_workflow",
        "risk_level": risk_level,
        "allowed_actions": payload.get("allowed_actions", ["approve", "request_changes", "reject"]),
        "on_approve": payload.get("on_approve", "continue"),
        "on_request_changes": payload.get("on_request_changes", "needs_human"),
        "on_reject": payload.get("on_reject", "needs_human"),
        "display_artifacts": payload.get("display_artifacts", []),
    }
    approval_request = repository.create_approval_request(
        project_id=task.project_id,
        risk_level=risk_level,
        risk_reason=str(payload.get("prompt") or payload.get("title") or "Human gate approval required."),
        task_id=task.id,
        workflow_id=task.workflow_id,
        workflow_run_id=workflow_run.id,
        requested_by="task_workflow",
        metadata=metadata,
    )
    return _apply_human_gate_policy_to_approval(
        repository,
        approval_request,
        gate_type=gate_type,
        risk_level=risk_level,
    )


@activity.defn
async def complete_pipeline_step(result: dict) -> dict:
    started_at = time.monotonic()
    task_id = result["task_id"]
    workflow_run_id = result["workflow_run_id"]
    status = result.get("status", TASK_STATUS_SUCCEEDED)
    log_event(
        logger,
        "activity.complete_pipeline_step.started",
        task_id=task_id,
        workflow_run_id=workflow_run_id,
        status=status,
        artifact_count=result.get("artifact_count", 0),
    )
    try:
        repository = TaskRepository()
        workflow_run = repository.get_workflow_run(workflow_run_id)
        if workflow_run is None:
            raise ValueError(f"Workflow run not found: {workflow_run_id}")
        if workflow_run.task_id != task_id:
            raise ValueError(f"Workflow run {workflow_run_id} does not belong to task {task_id}")
        task = _require_task(repository, task_id)
        if status == TASK_STATUS_WAITING_FOR_APPROVAL:
            artifact = _latest_human_gate_artifact(repository, workflow_run_id)
            if artifact is None:
                raise RuntimeError(f"Human gate artifact not found for workflow run: {workflow_run_id}")
            approval_request = _create_or_get_human_gate_approval(repository, task, workflow_run, artifact)
            human_gate = {
                "approval_request_id": approval_request.id,
                "gate_type": (approval_request.metadata or {}).get("gate_type"),
                "workflow_run_id": workflow_run_id,
                "artifact_id": artifact.id,
                "node_id": (artifact.payload or {}).get("node_id"),
            }
            decision = _human_gate_decision_payload(approval_request)
            if decision is not None:
                human_gate["auto_decision"] = decision
                auto_decided = decision.get("auto_decided") is True
                event_type = (
                    "PIPELINE_STEP_HUMAN_GATE_AUTO_APPROVED"
                    if auto_decided
                    else "PIPELINE_STEP_HUMAN_GATE_ALREADY_DECIDED"
                )
                message = (
                    "Pipeline step human gate auto-approved"
                    if auto_decided
                    else "Pipeline step human gate already decided"
                )
                repository.append_event(
                    task_id,
                    event_type,
                    f"{message}: {workflow_run.pipeline_step_name or workflow_run.pipeline_step_order}",
                    {
                        "workflow_run_id": workflow_run_id,
                        "pipeline_step_order": workflow_run.pipeline_step_order,
                        "pipeline_step_key": workflow_run.pipeline_step_key,
                        "pipeline_step_name": workflow_run.pipeline_step_name,
                        "artifact_id": artifact.id,
                        "approval_request_id": approval_request.id,
                        "gate_type": human_gate["gate_type"],
                        "approval_status": approval_request.status,
                        "auto_decided": auto_decided,
                    },
                    idempotency_key=f"human-gate-decision-available:{workflow_run_id}:{artifact.id}:{approval_request.id}:{approval_request.status}",
                )
            else:
                repository.update_task_status(task_id, TASK_STATUS_WAITING_FOR_APPROVAL)
                repository.mark_workflow_run_waiting_for_approval(
                    workflow_run_id,
                    {"artifact_count": result.get("artifact_count", 0), "approval_request_id": approval_request.id},
                )
                repository.append_event(
                    task_id,
                    "PIPELINE_STEP_WAITING_FOR_HUMAN_GATE",
                    f"Pipeline step waiting for human gate: {workflow_run.pipeline_step_name or workflow_run.pipeline_step_order}",
                    {
                        "workflow_run_id": workflow_run_id,
                        "pipeline_step_order": workflow_run.pipeline_step_order,
                        "pipeline_step_key": workflow_run.pipeline_step_key,
                        "pipeline_step_name": workflow_run.pipeline_step_name,
                        "artifact_id": artifact.id,
                        "approval_request_id": approval_request.id,
                        "gate_type": human_gate["gate_type"],
                    },
                    idempotency_key=f"human-gate-waiting:{workflow_run_id}:{artifact.id}:{approval_request.id}",
                )
            completed_result = {**result, "human_gate": human_gate}
            completion_status = TASK_STATUS_WAITING_FOR_APPROVAL
        elif status == TASK_STATUS_SUCCEEDED:
            repository.complete_workflow_run(
                workflow_run_id,
                {"artifact_count": result.get("artifact_count", 0)},
            )
            repository.append_event(
                task_id,
                "PIPELINE_STEP_SUCCEEDED",
                f"Pipeline step succeeded: {workflow_run.pipeline_step_name or workflow_run.pipeline_step_order}",
                {
                    "workflow_run_id": workflow_run_id,
                    "pipeline_step_order": workflow_run.pipeline_step_order,
                    "pipeline_step_key": workflow_run.pipeline_step_key,
                    "pipeline_step_name": workflow_run.pipeline_step_name,
                    "artifact_count": result.get("artifact_count", 0),
                },
            )
            completed_result = result
            completion_status = TASK_STATUS_SUCCEEDED
        else:
            repository.fail_workflow_run(workflow_run_id, result)
            repository.update_task_status(task_id, TASK_STATUS_FAILED)
            repository.append_event(
                task_id,
                "PIPELINE_STEP_FAILED",
                f"Pipeline step failed: {workflow_run.pipeline_step_name or workflow_run.pipeline_step_order}",
                {
                    **result,
                    "pipeline_step_order": workflow_run.pipeline_step_order,
                    "pipeline_step_key": workflow_run.pipeline_step_key,
                    "pipeline_step_name": workflow_run.pipeline_step_name,
                },
            )
            raise RuntimeError(f"Pipeline step failed: {workflow_run.pipeline_step_name or workflow_run.pipeline_step_order}")
    except Exception as exc:
        log_exception(
            logger,
            "activity.complete_pipeline_step.failed",
            task_id=task_id,
            workflow_run_id=workflow_run_id,
            status=status,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.complete_pipeline_step.completed",
        task_id=task_id,
        status=completion_status,
        artifact_count=result.get("artifact_count", 0),
        duration_ms=_duration_ms(started_at),
        **_workflow_run_fields(workflow_run),
    )
    return completed_result


@activity.defn
async def resolve_human_gate_decision(task_id: str, human_gate: dict, decision: dict) -> dict:
    repository = TaskRepository()
    _require_task(repository, task_id)
    workflow_run_id = human_gate["workflow_run_id"]
    approval_request_id = human_gate["approval_request_id"]
    action = decision.get("action") or decision.get("status")
    result = {
        "task_id": task_id,
        "workflow_run_id": workflow_run_id,
        "approval_request_id": approval_request_id,
        "status": action,
        "decision": decision,
    }
    if action == APPROVAL_STATUS_APPROVED:
        repository.update_task_status(task_id, TASK_STATUS_RUNNING)
        repository.mark_workflow_run_running(workflow_run_id)
        repository.append_event(
            task_id,
            "HUMAN_GATE_APPROVED",
            "Human gate approved; task workflow will continue.",
            result,
            idempotency_key=f"human-gate-approved:{approval_request_id}",
        )
        continuation = await _enqueue_materialized_plan_continuations_for_task(
            repository,
            task_id,
            trigger="human_gate_approved",
        )
        return {**result, "continue": True, "continuation": continuation}

    repository.update_task_status(task_id, TASK_STATUS_NEEDS_HUMAN)
    repository.mark_workflow_run_needs_human(workflow_run_id, {"human_gate": result})
    repository.fail_backlog_item_for_task(
        task_id,
        reason=decision.get("reason") or "Human gate requires human follow-up.",
        error={"human_gate": result},
        workflow_run_id=workflow_run_id,
        status=TASK_STATUS_NEEDS_HUMAN,
    )
    repository.append_event(
        task_id,
        "HUMAN_GATE_NEEDS_HUMAN",
        "Human gate stopped the task workflow for human follow-up.",
        result,
        idempotency_key=f"human-gate-needs-human:{approval_request_id}",
    )
    continuation = await _enqueue_materialized_plan_continuations_for_task(
        repository,
        task_id,
        trigger="human_gate_needs_human",
    )
    return {**result, "continue": False, "status": TASK_STATUS_NEEDS_HUMAN, "continuation": continuation}


async def _enqueue_materialized_plan_continuations_for_task(
    repository: TaskRepository,
    task_id: str,
    *,
    trigger: str = "auto_continuation",
) -> dict[str, Any]:
    try:
        links = repository.list_materialized_task_links_for_task(task_id)
    except Exception as exc:  # noqa: BLE001 - continuation must not undo the triggering state change.
        return {"plan_count": 0, "triggered_plan_count": 0, "enqueued_task_ids": [], "errors": [str(exc)]}
    if not links:
        return {"plan_count": 0, "triggered_plan_count": 0, "enqueued_task_ids": [], "errors": []}

    try:
        settings = get_settings()
        runtime_limits = resolve_runtime_limits(settings)
        if not allows_materialized_work_item_auto_execution(runtime_limits):
            return {
                "plan_count": len({(link.work_item_id, link.plan_id) for link in links}),
                "triggered_plan_count": 0,
                "enqueued_task_ids": [],
                "errors": [],
                "skipped": "task_auto_execution_disabled",
            }

        payload = await continue_execution_runs_for_task(
            task_id=task_id,
            repository=repository,
            settings=settings,
            temporal_client=None,
            trigger=trigger,
        )
    except Exception as exc:  # noqa: BLE001 - continuation must not undo the triggering state change.
        payload = {
            "plan_count": len({(link.work_item_id, link.plan_id) for link in links}),
            "triggered_plan_count": 0,
            "enqueued_task_ids": [],
            "errors": [str(exc)],
        }
    if payload.get("enqueued_task_ids") or payload.get("errors"):
        try:
            repository.append_event(
                task_id,
                "MATERIALIZED_PLAN_CONTINUATION_ENQUEUED",
                "Materialized plan execution run continuation evaluated",
                payload,
                idempotency_key=f"materialized-continuation:{task_id}:{','.join(payload.get('enqueued_task_ids') or []) or 'none'}",
            )
        except Exception as exc:  # noqa: BLE001 - event logging must not undo the triggering state change.
            payload.setdefault("errors", []).append(str(exc))
    return payload


@activity.defn
async def finalize_pipeline_task(task_id: str, results: list[dict]) -> dict:
    started_at = time.monotonic()
    log_event(
        logger,
        "activity.finalize_pipeline_task.started",
        task_id=task_id,
        result_count=len(results),
    )
    try:
        repository = TaskRepository()
        _require_task(repository, task_id)
        artifact_count = sum(int(result.get("artifact_count", 0)) for result in results)
        workflow_run_ids = [result.get("workflow_run_id") for result in results if result.get("workflow_run_id")]
        latest_delivery_report = repository.get_latest_artifact_for_task(task_id, "DELIVERY_REPORT")
        event_payload = {"artifact_count": artifact_count, "workflow_run_ids": workflow_run_ids}
        if latest_delivery_report is not None:
            event_payload["delivery_report_artifact_id"] = latest_delivery_report.id
        repository.update_task_status(task_id, TASK_STATUS_SUCCEEDED)
        repository.complete_backlog_item_for_task(
            task_id,
            result_summary=f"Pipeline task completed successfully with {artifact_count} artifact(s).",
        )
        repository.append_event(
            task_id,
            "TASK_SUCCEEDED",
            "Pipeline task completed successfully",
            event_payload,
        )
        continuation = await _enqueue_materialized_plan_continuations_for_task(
            repository,
            task_id,
            trigger="pipeline_task_succeeded",
        )
        finalized = {
            "task_id": task_id,
            "status": TASK_STATUS_SUCCEEDED,
            "artifact_count": artifact_count,
            "workflow_run_ids": workflow_run_ids,
            "continuation": continuation,
            **(
                {"delivery_report_artifact_id": latest_delivery_report.id}
                if latest_delivery_report is not None
                else {}
            ),
        }
    except Exception as exc:
        log_exception(
            logger,
            "activity.finalize_pipeline_task.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.finalize_pipeline_task.completed",
        task_id=task_id,
        artifact_count=artifact_count,
        workflow_run_count=len(workflow_run_ids),
        delivery_report_artifact_id=finalized.get("delivery_report_artifact_id"),
        duration_ms=_duration_ms(started_at),
    )
    return finalized


@activity.defn
async def finalize_task(result: dict) -> dict:
    started_at = time.monotonic()
    task_id = result["task_id"]
    status = result.get("status", TASK_STATUS_SUCCEEDED)
    workflow_run_id = result.get("workflow_run_id")
    log_event(
        logger,
        "activity.finalize_task.started",
        task_id=task_id,
        workflow_run_id=workflow_run_id,
        status=status,
        artifact_count=result.get("artifact_count", 0),
    )
    try:
        repository = TaskRepository()
        task = _require_task(repository, task_id)
        workflow_run = (
            repository.get_workflow_run(workflow_run_id)
            if workflow_run_id
            else repository.get_latest_workflow_run_for_task(task_id)
        )
        if status == TASK_STATUS_WAITING_FOR_APPROVAL:
            if workflow_run is None:
                raise RuntimeError(f"Workflow run not found for task: {task_id}")
            artifact = _latest_human_gate_artifact(repository, workflow_run.id)
            if artifact is None:
                raise RuntimeError(f"Human gate artifact not found for workflow run: {workflow_run.id}")
            approval_request = _create_or_get_human_gate_approval(repository, task, workflow_run, artifact)
            human_gate = {
                "approval_request_id": approval_request.id,
                "gate_type": (approval_request.metadata or {}).get("gate_type"),
                "workflow_run_id": workflow_run.id,
                "artifact_id": artifact.id,
                "node_id": (artifact.payload or {}).get("node_id"),
            }
            decision = _human_gate_decision_payload(approval_request)
            if decision is not None:
                human_gate["auto_decision"] = decision
                auto_decided = decision.get("auto_decided") is True
                event_type = "TASK_HUMAN_GATE_AUTO_APPROVED" if auto_decided else "TASK_HUMAN_GATE_ALREADY_DECIDED"
                message = (
                    "Task workflow human gate auto-approved"
                    if auto_decided
                    else "Task workflow human gate already decided"
                )
                repository.append_event(
                    task_id,
                    event_type,
                    message,
                    {
                        "workflow_run_id": workflow_run.id,
                        "artifact_id": artifact.id,
                        "approval_request_id": approval_request.id,
                        "gate_type": human_gate["gate_type"],
                        "approval_status": approval_request.status,
                        "auto_decided": auto_decided,
                    },
                    idempotency_key=f"human-gate-decision-available:{workflow_run.id}:{artifact.id}:{approval_request.id}:{approval_request.status}",
                )
            else:
                repository.update_task_status(task_id, TASK_STATUS_WAITING_FOR_APPROVAL)
                repository.mark_workflow_run_waiting_for_approval(
                    workflow_run.id,
                    {"artifact_count": result.get("artifact_count", 0), "approval_request_id": approval_request.id},
                )
                repository.append_event(
                    task_id,
                    "TASK_WAITING_FOR_HUMAN_GATE",
                    "Task workflow waiting for human gate",
                    {
                        "workflow_run_id": workflow_run.id,
                        "artifact_id": artifact.id,
                        "approval_request_id": approval_request.id,
                        "gate_type": human_gate["gate_type"],
                    },
                    idempotency_key=f"human-gate-waiting:{workflow_run.id}:{artifact.id}:{approval_request.id}",
                )
            finalized_result = {**result, "human_gate": human_gate}
        elif status == TASK_STATUS_SUCCEEDED:
            repository.update_task_status(task_id, TASK_STATUS_SUCCEEDED)
            if workflow_run and workflow_run.status != WORKFLOW_RUN_SUCCEEDED:
                repository.complete_workflow_run(
                    workflow_run.id,
                    {"artifact_count": result.get("artifact_count", 0)},
                )
            repository.complete_backlog_item_for_task(
                task_id,
                result_summary=f"Task completed successfully with {result.get('artifact_count', 0)} artifact(s).",
                workflow_run_id=workflow_run.id if workflow_run else None,
            )
            repository.append_event(
                task_id,
                "TASK_SUCCEEDED",
                "Task workflow completed successfully",
                {"artifact_count": result.get("artifact_count", 0)},
            )
            continuation = await _enqueue_materialized_plan_continuations_for_task(
                repository,
                task_id,
                trigger="task_succeeded",
            )
            finalized_result = {**result, "continuation": continuation}
        else:
            repository.update_task_status(task_id, TASK_STATUS_FAILED)
            if workflow_run and workflow_run.status != WORKFLOW_RUN_FAILED:
                repository.fail_workflow_run(workflow_run.id, result)
            repository.fail_backlog_item_for_task(
                task_id,
                reason="Task graph returned a failed status",
                error=result,
                workflow_run_id=workflow_run.id if workflow_run else None,
            )
            repository.append_event(
                task_id,
                "TASK_FAILED",
                "Task graph returned a failed status",
                result,
            )
            continuation = await _enqueue_materialized_plan_continuations_for_task(
                repository,
                task_id,
                trigger="task_failed",
            )
            finalized_result = {**result, "continuation": continuation}
    except Exception as exc:
        log_exception(
            logger,
            "activity.finalize_task.failed",
            task_id=task_id,
            workflow_run_id=workflow_run_id,
            status=status,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.finalize_task.completed",
        task_id=task_id,
        workflow_run_id=workflow_run.id if workflow_run else workflow_run_id,
        status=status,
        duration_ms=_duration_ms(started_at),
    )
    return finalized_result


@activity.defn
async def mark_task_blocked_by_resource_lock(task_id: str, conflict_payload: dict) -> dict:
    started_at = time.monotonic()
    log_event(logger, "activity.mark_task_blocked_by_resource_lock.started", task_id=task_id)
    try:
        repository = TaskRepository()
        _require_task(repository, task_id)
        conflict = dict(conflict_payload or {})
        conflict.setdefault("blocked", True)
        conflict.setdefault("status", TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK)
        repository.update_task_status(task_id, TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK)
        workflow_run = repository.get_latest_workflow_run_for_task(task_id)
        if workflow_run and workflow_run.status != WORKFLOW_RUN_BLOCKED_BY_RESOURCE_LOCK:
            repository.mark_workflow_run_blocked_by_resource_lock(workflow_run.id, conflict)
        repository.fail_backlog_item_for_task(
            task_id,
            reason="Blocked by resource lock",
            error=conflict,
            workflow_run_id=workflow_run.id if workflow_run else None,
            status=BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
        )
        repository.append_event(
            task_id,
            "TASK_BLOCKED_BY_RESOURCE_LOCK",
            "Task workflow blocked by resource lock",
            conflict,
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.mark_task_blocked_by_resource_lock.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.mark_task_blocked_by_resource_lock.completed",
        task_id=task_id,
        workflow_run_id=workflow_run.id if workflow_run else None,
        duration_ms=_duration_ms(started_at),
    )
    return {
        "task_id": task_id,
        "status": TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
        "blocked": True,
        "conflict": conflict,
    }


def _task_failure_reason_from_error(error: dict | None) -> str | None:
    if not isinstance(error, dict):
        return None
    reason = error.get("reason")
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    message = error.get("error")
    if isinstance(message, str) and message.strip():
        error_type = error.get("error_type")
        if isinstance(error_type, str) and error_type.strip():
            return f"{error_type.strip()}: {message.strip()}"
        return message.strip()
    return None


def _graph_failure_reason_from_event(event) -> str | None:
    if event.type != "GRAPH_STEP_FAILED":
        return None
    payload = event.payload or {}
    message = payload.get("error") or event.message
    if not isinstance(message, str) or not message.strip():
        return None
    prefix = payload.get("error_type")
    stage = payload.get("stage") or "Graph step"
    reason = f"{prefix}: {message.strip()}" if isinstance(prefix, str) and prefix.strip() else message.strip()
    return f"{stage} failed: {reason}"


def _is_generic_temporal_failure_reason(reason: str) -> bool:
    normalized = " ".join(reason.strip().lower().split())
    return normalized in {
        "activity task failed",
        "task failed: activity task failed",
        "activity task timed out",
        "task failed: activity task timed out",
    } or "starttoclose timeout" in normalized


def _is_temporal_activity_timeout_reason(reason: str) -> bool:
    normalized = " ".join(reason.strip().lower().split())
    return normalized in {
        "activity task timed out",
        "task failed: activity task timed out",
    } or "starttoclose timeout" in normalized


def _fail_running_nodes_for_temporal_timeout(
    repository: TaskRepository,
    task_id: str,
    workflow_run_id: str | None,
    reason: str,
) -> None:
    if workflow_run_id is None or not _is_temporal_activity_timeout_reason(reason):
        return
    timed_out_nodes = repository.fail_running_workflow_node_runs(
        workflow_run_id,
        error={
            "error_type": "TemporalActivityTimeout",
            "reason": "Graph activity timed out before node completed",
            "error": "Graph activity timed out while this workflow node was RUNNING",
            "temporal_status": "TIMED_OUT",
            "source": "mark_task_failed",
        },
    )
    for node_run in timed_out_nodes:
        repository.append_event(
            task_id,
            "GRAPH_STEP_FAILED",
            f"Graph step failed: {node_run.node_id}",
            {
                "schema_version": GRAPH_SCHEMA_VERSION,
                "stage": "Graph step",
                "stage_status": STAGE_STATUS_FAILED,
                "workflow_run_id": workflow_run_id,
                "node_id": node_run.node_id,
                "node_type": node_run.node_type,
                "node_run_id": node_run.id,
                "error_type": "TemporalActivityTimeout",
                "reason": "Graph activity timed out before node completed",
                "error": f"Graph activity timed out while node {node_run.node_id} was RUNNING",
                "temporal_status": "TIMED_OUT",
            },
            idempotency_key=f"graph-timeout-node-failed:{workflow_run_id}:{node_run.node_id}",
        )


def _is_generic_workflow_node_failure_reason(reason: str) -> bool:
    normalized = " ".join(reason.strip().lower().split())
    return normalized == "workflow node returned failed status" or normalized.endswith(
        ": workflow node returned failed status"
    )


def _specific_failure_reason_from_detail(
    detail,
    *,
    workflow_run_id: str | None,
) -> str | None:
    allow_unscoped = len(detail.workflow_runs) <= 1

    for event in reversed(detail.events):
        payload = event.payload or {}
        event_workflow_run_id = payload.get("workflow_run_id")
        if workflow_run_id is not None:
            if event_workflow_run_id != workflow_run_id and not (
                event_workflow_run_id is None and allow_unscoped
            ):
                continue
        reason = _graph_failure_reason_from_event(event)
        if reason and not _is_generic_workflow_node_failure_reason(reason):
            return reason
    for node_run in reversed(detail.workflow_node_runs):
        if workflow_run_id is not None and node_run.workflow_run_id != workflow_run_id:
            continue
        if node_run.status != NODE_RUN_FAILED:
            continue
        reason = _task_failure_reason_from_error(node_run.error)
        if reason:
            return reason
    for workflow_run in reversed(detail.workflow_runs):
        if workflow_run_id is not None and workflow_run.id != workflow_run_id:
            continue
        if workflow_run.status != WORKFLOW_RUN_FAILED:
            continue
        reason = _task_failure_reason_from_error(workflow_run.error)
        if reason and not _is_generic_temporal_failure_reason(reason):
            return reason
    return None


def _effective_task_failure_reason(
    repository: TaskRepository,
    task_id: str,
    reason: str,
    *,
    workflow_run_id: str | None,
) -> str:
    if not _is_generic_temporal_failure_reason(reason):
        return reason
    detail = repository.get_task_detail(task_id)
    if detail is None:
        return reason
    return (
        _specific_failure_reason_from_detail(
            detail,
            workflow_run_id=workflow_run_id,
        )
        or reason
    )


@activity.defn
async def mark_task_cancelled(task_id: str, reason: dict[str, Any] | str | None = None) -> None:
    started_at = time.monotonic()
    log_event(logger, "activity.mark_task_cancelled.started", task_id=task_id)
    try:
        repository = TaskRepository()
        _require_task(repository, task_id)
        if isinstance(reason, dict):
            reason_text = str(reason.get("reason") or "cancelled by workflow")
            source = str(reason.get("source") or "workflow")
            temporal_status = reason.get("temporal_status") if isinstance(reason.get("temporal_status"), str) else None
        elif isinstance(reason, str) and reason:
            reason_text = reason
            source = "workflow"
            temporal_status = None
        else:
            reason_text = "cancelled by workflow"
            source = "workflow"
            temporal_status = None
        updated = repository.cancel_task(
            task_id,
            reason=reason_text,
            temporal_status=temporal_status,
            source=source,
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.mark_task_cancelled.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.mark_task_cancelled.completed",
        task_id=task_id,
        status=updated.status if updated else None,
        duration_ms=_duration_ms(started_at),
    )


@activity.defn
async def mark_task_failed(task_id: str, reason: str) -> None:
    started_at = time.monotonic()
    log_event(logger, "activity.mark_task_failed.started", task_id=task_id)
    try:
        repository = TaskRepository()
        _require_task(repository, task_id)
        workflow_run = repository.get_latest_workflow_run_for_task(task_id)
        workflow_run_id = workflow_run.id if workflow_run else None
        _fail_running_nodes_for_temporal_timeout(repository, task_id, workflow_run_id, reason)
        effective_reason = _effective_task_failure_reason(
            repository,
            task_id,
            reason,
            workflow_run_id=workflow_run_id,
        )
        repository.update_task_status(task_id, TASK_STATUS_FAILED)
        if workflow_run and workflow_run.status != WORKFLOW_RUN_FAILED:
            repository.fail_workflow_run(workflow_run.id, {"reason": effective_reason})
        repository.fail_backlog_item_for_task(
            task_id,
            reason=effective_reason,
            error={"reason": effective_reason},
            workflow_run_id=workflow_run_id,
        )
        failure_payload = {"reason": effective_reason}
        if workflow_run_id is not None:
            failure_payload["workflow_run_id"] = workflow_run_id
        repository.append_event(
            task_id,
            "TASK_FAILED",
            "Task workflow failed",
            failure_payload,
        )
        await _enqueue_materialized_plan_continuations_for_task(
            repository,
            task_id,
            trigger="task_failed",
        )
    except Exception as exc:
        log_exception(
            logger,
            "activity.mark_task_failed.failed",
            task_id=task_id,
            error_type=type(exc).__name__,
            duration_ms=_duration_ms(started_at),
        )
        raise
    log_event(
        logger,
        "activity.mark_task_failed.completed",
        task_id=task_id,
        workflow_run_id=workflow_run.id if workflow_run else None,
        duration_ms=_duration_ms(started_at),
    )

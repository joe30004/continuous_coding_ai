from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings
from app.db.repository import (
    SPEC_FREEZE_GATE_MARKER,
    STARTABLE_STATUSES,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES,
    WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
    WORK_ITEM_PLAN_STATUS_MATERIALIZED,
    TaskDependencyRecord,
    TaskRecord,
    TaskRepository,
)
from app.platform_nodes.runtime_limits import (
    resolve_runtime_limits,
    resolve_task_execution_concurrency,
)
from app.services.task_starter import (
    TaskStartConflictError,
    TaskStartError,
    TaskStartNotFoundError,
    TaskStartTemporalError,
    enqueue_existing_task_workflow_start,
    start_existing_task_workflow,
)
from app.work_item_human_gate_config import resolve_human_gate_policy_config
from app.workflows.isolation import (
    materialized_hints_to_isolation_plan,
    normalize_materialized_execution_hints,
    resource_lock_specs_conflict,
    resource_locks_for_isolation_plan,
    task_execution_bucket_for_materialized_hints,
)

REASON_UNSATISFIED_DEPENDENCY = "unsatisfied_dependency"
REASON_UPSTREAM_INTEGRATION_PENDING = "upstream_integration_pending"
REASON_HUMAN_GATE_PENDING = "human_gate_pending"
REASON_NOT_STARTABLE_STATUS = "not_startable_status"
REASON_PARALLELISM_LIMIT_REACHED = "parallelism_limit_reached"
REASON_ALREADY_RUNNING = "already_running"
REASON_ALREADY_SUCCEEDED = "already_succeeded"
REASON_DRY_RUN = "dry_run"
REASON_RESOURCE_LOCK_CONFLICT = "resource_lock_conflict"
REASON_PREDICTED_RESOURCE_CONFLICT = "predicted_resource_conflict"
REASON_HUMAN_GATE_REQUIRED = "human_gate_required"
REASON_BLOCKED_BY_RESOURCE_LOCK = "blocked_by_resource_lock"
REASON_PROJECT_TASK_CAPACITY_FULL = "project_task_capacity_full"
REASON_WORK_ITEM_TASK_CAPACITY_FULL = "work_item_task_capacity_full"
REASON_CODE_CAPACITY_FULL = "code_capacity_full"
REASON_DOC_TEST_CAPACITY_FULL = "doc_test_capacity_full"


class StartMaterializedPlanNotFoundError(TaskStartError):
    pass


class StartMaterializedPlanConflictError(TaskStartError):
    pass


@dataclass(frozen=True)
class StartedMaterializedTask:
    task_id: str
    workflow_id: str
    workflow_run_id: str | None
    status: str


@dataclass(frozen=True)
class BlockedMaterializedTask:
    task_id: str
    reason: str
    upstream_task_ids: list[str] | None = None
    gate_stages: list[str] | None = None
    resource_key: str | None = None
    conflicting_task_id: str | None = None
    conflict_reason: str | None = None
    parallelization_hint: str | None = None


@dataclass(frozen=True)
class PredictedConflict:
    task_id: str
    conflicting_task_id: str | None
    resource_key: str
    reason: str


@dataclass(frozen=True)
class SkippedMaterializedTask:
    task_id: str
    reason: str


@dataclass(frozen=True)
class TaskExecutionCapacityLimits:
    requested_max_parallel: int | None = None
    plan_max_parallelism: int | None = None
    max_running_tasks_per_project: int | None = None
    max_running_tasks_per_work_item: int | None = None
    max_code_tasks_per_project: int | None = None
    max_doc_test_tasks_per_project: int | None = None
    effective_capacity: int | None = None


@dataclass(frozen=True)
class TaskExecutionActiveCounts:
    project: int = 0
    work_item: int = 0
    code: int = 0
    docs_tests: int = 0


@dataclass(frozen=True)
class MaterializedPlanReadySelection:
    work_item_id: str
    plan_id: str
    selected_task_ids: list[str] = field(default_factory=list)
    blocked: list[BlockedMaterializedTask] = field(default_factory=list)
    skipped: list[SkippedMaterializedTask] = field(default_factory=list)
    max_parallel: int | None = None
    effective_max_parallel: int | None = None
    active_count: int = 0
    capacity: int | None = None
    predicted_conflicts: list[PredictedConflict] = field(default_factory=list)
    remaining_ready_count: int = 0
    limits: TaskExecutionCapacityLimits = field(default_factory=TaskExecutionCapacityLimits)
    active_counts: TaskExecutionActiveCounts = field(default_factory=TaskExecutionActiveCounts)
    parallelization_diagnostics: dict[str, Any] | None = None


@dataclass(frozen=True)
class StartMaterializedPlanResult:
    work_item_id: str
    plan_id: str
    started: list[StartedMaterializedTask] = field(default_factory=list)
    blocked: list[BlockedMaterializedTask] = field(default_factory=list)
    skipped: list[SkippedMaterializedTask] = field(default_factory=list)
    max_parallel: int | None = None
    effective_max_parallel: int | None = None
    active_count: int = 0
    capacity: int | None = None
    predicted_conflicts: list[PredictedConflict] = field(default_factory=list)
    remaining_ready_count: int = 0
    limits: TaskExecutionCapacityLimits = field(default_factory=TaskExecutionCapacityLimits)
    active_counts: TaskExecutionActiveCounts = field(default_factory=TaskExecutionActiveCounts)
    selected_task_ids: list[str] = field(default_factory=list)
    parallelization_diagnostics: dict[str, Any] | None = None
    dry_run: bool = False


def _parallelization_hint_for_blocked_task(
    *,
    reason: str,
    task_id: str,
    resource_key: str | None = None,
    upstream_task_ids: list[str] | None = None,
    gate_stages: list[str] | None = None,
    conflict_reason: str | None = None,
) -> str | None:
    del task_id
    if reason == REASON_UNSATISFIED_DEPENDENCY:
        upstream = f" Upstream tasks: {', '.join(upstream_task_ids)}." if upstream_task_ids else ""
        return (
            "This task is blocked by hard dependencies. If this is only an interface dependency, "
            "regenerate the plan with parallelizationMode=maximize_safe so a contract package can unlock parallel work."
            f"{upstream}"
        )
    if reason == REASON_UPSTREAM_INTEGRATION_PENDING:
        upstream = f" Upstream tasks: {', '.join(upstream_task_ids)}." if upstream_task_ids else ""
        return (
            "This task is waiting for upstream PatchSets to pass Integration Arbiter and advance the integration base."
            f"{upstream}"
        )
    if reason == REASON_HUMAN_GATE_PENDING:
        stages = f" Pending gates: {', '.join(gate_stages)}." if gate_stages else ""
        return f"Resolve the pending approval/spec-freeze gate before this task can start.{stages}"
    if reason == REASON_HUMAN_GATE_REQUIRED:
        return "This task requires a manual human gate before automated execution can continue."
    if reason == REASON_PROJECT_TASK_CAPACITY_FULL:
        return "Project task capacity is full. Wait for active project tasks to finish or raise the project concurrency limit."
    if reason == REASON_WORK_ITEM_TASK_CAPACITY_FULL:
        return "Work item task capacity is full. Wait for active work-item tasks to finish or raise the work-item concurrency limit."
    if reason == REASON_CODE_CAPACITY_FULL:
        return "Code task capacity is full. Wait for active code tasks or resource locks to clear before starting more code work."
    if reason == REASON_DOC_TEST_CAPACITY_FULL:
        return "Docs/tests task capacity is full. Wait for active docs/tests tasks to finish or raise that bucket limit."
    if reason == REASON_RESOURCE_LOCK_CONFLICT:
        resource = f" on {resource_key}" if resource_key else ""
        detail = f" ({conflict_reason})" if conflict_reason else ""
        return f"An active resource lock{resource} blocks this task{detail}. Wait for the lock to release or split ownership."
    if reason == REASON_PREDICTED_RESOURCE_CONFLICT:
        resource = f" for {resource_key}" if resource_key else ""
        return (
            f"This task conflicts with another task selected in the same batch{resource}. "
            "Split ownedPaths or move shared entrypoint changes into an integration package."
        )
    if reason == REASON_PARALLELISM_LIMIT_REACHED:
        return "The effective maxParallel limit has been reached. Increase maxParallel only if diagnostics show enough independent ready packages."
    return None


def _blocked_task(
    *,
    task_id: str,
    reason: str,
    upstream_task_ids: list[str] | None = None,
    gate_stages: list[str] | None = None,
    resource_key: str | None = None,
    conflicting_task_id: str | None = None,
    conflict_reason: str | None = None,
) -> BlockedMaterializedTask:
    return BlockedMaterializedTask(
        task_id=task_id,
        reason=reason,
        upstream_task_ids=upstream_task_ids,
        gate_stages=gate_stages,
        resource_key=resource_key,
        conflicting_task_id=conflicting_task_id,
        conflict_reason=conflict_reason,
        parallelization_hint=_parallelization_hint_for_blocked_task(
            reason=reason,
            task_id=task_id,
            resource_key=resource_key,
            upstream_task_ids=upstream_task_ids,
            gate_stages=gate_stages,
            conflict_reason=conflict_reason,
        ),
    )


def _blocked_by_dependencies(
    task_id: str,
    dependencies: list[TaskDependencyRecord],
    *,
    reason: str = REASON_UNSATISFIED_DEPENDENCY,
) -> BlockedMaterializedTask:
    return _blocked_task(
        task_id=task_id,
        reason=reason,
        upstream_task_ids=list(dict.fromkeys(dependency.upstream_task_id for dependency in dependencies)),
    )


def _task_is_phase06_artifact(hints: dict[str, Any]) -> bool:
    return str(_execution_plan_metadata_from_hints(hints).get("phase06Artifact") or "") in {
        "specFreeze",
        "acceptanceTestSkeleton",
    }


def _task_blocked_by_spec_freeze(spec_freeze_status: str | None, hints: dict[str, Any]) -> bool:
    if spec_freeze_status not in {"draft", "rejected"}:
        return False
    metadata = _execution_plan_metadata_from_hints(hints)
    artifact = str(metadata.get("phase06Artifact") or "")
    if artifact in {"specFreeze", "acceptanceTestSkeleton"}:
        return False
    role = str(hints.get("workPackageRole") or metadata.get("role") or "").lower()
    if role in {"implementation", "integration", "verification"}:
        return True
    return bool(metadata.get("specFreezeId"))


def _execution_plan_metadata_from_hints(hints: dict[str, Any]) -> dict[str, Any]:
    execution_plan = hints.get("executionPlan") if isinstance(hints, dict) else None
    if isinstance(execution_plan, dict) and isinstance(execution_plan.get("metadata"), dict):
        return dict(execution_plan["metadata"])
    return {}



def _skip_reason_for_task(task: TaskRecord) -> str:
    if task.status == TASK_STATUS_SUCCEEDED:
        return REASON_ALREADY_SUCCEEDED
    if task.status in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING} or task.workflow_id:
        return REASON_ALREADY_RUNNING
    if task.status == TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK:
        return REASON_BLOCKED_BY_RESOURCE_LOCK
    return REASON_NOT_STARTABLE_STATUS


def _task_workflow_human_gate_always_skipped(settings: Settings) -> bool:
    policy_config = resolve_human_gate_policy_config(settings)
    return policy_config.task_workflow.human_gate_mode == "always_skip"


def _task_locks(
    repository: TaskRepository,
    project_id: str,
    task_id: str,
    settings: Settings,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    hints = normalize_materialized_execution_hints(repository.get_materialized_task_execution_hints(task_id))
    isolation = materialized_hints_to_isolation_plan(hints, fallback={})
    runtime_limits = resolve_runtime_limits(settings)
    lock_config = getattr(getattr(runtime_limits, "code_task_isolation", None), "locks", None)
    locks = resource_locks_for_isolation_plan(
        project_id,
        isolation,
        module_lock_roots=getattr(lock_config, "module_lock_roots", ["app"]),
        exact_path_locks=getattr(lock_config, "exact_path_locks", []),
        case_sensitive=bool(getattr(lock_config, "path_case_sensitive", False)),
        exclusive_capabilities=getattr(lock_config, "exclusive_capabilities", []),
        path_module_locks_enabled=bool(getattr(lock_config, "path_module_locks_enabled", True)),
    )
    return hints, locks


def _active_lock_conflict(
    locks: list[dict[str, Any]],
    active_locks: list[Any],
) -> tuple[str, str] | None:
    for lock in locks:
        for active in active_locks:
            active_lock = {"resource_key": active.resource_key, "mode": active.mode}
            if resource_lock_specs_conflict(lock, active_lock):
                return str(lock.get("resource_key") or active.resource_key), f"active:{active.holder_type}:{active.holder_id}"
    return None


def _selected_lock_conflict(
    locks: list[dict[str, Any]],
    selected_locks: list[tuple[str, list[dict[str, Any]]]],
) -> tuple[str, str] | None:
    for lock in locks:
        for selected_task_id, selected_task_locks in selected_locks:
            for selected_lock in selected_task_locks:
                if resource_lock_specs_conflict(lock, selected_lock):
                    return str(lock.get("resource_key") or selected_lock.get("resource_key") or ""), selected_task_id
    return None


def _positive_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _plan_parallelization_diagnostics(context: object) -> dict[str, Any] | None:
    current_plan = getattr(context, "current_plan", None)
    raw_plan = getattr(current_plan, "raw_plan", None) or {}
    if not isinstance(raw_plan, dict):
        return None
    execution_plan = raw_plan.get("executionPlan")
    if isinstance(execution_plan, dict) and isinstance(execution_plan.get("parallelizationDiagnostics"), dict):
        return dict(execution_plan["parallelizationDiagnostics"])
    diagnostics = raw_plan.get("parallelizationDiagnostics")
    return dict(diagnostics) if isinstance(diagnostics, dict) else None


def _plan_max_parallelism(context: object) -> int | None:
    current_plan = getattr(context, "current_plan", None)
    raw_plan = getattr(current_plan, "raw_plan", None) or {}
    execution_plan = raw_plan.get("executionPlan") if isinstance(raw_plan, dict) else None
    if not isinstance(execution_plan, dict):
        return None
    return _positive_int(execution_plan.get("maxParallelism"))


def _execution_plan_from_context(context: object) -> dict[str, Any]:
    current_plan = getattr(context, "current_plan", None)
    raw_plan = getattr(current_plan, "raw_plan", None) or {}
    execution_plan = raw_plan.get("executionPlan") if isinstance(raw_plan, dict) else None
    return execution_plan if isinstance(execution_plan, dict) else {}


def _non_negative_int(value: object) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _execution_plan_package_wave_indexes(context: object) -> dict[str, int]:
    execution_plan = _execution_plan_from_context(context)
    indexes: dict[str, int] = {}
    for wave in execution_plan.get("waves") or []:
        if not isinstance(wave, dict):
            continue
        wave_index = _non_negative_int(wave.get("index"))
        if wave_index is None:
            continue
        for package_id in wave.get("packageIds") or wave.get("package_ids") or []:
            package_text = str(package_id).strip()
            if package_text:
                indexes[package_text] = wave_index
    return indexes


def _link_execution_plan(link: object) -> dict[str, Any]:
    metadata = getattr(link, "metadata", None)
    if not isinstance(metadata, dict):
        return {}
    execution_plan = metadata.get("executionPlan")
    return execution_plan if isinstance(execution_plan, dict) else {}


def _record_work_package_id(record: object) -> str | None:
    execution_plan = _link_execution_plan(getattr(record, "link", None))
    for value in (
        execution_plan.get("workPackageId"),
        execution_plan.get("work_package_id"),
        (getattr(getattr(record, "link", None), "metadata", None) or {}).get("workPackageId")
        if isinstance(getattr(getattr(record, "link", None), "metadata", None), dict)
        else None,
    ):
        text = str(value).strip() if value is not None else ""
        if text:
            return text
    return None


def _wave_index_from_id(value: object) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    suffix = text.rsplit("-", 1)[-1]
    return _positive_int(suffix)


def _record_wave_index(record: object, package_wave_indexes: dict[str, int]) -> int | None:
    package_id = _record_work_package_id(record)
    if package_id and package_id in package_wave_indexes:
        return package_wave_indexes[package_id]
    execution_plan = _link_execution_plan(getattr(record, "link", None))
    return _wave_index_from_id(execution_plan.get("waveId") or execution_plan.get("wave_id"))


def _prior_wave_succeeded_task_ids_with_pending_integration(
    *,
    candidate_record: object,
    all_records: list[object],
    package_wave_indexes: dict[str, int],
    repository: TaskRepository,
    work_item_id: str,
    plan_id: str,
) -> list[str]:
    candidate_wave_index = _record_wave_index(candidate_record, package_wave_indexes)
    if candidate_wave_index is None:
        return []
    prior_succeeded_task_ids = [
        record.task.id
        for record in all_records
        if _record_wave_index(record, package_wave_indexes) is not None
        and _record_wave_index(record, package_wave_indexes) < candidate_wave_index
        and record.task.status == TASK_STATUS_SUCCEEDED
    ]
    prior_succeeded_task_ids = list(dict.fromkeys(prior_succeeded_task_ids))
    if not prior_succeeded_task_ids:
        return []
    if repository.are_task_patch_sets_integrated(work_item_id, plan_id, prior_succeeded_task_ids):
        return []
    return prior_succeeded_task_ids


def _remaining(limit: int | None, active: int) -> int | None:
    return None if limit is None else max(limit - active, 0)


def _min_non_null(values: list[int | None]) -> int | None:
    present = [value for value in values if value is not None]
    return min(present) if present else None


def select_ready_materialized_work_item_tasks(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: TaskRepository,
    settings: Settings,
    max_parallel: int | None = None,
    task_ids: Sequence[str] | None = None,
) -> MaterializedPlanReadySelection:
    if max_parallel is not None and max_parallel < 1:
        raise StartMaterializedPlanConflictError("max_parallel must be at least 1")

    work_item = repository.get_work_item(work_item_id)
    if work_item is None or work_item.project_id != project_id:
        raise StartMaterializedPlanNotFoundError("Work item not found")
    context = repository.get_work_item_execution_context(work_item_id, plan_id)
    if context is None or context.current_plan is None:
        raise StartMaterializedPlanNotFoundError(f"Work item plan not found: {plan_id}")
    if context.current_plan.status != WORK_ITEM_PLAN_STATUS_MATERIALIZED:
        raise StartMaterializedPlanConflictError("Work item plan is not materialized")

    readiness = repository.list_materialized_plan_task_readiness(work_item_id, plan_id)
    all_readiness = list(readiness)
    if task_ids is not None:
        requested_task_ids = set(dict.fromkeys(task_ids))
        readiness = [record for record in readiness if record.task.id in requested_task_ids]
    effective_max_parallel = repository.resolve_materialized_plan_max_parallel(
        work_item_id,
        plan_id,
        requested_max_parallel=max_parallel,
    )
    active_count = repository.count_active_materialized_plan_tasks(work_item_id, plan_id)
    runtime_limits = resolve_runtime_limits(settings)
    concurrency = resolve_task_execution_concurrency(runtime_limits)
    active_project_count = repository.count_active_tasks_for_project(project_id)
    active_work_item_count = repository.count_active_tasks_for_work_item(work_item_id)
    active_bucket_counts = repository.count_active_task_buckets_for_project(project_id)
    plan_max_parallelism = _plan_max_parallelism(context)
    project_remaining = _remaining(concurrency.max_running_tasks_per_project, active_project_count)
    work_item_remaining = _remaining(concurrency.max_running_tasks_per_work_item, active_work_item_count)
    code_remaining = _remaining(concurrency.max_code_tasks_per_project, active_bucket_counts.get("code", 0))
    doc_test_remaining = _remaining(
        concurrency.max_doc_test_tasks_per_project,
        active_bucket_counts.get("docs_tests", 0),
    )
    legacy_remaining = _remaining(effective_max_parallel, active_count)
    capacity = _min_non_null(
        [project_remaining, work_item_remaining, code_remaining, doc_test_remaining, legacy_remaining]
    )
    limits = TaskExecutionCapacityLimits(
        requested_max_parallel=max_parallel,
        plan_max_parallelism=plan_max_parallelism,
        max_running_tasks_per_project=concurrency.max_running_tasks_per_project,
        max_running_tasks_per_work_item=concurrency.max_running_tasks_per_work_item,
        max_code_tasks_per_project=concurrency.max_code_tasks_per_project,
        max_doc_test_tasks_per_project=concurrency.max_doc_test_tasks_per_project,
        effective_capacity=capacity,
    )
    active_counts = TaskExecutionActiveCounts(
        project=active_project_count,
        work_item=active_work_item_count,
        code=active_bucket_counts.get("code", 0),
        docs_tests=active_bucket_counts.get("docs_tests", 0),
    )
    parallelization_diagnostics = _plan_parallelization_diagnostics(context)
    task_workflow_human_gate_always_skipped = _task_workflow_human_gate_always_skipped(settings)
    package_wave_indexes = _execution_plan_package_wave_indexes(context)
    pending_gate_stages = repository.list_pending_required_work_item_plan_human_gates(
        work_item_id,
        plan_id,
    )
    if pending_gate_stages:
        return MaterializedPlanReadySelection(
            work_item_id=work_item_id,
            plan_id=plan_id,
            blocked=[
                _blocked_task(
                    task_id=record.task.id,
                    reason=REASON_HUMAN_GATE_PENDING,
                    gate_stages=pending_gate_stages,
                )
                for record in readiness
            ],
            max_parallel=max_parallel,
            effective_max_parallel=effective_max_parallel,
            active_count=active_count,
            capacity=capacity,
            limits=limits,
            active_counts=active_counts,
            parallelization_diagnostics=parallelization_diagnostics,
        )
    spec_freeze_status = repository.get_work_item_plan_spec_freeze_status(work_item_id, plan_id)

    active_resource_locks = repository.list_active_resource_locks(project_id=project_id)
    blocked: list[BlockedMaterializedTask] = []
    skipped: list[SkippedMaterializedTask] = []
    selected_task_ids: list[str] = []
    selected_locks: list[tuple[str, list[dict[str, Any]]]] = []
    predicted_conflicts: list[PredictedConflict] = []
    deferred_ready_count = 0
    selected_project_count = 0
    selected_work_item_count = 0
    selected_code_count = 0
    selected_doc_test_count = 0

    for record in readiness:
        task = record.task
        if task.status not in STARTABLE_STATUSES or task.workflow_id:
            skipped.append(SkippedMaterializedTask(task_id=task.id, reason=_skip_reason_for_task(task)))
            continue
        hints, locks = _task_locks(repository, project_id, task.id, settings)
        if _task_blocked_by_spec_freeze(spec_freeze_status, hints):
            blocked.append(
                _blocked_task(
                    task_id=task.id,
                    reason=REASON_HUMAN_GATE_PENDING,
                    gate_stages=[SPEC_FREEZE_GATE_MARKER],
                )
            )
            continue
        if record.unsatisfied_dependencies:
            blocked.append(_blocked_by_dependencies(task.id, record.unsatisfied_dependencies))
            continue
        if record.unintegrated_dependencies:
            blocked.append(
                _blocked_by_dependencies(
                    task.id,
                    record.unintegrated_dependencies,
                    reason=REASON_UPSTREAM_INTEGRATION_PENDING,
                )
            )
            continue
        prior_wave_pending_task_ids = _prior_wave_succeeded_task_ids_with_pending_integration(
            candidate_record=record,
            all_records=all_readiness,
            package_wave_indexes=package_wave_indexes,
            repository=repository,
            work_item_id=work_item_id,
            plan_id=plan_id,
        )
        if prior_wave_pending_task_ids:
            blocked.append(
                _blocked_task(
                    task_id=task.id,
                    reason=REASON_UPSTREAM_INTEGRATION_PENDING,
                    upstream_task_ids=prior_wave_pending_task_ids,
                )
            )
            continue
        if (
            hints
            and bool(hints.get("humanGateRequired"))
            and not _task_is_phase06_artifact(hints)
            and not task_workflow_human_gate_always_skipped
        ):
            blocked.append(_blocked_task(task_id=task.id, reason=REASON_HUMAN_GATE_REQUIRED))
            continue
        bucket = task_execution_bucket_for_materialized_hints(hints)
        capacity_reason = None
        if project_remaining is not None and selected_project_count >= project_remaining:
            capacity_reason = REASON_PROJECT_TASK_CAPACITY_FULL
        elif work_item_remaining is not None and selected_work_item_count >= work_item_remaining:
            capacity_reason = REASON_WORK_ITEM_TASK_CAPACITY_FULL
        elif bucket == "code" and code_remaining is not None and selected_code_count >= code_remaining:
            capacity_reason = REASON_CODE_CAPACITY_FULL
        elif bucket == "docs_tests" and doc_test_remaining is not None and selected_doc_test_count >= doc_test_remaining:
            capacity_reason = REASON_DOC_TEST_CAPACITY_FULL
        elif legacy_remaining is not None and len(selected_task_ids) >= legacy_remaining:
            capacity_reason = REASON_PARALLELISM_LIMIT_REACHED
        if capacity_reason is not None:
            deferred_ready_count += 1
            blocked.append(_blocked_task(task_id=task.id, reason=capacity_reason))
            continue
        active_conflict = _active_lock_conflict(locks, active_resource_locks)
        if active_conflict is not None:
            resource_key, conflict_reason = active_conflict
            deferred_ready_count += 1
            predicted_conflicts.append(
                PredictedConflict(
                    task_id=task.id,
                    conflicting_task_id=None,
                    resource_key=resource_key,
                    reason=REASON_RESOURCE_LOCK_CONFLICT,
                )
            )
            blocked.append(
                _blocked_task(
                    task_id=task.id,
                    reason=REASON_RESOURCE_LOCK_CONFLICT,
                    resource_key=resource_key,
                    conflict_reason=conflict_reason,
                )
            )
            continue
        selected_conflict = _selected_lock_conflict(locks, selected_locks)
        if selected_conflict is not None:
            resource_key, conflicting_task_id = selected_conflict
            deferred_ready_count += 1
            predicted_conflicts.append(
                PredictedConflict(
                    task_id=task.id,
                    conflicting_task_id=conflicting_task_id,
                    resource_key=resource_key,
                    reason=REASON_PREDICTED_RESOURCE_CONFLICT,
                )
            )
            blocked.append(
                _blocked_task(
                    task_id=task.id,
                    reason=REASON_PREDICTED_RESOURCE_CONFLICT,
                    resource_key=resource_key,
                    conflicting_task_id=conflicting_task_id,
                    conflict_reason="selected_batch_conflict",
                )
            )
            continue
        selected_task_ids.append(task.id)
        selected_locks.append((task.id, locks))
        selected_project_count += 1
        selected_work_item_count += 1
        if bucket == "code":
            selected_code_count += 1
        elif bucket == "docs_tests":
            selected_doc_test_count += 1

    return MaterializedPlanReadySelection(
        work_item_id=work_item_id,
        plan_id=plan_id,
        selected_task_ids=selected_task_ids,
        blocked=blocked,
        skipped=skipped,
        max_parallel=max_parallel,
        effective_max_parallel=effective_max_parallel,
        active_count=active_count,
        capacity=capacity,
        predicted_conflicts=predicted_conflicts,
        remaining_ready_count=deferred_ready_count,
        limits=limits,
        active_counts=active_counts,
        parallelization_diagnostics=parallelization_diagnostics,
    )


async def start_ready_materialized_work_item_tasks(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    requested_by: str | None,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    max_parallel: int | None = None,
    dry_run: bool = False,
    start_mode: str = "direct",
    task_ids: Sequence[str] | None = None,
) -> StartMaterializedPlanResult:
    del requested_by
    if start_mode not in {"direct", "enqueue"}:
        raise StartMaterializedPlanConflictError("start_mode must be 'direct' or 'enqueue'")
    if not dry_run:
        if repository.is_work_item_plan_parent_execution_active(work_item_id, plan_id):
            raise StartMaterializedPlanConflictError("Work item plan is controlled by a parent execution workflow")
        execution = repository.get_work_item_plan_execution_run(work_item_id, plan_id)
        if not (
            execution
            and execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER
            and execution.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES
        ):
            raise StartMaterializedPlanConflictError(
                "Materialized WorkItem tasks must be started by WorkItemPlanExecutionWorkflow"
            )

    selection = select_ready_materialized_work_item_tasks(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        repository=repository,
        settings=settings,
        max_parallel=max_parallel,
        task_ids=task_ids,
    )

    if dry_run:
        skipped = [*selection.skipped]
        skipped.extend(
            SkippedMaterializedTask(task_id=task_id, reason=REASON_DRY_RUN)
            for task_id in selection.selected_task_ids
        )
        return StartMaterializedPlanResult(
            work_item_id=work_item_id,
            plan_id=plan_id,
            blocked=selection.blocked,
            skipped=skipped,
            max_parallel=selection.max_parallel,
            effective_max_parallel=selection.effective_max_parallel,
            active_count=selection.active_count,
            capacity=selection.capacity,
            predicted_conflicts=selection.predicted_conflicts,
            remaining_ready_count=selection.remaining_ready_count,
            limits=selection.limits,
            active_counts=selection.active_counts,
            selected_task_ids=list(selection.selected_task_ids),
            parallelization_diagnostics=selection.parallelization_diagnostics,
            dry_run=True,
        )

    started: list[StartedMaterializedTask] = []
    blocked = [*selection.blocked]
    skipped = [*selection.skipped]
    for task_id in selection.selected_task_ids:
        try:
            if start_mode == "enqueue":
                result = await enqueue_existing_task_workflow_start(
                    task_id=task_id,
                    repository=repository,
                    settings=settings,
                    materialized_work_item_id=work_item_id,
                    materialized_plan_id=plan_id,
                    materialized_start_mode=WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
                )
            else:
                result = await start_existing_task_workflow(
                    task_id=task_id,
                    repository=repository,
                    settings=settings,
                    temporal_client=temporal_client,
                    materialized_work_item_id=work_item_id,
                    materialized_plan_id=plan_id,
                    materialized_start_mode=WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
                )
        except TaskStartNotFoundError:
            skipped.append(SkippedMaterializedTask(task_id=task_id, reason=REASON_NOT_STARTABLE_STATUS))
        except TaskStartConflictError:
            current_task = repository.get_task(task_id)
            unsatisfied = repository.list_unsatisfied_task_dependencies(task_id)
            if unsatisfied:
                blocked.append(_blocked_by_dependencies(task_id, unsatisfied))
            elif current_task is None:
                skipped.append(SkippedMaterializedTask(task_id=task_id, reason=REASON_NOT_STARTABLE_STATUS))
            else:
                skipped.append(
                    SkippedMaterializedTask(
                        task_id=task_id,
                        reason=_skip_reason_for_task(current_task),
                    )
                )
        except TaskStartTemporalError:
            raise
        else:
            started.append(
                StartedMaterializedTask(
                    task_id=result.task_id,
                    workflow_id=result.workflow_id,
                    workflow_run_id=result.workflow_run_id,
                    status=result.status,
                )
            )

    return StartMaterializedPlanResult(
        work_item_id=work_item_id,
        plan_id=plan_id,
        started=started,
        blocked=blocked,
        skipped=skipped,
        max_parallel=selection.max_parallel,
        effective_max_parallel=selection.effective_max_parallel,
        active_count=selection.active_count,
        capacity=selection.capacity,
        predicted_conflicts=selection.predicted_conflicts,
        remaining_ready_count=selection.remaining_ready_count,
        limits=selection.limits,
        active_counts=selection.active_counts,
        selected_task_ids=list(selection.selected_task_ids),
        parallelization_diagnostics=selection.parallelization_diagnostics,
        dry_run=False,
    )

# Phase 3: Path / Module Resource Locks

## Context

`DOCS/code-task-isolation-phased-plan.md` Phase 3 asks the system to increase safe same-project concurrency by predicting affected paths, converting them to path/module locks, and returning conflicting work to backlog as `BLOCKED_BY_RESOURCE_LOCK` instead of busy-waiting or failing the task.

Existing Phase 1/2 code already has the important foundation: workflow isolation metadata, runtime limits, exclusive resource locks, capability locks, project-agent preselection, and lock release in `TaskWorkflow`. The gap is that locks conflict only by exact `resource_key`, workflow isolation has no affected-path fields, and runtime lock conflicts currently bubble into `mark_task_failed`.

Claude/Anthropic API guidance is not expected to drive this implementation: Phase 3 is scheduling/locking/workflow state work. Existing Anthropic model/backend files should not need changes unless tests reveal incidental imports or type issues.

## Recommended approach

### 1. Add shared path-lock helpers

Create a small reusable module, preferably `app/workflows/isolation.py`, for logic that both planning and project-agent selection can call:

- Normalize repo-relative paths: convert `\\` to `/`, trim punctuation/quotes, remove leading `./`, collapse duplicate slashes, reject empty paths, absolute paths, Windows drive paths, URLs, `..`, and unsupported wildcards.
- Extract path-like tokens from task title/description for MVP prediction.
- Convert predicted paths to lock patterns:
  - important files/lockfiles/schema/CI config stay exact-file locks,
  - source files under module roots become subtree locks such as `app/temporal_app/**`,
  - test/doc files stay exact when possible to preserve concurrency,
  - explicit directory or terminal `/**` inputs remain subtree locks.
- Parse `path:{project_id}:{pattern}` keys and compare exact/subtree overlap.

Use deterministic ordering and deduping everywhere so lock acquisition remains sorted and tests are stable.

### 2. Extend workflow isolation schema

Modify `app/workflows/models.py`:

- Add `affected_paths: list[str] = Field(default_factory=list)` to `WorkflowIsolationSpec`.
- Validate with the shared path normalizer and dedupe.

Update `app/workflows/validator.py` only as needed to preserve existing policy checks. Keep capability human-gate behavior unchanged; do not infer high-risk capabilities from paths in this first pass unless implemented conservatively and tested.

### 3. Extend runtime limits and API schema

Modify `app/platform_nodes/runtime_limits.py` and mirror it in `app/api/schemas.py`:

- Add lock settings under `code_task_isolation.locks`, for example:
  - `path_module_locks_enabled: bool = True`
  - `path_case_sensitive: bool = False`
  - `max_predicted_paths: int = 20`
  - `module_lock_roots: list[str] = ["app"]`
  - `exact_path_locks: list[str]` for lockfiles, schema files, CI config, etc.

Keep `max_code_tasks_per_project` default at `1` for a safe rollout. Tests can raise it to prove Phase 3 concurrency; changing the default can be a later tuning PR.

### 4. Generate path/module locks in task planning

Modify `app/temporal_app/activities.py`:

- Update `_workflow_isolation_plan` to include `affected_paths` from workflow YAML.
- Update `_merge_isolation_plans` to union/dedupe `affected_paths` for pipeline workflows.
- Update `plan_task_execution` or `_resource_locks_for_isolation` to combine:
  - workflow-declared `affected_paths`, and
  - predicted paths from task title/description.
- Emit path locks when `code_modification` is true and runtime limits enable path/module locks.
- Preserve existing capability lock output unchanged.
- Include debug metadata per lock: `lock_type`, `path_pattern`, `source_paths`, and `reason`.

Representative new resource key format:

```text
path:{project_id}:app/temporal_app/**
path:{project_id}:tests/test_temporal_activities.py
```

### 5. Make repository path-lock conflict detection overlap-aware

Modify `app/db/repository.py`:

- Add `BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK = "BLOCKED_BY_RESOURCE_LOCK"` and a matching task status if the repo uses task status constants.
- Keep `resource_locks` schema as-is for Phase 3; use `metadata_json` for details.
- Extend `ResourceLockConflictError` so it can report both requested and blocking resource keys while preserving existing `resource_key` compatibility.
- In `TaskRepository.acquire_resource_lock`, while holding the existing `BEGIN IMMEDIATE` transaction:
  - keep exact-key behavior for non-path locks,
  - for `path:` keys, fetch active path locks for the same project and apply Python overlap logic,
  - keep same-holder idempotency for locks already held by the same task,
  - continue using the exact-key unique index as a safety net.

Do not implement shared locks, TTL, heartbeat, or reconciler behavior here; those belong to Phase 4.

### 6. Stop treating lock conflict as task failure

Modify `app/temporal_app/activities.py` and `app/temporal_app/workflows.py`:

- Change `acquire_code_write_lock` so `ResourceLockConflictError` returns a structured result instead of raising a retryable activity failure:

```python
{
    "acquired": False,
    "blocked": True,
    "requested_resource_key": "...",
    "blocking_resource_key": "...",
    "blocking_holder_id": "...",
    "blocking_task_id": "...",
    "rolled_back_resource_keys": [...],
}
```

- Preserve partial-lock rollback and `RESOURCE_LOCK_CONFLICT` task event.
- Add a new activity such as `mark_task_blocked_by_resource_lock(task_id, conflict_payload)`.
- In `TaskWorkflow.run`, after `acquire_code_write_lock`, if `blocked` is true:
  - call the new mark-blocked activity,
  - return a normal blocked workflow result,
  - do not call `mark_task_failed`,
  - do not set `lock_acquired` unless locks are actually held.

This avoids Temporal `SHORT_RETRY` busy-wait on resource conflicts.

### 7. Mark and later unblock backlog items

Modify repository/activity code that links tasks back to backlog items:

- `mark_task_blocked_by_resource_lock` should:
  - update task status to `BLOCKED_BY_RESOURCE_LOCK`,
  - update the latest workflow run as blocked/completed-with-blocked metadata using existing workflow-run APIs where possible,
  - update the linked backlog item to `BLOCKED_BY_RESOURCE_LOCK`,
  - store structured conflict data in `error_json`,
  - append a task event such as `TASK_BLOCKED_BY_RESOURCE_LOCK`.

Add a repository helper to requeue blocked backlog items when no overlapping lock remains. It should return items to `PENDING`, clear stale claim fields, and clear stale task/workflow linkage if needed so a future attempt creates a fresh task.

### 8. Make project-agent selection path-lock aware

Modify `app/temporal_app/project_agent_activities.py`:

- Extend `_backlog_isolation_bucket` to include `predicted_paths` and generated path lock keys using the shared helpers.
- Load active `path:{project_id}:` locks alongside active capability locks.
- Update `_selection_block_reason` to detect path overlap against active locks and locks already selected in the current pass.
- When a backlog item is blocked by an active lock, mark it `BLOCKED_BY_RESOURCE_LOCK` with structured error metadata and continue scanning lower-priority items.
- Keep current behavior for capacity limits (`code_capacity_full`, doc/test capacity): those can still stop selection for the cycle.
- Add an unblock pre-pass at the start of `select_runnable_project_backlog` so previously blocked items return to `PENDING` after locks release.

### 9. Keep worker registration and APIs in sync

- Register the new activity in `app/temporal_app/worker.py` if activity registration is explicit.
- `BacklogItemResponse` already exposes `status` and `error`, so no first-class API response fields are required for MVP. Add schema changes only if existing route tests require enumerated statuses.
- Runtime-limits API schema must mirror the Pydantic config exactly because both use strict models.

## Critical files to modify

- `app/workflows/isolation.py` — new shared path normalization, prediction, lock conversion, and overlap helpers.
- `app/workflows/models.py` — add `WorkflowIsolationSpec.affected_paths`.
- `app/workflows/validator.py` — preserve/extend isolation validation.
- `app/platform_nodes/runtime_limits.py` — add path/module lock runtime settings.
- `app/api/schemas.py` — mirror runtime-limit schema changes.
- `app/db/repository.py` — statuses, conflict error shape, path overlap lock acquisition, blocked/unblock helpers.
- `app/temporal_app/activities.py` — path lock planning, structured lock-conflict result, mark-blocked activity.
- `app/temporal_app/workflows.py` — handle blocked lock result before graph execution and avoid failure/retry behavior.
- `app/temporal_app/project_agent_activities.py` — scheduler path-lock prediction, blocking, and unblocking.
- `app/temporal_app/worker.py` — activity registration if needed.

## Tests to add/update

- `tests/test_repository.py`
  - path exact/exact conflicts,
  - subtree/file conflicts in both directions,
  - unrelated path locks do not conflict,
  - same-holder idempotency still works,
  - conflict exposes requested and blocking keys,
  - blocked backlog requeues only after overlapping locks release.

- `tests/test_temporal_activities.py`
  - `plan_task_execution` emits path locks from workflow `affected_paths` and task text,
  - pipeline isolation merges affected paths,
  - capability locks still emit unchanged,
  - `acquire_code_write_lock` returns `blocked` rather than raising on conflict and rolls back partial locks,
  - `mark_task_blocked_by_resource_lock` updates task/backlog/event state.

- `tests/test_workflow_yaml.py`
  - `isolation.affected_paths` parses and dedupes,
  - unsafe paths are rejected,
  - existing capability human-gate validation still passes/fails as before.

- `tests/test_project_agent_activities.py`
  - different modules can be selected concurrently when test config raises `max_code_tasks_per_project`,
  - same module/path blocks the second item,
  - blocked item becomes `BLOCKED_BY_RESOURCE_LOCK` and lower-priority non-conflicting work can still be selected,
  - blocked item returns to `PENDING` after lock release,
  - existing capability-lock scheduling behavior remains unchanged.

- `tests/test_api_tasks.py`
  - runtime-limits API round-trips new path/module lock config.

- `tests/test_worker_runtime.py` or equivalent
  - new activity is registered,
  - `TaskWorkflow` does not call `mark_task_failed` for a lock conflict.

## Verification

Run focused tests first:

```powershell
python -m pytest tests/test_repository.py tests/test_temporal_activities.py tests/test_workflow_yaml.py tests/test_project_agent_activities.py tests/test_api_tasks.py tests/test_worker_runtime.py
```

Then run the full suite:

```powershell
python -m pytest
```

Manual/behavioral check after implementation:

1. Configure runtime limits in a test DB with `max_code_tasks_per_project: 2` and path/module locks enabled.
2. Create two backlog items mentioning different modules, e.g. `app/temporal_app/workflows.py` and `app/api/routes.py`; verify both can be selected/queued.
3. Create two backlog items mentioning the same module; verify the second becomes `BLOCKED_BY_RESOURCE_LOCK` with `blocking_resource_key` and `blocking_task_id` in `error`.
4. Release/complete the first task; verify the next project-agent cycle requeues the blocked item to `PENDING` and can start it.

## Risks and mitigations

- Path prediction can miss real conflicts. Mitigate with explicit workflow `affected_paths`, conservative module locks for source files, and keeping default code concurrency at `1` until projects opt in.
- Path prediction can over-block. Mitigate with exact locks for docs/tests/key files and subtree locks only for source module roots.
- SQLite unique indexes cannot express subtree overlap. Mitigate by checking overlap under `BEGIN IMMEDIATE` in repository code.
- Blocked backlog items can starve if never requeued. Mitigate with an unblock pre-pass in project-agent selection.
- Runtime config and API schema can drift. Mitigate by updating both together and adding round-trip tests.

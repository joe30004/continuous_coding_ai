# Plan: gate WorkItem waves on batch integration

## Context

A multi-wave WorkItem can currently start downstream materialized tasks after upstream task rows reach `SUCCEEDED`, even when the upstream task only produced a pending PatchSet in an isolated worktree. In the observed WorkItem, wave-1/wave-2 tasks were created from the original target `master` commit instead of a base containing wave-0/wave-1 outputs. The intended outcome is: each ready batch/wave must pass Integration Arbiter and advance the persisted integration base before dependent downstream waves can start.

Exploration found two execution paths:

- `app/temporal_app/workflows.py::WorkItemPlanExecutionWorkflow.run` already has the desired high-level shape: after each selected batch it starts `IntegrationArbiterWorkflow` with `require_patch_sets_for_task_ids=True` and `persist_integration_state=True`, and only loops to the next batch when integration returns `passed`.
- The service-scheduler/direct continuation path bypasses that guarantee: `finalize_task` / `finalize_pipeline_task` enqueue continuations, `app/services/execution_run_continuation.py::continue_work_item_plan_execution_run` calls `start_ready_materialized_work_item_tasks`, and readiness is based on upstream task `SUCCEEDED` only.

## Recommended approach

### 1. Add integration-aware dependency gating in the repository

Modify `app/db/repository.py` so materialized WorkItem dependencies are not satisfied by upstream task status alone.

Reuse existing data structures and state:

- `work_item_task_links` to identify upstream/downstream tasks in the same `(work_item_id, plan_id)`.
- `work_item_patch_sets` / `TaskRepository.list_patch_sets()` to find PatchSets produced by upstream tasks.
- `project_state` via `TaskRepository.get_project_state()` and the existing integration state key format `integration:{work_item_id}:{plan_id}` used by `complete_integration_arbiter_run()`.
- Integration state fields `appliedPatchSetIds` and `headCommit` as the authoritative “this batch was integrated and verified” signal.

Implement a helper along these lines:

- `TaskRepository.list_unintegrated_task_dependencies(...)` or an internal helper used by readiness checks.
- For dependencies where both tasks belong to the same materialized WorkItem plan:
  - upstream task must still be `SUCCEEDED`;
  - any non-superseded PatchSet produced by the upstream task must appear in persisted integration state `appliedPatchSetIds`;
  - persisted integration state must contain a non-empty `headCommit`.
- Do **not** treat PatchSet DB status `applied` alone as sufficient, because that can be set before full verification and before `complete_integration_arbiter_run(... persist_integration_state=True)` advances the integration base.
- Keep generic/non-materialized task dependency semantics unchanged.

Apply this helper to:

- `TaskRepository.list_materialized_plan_task_readiness()`.
- `TaskRepository._unsatisfied_task_dependencies_in_connection()`.
- `TaskRepository.prepare_work_item_plan_child_task_start()` indirectly through the updated unsatisfied-dependency logic.

This protects `/execution/start-ready`, direct task starts, child task starts, and outbox/reconciler paths from starting downstream work against an unintegrated upstream base.

### 2. Surface a clear blocked reason for pending integration

Update `app/services/materialized_dag_scheduler.py` to distinguish:

- upstream task not finished: existing `unsatisfied_dependency`;
- upstream task finished but its PatchSet is not in the persisted integration base: new reason such as `upstream_integration_pending`.

Use the existing `BlockedMaterializedTask` structure and `parallelization_hint` field to explain that the upstream PatchSet must pass Integration Arbiter before this task can start. If this reason is rendered in the UI, add the label in `app/static/ui/app.js` near existing blocked/dependency reason handling.

### 3. Make service-scheduler continuation run/require Integration Arbiter before the next batch

Update `app/services/execution_run_continuation.py::continue_work_item_plan_execution_run()` so the service-scheduler path mirrors the Temporal parent workflow:

1. Refresh execution snapshot.
2. Inspect `execution.last_batch_task_ids`.
3. If the last batch is complete and produced PatchSets that are not persisted in integration state:
   - with a Temporal client available, start `IntegrationArbiterWorkflow` using the same options as `WorkItemPlanExecutionWorkflow.run`:
     - `scope: work_item_plan_batch`
     - `producing_task_ids: last_batch_task_ids`
     - `require_patch_sets_for_task_ids: true`
     - `mark_work_item_completed: false`
     - `persist_integration_state: true`
     - `force_new_attempt: true`
   - only continue to `start_ready_materialized_work_item_tasks()` if integration returns `passed`.
4. If integration returns `blocked`, `needs_repair`, `paused_for_drift`, `missing_patch_sets`, or malformed/non-passed output, block or fail the execution run and do not start downstream tasks.
5. If no Temporal client is available, do not start downstream tasks; return/record a continuation reason such as `batch_integration_required` so a reconciler path with Temporal access can progress it later.

Where possible, extract the parent-workflow integration-result interpretation into a shared helper to avoid drift between `WorkItemPlanExecutionWorkflow.run()` and service-scheduler continuation.

### 4. Prevent premature execution-run completion

Update the terminal-refresh logic in `app/services/execution_run_continuation.py` (notably `_refresh_and_finalize_selected_execution_run`) so a service-scheduler execution run is not marked completed until the final selected batch is also integrated and persisted.

The terminal condition should become:

1. all selected materialized tasks succeeded;
2. the last batch’s required PatchSets are included in persisted integration state;
3. only then mark the execution run completed.

### 5. Preserve current PatchSet semantics

Do not reinterpret `metadata.integrationRequired` as “this task will not produce a PatchSet.” Exploration showed `integrationRequired=false` currently means the package is not itself an integration/verification orchestration package. Implementation packages still run `workflows/defaults/development_implementation_v1.yaml`, whose `produce_patch_set` node emits PatchSets for the Integration Arbiter. The fix should be based on actual PatchSet production/integration state, not that metadata flag.

## Critical files to modify

- `app/db/repository.py`
  - `list_materialized_plan_task_readiness()`
  - `_unsatisfied_task_dependencies_in_connection()`
  - `prepare_work_item_plan_child_task_start()` through dependency helper reuse
  - new helper(s) for materialized dependency integration state checks
- `app/services/materialized_dag_scheduler.py`
  - add blocked reason/hint for `upstream_integration_pending`
  - use repository readiness details to report the right reason
- `app/services/execution_run_continuation.py`
  - run or require Integration Arbiter between service-scheduler batches
  - prevent downstream starts when `temporal_client=None` and integration is pending
  - delay terminal completion until final integration is persisted
- `app/temporal_app/workflows.py`
  - optionally extract/reuse integration-result interpretation; keep parent workflow behavior intact
- `app/static/ui/app.js`
  - only if needed to render the new blocked reason clearly

## Tests to add/update

### Repository/readiness tests

Add focused cases in `tests/test_materialized_plan_scheduler.py` and/or `tests/test_repository.py`:

1. Upstream task `SUCCEEDED`, upstream PatchSet `pending`, downstream task `CREATED`:
   - downstream is not selected by `select_ready_materialized_work_item_tasks()`;
   - direct dependency checks still report it blocked.
2. PatchSet status is `applied`, but project integration state does not include its ID:
   - downstream remains blocked.
3. Integration state contains `headCommit` and includes the upstream PatchSet ID in `appliedPatchSetIds`:
   - downstream becomes ready/selectable.
4. Non-materialized/generic task dependencies keep the old `upstream.status == SUCCEEDED` behavior.

### Direct child/start guard tests

Cover:

- `TaskRepository.list_unsatisfied_task_dependencies(downstream_task_id)`.
- `TaskRepository.prepare_work_item_plan_child_task_start(...)`.
- Any existing task-start service path that depends on repository unsatisfied dependencies.

Expected: downstream cannot start until upstream PatchSets are in persisted integration state.

### Service-scheduler continuation tests

Add/update tests around `continue_work_item_plan_execution_run()`:

1. Last batch succeeded, pending PatchSet, `temporal_client=None`:
   - no downstream task starts;
   - result reason indicates batch integration is required;
   - execution run remains non-terminal.
2. Last batch succeeded, fake Temporal client returns Integration Arbiter `passed`, and test persists integration state:
   - downstream wave is then started.
3. Integration Arbiter returns blocked/missing PatchSets:
   - no downstream task starts;
   - execution run becomes blocked with an integration-specific error.
4. Integration Arbiter returns failed/non-passed:
   - no downstream task starts;
   - execution run becomes failed.

### Parent workflow regression

Update `tests/test_worker_runtime.py` if needed to assert `WorkItemPlanExecutionWorkflow.run()` continues to start `IntegrationArbiterWorkflow` after each selected batch with:

- `require_patch_sets_for_task_ids=True`
- `persist_integration_state=True`
- `mark_work_item_completed=False`

## Verification

Run targeted tests first:

```bash
python -m pytest tests/test_materialized_plan_scheduler.py
python -m pytest tests/test_repository.py
python -m pytest tests/test_temporal_activities.py tests/test_worker_runtime.py
python -m pytest tests/test_reconciler.py
```

Then run the relevant end-to-end scenario against the app:

1. Create/materialize a multi-wave WorkItem that produces PatchSets.
2. Start execution.
3. Confirm wave N completes and Integration Arbiter runs before wave N+1 starts.
4. Confirm downstream task `WORKTREE_CREATED.base_commit` is the persisted integration `headCommit`, not the original target HEAD.
5. Confirm target repo receives integrated changes only after Integration Arbiter delivery succeeds.

## Risk controls

- Keep the Temporal parent workflow as the canonical model and align service-scheduler behavior to it.
- Base readiness on persisted integration state, not transient PatchSet status.
- Scope new dependency semantics to materialized WorkItem plan dependencies so unrelated task dependencies do not change.
- When a continuation cannot safely run integration because it lacks a Temporal client, block/park rather than start downstream work.

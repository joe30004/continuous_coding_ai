# Plan: Enforce Wave-by-Wave Integration Before Downstream WorkItem Tasks

## Context

A WorkItem can be materialized into multiple wave/batch tasks. Today, some user-facing execution paths start ready materialized tasks directly. Those task workflows create isolated worktrees from the target repo default branch (for example `master`), produce pending `PATCH_SET`s, but do not necessarily run `IntegrationArbiterWorkflow` before downstream waves start. As a result, Wave N+1 can develop from the default branch instead of Wave N's integrated result, and the target repo may remain unchanged even though several tasks are marked succeeded.

The intended scheme A behavior is: after each wave/batch completes, apply and deliver that batch's PatchSets through Integration Arbiter, persist the integration state, and only then allow downstream waves to start.

The codebase already contains the main orchestration for this in `WorkItemPlanExecutionWorkflow`; the fix is to route WorkItem-level execution through that path and harden lower-level direct-start paths so they cannot bypass the integration barrier.

## Recommended Approach

### 1. Use the existing parent execution workflow as the canonical WorkItem run path

Modify `app/api/routes_legacy.py`:

- Reuse `_start_work_item_plan_execution_workflow(...)` for all user-facing WorkItem plan execution starts.
- In `materialize_project_work_item_plan`, keep `repository.materialize_work_item_plan(...)` as-is, but change `request.auto_start` behavior:
  - Stop calling `start_ready_materialized_work_item_tasks(...)` directly.
  - Instead call `_start_work_item_plan_execution_workflow(...)` with `mode=WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT`, `max_parallel=request.max_parallel`, and `force_restart=False`.
  - Return the execution in the existing `MaterializeWorkItemPlanResponse.execution` field.
  - Keep `autoStartError` for the case where materialization succeeds but Temporal parent execution startup fails.
  - Leave `autoStartResult` present for wire compatibility, but do not rely on it for this path.

Why: `app/temporal_app/workflows.py` already has `WorkItemPlanExecutionWorkflow.run`, which selects a ready batch, starts child `TaskWorkflow`s, waits for them, then starts `IntegrationArbiterWorkflow` with:

- `scope: "work_item_plan_batch"`
- `producing_task_ids: selected`
- `require_patch_sets_for_task_ids: True`
- `persist_integration_state: True`
- `mark_work_item_completed: False`

It blocks/fails if integration does not pass before the next batch is selected.

### 2. Make `/execution/start-ready` a dry-run/preflight endpoint, not a real start path

Modify `app/api/routes_legacy.py`:

- For `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start-ready`:
  - If `dryRun` is true, keep the existing `start_ready_materialized_work_item_tasks(..., dry_run=True)` behavior.
  - If `dryRun` is false, reject with a clear `409` or `400` explaining that real WorkItem execution must use `/execution/start`.

This keeps readiness diagnostics while preventing direct task starts from bypassing parent workflow batch integration.

### 3. Update the UI to start the parent execution workflow

Modify `app/static/ui/app.js`:

- In the materialize action:
  - Continue sending `autoStart` and `maxParallel`.
  - If the response contains `execution`, show a success message for the WorkItem execution workflow instead of reporting `autoStartResult.startedTaskIds`.
  - If `autoStartError` exists, tell the user to manually start the execution workflow, not ready tasks.

- In `startSelectedWorkItemPlanReadyTasks({ dryRun })`:
  - Keep dry-run calls to `/execution/start-ready`.
  - For non-dry-run, call `/execution/start` with `{ mode: "temporal_parent_workflow", maxParallel }` if a max parallel value is available.
  - Show execution-level feedback using `workflowId`, `executionRunId`, or status.

- Update copy in the materialized tasks panel:
  - “预检可启动任务” → “预检可执行批次” or equivalent.
  - “启动 Ready 任务” → “启动执行工作流”.
  - Explain that the execution workflow runs each ready batch and integrates PatchSets before downstream batches.

### 4. Add a defensive integration barrier for lower-level/direct starts

Modify `app/services/materialized_dag_scheduler.py` and reuse repository helpers from `app/db/repository.py`.

The parent workflow should be the normal path, but direct APIs/reconciler/service-scheduler code still exists. Add a safety barrier in `select_ready_materialized_work_item_tasks(...)` so later-wave tasks cannot start if earlier PatchSet-producing work is succeeded but not integrated.

Use existing mechanisms where possible:

- `repository.are_task_patch_sets_integrated(work_item_id, plan_id, task_ids)`
- `MaterializedPlanTaskReadinessRecord.unintegrated_dependencies`
- existing blocked reason `REASON_UPSTREAM_INTEGRATION_PENDING`

Implementation detail:

- Before selecting a candidate task, identify earlier-wave or explicit upstream tasks that are succeeded and require PatchSet integration.
- If any such upstream producer is not integrated, return the candidate as blocked with `REASON_UPSTREAM_INTEGRATION_PENDING` rather than starting it.
- Preserve dry-run behavior: dry-run should report the block without mutating tasks.

This is a backstop for legacy/internal direct starts, not a replacement for the parent workflow.

### 5. Preserve and document service-scheduler behavior

Keep `start_ready_materialized_work_item_tasks(...)` for:

- readiness dry-runs,
- tests,
- legacy/internal service-scheduler paths,
- reconciler continuation logic.

Do not remove existing safeguards:

- `repository.is_work_item_plan_parent_execution_active(...)` should continue to make direct non-dry-run starts fail while a parent execution controls the plan.
- Reconciler should continue skipping active parent executions.

If needed, add comments near the direct-start endpoint/function that user-facing WorkItem wave execution should use `/execution/start`.

## Critical Files

- `app/api/routes_legacy.py`
  - Change materialize `autoStart` to start parent execution.
  - Restrict `/execution/start-ready` to dry-run or redirect semantics.

- `app/static/ui/app.js`
  - Change non-dry-run WorkItem execution UI to call `/execution/start`.
  - Update messages and button text.

- `app/services/materialized_dag_scheduler.py`
  - Add defensive integration-pending barrier for direct starts.

- `app/db/repository.py`
  - Reuse existing `are_task_patch_sets_integrated(...)` and readiness data; only modify if helper extraction is necessary.

- `app/api/schemas.py`
  - Likely no required schema change because `MaterializeWorkItemPlanResponse.execution` and `WorkItemPlanExecutionRunResponse` already exist. Only update comments/aliases if implementation reveals a need.

## Verification Plan

### Targeted tests

Add/update tests in `tests/test_api_tasks.py`:

1. `test_materialize_auto_start_starts_parent_execution_workflow`
   - Use `RecordingTemporalClient`.
   - Materialize with `autoStart: true`.
   - Assert response contains `execution`.
   - Assert Temporal started `WorkItemPlanExecutionWorkflow.run`.
   - Assert it did not directly start individual `TaskWorkflow.run` through the API path.

2. `test_start_ready_dry_run_still_reports_readiness_without_starting_workflows`
   - Materialize without auto-start.
   - Call `/execution/start-ready` with `{ "dryRun": true }`.
   - Assert readiness response and no Temporal workflow starts.

3. `test_start_ready_non_dry_run_rejected_or_points_to_execution_start`
   - Call `/execution/start-ready` without dry-run.
   - Assert the endpoint refuses direct starting and tells callers to use `/execution/start`.

4. `test_execution_start_starts_parent_workflow_for_materialized_plan`
   - Call `/execution/start`.
   - Assert response mode is `temporal_parent_workflow` and `RecordingTemporalClient` starts `WorkItemPlanExecutionWorkflow.run`.

Add/update tests in `tests/test_materialized_plan_scheduler.py`:

- Confirm direct non-parent selection/start blocks downstream candidates with `upstream_integration_pending` when earlier wave PatchSets are not integrated.
- Confirm the same candidate becomes startable after integration state records `headCommit` and `appliedPatchSetIds`.
- Confirm dry-run reports the integration-pending block without mutating tasks.

Existing tests to keep passing:

- `tests/test_temporal_activities.py`
  - Batch integration continuation and integration state tests.
- `tests/test_execution_run_retry_cancel.py`
  - Parent workflow retry/cancel behavior.
- `tests/test_worker_runtime.py`
  - Worker registration for `WorkItemPlanExecutionWorkflow`, `IntegrationArbiterWorkflow`, and activities.

### Manual/UI verification

1. Start the app using the project run workflow.
2. Create or use a WorkItem with multiple waves.
3. Materialize with auto-start enabled.
4. Confirm the UI shows an execution workflow/run, not just “started ready tasks”.
5. Confirm after Wave 1 succeeds:
   - an integration run is created,
   - patch apply attempts are recorded,
   - target repo receives delivered files if verification/delivery passes,
   - Wave 2 starts only after integration passes.
6. Confirm dry-run still shows which batch would be executable without starting tasks.
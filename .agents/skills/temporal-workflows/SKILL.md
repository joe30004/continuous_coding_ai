---
name: temporal-workflows
description: Implements deterministic Temporal workflows and idempotent activities with resource locks, human gates, bounded retries, child-workflow orchestration, and recovery. Use when asked to add or repair worker orchestration in `app/temporal_app/`, worker registration, or related execution services. Do NOT use for pure `requirement_planning/core/` changes, ordinary FastAPI routes, or the separate YAML graph definitions under `app/workflows/`.
---
# temporal-workflows

## Critical

- Keep code in `app/temporal_app/workflows.py` deterministic orchestration only. Do not import `TaskRepository`, FastAPI, filesystem, subprocess, git, network clients, clocks, random values, UUID generation, or Anthropic/runtime adapters into workflow code. Put those side effects in `app/temporal_app/activities.py`, `app/temporal_app/project_agent_activities.py`, or an existing service.
- Use Temporal APIs for workflow metadata, waiting, activities, signals, child workflows, and cancellation. Read identifiers from `workflow.info()`; do not manufacture run IDs or timestamps.
- Preserve existing workflow activity order and branching because replay depends on them. Use stable child IDs and deterministic ordering: task children use `task-{task_id}` and integration children use `{workflow_id}-integration-batch-{batch_index}`.
- Every `workflow.execute_activity(...)` call must specify both `start_to_close_timeout` and an explicit retry policy. Use the existing constants and policies rather than inventing unbounded retries:
  - `SHORT_ACTIVITY_TIMEOUT = timedelta(seconds=30)` with `SHORT_RETRY = RetryPolicy(maximum_attempts=5)`.
  - `GRAPH_ACTIVITY_TIMEOUT = timedelta(minutes=12)` with `GRAPH_RETRY = RetryPolicy(maximum_attempts=3)`.
  - `PROJECT_AGENT_ACTIVITY_TIMEOUT = timedelta(minutes=2)`.
  - `PLAN_EXECUTION_ACTIVITY_TIMEOUT = timedelta(minutes=2)`.
  - `INTEGRATION_ACTIVITY_TIMEOUT = timedelta(minutes=5)`.
- Activity implementations must tolerate retries. Make durable writes idempotent using repository state and existing idempotency keys; never create duplicate approvals, events, outbox records, or repair tasks when Temporal retries an activity.
- Resource locks, human gates, spec freeze, patch queues, integration sequencing, and worktree isolation are behavioral contracts. Do not bypass them to make a workflow “continue.”
- Do not confuse Temporal workflows in `app/temporal_app/workflows.py` with the separate declarative YAML workflow system in `app/workflows/defaults/` and `app/workflows/validator.py`.
- Use disposable SQLite databases in tests (`tmp_path / "test_task_manager.db"`). Never delete `task_manager.db`, `*.db-wal`, or `*.db-shm`.

## Instructions

1. **Classify the change and map the existing flow.**
   - For Temporal orchestration, inspect `app/temporal_app/workflows.py`, `app/temporal_app/activities.py`, `app/temporal_app/worker.py`, and the relevant service (`app/services/execution_run_continuation.py`, `app/services/work_item_plan_execution_starter.py`, `app/services/recovery_protocol.py`, or `app/services/reconciler.py`).
   - For declarative workflows, stop and use the YAML validator patterns in `app/workflows/validator.py` instead.
   - Identify whether the change affects `TaskWorkflow`, `WorkItemPlanExecutionWorkflow`, `IntegrationArbiterWorkflow`, or `ProjectAgentWorkflow`, and identify the activity registration and tests it touches.
   - Verify the target is orchestration work under `app/temporal_app/` before proceeding to Step 2. This step uses the user’s requested behavior as input.

2. **Choose the correct workflow/activity boundary.**
   - Add or change only deterministic orchestration in `app/temporal_app/workflows.py`, using this import surface unless an existing deterministic helper is required:
     ```python
     import asyncio
     from datetime import timedelta

     from temporalio import workflow
     from temporalio.common import RetryPolicy
     from temporalio.exceptions import CancelledError as TemporalCancelledError
     ```
   - Add database, filesystem, subprocess, git, network, clock, or agent behavior to an `@activity.defn` function in `app/temporal_app/activities.py` or `app/temporal_app/project_agent_activities.py`.
   - Pass serializable inputs and outputs (strings, numbers, booleans, lists, and dictionaries). Keep workflow iteration order stable and avoid mutable global state.
   - Verify the workflow module remains free of side effects and nondeterministic APIs before proceeding to Step 3. This step uses the flow map from Step 1.

3. **Implement workflow entrypoints and signals using project conventions.**
   - Define classes with `@workflow.defn` and entrypoints with `@workflow.run`.
   - Use `@workflow.signal` for external decisions or cancellation. Existing signals include `TaskWorkflow.submit_human_gate_decision`, `WorkItemPlanExecutionWorkflow.cancel`, `IntegrationArbiterWorkflow.cancel`, and Project Agent wake/enabled/backlog signals. There are no existing query or update handlers; do not add one unless the API contract requires it.
   - For a task lifecycle, preserve the established sequence: `mark_task_running` → `plan_task_execution` → `acquire_code_write_lock` → graph or pipeline execution → finalization → human-gate resolution/resume → lock release.
   - For plan execution, select a ready deterministic batch, start `TaskWorkflow` children, use `asyncio.gather` for that selected batch, record child start/completion, run `IntegrationArbiterWorkflow`, and schedule downstream work only after integration passes.
   - For long waits, use `workflow.wait_condition`, not `asyncio.sleep`. During a human-gate wait, heartbeat held code locks at the configured interval (clamped to 10–3600 seconds); preserve the default hold strategy.
   - Verify all signals mutate only workflow-local state and all child IDs are stable before proceeding to Step 4. This step uses the boundary decision from Step 2.

4. **Add activities with idempotent persistence and explicit locking behavior.**
   - Decorate new activity functions with `@activity.defn`; activity decorators do not carry retry/timeout configuration in this project.
   - Follow existing activity naming and repository patterns, such as `mark_task_running`, `plan_task_execution`, `acquire_code_write_lock`, `heartbeat_code_write_lock`, `release_code_write_lock`, `resolve_human_gate_decision`, `finalize_task`, and `resume_task_graph_after_human_gate`.
   - Derive capability and affected-path locks during planning. Acquire locks in sorted order, return structured blocker information on conflict, and roll back every lock already acquired if a later acquisition conflicts or fails. Non-code tasks should no-op for code-write locking.
   - Heartbeat locks throughout graph execution and human approval waits. Release locks in the workflow’s `finally` path with a reason such as `completed`, `blocked_by_resource_lock`, `human_gate_stopped`, `cancelled`, or `failed`.
   - Make approval creation, completion, events, outbox acknowledgements, and repair-task materialization retry-safe. Reuse persisted `approval_request_id` and repository idempotency keys.
   - Verify a retried activity produces the same durable result without duplicate records before proceeding to Step 5. This step uses the workflow call plan from Step 3.

5. **Handle cancellation, failure, blocking, and recovery explicitly.**
   - In `TaskWorkflow`, catch both `asyncio.CancelledError` and `TemporalCancelledError`, call `mark_task_cancelled`, and re-raise. For other exceptions, call `mark_task_failed` and re-raise. Always release acquired locks in `finally`.
   - In parent execution workflows, distinguish completed, failed, blocked, cancelling, and cancelled states. Do not treat “no ready tasks” as success.
   - Do not start downstream tasks while a human approval is pending, an upstream integration is unresolved, a resource lock is active, or a batch integration has not passed.
   - Use `app/services/execution_run_continuation.py` for service-scheduler continuation and `app/services/recovery_protocol.py` for durable recovery. Preserve pending workflow-start outbox records; recover them idempotently rather than deleting tasks.
   - Preserve retry semantics: failed-only retry excludes succeeded tasks; cancellation prevents downstream continuation; reconciler recovery releases locks held by terminal tasks, expires stale locks, and requeues blocked backlog work.
   - Verify every exceptional path leaves a durable status/event and no leaked lock before proceeding to Step 6. This step uses the persistence behavior from Step 4.

6. **Register new workflows and activities in the worker.**
   - Update `app/temporal_app/worker.py` imports and the `Worker(...)` constructor. The current workflow list is exactly:
     ```python
     workflows=[
         TaskWorkflow,
         ProjectAgentWorkflow,
         WorkItemPlanExecutionWorkflow,
         IntegrationArbiterWorkflow,
     ]
     ```
   - Add every new `@activity.defn` function to the registered activities list. The current worker registers 65 activities; update the exact registration assertion and any retained diagnostics count in `tests/test_worker_runtime.py` when the list changes.
   - Preserve `settings.temporal_task_queue`, worker heartbeat, reconciler background task startup, runtime component states (`OK`, `STOPPED`, `FAILED`), and `finally` cancellation/await of background tasks.
   - Verify the worker can import and register the new symbols before proceeding to Step 7. This step uses the symbols added in Steps 3–4.

7. **Add focused tests beside the affected behavior.**
   - Use `tests/conftest.py`’s disposable `tmp_path / "test_task_manager.db"` fixture and initialize the schema before each test. For activity tests, follow `tests/test_temporal_activities.py` and patch `activities.TaskRepository` with `TaskRepository(sqlite_path)` via the existing `patch_activity_repository` helper.
   - Test workflow/activity outcomes directly with async calls and inspect repository state and events. Cover success, retry/idempotency, cancellation, failure, lock conflict and rollback, human-gate pending/approve/stop, and downstream continuation.
   - For scheduler changes, follow the recording Temporal client in `tests/test_materialized_plan_scheduler.py`, which captures `start_workflow` arguments and returns a fake handle with `run_id = "fake-run-id"`.
   - For recovery, extend `tests/test_resource_lock_recovery.py`, `tests/test_recovery_protocol.py`, or `tests/test_execution_run_retry_cancel.py` as appropriate. Verify stale/terminal lock recovery, pending outbox recovery, failed-only retry, and cancellation behavior.
   - For worker registration, update `tests/test_worker_runtime.py` to assert the complete workflow and activity registration lists.
   - Verify focused tests pass before proceeding to Step 8. This step uses the changed files and behavior from Steps 3–6.

8. **Run project validation and report accurately.**
   - Run focused tests first:
     ```powershell
     python -m pytest tests/test_temporal_activities.py tests/test_worker_runtime.py tests/test_resource_lock_recovery.py tests/test_recovery_protocol.py tests/test_execution_run_retry_cancel.py tests/test_materialized_plan_scheduler.py tests/test_project_agent_activities.py
     ```
   - Then run the required checks:
     ```powershell
     python -m ruff check app tests requirement_planning scripts
     python -m pytest -q
     python -m compileall app tests requirement_planning
     python scripts/smoke_check.py --expect degraded
     ```
   - For live Temporal verification, start `temporal server start-dev`, run `python -m app.temporal_app.worker`, and use `uvicorn app.main:app --reload`; do not claim this check ran unless it actually did.
   - Verify the final report names changed files, commands run, failures, skipped checks, and remaining risks. This step uses all prior validation results.

## Examples

### Example: add a retry-safe human-gated task step

**User says:** “Add approval before a high-risk task resumes and make retries safe.”

**Actions taken:**

1. Inspect `TaskWorkflow` in `app/temporal_app/workflows.py` and the existing `finalize_task`, `resolve_human_gate_decision`, and `resume_task_graph_after_human_gate` activities.
2. Add only workflow-local signal state with `@workflow.signal`; wait with `workflow.wait_condition` and heartbeat `heartbeat_code_write_lock` during the wait.
3. In `app/temporal_app/activities.py`, persist or reuse the existing `approval_request_id`, set `WAITING_FOR_APPROVAL`, and use repository idempotency keys so activity retries do not create duplicate approvals or events.
4. Keep lock release in `finally`; approving resumes the persisted workflow run, while a stopping decision marks the task as needing human action and releases the lock with `human_gate_stopped`.
5. Extend `tests/test_temporal_activities.py` for duplicate-finalize, auto-policy, pending approval, approval, stop, and resume cases, using the disposable `tmp_path` database.
6. Run the focused Temporal tests, Ruff, full pytest, compileall, and the appropriate smoke check.

**Result:** A deterministic workflow waits on a signal, long waits retain lock ownership safely, retries reuse the same approval, and downstream execution cannot begin before approval.

### Example: add a plan-execution activity

**User says:** “Record child task completion for a plan batch.”

**Actions taken:** Add an `@activity.defn` activity in `app/temporal_app/activities.py`, call it from `WorkItemPlanExecutionWorkflow` with `PLAN_EXECUTION_ACTIVITY_TIMEOUT` and `SHORT_RETRY`, register it in `app/temporal_app/worker.py`, and update `tests/test_worker_runtime.py` plus parent workflow tests for completed/failed/blocked child outcomes.

**Result:** The parent workflow records deterministic child outcomes and makes the next batch eligible only after integration succeeds.

## Common Issues

- **`Workflow is not deterministic` or replay mismatch:** Remove database, filesystem, network, subprocess, `datetime.now()`, `time`, random, UUID, or external-agent calls from `app/temporal_app/workflows.py`. Move the operation into an activity and pass a serializable result back.
- **`Activity ... is not registered` or worker starts without the new activity:** Import the activity in `app/temporal_app/worker.py`, add it to `Worker(..., activities=[...])`, then update the exact registration assertions in `tests/test_worker_runtime.py`.
- **`Activity task timed out`:** Add `start_to_close_timeout` to every `workflow.execute_activity` call. Use the existing 30-second, 2-minute, 5-minute, or dynamic 1–3600-second graph timeout instead of an unbounded call.
- **Duplicate approval requests/events after retry:** Make the activity read existing repository state first and reuse the persisted `approval_request_id` and idempotency key. Match the idempotent finalize patterns in `tests/test_temporal_activities.py`.
- **`Task blocked by resource lock` or unexpected lock conflict:** Acquire sorted capability/path locks, return structured blocker data, and roll back partial acquisitions. Check `tests/test_temporal_activities.py` lock-conflict and rollback cases.
- **Locks remain after cancellation or failure:** Catch both `asyncio.CancelledError` and `TemporalCancelledError`, persist cancellation/failure, re-raise cancellation, and release all acquired locks in `finally`.
- **Human approval wait causes expired locks:** Use `workflow.wait_condition` with periodic timeout and call `heartbeat_code_write_lock`; clamp the configured interval to 10–3600 seconds and preserve the configured TTL.
- **Downstream tasks start before integration:** Keep `IntegrationArbiterWorkflow` after each successful deterministic batch and do not select the next batch until integration returns `passed`; otherwise persist blocked/failed execution state.
- **`WorkflowAlreadyStartedError`:** Treat the existing workflow as the durable owner. In the starter/recovery service, acknowledge the outbox or return the existing execution rather than creating a second workflow.
- **Worker background loop stops after a reconciler error:** Isolate reconciler/heartbeat exceptions, record `FAILED` runtime state, and keep the loop alive according to `app/temporal_app/worker.py` patterns.
- **Tests modify the real database:** Replace the database path with the `tmp_path` fixture from `tests/conftest.py`; never use `task_manager.db` or its WAL/SHM files in tests.
- **YAML validation failures such as duplicate phases, missing dependencies, cycles, or invalid permissions:** This is the declarative workflow system, not Temporal orchestration. Validate and fix the YAML through `app/workflows/validator.py`; do not add YAML concerns to `app/temporal_app/workflows.py`.
# State machines

This document is the Phase 04 contract for retry, cancel, and recovery behavior. Keep it aligned with the constants and persistence helpers in `app/db/repository.py`.

## Task

### States

- `CREATED`: task exists but has no active workflow start.
- `QUEUED`: a workflow start has been prepared/acked or the task is waiting to run.
- `RUNNING`: the workflow/activity is actively executing.
- `SUCCEEDED`: terminal success.
- `FAILED`: terminal failure for the current attempt.
- `RETRY_LATER`: workflow start or execution failed in a retryable way.
- `NEEDS_HUMAN`: execution requires human input before it can proceed.
- `WAITING_FOR_APPROVAL`: execution is blocked on an approval request/human gate.
- `BLOCKED_BY_RESOURCE_LOCK`: execution could not acquire a required resource lock.
- `DEAD_LETTER`: terminal unrecoverable failure after retry budget is exhausted.
- `CANCELLED`: terminal cancellation.

### Allowed transitions

- `CREATED` -> `QUEUED`: `prepare_task_start` / `enqueue_existing_task_workflow_start`.
- `QUEUED` -> `RUNNING`: `mark_task_running` activity.
- `RUNNING` -> `SUCCEEDED`: `finalize_task` activity or Temporal terminal reconciliation.
- `QUEUED|RUNNING` -> `FAILED|RETRY_LATER|DEAD_LETTER`: task activity failure or workflow-start outbox failure repair.
- `RUNNING` -> `NEEDS_HUMAN|WAITING_FOR_APPROVAL|BLOCKED_BY_RESOURCE_LOCK`: human gate or resource-lock activity.
- `QUEUED|RUNNING|WAITING_FOR_APPROVAL|BLOCKED_BY_RESOURCE_LOCK` -> `CANCELLED`: API cancel, Temporal cancellation, or terminal reconciliation.
- `FAILED|RETRY_LATER|BLOCKED_BY_RESOURCE_LOCK` -> `CREATED`: materialized task retry.

### Triggers and idempotency

- Start trigger: `POST /tasks/{task_id}/start`, materialized schedulers, or recover-start.
- Retry trigger: `POST /projects/{project_id}/work-items/{work_item_id}/tasks/{task_id}/retry`.
- Cancel trigger: `POST /tasks/{task_id}/cancel`.
- Recovery trigger: `POST /tasks/{task_id}/recover-start` or reconciler outbox drain.
- Workflow start idempotency keys:
  - `workflow-start-requested:{task_id}:{workflow_id}`
  - `workflow-started:{task_id}:{workflow_id}`
  - `workflow-start-failed:{task_id}:retry|final`
  - `workflow-already-started:{task_id}:{workflow_id}`
- Cancel idempotency key: `task-cancelled:{task_id}`.
- Retry events are repeatable per legitimate retry and include actor/work-item context.

### Retry semantics

A single task retry reuses the same task id, clears `workflow_id` and `workflow_run_id`, deletes pending workflow start outbox rows, and preserves historical events, artifacts, and workflow runs. Dependencies and Spec Freeze gates must still be satisfied before the task can be restarted.

### Failure recovery

- DB queued but Temporal not started: `workflow_start_outbox` remains `PENDING` or stale `STARTING`; the reconciler claims it and starts Temporal.
- Temporal started but DB ack failed: deterministic workflow id causes `WorkflowAlreadyStartedError`; recover by describing Temporal, then acking the outbox with the recovered run id.
- Temporal terminal but DB stale: active workflow-run reconciliation describes Temporal and updates the task/workflow run terminal state.

### Terminal states

`SUCCEEDED`, `FAILED`, `DEAD_LETTER`, and `CANCELLED` are terminal for the current attempt. Retry creates a new start for the same materialized task id only from allowed retry states.

## WorkflowRun

### States

WorkflowRun states mirror task execution states: `QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `RETRY_LATER`, `CANCELLED`, and `DEAD_LETTER`.

### Allowed transitions

- Created/updated by `prepare_task_start` with deterministic Temporal workflow id `task-{task_id}`.
- `QUEUED` -> `RUNNING`: `mark_task_running`.
- Active -> terminal: task finalization, cancellation, workflow-start failure repair, or Temporal terminal reconciliation.

### Triggers and idempotency

- `prepare_task_start` creates/reuses a non-terminal WorkflowRun.
- `ack_workflow_start_outbox` persists Temporal workflow/run ids idempotently.
- `set_workflow_run_temporal_metadata` fills missing Temporal metadata without overwriting existing run ids.
- Temporal terminal reconciliation uses `temporal-terminal:{workflow_run.id}:{status}`.

### Failure recovery

WorkflowRun recovery depends on the deterministic workflow id and Temporal `describe()`: if `start_workflow` reports already-started, the system recovers `result_run_id`, `run_id`, `first_execution_run_id`, or nested `execution.run_id` and stores it locally.

### Terminal states

`SUCCEEDED`, `FAILED`, `CANCELLED`, and `DEAD_LETTER` are terminal.

## WorkItemPlanExecutionRun

### States

- `running`: execution run is selecting/starting/observing selected tasks.
- `completed`: selected set completed successfully.
- `failed`: selected set failed before any selected success.
- `partial_failed`: selected set has both succeeded and failed tasks.
- `blocked`: execution cannot progress because selected work is blocked.
- `cancelling`: cancellation has been requested and downstream starts must be blocked.
- `cancelled`: terminal cancellation.

### Allowed transitions

- not present -> `running`: bulk start, Temporal parent start, or service-scheduler start.
- `running` -> `completed|failed|partial_failed|blocked`: workflow/activity/continuation snapshot finalization.
- `running|blocked` -> `cancelling` -> `cancelled`: cancel API or workflow signal.
- terminal failed/partial/blocked -> new `running` attempt: execution retry with `force_new_attempt=True`.

### Triggers and idempotency

- Start/retry route: `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry`.
- Cancel route: `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/cancel`.
- Continue/recovery route: `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/continue` and reconciler missed-trigger recovery.
- Temporal parent retry workflow id: `work-item-plan-exec-{work_item_id}-{plan_id}-attempt-{next_attempt}`.
- Service scheduler continuation events use `materialized-continuation:{task_id}:{started_ids_or_none}`.

### Retry semantics

`failedOnly=true` retries failed tasks plus recoverable blocked tasks, never succeeded tasks. `failedOnly=false` retries the selected set except already succeeded tasks. A retry creates a new execution attempt; succeeded task history remains intact and must not be restarted.

### Cancel semantics

`cancelling` is an observable active-ish state but it is not startable/continuable. Continuation, scheduler, and Temporal parent workflow paths must not start downstream work after cancellation is requested. Running child task workflows are cancelled best-effort, and repository task cancellation releases active resource locks.

### Failure recovery

- Service scheduler: active `running|blocked` execution runs are scanned by the reconciler and continued idempotently.
- Temporal parent: local metadata can be repaired from Temporal describe when workflow ids/runs already exist.
- Duplicate continuation is safe because task start preparation only starts startable tasks with no workflow id.

### Terminal states

`completed`, `failed`, `partial_failed`, and `cancelled` are terminal. `blocked` can be continued or retried after the blocker is removed.

## ResourceLock

### States

- `ACTIVE`: lock is currently held.
- `RELEASED`: holder completed/cancelled or reconciler released a terminal holder lock.
- `EXPIRED`: TTL elapsed without heartbeat and reconciler reclaimed it.

### Allowed transitions

- absent -> `ACTIVE`: lock acquisition activity/repository helper.
- `ACTIVE` -> `RELEASED`: workflow finally, task cancel, explicit release, or terminal-holder reconciliation.
- `ACTIVE` -> `EXPIRED`: TTL reconciliation.

### Triggers and idempotency

- Acquire/heartbeat/release activities: `acquire_code_write_lock`, `heartbeat_code_write_lock`, `release_code_write_lock`.
- TTL recovery event key: `resource-lock-expired:{lock.id}`.
- Terminal-holder recovery event key: `resource-lock-holder-terminal:{lock.id}`.

### Failure recovery

Workflow finally blocks and task cancellation release locks in the normal path. If a worker crashes after the holder reaches terminal state but before releasing, the reconciler releases active locks whose `task_id` points to a terminal task. If heartbeat stops before terminal state is observed, TTL expiry marks the lock `EXPIRED`. Both recovery paths requeue unblocked resource-lock backlog items for affected projects.

### Terminal states

`RELEASED` and `EXPIRED` are terminal for a lock record.

## ApprovalRequest / HumanGate

### States

Approval and human-gate flows are represented by approval records and task statuses. The effective states are pending, approved, rejected/changes-requested, and expired.

### Allowed transitions

- Task/workflow detects a gate -> `WAITING_FOR_APPROVAL` or `NEEDS_HUMAN`.
- Human approval -> gate satisfied; task/execution continuation may proceed.
- Rejection/expiry -> task or plan remains blocked or transitions to failure according to the caller policy.

### Triggers and idempotency

- Approval routes and activities create/update approval records.
- Task/execution continuation must re-read current gate state rather than assuming an in-memory decision.

### Failure recovery

Recovery is read-model driven: after restart, tasks in `WAITING_FOR_APPROVAL` remain blocked until the approval record is resolved; continuation checks the persisted gate state.

### Terminal states

Approved, rejected/changes-requested, and expired are terminal for an approval request. The owning task/execution may still require retry or continuation.

## Backlog / Workflow start outbox

### Backlog states

Backlog states mirror scheduling progress: created/queued/running/succeeded/failed/retry-later/blocked/cancelled/dead-letter depending on task and scheduler outcome.

### Workflow start outbox states

- `PENDING`: DB has prepared a workflow start, Temporal may not have been called.
- `STARTING`: a worker/reconciler claimed the start intent.
- `ACKED`: Temporal start is confirmed or cancellation intentionally suppresses the start.
- `FAILED`: start failed and may be retried until max attempts.

### Allowed transitions

- `PENDING` -> `STARTING`: `claim_workflow_start_outbox`.
- `STARTING` -> `ACKED`: `ack_workflow_start_outbox`.
- `STARTING` -> `FAILED`: `fail_workflow_start_outbox`.
- `FAILED` -> `STARTING`: retryable claim under max attempts.
- stale `STARTING` -> `STARTING`: lease reclamation.

### Triggers and idempotency

- Outbox is written by `prepare_task_start`.
- Ack/failure update task, workflow run, and backlog consistently.
- Idempotency keys are the workflow-start keys listed in the Task section.

### Failure recovery

Outbox is the source of truth for start recovery. Pending/stale/failed retryable rows are claimable after process restart. If Temporal already started, the reconciler recovers the run id by describe and marks the outbox `ACKED`.

### Terminal states

`ACKED` is terminal success/suppression; non-retryable `FAILED` is terminal failure for the start intent.

## PatchSet / IntegrationRun

### States

PatchSet and integration entities use their own domain statuses. IntegrationRun effective states include pending/running/blocked or paused-for-drift/verifying/passed/failed/cancelled. PatchSet effective states include generated/queued/applying/applied/failed/superseded or needs-repair depending on integration outcome.

### Allowed transitions

- Child task completion creates patch sets.
- Integration arbiter starts an integration run, acquires the integration lock, applies/verifies patch sets, and records pass/fail/repair outcomes.
- Cancel signal/API transitions active integration work to cancelled and releases the integration lock.
- Retry starts a new integration attempt when the previous run is terminal.

### Triggers and idempotency

- Integration start/retry/cancel routes in `app/api/routes.py`.
- Integration workflow signal `cancel(reason)` persists the reason and releases lock in `finally`.
- Patch apply attempt records provide idempotent application history.

### Failure recovery

Integration lock release happens in the normal `finally` path. API cancellation also releases the integration resource lock. Retry must force a new attempt and preserve previous patch/apply history for audit.

### Terminal states

Passed/completed, failed, cancelled, superseded, and repair-required terminal statuses end the current attempt. Retry creates a new attempt where supported.

---
name: temporal-workflows
description: Changes durable orchestration using `app/temporal_app/`, `app/services/`, and `app/workflows/defaults/`; use when the user says “add workflow,” “change Temporal,” “fix worker execution,” or needs runtime limits, idempotent activities, locks, human gates, child workflows, or recovery tests. Do NOT use for pure planning logic in `requirement_planning/` or changes unrelated to Temporal orchestration.
paths:
  - app/temporal_app/**/*.py
  - app/services/**/*.py
  - app/workflows/defaults/**/*.yaml
  - app/workflows/validator.py
  - tests/test_temporal_*.py
  - tests/test_workflow_*.py
  - tests/test_repository_*.py
---
# Temporal Workflows

## Critical

- Keep every function decorated with `@workflow.defn`, `@workflow.run`, or `@workflow.signal` deterministic. Workflow code must not perform database, filesystem, git, network, subprocess, wall-clock, random, or agent/Anthropic calls. Put those operations in `app/temporal_app/activities.py` or an `app/services/` function called by an activity.
- Preserve the existing workflow/activity boundary. Workflows coordinate named activities with `workflow.execute_activity(...)`; activities own side effects and repository access.
- Preserve retry and timeout limits. Use the existing constants and policies in `app/temporal_app/workflows.py`: `SHORT_ACTIVITY_TIMEOUT`, `GRAPH_ACTIVITY_TIMEOUT`, `PLAN_EXECUTION_ACTIVITY_TIMEOUT`, `INTEGRATION_ACTIVITY_TIMEOUT`, `SHORT_RETRY`, and `GRAPH_RETRY`. Do not introduce unbounded retries or ad hoc timeout values without a focused reason and test.
- Preserve resource-lock ownership. If a workflow acquires a code-write lock, heartbeat it during long graph work and human-gate waits, then release it in `finally` with a specific reason such as `completed`, `blocked_by_resource_lock`, `human_gate_stopped`, `cancelled`, or `failed`.
- Preserve human-gate behavior. Wait through a workflow signal, heartbeat locks while waiting, call `resolve_human_gate_decision`, and resume only through the existing resume activity. A rejected or stopped decision must not continue execution.
- Preserve recovery and idempotency. Use stable workflow IDs, outbox acknowledgement, repository idempotency keys, and “already started” handling. Retrying an activity must not duplicate task starts, events, locks, patch application, or integration state.
- Keep `app/workflows/defaults/` YAML compatible with `task-manager/v1`, `kind: Workflow`, `WorkflowDefinition`, and `validate_workflow(...)`. Respect declared filesystem, command, network, LLM, isolation, capability-lock, and human-gate permissions.
- Do not delete `task_manager.db`, `*.db-wal`, or `*.db-shm`. Tests must use disposable `tmp_path` databases.
- Do not reset, clean, push, merge, or publish without explicit approval.

## Instructions

1. **Map the orchestration flow before editing.**
   - Start with CodeGraph for the affected symbols and call path, especially `app/temporal_app/workflows.py`, `app/temporal_app/activities.py`, the relevant service, and related tests.
   - Inspect the existing workflow class before adding a new one. Current patterns include `TaskWorkflow`, `WorkItemPlanExecutionWorkflow`, and child `IntegrationArbiterWorkflow` orchestration.
   - Identify the activity names, repository methods, service entry points, workflow IDs, lock lifecycle, signals, and terminal statuses involved.
   - Verify the target workflow and activity are not already implemented before proceeding to Step 2. This step uses the user’s requested behavior and the CodeGraph call path as its output.

2. **Choose the correct boundary and stable identity.**
   - Add durable orchestration to `app/temporal_app/workflows.py` only when the work requires Temporal state, retries, signals, child workflows, or durable waiting.
   - Add side effects to `app/temporal_app/activities.py`; delegate domain behavior to the appropriate `app/services/` service rather than duplicating repository logic in the activity.
   - Use explicit string workflow IDs. Existing patterns include `task-{task_id}` for task children and `{workflow_id}-integration-batch-{batch_index}` for integration batches.
   - Pass structured dictionaries when an activity needs multiple related values. Existing payload keys include `project_id`, `work_item_id`, `plan_id`, `workflow_id`, `workflow_run_id`, `mode`, `failure_policy`, `max_parallel`, `force_new_attempt`, and `selected_task_ids`.
   - Verify the boundary keeps all nondeterministic work out of workflow code and that retries can identify the same logical operation before proceeding. This step uses the flow map from Step 1.

3. **Implement workflow coordination using existing idioms.**
   - Import and use `temporalio.workflow`, `asyncio`, `timedelta`, and `RetryPolicy` in the same style as `app/temporal_app/workflows.py`.
   - Use `await workflow.execute_activity("activity_name", ...)` with `start_to_close_timeout` and `retry_policy` on every activity call.
   - For a serial task pipeline, preserve the existing order: mark running → plan execution → acquire lock → run graph or pipeline steps → finalize → resolve any human gate → resume graph → return a terminal result.
   - For work-item execution, preserve the existing order: begin execution → select a ready batch → start child `TaskWorkflow` executions → record child completion → run integration child workflow → complete, block, cancel, or fail the execution.
   - Use `workflow.info().workflow_id` and `workflow.info().run_id` only for workflow metadata and stable payloads; do not use ordinary Python time or random values.
   - Catch `asyncio.CancelledError` and `TemporalCancelledError` separately from ordinary exceptions. Mark cancellation through `mark_task_cancelled`, mark failures through `mark_task_failed`, re-raise, and release locks in `finally`.
   - Verify every success, blocked, stopped, cancelled, and failed path returns or raises a deterministic, persisted terminal outcome before proceeding. This step uses the identity and boundary decisions from Step 2.

4. **Implement activities as retry-safe operations.**
   - Define activity functions in `app/temporal_app/activities.py` using the project’s existing Temporal activity registration/import conventions.
   - Obtain settings and repositories through the existing application patterns, and use `TaskRepository` for SQLite state. Do not open a new persistent database for tests.
   - Make write operations idempotent by checking current state before mutation, using existing outbox/state-transition methods, and persisting stable event idempotency keys. Recovery events use the pattern `recovery:task-recover-start:{task_id}:{workflow_id}`.
   - For workflow starts, use the existing outbox flow: read the task and workflow-start outbox, reject materialized-task starts controlled by `WorkItemPlanExecutionWorkflow`, start with the stable workflow ID, handle `WorkflowAlreadyStartedError`, discover the existing run ID when possible, and acknowledge the outbox.
   - For lock activities, use the configured runtime values rather than hard-coded policy: `resource_lock_ttl_seconds`, `resource_lock_heartbeat_interval_seconds`, and the capability/path lock rules from `app/platform_nodes/runtime_limits.py` and workflow isolation data.
   - Keep activity results JSON-compatible and explicit. Existing results expose fields such as `status`, `normalized_status`, `reason`, `workflow_id`, `workflow_run_id`, `execution`, `child_results`, and `error`.
   - Verify a simulated retry or duplicate invocation leaves one logical state transition, one effective lock owner, and no duplicate event before proceeding. This step uses the workflow call list from Step 3.

5. **Apply runtime limits, locks, and gates from configuration.**
   - Read limits through `resolve_runtime_limits()` or the relevant existing configuration service; do not bypass `runtime_limits.yaml` fallback behavior.
   - Keep runtime values within the project bounds: `MIN_RUNTIME_LIMIT_SECONDS = 1`, `MAX_RUNTIME_LIMIT_SECONDS = 3600`. Graph timeout fallback is `GRAPH_ACTIVITY_TIMEOUT`; lock heartbeat values are clamped to 10–3600 seconds.
   - Preserve configured concurrency and lock defaults: three running tasks per project, two per work item, one code task per project, and the configured resource-lock TTL and heartbeat interval.
   - For human gates, retain the signal map keyed by `approval_request_id`; wait with `workflow.wait_condition(...)`, heartbeat on timeout, consume the decision once, and call the resolution activity.
   - Verify invalid or missing runtime/gate YAML falls back to the existing defaults and that a lock remains alive during a human wait before proceeding. This step uses the activity implementation from Step 4.

6. **Add or update workflow YAML only when the behavior is configuration-driven.**
   - Place defaults under `app/workflows/defaults/<descriptive_name>_v<version>.yaml` using the existing schema:
     ```yaml
     apiVersion: task-manager/v1
     kind: Workflow
     metadata:
       id: <stable-workflow-id>
       version: 1
       name: <display name>
     spec:
       entrypoint: <first-node-id>
       permissions: {}
       nodes:
         - id: <node-id>
           uses: <registered-node-key>
           needs: []
           with: {}
     ```
   - Use registered node keys exactly, such as `builtin:intake` or `builtin:agent_implement_cli`. Node IDs must be unique, dependencies must exist, and the graph must be a reachable serial chain for the current MVP validator.
   - Declare permissions explicitly. Filesystem writes require `spec.permissions.filesystem.write`; local CLI or `process.exec` requires `spec.permissions.commands.allow`; LLM nodes require `spec.permissions.llm.allow: true`; HTTP nodes require `spec.permissions.network.http.allow`.
   - If isolation declares capability locks that require approval, set `human_gate_required: true` and include a `builtin:human_gate` node.
   - Verify with `load_workflow_yaml(...)` and `validate_workflow(workflow, build_default_registry())` before proceeding. This step uses the workflow requirements from Step 5.

7. **Add focused recovery and determinism tests beside the affected behavior.**
   - Put Temporal activity tests in `tests/test_temporal_activities.py`, workflow YAML/validator tests in `tests/test_workflow_yaml.py`, repository lock/idempotency tests in the relevant `tests/test_repository_*.py`, and service recovery tests beside the service behavior.
   - Test activity success, retry/duplicate invocation, malformed or missing input, blocked lock acquisition, cancellation, failure persistence, and recovery after an outbox or workflow-start race.
   - Test workflow branches for success, blocked resource lock, human-gate stop, human-gate resume, cancellation, child failure, integration failure, and completion.
   - Test validator failures using exact project messages such as `Workflow must define at least one node`, `Duplicate workflow node id: ...`, `Workflow graph must be acyclic`, and permission errors naming the missing `spec.permissions...` path.
   - Use `pytest.raises(..., match=...)` for rejected configurations and `tmp_path` for repositories/filesystem fixtures.
   - Verify the new tests fail for the old behavior and pass for the implementation before proceeding to Step 8. This step uses all prior implementation outputs.

8. **Run the project validation gates and report risks.**
   - Run focused tests first, then:
     ```powershell
     python -m pytest -q
     python -m ruff check app tests requirement_planning scripts
     python scripts/smoke_check.py --expect degraded
     python -m compileall app tests requirement_planning
     ```
   - If worker execution requires a live Temporal server, run `temporal server start-dev` separately and start the worker with `python -m app.temporal_app.worker`; do not claim live execution was verified if those checks were skipped.
   - Verify the final diff contains only intended files, no persistent database artifacts were modified, and no workflow side effect bypasses an activity.
   - Report changed files, commands run, failures, skipped checks, and remaining risks. This step uses the test results from Step 7.

## Examples

### Add a human-gated pipeline step

**User says:** “Add a Temporal pipeline step that pauses for deployment approval and resumes after approval.”

**Actions taken:**
1. Trace `TaskWorkflow.run`, `_wait_for_human_gate_decision`, `resolve_human_gate_decision`, and `resume_task_graph_after_human_gate` with CodeGraph.
2. Add or adjust the activity in `app/temporal_app/activities.py`; keep deployment/repository work there, not in the workflow.
3. In `app/temporal_app/workflows.py`, preserve `SHORT_ACTIVITY_TIMEOUT`/`SHORT_RETRY`, heartbeat the lock before waiting, wait on `approval_request_id`, resolve the decision, and resume only when `continue` is true.
4. Add tests in `tests/test_temporal_activities.py` and the relevant workflow test module for approve, reject, timeout heartbeat, cancellation, and duplicate resolution.
5. Run focused pytest, then the full project commands.

**Result:** The workflow waits durably on a signal without holding an unmaintained lock, resumes through the existing activity boundary, rejects stop decisions, and reports verified test/worker coverage.

### Recover an interrupted task start

**User says:** “Fix worker execution after a crash during workflow start.”

**Actions taken:**
1. Trace `recover_task_start`, `start_existing_task_workflow`, `ack_workflow_start_outbox`, and `TaskWorkflow.run`.
2. Reuse the task’s stable `workflow_id` and existing start outbox rather than creating a new ID.
3. Catch `WorkflowAlreadyStartedError`, describe the existing handle when possible, acknowledge the outbox, and append the existing recovery event with an idempotency key.
4. Add a disposable-database test covering repeated recovery calls and the already-started race.

**Result:** Re-running recovery acknowledges the existing Temporal execution and does not create duplicate workflows or recovery events.

## Common Issues

- **`Workflow must define at least one node`**: Add at least one item under `spec.nodes` in the YAML, then rerun `load_workflow_yaml(...)` and `validate_workflow(...)`.
- **`Duplicate workflow node id: <id>`**: Rename one node ID; every `spec.nodes[].id` must be unique.
- **`Workflow entrypoint not found: <id>`**: Set `spec.entrypoint` to an existing node ID.
- **`Node <id> depends on missing nodes: <dependency>`**: Add the dependency node or correct the `needs` value. Verify the chain is reachable from the entrypoint.
- **`Workflow graph must be acyclic`**: Remove the circular `needs` dependency. The validator requires a directed acyclic graph.
- **`MVP workflow execution only supports serial node chains`**: Convert branching or fan-in into a serial chain; the current validator rejects multiple dependents or multiple prerequisites.
- **`Node <id> requires spec.permissions.filesystem.write`**: Add the permitted path patterns under `spec.permissions.filesystem.write` and ensure the node’s `allowed_paths` match them.
- **`Node <id> requires spec.permissions.commands.allow`**: Declare the command/argv under `spec.permissions.commands.allow`; this is required for `process.exec` and `local_cli` backends.
- **`Node <id> requires spec.permissions.llm.allow`**: Set `spec.permissions.llm.allow: true` for an LLM-capable node, or use a non-LLM node.
- **`Node <id> requires spec.permissions.network.http.allow`**: Declare `spec.permissions.network.http.allow` for network-capable nodes.
- **`Workflow isolation capability locks require human_gate_required=true`**: Set `spec.isolation.human_gate_required: true` when locking gated capabilities such as `deployment`, `release`, `auth`, or `database_schema`.
- **`Workflow isolation human gate policy requires a builtin:human_gate node`**: Add a reachable `uses: builtin:human_gate` node or remove `human_gate_required` when approval is not intended.
- **`Materialized WorkItem task start is controlled by WorkItemPlanExecutionWorkflow`**: Do not start that task through the service scheduler; route it through the owning WorkItem plan workflow or use an explicitly allowed materialized-start mode.
- **Duplicate workflow after retry**: Use a stable workflow ID and the existing workflow-start outbox. Catch `WorkflowAlreadyStartedError`, describe the existing run, and call `ack_workflow_start_outbox(...)` instead of starting a new execution.
- **Lock remains held after failure or cancellation**: Ensure `release_code_write_lock` is in the workflow’s `finally` block and that `release_reason` is assigned before every terminal return or exception.
- **Human-gate wait loses the lock**: Use `_lock_heartbeat_interval_from_plan(plan)`, `workflow.wait_condition(...)`, and `_heartbeat_locks(task_id, plan, "human_gate_wait")` on timeout.
- **`python -m pytest -q` fails because a live Temporal server is unavailable**: Run `temporal server start-dev` and start `python -m app.temporal_app.worker` for live-worker checks. Keep unit/activity tests independent by using fakes and disposable `tmp_path` databases.
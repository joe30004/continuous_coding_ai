# Handoff

## README regeneration (2026-08-15)

- Regenerated the root `README.md` from the current code, canonical architecture/environment/deployment documents, UI/API surfaces, and phase-status matrix.
- Reorganized it around the WorkItem lifecycle, capability maturity, architecture boundaries, local and Docker startup, UI/API entry points, configuration, authentication, smoke modes, test commands, deployment limits, code layout, and canonical docs.
- Corrected misleading operational details: `/ui` is the actual product UI while `/` is Hello World; Docker Compose starts API and worker but not Temporal; `--expect worker` is conditional on external runtime rather than guaranteed to succeed; auth is disabled by default and production-trial use should enable it.
- Preserved the distinction between implemented baselines, partial/hardening surfaces, and experimental or external-runtime-dependent capabilities.

### README verification

- `python -m pytest -q tests/test_api_ui_static.py` — `5 passed`.
- `node --check app/static/ui/app.js` — passed.
- `python -m compileall app tests requirement_planning` — passed.
- `git diff --check -- README.md` — passed with only the repository's LF-to-CRLF conversion warning.
- Full Ruff remains blocked by the known unrelated import-order findings in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- Runtime smoke was not rerun because this was documentation-only and the handoff already records the current live worker smoke instability.

## WorkItem effective ownership scope repair (2026-08-15)

- Fixed execution-plan compilation when explicit exact `ownedPaths` were shadowed by a broad ancestor in `readOnlyPaths` or `integrationOnlyPaths` (for example `frontend/src/**`). The compiler now removes only that redundant broad ancestor; exact denies, descendant carve-outs, inferred ownership, and `mustNotModify` remain authoritative.
- Added shared pure repository path-containment helpers and final compiler validation that rejects implementation packages whose declared ownership is fully denied with `implementation_effective_write_scope_empty`.
- Added compiler regressions for broad read-only/integration-only pruning and exact-deny failure.
- Previewed and persisted a repaired version of WorkItem `920994fb-4982-4751-83c1-1ba3c8a367dd`: new proposed plan `c0001063-e627-42fb-a414-285093577f29` (version 3). The original approved plan remains unchanged; the new plan still requires normal review/approval before materialization.

### Ownership repair verification

- `python -m pytest -q tests/test_requirement_planning_execution_plan_compiler.py` — `57 passed`.
- `python -m pytest -q tests/test_repository.py -k "materializ or reparallelize"` — `13 passed, 121 deselected`.
- Focused Ruff over changed files — passed; `python -m compileall app tests requirement_planning` — passed.
- Full pytest reached about 43% with no failures before the 10-minute timeout.
- Full Ruff remains blocked by the known unrelated import-order findings in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- `python scripts/smoke_check.py --expect degraded` was inapplicable because the local stack is healthy (`/ready` returned 200).

## Windows local CLI exit-code race fix (2026-08-14)

- Fixed `Agent CLI failed: exit None` for task `85386d2f-62db-4c44-8b70-d307e2605003`. When a Windows Job Object reports zero active processes, `OwnedProcess.tree_has_exited()` now uses nonblocking `Popen.wait(timeout=0)` to synchronize the root process exit code before declaring the tree exited; `TimeoutExpired` keeps the existing bounded polling loop running.
- Added a defensive `LocalCliBackend` invariant for any normally returned process result that still lacks an exit code. It raises a clear `AgentBackendError`, records `local_cli_missing_exit_code` content-free diagnostics, and never emits misleading `exit None` or raw prompt/stdout/stderr content.
- Added deterministic Job Object/root-handle race tests and backend invariant/redaction tests. No Temporal workflow logic, database schema, backend API signature, raw stream persistence, or timeout limit changed.

### Exit-code race verification

- `python -m pytest -q tests/test_process_runtime.py tests/test_local_cli_backend.py` — `16 passed`.
- Focused Ruff over the four changed implementation/test files — passed.
- Independent review found no actionable correctness, bounded-cleanup, Job Object, redaction, or test-coverage issues; `git diff --check` passed with only LF-to-CRLF warnings.
- `python -m compileall -q app tests requirement_planning process_runtime` — passed.
- Full `python -m pytest -q` reached about 51% with no reported failures before the 10-minute command timeout.
- Full-project Ruff remains blocked by the same pre-existing import-order findings in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- `python scripts/smoke_check.py --expect degraded` was inapplicable because the local API/Temporal/worker stack is healthy. `--expect worker` confirmed healthy readiness and started task `e560f134-6244-478d-9588-52ca76cd700d`, but timed out while the task remained `RUNNING` in the existing `builtin:verify` path; this is the previously documented live smoke instability, not an exit-code regression.

### Remaining risk

- A clean full-suite pytest completion remains outstanding due the 10-minute timeout; focused affected suites are green.

## Local CLI timeout diagnostics MVP (2026-08-14)

- Added structured, content-free `diagnostics` support to `AgentBackendError` and local CLI backend timeout/cleanup/empty-output failures.
- Local CLI timeout diagnostics now persist timeout seconds, duration, byte counts, timeout phase, cleanup status, termination status, `failure_kind`, `no_output`, `stalled_before_first_output`, and `retryable: false` without stdout/stderr or prompt content.
- `GraphProgressRecorder.record_step_failed()` now persists backend diagnostics and explicit `safe_retry` metadata to both `workflow_node_runs.error_json` and `GRAPH_STEP_FAILED` events while preserving existing top-level `error_type`/`error` fields.
- `agent_implement`, `agent_implement_cli`, and `agent_implement_in_worktree` now collect local-CLI-only preflight metadata before patch generation: resolved command/profile/timeout, graph activity timeout, repo root, allowed/denied paths, scope source, and existing `generic.snapshot_worktree()` digest/file count. This metadata is attached to backend failure diagnostics only; no extra Claude CLI smoke subprocess or automatic retry was added.
- Preserved Temporal determinism and retry boundaries: no workflow-side side effects were added, and `GRAPH_RETRY` remains single-attempt.

### Timeout diagnostics verification

- Focused new tests: `python -m pytest tests/test_local_cli_backend.py tests/test_temporal_activities.py::test_run_task_graph_persists_agent_timeout_diagnostics tests/test_agent_nodes.py::test_agent_implement_local_cli_failure_attaches_preflight_metadata -q` — `9 passed`.
- Focused regression files: `python -m pytest tests/test_local_cli_backend.py tests/test_temporal_activities.py tests/test_agent_nodes.py -q` — `168 passed`.
- Changed-file Ruff: `python -m ruff check app/platform_nodes/agent_backends/base.py app/platform_nodes/agent_backends/local_cli.py app/platform_nodes/builtins/agent.py app/temporal_app/activities.py tests/test_local_cli_backend.py tests/test_temporal_activities.py tests/test_agent_nodes.py` — passed.
- `python -m compileall app tests requirement_planning` — passed.
- `git diff --check` — passed with only Git LF-to-CRLF warnings.
- Full Ruff remains blocked by pre-existing/unrelated import-order findings in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- Full `python -m pytest -q` was attempted and timed out after 10 minutes at about 51% progress with no failure reported before timeout.
- `python scripts/smoke_check.py --expect degraded` was inapplicable because `/ready` returned healthy 200; `--expect ready` is not a valid script choice; `python scripts/smoke_check.py --expect worker` first timed out with the smoke task still `RUNNING` in `builtin:verify`, then failed later because the worker heartbeat became stale. This matches the known live smoke/runtime instability and was not caused by this diagnostics-only change.

### Remaining risks / follow-ups

- The MVP improves persisted diagnosis and manual recovery guidance; it does not prevent every possible CLI hang and does not retry failed IMPLEMENT work automatically.
- A clean full-suite pytest completion remains outstanding due the 10-minute timeout.
- Live smoke completion/worker heartbeat stability remains unhealthy in this local environment and should be investigated separately from the diagnostics change.

## WorkItem repository path contract (2026-08-13)

- Fixed late WorkItem materialization failures caused by model-generated arbitrary globs such as `frontend/src/**/Snake3D*`.
- Added a pure shared exact-path/terminal-`dir/**` contract in `requirement_planning/core/repository_paths.py`; runtime isolation delegates to it without broadening task permissions.
- Execution-plan compilation now canonicalizes and validates affected, owned, read-only, integration-only, and path-like must-not-modify fields before ownership, locks, conflict detection, or wave optimization.
- Planning prompts explicitly document accepted path syntax; agent conversion rejects invalid nested automation hints, and Claude CLI conversion failures use the existing bounded repair retry.
- Stored malformed execution plans now fail preview/materialization as actionable `WorkItemPlanConflictError` conflicts requiring regeneration, before task/dependency/lock/outbox writes.
- Added focused compiler, agent conversion/runtime, repository atomicity, and workflow-pattern regression tests.

### Repository path verification

- Focused planning tests: `82 passed, 1 skipped`.
- Repository execution-plan/materialization selector: `17 passed, 117 deselected`.
- Workflow YAML tests: `92 passed`.
- Targeted new regressions: `7 passed, 210 deselected`.
- Changed-file Ruff: passed.
- `python -m compileall app tests requirement_planning`: passed.
- Full-project Ruff remains blocked only by pre-existing import-order findings in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- `python scripts/smoke_check.py --expect degraded` was inapplicable because `/ready` returned healthy 200; `python scripts/smoke_check.py` passed endpoint/start checks but reported the created task did not complete within its observation window.
- Full `python -m pytest -q`: `970 passed, 5 skipped` in 16m32s.

### Remaining actions / risks

- Regenerate WorkItem `a4392ace-4dfa-4407-90d3-4177a253ff72` through the normal UI/API after deploying this code; do not patch its SQLite rows manually.
- Confirm the regenerated plan contains only exact paths or terminal `dir/**` subtrees and then preview/materialize it end to end.

## WorkItem plan Markdown export (2026-08-13)

- Added a pure Markdown renderer for `WorkItemPlanDetailResponse` in `app/services/work_item_plan_markdown_export.py`.
- Added `GET /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/export.md` in `app/api/routes_legacy.py`; it reuses the existing plan detail presenter and returns `text/markdown` with an attachment filename plus `Cache-Control: no-store`.
- Added a `导出 Markdown` download link to the WorkItem plan detail UI in `app/static/ui/app.js`.
- Added focused API/UI regression coverage in `tests/test_api_tasks.py`.

### Markdown export verification

- `python -m pytest tests/test_api_tasks.py -k "work_item_plan_markdown_export or ui_prototype_renders or ui_embedded_script_is_valid_javascript"` — `3 passed, 134 deselected`.
- `python -m pytest tests/test_api_ui_static.py` — `5 passed`.
- `python -m pytest tests/test_api_tasks.py -k "project_work_item_plan"` — `16 passed, 121 deselected`.
- `python -m ruff check app/api/routes_legacy.py app/services/work_item_plan_markdown_export.py tests/test_api_tasks.py` — passed.
- `python -m compileall app/services/work_item_plan_markdown_export.py app/api/routes_legacy.py tests/test_api_tasks.py` — passed.
- `node --check app/static/ui/app.js` — passed.
- `git diff --check` — passed.
- `python -m ruff check app tests requirement_planning scripts` — still fails on pre-existing/unrelated import-order issues in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- `python scripts/smoke_check.py --expect degraded` — failed because the local stack is healthy (`/ready` returned 200 with SQLite, Temporal, and worker OK), not degraded.
- `python scripts/smoke_check.py --expect auto` — detected Temporal-ready API and started a smoke task, but failed because the task ended `FAILED` with `Activity task failed`; this appears to be the existing live smoke/runtime issue, not specific to Markdown export.

### Remaining risks / follow-ups

- The export currently covers the existing plan detail payload: WorkItem/plan metadata, generation status, grouped steps, execution plan, and raw plan JSON. It does not yet include full approval history, patch queue, materialized execution-map entries, or delivery-report content.
- Full-project Ruff remains blocked by unrelated import-order issues.
- Live smoke completion remains unhealthy in this environment; focused API/UI tests for the export are green.

## WorkItem plan deadline fallback (2026-08-13)

- Fixed WorkItem regeneration behavior for shared planning deadline expiry after rule-only inputs are available.
- `requirement_planning/agents/planner.py` now treats `PlanningAgentDeadlineExceededError` in the WorkItem complexity and plan-generator phases as an agent timeout fallback (`fallback_reason_code == "agent_timeout"`) while continuing to re-raise `PlanningAgentCancelledError` and pre-start deadline failures.
- `app/services/work_item_plan_generation.py` no longer marks the shared budget as cancelled for `total_deadline_exceeded`, allowing the worker cleanup window to observe a deadline exception and return a degraded fallback result; true cancellation paths still cancel the budget.
- `app/db/repository.py` allows only timed-out degraded fallback outcomes to pass the post-planning budget checks required for validation and persistence, preserving degraded status and fallback metadata without allowing normal success after deadline expiry.
- Added regression coverage in `tests/test_requirement_planning_agents.py`, `tests/test_work_item_plan_generation_service.py`, and `tests/test_repository.py` for shared-deadline fallback, preserved cancellation semantics, service `plan_degraded` cleanup behavior, and degraded repository persistence.

### WorkItem plan deadline fallback verification

- `python -m pytest -q tests/test_requirement_planning_agents.py tests/test_work_item_plan_generation_service.py tests/test_repository.py -k "deadline or timeout or degraded or cancellation or plan_generation"` — `18 passed, 145 deselected`.
- `python -m pytest -q tests/test_requirement_planning_agents.py tests/test_work_item_plan_generation_service.py tests/test_repository.py` — `163 passed`.
- `python -m ruff check requirement_planning/agents/planner.py app/services/work_item_plan_generation.py app/db/repository.py tests/test_requirement_planning_agents.py tests/test_work_item_plan_generation_service.py tests/test_repository.py` — passed.
- `python -m compileall app tests requirement_planning` — passed.
- `python -m ruff check app tests requirement_planning scripts` — failed only on pre-existing/unrelated import-order issues in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- `python -m pytest -q` — timed out after 10 minutes at about 44% progress with no failure reported before timeout.
- `python scripts/smoke_check.py --expect degraded` — failed because the local stack is healthy (`/ready` returned 200 with SQLite, Temporal, and worker OK), not degraded.

### Remaining risks / follow-ups

- A clean full-suite pytest completion is still outstanding because the 10-minute run timed out without a reported failure.
- Full-project Ruff still needs the unrelated import-order files sorted before it can pass globally.
- Live degraded smoke could not be demonstrated in the current environment because readiness is healthy; use the appropriate smoke expectation or degrade the stack intentionally if that path must be validated.

## P1 early execution-scope validation (2026-08-13)

- Added a strict execution-plan compiler invariant: every `implementation` package must have non-empty `metadata.ownedPaths`; read-only roles remain legal with empty ownership.
- `ExecutionPlanCompilerError` now exports stable structured diagnostics, persisted in `raw_plan.executionPlanCompilationError` when compilation fails.
- Added shared `app/workflows/execution_scope.py` scope validation and reused it from Temporal runtime plus repository materialization preflight.
- Repository preview/materialization now rejects legacy empty-owned implementation packages and invalid effective workflow scopes before any task/state writes.
- Rule-only prediction application now assigns scoped predicted paths to generic implementation packages, preserving explicit ownership; scheduler/observability requirements gain `app/services/**` path evidence.
- Non-implementation execution packages now use role-appropriate workflows during materialization, preserving legal read-only verification packages.
- Execution-plan parallelism is authoritative in the materialization policy snapshot when present.

### P1 verification

- Focused P1 suite: `103 passed, 190 deselected`.
- Prediction/rule-only tests: `20 passed`; targeted downstream rerun: `25 passed, 133 deselected`.
- Changed-file Ruff: passed.
- `python -m compileall app tests requirement_planning`: passed.
- Full-project Ruff still fails only on the four known pre-existing import-order issues listed below.
- Full `python -m pytest -q`: `944 passed, 5 skipped`.
- Healthy-worker smoke check confirmed `/ready`, `/live`, `/health`, task creation, and Temporal start, but failed its completion deadline because the smoke task remained `RUNNING` in `builtin:verify`.

## Status

Continued the previous session's uncommitted WorkItem execution hardening work. The active diff is not the older process-runtime handoff; it implements two main threads:

1. Materialized WorkItem tasks get a runtime execution scope from persisted work-package path hints, so tasks can work in arbitrary project directories such as `frontend/**` while still enforcing minimal write/read scope before locks, graph execution, agent calls, review, and PatchSet creation.
2. WorkItem plan execution is routed through the parent Temporal execution workflow so each selected batch runs Integration Arbiter before downstream batches start; direct ready-task start is kept as dry-run/preflight.

Additional fixes applied in this continuation:

- Dynamic materialized review/read scope is now bounded by static workflow `filesystem.read` maximums, falling back to static write maximum only when no explicit read maximum exists.
- `builtin:agent_implement` and `builtin:agent_implement_cli` now declare `filesystem.write` capability because they produce patch proposals constrained by `allowed_paths`; validator now bounds their fallback paths the same way as worktree implementation nodes.
- Runtime compiler caps materialized read permissions to the static workflow read/write maximum before passing permissions to nodes.
- Review directory expansion skips protected `.git` and `.task-manager` trees.
- Worktree snapshotting records symlink targets without following/reading symlink destinations, avoiding accidental reads outside the repo during direct-mutation checks.
- Added regression tests for static read maximum enforcement and agent fallback write bounding.

## Current local service restart (2026-08-12)

- Restarted local services again with `restart-services.ps1`, preserving `D:\work\prj_task_manager\task_manager.db` via `SQLITE_PATH`.
- Restart script service wrapper PIDs: Temporal dev server `22912`, Temporal worker `34200`, FastAPI/Uvicorn API `44780`.
- Listening child processes after verification: Temporal `44296` on ports `7233`/`8233`, API Python `48016` on port `8000`.
- Verified `GET /health` and `GET /ready`: health `ok`, readiness `ready`, SQLite/Temporal/worker all `ok`.
- Service URLs: API `http://127.0.0.1:8000`, UI `http://127.0.0.1:8000/ui#/overview`, Temporal UI `http://localhost:8233`.
- Logs: `.claude/run-logs/service-restart/`.

## Timeout/failure correction (2026-08-12)

- Confirmed the displayed `AgentBackendTimeoutError` was historical evidence from the August 10 run, not the latest failure. The current August 12 run failed with `ValueError: Patch creates existing file: frontend/tsconfig.json`.
- Scoped backend and UI failure selection to the latest local workflow run while retaining older events as audit history. Legacy unscoped records are accepted only when a task has at most one workflow run.
- Made latest-run selection deterministic with SQLite `rowid` as the insertion-order tie-break for whole-second timestamp ties; task-detail workflow runs are returned in global creation order for frontend current-run selection.
- Added `workflow_run_id` to graph lifecycle and task-failure events where known, and skip generic `Workflow node returned FAILED status` wrappers when a specific current-run node error exists.
- Promoted safe Windows Claude resolution into `process_runtime`: prefer native `claude.exe`, otherwise invoke `cli.js` through Node, honor explicit entrypoint/node overrides and explicit wrapper install roots, and never intentionally launch `claude.cmd` in production.
- Production local CLI execution continues through owned-process cleanup with the existing 600-second execution timeout. Cleanup timeout is now a distinct `AgentBackendCleanupTimeoutError` subclass, and content-free lifecycle diagnostics include process IDs, timeout/cleanup phases, exit code, byte counts, and cleanup status.
- Removed raw failure stream content from local-backend structured diagnostics. Prompt/system prompt, stdout/stderr, credentials, and environment values are not included in lifecycle logs.
- No startup/output-inactivity deadline and no timeout increase were added: a successful prior run took about 581 seconds, so silence is not reliable evidence of a hung agent.

## Relevant changed areas

- Runtime scope and locks: `app/workflows/isolation.py`, `app/temporal_app/activities.py`
- Node runtime permission propagation: `app/workflows/compiler.py`, `app/graph/task_graph.py`, `app/graph/simulated_runner.py`
- Agent/generic node enforcement: `app/platform_nodes/builtins/agent.py`, `app/platform_nodes/builtins/generic.py`, `app/platform_nodes/builtins/current_graph.py`
- Workflow validation/YAML: `app/workflows/validator.py`, `app/workflows/defaults/development_implementation_v1.yaml`
- Parent execution and integration gating: `app/api/routes_legacy.py`, `app/services/work_item_plan_execution_starter.py`, `app/temporal_app/workflows.py`, `app/db/repository.py`, `app/static/ui/app.js`
- Tests: `tests/test_workflow_yaml.py`, `tests/test_temporal_activities.py`, `tests/test_agent_nodes.py`, `tests/test_generic_nodes.py`, `tests/test_repository.py`, `tests/test_execution_run_retry_cancel.py`, `tests/test_api_tasks.py`
- Planning/reference docs: `DOCS/streamed-seeking-donut.md`, `DOCS/shimmying-discovering-spring.md`, `DOCS/quizzical-frolicking-turtle.md`, plus related notes.

## Verification run in this continuation

- `python -m pytest tests/test_agent_nodes.py tests/test_generic_nodes.py tests/test_temporal_activities.py tests/test_execution_run_retry_cancel.py tests/test_workflow_yaml.py tests/test_repository.py tests/test_api_tasks.py -q`
  - `537 passed, 2 skipped` before the final hardening edits.
- `python -m pytest -q tests/test_workflow_yaml.py tests/test_agent_nodes.py tests/test_temporal_activities.py tests/test_generic_nodes.py tests/test_repository.py tests/test_execution_run_retry_cancel.py tests/test_api_tasks.py`
  - `539 passed, 2 skipped` after initial hardening edits.
- `python -m pytest -q tests/test_workflow_yaml.py tests/test_agent_nodes.py tests/test_temporal_activities.py`
  - First rerun exposed one expected test update after adding `filesystem.write` to `agent_implement_cli`.
  - Final rerun: `243 passed`.
- `python -m pytest -q tests/test_generic_nodes.py tests/test_repository.py tests/test_execution_run_retry_cancel.py tests/test_api_tasks.py`
  - `296 passed, 2 skipped`.
- `python -m ruff check app/workflows/isolation.py app/workflows/compiler.py app/platform_nodes/builtins/current_graph.py app/platform_nodes/builtins/generic.py app/platform_nodes/builtins/agent.py app/temporal_app/activities.py tests/test_workflow_yaml.py tests/test_temporal_activities.py`
  - Passed.
- `python -m compileall app tests requirement_planning`
  - Passed.
- `git diff --check`
  - Passed, with only LF-to-CRLF warnings from Git.

## Timeout/failure correction verification

- Focused failure/UI/repository/agent regression run: `418 passed, 1 skipped`.
- Final changed-area regression run after all launcher/UI edits: `442 passed, 1 skipped`.
- Focused launcher/process-runtime regressions after hardening: `24 passed`; the short Windows timeout tests also passed five consecutive stress runs (`14 passed` per run) after increasing only their fixture startup allowance.
- Focused Ruff over changed Python files: passed.
- `node --check app/static/ui/app.js`: passed.
- `python -m compileall -q app tests requirement_planning process_runtime`: passed.
- `git diff --check`: passed with only existing LF-to-CRLF warnings.
- Live `/ui` loaded at `http://127.0.0.1:8000/ui#/overview`; `/health`, `/ready`, and task-list API requests returned 200, with no browser console errors.
- `python scripts/smoke_check.py --expect worker` confirmed healthy readiness and created/started a Temporal task, but timed out while the task remained `RUNNING` in `builtin:verify`; the task and latest node were still readable through the API. This is a runtime-path failure requiring follow-up, not a readiness failure.
- A full-suite `python -m pytest -x -q` run reached `214 passed, 1 skipped` before exposing Windows scheduling flakiness in a 0.2-second partial-output fixture assertion. The fixture allowance was raised to 1.0 second without changing production deadlines, then its affected process suites passed five consecutive runs. A subsequent full-suite background attempt encountered another early failure before it was stopped; the complete changed-area suite above is green, but a clean full-suite completion is still outstanding.
- UI stream refresh now queues one trailing detail refresh when SSE events overlap an in-flight fetch and listens for `WORKFLOW_START_REQUESTED` / `WORKFLOW_START_FAILED`, preventing terminal/current-run snapshots from being permanently skipped.

## Latest graph-timeout correction (2026-08-12)

- Investigated the follow-up failure `VERIFY failed: AgentBackendTimeoutError: Agent CLI timed out after 600 seconds`.
- The failing latest local workflow run was `7d41d163-8b8d-48e4-9808-737b0780c158` for task `f3a7fd2c-b5f2-4c46-8328-00495d9e0d2f`.
- `verify_in_worktree` (`builtin:run_verify`) had already completed quickly with a skipped/accepted `VERIFY_RESULT`; the timeout was actually in the following `review` node (`builtin:agent_review`) at stage `VERIFY`.
- Root cause: the graph activity timeout budget fix only used the maximum declared node timeout (`600 + 90 = 690`), but this serial workflow has multiple timeout-declaring nodes (`create_worktree` 300, `implement_in_worktree` 600, `verify_in_worktree` 600, default-backed `review` 600). The latest run reached review after ~3 minutes, then the outer 720s graph timeout fired before the review backend's 600s timeout could finish and persist the specific failure.
- Updated `plan_task_execution` to compute `declared_node_timeout_budget_seconds` as the sum of each serial node's effective declared timeout, while preserving `max_declared_node_timeout_seconds` as a diagnostic maximum. For `development_implementation`, this produces a 2100s declared node timeout budget and a 2190s graph timeout with the 90s overhead, capped by `MAX_RUNTIME_LIMIT_SECONDS`.
- Existing fallback still marks RUNNING nodes failed on outer Temporal activity timeout if it somehow happens anyway.

## Latest verification (2026-08-12 graph-timeout correction)

- `python -m pytest tests/test_temporal_activities.py -q` — `89 passed`.
- `python -m pytest tests/test_repository.py tests/test_worker_runtime.py tests/test_workflow_yaml.py -q` — `234 passed`.
- `python -m ruff check app/temporal_app/activities.py app/db/repository.py tests/test_temporal_activities.py tests/test_repository.py` — passed.
- `python -m compileall app/temporal_app/activities.py app/db/repository.py tests/test_temporal_activities.py tests/test_repository.py` — passed.

## P2-A agent task queue split (2026-08-13)

- Completed the dedicated graph/agent Temporal task queue split. `plan_task_execution()` emits `task_graph_task_queue`, `TaskWorkflow` routes graph Activities to that queue, and `app/temporal_app/worker.py` now starts role-specific workers from `TEMPORAL_WORKER_MODE`.
- Worker roles:
  - `main`: polls `TEMPORAL_TASK_QUEUE`, registers workflows plus control/integration/project-agent Activities, and runs the reconciler.
  - `agent`: polls `TEMPORAL_AGENT_TASK_QUEUE`, registers only `run_task_graph`, `run_task_graph_for_workflow_run`, and `resume_task_graph_after_human_gate`, with no workflows or reconciler.
  - `all`/`both`: starts main then agent in one process for local/docker compatibility.
- Startup now fails fast for invalid `TEMPORAL_WORKER_MODE`, blank selected queues, or identical main/agent queue names.
- Runtime component heartbeats are role-specific: main writes `temporal-worker`, agent writes `temporal-worker-agent`; heartbeat details include task queue, role, and worker mode. Terminal status writes happen after background heartbeat/reconciler cancellation to avoid late OK overwrites.
- Updated `.env.example`, `docker-compose.yml`, `README.md`, and `DOCS/environment-reference.md` with `TEMPORAL_AGENT_TASK_QUEUE` / `TEMPORAL_WORKER_MODE` defaults and split-worker deployment notes.

### P2-A verification

- Focused worker/activity regression: `python -m pytest -q tests/test_worker_runtime.py tests/test_temporal_activities.py` — `116 passed`.
- API readiness regression: `python -m pytest -q tests/test_api_tasks.py` — `135 passed, 1 skipped`.
- Focused Ruff: `python -m ruff check app/temporal_app/worker.py tests/test_worker_runtime.py tests/test_temporal_activities.py` — passed.
- Full compileall: `python -m compileall app tests requirement_planning` — passed.
- `git diff --check` — passed with only LF-to-CRLF warnings on edited text files.
- Full Ruff still fails only on known pre-existing import-order issues in `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- Full pytest was attempted but timed out after 10 minutes at about 52% progress; no failure was reported before timeout.
- `python scripts/smoke_check.py --expect degraded` failed because the local stack is healthy (`/ready` returned 200), not degraded.
- `python scripts/smoke_check.py --expect worker` reached `/ready`, task creation, and Temporal start, but the created smoke task remained `RUNNING` in `builtin:verify` until the smoke timeout; this matches the known live smoke completion issue rather than a queue-registration failure.

## Known failures / skipped checks

- `python -m ruff check app tests requirement_planning scripts` still fails on pre-existing/unrelated import-order issues in:
  - `app/temporal_app/worker.py`
  - `tests/test_materialized_plan_scheduler.py`
  - `tests/test_patch_queue_service.py`
  - `tests/test_recovery_protocol.py`
- `python scripts/smoke_check.py --expect degraded` fails because the local stack is healthy (`/ready` returned 200 with SQLite, Temporal, and worker OK), not degraded. This is an environment mismatch rather than a failed readiness check.
- Full Ruff still reports the same four pre-existing/unrelated import-order failures listed above; focused Ruff for this correction passes.
- Persistence after a successful live smoke refresh was not verified because the newly created smoke task remained stuck in `builtin:verify` until the smoke timeout.
- For multi-run tasks, legacy events without `workflow_run_id` are intentionally excluded because they cannot be safely attributed to the current attempt. Their audit history remains available, but exact current-run presentation requires scoped events produced by the updated recorder.

## Remaining risks / follow-ups

- Re-run the affected live task or an HTTP-driven materialized WorkItem path to confirm the longer graph timeout lets the review backend surface its own result/timeout instead of being masked by Temporal StartToClose.
- The semantic patch failure remains real: `Patch creates existing file: frontend/tsconfig.json`. Do not silently reinterpret create-file patches as updates; any repair retry must fit within the graph activity budget.
- Passing the exact local workflow-run ID from Temporal into `mark_task_failed()` would be more robust than latest-run discovery, but requires deliberate workflow-history/versioning design and remains deferred.
- Sort intended commit contents carefully: the working tree still includes untracked DB WAL/SHM files, screenshots, raw stdout/stderr, `build/`, Caliber files, `.claude/worktrees/`, and new DOCS notes.
- The automatic conflict/verification repair-agent loop is still not complete; see `DOCS/quizzical-frolicking-turtle.md` / `DOCS/workitem-automated-repair-followups.md`.
- If preparing a commit, run or consciously waive full pytest and live UI/Temporal smoke according to available time and environment.

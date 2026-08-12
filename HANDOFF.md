# Handoff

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

## Known failures / skipped checks

- `python -m ruff check app tests requirement_planning scripts` still fails on pre-existing/unrelated import-order issues in:
  - `app/temporal_app/worker.py`
  - `tests/test_materialized_plan_scheduler.py`
  - `tests/test_patch_queue_service.py`
  - `tests/test_recovery_protocol.py`
- `python scripts/smoke_check.py --expect degraded` fails because the local stack is healthy (`/ready` returned 200 with SQLite, Temporal, and worker OK), not degraded. This is an environment mismatch rather than a failed readiness check.
- Full `python -m pytest -q` was not rerun in this continuation. Earlier handoff history reported one unrelated full-suite failure in `tests/test_work_item_observability.py::test_work_item_observability_maps_plan_steps_to_tasks_and_structure`.
- Live browser/UI verification was not rerun in this continuation.

## Remaining risks / follow-ups

- Decide whether the `runtime_limits.yaml` WorkItem planning timeout increase belongs in the same commit as execution-scope/integration gating.
- Sort intended commit contents carefully: the working tree still includes untracked DB WAL/SHM files, screenshots, raw stdout/stderr, `build/`, Caliber files, `.claude/worktrees/`, and new DOCS notes.
- The automatic conflict/verification repair-agent loop is still not complete; see `DOCS/quizzical-frolicking-turtle.md` / `DOCS/workitem-automated-repair-followups.md`.
- If preparing a commit, run or consciously waive full pytest and live UI/Temporal smoke according to available time and environment.

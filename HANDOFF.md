# Handoff

## Status

Implemented a bounded process-tree runtime for task-graph local CLI execution. The fix prevents a timed-out Windows `claude.cmd` wrapper from leaving descendants alive with inherited stdout/stderr handles and delaying the backend past the enclosing Temporal Activity timeout.

## Decisions

- Added a neutral, stdlib-only `process_runtime` package shared by task execution and requirement planning.
- Windows processes start suspended, are assigned to a kill-on-close Job Object, and are resumed only after assignment. POSIX uses a new session/process group.
- Execution, graceful termination, force kill, and pipe drain are independently bounded; timeout paths do not use unbounded `communicate()`, `wait()`, or thread joins.
- `LocalCliBackend` preserves command fallback, output parsing, logging, usage metadata, timeout precedence, and public exceptions.
- The planning CLI runner preserves native Claude command resolution, budget cancellation, lifecycle evidence, raw stream artifacts, and planning exception types.
- Temporal workflow code, Activity timeouts, workflow YAML, and `GRAPH_RETRY(maximum_attempts=1)` were not changed.

## Files changed for this fix

- `process_runtime/__init__.py`
- `process_runtime/process_control.py`
- `process_runtime/runner.py`
- `app/platform_nodes/agent_backends/local_cli.py`
- `requirement_planning/adapters/claude_cli/process_control.py`
- `requirement_planning/adapters/claude_cli/runner.py`
- `tests/test_process_runtime.py`
- `tests/test_local_cli_backend.py`
- `pyproject.toml`
- `HANDOFF.md`

The repository already contained many unrelated modified and untracked files; they were not reset, cleaned, staged, or overwritten.

## Verification so far

- `python -m pytest tests/test_process_runtime.py tests/test_local_cli_backend.py tests/test_claude_cli_runner_phase1.py -q`
  - `14 passed`.
- `python -m pytest tests/test_requirement_planning_claude_cli.py tests/test_agent_nodes.py -k "local_cli or backend_timeout" -q`
  - `23 passed, 66 deselected`.
- `python -m pytest tests/test_worker_runtime.py -k "graph_activity_timeout or graph_retry" -q`
  - `6 passed, 8 deselected`.
- Final combined process/planning suite after review fixes:
  - `33 passed, 1 skipped`.
- Independent review found a potentially blocking cross-thread stdin close; timeout cleanup now terminates the tree first, includes a large-unread-stdin regression, asynchronously reaps rare undrained workers, and explicitly closes the Windows process handle.
- Changed-file Ruff passed.
- `python -m compileall app requirement_planning process_runtime tests` passed.
- Healthy `python scripts/smoke_check.py` passed against the running API and Temporal service; it created a smoke task, but the task did not finish, so live worker execution was not confirmed.
- `python scripts/smoke_check.py --expect degraded` correctly failed because the running system was healthy (`/ready` returned 200 rather than the expected 503).
- Scoped `git diff --check` passed. Repository-wide `git diff --check` reports a pre-existing blank line at EOF in modified `CLAUDE.md`.
- Full Ruff still reports unrelated import-order findings in pre-existing modified/unchanged files: `app/temporal_app/worker.py`, `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, and `tests/test_recovery_protocol.py`.
- Full pytest completed with `917 passed, 5 skipped, 1 failed` in 18m45s. The failure is unrelated and reproducible in isolation: `tests/test_work_item_observability.py::test_work_item_observability_maps_plan_steps_to_tasks_and_structure` expects 5 execution-map entries but current pre-existing behavior returns 6.

## Remaining checks and risks

- The true Claude CLI/API reason for the original 600-second execution stall remains outside this fix; this change guarantees bounded process-tree cleanup and exposes the backend timeout before the 720-second Temporal limit.
- Windows Job Object behavior is covered by real descendant/pipe tests on this host. POSIX process-group behavior still depends on running the same tests in POSIX CI.
- No commit was requested or created.

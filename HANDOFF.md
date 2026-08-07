# Handoff

## Status

Final verification for `DOCS/shimmying-discovering-spring.md` is complete. The implementation was inspected with CodeGraph and exercised with focused and broader planning tests. No implementation code was changed during verification.

## Confirmed decisions and semantics

- `project_aware` and `isolated_snapshot` create detached Git worktrees pinned to the configured repository's captured `HEAD`; uncommitted source changes are detected and recorded but are not copied into the planning worktree.
- Git commands use argument lists, `shell=False`, captured output, a 30-second bound, and the configured repository as `cwd`; a project subdirectory or ambient parent repository is rejected.
- The worktree parent is `workspace_root`, otherwise `run_root` through the runtime, with a temp-directory fallback in the workspace helper.
- One `planning_attempt()` shares one worktree across planning roles and repair attempts. Planning artifacts remain in separate run directories and are atomically staged into the worktree. The Claude CLI runs with the worktree as its current directory.
- Cleanup uses scoped `git worktree remove --force`, is idempotent, avoids broad pruning, records redacted cleanup failures without masking the primary error, and checks path ownership before residual removal.
- Traces record mode, source root, worktree path, revision, source dirty state, creation status, and cleanup status/error.
- The project-aware prompt identifies the detached worktree and committed-HEAD semantics, remains read-only, and prohibits creating branches or worktrees.

## Implementation files in the current diff

- `requirement_planning/adapters/claude_cli/config.py`
- `requirement_planning/adapters/claude_cli/runtime.py`
- `requirement_planning/adapters/claude_cli/workspace.py`
- `requirement_planning/agents/prompts.py`
- `tests/test_claude_cli_workspace.py`
- `tests/test_requirement_planning_claude_cli.py`

Related untracked plan: `DOCS/shimmying-discovering-spring.md`.

`.gitignore` is also modified, but its Caliber/Ruler entries are unrelated to this implementation and were preserved.

## Verification results

- `python -m pytest -q tests/test_claude_cli_workspace.py tests/test_requirement_planning_claude_cli.py tests/test_claude_cli_runner_phase1.py`
  - Passed: `36 passed, 1 skipped in 73.57s`.
  - The skip is the Windows environment's unavailable symlink-creation case.
- Broader requirement-planning group (the repository has no `tests/test_requirement_planning_service.py`; the correct planning files were located and used):
  - `python -m pytest -q tests/test_requirement_planning_complexity.py tests/test_requirement_planning_agents.py tests/test_requirement_planning_policy.py tests/test_requirement_planning_rule_only.py tests/test_requirement_planning_plan_validation.py tests/test_requirement_planning_plan_normalization.py tests/test_requirement_planning_agent_conversion.py tests/test_requirement_planning_predictions.py tests/test_requirement_planning_execution_plan_compiler.py tests/test_requirement_planning_human_gate_policy.py tests/test_requirement_planning_boundaries.py tests/test_requirement_planning_claude_cli.py`
  - Passed: `152 passed, 1 skipped in 67.97s`.
- Actual service test replacement for the nonexistent filename:
  - `python -m pytest -q tests/test_work_item_plan_generation_service.py`
  - Passed: `4 passed in 0.17s`.
- Touched-file Ruff:
  - `python -m ruff check requirement_planning/adapters/claude_cli/config.py requirement_planning/adapters/claude_cli/runtime.py requirement_planning/adapters/claude_cli/workspace.py requirement_planning/agents/prompts.py tests/test_claude_cli_workspace.py tests/test_requirement_planning_claude_cli.py tests/test_claude_cli_runner_phase1.py`
  - Passed: `All checks passed!`.
- Full Ruff:
  - `python -m ruff check app tests requirement_planning scripts`
  - Failed with six pre-existing import-order (`I001`) findings in unchanged files: `app/temporal_app/worker.py`, `tests/test_materialized_plan_scheduler.py`, `tests/test_patch_queue_service.py`, `tests/test_recovery_protocol.py`, `tests/test_temporal_activities.py`, and `tests/test_worker_runtime.py`.
- `python -m compileall app tests requirement_planning`
  - Passed.
- `git diff --check`
  - Passed; only Git's existing LF-to-CRLF warnings were emitted.
- `python scripts/smoke_check.py --expect degraded`
  - Not runnable: connection to `http://127.0.0.1:8000/live` was refused because no application service was running. No persistent service was launched.
- `git worktree list --porcelain` before and after verification
  - Identical: the main worktree plus the same three pre-existing `.claude/worktrees/agent-*` worktrees. No worktree was deleted, added, or altered by verification.

## Unresolved issues and risks

- Full Ruff is not green because of six unrelated import-order findings in unchanged files; no automatic fixes were applied.
- The application smoke check remains unverified without a running service.
- A manual real-Claude CLI replay with `stream-json --verbose` was skipped; it would require live Claude credentials/process execution and was not necessary for the automated verification pass.
- Dirty-source semantics intentionally plan from committed `HEAD` while recording `source_dirty=True`; callers must understand that uncommitted source changes are absent.
- Cleanup failures are deliberately non-masking and observable in traces; an external maintenance path may still be needed if Git itself cannot remove a registered worktree.

## Next steps

1. Optionally resolve the six unrelated Ruff import-order findings in a separate scoped change, then rerun full Ruff.
2. Run the smoke check while the app is already available at `127.0.0.1:8000` if end-to-end application wiring evidence is required.
3. Optionally perform the manual real-Claude replay from a target-project worktree with live credentials and `stream-json --verbose`.
4. Review and commit only the intended implementation files; do not include unrelated `.gitignore`, Caliber, database sidecar, image, log, or pre-existing worktree changes.

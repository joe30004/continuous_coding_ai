# Context

The Claude Code planning CLI must retain its complete environment, but the current `project_aware`/`isolated_snapshot` implementation copies files into a plain directory under the process temp tree. Because that directory can be inside an unrelated parent Git repository (`C:\Users\cc`), Claude Code runs Git/LFS/MCP initialization against the wrong repository and can time out. The requested change is to make planning workspaces disposable Git worktrees of the configured target project.

# Recommended approach

## 1. Replace copy snapshots with disposable detached worktrees

- Refactor `requirement_planning/adapters/claude_cli/workspace.py` while preserving the `PlanningWorkspace` abstraction and public lifecycle.
- For non-`temporary` modes, validate `source_root` and verify it is a Git repository using explicit subprocess calls with `cwd=source_root`.
- Capture the source repository’s current committed revision (`git rev-parse HEAD`), then create a unique destination under `workspace_root` (or an application-controlled fallback) with:
  `git worktree add --detach <destination> <revision>`.
- Use argument lists, `shell=False`, captured stdout/stderr, bounded Git setup/teardown time, and sanitized error messages. Never invoke Git with the ambient process cwd.
- Record source root, resolved revision, worktree path, and lifecycle state in the workspace object. Remove the old copytree/filter behavior for these modes; retain ordinary temporary-directory behavior unchanged.
- Treat `project_aware` and `isolated_snapshot` as Git-worktree-backed modes, with `isolated_snapshot` explicitly pinned to the captured revision. Do not silently include uncommitted source changes; detect and record dirty state and fail clearly if the chosen contract requires a clean committed baseline.

## 2. Make cleanup Git-aware and idempotent

- Implement `PlanningWorkspace.cleanup()` with `git worktree remove --force <destination>` executed from `source_root`, followed by narrowly scoped residual-directory cleanup if needed.
- Do not run broad `git worktree prune` or mutate the source branch. Treat already-removed paths as successful; preserve cleanup failures in `cleanup_error` so runtime tracing can report them without masking the original CLI/parse/schema/conversion error.
- Keep the existing shared-workspace lifecycle in `runtime.py`: one worktree per `planning_attempt`, reuse it across roles/retries, and clean it on every success and failure path.
- Update runtime trace fields/docstrings around `runtime.py:97-117` and `267-481` from snapshot/copy metadata to worktree path, source revision, Git operation status, and cleanup status. Continue copying per-run planning artifacts into the worktree; keep artifact directories separate.

## 3. Reuse existing repository subprocess conventions

- Follow the validated subprocess pattern in `app/platform_nodes/builtins/platform.py:2264-2294` (`shell=False`, captured output, timeout, normalized failures), adapting it so planning remains independent of `app` imports and preserves the architecture boundary.
- Do not reuse execution-oriented worktree mutation/merge behavior from `git_worktree_create` at `app/platform_nodes/builtins/platform.py:657-761` directly; reuse its safety principles (unique paths, repository/base-ref validation, scoped cleanup) only.
- Preserve Claude CLI process control in `requirement_planning/adapters/claude_cli/process_control.py` and `runner.py`; only workspace Git setup/teardown changes.

## 4. Update configuration and prompt semantics

- Preserve the existing mode names and `ClaudeCliAgentConfig` fields in `requirement_planning/adapters/claude_cli/config.py`; clarify that `workspace_root` is the parent directory for disposable worktrees.
- Ensure the fallback worktree parent cannot default to an ambient home-directory Git repository; use the configured `workspace_root`/`run_root` and record the resolved path.
- Update project-aware prompt wording in `requirement_planning/agents/prompts.py` from “isolated snapshot” to “isolated Git worktree/planning workspace,” while retaining read-only/no-side-effect prohibitions and prohibiting the agent from creating branches or worktrees.
- Do not add runtime-limits YAML keys unless needed; the existing strict runtime-limits schema rejects unknown keys.

## 5. Add focused tests

- Extend `tests/test_claude_cli_workspace.py` with a real temporary Git repository: initialize, commit a file, create a planning worktree, assert the file and `.git` metadata exist, verify `git rev-parse --show-toplevel` resolves to the target repository lineage, verify the captured revision is pinned, and verify source state is unchanged after idempotent cleanup.
- Cover missing/non-Git source roots, Git command failures, destination collisions, cleanup failures, Windows-style paths where feasible, and refusal/behavior for dirty source trees.
- Update `tests/test_requirement_planning_claude_cli.py`’s project-aware test to commit its fixture repository, assert the fake CLI cwd is a target-project worktree rather than the artifact directory, assert the worktree is removed afterward, and assert traces contain source root/revision/worktree lifecycle data. Add failure-path cleanup assertions for CLI timeout/nonzero exit, malformed output, schema failure, repair exhaustion, and converter failure.
- Preserve existing temporary-mode and artifact separation tests.

# Verification

1. Run focused workspace/runtime tests, then the full Claude CLI planning test group.
2. Run `python -m ruff check app tests requirement_planning scripts` and `python -m compileall app tests requirement_planning`.
3. Run the project smoke check if application wiring changes.
4. Manually replay the failed complexity prompt with the full Claude Code command from a target-project worktree, using `stream-json --verbose` for diagnostics; verify Claude sees the target Git root, no longer discovers `C:\Users\cc\.git`, and completes within the configured timeout.
5. Check `git worktree list` before and after successful and failed planning runs to verify no stale worktree registrations remain. Report dirty-tree semantics and any skipped checks explicitly.

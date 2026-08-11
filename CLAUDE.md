# Task Manager Agent Guide

## Scope
- Python `app/` contains FastAPI, SQLite repositories, services, Temporal activities, and workers.
- `requirement_planning/` is pure planning logic plus isolated agent adapters.
- `app/static/ui/` is the no-build HTML/CSS/JavaScript prototype.
- YAML runtime inputs are `runtime_limits.yaml`, `human_gate_policy.yaml`, and `agent_backend_profiles.yaml`.
- Consult `@./DOCS/current-architecture-overview.md`, `@./DOCS/environment-reference.md`, and `@./DOCS/production-deployment.md`.
- CodeGraph is available; use it before broad source searches.

## Commands
```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check app tests requirement_planning scripts
```
```powershell
python scripts/smoke_check.py --expect degraded
python -m compileall app tests requirement_planning
```
```powershell
temporal server start-dev
python -m app.temporal_app.worker
uvicorn app.main:app --reload
```

## Architecture
- `app/main.py` creates the FastAPI app; `app/api/` owns routes, schemas, auth, and presenters.
- `app/db/` owns SQLite schema, connections, and `TaskRepository`; use disposable databases in tests.
- `app/services/` owns scheduling, reconciliation, patch queues, observability, and plan execution.
- `app/temporal_app/workflows.py` must remain deterministic; put database, filesystem, git, network, clocks, and agent calls in `app/temporal_app/activities.py` or services, and keep file-mutating or agent-invoking graph activities single-attempt because replay is not retry-safe.
- `requirement_planning/core/` must not import `app`, FastAPI, Temporal, subprocess, or Anthropic; validate through `plan_requirement_rule_only()` and `normalize_plan()`.
- Agent integrations use `requirement_planning/adapters/claude_cli/` or `app/platform_nodes/agent_backends/`; preserve schema validation, bounded timeouts, redacted traces, and retry limits.
- Workflow definitions live in `app/workflows/defaults/`; validate YAML through `app/workflows/validator.py` and respect declared permissions.

## Change discipline
- Keep API compatibility and use existing presenter/schema patterns.
- Preserve human gates, resource locks, spec freeze, patch queue, and worktree isolation.
- Add focused tests beside affected behavior under `tests/`; run broader pytest for shared changes.
- Do not delete `task_manager.db`, `*.db-wal`, or `*.db-shm`; use disposable `tmp_path` databases.
- Do not reset, clean, push, merge, or publish without explicit approval.
- Report changed files, commands run, failures, skipped checks, and remaining risks.

<!-- caliber:managed:pre-commit -->
## Before Committing

**IMPORTANT:** Before every git commit, you MUST ensure Caliber syncs agent configs with the latest code changes.

First, check if the pre-commit hook is already installed:
```bash
grep -q "caliber" .git/hooks/pre-commit 2>/dev/null && echo "hook-active" || echo "no-hook"
```

- If **hook-active**: the hook handles sync automatically — just commit normally. Tell the user: "Caliber will sync your agent configs automatically via the pre-commit hook."
- If **no-hook**: run Caliber manually before committing:
  1. Tell the user: "Caliber: Syncing agent configs with your latest changes..."
  2. Run: `caliber refresh && git add CALIBER_LEARNINGS.md CLAUDE.md .claude/ .cursor/ .cursorrules AGENTS.md .agents/ 2>/dev/null`
  3. After it completes, briefly tell the user what Caliber updated. Then proceed with the commit.

**Valid `caliber refresh` options:** `--quiet` (suppress output) and `--dry-run` (preview without writing). Do not pass any other flags — options like `--auto-approve`, `--debug`, or `--force` do not exist and will cause errors.

**`caliber config`** takes no flags — it runs an interactive provider setup. Do not pass `--provider`, `--api-key`, or `--endpoint`.

If `caliber` is not found, tell the user: "This project uses Caliber for agent config sync. Run /setup-caliber to get set up."
<!-- /caliber:managed:pre-commit -->

<!-- caliber:managed:learnings -->
## Session Learnings

Read `CALIBER_LEARNINGS.md` for patterns and anti-patterns learned from previous sessions.
These are auto-extracted from real tool usage — treat them as project-specific rules.
<!-- /caliber:managed:learnings -->

<!-- caliber:managed:model-config -->
## Model Configuration

Recommended default: `claude-sonnet-4-6` with high effort (stronger reasoning; higher cost and latency than smaller models).
Smaller/faster models trade quality for speed and cost — pick what fits the task.
Pin your choice (`/model` in Claude Code, or `CALIBER_MODEL` when using Caliber with an API provider) so upstream default changes do not silently change behavior.

<!-- /caliber:managed:model-config -->

## Context efficiency

- Prefer the smallest relevant context. Do not load unrelated skills, files, logs, or tool documentation.
- For repository investigations, use CodeGraph or targeted reads before broad searches.
- Delegate only when the task is genuinely parallel or broad.
- Require subagents to return concise conclusions with file:line evidence; do not forward full transcripts, prompts, database rows, or logs.
- After a fact is confirmed, summarize it once and refer to the summary instead of repeating the evidence.
- When a task is diagnostic, report findings and stop; do not modify files unless requested.
- Before adding a skill or agent, check whether its scope is relevant to the task.

## Context and output limits

- Never print an entire large file, log, JSON response, database dump, or build artifact.
- For logs, use targeted searches, `tail -n 200`, or small line ranges.
- For source files, inspect only relevant functions or line ranges.
- Do not output images as base64 or data URLs.
- Do not read binary files into the conversation.
- For large JSON, use `jq` to select only necessary fields.
- Before a long task phase ends, update `HANDOFF.md` with current status,
  decisions, modified files, unresolved issues, and next steps.



<!-- caliber:managed:sync -->
## Context Sync

This project uses [Caliber](https://github.com/caliber-ai-org/ai-setup) to keep AI agent configs in sync across Claude Code, Cursor, Copilot, and Codex.
Configs update automatically before each commit via `caliber refresh`.
If the pre-commit hook is not set up, run `/setup-caliber` to configure everything automatically.
<!-- /caliber:managed:sync -->


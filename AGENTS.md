# Codex Coordination Guide

## Repository map
- `app/main.py` and `app/api/` provide FastAPI and the prototype UI.
- `app/db/` provides SQLite persistence through `TaskRepository`.
- `app/services/` provides scheduling, reconciliation, patch queues, locks, and observability.
- `app/temporal_app/` provides deterministic workflows and side-effecting activities.
- `requirement_planning/core/` is pure; adapters and project context stay outside it.
- Runtime policy files are `runtime_limits.yaml`, `human_gate_policy.yaml`, and `agent_backend_profiles.yaml`.
- Use CodeGraph before broad searches and coordinate cross-agent edits through this file.

## Verification
```powershell
python -m pytest -q
python -m ruff check app tests requirement_planning scripts
```
```powershell
python scripts/smoke_check.py --expect degraded
```

## Rules
- Add focused tests under `tests/` and preserve existing API, gate, lock, and recovery semantics.
- Never put SQLite, filesystem, git, network, subprocess, or time calls in `app/temporal_app/workflows.py`; keep file-mutating or agent-invoking graph activities single-attempt because replay is not retry-safe.
- Keep `requirement_planning/core/` free of `app`, FastAPI, Temporal, subprocess, and Anthropic imports.
- Use isolated or disposable databases; never remove `task_manager.db` or its WAL/SHM files.
- Do not reset, clean, merge, push, or publish without explicit approval.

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
  2. Run: `caliber refresh && git add CLAUDE.md .claude/ .cursor/ .cursorrules .github/copilot-instructions.md .github/instructions/ AGENTS.md CALIBER_LEARNINGS.md .agents/ .opencode/ 2>/dev/null`
  3. After it completes, briefly tell the user what Caliber updated. Then proceed with the commit.

**Valid `caliber refresh` options:** `--quiet` (suppress output) and `--dry-run` (preview without writing). Do not pass any other flags — options like `--auto-approve`, `--debug`, or `--force` do not exist and will cause errors.

**`caliber config`** takes no flags — it runs an interactive provider setup. Do not pass `--provider`, `--api-key`, or `--endpoint`.

If `caliber` is not found, read `.agents/skills/setup-caliber/SKILL.md` and follow its instructions to install Caliber.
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

<!-- caliber:managed:sync -->
## Context Sync

This project uses [Caliber](https://github.com/caliber-ai-org/ai-setup) to keep AI agent configs in sync across Claude Code, Cursor, Copilot, and Codex.
Configs update automatically before each commit via `caliber refresh`.
If the pre-commit hook is not set up, read `.agents/skills/setup-caliber/SKILL.md` and follow the setup instructions.
<!-- /caliber:managed:sync -->

# Data retention and cost policy

This policy is the Phase 07 baseline for internal production trials. It defines defaults; automated cleanup can be added later as a scheduled maintenance task once operators confirm acceptable retention windows.

## Retention defaults

| Data | Default retention | Notes |
| --- | --- | --- |
| Audit events | 180 days | Keep enough history for approval, config, recovery, and execution-control investigations. |
| Diagnostics logs | Size-based rotation | Governed by `DIAGNOSTICS_LOG_MAX_BYTES` and `DIAGNOSTICS_LOG_BACKUP_COUNT`. |
| Task events | 180 days after task terminal state | Needed for execution debugging and delivery reports. |
| Artifacts | 180 days after task terminal state | Delivery artifacts may include summaries and should be treated as internal data. |
| Workflow runs/node runs | 180 days after terminal state | Required for recovery/debugging while work is active. |
| WorkItem plans and materialized links | Project lifetime | Plans are part of durable project history. |
| Patch sets/apply attempts/integration runs | 180 days after integration terminal state | Retain enough data to explain merged/rejected integration decisions. |
| Planning agent traces | 30-90 days | Shorter retention because traces may contain prompts, paths, and model output. |
| Budget usage | 400 days | Enables daily/monthly trend and year-over-year review. |
| SQLite backups | 7 daily + 4 weekly | Adjust for team recovery requirements. |

## Cost controls

Existing controls to use before enabling autonomous or high-volume runs:

- `runtime_limits.yaml`: task concurrency, resource lock TTL, reclaim settings, auto-execution scope.
- `project_agents.daily_budget`: project-agent budget guardrail.
- `budget_usage`: persisted usage observations.
- `VERIFY_TIMEOUT_SECONDS`: bounds external verification commands.
- `CLAUDE_MAX_TOKENS` and `CLAUDE_EFFORT`: model call budget controls.

## Runaway detection

Operators should investigate when any of these happen:

- A project agent repeatedly wakes without producing terminal runs.
- A work item execution run stays active while no task status changes.
- Budget usage grows while task/event counts do not progress.
- Resource locks remain stale beyond configured TTL.
- Verification/autofix loops repeatedly touch the same work package.

## Cleanup automation direction

A future cleanup command should support dry-run and explicit cutoff dates for:

- terminal workflow/task events and artifacts,
- old planning traces,
- released/expired resource locks,
- terminal integration runs and patch attempts,
- diagnostics log files beyond rotation policy.

Cleanup must never remove active tasks, active execution runs, active resource locks, pending approvals, or currently referenced patch sets.

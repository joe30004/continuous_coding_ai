# Environment reference

All variables are read through `app.config.Settings` from process environment and `.env`.

## Database

- `SQLITE_PATH`: SQLite database path. Relative paths resolve from project root. Use a persistent volume in production-like deployments.

## Temporal

- `TEMPORAL_ADDRESS`: Temporal frontend address, default `localhost:7233`.
- `TEMPORAL_NAMESPACE`: Temporal namespace, default `default`.
- `TEMPORAL_TASK_QUEUE`: main/control worker task queue, default `task-manager`.
- `TEMPORAL_AGENT_TASK_QUEUE`: graph/agent activity worker task queue, default `task-manager-agent`. Must be distinct from `TEMPORAL_TASK_QUEUE`.
- `TEMPORAL_WORKER_MODE`: worker roles started by `python -m app.temporal_app.worker`: `all`/`both` starts main and agent pollers in one process, `main` starts workflow/control activities only, and `agent` starts graph activities only. Default `all` preserves local single-command startup.

## Worker runtime

- `WORKER_HEARTBEAT_INTERVAL_SECONDS`: worker heartbeat write interval.
- `WORKER_HEARTBEAT_STALE_AFTER_SECONDS`: age after which readiness reports worker as stale.
- `WORKER_RECONCILE_INTERVAL_SECONDS`: background reconciliation interval.
- `WORKER_RUNTIME_COMPONENT_NAME`: runtime component key reported by the worker.

## Verification and agent runtime

- `VERIFY_COMMAND`: command used by verification nodes.
- `VERIFY_TIMEOUT_SECONDS`: verification timeout.
- `CLAUDE_MODEL`: default Claude model for agent backends.
- `CLAUDE_MAX_TOKENS`: max tokens for Claude calls where applicable.
- `CLAUDE_EFFORT`: effort level for Claude-capable backends.
- `TASK_GRAPH_RUNNER_MODE`: `real` or simulated runner mode.
- `TASK_GRAPH_SIMULATED_DELAY_SECONDS`: simulated mode delay.
- `TASK_GRAPH_SIMULATED_STATUS`: simulated terminal status.
- `TASK_GRAPH_SIMULATED_FAILED_TASK_IDS`: comma-separated task IDs that simulated mode should fail.

## Runtime configuration files

- `AGENT_BACKEND_PROFILES_PATH`: local CLI/backend profile YAML path.
- `RUNTIME_LIMITS_PATH`: runtime limits YAML path.
- `HUMAN_GATE_POLICY_CONFIG_PATH`: human gate policy YAML path.

## Diagnostics

- `DIAGNOSTICS_ENABLED`: enable diagnostic log endpoints and logging.
- `DIAGNOSTICS_LOG_DIR`: diagnostics log directory.
- `DIAGNOSTICS_LOG_LEVEL`: logging level.
- `DIAGNOSTICS_LOG_MAX_BYTES`: rotation threshold per log file.
- `DIAGNOSTICS_LOG_BACKUP_COUNT`: rotated log file count.
- `DIAGNOSTICS_FAILURE_TAIL_CHARS`: default tail size exposed by diagnostics endpoints.

## API authentication

- `API_AUTH_ENABLED`: when `true`, protected API routes require identity.
- `API_DEV_TOKEN`: internal trial bearer token. Do not commit real values.
- `API_BOOTSTRAP_ADMIN_USER_ID`: user id assigned to the dev token principal.
- `API_BOOTSTRAP_ADMIN_DISPLAY_NAME`: display name assigned to the dev token principal.
- `API_BOOTSTRAP_ADMIN_EMAIL`: optional email for the dev token principal.
- `API_TRUSTED_IDENTITY_HEADERS_ENABLED`: when `true`, accepts trusted reverse-proxy identity headers. Only enable behind a proxy that strips client-supplied spoofed headers.

Trusted identity headers:

- `X-Task-Manager-User-Id`
- `X-Task-Manager-User-Email`
- `X-Task-Manager-User-Name`
- `X-Task-Manager-User-Role`

## Smoke checks

- `TASK_MANAGER_SMOKE_API_KEY`: bearer token used by `scripts/smoke_check.py` when auth is enabled.

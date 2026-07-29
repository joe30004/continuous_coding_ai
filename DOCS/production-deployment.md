# Production deployment guide

This project is still a team/internal production-trial service, not a multi-tenant SaaS. A production-like deployment should run three long-lived components:

1. FastAPI API: `uvicorn app.main:app --host 0.0.0.0 --port 8000`
2. Temporal server or an externally managed Temporal namespace.
3. Temporal worker: `python -m app.temporal_app.worker`

## Startup order

1. Provision a persistent SQLite volume and diagnostics log directory.
2. Start Temporal or verify `TEMPORAL_ADDRESS` is reachable.
3. Start the API; it initializes SQLite schema and built-in workflow definitions.
4. Start the worker with the same `SQLITE_PATH`, `TEMPORAL_NAMESPACE`, and `TEMPORAL_TASK_QUEUE`.
5. Run smoke checks:

```bash
python scripts/smoke_check.py --expect degraded
python scripts/smoke_check.py --expect worker
```

If `API_AUTH_ENABLED=true`, pass `--api-key` or set `TASK_MANAGER_SMOKE_API_KEY`.

## Health endpoints

- `GET /live`: liveness only. It returns 200 if the API process can serve requests.
- `GET /health`: backward-compatible basic health endpoint, currently `{"status":"ok"}`.
- `GET /ready`: readiness for dependencies. SQLite and Temporal are hard checks. Worker status is reported separately as `ok`, `stale`, or `unavailable` so operators can distinguish API readiness from execution capacity.

Keep `/live` public for orchestrators. Expose `/ready` only on trusted networks if dependency details are sensitive.

## Authentication

For internal trial deployments, enable token authentication:

```env
API_AUTH_ENABLED=true
API_DEV_TOKEN=replace-with-secret
API_BOOTSTRAP_ADMIN_USER_ID=admin
API_BOOTSTRAP_ADMIN_DISPLAY_NAME=API Admin
```

Use `Authorization: Bearer <token>` or `X-API-Key: <token>`. Reverse-proxy identity headers are available only when explicitly enabled with `API_TRUSTED_IDENTITY_HEADERS_ENABLED=true`; only enable this behind a trusted proxy that strips spoofed client headers.

## Persistence and backup

SQLite remains the supported runtime database for this phase. Use a durable volume for `SQLITE_PATH` and back it up regularly. Before backup, prefer stopping API/worker or using SQLite online backup tooling so WAL files are captured consistently.

Diagnostics logs are written under `DIAGNOSTICS_LOG_DIR` and rotated by byte size and backup count. Treat these logs as operational data that may contain task titles, errors, paths, and summaries.

## Operational runbook

- Check liveness: `curl http://localhost:8000/live`
- Check readiness: `curl http://localhost:8000/ready`
- Run degraded smoke: `python scripts/smoke_check.py --expect degraded`
- Run full worker smoke: start Temporal, API, worker, then run `python scripts/smoke_check.py --expect worker`
- Rotate API token: update environment, restart API, then rerun smoke.
- Inspect logs: use protected diagnostics endpoints or read files in `DIAGNOSTICS_LOG_DIR` on the host.

## Trial limitations

- No OIDC/SSO yet; token and trusted-header auth are the minimum supported mechanisms.
- No Postgres backend yet; see `DOCS/sqlite-to-postgres-migration-evaluation.md`.
- Project roles are coarse-grained and intended for internal teams.
- Run one API writer topology unless SQLite write contention has been tested for the deployment workload.

# SQLite to Postgres migration evaluation

Phase 07 keeps SQLite as the supported runtime database and documents the migration path toward Postgres. Postgres should be introduced before multi-tenant use, multiple API writer instances, or high write-concurrency production workloads.

## Current SQLite coupling

Primary files:

- `app/db/connection.py`
- `app/db/schema.py`
- `app/db/repository.py`
- `app/db/repositories/resource_locks.py`

Observed SQLite-specific patterns:

- Direct `sqlite3` connection and `sqlite3.Row` usage.
- `PRAGMA foreign_keys`, `PRAGMA busy_timeout`, and WAL setup.
- Inline DDL with `CREATE TABLE IF NOT EXISTS` and hand-written migration helpers.
- `INTEGER PRIMARY KEY AUTOINCREMENT` IDs for some event/artifact tables.
- `?` SQL placeholders throughout repository code.
- SQLite upsert and partial-index syntax, including `ON CONFLICT ... WHERE` patterns.
- JSON stored as TEXT via repository JSON helpers.
- Timestamps stored as text.
- Transaction semantics such as `BEGIN IMMEDIATE` for write coordination.
- Resource lock correctness currently depends on SQLite unique indexes and transaction behavior.

## Migration prerequisites

1. Introduce a schema migration/versioning tool such as Alembic, or a project-specific migration runner with explicit versions.
2. Add a database abstraction boundary before adding a second backend. Keep repository call semantics stable for services and API routes.
3. Decide JSON strategy: Postgres `jsonb` for queryable data or text for compatibility.
4. Normalize timestamp handling to timezone-aware values with consistent serialization.
5. Review every `ON CONFLICT`, partial index, and lock-acquisition query under Postgres isolation.
6. Add concurrent write tests for task start, execution-run continuation, resource locks, and audit writes.
7. Add backup/restore and rollback procedures before moving production data.

## Recommended target

- Use Postgres with a connection pool for team deployments with multiple API/worker processes.
- Keep SQLite for local development and single-node internal trials.
- Prefer dual-backend tests only after repository SQL is isolated enough to avoid two divergent implementations.

## Risk areas to test first

- Resource lock acquisition and stale reclaim.
- Workflow start outbox ack/fail paths.
- Materialized DAG scheduler ready-task selection under concurrent starts.
- Audit event append under high mutation volume.
- Integration arbiter and patch-set state transitions.

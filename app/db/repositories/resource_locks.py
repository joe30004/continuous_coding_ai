from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import open_connection
from app.db.repository import (
    RESOURCE_LOCK_ACTIVE,
    RESOURCE_LOCK_EXCLUSIVE,
    RESOURCE_LOCK_EXPIRED,
    RESOURCE_LOCK_MODES,
    RESOURCE_LOCK_RELEASED,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_SUCCEEDED,
    ResourceLockConflictError,
    ResourceLockRecord,
    _bounded_json_dumps,
    _decode_json,
    _resource_lock_from_row,
    _timestamp_after_seconds,
    current_timestamp,
)
from app.workflows.isolation import (
    parse_path_resource_key,
    path_resource_keys_overlap,
)


def _normalize_resource_lock_mode(mode: str | None) -> str:
    normalized = str(mode or RESOURCE_LOCK_EXCLUSIVE).strip().lower() or RESOURCE_LOCK_EXCLUSIVE
    if normalized not in RESOURCE_LOCK_MODES:
        raise ValueError(f"Unsupported resource lock mode: {normalized}")
    return normalized


def _resource_lock_modes_conflict(requested_mode: str, active_mode: str) -> bool:
    return requested_mode == RESOURCE_LOCK_EXCLUSIVE or active_mode == RESOURCE_LOCK_EXCLUSIVE


def _resource_lock_conflict_reason(requested_mode: str, active_mode: str, *, path_overlap: bool) -> str:
    prefix = "path_overlap" if path_overlap else "exact_key"
    if requested_mode == RESOURCE_LOCK_EXCLUSIVE and active_mode == RESOURCE_LOCK_EXCLUSIVE:
        return f"{prefix}_exclusive_conflict"
    return f"{prefix}_shared_exclusive_conflict"


class ResourceLockRepository:
    def __init__(self, sqlite_path: str) -> None:
        self.sqlite_path = sqlite_path

    def acquire_resource_lock(
        self,
        *,
        project_id: str,
        resource_key: str,
        holder_type: str,
        holder_id: str,
        task_id: str | None = None,
        workflow_run_id: str | None = None,
        mode: str = RESOURCE_LOCK_EXCLUSIVE,
        ttl_seconds: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ResourceLockRecord:
        now = current_timestamp()
        mode = _normalize_resource_lock_mode(mode)
        expires_at = _timestamp_after_seconds(now, ttl_seconds)
        with open_connection(self.sqlite_path) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                active_rows = connection.execute(
                    """
                    SELECT * FROM resource_locks
                    WHERE project_id = ? AND resource_key = ? AND status = ?
                    ORDER BY acquired_at ASC
                    """,
                    (project_id, resource_key, RESOURCE_LOCK_ACTIVE),
                ).fetchall()
                for active_row in active_rows:
                    active_lock = _resource_lock_from_row(active_row)
                    if active_lock.holder_type == holder_type and active_lock.holder_id == holder_id:
                        if active_lock.mode == mode or active_lock.mode == RESOURCE_LOCK_EXCLUSIVE:
                            existing_metadata = active_lock.metadata or {}
                            if metadata:
                                existing_metadata.update(metadata)
                            connection.execute(
                                """
                                UPDATE resource_locks
                                SET heartbeat_at = ?, expires_at = ?, metadata_json = ?
                                WHERE id = ? AND status = ?
                                """,
                                (
                                    now,
                                    expires_at,
                                    _bounded_json_dumps(existing_metadata) if existing_metadata else None,
                                    active_lock.id,
                                    RESOURCE_LOCK_ACTIVE,
                                ),
                            )
                            row = connection.execute(
                                "SELECT * FROM resource_locks WHERE id = ?",
                                (active_lock.id,),
                            ).fetchone()
                            return _resource_lock_from_row(row)
                        raise ResourceLockConflictError(
                            resource_key,
                            active_lock,
                            requested_mode=mode,
                            conflict_reason=_resource_lock_conflict_reason(
                                mode,
                                active_lock.mode,
                                path_overlap=False,
                            ),
                        )
                    if _resource_lock_modes_conflict(mode, active_lock.mode):
                        raise ResourceLockConflictError(
                            resource_key,
                            active_lock,
                            requested_mode=mode,
                            conflict_reason=_resource_lock_conflict_reason(
                                mode,
                                active_lock.mode,
                                path_overlap=False,
                            ),
                        )
    
                path_key = parse_path_resource_key(resource_key)
                if path_key is not None:
                    rows = connection.execute(
                        """
                        SELECT * FROM resource_locks
                        WHERE project_id = ? AND status = ? AND resource_key LIKE ?
                        ORDER BY acquired_at ASC
                        """,
                        (project_id, RESOURCE_LOCK_ACTIVE, f"path:{project_id}:%"),
                    ).fetchall()
                    for row in rows:
                        active_lock = _resource_lock_from_row(row)
                        if active_lock.resource_key == resource_key:
                            continue
                        if active_lock.holder_type == holder_type and active_lock.holder_id == holder_id:
                            continue
                        if path_resource_keys_overlap(resource_key, active_lock.resource_key) and _resource_lock_modes_conflict(
                            mode,
                            active_lock.mode,
                        ):
                            raise ResourceLockConflictError(
                                resource_key,
                                active_lock,
                                requested_resource_key=resource_key,
                                blocking_resource_key=active_lock.resource_key,
                                requested_mode=mode,
                                conflict_reason=_resource_lock_conflict_reason(
                                    mode,
                                    active_lock.mode,
                                    path_overlap=True,
                                ),
                            )
    
                lock_id = str(uuid4())
                connection.execute(
                    """
                    INSERT INTO resource_locks (
                      id,
                      project_id,
                      resource_key,
                      mode,
                      holder_type,
                      holder_id,
                      task_id,
                      workflow_run_id,
                      acquired_at,
                      expires_at,
                      heartbeat_at,
                      status,
                      metadata_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lock_id,
                        project_id,
                        resource_key,
                        mode,
                        holder_type,
                        holder_id,
                        task_id,
                        workflow_run_id,
                        now,
                        expires_at,
                        now,
                        RESOURCE_LOCK_ACTIVE,
                        _bounded_json_dumps(metadata),
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM resource_locks WHERE id = ?",
                    (lock_id,),
                ).fetchone()
            except sqlite3.IntegrityError:
                active_rows = connection.execute(
                    """
                    SELECT * FROM resource_locks
                    WHERE project_id = ? AND resource_key = ? AND status = ?
                    ORDER BY acquired_at ASC
                    """,
                    (project_id, resource_key, RESOURCE_LOCK_ACTIVE),
                ).fetchall()
                for active_row in active_rows:
                    active_lock = _resource_lock_from_row(active_row)
                    if _resource_lock_modes_conflict(mode, active_lock.mode):
                        raise ResourceLockConflictError(
                            resource_key,
                            active_lock,
                            requested_mode=mode,
                            conflict_reason=_resource_lock_conflict_reason(
                                mode,
                                active_lock.mode,
                                path_overlap=False,
                            ),
                        ) from None
                raise
        return _resource_lock_from_row(row)
    
    def release_resource_locks_for_holder(
        self,
        *,
        holder_type: str,
        holder_id: str,
        status: str = RESOURCE_LOCK_RELEASED,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM resource_locks
                WHERE holder_type = ? AND holder_id = ? AND status = ?
                """,
                (holder_type, holder_id, RESOURCE_LOCK_ACTIVE),
            ).fetchall()
            released_count = 0
            for row in rows:
                existing_metadata = _decode_json(row["metadata_json"]) or {}
                if metadata:
                    existing_metadata.update(metadata)
                cursor = connection.execute(
                    """
                    UPDATE resource_locks
                    SET status = ?, released_at = ?, metadata_json = ?
                    WHERE id = ? AND status = ?
                    """,
                    (
                        status,
                        now,
                        _bounded_json_dumps(existing_metadata) if existing_metadata else None,
                        row["id"],
                        RESOURCE_LOCK_ACTIVE,
                    ),
                )
                released_count += max(0, cursor.rowcount)
        return released_count
    
    def heartbeat_resource_locks_for_holder(
        self,
        *,
        holder_type: str,
        holder_id: str,
        ttl_seconds: int | None,
        metadata: dict[str, Any] | None = None,
    ) -> list[ResourceLockRecord]:
        now = current_timestamp()
        expires_at = _timestamp_after_seconds(now, ttl_seconds)
        renewed_ids: list[str] = []
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM resource_locks
                WHERE holder_type = ? AND holder_id = ? AND status = ?
                ORDER BY acquired_at ASC
                """,
                (holder_type, holder_id, RESOURCE_LOCK_ACTIVE),
            ).fetchall()
            for row in rows:
                existing_metadata = _decode_json(row["metadata_json"]) or {}
                if metadata:
                    existing_metadata.update(metadata)
                connection.execute(
                    """
                    UPDATE resource_locks
                    SET heartbeat_at = ?, expires_at = ?, metadata_json = ?
                    WHERE id = ? AND status = ?
                    """,
                    (
                        now,
                        expires_at,
                        _bounded_json_dumps(existing_metadata) if existing_metadata else None,
                        row["id"],
                        RESOURCE_LOCK_ACTIVE,
                    ),
                )
                renewed_ids.append(row["id"])
            if not renewed_ids:
                return []
            placeholders = ",".join("?" for _ in renewed_ids)
            renewed_rows = connection.execute(
                f"SELECT * FROM resource_locks WHERE id IN ({placeholders}) ORDER BY acquired_at ASC",
                tuple(renewed_ids),
            ).fetchall()
        return [_resource_lock_from_row(row) for row in renewed_rows]
    
    def expire_stale_resource_locks(
        self,
        *,
        limit: int = 200,
        now: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> list[ResourceLockRecord]:
        limit = max(1, min(limit, 500))
        expired_at = now or current_timestamp()
        expired_ids: list[str] = []
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM resource_locks
                WHERE status = ? AND expires_at IS NOT NULL AND expires_at <= ?
                ORDER BY expires_at ASC, acquired_at ASC
                LIMIT ?
                """,
                (RESOURCE_LOCK_ACTIVE, expired_at, limit),
            ).fetchall()
            for row in rows:
                existing_metadata = _decode_json(row["metadata_json"]) or {}
                existing_metadata.update(
                    {
                        "expire_reason": "ttl_elapsed",
                        "expired_by": "reconciler",
                    }
                )
                if metadata:
                    existing_metadata.update(metadata)
                connection.execute(
                    """
                    UPDATE resource_locks
                    SET status = ?, released_at = ?, metadata_json = ?
                    WHERE id = ? AND status = ?
                    """,
                    (
                        RESOURCE_LOCK_EXPIRED,
                        expired_at,
                        _bounded_json_dumps(existing_metadata),
                        row["id"],
                        RESOURCE_LOCK_ACTIVE,
                    ),
                )
                expired_ids.append(row["id"])
            if not expired_ids:
                return []
            placeholders = ",".join("?" for _ in expired_ids)
            expired_rows = connection.execute(
                f"SELECT * FROM resource_locks WHERE id IN ({placeholders}) ORDER BY released_at ASC",
                tuple(expired_ids),
            ).fetchall()
        return [_resource_lock_from_row(row) for row in expired_rows]
    
    def release_resource_locks_for_terminal_task_holders(
        self,
        *,
        limit: int = 200,
        now: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> list[ResourceLockRecord]:
        limit = max(1, min(limit, 500))
        released_at = now or current_timestamp()
        released_ids: list[str] = []
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT resource_locks.*, tasks.status AS holder_task_status
                FROM resource_locks
                JOIN tasks ON tasks.id = resource_locks.task_id
                WHERE resource_locks.status = ?
                  AND resource_locks.task_id IS NOT NULL
                  AND tasks.status IN (?, ?, ?, ?)
                ORDER BY resource_locks.acquired_at ASC
                LIMIT ?
                """,
                (
                    RESOURCE_LOCK_ACTIVE,
                    TASK_STATUS_SUCCEEDED,
                    TASK_STATUS_FAILED,
                    TASK_STATUS_DEAD_LETTER,
                    TASK_STATUS_CANCELLED,
                    limit,
                ),
            ).fetchall()
            for row in rows:
                existing_metadata = _decode_json(row["metadata_json"]) or {}
                existing_metadata.update(
                    {
                        "release_reason": "holder_terminal",
                        "released_by": "reconciler",
                        "holder_task_status": row["holder_task_status"],
                    }
                )
                if metadata:
                    existing_metadata.update(metadata)
                connection.execute(
                    """
                    UPDATE resource_locks
                    SET status = ?, released_at = ?, metadata_json = ?
                    WHERE id = ? AND status = ?
                    """,
                    (
                        RESOURCE_LOCK_RELEASED,
                        released_at,
                        _bounded_json_dumps(existing_metadata),
                        row["id"],
                        RESOURCE_LOCK_ACTIVE,
                    ),
                )
                released_ids.append(row["id"])
            if not released_ids:
                return []
            placeholders = ",".join("?" for _ in released_ids)
            released_rows = connection.execute(
                f"SELECT * FROM resource_locks WHERE id IN ({placeholders}) ORDER BY released_at ASC",
                tuple(released_ids),
            ).fetchall()
        return [_resource_lock_from_row(row) for row in released_rows]
    
    def list_active_resource_locks_for_task(self, task_id: str) -> list[ResourceLockRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM resource_locks
                WHERE task_id = ? AND status = ?
                ORDER BY acquired_at ASC
                """,
                (task_id, RESOURCE_LOCK_ACTIVE),
            ).fetchall()
        return [_resource_lock_from_row(row) for row in rows]
    
    def list_resource_locks(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        resource_key_prefix: str | None = None,
        holder_type: str | None = None,
        task_id: str | None = None,
        limit: int = 200,
        newest_first: bool = False,
    ) -> list[ResourceLockRecord]:
        limit = max(1, min(limit, 500))
        clauses: list[str] = []
        parameters: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        if resource_key_prefix is not None:
            clauses.append("resource_key LIKE ?")
            parameters.append(f"{resource_key_prefix}%")
        if holder_type is not None:
            clauses.append("holder_type = ?")
            parameters.append(holder_type)
        if task_id is not None:
            clauses.append("task_id = ?")
            parameters.append(task_id)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_direction = "DESC" if newest_first else "ASC"
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM resource_locks
                {where_clause}
                ORDER BY acquired_at {order_direction}, id {order_direction}
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_resource_lock_from_row(row) for row in rows]
    
    def list_active_resource_locks(
        self,
        *,
        project_id: str | None = None,
        resource_key_prefix: str | None = None,
        holder_type: str | None = None,
        task_id: str | None = None,
        limit: int = 200,
    ) -> list[ResourceLockRecord]:
        return self.list_resource_locks(
            project_id=project_id,
            status=RESOURCE_LOCK_ACTIVE,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
        )
    
    def list_stale_resource_locks(
        self,
        *,
        project_id: str | None = None,
        resource_key_prefix: str | None = None,
        holder_type: str | None = None,
        task_id: str | None = None,
        limit: int = 200,
        now: str | None = None,
    ) -> list[ResourceLockRecord]:
        limit = max(1, min(limit, 500))
        cutoff = now or current_timestamp()
        clauses = ["status = ?", "expires_at IS NOT NULL", "expires_at <= ?"]
        parameters: list[Any] = [RESOURCE_LOCK_ACTIVE, cutoff]
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if resource_key_prefix is not None:
            clauses.append("resource_key LIKE ?")
            parameters.append(f"{resource_key_prefix}%")
        if holder_type is not None:
            clauses.append("holder_type = ?")
            parameters.append(holder_type)
        if task_id is not None:
            clauses.append("task_id = ?")
            parameters.append(task_id)
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM resource_locks
                WHERE {' AND '.join(clauses)}
                ORDER BY expires_at ASC, acquired_at ASC, id ASC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_resource_lock_from_row(row) for row in rows]
    
    def _active_resource_conflict_exists(
        self,
        connection,
        *,
        project_id: str,
        requested_resource_key: str,
        requested_mode: str = RESOURCE_LOCK_EXCLUSIVE,
    ) -> bool:
        requested_mode = _normalize_resource_lock_mode(requested_mode)
        if requested_resource_key.startswith("path:"):
            rows = connection.execute(
                """
                SELECT * FROM resource_locks
                WHERE project_id = ? AND status = ? AND resource_key LIKE ?
                ORDER BY acquired_at ASC
                """,
                (project_id, RESOURCE_LOCK_ACTIVE, f"path:{project_id}:%"),
            ).fetchall()
            return any(
                path_resource_keys_overlap(requested_resource_key, row["resource_key"])
                and _resource_lock_modes_conflict(requested_mode, str(row["mode"]))
                for row in rows
            )
        rows = connection.execute(
            """
            SELECT * FROM resource_locks
            WHERE project_id = ? AND resource_key = ? AND status = ?
            ORDER BY acquired_at ASC
            """,
            (project_id, requested_resource_key, RESOURCE_LOCK_ACTIVE),
        ).fetchall()
        return any(_resource_lock_modes_conflict(requested_mode, str(row["mode"])) for row in rows)
    

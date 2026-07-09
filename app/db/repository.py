from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.db.connection import open_connection

TASK_STATUS_CREATED = "CREATED"
TASK_STATUS_QUEUED = "QUEUED"
TASK_STATUS_RUNNING = "RUNNING"
TASK_STATUS_SUCCEEDED = "SUCCEEDED"
TASK_STATUS_FAILED = "FAILED"

STARTABLE_STATUSES = {TASK_STATUS_CREATED, TASK_STATUS_FAILED}

RUNTIME_COMPONENT_OK = "ok"
RUNTIME_COMPONENT_STOPPED = "stopped"
RUNTIME_COMPONENT_FAILED = "failed"
RUNTIME_COMPONENT_STALE = "stale"
RUNTIME_COMPONENT_UNAVAILABLE = "unavailable"

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class TaskRecord:
    id: str
    title: str
    description: str
    status: str
    workflow_id: str | None
    workflow_run_id: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class EventRecord:
    id: int
    task_id: str
    type: str
    message: str
    payload: dict[str, Any] | None
    created_at: str


@dataclass(frozen=True)
class ArtifactRecord:
    id: int
    task_id: str
    type: str
    name: str
    payload: dict[str, Any]
    created_at: str


@dataclass(frozen=True)
class TaskDetail:
    task: TaskRecord
    events: list[EventRecord]
    artifacts: list[ArtifactRecord]


@dataclass(frozen=True)
class RuntimeComponentRecord:
    name: str
    status: str
    last_seen_at: str
    detail: dict[str, Any] | None
    updated_at: str


@dataclass(frozen=True)
class RuntimeComponentHealth:
    name: str
    status: str
    detail: str
    last_seen_at: str | None = None
    age_seconds: float | None = None
    reported_status: str | None = None
    metadata: dict[str, Any] | None = None


def current_timestamp() -> str:
    return datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds")


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _format_timestamp(value: str) -> str:
    return _parse_timestamp(value).astimezone(SHANGHAI_TZ).isoformat(timespec="seconds")


def _decode_json(value: str | None) -> dict[str, Any] | None:
    if value is None:
        return None
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ValueError("stored JSON payload must be an object")
    return decoded


def _task_from_row(row: Any) -> TaskRecord:
    return TaskRecord(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        status=row["status"],
        workflow_id=row["workflow_id"],
        workflow_run_id=row["workflow_run_id"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _event_from_row(row: Any) -> EventRecord:
    return EventRecord(
        id=row["id"],
        task_id=row["task_id"],
        type=row["type"],
        message=row["message"],
        payload=_decode_json(row["payload_json"]),
        created_at=_format_timestamp(row["created_at"]),
    )


def _artifact_from_row(row: Any) -> ArtifactRecord:
    payload = _decode_json(row["payload_json"])
    return ArtifactRecord(
        id=row["id"],
        task_id=row["task_id"],
        type=row["type"],
        name=row["name"],
        payload=payload or {},
        created_at=_format_timestamp(row["created_at"]),
    )


def _runtime_component_from_row(row: Any) -> RuntimeComponentRecord:
    return RuntimeComponentRecord(
        name=row["name"],
        status=row["status"],
        last_seen_at=_format_timestamp(row["last_seen_at"]),
        detail=_decode_json(row["detail_json"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


class TaskRepository:
    def __init__(self, sqlite_path: str | None = None) -> None:
        self.sqlite_path = sqlite_path

    def create_task(self, title: str, description: str) -> TaskRecord:
        task_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO tasks (id, title, description, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (task_id, title, description, TASK_STATUS_CREATED, now, now),
            )
            self._append_event_in_connection(
                connection,
                task_id,
                "TASK_CREATED",
                "Task created",
                {"title": title},
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row)

    def get_task(self, task_id: str) -> TaskRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def list_tasks(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[TaskRecord]:
        limit = max(1, min(limit, 200))
        with open_connection(self.sqlite_path) as connection:
            if status:
                rows = connection.execute(
                    """
                    SELECT * FROM tasks
                    WHERE status = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (status, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM tasks
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [_task_from_row(row) for row in rows]

    def update_task_status(self, task_id: str, status: str) -> TaskRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, task_id),
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def set_workflow_metadata(
        self,
        task_id: str,
        *,
        workflow_id: str,
        workflow_run_id: str | None = None,
        status: str = TASK_STATUS_QUEUED,
    ) -> TaskRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE tasks
                SET workflow_id = ?, workflow_run_id = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (workflow_id, workflow_run_id, status, now, task_id),
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def append_event(
        self,
        task_id: str,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> EventRecord:
        with open_connection(self.sqlite_path) as connection:
            event_id = self._append_event_in_connection(
                connection,
                task_id,
                event_type,
                message,
                payload,
            )
            row = connection.execute(
                "SELECT * FROM task_events WHERE id = ?",
                (event_id,),
            ).fetchone()
        return _event_from_row(row)

    def create_artifact(
        self,
        task_id: str,
        artifact_type: str,
        name: str,
        payload: dict[str, Any],
    ) -> ArtifactRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                """
                INSERT INTO artifacts (task_id, type, name, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (task_id, artifact_type, name, json.dumps(payload), now),
            )
            artifact_id = int(cursor.lastrowid)
            event_payload: dict[str, Any] = {
                "artifact_id": artifact_id,
                "type": artifact_type,
                "name": name,
            }
            for key in ("schema_version", "stage", "stage_status"):
                if key in payload:
                    event_payload[key] = payload[key]
            self._append_event_in_connection(
                connection,
                task_id,
                "ARTIFACT_CREATED",
                f"Artifact created: {artifact_type}",
                event_payload,
            )
            row = connection.execute(
                "SELECT * FROM artifacts WHERE id = ?",
                (artifact_id,),
            ).fetchone()
        return _artifact_from_row(row)

    def get_task_detail(self, task_id: str) -> TaskDetail | None:
        with open_connection(self.sqlite_path) as connection:
            task_row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task_row:
                return None
            event_rows = connection.execute(
                "SELECT * FROM task_events WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            artifact_rows = connection.execute(
                "SELECT * FROM artifacts WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
        return TaskDetail(
            task=_task_from_row(task_row),
            events=[_event_from_row(row) for row in event_rows],
            artifacts=[_artifact_from_row(row) for row in artifact_rows],
        )

    def record_runtime_component_heartbeat(
        self,
        name: str,
        *,
        status: str = RUNTIME_COMPONENT_OK,
        detail: dict[str, Any] | None = None,
        now: str | None = None,
    ) -> RuntimeComponentRecord:
        timestamp = now or current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO runtime_components (
                  name,
                  status,
                  last_seen_at,
                  detail_json,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                  status = excluded.status,
                  last_seen_at = excluded.last_seen_at,
                  detail_json = excluded.detail_json,
                  updated_at = excluded.updated_at
                """,
                (
                    name,
                    status,
                    timestamp,
                    json.dumps(detail) if detail is not None else None,
                    timestamp,
                ),
            )
            row = connection.execute(
                "SELECT * FROM runtime_components WHERE name = ?",
                (name,),
            ).fetchone()
        return _runtime_component_from_row(row)

    def get_runtime_component(self, name: str) -> RuntimeComponentRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM runtime_components WHERE name = ?",
                (name,),
            ).fetchone()
        return _runtime_component_from_row(row) if row else None

    def get_runtime_component_health(
        self,
        name: str,
        *,
        stale_after_seconds: float,
        now: str | None = None,
    ) -> RuntimeComponentHealth:
        record = self.get_runtime_component(name)
        if record is None:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_UNAVAILABLE,
                detail="No worker heartbeat has been recorded",
            )

        current_time = _parse_timestamp(now or current_timestamp())
        last_seen_at = _parse_timestamp(record.last_seen_at)
        age_seconds = max(0.0, (current_time - last_seen_at).total_seconds())
        if record.status == RUNTIME_COMPONENT_FAILED:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_FAILED,
                detail="Worker reported a failure",
                last_seen_at=record.last_seen_at,
                age_seconds=age_seconds,
                reported_status=record.status,
                metadata=record.detail,
            )
        if record.status != RUNTIME_COMPONENT_OK:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_UNAVAILABLE,
                detail=f"Worker last reported {record.status}",
                last_seen_at=record.last_seen_at,
                age_seconds=age_seconds,
                reported_status=record.status,
                metadata=record.detail,
            )
        if age_seconds > stale_after_seconds:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_STALE,
                detail="Worker heartbeat is stale",
                last_seen_at=record.last_seen_at,
                age_seconds=age_seconds,
                reported_status=record.status,
                metadata=record.detail,
            )
        return RuntimeComponentHealth(
            name=name,
            status=RUNTIME_COMPONENT_OK,
            detail="Worker heartbeat is fresh",
            last_seen_at=record.last_seen_at,
            age_seconds=age_seconds,
            reported_status=record.status,
            metadata=record.detail,
        )

    def _append_event_in_connection(
        self,
        connection: Any,
        task_id: str,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None,
    ) -> int:
        now = current_timestamp()
        cursor = connection.execute(
            """
            INSERT INTO task_events (task_id, type, message, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                task_id,
                event_type,
                message,
                json.dumps(payload) if payload is not None else None,
                now,
            ),
        )
        return int(cursor.lastrowid)

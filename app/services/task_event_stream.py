from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from app.db.repository import TASK_TERMINAL_STATUSES, EventRecord, TaskRepository


class TaskEventStreamService:
    def __init__(
        self,
        *,
        poll_seconds: float = 0.75,
        heartbeat_seconds: float = 5.0,
        event_batch_limit: int = 100,
    ) -> None:
        self.poll_seconds = poll_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.event_batch_limit = event_batch_limit

    async def stream_events(
        self,
        repository: TaskRepository,
        task_id: str,
        *,
        last_event_id: int | None = None,
    ) -> AsyncIterator[str]:
        after_id = max(0, int(last_event_id or 0))
        last_emit = datetime.now(UTC)
        heartbeat_id = 0

        while True:
            events = repository.list_task_events_after(
                task_id,
                after_id,
                limit=self.event_batch_limit,
            )
            for event in events:
                yield self.format_task_event(event)
                after_id = event.id
                last_emit = datetime.now(UTC)

            task = repository.get_task(task_id)
            if task is None:
                return
            if task.status in TASK_TERMINAL_STATUSES and len(events) < self.event_batch_limit:
                return

            now = datetime.now(UTC)
            if (now - last_emit).total_seconds() >= self.heartbeat_seconds:
                heartbeat_id += 1
                yield self.format_sse(
                    event="heartbeat",
                    data={
                        "id": f"heartbeat-{heartbeat_id}",
                        "type": "heartbeat",
                        "message": "Task 仍在执行中。",
                        "task_id": task_id,
                        "status": task.status,
                        "created_at": now.isoformat(),
                    },
                )
                last_emit = now

            await asyncio.sleep(self.poll_seconds)

    @staticmethod
    def format_task_event(event: EventRecord) -> str:
        return TaskEventStreamService.format_sse(
            event=event.type,
            event_id=event.id,
            data={
                "id": event.id,
                "task_id": event.task_id,
                "type": event.type,
                "message": event.message,
                "payload": event.payload,
                "created_at": event.created_at,
            },
        )

    @staticmethod
    def format_sse(
        *,
        event: str,
        data: dict[str, Any],
        event_id: int | None = None,
    ) -> str:
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        id_line = f"id: {event_id}\n" if event_id is not None else ""
        return f"{id_line}event: {event}\ndata: {payload}\n\n"

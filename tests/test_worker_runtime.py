import asyncio
from contextlib import suppress

import pytest

from app.config import Settings
from app.db.repository import RUNTIME_COMPONENT_OK, TaskRepository
from app.temporal_app.worker import record_worker_heartbeats


@pytest.mark.asyncio
async def test_record_worker_heartbeats_writes_runtime_status(sqlite_path):
    settings = Settings(
        sqlite_path=sqlite_path,
        worker_heartbeat_interval_seconds=0.01,
    )
    repository = TaskRepository(sqlite_path)

    heartbeat_task = asyncio.create_task(record_worker_heartbeats(repository, settings))
    await asyncio.sleep(0.03)
    heartbeat_task.cancel()
    with suppress(asyncio.CancelledError):
        await heartbeat_task

    component = repository.get_runtime_component(settings.worker_runtime_component_name)

    assert component is not None
    assert component.status == RUNTIME_COMPONENT_OK
    assert component.detail == {"task_queue": settings.temporal_task_queue}

import asyncio
from contextlib import suppress

import pytest

from app.config import Settings
from app.db.repository import (
    RUNTIME_COMPONENT_FAILED,
    RUNTIME_COMPONENT_OK,
    RUNTIME_COMPONENT_STOPPED,
    TaskRepository,
)
from app.temporal_app import worker as worker_module
from app.temporal_app.activities import (
    complete_pipeline_step,
    finalize_pipeline_task,
    finalize_task,
    mark_task_failed,
    mark_task_running,
    plan_task_execution,
    run_task_graph,
    run_task_graph_for_workflow_run,
    start_pipeline_step,
)
from app.temporal_app.worker import record_worker_heartbeats
from app.temporal_app.workflows import TaskWorkflow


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


@pytest.mark.asyncio
async def test_worker_main_registers_workflow_and_activities_and_records_stopped(
    sqlite_path,
    monkeypatch,
):
    settings = Settings(sqlite_path=sqlite_path, worker_heartbeat_interval_seconds=60)
    captured = {}
    fake_client = object()

    async def fake_get_temporal_client():
        return fake_client

    class FakeWorker:
        def __init__(self, client, *, task_queue, workflows, activities):
            captured["client"] = client
            captured["task_queue"] = task_queue
            captured["workflows"] = workflows
            captured["activities"] = activities

        async def run(self):
            return None

    monkeypatch.setattr(worker_module, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_module, "get_temporal_client", fake_get_temporal_client)
    monkeypatch.setattr(worker_module, "Worker", FakeWorker)

    await worker_module.main()

    assert captured == {
        "client": fake_client,
        "task_queue": settings.temporal_task_queue,
        "workflows": [TaskWorkflow],
        "activities": [
            mark_task_running,
            plan_task_execution,
            run_task_graph,
            run_task_graph_for_workflow_run,
            start_pipeline_step,
            complete_pipeline_step,
            finalize_pipeline_task,
            finalize_task,
            mark_task_failed,
        ],
    }
    component = TaskRepository(sqlite_path).get_runtime_component(
        settings.worker_runtime_component_name
    )
    assert component is not None
    assert component.status == RUNTIME_COMPONENT_STOPPED
    assert component.detail == {
        "task_queue": settings.temporal_task_queue,
        "reason": "worker stopped",
    }


@pytest.mark.asyncio
async def test_worker_main_records_failed_status_when_worker_run_raises(
    sqlite_path,
    monkeypatch,
):
    settings = Settings(sqlite_path=sqlite_path, worker_heartbeat_interval_seconds=60)

    async def fake_get_temporal_client():
        return object()

    class FailingWorker:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self):
            raise RuntimeError("worker crashed")

    monkeypatch.setattr(worker_module, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_module, "get_temporal_client", fake_get_temporal_client)
    monkeypatch.setattr(worker_module, "Worker", FailingWorker)

    with pytest.raises(RuntimeError, match="worker crashed"):
        await worker_module.main()

    component = TaskRepository(sqlite_path).get_runtime_component(
        settings.worker_runtime_component_name
    )
    assert component is not None
    assert component.status == RUNTIME_COMPONENT_FAILED
    assert component.detail == {
        "task_queue": settings.temporal_task_queue,
        "error": "worker crashed",
    }


@pytest.mark.asyncio
async def test_worker_main_records_stopped_status_when_cancelled(sqlite_path, monkeypatch):
    settings = Settings(sqlite_path=sqlite_path, worker_heartbeat_interval_seconds=60)

    async def fake_get_temporal_client():
        return object()

    class CancelledWorker:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self):
            raise asyncio.CancelledError

    monkeypatch.setattr(worker_module, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_module, "get_temporal_client", fake_get_temporal_client)
    monkeypatch.setattr(worker_module, "Worker", CancelledWorker)

    with pytest.raises(asyncio.CancelledError):
        await worker_module.main()

    component = TaskRepository(sqlite_path).get_runtime_component(
        settings.worker_runtime_component_name
    )
    assert component is not None
    assert component.status == RUNTIME_COMPONENT_STOPPED
    assert component.detail == {
        "task_queue": settings.temporal_task_queue,
        "reason": "cancelled",
    }

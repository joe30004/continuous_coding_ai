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
from app.temporal_app.worker import record_worker_heartbeats, run_reconciler_loop
from app.temporal_app.workflows import (
    GRAPH_ACTIVITY_TIMEOUT,
    GRAPH_RETRY,
    SHORT_RETRY,
    _graph_activity_task_queue_from_plan,
    _graph_activity_timeout_from_plan,
)


def test_graph_activity_timeout_from_plan_uses_valid_limit():
    assert _graph_activity_timeout_from_plan(
        {"task_graph_activity_timeout_seconds": 1800}
    ).total_seconds() == 1800


def test_graph_retry_does_not_replay_non_transactional_graph():
    assert GRAPH_RETRY.maximum_attempts == 1
    assert SHORT_RETRY.maximum_attempts == 5


@pytest.mark.parametrize(
    ("plan", "expected"),
    [
        ({}, None),
        ({"task_graph_task_queue": None}, None),
        ({"task_graph_task_queue": "   "}, None),
        ({"task_graph_task_queue": " task-manager-agent "}, "task-manager-agent"),
    ],
)
def test_graph_activity_task_queue_from_plan(plan, expected):
    assert _graph_activity_task_queue_from_plan(plan) == expected


@pytest.mark.parametrize(
    "plan",
    [
        {},
        {"task_graph_activity_timeout_seconds": 0},
        {"task_graph_activity_timeout_seconds": 3601},
        {"task_graph_activity_timeout_seconds": "not-a-number"},
    ],
)
def test_graph_activity_timeout_from_plan_falls_back(plan):
    assert _graph_activity_timeout_from_plan(plan) == GRAPH_ACTIVITY_TIMEOUT


def test_worker_activity_groups_are_disjoint():
    assert not set(worker_module.MAIN_ACTIVITIES).intersection(worker_module.GRAPH_ACTIVITIES)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "component_name", "queue_name"),
    [
        ("main", "temporal-worker", "task-manager"),
        ("agent", "temporal-worker-agent", "task-manager-agent"),
    ],
)
async def test_record_worker_heartbeats_writes_runtime_status(
    sqlite_path,
    role,
    component_name,
    queue_name,
):
    settings = Settings(
        sqlite_path=sqlite_path,
        worker_heartbeat_interval_seconds=0.01,
    )
    repository = TaskRepository(sqlite_path)

    heartbeat_task = asyncio.create_task(record_worker_heartbeats(repository, settings, role=role))
    await asyncio.sleep(0.03)
    heartbeat_task.cancel()
    with suppress(asyncio.CancelledError):
        await heartbeat_task

    component = repository.get_runtime_component(component_name)

    assert component is not None
    assert component.status == RUNTIME_COMPONENT_OK
    assert component.detail == {
        "task_queue": queue_name,
        "role": role,
        "worker_mode": settings.temporal_worker_mode,
    }


@pytest.mark.asyncio
async def test_record_worker_heartbeats_continues_after_write_failure():
    settings = Settings(worker_heartbeat_interval_seconds=0.01)

    class FlakyHeartbeatRepository:
        def __init__(self):
            self.attempts = 0

        def record_runtime_component_heartbeat(self, *args, **kwargs):
            del args, kwargs
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("sqlite locked")

    repository = FlakyHeartbeatRepository()

    heartbeat_task = asyncio.create_task(record_worker_heartbeats(repository, settings))
    await asyncio.sleep(0.05)
    heartbeat_task.cancel()
    with suppress(asyncio.CancelledError):
        await heartbeat_task

    assert repository.attempts >= 2


@pytest.mark.asyncio
async def test_run_reconciler_loop_repeats_and_isolates_errors(sqlite_path, monkeypatch):
    settings = Settings(
        sqlite_path=sqlite_path,
        worker_reconcile_interval_seconds=0.01,
    )
    repository = TaskRepository(sqlite_path)
    calls = []

    async def fake_reconcile_once(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise RuntimeError("reconciler down")
        return type("Result", (), {"errors": []})()

    monkeypatch.setattr(worker_module, "reconcile_once", fake_reconcile_once)

    task = asyncio.create_task(run_reconciler_loop(repository, object(), settings))
    await asyncio.sleep(0.12)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    assert len(calls) >= 2
    component = repository.get_runtime_component(settings.worker_runtime_component_name)
    assert component is not None
    assert component.status == RUNTIME_COMPONENT_OK
    assert component.detail == {
        "task_queue": settings.temporal_task_queue,
        "role": "main",
        "worker_mode": settings.temporal_worker_mode,
        "reconciler_error": "reconciler down",
    }


@pytest.mark.asyncio
async def test_run_reconciler_loop_continues_when_error_heartbeat_fails(monkeypatch):
    settings = Settings(worker_reconcile_interval_seconds=0.01)
    calls = []

    class FlakyHeartbeatRepository:
        def __init__(self):
            self.heartbeat_attempts = 0

        def record_runtime_component_heartbeat(self, *args, **kwargs):
            del args, kwargs
            self.heartbeat_attempts += 1
            if self.heartbeat_attempts == 1:
                raise RuntimeError("heartbeat write failed")

    async def fake_reconcile_once(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise RuntimeError("reconciler down")
        return type("Result", (), {"errors": []})()

    repository = FlakyHeartbeatRepository()
    monkeypatch.setattr(worker_module, "reconcile_once", fake_reconcile_once)

    task = asyncio.create_task(run_reconciler_loop(repository, object(), settings))
    await asyncio.sleep(0.08)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    assert len(calls) >= 2
    assert repository.heartbeat_attempts >= 1


@pytest.mark.asyncio
async def test_run_reconciler_loop_continues_when_result_error_heartbeat_fails(monkeypatch):
    settings = Settings(worker_reconcile_interval_seconds=0.01)
    calls = []

    class FlakyHeartbeatRepository:
        def __init__(self):
            self.heartbeat_attempts = 0

        def record_runtime_component_heartbeat(self, *args, **kwargs):
            del args, kwargs
            self.heartbeat_attempts += 1
            if self.heartbeat_attempts == 1:
                raise RuntimeError("heartbeat write failed")

    async def fake_reconcile_once(**kwargs):
        calls.append(kwargs)
        return type("Result", (), {"errors": ["recoverable issue"]})()

    repository = FlakyHeartbeatRepository()
    monkeypatch.setattr(worker_module, "reconcile_once", fake_reconcile_once)

    task = asyncio.create_task(run_reconciler_loop(repository, object(), settings))
    await asyncio.sleep(0.08)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    assert len(calls) >= 2
    assert repository.heartbeat_attempts >= 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "expected_roles"),
    [
        ("main", ["main"]),
        ("agent", ["agent"]),
        ("all", ["main", "agent"]),
        ("both", ["main", "agent"]),
    ],
)
async def test_worker_main_registers_role_specific_workers(
    sqlite_path,
    monkeypatch,
    mode,
    expected_roles,
):
    settings = Settings(
        sqlite_path=sqlite_path,
        temporal_worker_mode=mode,
        worker_heartbeat_interval_seconds=60,
    )
    fake_client = object()
    captured = []
    reconciler_calls = []

    async def fake_get_temporal_client():
        return fake_client

    class FakeWorker:
        def __init__(self, client, *, task_queue, workflows, activities):
            captured.append(
                {
                    "client": client,
                    "task_queue": task_queue,
                    "workflows": workflows,
                    "activities": activities,
                }
            )

        async def run(self):
            return None

    def fake_run_reconciler_loop(*args):
        reconciler_calls.append(args)

        async def wait_forever():
            await asyncio.Event().wait()

        return wait_forever()

    monkeypatch.setattr(worker_module, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_module, "get_temporal_client", fake_get_temporal_client)
    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    monkeypatch.setattr(worker_module, "run_reconciler_loop", fake_run_reconciler_loop)

    await worker_module.main()

    assert [entry["task_queue"] for entry in captured] == [
        settings.temporal_task_queue if role == "main" else settings.temporal_agent_task_queue
        for role in expected_roles
    ]
    assert [entry["workflows"] for entry in captured] == [
        worker_module.WORKFLOWS if role == "main" else [] for role in expected_roles
    ]
    assert [entry["activities"] for entry in captured] == [
        worker_module.MAIN_ACTIVITIES if role == "main" else worker_module.GRAPH_ACTIVITIES
        for role in expected_roles
    ]
    assert all(entry["client"] is fake_client for entry in captured)
    assert bool(reconciler_calls) == ("main" in expected_roles)

    repository = TaskRepository(sqlite_path)
    for role in expected_roles:
        component = repository.get_runtime_component(
            worker_module._runtime_component_name(settings, role)
        )
        assert component is not None
        assert component.status == RUNTIME_COMPONENT_STOPPED
        assert component.detail["task_queue"] == worker_module._role_task_queue(settings, role)
        assert component.detail["role"] == role
        assert component.detail["worker_mode"] == mode
        assert "reason" in component.detail


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("settings_kwargs", "match"),
    [
        ({"temporal_worker_mode": "unknown"}, "TEMPORAL_WORKER_MODE"),
        ({"temporal_worker_mode": "agent", "temporal_agent_task_queue": "   "}, "AGENT"),
        ({"temporal_agent_task_queue": "task-manager"}, "must be distinct"),
    ],
)
async def test_worker_main_rejects_invalid_mode_or_queue(
    sqlite_path,
    monkeypatch,
    settings_kwargs,
    match,
):
    settings = Settings(sqlite_path=sqlite_path, **settings_kwargs)
    monkeypatch.setattr(worker_module, "get_settings", lambda: settings)

    with pytest.raises(ValueError, match=match):
        await worker_module.main()


@pytest.mark.asyncio
async def test_worker_main_records_failed_status_when_worker_run_raises(
    sqlite_path,
    monkeypatch,
):
    settings = Settings(
        sqlite_path=sqlite_path,
        temporal_worker_mode="main",
        worker_heartbeat_interval_seconds=60,
    )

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
        "role": "main",
        "worker_mode": settings.temporal_worker_mode,
        "error": "worker crashed",
    }


@pytest.mark.asyncio
async def test_worker_main_cancels_peer_worker_when_one_role_fails(sqlite_path, monkeypatch):
    settings = Settings(sqlite_path=sqlite_path, worker_heartbeat_interval_seconds=60)
    agent_cancelled = asyncio.Event()

    async def fake_get_temporal_client():
        return object()

    class PartiallyFailingWorker:
        def __init__(self, client, *, task_queue, workflows, activities):
            del client, workflows, activities
            self.task_queue = task_queue

        async def run(self):
            if self.task_queue == settings.temporal_task_queue:
                raise RuntimeError("main worker crashed")
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                agent_cancelled.set()
                raise

    monkeypatch.setattr(worker_module, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_module, "get_temporal_client", fake_get_temporal_client)
    monkeypatch.setattr(worker_module, "Worker", PartiallyFailingWorker)

    with pytest.raises(RuntimeError, match="main worker crashed"):
        await worker_module.main()

    assert agent_cancelled.is_set()
    repository = TaskRepository(sqlite_path)
    main_component = repository.get_runtime_component(settings.worker_runtime_component_name)
    agent_component = repository.get_runtime_component(
        f"{settings.worker_runtime_component_name}-agent"
    )
    assert main_component is not None
    assert main_component.status == RUNTIME_COMPONENT_FAILED
    assert main_component.detail["error"] == "main worker crashed"
    assert agent_component is not None
    assert agent_component.status == RUNTIME_COMPONENT_STOPPED
    assert agent_component.detail["reason"] == "peer worker main failed"


@pytest.mark.asyncio
async def test_worker_main_records_stopped_status_when_cancelled(sqlite_path, monkeypatch):
    settings = Settings(
        sqlite_path=sqlite_path,
        temporal_worker_mode="main",
        worker_heartbeat_interval_seconds=60,
    )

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
        "role": "main",
        "worker_mode": settings.temporal_worker_mode,
        "reason": "cancelled",
    }

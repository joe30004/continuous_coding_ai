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
    acquire_code_write_lock,
    acquire_integration_lock,
    apply_patch_set_to_integration_target,
    begin_work_item_plan_execution,
    block_work_item_plan_execution,
    cancel_integration_arbiter_run,
    cancel_work_item_plan_execution,
    complete_integration_arbiter_run,
    complete_pipeline_step,
    complete_work_item_plan_execution,
    create_repair_work_package_for_integration_failure,
    create_repair_work_package_for_patch,
    deliver_integration_result_to_project_worktree,
    detect_patch_contract_drift,
    exhaust_repair_work_package,
    fail_integration_arbiter_run,
    fail_work_item_plan_execution,
    finalize_pipeline_task,
    finalize_task,
    heartbeat_code_write_lock,
    heartbeat_integration_lock,
    load_integration_arbiter_context,
    mark_patch_set_applied,
    mark_patch_set_applying,
    mark_repair_work_package_running,
    mark_task_blocked_by_resource_lock,
    mark_task_cancelled,
    mark_task_failed,
    mark_task_running,
    materialize_repair_work_package_task,
    plan_task_execution,
    precheck_patch_for_integration,
    prepare_integration_target,
    prepare_work_item_plan_child_task_start,
    record_integration_full_verification,
    record_patch_apply_attempt_for_integration,
    record_work_item_plan_child_completed,
    record_work_item_plan_child_started,
    release_code_write_lock,
    release_integration_lock,
    resolve_human_gate_decision,
    resolve_repair_work_package_from_task,
    resume_task_graph_after_human_gate,
    run_full_integration_verification,
    run_patch_targeted_verification,
    run_task_graph,
    run_task_graph_for_workflow_run,
    select_work_item_plan_ready_batch,
    start_integration_arbiter_run,
    start_pipeline_step,
)
from app.temporal_app.project_agent_activities import (
    apply_project_agent_enabled,
    complete_project_agent_cycle,
    create_auto_run_to_pr_task,
    create_project_agent_backlog_proposals,
    create_task_for_backlog_item,
    evaluate_project_agent_shadow_autonomy,
    expire_due_project_agent_approvals,
    fail_project_agent_cycle,
    load_project_agent_context,
    observe_project,
    record_project_child_completed,
    select_runnable_project_backlog,
)
from app.temporal_app.worker import record_worker_heartbeats, run_reconciler_loop
from app.temporal_app.workflows import (
    GRAPH_ACTIVITY_TIMEOUT,
    GRAPH_RETRY,
    SHORT_RETRY,
    IntegrationArbiterWorkflow,
    ProjectAgentWorkflow,
    TaskWorkflow,
    WorkItemPlanExecutionWorkflow,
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

    created_reconciler_tasks = []
    original_create_task = worker_module.asyncio.create_task

    def fake_create_task(coro):
        task = original_create_task(coro)
        if getattr(coro, "cr_code", None) is worker_module.run_reconciler_loop.__code__:
            created_reconciler_tasks.append(task)
        return task

    monkeypatch.setattr(worker_module, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_module, "get_temporal_client", fake_get_temporal_client)
    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    monkeypatch.setattr(worker_module.asyncio, "create_task", fake_create_task)

    await worker_module.main()

    assert captured == {
        "client": fake_client,
        "task_queue": settings.temporal_task_queue,
        "workflows": [TaskWorkflow, ProjectAgentWorkflow, WorkItemPlanExecutionWorkflow, IntegrationArbiterWorkflow],
        "activities": [
            mark_task_running,
            plan_task_execution,
            acquire_code_write_lock,
            heartbeat_code_write_lock,
            release_code_write_lock,
            start_integration_arbiter_run,
            acquire_integration_lock,
            heartbeat_integration_lock,
            release_integration_lock,
            load_integration_arbiter_context,
            prepare_integration_target,
            precheck_patch_for_integration,
            mark_patch_set_applying,
            apply_patch_set_to_integration_target,
            run_patch_targeted_verification,
            detect_patch_contract_drift,
            record_patch_apply_attempt_for_integration,
            mark_patch_set_applied,
            create_repair_work_package_for_patch,
            create_repair_work_package_for_integration_failure,
            materialize_repair_work_package_task,
            mark_repair_work_package_running,
            resolve_repair_work_package_from_task,
            exhaust_repair_work_package,
            run_full_integration_verification,
            record_integration_full_verification,
            deliver_integration_result_to_project_worktree,
            complete_integration_arbiter_run,
            fail_integration_arbiter_run,
            cancel_integration_arbiter_run,
            run_task_graph,
            run_task_graph_for_workflow_run,
            start_pipeline_step,
            complete_pipeline_step,
            finalize_pipeline_task,
            finalize_task,
            mark_task_blocked_by_resource_lock,
            mark_task_cancelled,
            mark_task_failed,
            resolve_human_gate_decision,
            resume_task_graph_after_human_gate,
            begin_work_item_plan_execution,
            select_work_item_plan_ready_batch,
            prepare_work_item_plan_child_task_start,
            record_work_item_plan_child_started,
            record_work_item_plan_child_completed,
            complete_work_item_plan_execution,
            fail_work_item_plan_execution,
            block_work_item_plan_execution,
            cancel_work_item_plan_execution,
            apply_project_agent_enabled,
            load_project_agent_context,
            observe_project,
            create_project_agent_backlog_proposals,
            evaluate_project_agent_shadow_autonomy,
            expire_due_project_agent_approvals,
            select_runnable_project_backlog,
            create_auto_run_to_pr_task,
            create_task_for_backlog_item,
            record_project_child_completed,
            complete_project_agent_cycle,
            fail_project_agent_cycle,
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

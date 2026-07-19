import json

import pytest

from app.config import Settings
from app.db.connection import open_connection
from app.db.repository import (
    APPROVAL_STATUS_PENDING,
    RESOURCE_LOCK_EXCLUSIVE,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CREATED,
    TASK_STATUS_SUCCEEDED,
    TaskRepository,
)
from app.services.materialized_dag_scheduler import (
    REASON_DRY_RUN,
    REASON_HUMAN_GATE_PENDING,
    REASON_PARALLELISM_LIMIT_REACHED,
    REASON_PREDICTED_RESOURCE_CONFLICT,
    REASON_UNSATISFIED_DEPENDENCY,
    start_ready_materialized_work_item_tasks,
)


class RecordingWorkflowHandle:
    run_id = "fake-run-id"


class RecordingTemporalClient:
    def __init__(self) -> None:
        self.calls = []

    async def start_workflow(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return RecordingWorkflowHandle()


def _materialized_plan(
    sqlite_path: str,
    *,
    with_dependency: bool = False,
    planning_human_gate_mode: str = "always_skip",
    title: str = "Implement scheduler",
    clear_dependencies: bool = False,
):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode=planning_human_gate_mode)
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title=title,
        description="Start ready tasks.",
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    if with_dependency:
        upstream_step = approved.steps[0]
        downstream_step = approved.steps[1]
        with open_connection(sqlite_path) as connection:
            connection.execute(
                """
                UPDATE work_item_plan_steps
                SET dependencies_json = ?
                WHERE id = ?
                """,
                (f'["{upstream_step.step_key}"]', downstream_step.id),
            )
    if clear_dependencies:
        with open_connection(sqlite_path) as connection:
            connection.execute(
                """
                UPDATE work_item_plan_steps
                SET dependencies_json = '[]'
                """
            )
    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    return repository, project, work_item, approved, result


@pytest.mark.asyncio
async def test_materialized_scheduler_starts_roots_and_blocks_downstream(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path, with_dependency=True)
    temporal = RecordingTemporalClient()
    downstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[1].id)

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
    )

    started_task_ids = [task.task_id for task in scheduled.started]
    assert started_task_ids
    assert len(temporal.calls) == len(scheduled.started)
    assert downstream_link.task_id not in started_task_ids
    blocked = next(item for item in scheduled.blocked if item.task_id == downstream_link.task_id)
    assert blocked.reason == REASON_UNSATISFIED_DEPENDENCY
    assert blocked.upstream_task_ids


@pytest.mark.asyncio
async def test_materialized_scheduler_starts_downstream_after_upstream_succeeds(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path, with_dependency=True)
    upstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[0].id)
    downstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[1].id)
    repository.update_task_status(upstream_link.task_id, TASK_STATUS_SUCCEEDED)
    temporal = RecordingTemporalClient()

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=1,
    )

    assert [task.task_id for task in scheduled.started] == [downstream_link.task_id]
    assert len(temporal.calls) == 1


@pytest.mark.asyncio
async def test_materialized_scheduler_max_parallel_and_dry_run_do_not_mutate(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path)
    temporal = RecordingTemporalClient()

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=1,
        dry_run=True,
    )

    assert scheduled.started == []
    assert len(temporal.calls) == 0
    assert [item.reason for item in scheduled.skipped].count(REASON_DRY_RUN) == 1
    parallelism_limited = [item for item in scheduled.blocked if item.reason == REASON_PARALLELISM_LIMIT_REACHED]
    assert scheduled.remaining_ready_count == len(parallelism_limited)
    for task_id in result.task_ids:
        task = repository.get_task(task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert task.workflow_id is None


@pytest.mark.asyncio
async def test_materialized_scheduler_human_gate_pending_blocks_all_starts(sqlite_path):
    gated_repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = gated_repository.create_project("Planning", "/repo/planning")
    work_item = gated_repository.create_work_item(project_id=project.id, title="Gated execution")
    detail = gated_repository.generate_rule_only_work_item_plan(work_item.id)
    gated_repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")

    skip_repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    result = skip_repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    assert any(record.approval_status == APPROVAL_STATUS_PENDING for record in gated_repository.list_planning_approval_records(work_item.id, detail.plan.id))
    temporal = RecordingTemporalClient()

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        requested_by="test",
        repository=gated_repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
    )

    assert scheduled.started == []
    assert len(temporal.calls) == 0
    assert {item.task_id for item in scheduled.blocked} == set(result.task_ids)
    assert {item.reason for item in scheduled.blocked} == {REASON_HUMAN_GATE_PENDING}


@pytest.mark.asyncio
async def test_materialized_scheduler_downgrades_conflicting_capability_batch(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(
        sqlite_path,
        title="Large scheduler plan",
        clear_dependencies=True,
    )
    ready_task_ids = [
        record.task.id
        for record in repository.list_materialized_plan_task_readiness(work_item.id, approved.plan.id)
        if not record.unsatisfied_dependencies
    ]
    ready_links = [link for link in result.links if link.task_id in ready_task_ids]
    assert len(ready_links) >= 2
    for link in ready_links[:2]:
        metadata = dict(link.metadata or {})
        isolation = dict(metadata.get("isolationHints") or {})
        isolation["requiredCapabilities"] = ["database_schema"]
        metadata["isolationHints"] = isolation
        with open_connection(sqlite_path) as connection:
            connection.execute(
                "UPDATE work_item_task_links SET metadata_json = ? WHERE id = ?",
                (json.dumps(metadata, ensure_ascii=False), link.id),
            )
    temporal = RecordingTemporalClient()

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=2,
        dry_run=True,
    )

    dry_run_task_ids = [item.task_id for item in scheduled.skipped if item.reason == REASON_DRY_RUN]
    assert ready_links[0].task_id in dry_run_task_ids
    assert ready_links[1].task_id not in dry_run_task_ids
    blocked = next(item for item in scheduled.blocked if item.task_id == ready_links[1].task_id)
    assert blocked.reason == REASON_PREDICTED_RESOURCE_CONFLICT
    assert blocked.conflicting_task_id == ready_links[0].task_id
    assert blocked.resource_key == f"capability:{project.id}:database_schema"
    assert scheduled.predicted_conflicts[0].reason == REASON_PREDICTED_RESOURCE_CONFLICT


@pytest.mark.asyncio
async def test_materialized_scheduler_respects_active_resource_lock(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path)
    ready_task_ids = [
        record.task.id
        for record in repository.list_materialized_plan_task_readiness(work_item.id, approved.plan.id)
        if not record.unsatisfied_dependencies
    ]
    link = next(link for link in result.links if link.task_id == ready_task_ids[0])
    repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:database_schema",
        holder_type="task_workflow",
        holder_id="blocker",
        task_id=None,
        mode=RESOURCE_LOCK_EXCLUSIVE,
    )
    metadata = dict(link.metadata or {})
    isolation = dict(metadata.get("isolationHints") or {})
    isolation["resourceLockHints"] = [{"capability": "database_schema", "reason": "Schema migration"}]
    metadata["isolationHints"] = isolation
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_task_links SET metadata_json = ? WHERE id = ?",
            (json.dumps(metadata, ensure_ascii=False), link.id),
        )
    temporal = RecordingTemporalClient()

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=1,
        dry_run=True,
    )

    blocked = next(item for item in scheduled.blocked if item.task_id == link.task_id)
    assert blocked.resource_key == f"capability:{project.id}:database_schema"
    assert blocked.conflict_reason == "active:task_workflow:blocker"

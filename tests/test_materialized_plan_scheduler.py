import json

import pytest

from app.config import Settings
from app.db.connection import open_connection
from app.db.repository import (
    APPROVAL_STATUS_PENDING,
    RESOURCE_LOCK_EXCLUSIVE,
    TASK_STATUS_CREATED,
    TASK_STATUS_SUCCEEDED,
    WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
    TaskRepository,
)
from app.services.materialized_dag_scheduler import (
    REASON_CODE_CAPACITY_FULL,
    REASON_DRY_RUN,
    REASON_HUMAN_GATE_PENDING,
    REASON_HUMAN_GATE_REQUIRED,
    REASON_PARALLELISM_LIMIT_REACHED,
    REASON_PREDICTED_RESOURCE_CONFLICT,
    REASON_UNSATISFIED_DEPENDENCY,
    REASON_UPSTREAM_INTEGRATION_PENDING,
    select_ready_materialized_work_item_tasks,
    StartMaterializedPlanConflictError,
    start_ready_materialized_work_item_tasks,
)
from app.work_item_plan_integration_state import work_item_plan_integration_state_key
from requirement_planning.core import AUTOMATION_IMPACT_HINTS_KEY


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
    materialization_mode: str | None = None,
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
    if materialization_mode is None:
        result = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    else:
        if materialization_mode == "multi_task":
            with open_connection(sqlite_path) as connection:
                connection.execute(
                    """
                    UPDATE work_item_plans
                    SET raw_plan_json = json_remove(raw_plan_json, '$.executionPlan')
                    WHERE id = ?
                    """,
                    (detail.plan.id,),
                )
        result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode=materialization_mode)
    return repository, project, work_item, approved, result


def _start_service_scheduler_execution(repository, work_item_id: str, plan_id: str, task_ids: list[str]) -> None:
    repository.start_work_item_plan_execution_run(
        work_item_id=work_item_id,
        plan_id=plan_id,
        mode=WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
        workflow_id=f"service-scheduler-{work_item_id}-{plan_id}",
        selected_task_ids=task_ids,
        start_mode="enqueue",
    )


@pytest.mark.asyncio
async def test_materialized_scheduler_rejects_non_dry_run_without_service_scheduler_execution(sqlite_path):
    repository, project, work_item, approved, _result = _materialized_plan(sqlite_path)

    with pytest.raises(StartMaterializedPlanConflictError, match="WorkItemPlanExecutionWorkflow"):
        await start_ready_materialized_work_item_tasks(
            project_id=project.id,
            work_item_id=work_item.id,
            plan_id=approved.plan.id,
            requested_by="test",
            repository=repository,
            settings=Settings(sqlite_path=sqlite_path),
            temporal_client=RecordingTemporalClient(),
        )


@pytest.mark.asyncio
async def test_materialized_scheduler_starts_roots_and_blocks_downstream(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path, with_dependency=True)
    temporal = RecordingTemporalClient()
    downstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[1].id)
    _start_service_scheduler_execution(repository, work_item.id, approved.plan.id, result.task_ids)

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
    assert blocked.parallelization_hint
    assert "hard dependencies" in blocked.parallelization_hint


@pytest.mark.asyncio
async def test_materialized_scheduler_selected_task_ids_scope_start_and_blocked_results(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path, with_dependency=True)
    upstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[0].id)
    downstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[1].id)
    selected_ids = [upstream_link.task_id, downstream_link.task_id]
    unselected_ids = [task_id for task_id in result.task_ids if task_id not in selected_ids]
    temporal = RecordingTemporalClient()
    _start_service_scheduler_execution(repository, work_item.id, approved.plan.id, selected_ids)

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=10,
        task_ids=selected_ids,
    )

    assert [task.task_id for task in scheduled.started] == [upstream_link.task_id]
    assert {item.task_id for item in scheduled.blocked} == {downstream_link.task_id}
    blocked = scheduled.blocked[0]
    assert blocked.reason == REASON_UNSATISFIED_DEPENDENCY
    assert blocked.upstream_task_ids == [upstream_link.task_id]
    downstream_task = repository.get_task(downstream_link.task_id)
    assert downstream_task is not None
    assert downstream_task.status == TASK_STATUS_CREATED
    assert downstream_task.workflow_id is None
    for task_id in unselected_ids:
        task = repository.get_task(task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert task.workflow_id is None


@pytest.mark.asyncio
async def test_materialized_scheduler_starts_downstream_after_upstream_succeeds(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path, with_dependency=True)
    upstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[0].id)
    downstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[1].id)
    repository.update_task_status(upstream_link.task_id, TASK_STATUS_SUCCEEDED)
    temporal = RecordingTemporalClient()
    _start_service_scheduler_execution(repository, work_item.id, approved.plan.id, result.task_ids)

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=10,
    )

    started_ids = [task.task_id for task in scheduled.started]
    blocked = next(item for item in scheduled.blocked if item.task_id == downstream_link.task_id)
    assert downstream_link.task_id not in started_ids
    assert blocked.reason == REASON_UPSTREAM_INTEGRATION_PENDING
    assert blocked.upstream_task_ids == [upstream_link.task_id]
    assert blocked.parallelization_hint
    assert "Integration Arbiter" in blocked.parallelization_hint
    assert len(temporal.calls) == len(scheduled.started)


def test_materialized_scheduler_starts_downstream_after_upstream_patchset_integrated(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path, with_dependency=True)
    upstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[0].id)
    downstream_link = next(link for link in result.links if link.plan_step_id == approved.steps[1].id)
    repository.update_task_status(upstream_link.task_id, TASK_STATUS_SUCCEEDED)
    patch_set = repository.create_patch_set(
        {
            "id": f"patch-{upstream_link.task_id}",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-upstream",
            "producingTaskId": upstream_link.task_id,
            "baseCommit": "base",
            "status": "pending",
            "affectedPaths": ["src/demo.py"],
            "diff": "--- src/demo.py\n+++ src/demo.py\n@@ -0,0 +1 @@\n+demo\n",
        }
    )
    repository.update_patch_set_status(patch_set.id, "applied")

    selection = select_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        max_parallel=10,
        task_ids=[downstream_link.task_id],
    )
    blocked = next(item for item in selection.blocked if item.task_id == downstream_link.task_id)
    assert blocked.reason == REASON_UPSTREAM_INTEGRATION_PENDING

    assert repository.list_unsatisfied_task_dependencies(downstream_link.task_id)
    assert repository.prepare_work_item_plan_child_task_start(
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        task_id=downstream_link.task_id,
        workflow_id=f"task-{downstream_link.task_id}",
    ) is None

    repository.upsert_project_state(
        project_id=project.id,
        key=work_item_plan_integration_state_key(work_item.id, approved.plan.id),
        value={"headCommit": "integrated", "appliedPatchSetIds": [patch_set.id]},
    )
    selection = select_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        max_parallel=10,
        task_ids=[downstream_link.task_id],
    )

    assert downstream_link.task_id in selection.selected_task_ids
    assert repository.list_unsatisfied_task_dependencies(downstream_link.task_id) == []
    prepared = repository.prepare_work_item_plan_child_task_start(
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        task_id=downstream_link.task_id,
        workflow_id=f"task-{downstream_link.task_id}",
    )
    assert prepared is not None
    assert prepared.id == downstream_link.task_id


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
    assert scheduled.selected_task_ids == [next(item.task_id for item in scheduled.skipped if item.reason == REASON_DRY_RUN)]
    parallelism_limited = [item for item in scheduled.blocked if item.reason == REASON_PARALLELISM_LIMIT_REACHED]
    assert scheduled.remaining_ready_count == len(parallelism_limited)
    for item in parallelism_limited:
        assert item.parallelization_hint
        assert "maxParallel" in item.parallelization_hint
    for task_id in result.task_ids:
        task = repository.get_task(task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert task.workflow_id is None


@pytest.mark.asyncio
async def test_materialized_scheduler_task_human_gate_policy_skip_allows_start(sqlite_path, tmp_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path)
    link = next(record.link for record in repository.list_materialized_plan_task_readiness(work_item.id, approved.plan.id) if not record.unsatisfied_dependencies)
    metadata = dict(link.metadata or {})
    metadata["humanGateRequired"] = True
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_task_links SET metadata_json = ? WHERE id = ?",
            (json.dumps(metadata, ensure_ascii=False), link.id),
        )
    policy_path = tmp_path / "human_gate_policy.yaml"
    policy_path.write_text(
        """
version: 1
work_item_planning:
  human_gate_mode: always_skip
task_workflow:
  human_gate_mode: always_skip
  auto_decided_by: test_policy
  auto_decision_reason: Skipped in tests.
  gate_types:
    diff_review: always_skip
""".strip(),
        encoding="utf-8",
    )
    temporal = RecordingTemporalClient()
    _start_service_scheduler_execution(repository, work_item.id, approved.plan.id, result.task_ids)

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path, human_gate_policy_config_path=str(policy_path)),
        temporal_client=temporal,
        max_parallel=1,
    )

    assert link.task_id in [task.task_id for task in scheduled.started]
    assert all(item.task_id != link.task_id or item.reason != REASON_HUMAN_GATE_REQUIRED for item in scheduled.blocked)


@pytest.mark.asyncio
async def test_materialized_scheduler_task_human_gate_policy_based_blocks_high_risk(sqlite_path, tmp_path):
    repository, project, work_item, approved, result = _materialized_plan(sqlite_path)
    link = next(record.link for record in repository.list_materialized_plan_task_readiness(work_item.id, approved.plan.id) if not record.unsatisfied_dependencies)
    metadata = dict(link.metadata or {})
    metadata["humanGateRequired"] = True
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_task_links SET metadata_json = ? WHERE id = ?",
            (json.dumps(metadata, ensure_ascii=False), link.id),
        )
    policy_path = tmp_path / "human_gate_policy.yaml"
    policy_path.write_text(
        """
version: 1
work_item_planning:
  human_gate_mode: always_skip
task_workflow:
  human_gate_mode: policy_based
  auto_decided_by: test_policy
  auto_decision_reason: Skipped in tests.
  gate_types:
    diff_review: always_require
""".strip(),
        encoding="utf-8",
    )
    temporal = RecordingTemporalClient()
    _start_service_scheduler_execution(repository, work_item.id, approved.plan.id, result.task_ids)

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path, human_gate_policy_config_path=str(policy_path)),
        temporal_client=temporal,
        max_parallel=1,
    )

    blocked = next(item for item in scheduled.blocked if item.task_id == link.task_id)
    assert blocked.reason == REASON_HUMAN_GATE_REQUIRED
    assert blocked.parallelization_hint
    assert "human gate" in blocked.parallelization_hint
    assert link.task_id not in [task.task_id for task in scheduled.started]


@pytest.mark.asyncio
async def test_materialized_scheduler_human_gate_pending_blocks_all_starts(sqlite_path):
    gated_repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = gated_repository.create_project("Planning", "/repo/planning")
    work_item = gated_repository.create_work_item(project_id=project.id, title="Gated execution")
    detail = gated_repository.generate_rule_only_work_item_plan(work_item.id)
    gated_repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")

    skip_repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    result = skip_repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    _start_service_scheduler_execution(gated_repository, work_item.id, detail.plan.id, result.task_ids)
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
async def test_materialized_scheduler_allows_spec_skeleton_but_blocks_implementation_until_spec_approved(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Database execution plan",
        description="Implement DB and API changes.",
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    first_step = detail.steps[0]
    metadata = dict(first_step.metadata or {})
    metadata[AUTOMATION_IMPACT_HINTS_KEY] = {
        "schemaVersion": 1,
        "affectedPaths": [{"path": "app/db/schema.py"}],
        "requiredCapabilities": ["database_schema"],
        "taskSplit": {"recommended": True, "max_parallel_tasks": 2},
    }
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plan_steps SET metadata_json = ? WHERE id = ?",
            (json.dumps(metadata, ensure_ascii=False), first_step.id),
        )
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == APPROVAL_STATUS_PENDING and record.required_reason != "Spec Freeze approval required before implementation.":
            repository.decide_planning_approval_record(
                work_item.id,
                detail.plan.id,
                record.id,
                approval_status="APPROVED",
                approver="tester",
            )
    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")
    temporal = RecordingTemporalClient()
    _start_service_scheduler_execution(repository, work_item.id, detail.plan.id, result.task_ids)

    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=10,
    )

    spec_link = next(link for link in result.links if link.link_type == "spec_freeze_task")
    implementation_links = [link for link in result.links if link.link_type == "work_package_task"]
    assert [task.task_id for task in scheduled.started] == [spec_link.task_id]
    assert implementation_links
    for link in implementation_links:
        blocked = next(item for item in scheduled.blocked if item.task_id == link.task_id)
        assert blocked.reason in {REASON_HUMAN_GATE_PENDING, REASON_UNSATISFIED_DEPENDENCY}

    skeleton_link = next(link for link in result.links if link.link_type == "acceptance_test_skeleton_task")
    repository.update_task_status(spec_link.task_id, TASK_STATUS_SUCCEEDED)
    temporal = RecordingTemporalClient()
    scheduled = await start_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        requested_by="test",
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        max_parallel=10,
    )
    assert [task.task_id for task in scheduled.started] == [skeleton_link.task_id]
    for link in implementation_links:
        blocked = next(item for item in scheduled.blocked if item.task_id == link.task_id)
        assert blocked.reason == REASON_HUMAN_GATE_PENDING

    repository.update_task_status(skeleton_link.task_id, TASK_STATUS_SUCCEEDED)
    repository.decide_work_item_plan_spec_freeze(
        work_item.id,
        detail.plan.id,
        approval_status="APPROVED",
        approver="tester",
    )
    selection = select_ready_materialized_work_item_tasks(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        max_parallel=10,
    )
    assert {link.task_id for link in implementation_links}.issubset(set(selection.selected_task_ids) | {item.task_id for item in selection.blocked})
    assert all(item.reason != REASON_HUMAN_GATE_PENDING for item in selection.blocked)


@pytest.mark.asyncio
async def test_materialized_scheduler_downgrades_conflicting_capability_batch(sqlite_path):
    repository, project, work_item, approved, result = _materialized_plan(
        sqlite_path,
        title="Large scheduler plan",
        clear_dependencies=True,
        materialization_mode="multi_task",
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
    assert blocked.reason in {REASON_PREDICTED_RESOURCE_CONFLICT, REASON_CODE_CAPACITY_FULL}
    if blocked.reason == REASON_PREDICTED_RESOURCE_CONFLICT:
        assert blocked.conflicting_task_id == ready_links[0].task_id
        assert blocked.resource_key == f"capability:{project.id}:database_schema"
        assert blocked.parallelization_hint
        assert "ownedPaths" in blocked.parallelization_hint
        assert scheduled.predicted_conflicts[0].reason == REASON_PREDICTED_RESOURCE_CONFLICT
    else:
        assert blocked.parallelization_hint
        assert "Code task capacity" in blocked.parallelization_hint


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
    assert blocked.parallelization_hint
    assert "active resource lock" in blocked.parallelization_hint

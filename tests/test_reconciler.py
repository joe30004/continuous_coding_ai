import pytest
from temporalio.exceptions import WorkflowAlreadyStartedError

from app.config import Settings
from app.db.connection import open_connection
from app.db.repository import (
    BACKLOG_STATUS_DEAD_LETTER,
    BACKLOG_STATUS_QUEUED,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_CREATED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_QUEUED,
    TASK_STATUS_SUCCEEDED,
    WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
    WORKFLOW_RUN_CANCELLED,
    WORKFLOW_RUN_FAILED,
    WORKFLOW_RUN_QUEUED,
    WORKFLOW_RUN_SUCCEEDED,
    WORKFLOW_START_OUTBOX_ACKED,
    WORKFLOW_START_OUTBOX_FAILED,
    WORKFLOW_START_OUTBOX_PENDING,
    TaskRepository,
)
from app.services import reconciler as reconciler_module
from app.services.reconciler import reconcile_once
from app.temporal_app.workflows import TaskWorkflow, WorkItemPlanExecutionWorkflow
from app.work_item_plan_integration_state import work_item_plan_integration_state_key


class FakeWorkflowHandle:
    def __init__(
        self,
        run_id: str | None = "run-id",
        status: str | None = None,
        describe_exc: Exception | None = None,
    ) -> None:
        self.run_id = run_id
        self.status = status
        self.describe_exc = describe_exc

    async def describe(self):
        if self.describe_exc is not None:
            raise self.describe_exc
        return self


class RecordingTemporalClient:
    def __init__(
        self,
        *,
        exc: Exception | None = None,
        existing_run_id: str | None = None,
        describe_run_ids: list[str | None] | None = None,
        describe_statuses: dict[str, str] | None = None,
        describe_exc: Exception | None = None,
    ) -> None:
        self.exc = exc
        self.existing_run_id = existing_run_id
        self.describe_run_ids = list(describe_run_ids or [])
        self.describe_statuses = describe_statuses or {}
        self.describe_exc = describe_exc
        self.calls = []

    async def start_workflow(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.exc is not None:
            raise self.exc
        return FakeWorkflowHandle("started-run-id")

    def get_workflow_handle(self, workflow_id: str, run_id: str | None = None):
        if self.describe_run_ids:
            return FakeWorkflowHandle(
                self.describe_run_ids.pop(0),
                self.describe_statuses.get(workflow_id),
                self.describe_exc,
            )
        return FakeWorkflowHandle(
            run_id or self.existing_run_id,
            self.describe_statuses.get(workflow_id),
            self.describe_exc,
        )


@pytest.mark.asyncio
async def test_reconciler_starts_pending_outbox_and_repairs_backlog(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    item = repository.create_backlog_item(
        project_id=task.project_id,
        title="Demo",
        description="Run workflow",
        source_type="manual",
        source_id="demo",
    )
    repository.mark_backlog_item_queued(item.id, task_id=task.id, workflow_id=f"task-{task.id}")
    repository.mark_backlog_item_status(
        item.id,
        status="RETRY_LATER",
        reason="Workflow start is queued for reconciliation",
        error={"reason": "queued"},
    )
    repository.prepare_task_start(
        task.id,
        workflow_id=f"task-{task.id}",
        task_queue="task-manager",
    )
    temporal = RecordingTemporalClient()

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.started == 1
    assert result.acked == 1
    outbox = repository.get_workflow_start_outbox(task.id)
    assert outbox is not None
    assert outbox.status == WORKFLOW_START_OUTBOX_ACKED
    assert outbox.temporal_run_id == "started-run-id"
    updated_item = repository.get_backlog_item(item.id)
    assert updated_item is not None
    assert updated_item.status == BACKLOG_STATUS_QUEUED
    assert updated_item.workflow_run_id == "started-run-id"
    assert updated_item.error is None


@pytest.mark.asyncio
async def test_reconciler_starts_pending_outbox_without_describing_missing_workflow(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    repository.prepare_task_start(
        task.id,
        workflow_id=f"task-{task.id}",
        task_queue="task-manager",
    )
    temporal = RecordingTemporalClient(describe_exc=RuntimeError("workflow not found"))

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.started == 1
    assert result.acked == 1
    assert result.failed == 0
    outbox = repository.get_workflow_start_outbox(task.id)
    assert outbox is not None
    assert outbox.status == WORKFLOW_START_OUTBOX_ACKED
    assert outbox.temporal_run_id == "started-run-id"
    assert repository.get_task(task.id).status == TASK_STATUS_QUEUED
    assert len(temporal.calls) == 1


@pytest.mark.asyncio
async def test_reconciler_recovers_already_started_workflow_from_describe(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    repository.prepare_task_start(
        task.id,
        workflow_id=f"task-{task.id}",
        task_queue="task-manager",
    )
    temporal = RecordingTemporalClient(
        exc=WorkflowAlreadyStartedError("already-started-workflow", "TaskWorkflow"),
        describe_run_ids=["existing-run-id"],
    )

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.started == 1
    assert result.acked == 1
    assert repository.get_task(task.id).workflow_run_id == "existing-run-id"


@pytest.mark.asyncio
async def test_reconciler_dead_letters_after_repeated_start_failures(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    item = repository.create_backlog_item(
        project_id=task.project_id,
        title="Demo",
        description="Run workflow",
        source_type="manual",
        source_id="demo-dead-letter",
    )
    repository.mark_backlog_item_queued(item.id, task_id=task.id, workflow_id=f"task-{task.id}")
    repository.prepare_task_start(
        task.id,
        workflow_id=f"task-{task.id}",
        task_queue="task-manager",
    )
    temporal = RecordingTemporalClient(exc=RuntimeError("Temporal down"))

    for _ in range(5):
        await reconcile_once(
            repository=repository,
            temporal_client=temporal,
            settings=Settings(sqlite_path=sqlite_path),
        )

    updated_task = repository.get_task(task.id)
    updated_item = repository.get_backlog_item(item.id)
    assert updated_task is not None
    assert updated_task.status == TASK_STATUS_DEAD_LETTER
    assert updated_item is not None
    assert updated_item.status == BACKLOG_STATUS_DEAD_LETTER


@pytest.mark.asyncio
async def test_reconciler_marks_failed_when_temporal_workflow_failed(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    workflow_run = repository.create_workflow_run(
        task_id=task.id,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="failed-run-id",
        status=WORKFLOW_RUN_QUEUED,
    )
    repository.update_task_status(task.id, TASK_STATUS_QUEUED)
    temporal = RecordingTemporalClient(
        describe_statuses={f"task-{task.id}": "FAILED"},
    )

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.terminal_reconciled == 1
    updated_task = repository.get_task(task.id)
    updated_run = repository.get_workflow_run(workflow_run.id)
    detail = repository.get_task_detail(task.id)
    assert updated_task is not None
    assert updated_task.status == TASK_STATUS_FAILED
    assert updated_run is not None
    assert updated_run.status == WORKFLOW_RUN_FAILED
    assert detail is not None
    assert detail.events[-1].type == "TASK_FAILED"
    assert detail.events[-1].payload["source"] == "temporal_reconciler"
    assert detail.events[-1].payload["temporal_status"] == "FAILED"


@pytest.mark.asyncio
async def test_reconciler_maps_temporal_cancelled_to_task_cancelled(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    workflow_run = repository.create_workflow_run(
        task_id=task.id,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="cancelled-run-id",
        status=WORKFLOW_RUN_QUEUED,
    )
    repository.update_task_status(task.id, TASK_STATUS_QUEUED)
    temporal = RecordingTemporalClient(describe_statuses={f"task-{task.id}": "CANCELED"})

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.terminal_reconciled == 1
    assert repository.get_task(task.id).status == TASK_STATUS_CANCELLED
    assert repository.get_workflow_run(workflow_run.id).status == WORKFLOW_RUN_CANCELLED
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.events[-1].type == "TASK_CANCELLED"
    assert detail.events[-1].payload["source"] == "temporal_reconciler"


@pytest.mark.asyncio
async def test_reconciler_does_not_overwrite_cancelled_task_with_failed(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    repository.create_workflow_run(
        task_id=task.id,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="failed-run-id",
        status=WORKFLOW_RUN_QUEUED,
    )
    repository.update_task_status(task.id, TASK_STATUS_QUEUED)
    repository.cancel_task(task.id, reason="already cancelled", source="test")
    temporal = RecordingTemporalClient(describe_statuses={f"task-{task.id}": "FAILED"})

    await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert repository.get_task(task.id).status == TASK_STATUS_CANCELLED


@pytest.mark.asyncio
async def test_reconciler_terminal_event_is_idempotent(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    repository.create_workflow_run(
        task_id=task.id,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="failed-run-id",
        status=WORKFLOW_RUN_QUEUED,
    )
    repository.update_task_status(task.id, TASK_STATUS_QUEUED)
    temporal = RecordingTemporalClient(describe_statuses={f"task-{task.id}": "FAILED"})

    await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )
    await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    reconciliation_events = [
        event
        for event in detail.events
        if event.payload and event.payload.get("source") == "temporal_reconciler"
    ]
    assert len(reconciliation_events) == 1


@pytest.mark.asyncio
async def test_reconciler_leaves_nonterminal_temporal_workflow_unchanged(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    workflow_run = repository.create_workflow_run(
        task_id=task.id,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="running-run-id",
        status=WORKFLOW_RUN_QUEUED,
    )
    repository.update_task_status(task.id, TASK_STATUS_QUEUED)
    temporal = RecordingTemporalClient(describe_statuses={f"task-{task.id}": "RUNNING"})

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.terminal_reconciled == 0
    assert repository.get_task(task.id).status == TASK_STATUS_QUEUED
    assert repository.get_workflow_run(workflow_run.id).status == WORKFLOW_RUN_QUEUED


@pytest.mark.asyncio
async def test_reconciler_marks_succeeded_when_temporal_workflow_completed(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    workflow_run = repository.create_workflow_run(
        task_id=task.id,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="completed-run-id",
        status=WORKFLOW_RUN_QUEUED,
    )
    repository.update_task_status(task.id, TASK_STATUS_QUEUED)
    temporal = RecordingTemporalClient(describe_statuses={f"task-{task.id}": "COMPLETED"})

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.terminal_reconciled == 1
    assert repository.get_task(task.id).status == TASK_STATUS_SUCCEEDED
    assert repository.get_workflow_run(workflow_run.id).status == WORKFLOW_RUN_SUCCEEDED


@pytest.mark.asyncio
async def test_reconciler_starts_parent_execution_for_ready_materialized_plan(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Recover missed parent execution",
        description="The reconciler should start the WorkItem parent workflow.",
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    temporal = RecordingTemporalClient()

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.continuation_plans_scanned == 1
    assert result.continuations_enqueued == 1
    assert len(temporal.calls) == 1
    args, kwargs = temporal.calls[0]
    assert args[0] is WorkItemPlanExecutionWorkflow.run
    assert args[0] is not TaskWorkflow.run
    assert kwargs["id"] == f"work-item-plan-exec-{work_item.id}-{detail.plan.id}"
    assert kwargs["args"][0:3] == [project.id, work_item.id, detail.plan.id]
    execution = repository.get_work_item_plan_execution_run(work_item.id, detail.plan.id)
    assert execution is not None
    assert execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT
    assert execution.workflow_id == kwargs["id"]
    for link in materialized.links:
        task = repository.get_task(link.task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert repository.get_workflow_start_outbox(link.task_id) is None


@pytest.mark.asyncio
async def test_reconciler_enqueues_missed_materialized_continuation(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Implement scheduler missed continuation")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    upstream_step = approved.steps[0]
    downstream_step = approved.steps[1]
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plan_steps SET dependencies_json = ? WHERE id = ?",
            (f'["{upstream_step.step_key}"]', downstream_step.id),
        )
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    upstream = next(link for link in materialized.links if link.plan_step_id == upstream_step.id)
    downstream_task_ids = [
        dependency.downstream_task_id
        for dependency in materialized.task_dependencies
        if dependency.upstream_task_id == upstream.task_id
    ]
    selected_task_ids = [upstream.task_id, *downstream_task_ids]
    unselected_task_ids = [task_id for task_id in materialized.task_ids if task_id not in selected_task_ids]
    repository.start_work_item_plan_execution_run(
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        mode="service_scheduler",
        workflow_id=f"service-scheduler-{work_item.id}-{detail.plan.id}",
        selected_task_ids=selected_task_ids,
        start_mode="enqueue",
    )
    repository.update_task_status(upstream.task_id, TASK_STATUS_SUCCEEDED)
    patch_set = repository.create_patch_set(
        {
            "id": f"patch-{upstream.task_id}",
            "workItemId": work_item.id,
            "planId": detail.plan.id,
            "workPackageId": "pkg-upstream",
            "producingTaskId": upstream.task_id,
            "baseCommit": "base",
            "status": "pending",
            "affectedPaths": ["src/demo.py"],
            "diff": "--- src/demo.py\n+++ src/demo.py\n@@ -0,0 +1 @@\n+demo\n",
        }
    )
    repository.upsert_project_state(
        project_id=project.id,
        key=work_item_plan_integration_state_key(work_item.id, detail.plan.id),
        value={"headCommit": "integrated", "appliedPatchSetIds": [patch_set.id]},
    )
    temporal = RecordingTemporalClient()

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.continuation_plans_scanned == 1
    assert result.continuations_enqueued == 1
    enqueued_links = [
        link
        for link in materialized.links
        if repository.get_workflow_start_outbox(link.task_id) is not None
    ]
    assert len(enqueued_links) == 1
    assert enqueued_links[0].task_id in downstream_task_ids
    outbox = repository.get_workflow_start_outbox(enqueued_links[0].task_id)
    assert outbox is not None
    assert outbox.status == WORKFLOW_START_OUTBOX_PENDING
    assert repository.get_task(enqueued_links[0].task_id).status == TASK_STATUS_QUEUED
    for task_id in unselected_task_ids:
        task = repository.get_task(task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert repository.get_workflow_start_outbox(task_id) is None


@pytest.mark.asyncio
async def test_reconciler_rejects_orphan_materialized_task_outbox(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Reject orphan materialized outbox",
        description="The reconciler should not start task-level materialized outbox rows.",
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    task_id = materialized.task_ids[0]
    repository.prepare_task_start(
        task_id,
        workflow_id=f"task-{task_id}",
        task_queue="task-manager",
    )
    temporal = RecordingTemporalClient()

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.started == 0
    assert result.acked == 0
    assert result.failed == reconciler_module.DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS
    assert any("WorkItemPlanExecutionWorkflow" in error for error in result.errors)
    assert temporal.calls == []
    outbox = repository.get_workflow_start_outbox(task_id)
    assert outbox is not None
    assert outbox.status == WORKFLOW_START_OUTBOX_FAILED
    assert "WorkItemPlanExecutionWorkflow" in (outbox.last_error or {}).get("reason", "")


@pytest.mark.asyncio
async def test_reconciler_skips_cancelled_service_scheduler_execution_run(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Implement scheduler missed continuation")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    upstream_step = approved.steps[0]
    downstream_step = approved.steps[1]
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plan_steps SET dependencies_json = ? WHERE id = ?",
            (f'["{upstream_step.step_key}"]', downstream_step.id),
        )
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    upstream = next(link for link in materialized.links if link.plan_step_id == upstream_step.id)
    downstream_task_ids = [
        dependency.downstream_task_id
        for dependency in materialized.task_dependencies
        if dependency.upstream_task_id == upstream.task_id
    ]
    selected_task_ids = [upstream.task_id, *downstream_task_ids]
    repository.start_work_item_plan_execution_run(
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        mode="service_scheduler",
        workflow_id=f"service-scheduler-{work_item.id}-{detail.plan.id}",
        selected_task_ids=selected_task_ids,
        start_mode="enqueue",
    )
    repository.cancel_work_item_plan_execution_run(
        work_item.id,
        detail.plan.id,
        error={"reason": "test cancelled"},
    )
    repository.update_task_status(upstream.task_id, TASK_STATUS_SUCCEEDED)

    result = await reconcile_once(
        repository=repository,
        temporal_client=RecordingTemporalClient(),
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.continuation_plans_scanned == 1
    assert result.continuations_enqueued == 0
    for task_id in downstream_task_ids:
        assert repository.get_task(task_id).status == TASK_STATUS_CREATED
        assert repository.get_workflow_start_outbox(task_id) is None


@pytest.mark.asyncio
async def test_reconciler_skips_materialized_continuation_when_auto_execution_disabled(sqlite_path, tmp_path):
    limits_path = tmp_path / "runtime_limits.yaml"
    limits_path.write_text(
        "\n".join(
            [
                "version: 1",
                "task_execution:",
                "  auto_execution:",
                "    enabled: false",
                "    scope: materialized_work_items",
            ]
        ),
        encoding="utf-8",
    )
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Disable missed continuation",
        description="Ensure auto execution off skips ready materialized roots.",
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    temporal = RecordingTemporalClient()

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path, runtime_limits_path=str(limits_path)),
    )

    assert result.continuation_plans_scanned == 0
    assert result.continuations_enqueued == 0
    assert all(repository.get_workflow_start_outbox(link.task_id) is None for link in materialized.links)


@pytest.mark.asyncio
async def test_reconciler_skips_continuation_when_plan_outbox_pending(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Implement scheduler pending continuation")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    upstream_step = approved.steps[0]
    downstream_step = approved.steps[1]
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plan_steps SET dependencies_json = ? WHERE id = ?",
            (f'["{upstream_step.step_key}"]', downstream_step.id),
        )
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    upstream = next(link for link in materialized.links if link.plan_step_id == upstream_step.id)
    downstream = next(link for link in materialized.links if link.plan_step_id == downstream_step.id)
    repository.update_task_status(upstream.task_id, TASK_STATUS_SUCCEEDED)
    repository.prepare_task_start(
        downstream.task_id,
        workflow_id=f"task-{downstream.task_id}",
        task_queue="task-manager",
    )
    temporal = RecordingTemporalClient()

    result = await reconcile_once(
        repository=repository,
        temporal_client=temporal,
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.continuation_plans_scanned == 1
    assert result.continuations_enqueued == 0


class FailingRepositoryProxy:
    def __init__(self, repository, **failures):
        self.repository = repository
        self.failures = failures

    def __getattr__(self, name):
        return getattr(self.repository, name)

    def _fail_once(self, name: str) -> None:
        if self.failures.get(name, 0) > 0:
            self.failures[name] -= 1
            raise RuntimeError(f"{name} failed")

    def claim_workflow_start_outbox(self, *args, **kwargs):
        self._fail_once("claim_workflow_start_outbox")
        return self.repository.claim_workflow_start_outbox(*args, **kwargs)

    def list_active_temporal_workflow_runs(self, *args, **kwargs):
        self._fail_once("list_active_temporal_workflow_runs")
        return self.repository.list_active_temporal_workflow_runs(*args, **kwargs)

    def list_materialized_plans_with_ready_continuations(self, *args, **kwargs):
        self._fail_once("list_materialized_plans_with_ready_continuations")
        return self.repository.list_materialized_plans_with_ready_continuations(*args, **kwargs)

    def is_work_item_plan_parent_execution_active(self, *args, **kwargs):
        self._fail_once("is_work_item_plan_parent_execution_active")
        return self.repository.is_work_item_plan_parent_execution_active(*args, **kwargs)


@pytest.mark.asyncio
async def test_reconciler_reports_outbox_claim_failure(sqlite_path):
    repository = TaskRepository(sqlite_path)
    result = await reconcile_once(
        repository=FailingRepositoryProxy(repository, claim_workflow_start_outbox=1),
        temporal_client=RecordingTemporalClient(),
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert any("Workflow start outbox claim failed" in error for error in result.errors)


@pytest.mark.asyncio
async def test_reconciler_reports_terminal_workflow_listing_failure(sqlite_path):
    repository = TaskRepository(sqlite_path)
    result = await reconcile_once(
        repository=FailingRepositoryProxy(repository, list_active_temporal_workflow_runs=1),
        temporal_client=RecordingTemporalClient(),
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert any("Terminal workflow run listing failed" in error for error in result.errors)


@pytest.mark.asyncio
async def test_reconciler_reports_continuation_candidate_listing_failure(sqlite_path):
    repository = TaskRepository(sqlite_path)
    result = await reconcile_once(
        repository=FailingRepositoryProxy(repository, list_materialized_plans_with_ready_continuations=1),
        temporal_client=RecordingTemporalClient(),
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert any("Continuation candidate listing failed" in error for error in result.errors)


@pytest.mark.asyncio
async def test_reconciler_isolates_continuation_parent_status_failure(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    for title in ("Continuation one", "Continuation two"):
        work_item = repository.create_work_item(project_id=project.id, title=title)
        detail = repository.generate_rule_only_work_item_plan(work_item.id)
        repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
        repository.materialize_work_item_plan(work_item.id, detail.plan.id)

    async def fake_start_ready_materialized_work_item_tasks(**kwargs):
        return type("StartResult", (), {"selected_task_ids": [kwargs["plan_id"]]})()

    monkeypatch.setattr(
        reconciler_module,
        "start_ready_materialized_work_item_tasks",
        fake_start_ready_materialized_work_item_tasks,
    )

    result = await reconcile_once(
        repository=FailingRepositoryProxy(repository, is_work_item_plan_parent_execution_active=1),
        temporal_client=RecordingTemporalClient(),
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.continuation_plans_scanned == 2
    assert result.continuations_enqueued == 1
    assert any("Continuation reconciliation failed" in error for error in result.errors)

from test_api_tasks import RecordingTemporalClient, build_client

from app.db.repository import TASK_STATUS_CREATED, TASK_STATUS_QUEUED, WORKFLOW_START_OUTBOX_ACKED, TaskRepository
from app.temporal_app.workflows import TaskWorkflow, WorkItemPlanExecutionWorkflow


def test_task_recover_start_recovers_pending_outbox_and_is_idempotent(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal)
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Recover", "Recover pending outbox")
    repository.prepare_task_start(task.id, workflow_id=f"task-{task.id}", task_queue="task-manager")

    response = client.post(f"/tasks/{task.id}/recover-start", json={"reason": "restart repair"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "performed"
    assert body["action"] == "recover_start"
    assert body["affectedTaskIds"] == [task.id]
    assert body["details"]["workflowId"] == f"task-{task.id}"
    outbox = repository.get_workflow_start_outbox(task.id)
    assert outbox is not None
    assert outbox.status == WORKFLOW_START_OUTBOX_ACKED
    assert repository.get_task(task.id).status == TASK_STATUS_QUEUED
    assert len(temporal.calls) == 1

    second = client.post(f"/tasks/{task.id}/recover-start", json={"reason": "again"})

    assert second.status_code == 200
    assert second.json()["status"] == "noop"
    assert second.json()["reason"] == "task_already_started"
    assert len(temporal.calls) == 1


def test_work_item_recover_retries_first_failed_task(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post("/projects", json={"name": "Recover WorkItem", "repo_path": "/repo/recover"}).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Recover failed task", "description": "Retry failed materialized task."},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize"
    ).json()
    repository = TaskRepository(sqlite_path)
    task_id = next(
        candidate for candidate in materialized["task_ids"] if not repository.list_unsatisfied_task_dependencies(candidate)
    )
    repository.update_task_status(task_id, "FAILED")

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/recover",
        json={"action": "retry_failed_task", "targetId": task_id, "reason": "operator repair"},
        params={"plan_id": plan_id},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "performed"
    assert body["action"] == "retry_failed_task"
    assert body["affectedTaskIds"] == [task_id]
    assert body["details"]["executionRunId"] == f"work-item-plan-exec-{work_item['id']}-{plan_id}"
    task = repository.get_task(task_id)
    assert task is not None
    assert task.status == TASK_STATUS_CREATED
    assert task.workflow_id is None
    assert repository.get_workflow_start_outbox(task_id) is None
    assert len(temporal.calls) == 1
    args, kwargs = temporal.calls[0]
    assert args[0] is WorkItemPlanExecutionWorkflow.run
    assert args[0] is not TaskWorkflow.run
    assert kwargs["id"] == f"work-item-plan-exec-{work_item['id']}-{plan_id}"
    assert kwargs["args"][3]["selected_task_ids"] == [task_id]

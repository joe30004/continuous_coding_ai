from uuid import uuid4

from test_api_tasks import RecordingTemporalClient, build_client

from app.config import Settings
from app.db.connection import open_connection
from app.db.repository import (
    TASK_STATUS_CREATED,
    TASK_STATUS_FAILED,
    TASK_STATUS_QUEUED,
    TASK_STATUS_SUCCEEDED,
    TaskRepository,
)
from app.services.work_item_plan_execution_starter import (
    start_work_item_plan_execution_workflow,
)
from app.temporal_app import activities
from app.temporal_app.workflows import WorkItemPlanExecutionWorkflow


def _materialized_execution_client(sqlite_path):
    temporal = RecordingTemporalClient()
    client = build_client(sqlite_path, temporal_dependency=lambda: temporal, planning_human_gate_mode="always_skip")
    project = client.post(
        "/projects",
        json={"name": "Retry execution project", "repo_path": "/repo/retry-execution"},
    ).json()
    work_item = client.post(
        f"/projects/{project['id']}/work-items",
        json={"title": "Retry execution", "description": "Retry selected work."},
    ).json()
    detail = client.post(f"/projects/{project['id']}/work-items/{work_item['id']}/plans/generate").json()
    plan_id = detail["plan"]["id"]
    assert client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/approve",
        json={"decided_by": "api-test"},
    ).status_code == 200
    materialized = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/materialize",
        json={"mode": "multi_task"},
    ).json()
    repository = TaskRepository(sqlite_path)
    with open_connection(sqlite_path) as connection:
        existing_count = connection.execute(
            "SELECT COUNT(*) AS count FROM work_item_task_links WHERE work_item_id = ? AND plan_id = ?",
            (work_item["id"], plan_id),
        ).fetchone()["count"]
    while existing_count < 3:
        task = repository.create_task(f"Extra {existing_count}", "Extra retry task", project_id=project["id"])
        with open_connection(sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO work_item_task_links (
                  id, work_item_id, plan_id, plan_step_id, task_id, pipeline_step_id,
                  link_type, source_plan_step_ids_json, materialization_key, metadata_json, created_at
                ) VALUES (?, ?, ?, NULL, ?, NULL, ?, NULL, ?, NULL, datetime('now'))
                """,
                (str(uuid4()), work_item["id"], plan_id, task.id, "work_package_task", f"extra:{existing_count}"),
            )
        materialized["task_ids"].append(task.id)
        existing_count += 1
    return client, temporal, project, work_item, plan_id, materialized


def test_execution_retry_failed_only_skips_succeeded_tasks(sqlite_path):
    client, temporal, project, work_item, plan_id, materialized = _materialized_execution_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    task_ids = materialized["task_ids"][:2]
    assert len(task_ids) == 2
    repository.update_task_status(task_ids[0], TASK_STATUS_SUCCEEDED)
    repository.update_task_status(task_ids[1], TASK_STATUS_FAILED)
    repository.start_work_item_plan_execution_run(
        work_item_id=work_item["id"],
        plan_id=plan_id,
        mode="temporal_parent_workflow",
        workflow_id=f"work-item-plan-exec-{work_item['id']}-{plan_id}-attempt-1",
        force_new_attempt=True,
        selected_task_ids=task_ids,
    )
    repository.partial_fail_work_item_plan_execution_run(
        work_item["id"],
        plan_id,
        error={"reason": "selected tasks partially failed"},
    )
    repository.update_work_item_plan_execution_snapshot(
        work_item["id"],
        plan_id,
        selected_task_ids=task_ids,
        succeeded_task_ids=[task_ids[0]],
        failed_task_ids=[task_ids[1]],
    )

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/retry",
        json={"failedOnly": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["attempt"] == 2
    assert body["selectedTaskIds"] == [task_ids[1]]
    assert body["workflowId"].endswith("attempt-2")
    assert repository.get_task(task_ids[0]).status == TASK_STATUS_SUCCEEDED
    retried = repository.get_task(task_ids[1])
    assert retried.status == TASK_STATUS_CREATED
    assert retried.workflow_id is None
    args, kwargs = temporal.calls[-1]
    assert args[0] is WorkItemPlanExecutionWorkflow.run
    options = kwargs["args"][3]
    assert options["selected_task_ids"] == [task_ids[1]]
    assert options.get("force_new_attempt") is not True
    assert kwargs["id"].endswith("attempt-2")


def test_execution_retry_reserved_attempt_can_begin_select_and_prepare(
    sqlite_path,
    monkeypatch,
):
    client, temporal, project, work_item, plan_id, materialized = _materialized_execution_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    task_ids = materialized["task_ids"][:2]
    repository.update_task_status(task_ids[0], TASK_STATUS_SUCCEEDED)
    repository.update_task_status(task_ids[1], TASK_STATUS_FAILED)
    repository.start_work_item_plan_execution_run(
        work_item_id=work_item["id"],
        plan_id=plan_id,
        mode="temporal_parent_workflow",
        workflow_id=f"work-item-plan-exec-{work_item['id']}-{plan_id}-attempt-1",
        force_new_attempt=True,
        selected_task_ids=task_ids,
    )
    repository.partial_fail_work_item_plan_execution_run(
        work_item["id"],
        plan_id,
        error={"reason": "selected tasks partially failed"},
    )
    repository.update_work_item_plan_execution_snapshot(
        work_item["id"],
        plan_id,
        selected_task_ids=task_ids,
        succeeded_task_ids=[task_ids[0]],
        failed_task_ids=[task_ids[1]],
    )

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/retry",
        json={"failedOnly": True},
    )
    assert response.status_code == 200
    _, kwargs = temporal.calls[-1]
    options = kwargs["args"][3]
    monkeypatch.setattr(activities, "TaskRepository", lambda _path: TaskRepository(sqlite_path))
    monkeypatch.setattr(
        activities,
        "get_settings",
        lambda: Settings(sqlite_path=sqlite_path),
    )
    payload = {
        "project_id": project["id"],
        "work_item_id": work_item["id"],
        "plan_id": plan_id,
        "workflow_id": kwargs["id"],
        "workflow_run_id": "retry-run-id",
        **options,
        "force_new_attempt": True,
    }

    first_begin = __import__("asyncio").run(activities.begin_work_item_plan_execution(payload))
    second_begin = __import__("asyncio").run(activities.begin_work_item_plan_execution(payload))
    batch = __import__("asyncio").run(activities.select_work_item_plan_ready_batch(payload))
    prepared = __import__("asyncio").run(
        activities.prepare_work_item_plan_child_task_start(
            {**payload, "task_id": task_ids[1], "workflow_id": f"task-{task_ids[1]}"}
        )
    )

    assert first_begin["attempt"] == 2
    assert second_begin["attempt"] == 2
    assert batch["selected_task_ids"] == [task_ids[1]]
    assert prepared["workflow_id"] == f"task-{task_ids[1]}"
    assert repository.get_task(task_ids[1]).status == TASK_STATUS_QUEUED
    assert repository.get_task(task_ids[0]).status == TASK_STATUS_SUCCEEDED
    assert repository.get_work_item_plan_execution_run(work_item["id"], plan_id).attempt == 2


def test_execution_starter_force_restart_uses_attempt_specific_workflow_id(sqlite_path):
    _client, temporal, project, work_item, plan_id, _materialized = _materialized_execution_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    first = __import__("asyncio").run(
        start_work_item_plan_execution_workflow(
            project_id=project["id"],
            work_item_id=work_item["id"],
            plan_id=plan_id,
            repository=repository,
            settings=Settings(sqlite_path=sqlite_path),
            temporal_client=temporal,
        )
    )
    repository.fail_work_item_plan_execution_run(
        work_item["id"],
        plan_id,
        error={"reason": "retry"},
    )

    second = __import__("asyncio").run(
        start_work_item_plan_execution_workflow(
            project_id=project["id"],
            work_item_id=work_item["id"],
            plan_id=plan_id,
            repository=repository,
            settings=Settings(sqlite_path=sqlite_path),
            temporal_client=temporal,
            force_restart=True,
        )
    )

    assert first.attempt == 1
    assert second.attempt == 2
    assert second.workflow_id.endswith("-attempt-2")
    assert temporal.calls[-1][1]["id"] == second.workflow_id
    assert temporal.calls[-1][1]["args"][3].get("force_new_attempt") is not True


def test_execution_retry_full_selected_excludes_succeeded_tasks(sqlite_path):
    client, temporal, project, work_item, plan_id, materialized = _materialized_execution_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    task_ids = materialized["task_ids"][:3]
    assert len(task_ids) == 3
    repository.update_task_status(task_ids[0], TASK_STATUS_SUCCEEDED)
    repository.update_task_status(task_ids[1], TASK_STATUS_FAILED)
    repository.update_task_status(task_ids[2], TASK_STATUS_FAILED)
    repository.start_work_item_plan_execution_run(
        work_item_id=work_item["id"],
        plan_id=plan_id,
        mode="temporal_parent_workflow",
        workflow_id=f"work-item-plan-exec-{work_item['id']}-{plan_id}-attempt-1",
        force_new_attempt=True,
        selected_task_ids=task_ids,
    )
    repository.fail_work_item_plan_execution_run(work_item["id"], plan_id, error={"reason": "failed"})
    repository.update_work_item_plan_execution_snapshot(
        work_item["id"],
        plan_id,
        selected_task_ids=task_ids,
        succeeded_task_ids=[task_ids[0]],
        failed_task_ids=task_ids[1:],
    )

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/retry",
        json={"failedOnly": False},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["selectedTaskIds"] == task_ids[1:]
    assert repository.get_task(task_ids[0]).status == TASK_STATUS_SUCCEEDED
    assert repository.get_task(task_ids[1]).status == TASK_STATUS_CREATED
    assert repository.get_task(task_ids[2]).status == TASK_STATUS_CREATED
    assert temporal.calls[-1][1]["args"][3]["selected_task_ids"] == task_ids[1:]


def test_service_scheduler_cancel_blocks_downstream_continuation(sqlite_path):
    client, _temporal, project, work_item, plan_id, materialized = _materialized_execution_client(sqlite_path)
    repository = TaskRepository(sqlite_path)
    task_ids = materialized["task_ids"][:2]
    assert len(task_ids) == 2
    repository.start_work_item_plan_execution_run(
        work_item_id=work_item["id"],
        plan_id=plan_id,
        mode="service_scheduler",
        workflow_id=f"{work_item['id']}:{plan_id}:attempt-1",
        selected_task_ids=task_ids,
        start_mode="enqueue",
    )
    repository.update_work_item_plan_execution_snapshot(
        work_item["id"],
        plan_id,
        running_task_ids=[task_ids[0]],
        selected_task_ids=task_ids,
    )

    response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/cancel",
        json={"reason": "stop downstream"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"

    repository.update_task_status(task_ids[0], TASK_STATUS_SUCCEEDED)
    continue_response = client.post(
        f"/projects/{project['id']}/work-items/{work_item['id']}/plans/{plan_id}/execution/continue"
    )
    assert continue_response.status_code == 200
    assert continue_response.json()["execution"]["status"] == "cancelled"
    assert repository.get_task(task_ids[1]).status not in {TASK_STATUS_QUEUED, TASK_STATUS_SUCCEEDED}

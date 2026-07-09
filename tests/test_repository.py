from datetime import datetime, timedelta

from app.db.connection import open_connection
from app.db.repository import (
    RUNTIME_COMPONENT_FAILED,
    RUNTIME_COMPONENT_OK,
    RUNTIME_COMPONENT_STALE,
    RUNTIME_COMPONENT_UNAVAILABLE,
    TASK_STATUS_RUNNING,
    TaskRepository,
    current_timestamp,
)


def test_current_timestamp_uses_shanghai_timezone_with_second_precision():
    timestamp = current_timestamp()
    parsed = datetime.fromisoformat(timestamp)

    assert timestamp.endswith("+08:00")
    assert parsed.utcoffset() == timedelta(hours=8)
    assert parsed.microsecond == 0


def test_repository_normalizes_stored_utc_timestamps_to_shanghai_seconds(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Legacy", "Normalize timestamps")

    with open_connection(sqlite_path) as connection:
        connection.execute(
            """
            UPDATE tasks
            SET created_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                "2026-07-09T15:20:08.094050+00:00",
                "2026-07-09T15:20:09.123456+00:00",
                task.id,
            ),
        )

    normalized = repository.get_task(task.id)

    assert normalized is not None
    assert normalized.created_at == "2026-07-09T23:20:08+08:00"
    assert normalized.updated_at == "2026-07-09T23:20:09+08:00"


def test_repository_creates_and_reads_task_detail(sqlite_path):
    repository = TaskRepository(sqlite_path)

    task = repository.create_task("Demo", "Run a long task")
    repository.update_task_status(task.id, TASK_STATUS_RUNNING)
    repository.append_event(task.id, "GRAPH_STEP_STARTED", "Started intake", {"step": "INTAKE"})
    artifact = repository.create_artifact(
        task.id,
        "INTAKE_SUMMARY",
        "Intake summary",
        {"summary": "Captured request"},
    )

    detail = repository.get_task_detail(task.id)

    assert detail is not None
    assert detail.task.id == task.id
    assert detail.task.status == TASK_STATUS_RUNNING
    assert [event.type for event in detail.events] == [
        "TASK_CREATED",
        "GRAPH_STEP_STARTED",
        "ARTIFACT_CREATED",
    ]
    assert detail.artifacts == [artifact]


def test_repository_copies_artifact_stage_metadata_to_event(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Persist artifact metadata")

    repository.create_artifact(
        task.id,
        "EXPLORE_REPORT",
        "Explore report",
        {
            "schema_version": 1,
            "stage": "EXPLORE",
            "stage_status": "COMPLETED",
            "summary": "Explored the task",
        },
    )

    detail = repository.get_task_detail(task.id)

    assert detail is not None
    artifact_event = detail.events[-1]
    assert artifact_event.type == "ARTIFACT_CREATED"
    assert artifact_event.payload == {
        "artifact_id": detail.artifacts[0].id,
        "type": "EXPLORE_REPORT",
        "name": "Explore report",
        "schema_version": 1,
        "stage": "EXPLORE",
        "stage_status": "COMPLETED",
    }



def test_repository_lists_and_filters_tasks(sqlite_path):
    repository = TaskRepository(sqlite_path)
    first = repository.create_task("First", "First task")
    second = repository.create_task("Second", "Second task")
    repository.update_task_status(second.id, TASK_STATUS_RUNNING)

    all_tasks = repository.list_tasks(limit=10)
    running_tasks = repository.list_tasks(status=TASK_STATUS_RUNNING)

    assert {task.id for task in all_tasks} == {first.id, second.id}
    assert [task.id for task in running_tasks] == [second.id]


def test_repository_sets_workflow_metadata(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run a workflow")

    updated = repository.set_workflow_metadata(
        task.id,
        workflow_id=f"task-{task.id}",
        workflow_run_id="run-id",
    )

    assert updated is not None
    assert updated.workflow_id == f"task-{task.id}"
    assert updated.workflow_run_id == "run-id"
    assert updated.status == "QUEUED"


def test_repository_records_runtime_component_heartbeat(sqlite_path):
    repository = TaskRepository(sqlite_path)

    created = repository.record_runtime_component_heartbeat(
        "temporal-worker",
        detail={"task_queue": "task-manager"},
        now="2026-07-09T18:00:00+08:00",
    )
    updated = repository.record_runtime_component_heartbeat(
        "temporal-worker",
        detail={"task_queue": "task-manager", "pid": 123},
        now="2026-07-09T18:00:05+08:00",
    )

    assert created.name == "temporal-worker"
    assert created.status == RUNTIME_COMPONENT_OK
    assert created.detail == {"task_queue": "task-manager"}
    assert updated.last_seen_at == "2026-07-09T18:00:05+08:00"
    assert updated.detail == {"task_queue": "task-manager", "pid": 123}


def test_repository_reports_runtime_component_health(sqlite_path):
    repository = TaskRepository(sqlite_path)

    unavailable = repository.get_runtime_component_health(
        "temporal-worker",
        stale_after_seconds=15,
        now="2026-07-09T18:00:00+08:00",
    )
    assert unavailable.status == RUNTIME_COMPONENT_UNAVAILABLE

    repository.record_runtime_component_heartbeat(
        "temporal-worker",
        now="2026-07-09T18:00:00+08:00",
    )
    fresh = repository.get_runtime_component_health(
        "temporal-worker",
        stale_after_seconds=15,
        now="2026-07-09T18:00:05+08:00",
    )
    stale = repository.get_runtime_component_health(
        "temporal-worker",
        stale_after_seconds=15,
        now="2026-07-09T18:00:20+08:00",
    )

    assert fresh.status == RUNTIME_COMPONENT_OK
    assert fresh.age_seconds == 5
    assert stale.status == RUNTIME_COMPONENT_STALE
    assert stale.age_seconds == 20


def test_repository_reports_failed_runtime_component(sqlite_path):
    repository = TaskRepository(sqlite_path)

    repository.record_runtime_component_heartbeat(
        "temporal-worker",
        status=RUNTIME_COMPONENT_FAILED,
        detail={"error": "worker crashed"},
        now="2026-07-09T18:00:00+08:00",
    )

    health = repository.get_runtime_component_health(
        "temporal-worker",
        stale_after_seconds=15,
        now="2026-07-09T18:00:01+08:00",
    )

    assert health.status == RUNTIME_COMPONENT_FAILED
    assert health.metadata == {"error": "worker crashed"}

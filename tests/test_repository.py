from app.db.repository import TASK_STATUS_RUNNING, TaskRepository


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

import pytest
from test_reconciler import RecordingTemporalClient

from app.config import Settings
from app.db.connection import open_connection
from app.db.repository import (
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    BACKLOG_STATUS_PENDING,
    RESOURCE_LOCK_ACTIVE,
    RESOURCE_LOCK_EXPIRED,
    RESOURCE_LOCK_RELEASED,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CREATED,
    TASK_STATUS_SUCCEEDED,
    TaskRepository,
)
from app.services.reconciler import reconcile_once


@pytest.mark.asyncio
async def test_reconciler_releases_terminal_holder_lock_and_requeues_backlog(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Lock recovery", "/repo/lock-recovery")
    holder = repository.create_task("Holder", "Hold lock", project_id=project.id)
    blocked = repository.create_task("Blocked", "Wait for lock", project_id=project.id)
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Blocked",
        description="Wait for lock",
        source_type="manual",
        source_id="blocked-lock",
    )
    resource_key = f"capability:{project.id}:dependencies"
    lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=resource_key,
        holder_type="task_workflow",
        holder_id=f"task_workflow:{holder.id}",
        task_id=holder.id,
        ttl_seconds=3600,
    )
    assert lock.status == RESOURCE_LOCK_ACTIVE
    repository.update_task_status(holder.id, TASK_STATUS_SUCCEEDED)
    repository.update_task_status(blocked.id, TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK)
    repository.mark_backlog_item_status(
        item.id,
        status=BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
        reason="blocked by lock",
        error={"requested_resource_key": resource_key, "requested_mode": "exclusive"},
    )
    # Attach the blocked task to the backlog row directly; the public blocker path normally does this via activities.
    with open_connection(sqlite_path) as connection:
        connection.execute("UPDATE backlog_items SET task_id = ? WHERE id = ?", (blocked.id, item.id))

    result = await reconcile_once(
        repository=repository,
        temporal_client=RecordingTemporalClient(),
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.resource_lock_backlog_requeued == 1
    updated_lock = repository.list_resource_locks(project_id=project.id, status=RESOURCE_LOCK_RELEASED)[0]
    assert updated_lock.id == lock.id
    assert updated_lock.metadata["release_reason"] == "holder_terminal"
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_PENDING
    assert repository.get_task(blocked.id).status == TASK_STATUS_CREATED


@pytest.mark.asyncio
async def test_reconciler_expires_stale_resource_lock(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Stale lock", "/repo/stale-lock")
    task = repository.create_task("Holder", "Hold lock", project_id=project.id)
    lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:stale",
        holder_type="task_workflow",
        holder_id=f"task_workflow:{task.id}",
        task_id=task.id,
        ttl_seconds=1,
    )
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE resource_locks SET expires_at = datetime('now', '-1 second') WHERE id = ?",
            (lock.id,),
        )

    result = await reconcile_once(
        repository=repository,
        temporal_client=RecordingTemporalClient(),
        settings=Settings(sqlite_path=sqlite_path),
    )

    assert result.resource_locks_expired == 1
    expired = repository.list_resource_locks(project_id=project.id, status=RESOURCE_LOCK_EXPIRED)[0]
    assert expired.id == lock.id
    events = repository.get_task_detail(task.id).events
    assert [event for event in events if event.type == "RESOURCE_LOCK_EXPIRED"]

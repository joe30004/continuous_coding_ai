import pytest

from app.db.connection import open_connection
from app.db.repository import (
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    BACKLOG_STATUS_PENDING,
    RESOURCE_LOCK_ACTIVE,
    RESOURCE_LOCK_RELEASED,
    ResourceLockConflictError,
    TaskRepository,
)


def test_repository_acquires_resource_lock_idempotently_for_same_holder(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    task = repository.create_task("Code task", "Implement change", project_id=project.id)

    first = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"project:{project.id}:code-write",
        holder_type="task_workflow",
        holder_id=task.id,
        task_id=task.id,
        metadata={"phase": "implement"},
    )
    second = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"project:{project.id}:code-write",
        holder_type="task_workflow",
        holder_id=task.id,
        task_id=task.id,
    )

    assert second.id == first.id
    assert first.status == RESOURCE_LOCK_ACTIVE
    assert first.metadata == {"phase": "implement"}
    assert repository.list_active_resource_locks_for_task(task.id) == [second]


def test_repository_resource_lock_conflicts_for_different_holder(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    first_task = repository.create_task("First task", "Implement first", project_id=project.id)
    second_task = repository.create_task("Second task", "Implement second", project_id=project.id)
    resource_key = f"project:{project.id}:code-write"

    held = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=resource_key,
        holder_type="task_workflow",
        holder_id=first_task.id,
        task_id=first_task.id,
    )

    with pytest.raises(ResourceLockConflictError) as exc_info:
        repository.acquire_resource_lock(
            project_id=project.id,
            resource_key=resource_key,
            holder_type="task_workflow",
            holder_id=second_task.id,
            task_id=second_task.id,
        )

    assert exc_info.value.active_lock.id == held.id


def test_repository_path_locks_detect_exact_and_subtree_conflicts(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    holder = repository.create_task("Holder", "Hold app db", project_id=project.id)
    waiter = repository.create_task("Waiter", "Update app db file", project_id=project.id)

    held = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"path:{project.id}:app/db/**",
        holder_type="task_workflow",
        holder_id=holder.id,
        task_id=holder.id,
    )

    with pytest.raises(ResourceLockConflictError) as exc_info:
        repository.acquire_resource_lock(
            project_id=project.id,
            resource_key=f"path:{project.id}:app/db/repository.py",
            holder_type="task_workflow",
            holder_id=waiter.id,
            task_id=waiter.id,
        )

    assert exc_info.value.active_lock.id == held.id
    assert exc_info.value.requested_resource_key == f"path:{project.id}:app/db/repository.py"
    assert exc_info.value.blocking_resource_key == f"path:{project.id}:app/db/**"

    repository.release_resource_locks_for_holder(holder_type="task_workflow", holder_id=holder.id)
    file_lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"path:{project.id}:app/db/repository.py",
        holder_type="task_workflow",
        holder_id=holder.id,
        task_id=holder.id,
    )
    with pytest.raises(ResourceLockConflictError) as reverse_exc:
        repository.acquire_resource_lock(
            project_id=project.id,
            resource_key=f"path:{project.id}:app/db/**",
            holder_type="task_workflow",
            holder_id=waiter.id,
            task_id=waiter.id,
        )
    assert reverse_exc.value.active_lock.id == file_lock.id


def test_repository_path_locks_allow_unrelated_modules(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    first_task = repository.create_task("DB", "Update db", project_id=project.id)
    second_task = repository.create_task("API", "Update api", project_id=project.id)

    first = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"path:{project.id}:app/db/**",
        holder_type="task_workflow",
        holder_id=first_task.id,
        task_id=first_task.id,
    )
    second = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"path:{project.id}:app/api/**",
        holder_type="task_workflow",
        holder_id=second_task.id,
        task_id=second_task.id,
    )

    assert first.id != second.id


def test_repository_requeues_backlog_after_path_lock_releases(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    blocker = repository.create_task("Blocker", "Hold db", project_id=project.id)
    item = repository.create_backlog_item(
        project_id=project.id,
        title="DB work",
        description="Update app/db/repository.py",
        source_type="manual-approved",
    )
    repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"path:{project.id}:app/db/**",
        holder_type="task_workflow",
        holder_id=blocker.id,
        task_id=blocker.id,
    )
    repository.mark_backlog_item_status(
        item.id,
        status=BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
        error={
            "requested_resource_key": f"path:{project.id}:app/db/repository.py",
            "blocking_resource_key": f"path:{project.id}:app/db/**",
        },
    )

    assert repository.requeue_unblocked_resource_lock_backlog_items(project.id) == 0
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK

    repository.release_resource_locks_for_holder(holder_type="task_workflow", holder_id=blocker.id)

    assert repository.requeue_unblocked_resource_lock_backlog_items(project.id) == 1
    requeued = repository.get_backlog_item(item.id)
    assert requeued.status == BACKLOG_STATUS_PENDING
    assert requeued.error is None


def test_repository_resource_locks_are_scoped_by_project_key(sqlite_path):
    repository = TaskRepository(sqlite_path)
    first_project = repository.create_project("First", "/repo/first")
    second_project = repository.create_project("Second", "/repo/second")
    first_task = repository.create_task("First task", "Implement first", project_id=first_project.id)
    second_task = repository.create_task("Second task", "Implement second", project_id=second_project.id)

    first = repository.acquire_resource_lock(
        project_id=first_project.id,
        resource_key=f"project:{first_project.id}:code-write",
        holder_type="task_workflow",
        holder_id=first_task.id,
        task_id=first_task.id,
    )
    second = repository.acquire_resource_lock(
        project_id=second_project.id,
        resource_key=f"project:{second_project.id}:code-write",
        holder_type="task_workflow",
        holder_id=second_task.id,
        task_id=second_task.id,
    )

    assert first.id != second.id
    assert first.project_id == first_project.id
    assert second.project_id == second_project.id


def test_repository_releases_resource_locks_idempotently(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    task = repository.create_task("Code task", "Implement change", project_id=project.id)
    lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"project:{project.id}:code-write",
        holder_type="task_workflow",
        holder_id=task.id,
        task_id=task.id,
    )

    assert repository.release_resource_locks_for_holder(
        holder_type="task_workflow",
        holder_id=task.id,
        metadata={"reason": "completed"},
    ) == 1
    assert repository.release_resource_locks_for_holder(
        holder_type="task_workflow",
        holder_id=task.id,
    ) == 0
    assert repository.list_active_resource_locks_for_task(task.id) == []

    with open_connection(sqlite_path) as connection:
        row = connection.execute("SELECT * FROM resource_locks WHERE id = ?", (lock.id,)).fetchone()
    assert row["status"] == RESOURCE_LOCK_RELEASED
    assert row["released_at"] is not None


def test_repository_lists_and_releases_multiple_capability_locks(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    first_task = repository.create_task("Dependencies", "Update deps", project_id=project.id)
    second_task = repository.create_task("Auth", "Update auth", project_id=project.id)

    dependency_lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:dependencies",
        holder_type="task_workflow",
        holder_id=first_task.id,
        task_id=first_task.id,
    )
    auth_lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:auth",
        holder_type="task_workflow",
        holder_id=second_task.id,
        task_id=second_task.id,
    )

    active = repository.list_active_resource_locks(
        project_id=project.id,
        resource_key_prefix=f"capability:{project.id}:",
    )
    assert {lock.id for lock in active} == {dependency_lock.id, auth_lock.id}
    with pytest.raises(ResourceLockConflictError):
        repository.acquire_resource_lock(
            project_id=project.id,
            resource_key=f"capability:{project.id}:dependencies",
            holder_type="task_workflow",
            holder_id=second_task.id,
            task_id=second_task.id,
        )

    assert repository.release_resource_locks_for_holder(
        holder_type="task_workflow",
        holder_id=first_task.id,
    ) == 1
    assert repository.list_active_resource_locks_for_task(first_task.id) == []


def test_repository_lists_resource_locks_with_control_plane_filters(sqlite_path):
    repository = TaskRepository(sqlite_path)
    first_project = repository.create_project("First", "/repo/first")
    second_project = repository.create_project("Second", "/repo/second")
    first_task = repository.create_task("Dependencies", "Update deps", project_id=first_project.id)
    second_task = repository.create_task("Docs", "Update docs", project_id=first_project.id)
    other_task = repository.create_task("Other", "Other repo", project_id=second_project.id)

    dependency_lock = repository.acquire_resource_lock(
        project_id=first_project.id,
        resource_key=f"capability:{first_project.id}:dependencies",
        holder_type="task_workflow",
        holder_id=first_task.id,
        task_id=first_task.id,
    )
    docs_lock = repository.acquire_resource_lock(
        project_id=first_project.id,
        resource_key=f"path:{first_project.id}:docs/**",
        holder_type="integration",
        holder_id="integration-run",
        task_id=second_task.id,
    )
    repository.acquire_resource_lock(
        project_id=second_project.id,
        resource_key=f"capability:{second_project.id}:dependencies",
        holder_type="task_workflow",
        holder_id=other_task.id,
        task_id=other_task.id,
    )
    repository.release_resource_locks_for_holder(holder_type="integration", holder_id="integration-run")

    active_dependencies = repository.list_resource_locks(
        project_id=first_project.id,
        status=RESOURCE_LOCK_ACTIVE,
        resource_key_prefix=f"capability:{first_project.id}:",
        holder_type="task_workflow",
        task_id=first_task.id,
    )
    assert active_dependencies == [dependency_lock]
    released = repository.list_resource_locks(project_id=first_project.id, status=RESOURCE_LOCK_RELEASED)
    assert [lock.id for lock in released] == [docs_lock.id]
    assert repository.list_active_resource_locks(project_id=first_project.id, holder_type="integration") == []
    assert len(repository.list_resource_locks(project_id=first_project.id, limit=1)) == 1


def test_repository_lists_stale_resource_locks_without_mutating(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("First", "/repo/first")
    stale_task = repository.create_task("Stale", "Expired lock", project_id=project.id)
    fresh_task = repository.create_task("Fresh", "Fresh lock", project_id=project.id)
    timeless_task = repository.create_task("Timeless", "No TTL", project_id=project.id)
    released_task = repository.create_task("Released", "Released stale", project_id=project.id)

    stale_lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:stale",
        holder_type="task_workflow",
        holder_id=stale_task.id,
        task_id=stale_task.id,
        ttl_seconds=1,
    )
    fresh_lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:fresh",
        holder_type="task_workflow",
        holder_id=fresh_task.id,
        task_id=fresh_task.id,
        ttl_seconds=3600,
    )
    repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:timeless",
        holder_type="task_workflow",
        holder_id=timeless_task.id,
        task_id=timeless_task.id,
    )
    released_lock = repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:released",
        holder_type="task_workflow",
        holder_id=released_task.id,
        task_id=released_task.id,
        ttl_seconds=1,
    )
    repository.release_resource_locks_for_holder(holder_type="task_workflow", holder_id=released_task.id)
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE resource_locks SET expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", stale_lock.id),
        )
        connection.execute(
            "UPDATE resource_locks SET expires_at = ? WHERE id = ?",
            ("2999-01-01T00:00:00+00:00", fresh_lock.id),
        )

    stale = repository.list_stale_resource_locks(
        project_id=project.id,
        now="2026-07-28T09:00:00+00:00",
    )

    assert [lock.id for lock in stale] == [stale_lock.id]
    assert fresh_lock.id not in {lock.id for lock in stale}
    assert repository.list_resource_locks(project_id=project.id, status=RESOURCE_LOCK_RELEASED)[0].id == released_lock.id
    with open_connection(sqlite_path) as connection:
        row = connection.execute("SELECT status, released_at FROM resource_locks WHERE id = ?", (stale_lock.id,)).fetchone()
    assert row["status"] == RESOURCE_LOCK_ACTIVE
    assert row["released_at"] is None

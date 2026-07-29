from app.db.repository import TaskRepository


def test_repository_persists_users_memberships_and_audit_events(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Auth Project", ".")

    user = repository.upsert_user(
        user_id="user-1",
        display_name="User One",
        email="user@example.com",
        external_id="external-1",
        role="user",
    )
    membership = repository.add_project_membership(
        project_id=project.id,
        user_id=user.id,
        role="viewer",
    )
    event = repository.record_audit_event(
        actor_user_id=user.id,
        actor_display=user.display_name,
        action="project.view",
        target_type="project",
        target_id=project.id,
        project_id=project.id,
        before={"status": "before"},
        after={"status": "after"},
        reason="test",
        request_id="request-1",
    )

    assert repository.get_user(user.id) == user
    assert repository.get_user_by_email("user@example.com") == user
    assert repository.get_user_by_external_id("external-1") == user
    assert repository.get_project_membership(project.id, user.id) == membership
    assert repository.list_project_memberships(project_id=project.id) == [membership]

    events = repository.list_audit_events(project_id=project.id)
    assert events == [event]
    assert events[0].before == {"status": "before"}
    assert events[0].after == {"status": "after"}


def test_create_project_can_assign_owner_membership(sqlite_path):
    repository = TaskRepository(sqlite_path)
    repository.upsert_user(user_id="owner-1", display_name="Owner", role="admin")

    project = repository.create_project("Owned Project", ".", owner_user_id="owner-1")

    membership = repository.get_project_membership(project.id, "owner-1")
    assert membership is not None
    assert membership.role == "owner"

import pytest

from app.db.repository import (
    AUTOMATION_EXECUTION_STARTED,
    AUTOMATION_MODE_AUTO_RUN_TO_PR,
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    BACKLOG_STATUS_PENDING,
    BACKLOG_STATUS_QUEUED,
    BACKLOG_STATUS_WAITING_FOR_APPROVAL,
    PROJECT_AGENT_RUN_FAILED,
    PROJECT_AGENT_RUN_SUCCEEDED,
    PROJECT_AGENT_STATE_DISABLED,
    PROJECT_AGENT_STATE_IDLE,
    RESOURCE_LOCK_EXCLUSIVE,
    TaskRepository,
)
from app.platform_nodes.runtime_limits import default_runtime_limits
from app.temporal_app import project_agent_activities as activities


def patch_activity_repository(monkeypatch, sqlite_path: str) -> None:
    def fake_repository():
        return TaskRepository(sqlite_path)

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)


async def test_load_project_agent_context_creates_run_and_handles_disabled(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id, enabled=False)
    patch_activity_repository(monkeypatch, sqlite_path)

    context = await activities.load_project_agent_context(agent.id, {"type": "signal", "id": "wake-1"})

    assert context["enabled"] is False
    assert context["run_id"]
    updated_agent = repository.get_project_agent(agent.id)
    assert updated_agent is not None
    assert updated_agent.state == PROJECT_AGENT_STATE_DISABLED


async def test_observation_and_proposals_are_idempotent(sqlite_path, monkeypatch, tmp_path):
    (tmp_path / "module.py").write_text("# TODO: add coverage\n", encoding="utf-8")
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", str(tmp_path))
    agent = repository.create_project_agent(project_id=project.id)
    run = repository.create_project_agent_run(
        project_agent_id=agent.id,
        trigger_type="signal",
        trigger_id="wake-1",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    observation = await activities.observe_project(agent.id, run.id)
    first = await activities.create_project_agent_backlog_proposals(agent.id, run.id, observation)
    second = await activities.create_project_agent_backlog_proposals(agent.id, run.id, observation)

    assert observation["candidate_count"] == 1
    assert first["proposal_first"] is True
    assert first["proposal_ids"] == second["proposal_ids"]
    items = repository.list_backlog_items(project_id=project.id, status=BACKLOG_STATUS_PENDING)
    assert len(items) == 1
    assert items[0].source_type == "todo-scan"


async def test_shadow_auto_run_records_would_run_without_mutating_backlog(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id, max_concurrent_tasks=1)
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    rule = repository.create_automation_rule(
        project_id=project.id,
        name="Docs shadow",
        source_type="todo-scan",
        mode="shadow-auto-run",
        payload={"files": ["docs/readme.md"], "diff_lines": 5},
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Docs TODO",
        description="Fix docs TODO",
        source_type="todo-scan",
        source_id="docs/readme.md:1:abc",
        rule_id=rule.id,
        risk_level="LOW",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    summary = await activities.evaluate_project_agent_shadow_autonomy(
        agent.id,
        run.id,
        {"candidate_count": 1},
        {"proposal_ids": [item.id]},
    )

    assert summary["would_run_count"] == 1
    assert summary["decision_counts"] == {"would_run": 1}
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_PENDING
    assert repository.get_backlog_item(item.id).task_id is None
    decisions = repository.list_automation_decisions(project_id=project.id, would_run=True)
    assert len(decisions) == 1
    assert decisions[0].backlog_item_id == item.id
    assert repository.list_approval_requests(project_id=project.id) == []
    assert repository.get_project_state(project.id, "last_shadow_autonomy_summary").value["would_run_count"] == 1


async def test_shadow_auto_run_blocks_sensitive_path(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id, max_concurrent_tasks=1)
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    rule = repository.create_automation_rule(
        project_id=project.id,
        name="Auth shadow",
        source_type="todo-scan",
        mode="shadow-auto-run",
        payload={"files": ["app/auth/session.py"], "diff_lines": 5},
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Auth TODO",
        description="Fix auth TODO",
        source_type="todo-scan",
        source_id="app/auth/session.py:1:abc",
        rule_id=rule.id,
        risk_level="LOW",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    summary = await activities.evaluate_project_agent_shadow_autonomy(
        agent.id,
        run.id,
        {"candidate_count": 1},
        {"proposal_ids": [item.id]},
    )

    assert summary["would_run_count"] == 0
    assert summary["decision_counts"] == {"blocked": 1}
    decision = repository.list_automation_decisions(project_id=project.id)[0]
    assert "sensitive_path_matched" in decision.risk_reasons
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_PENDING


async def test_auto_run_to_pr_policy_decision_creates_autonomous_pipeline_task(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    repository.ensure_builtin_workflow_definitions()
    agent = repository.create_project_agent(
        project_id=project.id,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["todo-scan"]},
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    rule = repository.create_automation_rule(
        project_id=project.id,
        name="Docs auto PR",
        source_type="todo-scan",
        mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
        payload={"files": ["docs/readme.md"], "diff_lines": 5},
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Docs TODO",
        description="Fix docs TODO",
        source_type="todo-scan",
        source_id="docs/readme.md:1:abc",
        rule_id=rule.id,
        risk_level="LOW",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    summary = await activities.evaluate_project_agent_shadow_autonomy(
        agent.id,
        run.id,
        {"candidate_count": 1},
        {"proposal_ids": [item.id]},
    )
    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=1)
    child = await activities.create_auto_run_to_pr_task(
        agent.id,
        run.id,
        runnable[0]["backlog_item_id"],
        runnable[0]["automation_decision_id"],
    )
    decision = repository.list_automation_decisions(project_id=project.id, mode=AUTOMATION_MODE_AUTO_RUN_TO_PR)[0]
    pipeline_steps = repository.list_task_pipeline_steps(child["task_id"])

    assert summary["would_run_count"] == 1
    assert runnable[0]["execution_mode"] == AUTOMATION_MODE_AUTO_RUN_TO_PR
    assert child["workflow_id"].startswith("auto-pr-")
    assert child["branch_name"].startswith("auto/")
    assert decision.execution_status == AUTOMATION_EXECUTION_STARTED
    assert decision.task_id == child["task_id"]
    assert decision.workflow_id == child["workflow_id"]
    assert decision.branch_name == child["branch_name"]
    assert decision.artifacts_summary["auto_merge"] is False
    assert [step.workflow_id for step in pipeline_steps] == [
        "requirement_breakdown",
        "implementation_planning",
        "development_implementation",
        "diff_review_with_human_gate",
        "pr_delivery",
        "delivery_report",
    ]
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_QUEUED


async def test_assisted_mode_returns_no_runnable_work_by_default(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id)
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Low risk",
        description="Low risk proposal",
        source_type="manual-approved",
        source_id="approved-1",
        risk_level="LOW",
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=1)

    assert runnable == []
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_PENDING


async def test_low_risk_opt_in_claims_and_creates_task(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        max_concurrent_tasks=1,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    runnable_item = repository.create_backlog_item(
        project_id=project.id,
        title="Approved",
        description="Approved low-risk work",
        source_type="manual-approved",
        source_id="approved-1",
        risk_level="LOW",
        priority=10,
    )
    blocked_item = repository.create_backlog_item(
        project_id=project.id,
        title="High risk",
        description="Needs approval",
        source_type="manual-approved",
        source_id="high-1",
        risk_level="HIGH",
        priority=5,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=2)
    child = await activities.create_task_for_backlog_item(agent.id, run.id, runnable[0]["backlog_item_id"])

    assert runnable == [{"backlog_item_id": runnable_item.id, "title": "Approved"}]
    updated_runnable = repository.get_backlog_item(runnable_item.id)
    assert updated_runnable is not None
    assert updated_runnable.status == BACKLOG_STATUS_QUEUED
    assert updated_runnable.task_id == child["task_id"]
    assert child["workflow_id"] == f"task-{child['task_id']}"
    assert repository.get_backlog_item(blocked_item.id).status == BACKLOG_STATUS_PENDING


async def test_concurrency_capacity_counts_claimed_queued_and_running(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        max_concurrent_tasks=3,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    for status in ("CLAIMED", "QUEUED", "RUNNING"):
        item = repository.create_backlog_item(
            project_id=project.id,
            title=f"Active {status}",
            description="Already active",
            source_type="manual-approved",
            source_id=f"active-{status.lower()}",
        )
        repository.mark_backlog_item_status(item.id, status=status)
    runnable_item = repository.create_backlog_item(
        project_id=project.id,
        title="Runnable",
        description="Runnable low-risk work",
        source_type="manual-approved",
        source_id="runnable-1",
        risk_level="LOW",
        priority=10,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=3)

    assert runnable == []
    assert repository.get_backlog_item(runnable_item.id).status == BACKLOG_STATUS_PENDING


async def test_resource_aware_scheduler_allows_doc_test_capacity(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        max_concurrent_tasks=3,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    first = repository.create_backlog_item(
        project_id=project.id,
        title="Docs one",
        description="Update docs/one.md",
        source_type="manual-approved",
        source_id="docs-1",
        risk_level="LOW",
        priority=20,
    )
    second = repository.create_backlog_item(
        project_id=project.id,
        title="Tests two",
        description="Update tests/test_two.py",
        source_type="manual-approved",
        source_id="tests-2",
        risk_level="LOW",
        priority=10,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=3)

    assert [item["backlog_item_id"] for item in runnable] == [first.id, second.id]


async def test_resource_aware_scheduler_caps_code_items(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        max_concurrent_tasks=3,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    first = repository.create_backlog_item(
        project_id=project.id,
        title="Code one",
        description="Update app/service.py",
        source_type="manual-approved",
        source_id="code-1",
        risk_level="LOW",
        priority=20,
    )
    second = repository.create_backlog_item(
        project_id=project.id,
        title="Code two",
        description="Update src/other.py",
        source_type="manual-approved",
        source_id="code-2",
        risk_level="LOW",
        priority=10,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)
    # This test verifies the code bucket cap at 1 and must not depend on a
    # developer-local runtime_limits.yaml that may intentionally raise it.
    monkeypatch.setattr(activities, "resolve_runtime_limits", default_runtime_limits)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=3)

    assert runnable == [{"backlog_item_id": first.id, "title": "Code one"}]
    assert repository.get_backlog_item(second.id).status == BACKLOG_STATUS_PENDING


async def test_resource_aware_scheduler_skips_active_capability_lock(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        max_concurrent_tasks=2,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    blocker = repository.create_task("Blocker", "Hold dependencies", project_id=project.id)
    repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"capability:{project.id}:dependencies",
        holder_type="task_workflow",
        holder_id=blocker.id,
        task_id=blocker.id,
        mode=RESOURCE_LOCK_EXCLUSIVE,
    )
    dependency_item = repository.create_backlog_item(
        project_id=project.id,
        title="Dependency update",
        description="Update dependencies in pyproject.toml",
        source_type="manual-approved",
        source_id="deps-1",
        risk_level="LOW",
        priority=20,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=2)

    assert runnable == []
    assert repository.get_backlog_item(dependency_item.id).status == BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK


async def test_resource_aware_scheduler_blocks_path_lock_and_continues(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        max_concurrent_tasks=3,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    blocker = repository.create_task("Blocker", "Hold app db", project_id=project.id)
    repository.acquire_resource_lock(
        project_id=project.id,
        resource_key=f"path:{project.id}:app/db/**",
        holder_type="task_workflow",
        holder_id=blocker.id,
        task_id=blocker.id,
        mode=RESOURCE_LOCK_EXCLUSIVE,
    )
    blocked_item = repository.create_backlog_item(
        project_id=project.id,
        title="DB update",
        description="Update app/db/repository.py",
        source_type="manual-approved",
        source_id="db-1",
        risk_level="LOW",
        priority=20,
    )
    runnable_item = repository.create_backlog_item(
        project_id=project.id,
        title="API update",
        description="Update app/api/routes.py",
        source_type="manual-approved",
        source_id="api-1",
        risk_level="LOW",
        priority=10,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=3)

    assert runnable == [{"backlog_item_id": runnable_item.id, "title": "API update"}]
    blocked = repository.get_backlog_item(blocked_item.id)
    assert blocked.status == BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK
    assert blocked.error["blocking_resource_key"] == f"path:{project.id}:app/db/**"

    repository.release_resource_locks_for_holder(holder_type="task_workflow", holder_id=blocker.id)
    assert repository.requeue_unblocked_resource_lock_backlog_items(project.id) == 1
    assert repository.get_backlog_item(blocked_item.id).status == BACKLOG_STATUS_PENDING


async def test_budget_exhaustion_blocks_runnable_selection(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        daily_budget=0.01,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Runnable",
        description="Runnable low-risk work",
        source_type="manual-approved",
        source_id="runnable-budget-1",
        risk_level="LOW",
    )
    repository.record_budget_usage(
        project_id=project.id,
        usage_date=activities.current_timestamp()[:10],
        backend="anthropic",
        model="claude-opus-4-8",
        cost=0.01,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=1)

    assert runnable == []
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_PENDING
    assert repository.get_project_state(project.id, "last_budget_block").value["reason"] == "daily_budget_exhausted"


async def test_expire_due_project_agent_approvals_updates_state(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id)
    item = repository.create_backlog_item(
        project_id=project.id,
        title="High risk",
        description="Needs approval",
        source_type="manual-approved",
        source_id="expire-1",
        risk_level="HIGH",
    )
    approval = repository.create_approval_request(
        project_id=project.id,
        project_agent_id=agent.id,
        backlog_item_id=item.id,
        risk_level="HIGH",
        risk_reason="Needs approval",
        expires_at="2000-01-01T00:00:00+08:00",
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.expire_due_project_agent_approvals(agent.id, run.id)

    assert result == {"expired_count": 1}
    assert repository.get_approval_request(approval.id).status == "EXPIRED"
    assert repository.get_backlog_item(item.id).status == "NEEDS_HUMAN"
    assert repository.get_project_state(project.id, "last_approval_expiration").value["expired_count"] == 1


async def test_high_risk_opt_in_is_moved_to_waiting_for_approval(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="High risk",
        description="Needs approval",
        source_type="manual-approved",
        source_id="high-1",
        risk_level="HIGH",
        priority=10,
    )
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=1)

    assert runnable == []
    updated = repository.get_backlog_item(item.id)
    assert updated is not None
    assert updated.status == BACKLOG_STATUS_WAITING_FOR_APPROVAL
    approvals = repository.list_approval_requests(project_id=project.id, backlog_item_id=item.id)
    assert len(approvals) == 1
    assert approvals[0].status == "PENDING"
    assert approvals[0].risk_level == "HIGH"
    assert approvals[0].project_agent_id == agent.id
    assert approvals[0].project_agent_run_id == run.id


async def test_approved_high_risk_item_becomes_runnable(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(
        project_id=project.id,
        settings={"auto_run_low_risk": True, "auto_run_source_types": ["manual-approved"]},
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="High risk",
        description="Approved high risk",
        source_type="manual",
        source_id="high-approved-1",
        risk_level="HIGH",
        priority=10,
    )
    approval = repository.create_approval_request(
        project_id=project.id,
        project_agent_id=agent.id,
        backlog_item_id=item.id,
        risk_level="HIGH",
        risk_reason="Needs approval",
    )
    repository.approve_approval_request(approval.id, approved_by="operator")
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)

    runnable = await activities.select_runnable_project_backlog(agent.id, run.id, limit=1)

    assert runnable == [{"backlog_item_id": item.id, "title": "High risk"}]


async def test_complete_and_fail_project_agent_cycle_update_run_and_agent(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id, settings={"wakeup_seconds": 120})
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "current_timestamp", lambda: "2026-07-12T10:00:00+08:00")

    completed = await activities.complete_project_agent_cycle(
        agent.id,
        run.id,
        {"candidate_count": 0},
        {"proposals_created": 0},
        [],
    )
    updated_run = repository.get_project_agent_run(run.id)
    updated_agent = repository.get_project_agent(agent.id)

    assert completed["status"] == PROJECT_AGENT_RUN_SUCCEEDED
    assert completed["next_wakeup_at"] == "2026-07-12T10:02:00+08:00"
    assert updated_run is not None
    assert updated_run.status == PROJECT_AGENT_RUN_SUCCEEDED
    assert updated_agent is not None
    assert updated_agent.state == PROJECT_AGENT_STATE_IDLE
    assert updated_agent.next_wakeup_at is not None
    assert updated_agent.last_observed_at is not None

    repository.update_project_agent(agent.id, settings={"wakeup_seconds": 60})
    failed_run = repository.create_project_agent_run(
        project_agent_id=agent.id,
        trigger_type="timer",
        trigger_id="timer-1",
    )
    failed = await activities.fail_project_agent_cycle(agent.id, failed_run.id, "boom")

    assert failed["status"] == PROJECT_AGENT_RUN_FAILED
    assert failed["next_wakeup_at"] == "2026-07-12T10:01:00+08:00"
    assert repository.get_project_agent_run(failed_run.id).status == PROJECT_AGENT_RUN_FAILED


@pytest.mark.parametrize(
    ("setting", "expected"),
    [
        (1, "2026-07-12T10:01:00+08:00"),
        (999999, "2026-07-13T10:00:00+08:00"),
        ("abc", "2026-07-12T10:15:00+08:00"),
        (None, "2026-07-12T10:15:00+08:00"),
    ],
)
async def test_project_agent_cycle_wakeup_seconds_clamp(sqlite_path, monkeypatch, setting, expected):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    settings = {"wakeup_seconds": setting} if setting is not None else {}
    agent = repository.create_project_agent(project_id=project.id, settings=settings)
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "current_timestamp", lambda: "2026-07-12T10:00:00+08:00")

    completed = await activities.complete_project_agent_cycle(agent.id, run.id, {}, {}, [])

    assert completed["next_wakeup_at"] == expected

import json
import sqlite3
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from app.config import Settings, resolve_app_path
from app.db.connection import open_connection, retry_sqlite_busy
from app.db.repository import (
    APPROVAL_STATUS_APPROVED,
    AUTOMATION_DECISION_WOULD_RUN,
    AUTOMATION_EXECUTION_STARTED,
    AUTOMATION_EXECUTION_SUCCEEDED,
    AUTOMATION_MODE_AUTO_RUN_TO_PR,
    AUTOMATION_MODE_SHADOW_AUTO_RUN,
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    BACKLOG_STATUS_CANCELLED,
    BACKLOG_STATUS_CLAIMED,
    BACKLOG_STATUS_FAILED,
    BACKLOG_STATUS_PENDING,
    BACKLOG_STATUS_SUCCEEDED,
    NODE_RUN_SUCCEEDED,
    PROJECT_AGENT_MODE_ASSISTED,
    PROJECT_AGENT_RUN_FAILED,
    PROJECT_AGENT_RUN_RUNNING,
    PROJECT_AGENT_RUN_SUCCEEDED,
    PROJECT_AGENT_STATE_IDLE,
    RESOURCE_LOCK_ACTIVE,
    RESOURCE_LOCK_RELEASED,
    RUNTIME_COMPONENT_FAILED,
    RUNTIME_COMPONENT_OK,
    RUNTIME_COMPONENT_STALE,
    RUNTIME_COMPONENT_UNAVAILABLE,
    SCHEDULER_FIRING_RUNNING,
    SIDE_EFFECT_COMPLETED,
    SIDE_EFFECT_RUNNING,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_CREATED,
    TASK_STATUS_FAILED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    WORK_ITEM_PLAN_GENERATION_ATTEMPT_FAILED,
    WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING,
    WORK_ITEM_PLAN_GENERATION_ATTEMPT_SUCCEEDED,
    WORK_ITEM_PLAN_STATUS_APPROVED,
    WORK_ITEM_PLAN_STATUS_DEGRADED,
    WORK_ITEM_PLAN_STATUS_PROPOSED,
    WORK_ITEM_PLAN_STATUS_REJECTED,
    WORK_ITEM_PLAN_STATUS_SUPERSEDED,
    WORK_ITEM_STATUS_APPROVED,
    WORK_ITEM_STATUS_AWAITING_APPROVAL,
    WORK_ITEM_STATUS_COMPLETED,
    WORK_ITEM_STATUS_DRAFT,
    WORK_ITEM_STATUS_MATERIALIZING,
    WORK_ITEM_STATUS_PARTIALLY_FAILED,
    WORK_ITEM_STATUS_PLAN_DEGRADED,
    WORK_ITEM_STATUS_RUNNING,
    WORK_ITEM_STATUS_WAITING,
    WORKFLOW_RUN_CANCELLED,
    WORKFLOW_RUN_RUNNING,
    WORKFLOW_RUN_SUCCEEDED,
    ResourceLockConflictError,
    TaskDeleteConflictError,
    TaskNotFoundError,
    TaskRepository,
    WorkflowDefinitionConflictError,
    WorkflowDefinitionDeleteForbiddenError,
    WorkItemDeleteConflictError,
    WorkItemNotFoundError,
    WorkItemPlanConflictError,
    current_timestamp,
    derive_work_item_plan_generation_status,
)
from app.db.schema import DEFAULT_PROJECT_ID, init_db
from app.workflows.loader import DEFAULT_WORKFLOW_PATH
from requirement_planning.agents import (
    AgentLifecycleEvent,
    AgentRunAttemptEvidence,
    AgentRunTrace,
    MockAgentRuntime,
    PlanningAgentDeadlineExceededError,
    PlanningExecutionBudget,
)
from requirement_planning.core import (
    AgentPlanMetadata,
    ComplexityAssessment,
    DeliveryPhaseDraft,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    ProcessPhaseDraft,
    SemanticQualityIssue,
    SemanticQualityResult,
    normalize_plan,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def test_current_timestamp_uses_shanghai_timezone_with_second_precision():
    timestamp = current_timestamp()
    parsed = datetime.fromisoformat(timestamp)

    assert timestamp.endswith("+08:00")
    assert parsed.microsecond == 0


def test_settings_normalizes_relative_sqlite_path():
    settings = Settings(sqlite_path="relative-task-manager.db")

    assert Path(settings.sqlite_path).is_absolute()
    assert settings.sqlite_path == resolve_app_path("relative-task-manager.db")


def test_repository_normalizes_sqlite_path():
    repository = TaskRepository("relative-task-manager.db")

    assert Path(repository.sqlite_path).is_absolute()
    assert repository.sqlite_path == resolve_app_path("relative-task-manager.db")


def test_repository_creates_and_reads_project(sqlite_path):
    repository = TaskRepository(sqlite_path)

    project = repository.create_project(
        "Task Manager",
        "D:/work/prj_task_manager",
        "Development project",
        "master",
    )

    assert project.name == "Task Manager"
    assert project.repo_path == "D:/work/prj_task_manager"
    assert project.description == "Development project"
    assert project.default_branch == "master"
    assert repository.get_project(project.id) == project
    assert project in repository.list_projects()


def test_repository_creates_project_tasks_and_filters_by_project(sqlite_path):
    repository = TaskRepository(sqlite_path)
    first_project = repository.create_project("First", "/repo/first")
    second_project = repository.create_project("Second", "/repo/second")

    first_task = repository.create_task("First task", "Run first", project_id=first_project.id)
    second_task = repository.create_task("Second task", "Run second", project_id=second_project.id)

    assert first_task.project_id == first_project.id
    assert second_task.project_id == second_project.id
    first_project_tasks = repository.list_tasks(project_id=first_project.id)
    second_project_tasks = repository.list_tasks(project_id=second_project.id)
    assert [task.id for task in first_project_tasks] == [first_task.id]
    assert [task.id for task in second_project_tasks] == [second_task.id]


def test_repository_lists_task_events_after_cursor(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Events", "/repo/events")
    task = repository.create_task("Task events", "Stream events", project_id=project.id)
    other = repository.create_task("Other", "Other events", project_id=project.id)

    created_events = repository.list_task_events_after(task.id, 0)
    first = repository.append_event(task.id, "TASK_RUNNING", "Running")
    second = repository.append_event(task.id, "GRAPH_STEP_STARTED", "Started", {"node_id": "plan"})
    repository.append_event(other.id, "TASK_RUNNING", "Other running")
    third = repository.append_event(task.id, "TASK_SUCCEEDED", "Succeeded")

    assert [event.type for event in repository.list_task_events_after(task.id, 0)] == [
        *[event.type for event in created_events],
        "TASK_RUNNING",
        "GRAPH_STEP_STARTED",
        "TASK_SUCCEEDED",
    ]
    assert repository.list_task_events_after(task.id, first.id)[0].id == second.id
    assert [event.id for event in repository.list_task_events_after(task.id, first.id, limit=1)] == [second.id]
    assert [event.id for event in repository.list_task_events_after(task.id, second.id)] == [third.id]


def test_repository_filters_project_tasks_by_work_item(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    first_work_item = repository.create_work_item(project_id=project.id, title="First WorkItem")
    second_work_item = repository.create_work_item(project_id=project.id, title="Second WorkItem")

    first_detail = repository.generate_rule_only_work_item_plan(first_work_item.id)
    second_detail = repository.generate_rule_only_work_item_plan(second_work_item.id)
    repository.approve_work_item_plan(first_work_item.id, first_detail.plan.id, approver="tester")
    repository.approve_work_item_plan(second_work_item.id, second_detail.plan.id, approver="tester")
    first_result = repository.materialize_work_item_plan(
        first_work_item.id,
        first_detail.plan.id,
        mode="single_pipeline_task",
    )
    second_result = repository.materialize_work_item_plan(
        second_work_item.id,
        second_detail.plan.id,
        mode="single_pipeline_task",
    )
    repository.update_task_status(first_result.task_id, TASK_STATUS_RUNNING)

    first_tasks = repository.list_tasks(project_id=project.id, work_item_id=first_work_item.id)
    second_tasks = repository.list_tasks(project_id=project.id, work_item_id=second_work_item.id)
    running_first_tasks = repository.list_tasks(
        project_id=project.id,
        status=TASK_STATUS_RUNNING,
        work_item_id=first_work_item.id,
    )
    created_first_tasks = repository.list_tasks(
        project_id=project.id,
        status=TASK_STATUS_CREATED,
        work_item_id=first_work_item.id,
    )

    assert [task.id for task in first_tasks] == [first_result.task_id]
    assert [task.id for task in second_tasks] == [second_result.task_id]
    assert [task.id for task in running_first_tasks] == [first_result.task_id]
    assert created_first_tasks == []


def _complexity(size: str) -> ComplexityAssessment:
    score_by_size = {"XS": 0, "S": 3, "M": 6, "L": 10, "XL": 15}
    return ComplexityAssessment(
        size=size,
        score=score_by_size[size],
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
        requires_agent=size in ("M", "L", "XL"),
        requires_human_review=size in ("L", "XL"),
    )


def test_repository_persists_work_item_and_rule_only_plan_without_execution_side_effects(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Planning", "/repo/planning")

    work_item = repository.create_work_item(
        project_id=project.id,
        title="Implement planning persistence API",
        description="Save work items, plans, and plan steps with approval flow.",
        requester="tester",
        metadata={"priority": "high"},
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)

    refreshed = repository.get_work_item(work_item.id)
    assert refreshed is not None
    assert refreshed.status == WORK_ITEM_STATUS_AWAITING_APPROVAL
    assert refreshed.current_plan_id == detail.plan.id
    assert refreshed.metadata == {"priority": "high"}
    assert detail.plan.status == WORK_ITEM_PLAN_STATUS_PROPOSED
    assert detail.plan.version == 1
    assert detail.plan.validation_status == "ok"
    assert detail.steps
    assert detail.steps[0].title in {"分析需求", "完成需求"}
    first_hints = detail.steps[0].metadata["automationImpactHints"]
    assert first_hints["schemaVersion"] == 1
    assert "app/api/**" in {hint["path"] for hint in first_hints["affectedPaths"]}
    assert all(step.plan_id == detail.plan.id for step in detail.steps)
    approvals = repository.list_planning_approval_records(work_item.id, detail.plan.id)
    assert any(record.gate_stage == "before_materialization" for record in approvals)

    with open_connection(sqlite_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM task_pipeline_steps").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM workflow_runs").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM resource_locks").fetchone()[0] == 0


def _concrete_work_item_plan(complexity: ComplexityAssessment | None = None) -> PlanDraft:
    resolved_complexity = complexity or _complexity("M")
    if resolved_complexity.size in ("L", "XL"):
        delivery_phases = [DeliveryPhaseDraft(id="delivery-1", name="Game MVP", order=1, goal="Deliver the game MVP")]
        process_phases = [
            ProcessPhaseDraft(id="implementation", name="Implementation", order=1, goal="Build gameplay", delivery_phase_id="delivery-1")
        ]
        if resolved_complexity.size == "XL":
            delivery_phases.append(
                DeliveryPhaseDraft(id="delivery-2", name="Gameplay completion", order=2, goal="Complete gameplay")
            )
            process_phases.append(
                ProcessPhaseDraft(
                    id="gameplay",
                    name="Gameplay",
                    order=1,
                    goal="Complete movement and collisions",
                    delivery_phase_id="delivery-2",
                )
            )
        strategy = "multi_delivery_phase" if resolved_complexity.size == "XL" else "delivery_then_process_phase"
        delivery_phase_id = "delivery-1"
        process_phase_id = "implementation"
    else:
        delivery_phases = []
        process_phases = []
        strategy = "process_phase" if resolved_complexity.size == "M" else "direct_task" if resolved_complexity.size == "XS" else "steps_only"
        delivery_phase_id = None
        process_phase_id = None
    return PlanDraft(
        requirement_summary="Build a concrete WorkItem plan",
        complexity=resolved_complexity,
        decomposition=PlanDecomposition(
            strategy=strategy,
            delivery_phases=delivery_phases,
            process_phases=process_phases,
            steps=[
                PlanStepDraft(
                    id="scene",
                    title="Build 3D snake scene",
                    description="Create the 3D board, camera, lights, and render loop.",
                    order=1,
                    expected_output="3D scene renders with a visible snake.",
                    acceptance_criteria=["Scene renders", "Snake mesh appears"],
                    delivery_phase_id=delivery_phase_id,
                    process_phase_id=process_phase_id,
                    verification_strategy=["Run UI smoke test"],
                    metadata={"ownedPaths": ["frontend/src/games/snake3d/scene.ts"]},
                ),
                PlanStepDraft(
                    id="movement",
                    title="Implement snake movement and collisions",
                    description="Add controls, timed movement, food pickup, and collision handling.",
                    order=2,
                    expected_output="Snake movement, food, scoring, and game-over rules work.",
                    acceptance_criteria=["Controls move snake", "Collision ends game"],
                    dependencies=["scene"],
                    delivery_phase_id=delivery_phase_id,
                    process_phase_id=process_phase_id,
                    verification_strategy=["Run gameplay tests"],
                    metadata={"ownedPaths": ["frontend/src/games/snake3d/game-state.ts"]},
                ),
            ],
        ),
    )


def test_repository_generate_work_item_plan_persists_claude_plan_metadata(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Add scheduler workflow API planning",
        description="workflow scheduler api persistence",
    )
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert detail.plan.complexity_size == "L"
    assert detail.plan.created_by == "claude_cli"
    assert [step.title for step in detail.steps] == [
        "Build 3D snake scene",
        "Implement snake movement and collisions",
    ]
    assert detail.steps[0].description == "Create the 3D board, camera, lights, and render loop."
    assert detail.steps[0].expected_output == "3D scene renders with a visible snake."
    metadata = detail.plan.raw_plan["agent"]["metadata"]
    assert metadata["complexity_source"] == "claude_cli"
    assert metadata["plan_source"] == "claude_cli"
    assert metadata["agent_complexity_size"] == "L"
    assert metadata["final_complexity_size"] == "L"
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_SUCCEEDED
    assert attempt.plan_id == detail.plan.id
    assert attempt.job_id is None
    assert attempt.error is None


def test_repository_persists_degraded_fallback_without_approvals(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Degraded fallback",
    )
    preparation = repository._prepare_work_item_plan_generation(
        work_item.id,
        created_by="test",
        generation_job_id="job-degraded",
        emit_progress=lambda *_args, **_kwargs: None,
    )
    final_plan = normalize_plan(_concrete_work_item_plan(_complexity("S")))
    final_plan = replace(
        final_plan,
        agent=AgentPlanMetadata(
            provider="rule_only",
            metadata={
                "fallback_used": "rule_only",
                "plan_source": "rule_only",
                "fallback_reason_code": "agent_timeout",
                "original_agent_status": "failed",
            },
        ),
    )
    quality = SemanticQualityResult(
        status="failed",
        issues=[SemanticQualityIssue(code="generic_single_step", message="Too generic")],
    )

    detail, _version = repository._persist_generated_work_item_plan(
        preparation,
        final_plan=final_plan,
        traces=[],
        created_by="test",
        outcome="degraded_fallback",
        semantic_quality=quality,
    )

    assert detail.plan.status == WORK_ITEM_PLAN_STATUS_DEGRADED
    assert detail.work_item.status == WORK_ITEM_STATUS_PLAN_DEGRADED
    assert detail.plan.semantic_quality_status == "failed"
    assert detail.plan.semantic_quality_errors[0]["code"] == "generic_single_step"
    assert repository.list_planning_approval_records(work_item.id, detail.plan.id) == []
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_SUCCEEDED
    assert attempt.outcome == "degraded_fallback"
    assert detail.plan.raw_plan["agent"]["metadata"]["fallback_persisted"] is True
    with pytest.raises(WorkItemPlanConflictError, match="regenerated before approval"):
        repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")


def test_repository_persists_degraded_fallback_after_shared_deadline(sqlite_path):
    class DeadlinePlanRuntime(MockAgentRuntime):
        def propose_plan(self, input):
            self.calls.append("plan_generator")
            input.budget.deadline_monotonic = input.budget.started_monotonic
            raise PlanningAgentDeadlineExceededError(
                "planning job exceeded its total execution deadline"
            )

    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning deadline", "/repo/planning-deadline")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Degraded deadline fallback",
        description="Generate a fallback plan after the shared budget expires.",
    )
    runtime = DeadlinePlanRuntime(complexity=_complexity("L"))
    budget = PlanningExecutionBudget(10)

    detail = repository.generate_work_item_plan(
        work_item.id,
        runtime=runtime,
        budget=budget,
        generation_job_id="job-deadline-fallback",
    )

    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert detail.plan.status == WORK_ITEM_PLAN_STATUS_DEGRADED
    assert detail.work_item.status == WORK_ITEM_STATUS_PLAN_DEGRADED
    assert budget.cancellation_reason is None
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_SUCCEEDED
    assert attempt.outcome == "degraded_fallback"
    assert attempt.plan_id == detail.plan.id
    metadata = detail.plan.raw_plan["agent"]["metadata"]
    assert metadata["fallback_used"] == "rule_only"
    assert metadata["fallback_stage"] == "plan_generator"
    assert metadata["fallback_reason_code"] == "agent_timeout"
    assert metadata["agent_generation_status"] == "timed_out"
    assert metadata["generation_outcome"] == "degraded_fallback"
    assert metadata["fallback_persisted"] is True
    with pytest.raises(WorkItemPlanConflictError, match="regenerated before approval"):
        repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")


def test_work_item_plan_generation_status_exposes_degraded_fallback_diagnostics(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning status", "/repo/planning-status")
    work_item = repository.create_work_item(project_id=project.id, title="Degraded fallback")
    preparation = repository._prepare_work_item_plan_generation(
        work_item.id,
        created_by="test",
        generation_job_id="job-degraded-status",
        emit_progress=lambda *_args, **_kwargs: None,
    )
    final_plan = normalize_plan(_concrete_work_item_plan(_complexity("S")))
    final_plan = replace(
        final_plan,
        agent=AgentPlanMetadata(
            provider="rule_only",
            metadata={
                "fallback_used": "rule_only",
                "fallback_stage": "complexity_judge",
                "fallback_reason_code": "agent_timeout",
                "fallback_reason_summary": "Claude CLI timed out",
                "plan_source": "rule_only",
                "original_agent_status": "failed",
            },
        ),
    )
    quality = SemanticQualityResult(
        status="failed",
        issues=[SemanticQualityIssue(code="generic_single_step", message="Too generic")],
    )
    trace = AgentRunTrace(
        run_id="trace-timeout",
        agent_provider="ClaudeCliAgentRuntime",
        agent_role="complexity_judge",
        prompt_template_version="v1",
        input_hash="input",
        context_hash=None,
        output_hash=None,
        command="claude",
        working_directory="/repo",
        permission_mode=None,
        started_at="2026-08-06T00:00:00+00:00",
        finished_at="2026-08-06T00:00:45+00:00",
        duration_ms=45123,
        exit_code=None,
        parse_status="failed",
        schema_validation_status="failed",
        error_summary="Claude CLI timed out",
        attempt_evidence=AgentRunAttemptEvidence(
            schema_version=1,
            attempt_id="attempt-1",
            role_attempt_number=1,
            candidate_attempt_number=1,
            physical_attempt_number=1,
            requested_executable="claude",
            resolved_executable="claude.cmd",
            argv=("claude", "-p"),
            pid=123,
            process_group_id=None,
            job_id=None,
            configured_timeout_seconds=45,
            attempt_deadline_at=None,
            whole_job_remaining_budget_seconds=200,
            process_start_requested_at="2026-08-06T00:00:00+00:00",
            process_started_at="2026-08-06T00:00:00+00:00",
            first_stdout_at=None,
            first_stderr_at=None,
            timeout_fired_at="2026-08-06T00:00:45+00:00",
            terminate_started_at="2026-08-06T00:00:45+00:00",
            terminate_finished_at="2026-08-06T00:00:45+00:00",
            force_kill_started_at=None,
            force_kill_finished_at=None,
            pipe_drain_started_at="2026-08-06T00:00:45+00:00",
            pipe_drain_finished_at="2026-08-06T00:00:45+00:00",
            finished_at="2026-08-06T00:00:45+00:00",
            duration_ms=45123,
            exit_code=None,
            outcome="timed_out",
            timeout_phase="execution",
            termination_status="graceful_terminated",
            stdout_bytes=0,
            stderr_bytes=0,
            stdout_summary=None,
            stderr_summary=None,
            lifecycle_events=(),
            observation_limitations=(),
        ),
    )
    detail, _version = repository._persist_generated_work_item_plan(
        preparation,
        final_plan=final_plan,
        traces=[trace],
        created_by="test",
        outcome="degraded_fallback",
        semantic_quality=quality,
    )

    traces = repository.list_planning_agent_run_traces(
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
    )
    status = derive_work_item_plan_generation_status(detail.plan, traces)

    assert status.source == "rule_only"
    assert status.outcome == "degraded_fallback"
    assert status.degraded is True
    assert status.agent_status == "timed_out"
    assert status.failure_stage == "complexity_judge"
    assert status.failure_code == "agent_timeout"
    assert status.configured_timeout_seconds == 45
    assert status.actual_duration_ms == 45123
    assert status.termination_status == "graceful_terminated"
    assert status.plan_generator_invoked is False
    assert status.semantic_quality_status == "failed"
    assert status.execution_plan_status == detail.plan.execution_plan_status
    assert status.regenerate.allowed is True
    assert status.approve.allowed is False
    assert status.materialize.allowed is False
    assert status.traces[0].role == "complexity_judge"
    assert not hasattr(status.traces[0], "command")


def test_work_item_plan_generation_status_matches_materialization_gate_policy(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Plan gates", "/repo/plan-gates")
    work_item = repository.create_work_item(project_id=project.id, title="Gated plan")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    detail = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="reviewer")
    approval_records = repository.list_planning_approval_records(work_item.id, detail.plan.id)

    gated = derive_work_item_plan_generation_status(
        detail.plan,
        approval_records=approval_records,
        human_gate_mode="always_require",
    )

    assert gated.materialize.allowed is False
    assert "before_materialization" in (gated.materialize.reason or "")

    for record in approval_records:
        if record.gate_stage == "before_materialization":
            repository.decide_planning_approval_record(
                work_item.id,
                detail.plan.id,
                record.id,
                approval_status=APPROVAL_STATUS_APPROVED,
                approver="reviewer",
            )
    approval_records = repository.list_planning_approval_records(work_item.id, detail.plan.id)
    approved = derive_work_item_plan_generation_status(
        detail.plan,
        approval_records=approval_records,
        human_gate_mode="always_require",
    )
    assert approved.materialize.allowed is True

    materialized = repository.materialize_work_item_plan(
        work_item.id,
        detail.plan.id,
        mode="multi_task",
    )
    materialized_plan = repository.get_work_item_plan(detail.plan.id)
    assert materialized.created is True
    assert materialized_plan is not None
    status = derive_work_item_plan_generation_status(
        materialized_plan,
        approval_records=approval_records,
        human_gate_mode="always_require",
    )
    assert status.materialize.allowed is True
    assert status.materialize.reason is None


def test_work_item_plan_generation_status_preserves_healthy_rule_only_and_unknowns(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Rule status", "/repo/rule-status")
    work_item = repository.create_work_item(project_id=project.id, title="Small rule plan")
    detail = repository.generate_work_item_plan(work_item.id, runtime=None)
    healthy_plan = replace(
        detail.plan,
        status=WORK_ITEM_PLAN_STATUS_PROPOSED,
        semantic_quality_status="passed",
        raw_plan={
            **detail.plan.raw_plan,
            "agent": {
                "provider": "rule_only",
                "metadata": {
                    "plan_source": "rule_only",
                    "generation_outcome": "succeeded_rule_only",
                    "agent_generation_status": "not_applicable",
                },
            },
        },
    )
    healthy = derive_work_item_plan_generation_status(healthy_plan)

    assert healthy.source == "rule_only"
    assert healthy.degraded is False
    assert healthy.agent_status == "not_applicable"
    assert healthy.semantic_quality_status == "passed"
    assert healthy.execution_plan_status == "not_eligible"
    assert healthy.execution_plan_compiled is False

    legacy = replace(
        healthy_plan,
        semantic_quality_status=None,
        execution_plan_status=None,
        raw_plan={**detail.plan.raw_plan, "executionPlan": None},
    )
    unknown = derive_work_item_plan_generation_status(legacy)
    assert unknown.semantic_quality_status == "unknown"
    assert unknown.execution_plan_status == "unknown"
    assert unknown.execution_plan_compiled is None


def test_repository_generate_work_item_plan_default_runtime_uses_runtime_limits(
    sqlite_path,
    tmp_path,
    monkeypatch,
):
    import app.db.repository as repository_module

    runtime_limits_path = tmp_path / "runtime_limits.yaml"
    runtime_limits_path.write_text(
        "version: 1\nagent_backend_timeout_seconds: 777\n",
        encoding="utf-8",
    )
    settings = Settings(sqlite_path=sqlite_path, runtime_limits_path=str(runtime_limits_path))
    repository = TaskRepository(
        sqlite_path,
        settings=settings,
        planning_human_gate_mode="policy_based",
    )
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Default runtime plan")
    captured_configs = []

    class FakeClaudeCliAgentRuntime:
        def __init__(self, config):
            captured_configs.append(config)
            self._delegate = MockAgentRuntime(
                complexity=_complexity("S"),
                plan=_concrete_work_item_plan(_complexity("S")),
            )

        def assess_complexity(self, input):
            return self._delegate.assess_complexity(input)

        def propose_plan(self, input):
            return self._delegate.propose_plan(input)

        def review_plan(self, input):
            return self._delegate.review_plan(input)

        def analyze_requirement(self, input):
            return self._delegate.analyze_requirement(input)

        def drain_traces(self):
            return []

    monkeypatch.setattr(repository_module, "ClaudeCliAgentRuntime", FakeClaudeCliAgentRuntime)

    detail = repository.generate_work_item_plan(work_item.id)

    assert detail.plan.id
    assert len(captured_configs) == 1
    config = captured_configs[0]
    assert config.timeout_seconds == 240
    assert config.complexity_timeout_seconds == 45
    assert config.plan_generator_timeout_seconds == 150
    assert config.invalid_output_repair_timeout_seconds == 45
    assert config.max_invalid_output_repairs == 1
    assert "--permission-mode" not in config.command
    assert "plan" not in config.command


def test_repository_generate_work_item_plan_records_generation_job_attempt(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Async job plan")
    runtime = MockAgentRuntime(complexity=_complexity("S"), plan=_concrete_work_item_plan(_complexity("S")))

    detail = repository.generate_work_item_plan(
        work_item.id,
        runtime=runtime,
        generation_job_id="job-test-123",
    )

    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_SUCCEEDED
    assert attempt.job_id == "job-test-123"
    assert attempt.plan_id == detail.plan.id


def test_repository_generate_work_item_plan_records_failure_and_restores_status(sqlite_path, monkeypatch):
    import app.db.repository as repository_module

    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Broken generated plan")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))

    def fail_validation(final_plan):
        raise ValueError("deterministic validation failure")

    monkeypatch.setattr(repository_module, "validate_plan", fail_validation)

    with pytest.raises(ValueError, match="deterministic validation failure"):
        repository.generate_work_item_plan(work_item.id, runtime=runtime, generation_job_id="job-failed-123")

    refreshed = repository.get_work_item(work_item.id)
    assert refreshed is not None
    assert refreshed.status == WORK_ITEM_STATUS_DRAFT
    assert refreshed.current_plan_id is None
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_FAILED
    assert attempt.job_id == "job-failed-123"
    assert attempt.plan_id is None
    assert attempt.error is not None
    assert attempt.error["message"] == "deterministic validation failure"
    assert attempt.error["exception_type"] == "ValueError"
    assert attempt.error["stage"] == "validation"
    assert attempt.outcome == "failed"


def test_repository_abort_plan_generation_is_idempotent_and_blocks_late_persistence(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Abort generated plan")
    preparation = repository._prepare_work_item_plan_generation(
        work_item.id,
        created_by="test",
        generation_job_id="job-abort-123",
        emit_progress=lambda *_args, **_kwargs: None,
    )

    assert repository.abort_work_item_plan_generation(
        "job-abort-123",
        code="total_deadline_exceeded",
        stage="persistence",
        reason="deadline",
    )
    assert not repository.abort_work_item_plan_generation(
        "job-abort-123",
        code="total_deadline_exceeded",
        stage="persistence",
        reason="deadline",
    )
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_FAILED
    assert attempt.outcome == "timed_out"
    assert attempt.error["code"] == "total_deadline_exceeded"
    refreshed = repository.get_work_item(work_item.id)
    assert refreshed is not None
    assert refreshed.status == WORK_ITEM_STATUS_DRAFT

    with pytest.raises(WorkItemPlanConflictError, match="state changed|already finalized"):
        repository._persist_generated_work_item_plan(
            preparation,
            final_plan=normalize_plan(_concrete_work_item_plan(_complexity("S"))),
            traces=[],
            created_by="test",
        )
    with open_connection(sqlite_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM work_item_plans WHERE work_item_id = ?",
            (work_item.id,),
        ).fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM work_item_plan_steps").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM planning_agent_run_traces").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM planning_approval_records").fetchone()[0] == 0


def test_repository_rejects_new_generation_while_attempt_is_running(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Fence generated plan")
    repository._prepare_work_item_plan_generation(
        work_item.id,
        created_by="test",
        generation_job_id="job-first",
        emit_progress=lambda *_args, **_kwargs: None,
    )
    repository.update_work_item_status(work_item.id, WORK_ITEM_STATUS_DRAFT)

    with pytest.raises(WorkItemPlanConflictError, match="already in progress"):
        repository._prepare_work_item_plan_generation(
            work_item.id,
            created_by="test",
            generation_job_id="job-second",
            emit_progress=lambda *_args, **_kwargs: None,
        )


def test_repository_recovers_stale_plan_generation_attempt_once(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Recover generated plan")
    repository._prepare_work_item_plan_generation(
        work_item.id,
        created_by="test",
        generation_job_id="job-recover-123",
        emit_progress=lambda *_args, **_kwargs: None,
    )
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING

    assert repository.recover_stale_work_item_plan_generation_attempts() == {
        "recovered": 1,
        "restored": 1,
        "skipped_restore": 0,
    }
    assert repository.recover_stale_work_item_plan_generation_attempts() == {
        "recovered": 0,
        "restored": 0,
        "skipped_restore": 0,
    }
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item.id)
    assert attempt is not None
    assert attempt.status == WORK_ITEM_PLAN_GENERATION_ATTEMPT_FAILED
    assert attempt.outcome == "failed"
    assert attempt.error["code"] == "startup_recovery"
    refreshed = repository.get_work_item(work_item.id)
    assert refreshed is not None
    assert refreshed.status == WORK_ITEM_STATUS_DRAFT


def test_retry_sqlite_busy_retries_then_succeeds():
    calls = 0

    def operation():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise sqlite3.OperationalError("database is locked")
        return "ok"

    assert retry_sqlite_busy(operation, attempts=4, base_delay_seconds=0) == "ok"
    assert calls == 3


def test_retry_sqlite_busy_is_bounded():
    calls = 0

    def operation():
        nonlocal calls
        calls += 1
        raise sqlite3.OperationalError("database is busy")

    with pytest.raises(sqlite3.OperationalError, match="database is busy"):
        retry_sqlite_busy(operation, attempts=3, base_delay_seconds=0)
    assert calls == 3


def test_repository_generate_work_item_plan_falls_back_to_rule_complexity(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Add scheduler workflow API planning",
        description="workflow scheduler api persistence",
    )
    runtime = MockAgentRuntime(fail_on={"complexity_judge"})

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    rule_detail = repository.generate_rule_only_work_item_plan(work_item.id)

    assert runtime.calls == ["complexity_judge"]
    assert detail.plan.complexity_size == rule_detail.plan.complexity_size
    metadata = detail.plan.raw_plan["agent"]["metadata"]
    assert metadata["complexity_source"] == "rule_only"
    assert metadata["plan_source"] == "rule_only"
    assert metadata["fallback_used"] == "rule_only"
    assert metadata["fallback_stage"] == "complexity_judge"
    assert metadata["fallback_reason_code"] == "agent_execution_failed"


def test_repository_generate_work_item_plan_persists_agent_run_traces(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Trace planning")
    runtime = MockAgentRuntime(complexity=_complexity("S"))
    runtime.drain_traces = lambda: [
        AgentRunTrace(
            run_id="trace-run-complexity",
            agent_provider="mock",
            agent_role="complexity_judge",
            prompt_template_version="test",
            input_hash="input-hash",
            context_hash="context-hash",
            output_hash="output-hash",
            command="mock",
            working_directory=None,
            permission_mode="plan",
            started_at="2026-07-18T10:00:00+08:00",
            finished_at="2026-07-18T10:00:01+08:00",
            duration_ms=1000,
            exit_code=0,
            parse_status="success",
            schema_validation_status="success",
        ),
        AgentRunTrace(
            run_id="trace-run-plan",
            agent_provider="mock",
            agent_role="plan_generator",
            prompt_template_version="test",
            input_hash="input-hash-plan",
            context_hash="context-hash",
            output_hash="output-hash-plan",
            command="mock",
            working_directory=None,
            permission_mode="plan",
            started_at="2026-07-18T10:00:01+08:00",
            finished_at="2026-07-18T10:00:02+08:00",
            duration_ms=1000,
            exit_code=0,
            parse_status="success",
            schema_validation_status="success",
        ),
    ]

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    traces = repository.list_planning_agent_run_traces(work_item_id=work_item.id, plan_id=detail.plan.id)
    assert len(traces) == 2
    roles = {trace.agent_role for trace in traces}
    assert roles == {"complexity_judge", "plan_generator"}
    for trace in traces:
        assert trace.work_item_id == work_item.id
        assert trace.plan_id == detail.plan.id
        assert trace.rule_score is not None
        assert trace.agent_score is not None
        assert trace.final_score is not None


def test_repository_planning_trace_round_trips_cli_attempt_evidence(sqlite_path):
    repository = TaskRepository(sqlite_path)
    event = AgentLifecycleEvent(
        sequence=1,
        name="cli_started",
        observed_at="2026-08-02T10:00:00+00:00",
        elapsed_ms=0,
        details={"argv": ["C:/Program Files/Claude/claude.cmd", "two words"]},
    )
    evidence = AgentRunAttemptEvidence(
        schema_version=1,
        attempt_id="attempt-1",
        role_attempt_number=1,
        candidate_attempt_number=1,
        physical_attempt_number=1,
        requested_executable="claude.cmd",
        resolved_executable="C:/Program Files/Claude/claude.cmd",
        argv=("C:/Program Files/Claude/claude.cmd", "two words", 'quote="yes"'),
        pid=None,
        process_group_id=None,
        job_id=None,
        configured_timeout_seconds=20.0,
        attempt_deadline_at="2026-08-02T10:00:20+00:00",
        whole_job_remaining_budget_seconds=None,
        process_start_requested_at="2026-08-02T10:00:00+00:00",
        process_started_at=None,
        first_stdout_at=None,
        first_stderr_at=None,
        timeout_fired_at=None,
        terminate_started_at=None,
        terminate_finished_at=None,
        force_kill_started_at=None,
        force_kill_finished_at=None,
        pipe_drain_started_at=None,
        pipe_drain_finished_at="2026-08-02T10:00:01+00:00",
        finished_at="2026-08-02T10:00:01+00:00",
        duration_ms=1000,
        exit_code=0,
        outcome="success",
        timeout_phase=None,
        termination_status="not_required",
        stdout_bytes=12,
        stderr_bytes=0,
        stdout_summary='{"ok": true}',
        stderr_summary=None,
        lifecycle_events=(event,),
        observation_limitations=("pid_not_exposed_by_subprocess_run",),
    )
    trace = AgentRunTrace(
        run_id="run-attempt-1",
        agent_provider="claude_cli",
        agent_role="complexity_judge",
        prompt_template_version="test",
        input_hash="input",
        context_hash="context",
        output_hash="output",
        command='"C:/Program Files/Claude/claude.cmd" "two words"',
        working_directory=None,
        permission_mode=None,
        started_at=evidence.process_start_requested_at,
        finished_at=evidence.finished_at,
        duration_ms=evidence.duration_ms,
        exit_code=0,
        parse_status="success",
        schema_validation_status="success",
        attempt_evidence=evidence,
    )

    record = repository.insert_planning_agent_run_trace(trace)
    listed = repository.list_planning_agent_run_traces()

    assert record.cli_attempt == listed[0].cli_attempt
    assert record.cli_attempt["attempt_id"] == "attempt-1"
    assert record.cli_attempt["argv"] == [
        "C:/Program Files/Claude/claude.cmd",
        "two words",
        'quote="yes"',
    ]
    assert record.cli_attempt["lifecycle_events"][0]["name"] == "cli_started"


def test_init_db_adds_cli_attempt_column_to_legacy_trace_table(tmp_path):
    sqlite_path = tmp_path / "legacy-traces.db"
    init_db(str(sqlite_path))
    with sqlite3.connect(sqlite_path) as connection:
        connection.execute("ALTER TABLE planning_agent_run_traces DROP COLUMN cli_attempt_json")

    init_db(str(sqlite_path))

    with sqlite3.connect(sqlite_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(planning_agent_run_traces)")}
    assert "cli_attempt_json" in columns


def test_repository_work_item_plan_clarifications_drive_next_plan_version(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Build unclear game",
        description="The platform and controls are tbd and unclear.",
    )
    first = repository.generate_rule_only_work_item_plan(work_item.id)

    assert first.plan.open_questions
    assert "executionPlan" not in first.plan.raw_plan
    assert repository.list_execution_packages(work_item.id, first.plan.id) == []
    assert repository.list_execution_dependencies(work_item.id, first.plan.id) == []
    with pytest.raises(ValueError, match="At least one"):
        repository.save_work_item_plan_clarifications(work_item.id, first.plan.id, [])
    with pytest.raises(ValueError, match="out of range"):
        repository.save_work_item_plan_clarifications(
            work_item.id,
            first.plan.id,
            [{"question_index": len(first.plan.open_questions), "answer": "Use desktop keyboard controls."}],
        )

    answers = [
        {"question_index": index, "answer": f"Answer {index}: use desktop keyboard and Three.js."}
        for index, _question in enumerate(first.plan.open_questions)
    ]
    clarified = repository.save_work_item_plan_clarifications(
        work_item.id,
        first.plan.id,
        answers,
        answered_by="tester",
    )

    stored_answers = clarified.metadata["planning"]["clarifications"]["answers"]
    assert len(stored_answers) == len(first.plan.open_questions)
    assert stored_answers[0]["source_plan_id"] == first.plan.id
    assert stored_answers[0]["source_plan_version"] == 1
    assert stored_answers[0]["answered_by"] == "tester"

    second = repository.generate_rule_only_work_item_plan(work_item.id)

    assert second.plan.version == first.plan.version + 1
    assert second.plan.id != first.plan.id
    assert second.plan.open_questions == []
    assert second.work_item.current_plan_id == second.plan.id
    execution_plan = second.plan.raw_plan["executionPlan"]
    assert execution_plan["schemaVersion"] == 1
    assert execution_plan["packages"]
    assert execution_plan["waves"]
    assert execution_plan["parallelizationDiagnostics"]["parallelizationMode"] == "balanced"
    assert repository.list_execution_packages(work_item.id, second.plan.id)
    assert repository.list_execution_dependencies(work_item.id, second.plan.id)
    assert any(
        "Previously answered clarification" in criterion
        for step in second.steps
        for criterion in step.acceptance_criteria
    )
    assert repository.get_work_item_plan(first.plan.id).open_questions == first.plan.open_questions

    with pytest.raises(WorkItemPlanConflictError, match="current work item plan"):
        repository.save_work_item_plan_clarifications(work_item.id, first.plan.id, answers, answered_by="tester")


def test_repository_work_item_plan_versions_approve_reject_and_materialize(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Plan twice")

    first = repository.generate_rule_only_work_item_plan(work_item.id)
    second = repository.generate_rule_only_work_item_plan(work_item.id)

    assert first.plan.version == 1
    assert second.plan.version == 2
    approved = repository.approve_work_item_plan(work_item.id, second.plan.id, approver="tester", comment="ok")
    assert approved.plan.status == WORK_ITEM_PLAN_STATUS_APPROVED
    assert approved.work_item.status == WORK_ITEM_STATUS_APPROVED
    assert approved.work_item.current_plan_id == second.plan.id
    superseded_first = repository.get_work_item_plan(first.plan.id)
    assert superseded_first is not None
    assert superseded_first.status == WORK_ITEM_PLAN_STATUS_SUPERSEDED
    acceptance_approvals = repository.list_planning_approval_records(work_item.id, second.plan.id)
    assert any(
        record.gate_stage == "before_plan_acceptance" and record.approval_status == "APPROVED"
        for record in acceptance_approvals
    )

    with pytest.raises(WorkItemPlanConflictError):
        repository.reject_work_item_plan(work_item.id, second.plan.id)

    with pytest.raises(WorkItemPlanConflictError, match="Required human gate"):
        repository.materialize_work_item_plan(work_item.id, second.plan.id)

    for record in repository.list_planning_approval_records(work_item.id, second.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(
                work_item.id,
                second.plan.id,
                record.gate_stage,
                approver="tester",
            )
    result = repository.materialize_work_item_plan(work_item.id, second.plan.id, mode="single_pipeline_task")
    assert result.created is True
    assert result.work_item_id == work_item.id
    assert result.plan_id == second.plan.id
    assert result.task_id
    assert result.pipeline_step_ids
    assert len([link for link in result.links if link.link_type == "single_pipeline_task"]) == 1

    materialized_plan = repository.get_work_item_plan(second.plan.id)
    assert materialized_plan is not None
    assert materialized_plan.status == "materialized"
    refreshed_work_item = repository.get_work_item(work_item.id)
    assert refreshed_work_item is not None
    assert refreshed_work_item.status == WORK_ITEM_STATUS_RUNNING

    task_detail = repository.get_task_detail(result.task_id)
    assert task_detail is not None
    assert task_detail.task.project_id == project.id
    assert task_detail.task.status == "CREATED"
    assert task_detail.pipeline_steps
    first_pipeline_step = task_detail.pipeline_steps[0]
    first_plan_step = second.steps[0]
    assert first_pipeline_step.plan_step_id == first_plan_step.id
    assert first_pipeline_step.instructions == first_plan_step.description
    assert first_pipeline_step.expected_output == first_plan_step.expected_output
    assert first_pipeline_step.metadata is not None
    assert first_pipeline_step.metadata["workItemId"] == work_item.id
    assert first_pipeline_step.metadata["planId"] == second.plan.id
    assert first_pipeline_step.metadata["acceptanceCriteria"] == first_plan_step.acceptance_criteria
    assert first_pipeline_step.metadata["verificationStrategy"] == first_plan_step.verification_strategy
    assert first_pipeline_step.metadata["planStepMetadata"]["automationImpactHints"]["schemaVersion"] == 1

    repeat = repository.materialize_work_item_plan(work_item.id, second.plan.id, mode="single_pipeline_task")
    assert repeat.created is False
    assert repeat.task_id == result.task_id
    assert repeat.pipeline_step_ids == result.pipeline_step_ids
    assert [task.id for task in repository.list_tasks(project_id=project.id)] == [result.task_id]

    third = repository.generate_rule_only_work_item_plan(work_item.id)
    rejected = repository.reject_work_item_plan(work_item.id, third.plan.id, reason="Needs changes", approver="tester")
    assert rejected.plan.status == WORK_ITEM_PLAN_STATUS_REJECTED
    assert rejected.work_item.status == WORK_ITEM_STATUS_DRAFT
    assert rejected.work_item.current_plan_id is None
    rejected_approvals = repository.list_planning_approval_records(work_item.id, third.plan.id)
    assert any(record.approval_status == "REJECTED" and record.comment == "Needs changes" for record in rejected_approvals)


def test_repository_default_materialization_creates_one_task_per_plan_step(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Default multi task")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")

    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id)

    assert result.created is True
    assert len(result.task_ids) == len(approved.steps)
    assert len([link for link in result.links if link.link_type == "step_task"]) == len(approved.steps)
    repeat = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    assert repeat.created is False
    assert repeat.task_ids == result.task_ids


def test_repository_global_skip_human_gates_materializes_without_gate_approval(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Implement planning persistence API",
        description="Save work items, plans, and plan steps with approval flow.",
    )

    detail = repository.generate_rule_only_work_item_plan(work_item.id)

    assert detail.plan.human_gates == []
    assert repository.list_planning_approval_records(work_item.id, detail.plan.id) == []
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    assert repository.list_planning_approval_records(work_item.id, detail.plan.id) == []

    result = repository.materialize_work_item_plan(work_item.id, approved.plan.id)

    assert result.created is True
    assert len(result.task_ids) == len(approved.steps)


def test_repository_policy_based_low_risk_plan_has_no_human_gates(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Low risk plan")
    runtime = MockAgentRuntime(complexity=_complexity("S"), plan=_concrete_work_item_plan(_complexity("S")))

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    assert detail.plan.human_gates == []
    assert repository.list_planning_approval_records(work_item.id, detail.plan.id) == []


def test_repository_always_require_adds_human_gates_to_low_risk_plan(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Low risk gated plan")
    runtime = MockAgentRuntime(complexity=_complexity("S"), plan=_concrete_work_item_plan(_complexity("S")))

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    stages = {gate["stage"] for gate in detail.plan.human_gates if gate.get("required")}

    assert "before_plan_acceptance" in stages
    assert "before_materialization" in stages
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    with pytest.raises(WorkItemPlanConflictError, match="Required human gate"):
        repository.materialize_work_item_plan(work_item.id, approved.plan.id)


def test_repository_global_skip_ignores_existing_pending_human_gate(sqlite_path):
    gated_repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = gated_repository.create_project("Planning", "/repo/planning")
    work_item = gated_repository.create_work_item(project_id=project.id, title="Existing gated plan")
    detail = gated_repository.generate_rule_only_work_item_plan(work_item.id)
    gated_repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")

    skip_repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    result = skip_repository.materialize_work_item_plan(work_item.id, detail.plan.id)

    assert result.created is True


def test_repository_multi_task_materialization_creates_dependencies_and_updates_status(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Split approved plan across persistence API and verification",
        description=(
            "Implement a multi-step change touching API persistence, task materialization, "
            "dependency handling, status aggregation, retry behavior, and verification."
        ),
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    repository.approve_work_item_plan_gate(
        work_item.id,
        detail.plan.id,
        "before_materialization",
        approver="tester",
    )
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    downstream_step = approved.steps[1]
    with open_connection(sqlite_path) as connection:
        connection.execute(
            """
            UPDATE work_item_plan_steps
            SET dependencies_json = ?
            WHERE id = ?
            """,
            ('["step-1"]', downstream_step.id),
        )

    with open_connection(sqlite_path) as connection:
        connection.execute(
            """
            UPDATE work_item_plans
            SET raw_plan_json = json_remove(raw_plan_json, '$.executionPlan'), status = ?
            WHERE id = ?
            """,
            (WORK_ITEM_PLAN_STATUS_APPROVED, detail.plan.id),
        )

    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="multi_task")

    assert result.created is True
    assert len(result.task_ids) == len(approved.steps)
    assert len(set(result.task_ids)) == len(approved.steps)
    step_links = [link for link in result.links if link.link_type == "step_task"]
    assert len(step_links) == len(approved.steps)
    assert all(link.materialization_key for link in step_links)
    assert all(link.source_plan_step_ids == [link.plan_step_id] for link in step_links)
    first_step_link = next(link for link in step_links if link.plan_step_id == approved.steps[0].id)
    downstream_link = next(link for link in step_links if link.plan_step_id == downstream_step.id)
    dependencies = repository.list_task_dependencies_for_plan(detail.plan.id)
    matching_dependency = next(
        dependency
        for dependency in dependencies
        if dependency.upstream_task_id == first_step_link.task_id
        and dependency.downstream_task_id == downstream_link.task_id
    )
    assert matching_dependency.dependency_type == "finish_to_start"
    assert repository.list_unsatisfied_task_dependencies(downstream_link.task_id)
    refreshed = repository.get_work_item(work_item.id)
    assert refreshed is not None
    assert refreshed.status == WORK_ITEM_STATUS_WAITING

    repeat = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="multi_task")
    assert repeat.created is False
    assert repeat.task_ids == result.task_ids
    assert {task.id for task in repository.list_tasks(project_id=project.id)} == set(result.task_ids)

    for dependency in repository.list_unsatisfied_task_dependencies(downstream_link.task_id):
        repository.update_task_status(dependency.upstream_task_id, TASK_STATUS_SUCCEEDED)
    assert repository.list_unsatisfied_task_dependencies(downstream_link.task_id) == []
    repository.update_task_status(downstream_link.task_id, TASK_STATUS_FAILED)
    refreshed = repository.get_work_item(work_item.id)
    assert refreshed is not None
    assert refreshed.status == WORK_ITEM_STATUS_PARTIALLY_FAILED

    pipeline_step = repository.list_task_pipeline_steps(downstream_link.task_id)[0]
    historical_run = repository.create_workflow_run_for_task_step(
        task_id=downstream_link.task_id,
        step_order=pipeline_step.step_order,
    )
    refreshed_sha = "sha256:refreshed-builtin-definition"
    with open_connection(sqlite_path) as connection:
        connection.execute(
            """
            UPDATE workflow_definitions
            SET sha256 = ?, is_builtin = 1
            WHERE id = ? AND version = ?
            """,
            (refreshed_sha, pipeline_step.workflow_id, pipeline_step.workflow_version),
        )
        connection.execute(
            """
            UPDATE tasks
            SET workflow_id = ?, workflow_run_id = ?
            WHERE id = ?
            """,
            ("task-old", "run-old", downstream_link.task_id),
        )
        connection.execute(
            """
            INSERT INTO workflow_start_outbox (
              id, task_id, workflow_id, task_queue, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("retry-outbox", downstream_link.task_id, "task-old", "default", "ACKED", current_timestamp(), current_timestamp()),
        )
    reset = repository.reset_materialized_work_item_task_for_retry(work_item.id, downstream_link.task_id, actor="tester")
    assert reset.status == TASK_STATUS_CREATED
    assert reset.workflow_id is None
    refreshed_step = repository.get_task_pipeline_step(
        downstream_link.task_id,
        pipeline_step.step_order,
    )
    assert refreshed_step is not None
    assert refreshed_step.workflow_sha256 == refreshed_sha
    assert repository.get_workflow_run(historical_run.id).workflow_sha256 == historical_run.workflow_sha256
    retry_event = repository.get_task_detail(downstream_link.task_id).events[-1]
    assert retry_event.type == "TASK_RETRY_REQUESTED"
    assert retry_event.payload["refreshed_builtin_pipeline_steps"] == [
        {
            "step_id": pipeline_step.id,
            "workflow_id": pipeline_step.workflow_id,
            "workflow_version": pipeline_step.workflow_version,
            "previous_sha256": pipeline_step.workflow_sha256,
            "workflow_sha256": refreshed_sha,
        }
    ]
    with open_connection(sqlite_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM workflow_start_outbox WHERE task_id = ?",
            (downstream_link.task_id,),
        ).fetchone()[0] == 0


def test_repository_persists_structured_execution_plan_compilation_error(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Invalid ownership plan")
    complexity = _complexity("L")
    draft = _concrete_work_item_plan(complexity)
    invalid_steps = [
        replace(step, metadata={} if step.id == "scene" else step.metadata)
        for step in draft.decomposition.steps
    ]
    runtime = MockAgentRuntime(
        complexity=complexity,
        plan=replace(
            draft,
            decomposition=replace(draft.decomposition, steps=invalid_steps),
        ),
    )

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    assert detail.plan.execution_plan_status == "failed"
    assert "executionPlan" not in detail.plan.raw_plan
    assert detail.plan.raw_plan["executionPlanCompilationError"] == {
        "code": "implementation_owned_paths_empty",
        "type": "ExecutionPlanCompilerError",
        "stage": "execution_plan_compilation",
        "message": "Implementation work package pkg-scene must declare at least one owned path",
        "packageId": "pkg-scene",
        "packageRole": "implementation",
        "field": "metadata.ownedPaths",
    }
    execution_plan = repository.get_work_item_execution_plan(work_item.id, detail.plan.id)
    assert execution_plan is not None
    assert execution_plan.source == "legacy"
    with open_connection(sqlite_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM work_item_execution_packages WHERE plan_id = ?",
            (detail.plan.id,),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM work_item_execution_dependencies WHERE plan_id = ?",
            (detail.plan.id,),
        ).fetchone()[0] == 0


@pytest.mark.parametrize("size", ["S", "M", "L", "XL"])
def test_repository_persists_execution_plan_for_non_xs_complexities(sqlite_path, size):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title=f"{size} parallel plan")
    complexity = _complexity(size)
    runtime = MockAgentRuntime(complexity=complexity, plan=_concrete_work_item_plan(complexity))

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    execution_plan = detail.plan.raw_plan["executionPlan"]
    assert execution_plan["schemaVersion"] == 1
    assert execution_plan["maxParallelism"] >= 1
    assert execution_plan["packages"]
    diagnostics = execution_plan["parallelizationDiagnostics"]
    assert isinstance(diagnostics, dict)
    assert diagnostics["maxParallelism"] == execution_plan["maxParallelism"]
    assert diagnostics["packageCount"] == len(execution_plan["packages"])
    assert diagnostics["waveSizes"] == [len(wave["packageIds"]) for wave in execution_plan["waves"]]
    assert execution_plan["metadata"]["parallelizationDiagnostics"] == diagnostics


def test_repository_does_not_persist_execution_plan_for_xs_direct_task(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="XS direct task")
    complexity = _complexity("XS")
    runtime = MockAgentRuntime(complexity=complexity, plan=_concrete_work_item_plan(complexity))

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    assert detail.plan.complexity_size == "XS"
    assert detail.plan.decomposition_strategy == "direct_task"
    assert "executionPlan" not in detail.plan.raw_plan


def test_repository_parallelization_policy_recommends_execution_plan_for_large_preview(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Large parallel plan")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")

    refreshed = repository.get_work_item_plan_detail(work_item.id, detail.plan.id)
    assert refreshed is not None
    assert refreshed.plan.raw_plan["executionPlan"]["schemaVersion"] == 1

    preview = repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id)

    assert preview.execution_plan is not None
    assert preview.execution_plan["schemaVersion"] == 1
    assert len(preview.task_specs) == len(preview.execution_plan["packages"])
    assert any(spec.link_type == "work_package_task" for spec in preview.task_specs)
    assert {"integration_task", "verification_task"}.issubset({spec.link_type for spec in preview.task_specs})
    assert all(spec.work_package_id for spec in preview.task_specs)
    assert all(":package:" in spec.materialization_key for spec in preview.task_specs)
    policy = preview.parallelization_policy
    assert policy.schema_version == 1
    assert policy.strategy == "execution_plan"
    assert policy.fallback_strategy == "multi_task"
    assert policy.eligible is True
    assert policy.max_recommended_parallelism == preview.execution_plan["maxParallelism"]
    assert policy.requires_execution_plan is True
    assert policy.materialization_only is True
    assert policy.auto_execution is False
    assert "execution_plan_not_implemented_phase_00" not in policy.downgrade_reasons
    assert "materialization_only_phase_00" in policy.downgrade_reasons


def test_repository_phase08_projects_execution_plan_and_spec_freeze(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="XL persistent plan")
    runtime = MockAgentRuntime(complexity=_complexity("XL"), plan=_concrete_work_item_plan(_complexity("XL")))

    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    execution_plan = repository.get_work_item_execution_plan(work_item.id, detail.plan.id)
    assert execution_plan is not None
    assert execution_plan.source == "db"
    assert execution_plan.packages
    assert {package.package_id for package in execution_plan.packages} == {
        package["id"] for package in detail.plan.raw_plan["executionPlan"]["packages"]
    }
    assert repository.list_execution_dependencies(work_item.id, detail.plan.id)
    spec_freezes = repository.get_work_item_spec_freezes(work_item.id, detail.plan.id)
    assert spec_freezes is not None
    assert spec_freezes.source == "db"
    assert [item.status for item in spec_freezes.items] == ["draft"]

    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")
    materialized_ids = {link.task_id for link in result.links}
    materialized_packages = repository.list_execution_packages(work_item.id, detail.plan.id)
    assert any(package.materialized_task_id in materialized_ids for package in materialized_packages)
    assert all(
        package.status == "materialized" for package in materialized_packages if package.materialized_task_id
    )
    assert approved.plan.id == detail.plan.id


def test_repository_preview_allows_legacy_large_plan_without_execution_plan(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Legacy large plan")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    raw_plan = dict(detail.plan.raw_plan)
    raw_plan.pop("executionPlan", None)
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
            (json.dumps(raw_plan, ensure_ascii=False), detail.plan.id),
        )

    preview = repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id)

    assert preview.execution_plan is None
    assert preview.parallelization_policy.requires_execution_plan is True
    assert preview.parallelization_policy.strategy == "multi_task"
    assert "execution_plan_missing_legacy_plan" in preview.parallelization_policy.downgrade_reasons

    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="multi_task")
    assert result.created is True
    assert len(result.task_ids) == len(detail.steps)
    assert all(link.link_type == "step_task" for link in result.links)
    assert all(":step:" in (link.materialization_key or "") for link in result.links)



def test_repository_reparallelize_preview_compiles_missing_execution_plan(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Legacy reparallelize plan")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    raw_plan = dict(detail.plan.raw_plan)
    raw_plan.pop("executionPlan", None)
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
            (json.dumps(raw_plan, ensure_ascii=False), detail.plan.id),
        )

    result = repository.reparallelize_work_item_plan(
        work_item.id,
        detail.plan.id,
        parallelization_mode="maximize_safe",
        persist=False,
    )

    assert result.persisted is False
    assert result.plan.id == detail.plan.id
    assert result.execution_plan["schemaVersion"] == 1
    assert result.execution_plan["parallelizationMode"] == "maximize_safe"
    assert result.diagnostics["parallelizationMode"] == "maximize_safe"
    assert isinstance(result.changes, list)
    assert repository.get_work_item_plan(detail.plan.id).raw_plan == raw_plan



def test_repository_reparallelize_persist_creates_new_plan_version(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Persist reparallelize plan")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    source_raw_plan = dict(detail.plan.raw_plan)

    result = repository.reparallelize_work_item_plan(
        work_item.id,
        detail.plan.id,
        parallelization_mode="maximize_safe",
        persist=True,
        actor="tester",
    )

    assert result.persisted is True
    assert result.source_plan.id == detail.plan.id
    assert result.plan.id != detail.plan.id
    assert result.plan.version == detail.plan.version + 1
    assert result.plan.status == WORK_ITEM_PLAN_STATUS_PROPOSED
    assert result.plan.raw_plan["executionPlan"]["parallelizationMode"] == "maximize_safe"
    assert result.plan.raw_plan["reparallelizationAudit"]["sourcePlanId"] == detail.plan.id
    assert repository.get_work_item_plan(detail.plan.id).raw_plan == source_raw_plan
    new_detail = repository.get_work_item_plan_detail(work_item.id, result.plan.id)
    assert new_detail is not None
    assert [step.step_key for step in new_detail.steps] == [step.step_key for step in detail.steps]
    assert repository.get_work_item_execution_plan(work_item.id, result.plan.id) is not None



def test_repository_reparallelize_materialized_source_keeps_execution_records(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Materialized reparallelize plan")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")
    before_packages = repository.list_execution_packages(work_item.id, detail.plan.id)
    before_dependencies = repository.list_execution_dependencies(work_item.id, detail.plan.id)

    result = repository.reparallelize_work_item_plan(
        work_item.id,
        detail.plan.id,
        parallelization_mode="maximize_safe",
        persist=True,
    )

    assert materialized.created is True
    assert result.plan.id != detail.plan.id
    after_packages = repository.list_execution_packages(work_item.id, detail.plan.id)
    after_dependencies = repository.list_execution_dependencies(work_item.id, detail.plan.id)
    assert [(pkg.package_id, pkg.materialized_task_id) for pkg in after_packages] == [
        (pkg.package_id, pkg.materialized_task_id) for pkg in before_packages
    ]
    assert [(dep.upstream_package_id, dep.downstream_package_id, dep.dependency_type) for dep in after_dependencies] == [
        (dep.upstream_package_id, dep.downstream_package_id, dep.dependency_type) for dep in before_dependencies
    ]
    assert repository.list_execution_packages(work_item.id, result.plan.id)



def test_repository_reparallelize_rejects_unsupported_flags(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Unsupported reparallelize flags")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)

    with pytest.raises(ValueError, match="manifestNormalization=false"):
        repository.reparallelize_work_item_plan(work_item.id, detail.plan.id, manifest_normalization=False)
    with pytest.raises(ValueError, match="contractTransform=false"):
        repository.reparallelize_work_item_plan(work_item.id, detail.plan.id, contract_transform=False)



def test_repository_execution_plan_mode_requires_execution_plan(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Missing execution plan")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    raw_plan = dict(detail.plan.raw_plan)
    raw_plan.pop("executionPlan", None)
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
            (json.dumps(raw_plan, ensure_ascii=False), detail.plan.id),
        )

    with pytest.raises(WorkItemPlanConflictError, match="executionPlan is required"):
        repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id, mode="execution_plan")
    with pytest.raises(WorkItemPlanConflictError, match="executionPlan is required"):
        repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")
    assert repository.list_tasks(project_id=project.id) == []



def test_repository_rejects_legacy_implementation_package_without_owned_paths_atomically(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Invalid package materialization")
    complexity = _complexity("L")
    detail = repository.generate_work_item_plan(
        work_item.id,
        runtime=MockAgentRuntime(complexity=complexity, plan=_concrete_work_item_plan(complexity)),
    )
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(
                work_item.id,
                detail.plan.id,
                record.gate_stage,
                approver="tester",
            )
    refreshed = repository.get_work_item_plan_detail(work_item.id, detail.plan.id)
    assert refreshed is not None
    raw_plan = dict(refreshed.plan.raw_plan)
    execution_plan = dict(raw_plan["executionPlan"])
    packages = [dict(package) for package in execution_plan["packages"]]
    invalid_package = next(package for package in packages if package.get("role") == "implementation")
    invalid_package["metadata"] = {**dict(invalid_package.get("metadata") or {}), "ownedPaths": []}
    execution_plan["packages"] = packages
    raw_plan["executionPlan"] = execution_plan
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
            (json.dumps(raw_plan, ensure_ascii=False), detail.plan.id),
        )

    with pytest.raises(WorkItemPlanConflictError, match="implementation_owned_paths_empty"):
        repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id, mode="execution_plan")
    with pytest.raises(WorkItemPlanConflictError, match="implementation_owned_paths_empty"):
        repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")

    assert repository.list_tasks(project_id=project.id) == []
    reloaded = repository.get_work_item_plan_detail(work_item.id, detail.plan.id)
    assert reloaded is not None
    assert reloaded.plan.status == WORK_ITEM_PLAN_STATUS_APPROVED


def test_repository_rejects_legacy_interior_glob_atomically(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Invalid glob materialization")
    complexity = _complexity("L")
    detail = repository.generate_work_item_plan(
        work_item.id,
        runtime=MockAgentRuntime(complexity=complexity, plan=_concrete_work_item_plan(complexity)),
    )
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(
                work_item.id,
                detail.plan.id,
                record.gate_stage,
                approver="tester",
            )
    refreshed = repository.get_work_item_plan_detail(work_item.id, detail.plan.id)
    raw_plan = dict(refreshed.plan.raw_plan)
    execution_plan = dict(raw_plan["executionPlan"])
    packages = [dict(package) for package in execution_plan["packages"]]
    invalid_package = next(package for package in packages if package.get("role") == "implementation")
    invalid_package["metadata"] = {
        **dict(invalid_package.get("metadata") or {}),
        "ownedPaths": ["frontend/src/**/Snake3D*"],
    }
    execution_plan["packages"] = packages
    raw_plan["executionPlan"] = execution_plan
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
            (json.dumps(raw_plan, ensure_ascii=False), detail.plan.id),
        )

    error_pattern = r"stored_execution_plan_invalid.*Snake3D.*Regenerate"
    with pytest.raises(WorkItemPlanConflictError, match=error_pattern):
        repository.preview_work_item_plan_materialization(
            work_item.id,
            detail.plan.id,
            mode="execution_plan",
        )
    with pytest.raises(WorkItemPlanConflictError, match=error_pattern):
        repository.materialize_work_item_plan(
            work_item.id,
            detail.plan.id,
            mode="execution_plan",
        )

    assert repository.list_tasks(project_id=project.id) == []


def test_repository_execution_plan_materialization_creates_package_tasks_and_dependencies(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Package materialization")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    refreshed = repository.get_work_item_plan_detail(work_item.id, detail.plan.id)
    assert refreshed is not None
    execution_plan = dict(refreshed.plan.raw_plan["executionPlan"])
    execution_plan["packages"] = [
        {
            "id": "pkg-combined",
            "title": "Combined implementation",
            "description": "Implement scene and movement together.",
            "sourceStepIds": ["scene", "movement"],
            "role": "implementation",
            "taskType": "code",
            "workflowId": None,
            "affectedPaths": ["app/game/**"],
            "requiredCapabilities": ["frontend"],
            "resourceLockHints": [{"capability": "database_schema", "reason": "Schema migration"}],
            "humanGateRequired": False,
            "dependencies": [],
            "parallelGroup": "wave-1",
            "isolationMode": "worktree",
            "metadata": {
                "verificationStrategy": ["Run gameplay tests"],
                "ownedPaths": ["app/game/game.py"],
            },
        },
        {
            "id": "pkg-integration",
            "title": "Integrate packages",
            "description": "Integrate implementation outputs.",
            "sourceStepIds": [],
            "role": "integration",
            "taskType": "code",
            "workflowId": None,
            "affectedPaths": [],
            "requiredCapabilities": [],
            "humanGateRequired": False,
            "dependencies": ["pkg-combined"],
            "parallelGroup": "wave-2",
            "isolationMode": "none",
            "metadata": {},
        },
        {
            "id": "pkg-verification",
            "title": "Verify integration",
            "description": "Verify integrated behavior.",
            "sourceStepIds": [],
            "role": "verification",
            "taskType": "test",
            "workflowId": None,
            "affectedPaths": [],
            "requiredCapabilities": [],
            "humanGateRequired": False,
            "dependencies": ["pkg-integration"],
            "parallelGroup": "wave-3",
            "isolationMode": "none",
            "metadata": {},
        },
    ]
    execution_plan["waves"] = [
        {"id": "wave-1", "index": 1, "packageIds": ["pkg-combined"], "maxParallelism": 1},
        {"id": "wave-2", "index": 2, "packageIds": ["pkg-integration"], "maxParallelism": 1},
        {"id": "wave-3", "index": 3, "packageIds": ["pkg-verification"], "maxParallelism": 1},
    ]
    execution_plan["dependencyEdges"] = [
        {
            "upstreamPackageId": "pkg-combined",
            "downstreamPackageId": "pkg-integration",
            "type": "finish_to_start",
            "sourceStepDependency": "movement",
            "reason": "Integrate after implementation",
            "metadata": {"testEdge": "hard_finish_to_start"},
        },
        {
            "upstreamPackageId": "pkg-combined",
            "downstreamPackageId": "pkg-verification",
            "type": "soft_order",
            "hardness": "soft",
            "sourceStepDependency": None,
            "reason": "Keep original order as a non-blocking hint",
            "metadata": {"testEdge": "soft"},
        },
        {
            "upstreamPackageId": "pkg-combined",
            "downstreamPackageId": "pkg-verification",
            "type": "finish_to_start",
            "hardness": "soft",
            "sourceStepDependency": None,
            "reason": "Soft finish-to-start hint should not block verification",
            "metadata": {"testEdge": "soft_finish_to_start"},
        },
        {
            "upstreamPackageId": "pkg-integration",
            "downstreamPackageId": "pkg-verification",
            "type": "finish_to_start",
            "sourceStepDependency": None,
            "reason": "Verify after integration",
        },
    ]
    execution_plan["conflictEdges"] = []
    execution_plan["integration"] = {
        "required": True,
        "integrationPackageId": "pkg-integration",
        "verificationPackageId": "pkg-verification",
    }
    raw_plan = dict(refreshed.plan.raw_plan)
    raw_plan["executionPlan"] = execution_plan
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
            (json.dumps(raw_plan, ensure_ascii=False), detail.plan.id),
        )

    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")

    assert result.created is True
    assert len(result.task_ids) == 3
    links_by_key = {link.materialization_key: link for link in result.links}
    combined = links_by_key[f"{detail.plan.id}:package:pkg-combined:v1"]
    integration = links_by_key[f"{detail.plan.id}:package:pkg-integration:v1"]
    verification = links_by_key[f"{detail.plan.id}:package:pkg-verification:v1"]
    assert combined.link_type == "work_package_task"
    assert combined.source_plan_step_ids == [step.id for step in approved.steps]
    assert combined.plan_step_id is None
    assert integration.link_type == "integration_task"
    assert verification.link_type == "verification_task"
    assert combined.metadata is not None
    assert combined.metadata["workPackageId"] == "pkg-combined"
    assert combined.metadata["isolationHints"]["affectedPaths"] == ["app/game/**"]
    assert combined.metadata["isolationHints"]["resourceLockHints"] == [
        {"capability": "database_schema", "reason": "Schema migration"}
    ]
    assert repository.get_materialized_task_execution_hints(combined.task_id) == combined.metadata
    assert repository.resolve_materialized_plan_max_parallel(
        work_item.id,
        detail.plan.id,
        requested_max_parallel=3,
    ) == 2
    assert repository.resolve_materialized_plan_max_parallel(work_item.id, detail.plan.id) == 2
    preview = repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id, mode="execution_plan")
    assert not any(dependency.dependency_type == "soft_order" for dependency in preview.task_dependencies)
    assert not any(
        dependency.metadata and dependency.metadata.get("testEdge") == "soft_finish_to_start"
        for dependency in preview.task_dependencies
    )
    dependencies = repository.list_task_dependencies_for_plan(detail.plan.id)
    assert len(dependencies) == 2
    assert not any(dependency.dependency_type == "soft_order" for dependency in dependencies)
    assert not any(
        dependency.metadata and dependency.metadata.get("testEdge") == "soft_finish_to_start" for dependency in dependencies
    )
    assert any(
        dependency.upstream_task_id == combined.task_id
        and dependency.downstream_task_id == integration.task_id
        and dependency.metadata["testEdge"] == "hard_finish_to_start"
        and dependency.metadata["upstreamPackageId"] == "pkg-combined"
        and dependency.metadata["downstreamPackageId"] == "pkg-integration"
        and dependency.metadata["reason"] == "Integrate after implementation"
        and dependency.metadata["sourceStepDependency"] == "movement"
        and dependency.metadata["hardness"] == "hard"
        for dependency in dependencies
    )
    assert any(
        dependency.upstream_task_id == integration.task_id
        and dependency.downstream_task_id == verification.task_id
        for dependency in dependencies
    )
    repeat = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")
    assert repeat.created is False
    assert repeat.task_ids == result.task_ids
    assert len(repository.list_task_dependencies_for_plan(detail.plan.id)) == 2



def test_repository_preview_execution_plan_serializes_same_wave_resource_conflicts(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Conflicting packages")
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_work_item_plan(_complexity("L")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    refreshed = repository.get_work_item_plan_detail(work_item.id, detail.plan.id)
    assert refreshed is not None
    execution_plan = dict(refreshed.plan.raw_plan["executionPlan"])
    execution_plan["packages"] = [
        {
            "id": "pkg-deps-a",
            "title": "Update dependency A",
            "description": "Change package manifest.",
            "sourceStepIds": ["scene"],
            "role": "implementation",
            "taskType": "code",
            "workflowId": None,
            "affectedPaths": [],
            "requiredCapabilities": ["dependencies"],
            "resourceLockHints": [{"capability": "dependencies", "reason": "Manifest A"}],
            "humanGateRequired": False,
            "dependencies": [],
            "parallelGroup": "wave-1",
            "isolationMode": "none",
            "metadata": {"sourceStepOrder": 1, "ownedPaths": ["package-a.json"]},
        },
        {
            "id": "pkg-deps-b",
            "title": "Update dependency B",
            "description": "Change package manifest too.",
            "sourceStepIds": ["movement"],
            "role": "implementation",
            "taskType": "code",
            "workflowId": None,
            "affectedPaths": [],
            "requiredCapabilities": ["dependencies"],
            "resourceLockHints": [{"capability": "dependencies", "reason": "Manifest B"}],
            "humanGateRequired": False,
            "dependencies": [],
            "parallelGroup": "wave-1",
            "isolationMode": "none",
            "metadata": {"sourceStepOrder": 2, "ownedPaths": ["package-b.json"]},
        },
    ]
    execution_plan["waves"] = [
        {"id": "wave-1", "index": 1, "packageIds": ["pkg-deps-a", "pkg-deps-b"], "maxParallelism": 2}
    ]
    execution_plan["dependencyEdges"] = []
    execution_plan["conflictEdges"] = []
    raw_plan = dict(refreshed.plan.raw_plan)
    raw_plan["executionPlan"] = execution_plan
    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
            (json.dumps(raw_plan, ensure_ascii=False), detail.plan.id),
        )

    preview = repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id, mode="execution_plan")
    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="execution_plan")

    assert any("same_wave_resource_lock_conflict" in warning for warning in preview.warnings)
    conflict_dependencies = [
        dependency for dependency in preview.task_dependencies if dependency.dependency_type == "conflict_serialization"
    ]
    assert len(conflict_dependencies) == 1
    assert conflict_dependencies[0].metadata["resourceKey"] == f"capability:{project.id}:dependencies"
    persisted_dependencies = repository.list_task_dependencies_for_plan(detail.plan.id)
    assert len(persisted_dependencies) == 1
    assert persisted_dependencies[0].dependency_type == "conflict_serialization"
    assert persisted_dependencies[0].metadata["reason"] == "same_wave_resource_lock_conflict"
    assert result.created is True
    assert len(result.task_ids) == 2
    assert approved.plan.id == detail.plan.id


    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Database schema change")
    runtime = MockAgentRuntime(complexity=_complexity("M"), plan=_concrete_work_item_plan(_complexity("M")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")
    first_step = approved.steps[0]
    metadata = dict(first_step.metadata or {})
    hints = dict(metadata.get("automationImpactHints") or {"schemaVersion": 1})
    hints["requiredCapabilities"] = ["database_schema"]
    hints["resourceLockHints"] = [
        {"capability": "database_schema", "source": "test", "confidence": 1.0, "reason": "Schema migration"}
    ]
    metadata["automationImpactHints"] = hints
    with open_connection(sqlite_path) as connection:
        connection.execute(
            """
            UPDATE work_item_plan_steps
            SET metadata_json = ?
            WHERE id = ?
            """,
            (json.dumps(metadata, ensure_ascii=False), first_step.id),
        )

    preview = repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id)

    policy = preview.parallelization_policy
    assert policy.strategy == "execution_plan"
    assert policy.requires_spec_freeze is True
    assert policy.materialization_only is True
    assert policy.auto_execution is False


def test_repository_parallelization_policy_requires_patch_queue_artifact_mode(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="XL high-risk parallel change")
    runtime = MockAgentRuntime(complexity=_complexity("XL"), plan=_concrete_work_item_plan(_complexity("XL")))
    detail = repository.generate_work_item_plan(work_item.id, runtime=runtime)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == "PENDING":
            repository.approve_work_item_plan_gate(work_item.id, detail.plan.id, record.gate_stage, approver="tester")

    preview = repository.preview_work_item_plan_materialization(work_item.id, detail.plan.id)

    assert preview.execution_plan is not None
    assert preview.spec_freeze is not None
    assert preview.acceptance_test_skeleton is not None
    assert preview.spec_freeze["status"] == "draft"
    assert preview.spec_freeze["humanGateRequired"] is True
    assert preview.acceptance_test_skeleton["testFiles"]
    package_ids = {package["id"] for package in preview.execution_plan["packages"]}
    assert {"pkg-spec-freeze", "pkg-acceptance-test-skeleton"}.issubset(package_ids)
    policy = preview.parallelization_policy
    assert policy.strategy == "execution_plan"
    assert policy.max_recommended_parallelism == preview.execution_plan["maxParallelism"]
    assert policy.requires_execution_plan is True
    assert policy.requires_spec_freeze is True
    assert policy.requires_patch_queue is True
    assert "patch_queue_artifact_mode_phase_07" in policy.downgrade_reasons
    assert len(preview.task_specs) == len(preview.execution_plan["packages"])
    assert all(
        spec.link_type in {
            "work_package_task",
            "integration_task",
            "verification_task",
            "spec_freeze_task",
            "acceptance_test_skeleton_task",
        }
        for spec in preview.task_specs
    )
    with open_connection(sqlite_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM task_dependencies").fetchone()[0] == 0


def test_repository_validates_plan_step_dependencies():
    def step(step_id: str, dependencies: list[str] | None = None) -> PlanStepDraft:
        return PlanStepDraft(
            id=step_id,
            title=step_id,
            description="Do work",
            order=1,
            expected_output="Done",
            acceptance_criteria=["Accepted"],
            dependencies=dependencies or [],
            verification_strategy=["Verify"],
        )

    from app.db.repository import _validate_work_item_plan_steps

    with pytest.raises(ValueError, match="missing step"):
        _validate_work_item_plan_steps([step("a", ["missing"])])
    with pytest.raises(ValueError, match="depend on itself"):
        _validate_work_item_plan_steps([step("a", ["a"])])
    with pytest.raises(ValueError, match="cycle"):
        _validate_work_item_plan_steps([step("a", ["b"]), step("b", ["a"])])
    with pytest.raises(ValueError, match="Duplicate"):
        _validate_work_item_plan_steps([step("a"), step("a")])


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


def test_repository_creates_and_updates_project_agent_idempotently(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")

    first = repository.create_project_agent(project_id=project.id, settings={"scan": "todos"})
    second = repository.create_project_agent(
        project_id=project.id,
        mode="AUTONOMOUS",
        enabled=False,
        max_concurrent_tasks=5,
        settings={"changed": True},
    )

    assert second.id == first.id
    assert second.mode == PROJECT_AGENT_MODE_ASSISTED
    assert second.enabled is True
    assert second.max_concurrent_tasks == 1
    assert second.state == PROJECT_AGENT_STATE_IDLE
    assert second.settings == {"scan": "todos"}
    assert repository.get_project_agent(first.id) == first
    assert repository.get_project_agent_for_project(project.id) == first

    updated = repository.update_project_agent(
        first.id,
        enabled=False,
        max_concurrent_tasks=3,
        daily_budget=12.5,
        next_wakeup_at="2026-07-12T09:30:00+08:00",
        state="SLEEPING",
        settings={"scan": "fixmes"},
    )

    assert updated is not None
    assert updated.enabled is False
    assert updated.max_concurrent_tasks == 3
    assert updated.daily_budget == 12.5
    assert updated.next_wakeup_at == "2026/7/12 09:30:00"
    assert updated.state == "SLEEPING"
    assert updated.settings == {"scan": "fixmes"}
    assert repository.list_project_agents(project_id=project.id, enabled=False) == [updated]


def test_repository_records_project_agent_runs_state_and_budget(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id)

    first = repository.create_project_agent_run(
        project_agent_id=agent.id,
        trigger_type="signal",
        trigger_payload={"source": "manual"},
        trigger_id="wake-1",
    )
    second = repository.create_project_agent_run(
        project_agent_id=agent.id,
        trigger_type="signal",
        trigger_payload={"source": "manual", "changed": True},
        trigger_id="wake-1",
    )

    assert second.id == first.id
    assert first.status == PROJECT_AGENT_RUN_RUNNING
    completed = repository.complete_project_agent_run(
        first.id,
        observation={"candidate_count": 1},
        decision={"proposal_count": 1},
        proposals_created=1,
        tasks_started=0,
    )
    failed_after_complete = repository.fail_project_agent_run(first.id, reason="late")

    assert completed is not None
    assert completed.status == PROJECT_AGENT_RUN_SUCCEEDED
    assert completed.observation == {"candidate_count": 1}
    assert completed.decision == {"proposal_count": 1}
    assert completed.proposals_created == 1
    assert failed_after_complete is not None
    assert failed_after_complete.status == PROJECT_AGENT_RUN_SUCCEEDED
    assert repository.list_project_agent_runs(project_agent_id=agent.id) == [completed]

    failed = repository.create_project_agent_run(
        project_agent_id=agent.id,
        trigger_type="timer",
        trigger_id="timer-1",
    )
    failed = repository.fail_project_agent_run(failed.id, reason="boom")
    assert failed is not None
    assert failed.status == PROJECT_AGENT_RUN_FAILED
    assert failed.error == {"reason": "boom"}

    state = repository.upsert_project_state(
        project_id=project.id,
        key="last_agent_decision",
        value={"summary": "created proposal"},
        source_run_id=completed.id,
    )
    updated_state = repository.upsert_project_state(
        project_id=project.id,
        key="last_agent_decision",
        value={"summary": "updated"},
        source_run_id=completed.id,
    )
    assert updated_state.id == state.id
    assert updated_state.value == {"summary": "updated"}
    assert repository.get_project_state(project.id, "last_agent_decision") == updated_state
    assert repository.list_project_state(project_id=project.id) == [updated_state]

    usage = repository.record_budget_usage(
        project_id=project.id,
        usage_date="2026-07-12",
        backend="anthropic",
        model="claude-opus-4-8",
        input_tokens=100,
        output_tokens=25,
        cache_creation_tokens=10,
        cache_read_tokens=5,
        cost=0.01,
        runtime_seconds=2.5,
        task_count=1,
        metadata={"request_id": "req-1"},
        idempotency_key="budget:req-1",
    )
    duplicate_usage = repository.record_budget_usage(
        project_id=project.id,
        usage_date="2026-07-12",
        backend="anthropic",
        model="claude-opus-4-8",
        input_tokens=999,
        output_tokens=999,
        idempotency_key="budget:req-1",
    )
    totals = repository.get_project_budget_usage(project_id=project.id, usage_date="2026-07-12")

    assert duplicate_usage.id == usage.id
    assert usage.total_tokens == 125
    assert usage.cache_creation_tokens == 10
    assert usage.cache_read_tokens == 5
    assert usage.idempotency_key == "budget:req-1"
    assert usage.metadata == {"request_id": "req-1"}
    assert totals == {
        "input_tokens": 100,
        "output_tokens": 25,
        "cache_creation_tokens": 10,
        "cache_read_tokens": 5,
        "total_tokens": 125,
        "cost": 0.01,
        "runtime_seconds": 2.5,
        "task_count": 1,
    }


def test_repository_records_shadow_automation_decisions(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id)
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    rule = repository.create_automation_rule(
        project_id=project.id,
        name="Shadow docs",
        source_type="todo-scan",
        mode=AUTOMATION_MODE_SHADOW_AUTO_RUN,
        policy={"daily_auto_candidate_cap": 1},
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Docs TODO",
        description="Fix docs TODO",
        source_type="todo-scan",
        source_id="docs/readme.md:1:abc",
        rule_id=rule.id,
    )

    first = repository.record_automation_decision(
        project_id=project.id,
        project_agent_id=agent.id,
        project_agent_run_id=run.id,
        rule_id=rule.id,
        backlog_item_id=item.id,
        candidate_id=item.source_id,
        mode=AUTOMATION_MODE_SHADOW_AUTO_RUN,
        decision=AUTOMATION_DECISION_WOULD_RUN,
        would_run=True,
        risk_level="LOW",
        risk_reasons=[],
        matched_allowlist=["docs/**"],
        budget_snapshot={"exhausted": False},
        concurrency_snapshot={"available_capacity": 1},
        trace={"checks": []},
        idempotency_key="decision:docs",
    )
    duplicate = repository.record_automation_decision(
        project_id=project.id,
        candidate_id=item.source_id,
        mode=AUTOMATION_MODE_SHADOW_AUTO_RUN,
        decision="blocked",
        would_run=False,
        risk_level="HIGH",
        idempotency_key="decision:docs",
    )

    assert duplicate.id == first.id
    assert duplicate.decision == AUTOMATION_DECISION_WOULD_RUN
    assert first.matched_allowlist == ["docs/**"]
    assert repository.count_automation_decisions(
        project_id=project.id,
        mode=AUTOMATION_MODE_SHADOW_AUTO_RUN,
        would_run=True,
    ) == 1
    assert repository.list_automation_decisions(project_id=project.id, would_run=True) == [first]
    assert repository.list_backlog_items_for_policy(project_id=project.id, backlog_item_ids=[item.id]) == [item]
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_PENDING


def test_repository_tracks_auto_run_to_pr_execution_metadata(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id)
    run = repository.create_project_agent_run(project_agent_id=agent.id, trigger_type="signal", trigger_id="wake-1")
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Docs TODO",
        description="Fix docs TODO",
        source_type="todo-scan",
        source_id="docs/readme.md:1:abc",
    )
    decision = repository.record_automation_decision(
        project_id=project.id,
        project_agent_id=agent.id,
        project_agent_run_id=run.id,
        backlog_item_id=item.id,
        candidate_id=item.source_id,
        mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
        decision=AUTOMATION_DECISION_WOULD_RUN,
        would_run=True,
        risk_level="LOW",
        idempotency_key="decision:auto-pr",
    )

    started = repository.mark_automation_decision_execution_started(
        decision.id,
        task_id="task-1",
        workflow_id="auto-pr-task-1",
        branch_name="auto/docs-todo",
        artifacts_summary={"auto_merge": False},
    )
    completed = repository.complete_automation_decision_execution(
        decision.id,
        execution_status=AUTOMATION_EXECUTION_SUCCEEDED,
        workflow_run_id="run-1",
        pull_request_url="https://example.test/pull/1",
        pull_request_number="1",
        verification_summary={"tests": "passed"},
    )

    assert started.execution_status == AUTOMATION_EXECUTION_STARTED
    assert started.branch_name == "auto/docs-todo"
    assert completed.execution_status == AUTOMATION_EXECUTION_SUCCEEDED
    assert completed.task_id == "task-1"
    assert completed.workflow_id == "auto-pr-task-1"
    assert completed.workflow_run_id == "run-1"
    assert completed.pull_request_url == "https://example.test/pull/1"
    assert completed.pull_request_number == "1"
    assert completed.verification_summary == {"tests": "passed"}
    assert completed.artifacts_summary == {"auto_merge": False}
    assert repository.count_automation_decisions(
        project_id=project.id,
        mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
        execution_status=AUTOMATION_EXECUTION_STARTED,
    ) == 0
    assert repository.count_automation_decisions(
        project_id=project.id,
        mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
        would_run=True,
    ) == 1
    assert repository.count_automation_decisions(
        project_id=project.id,
        mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
        execution_status=AUTOMATION_EXECUTION_SUCCEEDED,
    ) == 1


def test_repository_approval_lifecycle_updates_backlog_status(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    agent = repository.create_project_agent(project_id=project.id)
    run = repository.create_project_agent_run(
        project_agent_id=agent.id,
        trigger_type="signal",
        trigger_id="approval-wake-1",
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="High risk",
        description="Needs approval",
        source_type="manual",
        source_id="high-1",
        risk_level="HIGH",
    )

    approval = repository.create_approval_request(
        project_id=project.id,
        project_agent_id=agent.id,
        project_agent_run_id=run.id,
        backlog_item_id=item.id,
        risk_level=item.risk_level,
        risk_reason="Needs human review",
        requested_by="project-agent",
        metadata={"source_type": item.source_type},
    )
    duplicate = repository.create_approval_request(
        project_id=project.id,
        backlog_item_id=item.id,
        risk_level=item.risk_level,
        risk_reason="Duplicate",
    )

    assert duplicate.id == approval.id
    assert approval.status == "PENDING"
    assert approval.project_agent_id == agent.id
    assert approval.project_agent_run_id == run.id
    assert approval.metadata == {"source_type": "manual"}
    assert repository.get_backlog_item(item.id).status == "WAITING_FOR_APPROVAL"
    assert repository.list_approval_requests(project_id=project.id) == [approval]

    approved = repository.approve_approval_request(
        approval.id,
        approved_by="operator@example.com",
        reason="Looks safe",
    )

    assert approved is not None
    assert approved.status == "APPROVED"
    assert approved.approved_by == "operator@example.com"
    assert approved.decision == "APPROVED"
    assert approved.decision_reason == "Looks safe"
    assert repository.get_approved_approval_for_backlog_item(item.id) == approved
    assert repository.get_backlog_item(item.id).status == BACKLOG_STATUS_PENDING


def test_repository_request_changes_approval_request(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Human Gate", "/repo/human-gate")
    task = repository.create_task("Human gate", "Confirm requirements", project_id=project.id)
    approval = repository.create_approval_request(
        project_id=project.id,
        task_id=task.id,
        workflow_id=f"task-{task.id}",
        workflow_run_id="workflow-run-1",
        risk_level="medium",
        risk_reason="Confirm requirements",
        metadata={"kind": "HUMAN_GATE", "gate_type": "requirement_confirmation"},
    )

    decided = repository.request_changes_approval_request(
        approval.id,
        requested_by="operator@example.com",
        reason="Need edits",
    )

    assert decided is not None
    assert decided.status == "CHANGES_REQUESTED"
    assert decided.approved_by == "operator@example.com"
    assert decided.decision == "CHANGES_REQUESTED"
    assert decided.decision_reason == "Need edits"
    assert repository.list_approval_requests(task_id=task.id) == [decided]


def test_repository_rejects_and_expires_approval_requests(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Agent", "/repo/agent")
    rejected_item = repository.create_backlog_item(
        project_id=project.id,
        title="Reject",
        description="Reject this",
        source_type="manual",
        source_id="reject-1",
        risk_level="HIGH",
    )
    expired_item = repository.create_backlog_item(
        project_id=project.id,
        title="Expire",
        description="Expire this",
        source_type="manual",
        source_id="expire-1",
        risk_level="HIGH",
    )
    rejected = repository.create_approval_request(
        project_id=project.id,
        backlog_item_id=rejected_item.id,
        risk_level="HIGH",
        risk_reason="Reject risk",
    )
    expired = repository.create_approval_request(
        project_id=project.id,
        backlog_item_id=expired_item.id,
        risk_level="HIGH",
        risk_reason="Expire risk",
    )

    rejected = repository.reject_approval_request(
        rejected.id,
        rejected_by="operator@example.com",
        reason="Too risky",
    )
    expired = repository.expire_approval_request(expired.id)

    assert rejected is not None
    assert rejected.status == "REJECTED"
    assert repository.get_backlog_item(rejected_item.id).status == "CANCELLED"
    assert expired is not None
    assert expired.status == "EXPIRED"
    assert repository.get_backlog_item(expired_item.id).status == "NEEDS_HUMAN"


def test_repository_legacy_task_creation_uses_default_project(sqlite_path):
    repository = TaskRepository(sqlite_path)

    task = repository.create_task("Legacy", "Use default project")

    assert task.project_id == DEFAULT_PROJECT_ID
    default_project = repository.get_project(DEFAULT_PROJECT_ID)
    assert default_project is not None
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.events[0].payload == {"title": "Legacy", "project_id": DEFAULT_PROJECT_ID}




def test_repository_creates_pipeline_task_with_three_steps(sqlite_path):
    repository = TaskRepository(sqlite_path)

    task = repository.create_task(
        "Pipeline",
        "Run three workflows",
        pipeline_steps=[
            {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
            {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "default_builtin"},
            {"step_key": "workflow_c", "step_name": "Workflow C", "workflow_id": "default_builtin"},
        ],
    )

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.workflow_definition_id is None
    assert [step.step_order for step in detail.pipeline_steps] == [1, 2, 3]
    assert [step.step_key for step in detail.pipeline_steps] == [
        "workflow_a",
        "workflow_b",
        "workflow_c",
    ]
    assert {step.workflow_id for step in detail.pipeline_steps} == {"default_builtin"}
    assert detail.events[0].payload["execution_mode"] == "pipeline"


def test_repository_materialization_preserves_dependencies_and_human_gate(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Plan with gate",
        description="Implement a multi-step change touching API persistence and verification.",
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id)
    repository.approve_work_item_plan_gate(
        work_item.id,
        detail.plan.id,
        "before_materialization",
        approver="tester",
    )
    gated_step = approved.steps[1]

    with open_connection(sqlite_path) as connection:
        connection.execute(
            """
            UPDATE work_item_plan_steps
            SET human_gate_required = 1,
                process_phase_name = 'Verification',
                process_phase_id = 'verification',
                dependencies_json = ?
            WHERE id = ?
            """,
            ('["step-1"]', gated_step.id),
        )

    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="single_pipeline_task")
    task_detail = repository.get_task_detail(result.task_id)
    assert task_detail is not None
    step_keys = [step.step_key for step in task_detail.pipeline_steps]
    assert f"gate_before_{gated_step.step_key}" in step_keys
    gated_pipeline_step = next(
        step for step in task_detail.pipeline_steps if step.plan_step_id == gated_step.id
    )
    assert gated_pipeline_step.workflow_id == "verification_autofix"
    assert gated_pipeline_step.needs == [f"gate_before_{gated_step.step_key}"]
    assert gated_pipeline_step.metadata is not None
    assert gated_pipeline_step.metadata["nodeType"] == "verification_step"
    gate_step = next(
        step for step in task_detail.pipeline_steps if step.step_key == f"gate_before_{gated_step.step_key}"
    )
    assert gate_step.workflow_id == "diff_review_with_human_gate"
    assert gate_step.needs == ["step-1"]
    assert gate_step.metadata is not None
    assert gate_step.metadata["nodeType"] == "human_gate"
    assert gate_step.metadata["gatedPlanStepId"] == gated_step.id


def test_repository_creates_real_four_stage_pipeline_task(sqlite_path):
    repository = TaskRepository(sqlite_path)

    task = repository.create_task(
        "Pipeline",
        "Run one-sentence pipeline",
        pipeline_steps=[
            {
                "step_key": "requirements",
                "step_name": "需求理解与任务拆分",
                "workflow_id": "requirement_breakdown",
            },
            {
                "step_key": "implementation_planning",
                "step_name": "实现方案规划",
                "workflow_id": "implementation_planning",
            },
            {
                "step_key": "development",
                "step_name": "开发实现",
                "workflow_id": "development_implementation",
            },
            {
                "step_key": "integration",
                "step_name": "集成合并",
                "workflow_id": "integration_merge",
            },
        ],
    )

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert [step.step_key for step in detail.pipeline_steps] == [
        "requirements",
        "implementation_planning",
        "development",
        "integration",
    ]
    assert [step.workflow_id for step in detail.pipeline_steps] == [
        "requirement_breakdown",
        "implementation_planning",
        "development_implementation",
        "integration_merge",
    ]
    assert all(step.workflow_version == "1" for step in detail.pipeline_steps)
    assert all(step.workflow_sha256.startswith("sha256:") for step in detail.pipeline_steps)


def test_repository_creates_workflow_task_template_and_task_from_description(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Templates", "/repo/templates")

    template = repository.create_task_template(
        project_id=project.id,
        name="Bugfix",
        description="Fix bugs with the default workflow",
        workflow_id="default_builtin",
        title_template="Task: {description_first_line}",
    )

    assert template.project_id == project.id
    assert template.execution_mode == "workflow"
    assert template.enabled is True
    assert repository.get_task_template(template.id) == template
    assert [item.id for item in repository.list_task_templates(project_id=project.id)] == [template.id]

    task, used_template = repository.create_task_from_template(
        template_id=template.id,
        description="Fix login failure\nDetails follow",
    )

    assert used_template.id == template.id
    assert task.project_id == project.id
    assert task.title == "Task: Fix login failure"
    assert task.description == "Fix login failure\nDetails follow"
    assert task.workflow_definition_id == "default_builtin"
    assert task.workflow_definition_version == "1"


def test_repository_creates_pipeline_task_from_template(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Pipeline Templates", "/repo/pipeline-templates")

    template = repository.create_task_template(
        project_id=project.id,
        name="Delivery Pipeline",
        pipeline_steps=[
            {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
            {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "default_builtin"},
        ],
    )

    assert template.execution_mode == "pipeline"
    assert [step.step_key for step in repository.list_task_template_pipeline_steps(template.id)] == [
        "workflow_a",
        "workflow_b",
    ]

    task, _ = repository.create_task_from_template(
        template_id=template.id,
        description="Run template pipeline",
    )
    detail = repository.get_task_detail(task.id)

    assert detail is not None
    assert detail.task.project_id == project.id
    assert detail.task.workflow_definition_id is None
    assert [step.step_key for step in detail.pipeline_steps] == ["workflow_a", "workflow_b"]


def test_repository_rejects_disabled_task_template(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Disabled Templates", "/repo/disabled-templates")
    template = repository.create_task_template(
        project_id=project.id,
        name="Disabled",
        workflow_id="default_builtin",
        enabled=False,
    )

    with pytest.raises(ValueError, match="Task template is disabled"):
        repository.create_task_from_template(template_id=template.id, description="Should not run")


def test_repository_updates_task_template(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Update Templates", "/repo/update-templates")
    template = repository.create_task_template(
        project_id=project.id,
        name="Original",
        workflow_id="default_builtin",
    )

    updated = repository.update_task_template(
        template.id,
        name="Updated",
        enabled=False,
        title_template="{description_summary}",
    )

    assert updated is not None
    assert updated.name == "Updated"
    assert updated.enabled is False
    assert updated.title_template == "{description_summary}"
    assert repository.delete_task_template(template.id) is True
    assert repository.get_task_template(template.id) is None


def test_repository_deletes_created_task_and_related_rows(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline cleanup",
        "Delete unstarted pipeline task",
        pipeline_steps=[
            {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
            {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "default_builtin"},
        ],
    )
    repository.create_artifact(task.id, "EXPLORE_REPORT", "Explore report", {"summary": "draft"})

    assert repository.get_task_detail(task.id) is not None
    assert [step.step_key for step in repository.list_task_pipeline_steps(task.id)] == [
        "workflow_a",
        "workflow_b",
    ]

    repository.delete_task(task.id)

    assert repository.get_task(task.id) is None
    assert repository.get_task_detail(task.id) is None
    assert repository.list_task_pipeline_steps(task.id) == []
    with open_connection(sqlite_path) as connection:
        task_event_count = connection.execute(
            "SELECT COUNT(*) AS count FROM task_events WHERE task_id = ?",
            (task.id,),
        ).fetchone()["count"]
        artifact_count = connection.execute(
            "SELECT COUNT(*) AS count FROM artifacts WHERE task_id = ?",
            (task.id,),
        ).fetchone()["count"]
    assert task_event_count == 0
    assert artifact_count == 0


def test_repository_delete_task_rejects_started_task(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Started", "Keep execution history")
    repository.set_workflow_metadata(
        task.id,
        workflow_id=f"task-{task.id}",
        workflow_run_id="run-1",
        status=TASK_STATUS_RUNNING,
    )

    with pytest.raises(TaskDeleteConflictError, match="Only CREATED tasks"):
        repository.delete_task(task.id)

    assert repository.get_task(task.id) is not None


def test_repository_delete_task_rejects_existing_workflow_run(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Workflow run", "Keep workflow run")
    repository.create_workflow_run(task_id=task.id, status="RUNNING")

    with pytest.raises(TaskDeleteConflictError, match="Only CREATED tasks"):
        repository.delete_task(task.id)

    assert repository.get_task(task.id) is not None


def test_repository_delete_task_missing_raises_not_found(sqlite_path):
    repository = TaskRepository(sqlite_path)

    with pytest.raises(TaskNotFoundError, match="Task not found"):
        repository.delete_task("missing")


def test_repository_cancel_task_marks_task_workflow_run_and_backlog_cancelled(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Running", "Cancel running task")
    item = repository.create_backlog_item(
        project_id=task.project_id,
        title="Running",
        description="Cancel running task",
        source_type="manual",
        source_id="cancel-task",
    )
    workflow_run = repository.create_workflow_run(
        task_id=task.id,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="run-1",
        status=WORKFLOW_RUN_RUNNING,
    )
    repository.mark_backlog_item_queued(
        item.id,
        task_id=task.id,
        workflow_id=f"task-{task.id}",
        workflow_run_id="run-1",
    )
    repository.update_task_status(task.id, TASK_STATUS_RUNNING)

    updated = repository.cancel_task(task.id, reason="operator stopped it", source="test")

    assert updated is not None
    assert updated.status == TASK_STATUS_CANCELLED
    updated_run = repository.get_workflow_run(workflow_run.id)
    assert updated_run is not None
    assert updated_run.status == WORKFLOW_RUN_CANCELLED
    assert updated_run.completed_at is not None
    updated_item = repository.get_backlog_item(item.id)
    assert updated_item is not None
    assert updated_item.status == BACKLOG_STATUS_CANCELLED
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.events[-1].type == "TASK_CANCELLED"
    assert detail.events[-1].payload["reason"] == "operator stopped it"


def test_repository_cancel_task_does_not_overwrite_succeeded_task(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Done", "Do not cancel succeeded task")
    repository.update_task_status(task.id, TASK_STATUS_SUCCEEDED)

    updated = repository.cancel_task(task.id, reason="too late")

    assert updated is not None
    assert updated.status == TASK_STATUS_SUCCEEDED


def test_repository_delete_task_nulls_automation_decision_task_reference(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Automation cleanup", "/repo/automation-cleanup")
    task = repository.create_task("Automation task", "Clear automation reference", project_id=project.id)
    decision = repository.record_automation_decision(
        project_id=project.id,
        candidate_id="candidate-1",
        mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
        decision=AUTOMATION_DECISION_WOULD_RUN,
        would_run=True,
        risk_level="LOW",
        idempotency_key="decision:delete-task",
    )
    repository.mark_automation_decision_execution_started(
        decision.id,
        task_id=task.id,
        workflow_id=f"task-{task.id}",
    )

    repository.delete_task(task.id)

    decisions = repository.list_automation_decisions(project_id=project.id)
    assert len(decisions) == 1
    assert decisions[0].id == decision.id
    assert decisions[0].task_id is None


def test_repository_deletes_unmaterialized_work_item_and_owned_rows(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_require")
    project = repository.create_project("Delete WorkItem", "/repo/delete-work-item")
    work_item = repository.create_work_item(project_id=project.id, title="Delete draft plan")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)

    repository.delete_work_item(work_item.id)

    assert repository.get_work_item(work_item.id) is None
    with open_connection(sqlite_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM work_item_plans WHERE work_item_id = ?",
            (work_item.id,),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM work_item_plan_steps WHERE plan_id = ?",
            (detail.plan.id,),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM planning_approval_records WHERE work_item_id = ?",
            (work_item.id,),
        ).fetchone()[0] == 0



def test_repository_delete_work_item_rejects_active_status(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Delete active", "/repo/delete-active")
    for active_status in (WORK_ITEM_STATUS_MATERIALIZING, WORK_ITEM_STATUS_RUNNING, WORK_ITEM_STATUS_WAITING):
        work_item = repository.create_work_item(project_id=project.id, title=f"Active {active_status}")
        repository.update_work_item_status(work_item.id, active_status)

        with pytest.raises(WorkItemDeleteConflictError, match="Active work items cannot be deleted"):
            repository.delete_work_item(work_item.id)

        assert repository.get_work_item(work_item.id) is not None



def test_repository_delete_work_item_rejects_materialized_task_links(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Delete linked", "/repo/delete-linked")
    work_item = repository.create_work_item(project_id=project.id, title="Linked WorkItem")
    detail = repository.generate_work_item_plan(
        work_item.id,
        runtime=MockAgentRuntime(complexity=_complexity("S"), plan=_concrete_work_item_plan(_complexity("S"))),
    )
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    result = repository.materialize_work_item_plan(work_item.id, approved.plan.id, mode="single_pipeline_task")
    repository.update_work_item_status(work_item.id, WORK_ITEM_STATUS_COMPLETED)

    with pytest.raises(WorkItemDeleteConflictError, match="materialized tasks"):
        repository.delete_work_item(work_item.id)

    assert repository.get_work_item(work_item.id) is not None
    assert repository.get_task(result.task_id) is not None



def test_repository_delete_work_item_missing_raises_not_found(sqlite_path):
    repository = TaskRepository(sqlite_path)

    with pytest.raises(WorkItemNotFoundError):
        repository.delete_work_item("missing-work-item")



def test_repository_creates_distinct_workflow_runs_for_pipeline_steps(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Run three workflows",
        pipeline_steps=[
            {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
            {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "default_builtin"},
            {"step_key": "workflow_c", "step_name": "Workflow C", "workflow_id": "default_builtin"},
        ],
    )

    first = repository.create_workflow_run_for_task_step(task_id=task.id, step_order=1, status="RUNNING")
    second = repository.create_workflow_run_for_task_step(task_id=task.id, step_order=2, status="RUNNING")

    assert first.id != second.id
    assert first.pipeline_step_order == 1
    assert first.pipeline_step_key == "workflow_a"
    assert second.pipeline_step_order == 2
    assert second.pipeline_step_key == "workflow_b"
    assert [run.id for run in repository.list_workflow_runs_for_task(task.id)] == [first.id, second.id]


def test_repository_scopes_pipeline_workflow_runs_to_temporal_attempt(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline retry",
        "Run workflow again",
        pipeline_steps=[
            {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
        ],
    )

    first_attempt = repository.create_workflow_run_for_task_step(
        task_id=task.id,
        step_order=1,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="run-1",
        status=WORKFLOW_RUN_RUNNING,
    )
    same_attempt = repository.create_workflow_run_for_task_step(
        task_id=task.id,
        step_order=1,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="run-1",
        status=WORKFLOW_RUN_RUNNING,
    )
    repository.fail_workflow_run(first_attempt.id, {"reason": "failed"})

    second_attempt = repository.create_workflow_run_for_task_step(
        task_id=task.id,
        step_order=1,
        temporal_workflow_id=f"task-{task.id}",
        temporal_run_id="run-2",
        status=WORKFLOW_RUN_RUNNING,
    )

    assert same_attempt.id == first_attempt.id
    assert second_attempt.id != first_attempt.id
    assert second_attempt.temporal_run_id == "run-2"


def test_task_detail_includes_workflow_node_runs(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Node output", "Show node output")
    workflow_run = repository.create_workflow_run(task_id=task.id, status="RUNNING")

    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="implement",
        node_type="builtin:write_files",
        config={"path": "README.md"},
        input={"request": "update docs"},
    )
    completed = repository.complete_workflow_node_run(
        workflow_run.id,
        "implement",
        output={"summary": "wrote README", "files": ["README.md"]},
    )
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="verify",
        node_type="builtin:run_command",
    )
    failed = repository.fail_workflow_node_run(
        workflow_run.id,
        "verify",
        error={"error_type": "RuntimeError", "error": "tests failed"},
    )

    detail = repository.get_task_detail(task.id)

    assert detail is not None
    assert [node_run.node_id for node_run in detail.workflow_node_runs] == ["implement", "verify"]
    assert detail.workflow_node_runs[0].workflow_run_id == workflow_run.id
    assert detail.workflow_node_runs[0].config == {"path": "README.md"}
    assert detail.workflow_node_runs[0].input == {"request": "update docs"}
    assert detail.workflow_node_runs[0].output == completed.output
    assert detail.workflow_node_runs[1].error == failed.error


def test_fail_running_workflow_node_runs_marks_only_running_nodes(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Node timeout", "Timeout running nodes")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)

    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="implement",
        node_type="builtin:agent_implement_in_worktree",
    )
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="verify",
        node_type="builtin:run_verify",
    )
    repository.complete_workflow_node_run(
        workflow_run.id,
        "verify",
        output={"summary": "ok"},
    )

    updated = repository.fail_running_workflow_node_runs(
        workflow_run.id,
        error={"error_type": "TemporalActivityTimeout", "error": "timed out"},
    )

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert [(row.node_id, row.status) for row in updated] == [("implement", "FAILED")]
    node_runs = {row.node_id: row for row in detail.workflow_node_runs}
    assert node_runs["implement"].status == "FAILED"
    assert node_runs["implement"].error == {
        "error_type": "TemporalActivityTimeout",
        "error": "timed out",
    }
    assert node_runs["verify"].status == NODE_RUN_SUCCEEDED
    assert node_runs["verify"].output == {"summary": "ok"}


def test_fail_running_workflow_node_runs_is_idempotent(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Node timeout", "Timeout running nodes")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="implement",
        node_type="builtin:agent_implement_in_worktree",
    )

    first = repository.fail_running_workflow_node_runs(
        workflow_run.id,
        error={"error_type": "TemporalActivityTimeout", "error": "timed out"},
    )
    second = repository.fail_running_workflow_node_runs(
        workflow_run.id,
        error={"error_type": "Other", "error": "different"},
    )

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert [row.node_id for row in first] == ["implement"]
    assert second == []
    assert detail.workflow_node_runs[0].error == {
        "error_type": "TemporalActivityTimeout",
        "error": "timed out",
    }


def test_init_db_backfills_legacy_tasks_to_default_project(tmp_path):
    path = tmp_path / "legacy.db"
    with open_connection(str(path)) as connection:
        connection.execute(
            """
            CREATE TABLE tasks (
              id TEXT PRIMARY KEY,
              title TEXT NOT NULL,
              description TEXT NOT NULL,
              status TEXT NOT NULL,
              workflow_id TEXT,
              workflow_run_id TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO tasks (id, title, description, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "task-1",
                "Legacy",
                "Old row",
                "CREATED",
                "2026-07-09T18:00:00+08:00",
                "2026-07-09T18:00:00+08:00",
            ),
        )

    init_db(str(path))
    init_db(str(path))

    repository = TaskRepository(str(path))
    task = repository.get_task("task-1")
    assert task is not None
    assert task.project_id == DEFAULT_PROJECT_ID
    assert repository.get_project(DEFAULT_PROJECT_ID) is not None


def test_init_db_backfills_workflow_display_columns(tmp_path):
    path = tmp_path / "legacy_workflow_display.db"
    with open_connection(str(path)) as connection:
        connection.execute(
            """
            CREATE TABLE workflow_definitions (
              id TEXT NOT NULL,
              version TEXT NOT NULL,
              name TEXT NOT NULL,
              description TEXT,
              yaml_text TEXT NOT NULL,
              normalized_json TEXT NOT NULL,
              sha256 TEXT NOT NULL,
              is_active INTEGER NOT NULL DEFAULT 0,
              is_builtin INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (id, version)
            )
            """
        )
        connection.execute(
            """
            INSERT INTO workflow_definitions (
              id, version, name, yaml_text, normalized_json, sha256, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy_workflow",
                "1",
                "Legacy workflow",
                "{}",
                "{}",
                "sha256:legacy",
                "2026-07-09T18:00:00+08:00",
                "2026-07-09T18:00:00+08:00",
            ),
        )

    init_db(str(path))
    init_db(str(path))

    repository = TaskRepository(str(path))
    legacy = repository.get_workflow_definition("legacy_workflow", 1)
    assert legacy is not None
    assert legacy.category == "default"
    assert legacy.pinned is False


def test_init_db_removes_workflow_run_definition_foreign_key(tmp_path):
    path = tmp_path / "legacy_workflow_runs.db"
    with open_connection(str(path)) as connection:
        connection.execute(
            """
            CREATE TABLE tasks (
              id TEXT PRIMARY KEY,
              title TEXT NOT NULL,
              description TEXT NOT NULL,
              status TEXT NOT NULL,
              workflow_id TEXT,
              workflow_run_id TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE workflow_definitions (
              id TEXT NOT NULL,
              version TEXT NOT NULL,
              name TEXT NOT NULL,
              description TEXT,
              yaml_text TEXT NOT NULL,
              normalized_json TEXT NOT NULL,
              sha256 TEXT NOT NULL,
              is_active INTEGER NOT NULL DEFAULT 0,
              is_builtin INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (id, version)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE workflow_runs (
              id TEXT PRIMARY KEY,
              task_id TEXT NOT NULL,
              workflow_id TEXT NOT NULL,
              workflow_version TEXT NOT NULL,
              workflow_sha256 TEXT NOT NULL,
              temporal_workflow_id TEXT,
              temporal_run_id TEXT,
              status TEXT NOT NULL,
              input_json TEXT,
              output_json TEXT,
              error_json TEXT,
              started_at TEXT,
              completed_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
              FOREIGN KEY(workflow_id, workflow_version)
                REFERENCES workflow_definitions(id, version)
            )
            """
        )
        connection.execute(
            """
            INSERT INTO tasks (id, title, description, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "task-1",
                "Legacy",
                "Old row",
                "CREATED",
                "2026-07-09T18:00:00+08:00",
                "2026-07-09T18:00:00+08:00",
            ),
        )
        connection.execute(
            """
            INSERT INTO workflow_definitions (
              id,
              version,
              name,
              yaml_text,
              normalized_json,
              sha256,
              created_at,
              updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy_workflow",
                "1",
                "Legacy workflow",
                "{}",
                "{}",
                "sha256:legacy",
                "2026-07-09T18:00:00+08:00",
                "2026-07-09T18:00:00+08:00",
            ),
        )
        connection.execute(
            """
            INSERT INTO workflow_runs (
              id,
              task_id,
              workflow_id,
              workflow_version,
              workflow_sha256,
              status,
              created_at,
              updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "run-1",
                "task-1",
                "legacy_workflow",
                "1",
                "sha256:legacy",
                "SUCCEEDED",
                "2026-07-09T18:00:00+08:00",
                "2026-07-09T18:00:00+08:00",
            ),
        )

    init_db(str(path))
    init_db(str(path))

    with open_connection(str(path)) as connection:
        foreign_keys = connection.execute("PRAGMA foreign_key_list(workflow_runs)").fetchall()
        assert {foreign_key["table"] for foreign_key in foreign_keys} == {"tasks"}
    repository = TaskRepository(str(path))
    repository.delete_workflow_definition_family("legacy_workflow")
    assert repository.get_workflow_run("run-1") is not None



def test_init_db_removes_integration_task_foreign_keys(tmp_path):
    path = tmp_path / "legacy_integration_task_foreign_keys.db"
    timestamp = "2026-07-09T18:00:00+08:00"
    with open_connection(str(path)) as connection:
        connection.execute(
            """
            CREATE TABLE projects (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              repo_path TEXT NOT NULL,
              description TEXT,
              default_branch TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE tasks (
              id TEXT PRIMARY KEY,
              project_id TEXT,
              title TEXT NOT NULL,
              description TEXT NOT NULL,
              status TEXT NOT NULL,
              workflow_id TEXT,
              workflow_run_id TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE work_items (
              id TEXT PRIMARY KEY,
              project_id TEXT NOT NULL,
              title TEXT NOT NULL,
              status TEXT NOT NULL,
              current_plan_id TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE work_item_plans (
              id TEXT PRIMARY KEY,
              work_item_id TEXT NOT NULL,
              version INTEGER NOT NULL,
              status TEXT NOT NULL,
              requirement_summary TEXT NOT NULL,
              complexity_size TEXT NOT NULL,
              complexity_score INTEGER NOT NULL,
              complexity_json TEXT NOT NULL,
              decomposition_strategy TEXT NOT NULL,
              open_questions_json TEXT NOT NULL,
              risks_json TEXT NOT NULL,
              human_gates_json TEXT NOT NULL,
              raw_plan_json TEXT NOT NULL,
              validation_status TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE work_item_patch_sets (
              id TEXT PRIMARY KEY,
              work_item_id TEXT NOT NULL,
              plan_id TEXT NOT NULL,
              work_package_id TEXT NOT NULL,
              producing_task_id TEXT NOT NULL,
              base_commit TEXT NOT NULL,
              status TEXT NOT NULL,
              affected_paths_json TEXT NOT NULL,
              added_tests_json TEXT NOT NULL,
              verification_commands_json TEXT NOT NULL,
              verification_result_json TEXT NOT NULL,
              assumptions_json TEXT NOT NULL,
              integration_notes TEXT NOT NULL,
              risk_level TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
              FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
              FOREIGN KEY(producing_task_id) REFERENCES tasks(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE work_item_patch_apply_attempts (
              id TEXT PRIMARY KEY,
              patch_set_id TEXT NOT NULL,
              integration_task_id TEXT NOT NULL,
              target_commit_before TEXT NOT NULL,
              target_commit_after TEXT,
              status TEXT NOT NULL,
              conflict_files_json TEXT NOT NULL,
              test_commands_json TEXT NOT NULL,
              test_result_json TEXT NOT NULL,
              error_json TEXT,
              created_at TEXT NOT NULL,
              FOREIGN KEY(patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE CASCADE,
              FOREIGN KEY(integration_task_id) REFERENCES tasks(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE work_item_integration_runs (
              id TEXT PRIMARY KEY,
              project_id TEXT NOT NULL,
              work_item_id TEXT NOT NULL,
              plan_id TEXT NOT NULL,
              workflow_id TEXT,
              workflow_run_id TEXT,
              attempt INTEGER NOT NULL DEFAULT 1,
              status TEXT NOT NULL,
              integration_task_id TEXT NOT NULL,
              applied_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
              blocked_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
              repair_package_ids_json TEXT NOT NULL DEFAULT '[]',
              delivery_allowed INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
              FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
              FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
              FOREIGN KEY(integration_task_id) REFERENCES tasks(id) ON DELETE SET NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE work_item_integration_verifications (
              id TEXT PRIMARY KEY,
              integration_run_id TEXT NOT NULL,
              work_item_id TEXT NOT NULL,
              plan_id TEXT NOT NULL,
              integration_task_id TEXT NOT NULL,
              status TEXT NOT NULL,
              commands_json TEXT NOT NULL DEFAULT '[]',
              result_json TEXT NOT NULL DEFAULT '{}',
              delivery_allowed INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              FOREIGN KEY(integration_run_id) REFERENCES work_item_integration_runs(id) ON DELETE CASCADE,
              FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
              FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
              FOREIGN KEY(integration_task_id) REFERENCES tasks(id) ON DELETE SET NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO projects (id, name, repo_path, default_branch, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("project-1", "Project", "/repo", "main", timestamp, timestamp),
        )
        connection.execute(
            "INSERT INTO tasks (id, project_id, title, description, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("task-1", "project-1", "Task", "Task", "SUCCEEDED", timestamp, timestamp),
        )
        connection.execute(
            "INSERT INTO work_items (id, project_id, title, status, current_plan_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("work-1", "project-1", "Work", "running", "plan-1", timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO work_item_plans (
              id, work_item_id, version, status, requirement_summary, complexity_size,
              complexity_score, complexity_json, decomposition_strategy, open_questions_json,
              risks_json, human_gates_json, raw_plan_json, validation_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("plan-1", "work-1", 1, "approved", "summary", "S", 1, "{}", "linear", "[]", "[]", "[]", "{}", "valid", timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO work_item_patch_sets (
              id, work_item_id, plan_id, work_package_id, producing_task_id, base_commit,
              status, affected_paths_json, added_tests_json, verification_commands_json,
              verification_result_json, assumptions_json, integration_notes, risk_level, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("patch-1", "work-1", "plan-1", "pkg-1", "task-1", "base", "pending", "[]", "[]", "[]", "{}", "[]", "notes", "medium", timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO work_item_integration_runs (
              id, project_id, work_item_id, plan_id, attempt, status, integration_task_id,
              created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("run-1", "project-1", "work-1", "plan-1", 1, "running", "task-1", timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO work_item_patch_apply_attempts (
              id, patch_set_id, integration_task_id, target_commit_before, status,
              conflict_files_json, test_commands_json, test_result_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("attempt-1", "patch-1", "task-1", "base", "applied", "[]", "[]", "{}", timestamp),
        )
        connection.execute(
            """
            INSERT INTO work_item_integration_verifications (
              id, integration_run_id, work_item_id, plan_id, integration_task_id, status,
              commands_json, result_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("verification-1", "run-1", "work-1", "plan-1", "task-1", "passed", "[]", "{}", timestamp),
        )

    init_db(str(path))
    init_db(str(path))

    with open_connection(str(path)) as connection:
        for table_name in (
            "work_item_patch_apply_attempts",
            "work_item_integration_runs",
            "work_item_integration_verifications",
        ):
            foreign_keys = connection.execute(f"PRAGMA foreign_key_list({table_name})").fetchall()
            assert not any(
                foreign_key["from"] == "integration_task_id" and foreign_key["table"] == "tasks"
                for foreign_key in foreign_keys
            )
        connection.execute(
            "UPDATE work_item_integration_runs SET integration_task_id = ? WHERE id = ?",
            ("integration-work-1-plan-1-1", "run-1"),
        )
        connection.execute(
            "UPDATE work_item_integration_verifications SET integration_task_id = ? WHERE id = ?",
            ("integration-work-1-plan-1-1", "verification-1"),
        )
        connection.execute(
            """
            INSERT INTO work_item_patch_apply_attempts (
              id, patch_set_id, integration_task_id, target_commit_before, status,
              conflict_files_json, test_commands_json, test_result_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("attempt-2", "patch-1", "integration-work-1-plan-1-1", "base", "applied", "[]", "[]", "{}", timestamp),
        )



def test_repository_formats_stored_timestamps_for_display(sqlite_path):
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
    assert normalized.created_at == "2026/7/9 23:20:08"
    assert normalized.updated_at == "2026/7/9 23:20:09"


def test_repository_formats_sqlite_timestamps_for_display(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Legacy", "Normalize SQLite timestamps")

    with open_connection(sqlite_path) as connection:
        connection.execute(
            """
            UPDATE tasks
            SET created_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                "2026-07-09 15:20:08",
                "2026-07-09 15:20:09",
                task.id,
            ),
        )

    normalized = repository.get_task(task.id)

    assert normalized is not None
    assert normalized.created_at == "2026/7/9 15:20:08"
    assert normalized.updated_at == "2026/7/9 15:20:09"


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


def test_repository_get_latest_artifact_for_task(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Read latest report")
    repository.create_artifact(task.id, "DELIVERY_REPORT", "Old report", {"summary": "old"})
    latest = repository.create_artifact(task.id, "DELIVERY_REPORT", "New report", {"summary": "new"})

    assert repository.get_latest_artifact_for_task(task.id, "DELIVERY_REPORT") == latest
    assert repository.get_latest_artifact_for_task(task.id, "PR_RESULT") is None



def test_repository_lists_artifacts_for_workflow_runs_in_requested_order(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Run three workflows",
        pipeline_steps=[
            {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "default_builtin"},
            {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "default_builtin"},
            {"step_key": "workflow_c", "step_name": "Workflow C", "workflow_id": "default_builtin"},
        ],
    )
    first = repository.create_workflow_run_for_task_step(task_id=task.id, step_order=1)
    second = repository.create_workflow_run_for_task_step(task_id=task.id, step_order=2)
    first_artifact = repository.create_artifact(
        task.id,
        "REQUIREMENT_PACKAGE",
        "Requirement package",
        {"summary": "first"},
        workflow_run_id=first.id,
    )
    second_artifact = repository.create_artifact(
        task.id,
        "WORKTREE_CREATED",
        "Worktree created",
        {"summary": "second"},
        workflow_run_id=second.id,
    )

    artifacts = repository.list_artifacts_for_workflow_runs([second.id, first.id])

    assert [artifact.id for artifact in artifacts] == [second_artifact.id, first_artifact.id]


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


def test_repository_creates_and_claims_backlog_items_idempotently(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Backlog", "/repo/backlog")

    first = repository.create_backlog_item(
        project_id=project.id,
        title="Fix lint",
        description="Run lint and fix issues",
        source_type="manual",
        source_id="lint",
        idempotency_key="manual:lint",
        priority=1,
    )
    second = repository.create_backlog_item(
        project_id=project.id,
        title="Fix lint again",
        description="Duplicate",
        source_type="manual",
        source_id="lint",
        idempotency_key="manual:lint",
        priority=5,
    )

    assert second.id == first.id
    assert second.title == "Fix lint"
    listed = repository.list_backlog_items(project_id=project.id)
    assert [item.id for item in listed] == [first.id]

    claimed = repository.claim_next_backlog_item(project_id=project.id, claimed_by="test")
    assert claimed is not None
    assert claimed.id == first.id
    assert claimed.status == BACKLOG_STATUS_CLAIMED
    assert claimed.claimed_by == "test"
    assert repository.claim_next_backlog_item(project_id=project.id, claimed_by="test") is None


def test_repository_claims_highest_priority_backlog_item_first(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Backlog", "/repo/backlog")
    low = repository.create_backlog_item(
        project_id=project.id,
        title="Low",
        description="Low priority",
        source_type="manual",
        source_id="low",
        priority=1,
    )
    high = repository.create_backlog_item(
        project_id=project.id,
        title="High",
        description="High priority",
        source_type="manual",
        source_id="high",
        priority=10,
    )

    claimed = repository.claim_next_backlog_item(project_id=project.id, claimed_by="test")

    assert claimed is not None
    assert claimed.id == high.id
    pending = repository.list_backlog_items(project_id=project.id, status=BACKLOG_STATUS_PENDING)
    assert [item.id for item in pending] == [low.id]


def test_repository_records_scheduler_firing_once_per_window(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Backlog", "/repo/backlog")
    rule = repository.create_automation_rule(
        project_id=project.id,
        name="Health scan",
        source_type="code-health",
        payload={"title": "Scan", "description": "Run scan"},
    )

    first = repository.create_scheduler_firing(
        project_id=project.id,
        rule_id=rule.id,
        trigger_type="manual",
        window_start="2026-07-11T10:00:00+08:00",
    )
    second = repository.create_scheduler_firing(
        project_id=project.id,
        rule_id=rule.id,
        trigger_type="manual",
        window_start="2026-07-11T10:00:00+08:00",
    )

    assert second.id == first.id
    assert second.status == SCHEDULER_FIRING_RUNNING


def test_repository_links_scheduler_firing_to_started_backlog_task(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Backlog", "/repo/backlog")
    rule = repository.create_automation_rule(
        project_id=project.id,
        name="Health scan",
        source_type="code-health",
    )
    firing = repository.create_scheduler_firing(
        project_id=project.id,
        rule_id=rule.id,
        trigger_type="manual",
        window_start="2026-07-11T10:00:00+08:00",
    )
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Scan",
        description="Run scan",
        source_type="code-health",
        source_id="health",
        rule_id=rule.id,
        window_start="2026-07-11T10:00:00+08:00",
    )
    task = repository.create_task("Scan", "Run scan", project_id=project.id)
    repository.update_scheduler_firing(
        firing.id,
        status=SCHEDULER_FIRING_RUNNING,
        backlog_item_id=item.id,
    )

    linked = repository.update_scheduler_firing_for_backlog_item(
        item.id,
        task_id=task.id,
        workflow_id=f"task-{task.id}",
        workflow_run_id="run-id",
    )
    fetched = repository.get_scheduler_firing(firing.id)

    assert linked is not None
    assert fetched is not None
    assert fetched.backlog_item_id == item.id
    assert fetched.task_id == task.id
    assert fetched.workflow_id == f"task-{task.id}"
    assert fetched.workflow_run_id == "run-id"


def test_repository_marks_backlog_terminal_states_for_task(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Backlog", "/repo/backlog")
    task = repository.create_task("Demo", "Run", project_id=project.id)
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Demo",
        description="Run",
        source_type="manual",
        source_id="demo",
    )
    repository.mark_backlog_item_queued(item.id, task_id=task.id, workflow_id=f"task-{task.id}")

    running = repository.mark_backlog_item_running_for_task(task.id)
    completed = repository.complete_backlog_item_for_task(task.id, result_summary="done")
    failed_after_terminal = repository.fail_backlog_item_for_task(task.id, reason="late failure")

    assert running is not None
    assert running.status == "RUNNING"
    assert completed is not None
    assert completed.status == BACKLOG_STATUS_SUCCEEDED
    assert completed.result_summary == "done"
    assert failed_after_terminal is not None
    assert failed_after_terminal.status == BACKLOG_STATUS_SUCCEEDED
    assert repository.fail_backlog_item_for_task("missing", reason="no-op") is None


def test_repository_can_fail_claimed_backlog_item(sqlite_path):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project("Backlog", "/repo/backlog")
    item = repository.create_backlog_item(
        project_id=project.id,
        title="Demo",
        description="Run",
        source_type="manual",
        source_id="demo",
    )

    failed = repository.fail_backlog_item(item.id, reason="boom")

    assert failed is not None
    assert failed.status == BACKLOG_STATUS_FAILED
    assert failed.error == {"reason": "boom"}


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
    assert updated.last_seen_at == "2026/7/9 18:00:05"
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


def test_repository_seeds_builtin_workflow_definitions(sqlite_path):
    repository = TaskRepository(sqlite_path)

    first = repository.ensure_builtin_workflow_definitions()
    second = repository.ensure_builtin_workflow_definitions()

    assert {definition.id for definition in first} == {
        "agent_implement",
        "agent_implementation",
        "agent_implement_preview",
        "ci_test",
        "code_quality_check",
        "default_builtin",
        "delivery_report",
        "dependency_update",
        "deploy",
        "docs_publish",
        "infra_plan_apply",
        "development_implementation",
        "implementation_planning",
        "integration_merge",
        "diff_review_with_human_gate",
        "issue_triage",
        "one_sentence_to_product",
        "pr_delivery",
        "pr_review",
        "release",
        "real_agent_execution",
        "requirement_analysis_delivery",
        "requirement_analysis_with_human_gate",
        "requirement_breakdown",
        "scheduled_maintenance",
        "security_scan",
        "static_file_generation",
        "verification_autofix",
    }
    assert [(definition.id, definition.version) for definition in second] == [
        (definition.id, definition.version) for definition in first
    ]
    default = repository.get_active_workflow_definition("default_builtin")
    assert default is not None
    assert default.version == "1"
    assert default.is_active is True
    assert default.is_builtin is True
    assert default.category == "default"
    assert default.pinned is False
    assert all(definition.is_builtin is True for definition in first)
    by_id = {definition.id: definition for definition in first}
    assert by_id["one_sentence_to_product"].category == "engineering"
    assert by_id["one_sentence_to_product"].pinned is True
    engineering_ids = {
        "one_sentence_to_product",
        "requirement_breakdown",
        "requirement_analysis_with_human_gate",
        "requirement_analysis_delivery",
        "implementation_planning",
        "agent_implementation",
        "development_implementation",
        "integration_merge",
        "diff_review_with_human_gate",
        "pr_delivery",
        "delivery_report",
        "real_agent_execution",
        "verification_autofix",
    }
    assert all(
        definition.category == "engineering"
        for definition in first
        if definition.id in engineering_ids
    )
    assert all(definition.category == "default" for definition in first if definition.id not in engineering_ids)
    assert all(definition.pinned is True for definition in first if definition.id in engineering_ids)
    assert all(definition.pinned is False for definition in first if definition.id not in engineering_ids)


def test_repository_persists_and_updates_workflow_display_metadata(sqlite_path):
    repository = TaskRepository(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    display_yaml_text = yaml_text.replace(
        "  name: 默认任务流程",
        "  name: 默认任务流程\n  category: engineering\n  pinned: true",
        1,
    )

    created = repository.create_workflow_definition(display_yaml_text)
    original_sha = created.sha256
    updated = repository.update_workflow_display_metadata(
        created.id,
        created.version,
        category="release",
        pinned=False,
    )

    assert created.category == "engineering"
    assert created.pinned is True
    assert updated.category == "release"
    assert updated.pinned is False
    assert updated.sha256 == original_sha
    assert repository.get_workflow_definition(created.id, created.version) == updated


def test_repository_lists_pinned_workflows_first(sqlite_path):
    repository = TaskRepository(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    first_yaml = yaml_text.replace("id: default_builtin", "id: z_workflow", 1).replace(
        "name: 默认任务流程",
        "name: Z Workflow",
        1,
    )
    pinned_yaml = yaml_text.replace("id: default_builtin", "id: a_workflow", 1).replace(
        "name: 默认任务流程",
        "name: A Workflow",
        1,
    )

    repository.create_workflow_definition(first_yaml)
    pinned = repository.create_workflow_definition(pinned_yaml)
    repository.update_workflow_display_metadata(pinned.id, pinned.version, pinned=True)

    definitions = repository.list_workflow_definitions(limit=10)
    assert definitions[0].id == "a_workflow"
    assert definitions[0].pinned is True


def test_repository_rejects_mutating_existing_workflow_version(sqlite_path):
    repository = TaskRepository(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    repository.create_workflow_definition(yaml_text)

    changed = yaml_text.replace("默认任务流程", "Changed workflow")

    try:
        repository.create_workflow_definition(changed)
    except WorkflowDefinitionConflictError as exc:
        assert "different content" in str(exc)
    else:
        raise AssertionError("Expected immutable workflow definition conflict")


def test_repository_refreshes_changed_builtin_workflow_definition(sqlite_path, monkeypatch, tmp_path):
    first_yaml = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    workflow_path = tmp_path / "default_builtin_v1.yaml"
    workflow_path.write_text(first_yaml, encoding="utf-8")
    monkeypatch.setattr("app.db.repository.BUILTIN_WORKFLOW_PATHS", (workflow_path,))
    repository = TaskRepository(sqlite_path)

    created = repository.ensure_builtin_workflow_definitions()[0]
    changed_yaml = first_yaml.replace(
        "  name: 默认任务流程",
        "  name: 默认任务流程\n  description: Updated builtin workflow",
        1,
    )
    workflow_path.write_text(changed_yaml, encoding="utf-8")

    refreshed = repository.ensure_builtin_workflow_definitions()[0]

    assert refreshed.id == created.id
    assert refreshed.version == created.version
    assert refreshed.sha256 != created.sha256
    assert refreshed.description == "Updated builtin workflow"
    assert refreshed.is_builtin is True
    assert refreshed.is_active is True
    assert repository.get_workflow_definition(created.id, created.version) == refreshed


def test_repository_does_not_refresh_non_builtin_workflow_definition(sqlite_path, monkeypatch, tmp_path):
    first_yaml = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    workflow_path = tmp_path / "default_builtin_v1.yaml"
    workflow_path.write_text(first_yaml, encoding="utf-8")
    monkeypatch.setattr("app.db.repository.BUILTIN_WORKFLOW_PATHS", (workflow_path,))
    repository = TaskRepository(sqlite_path)
    repository.create_workflow_definition(first_yaml)
    workflow_path.write_text(first_yaml.replace("默认任务流程", "Changed workflow"), encoding="utf-8")

    with pytest.raises(WorkflowDefinitionConflictError):
        repository.ensure_builtin_workflow_definitions()


def test_repository_publish_same_version_draft_bumps_version(sqlite_path):
    repository = TaskRepository(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8")
    repository.create_workflow_definition(yaml_text, is_active=True, is_builtin=True)
    changed_same_version = yaml_text.replace(
        "  version: 1",
        "  version: 1\n  description: Changed same-version workflow",
        1,
    ).replace(
        "name: 默认任务流程",
        "name: Renamed same-version workflow",
        1,
    )

    repository.save_workflow_draft("default_builtin", changed_same_version)
    published = repository.publish_workflow_draft("default_builtin")

    assert published.version == "2"
    assert published.name == "Renamed same-version workflow"
    assert published.description == "Changed same-version workflow"
    assert published.normalized_json["metadata"]["name"] == "Renamed same-version workflow"
    assert published.normalized_json["metadata"]["version"] == 2
    assert published.is_active is True
    assert repository.get_workflow_draft("default_builtin") is None
    assert repository.get_workflow_definition("default_builtin", 1).name == "默认任务流程"
    assert published.is_builtin is True


def test_repository_deletes_non_builtin_workflow_family_and_draft(sqlite_path):
    repository = TaskRepository(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8").replace(
        "id: default_builtin",
        "id: default_builtin_copy",
        1,
    ).replace(
        "name: 默认任务流程",
        "name: 默认任务流程 COPY",
        1,
    )
    repository.create_workflow_definition(yaml_text, is_active=True)
    repository.save_workflow_draft("default_builtin_copy", yaml_text)

    repository.delete_workflow_definition_family("default_builtin_copy")

    assert repository.list_workflow_definitions(workflow_id="default_builtin_copy") == []
    assert repository.get_workflow_draft("default_builtin_copy") is None


def test_repository_rejects_deleting_builtin_workflow(sqlite_path):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()

    with pytest.raises(WorkflowDefinitionDeleteForbiddenError):
        repository.delete_workflow_definition_family("default_builtin")

    assert repository.get_workflow_definition("default_builtin", 1) is not None


def test_repository_deletes_workflow_with_historical_runs(sqlite_path):
    repository = TaskRepository(sqlite_path)
    yaml_text = DEFAULT_WORKFLOW_PATH.read_text(encoding="utf-8").replace(
        "id: default_builtin",
        "id: default_builtin_copy",
        1,
    ).replace(
        "name: 默认任务流程",
        "name: 默认任务流程 COPY",
        1,
    )
    repository.create_workflow_definition(yaml_text, is_active=True)
    task = repository.create_task(
        "Copied workflow",
        "Run copied workflow",
        workflow_id="default_builtin_copy",
        workflow_version=1,
    )
    workflow_run = repository.create_workflow_run(task_id=task.id, input={"request": "demo"})

    repository.delete_workflow_definition_family("default_builtin_copy")

    assert repository.get_workflow_definition("default_builtin_copy", 1) is None
    historical_run = repository.get_workflow_run(workflow_run.id)
    assert historical_run is not None
    assert historical_run.workflow_id == "default_builtin_copy"
    assert historical_run.workflow_version == "1"


def test_repository_creates_task_with_selected_workflow_definition(sqlite_path):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()

    task = repository.create_task(
        "Static files",
        "Generate files",
        workflow_id="static_file_generation",
        workflow_version=1,
    )

    assert task.workflow_definition_id == "static_file_generation"
    assert task.workflow_definition_version == "1"
    assert task.workflow_definition_sha256.startswith("sha256:")
    assert task.workflow_id is None
    assert task.workflow_run_id is None


def test_repository_latest_workflow_run_uses_insertion_order_for_timestamp_ties(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run twice")
    first = repository.create_workflow_run(task_id=task.id)
    second = repository.create_workflow_run(task_id=task.id)

    with open_connection(sqlite_path) as connection:
        connection.execute(
            "UPDATE workflow_runs SET created_at = ? WHERE id IN (?, ?)",
            ("2026-08-12T10:00:00+08:00", first.id, second.id),
        )

    latest = repository.get_latest_workflow_run_for_task(task.id)
    assert latest is not None
    assert latest.id == second.id
    assert [run.id for run in repository.list_workflow_runs_for_task(task.id)] == [
        first.id,
        second.id,
    ]
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert [run.id for run in detail.workflow_runs] == [first.id, second.id]


def test_repository_records_workflow_run_and_node_run_lifecycle(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")

    workflow_run = repository.create_workflow_run(task_id=task.id, input={"request": "demo"})
    running_node = repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="intake",
        node_type="builtin:intake",
        config={},
    )
    completed_node = repository.complete_workflow_node_run(
        workflow_run.id,
        "intake",
        output={"summary": "done"},
    )
    completed_run = repository.complete_workflow_run(
        workflow_run.id,
        output={"artifact_count": 1},
    )

    assert workflow_run.workflow_id == "default_builtin"
    assert running_node.status == "RUNNING"
    assert completed_node is not None
    assert completed_node.status == NODE_RUN_SUCCEEDED
    assert completed_node.output == {"summary": "done"}
    assert completed_run is not None
    assert completed_run.status == WORKFLOW_RUN_SUCCEEDED
    assert completed_run.output == {"artifact_count": 1}


def test_repository_outbox_claim_includes_failed_but_respects_starting_lease(sqlite_path):
    repository = TaskRepository(sqlite_path)
    failed_task = repository.create_task("Failed", "Retry start")
    starting_task = repository.create_task("Starting", "Locked start")
    repository.prepare_task_start(
        failed_task.id,
        workflow_id=f"task-{failed_task.id}",
        task_queue="task-manager",
    )
    repository.prepare_task_start(
        starting_task.id,
        workflow_id=f"task-{starting_task.id}",
        task_queue="task-manager",
    )
    repository.fail_workflow_start_outbox(
        task_id=failed_task.id,
        reason="temporary outage",
        retry_later=True,
    )
    first_claim = repository.claim_workflow_start_outbox(claimed_by="first")
    second_claim = repository.claim_workflow_start_outbox(claimed_by="first")
    assert first_claim is not None
    assert second_claim is not None
    assert {first_claim.task_id, second_claim.task_id} == {failed_task.id, starting_task.id}
    claimed_failed = first_claim if first_claim.task_id == failed_task.id else second_claim
    claimed_pending = first_claim if first_claim.task_id == starting_task.id else second_claim
    repository.ack_workflow_start_outbox(
        task_id=claimed_failed.task_id,
        workflow_id=f"task-{claimed_failed.task_id}",
        workflow_run_id="failed-run-recovered",
    )

    assert repository.claim_workflow_start_outbox(claimed_by="second") is None
    reclaimed = repository.claim_workflow_start_outbox(claimed_by="second", stale_before=claimed_pending.locked_at)
    assert reclaimed is not None
    assert reclaimed.task_id == starting_task.id


def test_repository_side_effect_completed_idempotency_prevents_duplicate_execution(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    workflow_run = repository.create_workflow_run(task_id=task.id, status="RUNNING")

    started = repository.start_side_effect(
        workflow_run_id=workflow_run.id,
        node_id="write",
        side_effect_type="builtin:write_files",
        input={"config": {"path": "README.md"}},
    )
    completed = repository.complete_side_effect(
        started.idempotency_key,
        result={"state": {"status": "SUCCEEDED", "artifacts": []}},
        external_ref="README.md",
    )
    repeated = repository.start_side_effect(
        workflow_run_id=workflow_run.id,
        node_id="write",
        side_effect_type="builtin:write_files",
        input={"config": {"path": "README.md"}},
    )

    assert completed is not None
    assert completed.status == SIDE_EFFECT_COMPLETED
    assert repeated.status == SIDE_EFFECT_COMPLETED
    assert repeated.result == {"state": {"status": "SUCCEEDED", "artifacts": []}}

    with pytest.raises(ValueError, match="different input"):
        repository.start_side_effect(
            workflow_run_id=workflow_run.id,
            node_id="write",
            side_effect_type="builtin:write_files",
            input={"config": {"path": "different.md"}},
        )

    failed = repository.fail_side_effect(started.idempotency_key, error={"reason": "late failure"})
    assert failed is not None
    assert failed.status == SIDE_EFFECT_COMPLETED


def test_repository_failed_side_effect_can_retry(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    workflow_run = repository.create_workflow_run(task_id=task.id, status="RUNNING")
    started = repository.start_side_effect(
        workflow_run_id=workflow_run.id,
        node_id="verify",
        side_effect_type="builtin:run_command",
        input={"argv": ["pytest"]},
    )
    repository.fail_side_effect(started.idempotency_key, error={"reason": "boom"})

    retried = repository.start_side_effect(
        workflow_run_id=workflow_run.id,
        node_id="verify",
        side_effect_type="builtin:run_command",
        input={"argv": ["pytest"]},
    )

    assert retried.status == SIDE_EFFECT_RUNNING
    assert retried.error is None


def test_repository_bounds_large_artifact_event_and_output_payloads(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Large", "Persist bounded output")
    workflow_run = repository.create_workflow_run(task_id=task.id, status="RUNNING")
    huge_text = "x" * 20000

    artifact = repository.create_artifact(
        task.id,
        "COMMAND_OUTPUT",
        "Command output",
        {"stdout": huge_text, "stderr": huge_text},
        workflow_run_id=workflow_run.id,
    )
    event = repository.append_event(task.id, "DEBUG", "Large event", {"output": huge_text})
    completed = repository.complete_workflow_run(workflow_run.id, output={"stdout": huge_text})

    assert artifact.payload["stdout"].endswith("original_bytes=20000]")
    assert event.payload["output"].endswith("original_bytes=20000]")
    assert completed is not None
    assert completed.output["stdout"].endswith("original_bytes=20000]")


def test_repository_terminal_task_status_is_not_regressed(sqlite_path):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Terminal", "Do not regress")

    repository.update_task_status(task.id, "SUCCEEDED")
    updated = repository.update_task_status(task.id, "FAILED")

    assert updated is not None
    assert updated.status == "SUCCEEDED"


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

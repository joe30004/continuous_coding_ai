import asyncio
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.db.connection import open_connection
from app.db.repository import (
    APPROVAL_STATUS_APPROVED,
    APPROVAL_STATUS_CHANGES_REQUESTED,
    APPROVAL_STATUS_PENDING,
    APPROVAL_STATUS_REJECTED,
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    REPAIR_PACKAGE_STATUS_MATERIALIZED,
    REPAIR_PACKAGE_STATUS_RESOLVED,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_CREATED,
    TASK_STATUS_FAILED,
    TASK_STATUS_NEEDS_HUMAN,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TASK_STATUS_WAITING_FOR_APPROVAL,
    WORKFLOW_RUN_BLOCKED_BY_RESOURCE_LOCK,
    WORKFLOW_RUN_CANCELLED,
    WORKFLOW_RUN_FAILED,
    WORKFLOW_RUN_NEEDS_HUMAN,
    WORKFLOW_RUN_RUNNING,
    WORKFLOW_RUN_SUCCEEDED,
    WORKFLOW_RUN_WAITING_FOR_APPROVAL,
    TaskRepository,
)
from app.graph import task_graph
from app.graph.schemas import GraphArtifact, GraphResult
from app.graph.task_graph import GraphStepEvent
from app.platform_nodes.agent_backends import AgentBackendTimeoutError
from app.platform_nodes.builtins import platform
from app.services.execution_run_continuation import continue_work_item_plan_execution_run
from app.temporal_app import activities
from app.work_item_human_gate_config import HumanGatePolicyConfig
from app.work_item_plan_integration_state import work_item_plan_integration_state_key


def graph_artifact(
    *,
    artifact_type: str,
    name: str,
    stage: str,
    stage_status: str = "COMPLETED",
    sequence: int = 1,
    payload: dict | None = None,
) -> GraphArtifact:
    artifact_payload = {
        "schema_version": 1,
        "stage": stage,
        "stage_status": stage_status,
        **(payload or {}),
    }
    return GraphArtifact(
        schema_version=1,
        stage=stage,
        stage_status=stage_status,
        sequence=sequence,
        type=artifact_type,
        name=name,
        payload=artifact_payload,
    )


def emit_artifact(callbacks, task_id: str, artifact: GraphArtifact) -> None:
    callbacks.on_step_started(
        GraphStepEvent(
            task_id=task_id,
            stage=artifact.stage,
            stage_status="STARTED",
            sequence=artifact.sequence,
            artifact_type=artifact.type,
        )
    )
    callbacks.on_artifact_completed(artifact)


def patch_activity_repository(monkeypatch, sqlite_path: str) -> None:
    def fake_repository():
        return TaskRepository(sqlite_path)

    monkeypatch.setattr(activities, "TaskRepository", fake_repository)


async def test_begin_work_item_plan_execution_ignores_legacy_force_flag(
    sqlite_path,
    monkeypatch,
):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Retry execution")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    first = repository.start_work_item_plan_execution_run(
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        mode="temporal_parent_workflow",
        workflow_id=f"work-item-plan-exec-{work_item.id}-{detail.plan.id}",
    )
    repository.fail_work_item_plan_execution_run(
        work_item.id,
        detail.plan.id,
        error={"reason": "retry"},
    )
    second = repository.start_work_item_plan_execution_run(
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        mode="temporal_parent_workflow",
        workflow_id=f"work-item-plan-exec-{work_item.id}-{detail.plan.id}-attempt-2",
        force_new_attempt=True,
    )
    monkeypatch.setattr(activities, "TaskRepository", lambda _path: TaskRepository(sqlite_path))
    payload = {
        "work_item_id": work_item.id,
        "plan_id": detail.plan.id,
        "mode": "temporal_parent_workflow",
        "workflow_id": second.workflow_id,
        "workflow_run_id": "retry-run-id",
        "force_new_attempt": True,
    }

    first_begin = await activities.begin_work_item_plan_execution(payload)
    second_begin = await activities.begin_work_item_plan_execution(payload)

    assert first.attempt == 1
    assert first_begin["attempt"] == 2
    assert second_begin["attempt"] == 2
    current = repository.get_work_item_plan_execution_run(work_item.id, detail.plan.id)
    assert current is not None
    assert current.attempt == 2
    assert current.workflow_id == second.workflow_id


async def test_plan_task_execution_includes_default_runtime_limit(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Plan workflow")
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "get_settings",
        lambda: Settings(sqlite_path=sqlite_path, temporal_agent_task_queue="graph-agent-q"),
    )

    result = await activities.plan_task_execution(task.id)

    assert result["mode"] == "single"
    assert result["task_graph_activity_timeout_seconds"] == 720
    assert result["task_graph_task_queue"] == "graph-agent-q"


async def test_plan_task_execution_uses_runtime_limit(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Plan workflow")
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_runtime_limits",
        lambda: SimpleNamespace(task_graph_activity_timeout_seconds=1800),
    )

    result = await activities.plan_task_execution(task.id)

    assert result["mode"] == "single"
    assert result["task_graph_activity_timeout_seconds"] == 1800


async def test_plan_task_execution_extends_graph_timeout_for_declared_node_timeout(
    sqlite_path,
    monkeypatch,
):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task(
        "Code task",
        "Implement change",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "implementation",
                "step_name": "Implement",
                "workflow_id": "development_implementation",
                "workflow_version": "1",
            },
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_runtime_limits",
        lambda: SimpleNamespace(
            task_graph_activity_timeout_seconds=620,
            code_task_isolation=SimpleNamespace(locks=SimpleNamespace()),
        ),
    )

    result = await activities.plan_task_execution(task.id)

    assert result["mode"] == "pipeline"
    assert result["declared_node_timeout_budget_seconds"] == 2100
    assert result["max_declared_node_timeout_seconds"] == 600
    assert result["task_graph_activity_timeout_seconds"] == 2190
    assert result["task_graph_activity_timeout_source"] == "node_timeout_margin"


async def test_plan_task_execution_keeps_larger_runtime_graph_timeout(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task(
        "Code task",
        "Implement change",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "implementation",
                "step_name": "Implement",
                "workflow_id": "development_implementation",
                "workflow_version": "1",
            },
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_runtime_limits",
        lambda: SimpleNamespace(
            task_graph_activity_timeout_seconds=2400,
            code_task_isolation=SimpleNamespace(locks=SimpleNamespace()),
        ),
    )

    result = await activities.plan_task_execution(task.id)

    assert result["task_graph_activity_timeout_seconds"] == 2400
    assert result["task_graph_activity_timeout_source"] == "runtime_limit"


async def test_plan_task_execution_marks_code_modification_pipeline(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task(
        "Code task",
        "Implement change",
        pipeline_steps=[
            {"step_order": 1, "step_key": "implementation", "step_name": "Implement", "workflow_id": "development_implementation", "workflow_version": "1"},
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.plan_task_execution(task.id)

    assert result["mode"] == "pipeline"
    assert result["is_code_modification"] is True
    assert result["resource_key"] is None
    assert result["resource_locks"] == []
    assert result["task_isolation"]["task_type"] == "pipeline"
    assert result["task_isolation"]["affected_paths"] == []
    assert result["steps"][0]["is_code_modification"] is True


async def test_plan_task_execution_emits_path_locks_from_affected_paths_and_task_text(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    workflow_yaml = """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: path-lock-workflow
  version: 1
  name: Path Lock Workflow
spec:
  entrypoint: implement
  isolation:
    task_type: code
    code_modification: true
    affected_paths:
      - app/temporal_app/activities.py
  nodes:
    - id: implement
      uses: builtin:intake
"""
    repository.create_workflow_definition(workflow_yaml, is_active=True)
    task = repository.create_task(
        "Update API route",
        "Also touch app/api/routes.py",
        workflow_id="path-lock-workflow",
        workflow_version="1",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.plan_task_execution(task.id)

    keys = {lock["resource_key"] for lock in result["resource_locks"]}
    assert f"path:{task.project_id}:app/temporal_app/**" in keys
    assert f"path:{task.project_id}:app/api/**" in keys


async def test_code_write_lock_activities_acquire_conflict_and_release(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    first_task = repository.create_task("First", "Implement first")
    second_task = repository.create_task("Second", "Implement second")
    patch_activity_repository(monkeypatch, sqlite_path)
    plan = {
        "is_code_modification": True,
        "project_id": first_task.project_id,
        "resource_locks": [
            {
                "resource_key": f"capability:{first_task.project_id}:dependencies",
                "mode": "exclusive",
                "reason": "capability:dependencies",
                "capability": "dependencies",
            }
        ],
    }

    acquired = await activities.acquire_code_write_lock(first_task.id, plan)
    assert acquired["acquired"] is True
    assert acquired["resource_keys"] == [f"capability:{first_task.project_id}:dependencies"]

    blocked = await activities.acquire_code_write_lock(second_task.id, plan)
    assert blocked["blocked"] is True
    assert blocked["requested_resource_key"] == f"capability:{first_task.project_id}:dependencies"
    assert blocked["blocking_task_id"] == first_task.id

    released = await activities.release_code_write_lock(first_task.id, "completed")
    assert released["released_count"] == 1
    assert repository.list_active_resource_locks_for_task(first_task.id) == []
    event_types = [event.type for event in repository.get_task_detail(first_task.id).events]
    assert "RESOURCE_LOCK_ACQUIRED" in event_types
    assert "RESOURCE_LOCK_RELEASED" in event_types


async def test_plan_task_execution_returns_capability_lock_for_dependency_workflow(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task("Dependencies", "Update dependencies", workflow_id="dependency_update")
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.plan_task_execution(task.id)

    assert result["is_code_modification"] is True
    assert result["task_isolation"]["capability_locks"] == ["dependencies"]
    assert result["resource_locks"] == [
        {
            "resource_key": f"capability:{task.project_id}:dependencies",
            "mode": "exclusive",
            "reason": "capability:dependencies",
            "capability": "dependencies",
        }
    ]


async def test_plan_task_execution_prefers_materialized_structured_hints(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    workflow_yaml = """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: fallback-path-workflow
  version: 1
  name: Fallback Path Workflow
spec:
  entrypoint: implement
  isolation:
    task_type: code
    code_modification: true
    affected_paths:
      - app/api/routes.py
  nodes:
    - id: implement
      uses: builtin:intake
"""
    repository.create_workflow_definition(workflow_yaml, is_active=True)
    task = repository.create_task(
        "Structured package",
        "Use persisted package hints.",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "package",
                "step_name": "Package",
                "workflow_id": "fallback-path-workflow",
                "workflow_version": "1",
                "metadata": {
                    "materializedExecutionHints": {
                        "executionPlan": {"workPackageId": "pkg-db"},
                        "isolationHints": {
                            "affectedPaths": ["app/db/repository.py"],
                            "requiredCapabilities": ["database_schema"],
                            "resourceLockHints": [
                                {"capability": "release", "reason": "Release coordination"}
                            ],
                        },
                        "humanGateRequired": False,
                    }
                },
            }
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.plan_task_execution(task.id)

    assert result["task_isolation"]["source"] == "materialized_work_package"
    assert result["task_isolation"]["affected_paths"] == ["app/db/repository.py"]
    keys = {lock["resource_key"] for lock in result["resource_locks"]}
    assert f"path:{task.project_id}:app/db/**" in keys
    assert f"path:{task.project_id}:app/api/**" not in keys
    assert f"capability:{task.project_id}:database_schema" in keys
    assert f"capability:{task.project_id}:release" in keys


async def test_plan_task_execution_uses_owned_paths_for_materialized_package_locks(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    workflow_yaml = """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: owned-path-workflow
  version: 1
  name: Owned Path Workflow
spec:
  entrypoint: implement
  isolation:
    task_type: code
    code_modification: true
    affected_paths:
      - frontend/src/**
  nodes:
    - id: implement
      uses: builtin:intake
"""
    repository.create_workflow_definition(workflow_yaml, is_active=True)
    task = repository.create_task(
        "Owned package",
        "Use frontend/src/** but own frontend/src/panel-a.tsx",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "package",
                "step_name": "Package",
                "workflow_id": "owned-path-workflow",
                "workflow_version": "1",
                "metadata": {
                    "materializedExecutionHints": {
                        "executionPlan": {"workPackageId": "pkg-ui"},
                        "isolationHints": {
                            "affectedPaths": ["frontend/src/**"],
                            "ownedPaths": ["frontend/src/panel-a.tsx"],
                            "readOnlyPaths": ["frontend/src/shared/types.ts"],
                        },
                        "humanGateRequired": False,
                    }
                },
            }
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.plan_task_execution(task.id)

    keys = {lock["resource_key"] for lock in result["resource_locks"]}
    assert result["task_isolation"]["owned_paths"] == ["frontend/src/panel-a.tsx"]
    assert f"path:{task.project_id}:frontend/src/panel-a.tsx" in keys
    assert f"path:{task.project_id}:frontend/src/**" not in keys
    assert f"path:{task.project_id}:frontend/src/shared/types.ts" not in keys


async def test_plan_task_execution_builds_dynamic_scope_for_arbitrary_directory(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task(
        "Frontend package",
        "Implement frontend game contract",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "package",
                "step_name": "Package",
                "workflow_id": "development_implementation",
                "workflow_version": "1",
                "metadata": {
                    "materializedExecutionHints": {
                        "executionPlan": {"workPackageId": "pkg-ui"},
                        "isolationHints": {
                            "affectedPaths": ["frontend/src/**"],
                            "ownedPaths": [
                                "frontend/src/game/**",
                                "frontend/src/shared/types.mjs",
                            ],
                            "readOnlyPaths": ["frontend/src/shared/types.mjs"],
                            "integrationOnlyPaths": ["frontend/src/game/integration/**"],
                            "mustNotModify": [
                                "frontend/src/game/contracts.mjs",
                                "approved endpoint names",
                            ],
                        },
                    }
                },
            }
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.plan_task_execution(task.id)

    scope = result["execution_scope"]
    assert scope["write_allow"] == ["frontend/src/game/**"]
    assert scope["write_deny"] == [
        "frontend/src/shared/types.mjs",
        "frontend/src/game/integration/**",
        "frontend/src/game/contracts.mjs",
    ]
    keys = {lock["resource_key"] for lock in result["resource_locks"]}
    assert f"path:{task.project_id}:frontend/src/game/**" in keys
    assert f"path:{task.project_id}:frontend/src/shared/types.mjs" not in keys


async def test_plan_task_execution_treats_path_with_spaces_as_deny(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task(
        "Docs package",
        "Update docs",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "package",
                "step_name": "Package",
                "workflow_id": "development_implementation",
                "workflow_version": "1",
                "metadata": {
                    "materializedExecutionHints": {
                        "isolationHints": {
                            "ownedPaths": ["docs/**"],
                            "mustNotModify": [
                                "docs/API Contract.md",
                                "approved endpoint names",
                            ],
                        }
                    }
                },
            }
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.plan_task_execution(task.id)

    assert result["execution_scope"]["write_deny"] == ["docs/api contract.md"]


async def test_plan_task_execution_rejects_scope_outside_static_read_maximum(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    workflow_yaml = """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: read-narrow-workflow
  version: 1
  name: Read Narrow Workflow
spec:
  entrypoint: implement
  permissions:
    filesystem:
      read:
        - app/**
      write:
        - '**/*'
    llm:
      allow: true
  nodes:
    - id: implement
      uses: builtin:agent_implement_in_worktree
      with:
        worktree_path: .worktree
        allowed_paths:
          - app/**
        backend:
          type: anthropic_sdk
"""
    repository.create_workflow_definition(workflow_yaml, is_active=True)
    task = repository.create_task(
        "Frontend package",
        "Implement frontend package",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "package",
                "step_name": "Package",
                "workflow_id": "read-narrow-workflow",
                "workflow_version": "1",
                "metadata": {
                    "materializedExecutionHints": {
                        "isolationHints": {"ownedPaths": ["frontend/**"]}
                    }
                },
            }
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="filesystem.read maximum"):
        await activities.plan_task_execution(task.id)


async def test_plan_task_execution_rejects_repository_wide_materialized_scope(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task(
        "Broad package",
        "Modify everything",
        pipeline_steps=[
            {
                "step_order": 1,
                "step_key": "package",
                "step_name": "Package",
                "workflow_id": "development_implementation",
                "workflow_version": "1",
                "metadata": {
                    "materializedExecutionHints": {
                        "isolationHints": {
                            "affectedPaths": ["**/*"],
                            "ownedPaths": ["**/*"],
                        }
                    }
                },
            }
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="repository-wide task scope"):
        await activities.plan_task_execution(task.id)


async def test_acquire_code_write_lock_rolls_back_acquired_locks_on_conflict(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    first_task = repository.create_task("First", "Implement first")
    second_task = repository.create_task("Second", "Implement second")
    blocker = repository.create_task("Blocker", "Hold release")
    patch_activity_repository(monkeypatch, sqlite_path)
    repository.acquire_resource_lock(
        project_id=first_task.project_id,
        resource_key=f"capability:{first_task.project_id}:release",
        holder_type="task_workflow",
        holder_id=blocker.id,
        task_id=blocker.id,
    )
    plan = {
        "is_code_modification": True,
        "project_id": first_task.project_id,
        "resource_locks": [
            {"resource_key": f"capability:{first_task.project_id}:dependencies", "mode": "exclusive"},
            {"resource_key": f"capability:{first_task.project_id}:release", "mode": "exclusive"},
        ],
    }

    blocked = await activities.acquire_code_write_lock(second_task.id, plan)

    assert blocked["blocked"] is True
    assert blocked["rolled_back_resource_keys"] == [f"capability:{first_task.project_id}:dependencies"]
    assert repository.list_active_resource_locks_for_task(second_task.id) == []


async def test_acquire_code_write_lock_noops_for_non_code_task(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Docs", "Summarize")
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.acquire_code_write_lock(task.id, {"is_code_modification": False})

    assert result == {"acquired": False, "locks": [], "resource_key": None}
    assert repository.list_active_resource_locks_for_task(task.id) == []


async def test_mark_task_running_updates_status_and_appends_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_running(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_RUNNING
    assert detail.events[-1].type == "TASK_RUNNING"
    assert detail.events[-1].message == "Task workflow is running"


async def test_mark_task_running_updates_linked_backlog_item(sqlite_path, monkeypatch):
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
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_running(task.id)

    updated = repository.get_backlog_item(item.id)
    assert updated is not None
    assert updated.status == TASK_STATUS_RUNNING


async def test_finalize_task_marks_succeeded_and_records_artifact_count(
    sqlite_path,
    monkeypatch,
):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Finish workflow")
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.finalize_task(
        {"task_id": task.id, "status": TASK_STATUS_SUCCEEDED, "artifact_count": 3}
    )

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_SUCCEEDED
    assert detail.events[-1].type == "TASK_SUCCEEDED"
    assert detail.events[-1].payload == {"artifact_count": 3}


async def test_finalize_task_enqueues_materialized_downstream_continuation(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Implement scheduler continuation")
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
    repository.update_work_item_plan_execution_snapshot(
        work_item.id,
        detail.plan.id,
        last_batch_task_ids=[upstream.task_id],
    )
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
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.finalize_task(
        {"task_id": upstream.task_id, "status": TASK_STATUS_SUCCEEDED, "artifact_count": 1}
    )

    enqueued_task_ids = result["continuation"]["enqueued_task_ids"]
    assert enqueued_task_ids
    assert set(enqueued_task_ids).issubset(set(downstream_task_ids))
    for task_id in enqueued_task_ids:
        assert repository.get_task(task_id).status == TASK_STATUS_QUEUED
        assert repository.get_workflow_start_outbox(task_id) is not None
    for task_id in unselected_task_ids:
        task = repository.get_task(task_id)
        assert task is not None
        assert task.status == TASK_STATUS_CREATED
        assert repository.get_workflow_start_outbox(task_id) is None
    execution = repository.get_work_item_plan_execution_run(work_item.id, detail.plan.id)
    assert execution is not None
    assert execution.selected_task_ids == selected_task_ids
    events = repository.get_task_detail(upstream.task_id).events
    assert events[-1].type == "MATERIALIZED_PLAN_CONTINUATION_ENQUEUED"


def _create_dependent_materialized_execution_run(sqlite_path: str):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Implement scheduler continuation")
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
    selected_task_ids = [upstream.task_id, downstream_task_ids[0]]
    unselected_task_ids = [task_id for task_id in materialized.task_ids if task_id not in selected_task_ids]
    execution = repository.start_work_item_plan_execution_run(
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        mode="service_scheduler",
        workflow_id=f"service-scheduler-{work_item.id}-{detail.plan.id}",
        selected_task_ids=selected_task_ids,
        start_mode="enqueue",
    )
    return repository, work_item, detail.plan.id, upstream.task_id, downstream_task_ids[0], selected_task_ids, unselected_task_ids, execution


def _create_pending_patch_set(repository: TaskRepository, work_item, plan_id: str, producing_task_id: str):
    return repository.create_patch_set(
        {
            "id": f"patch-{producing_task_id}",
            "workItemId": work_item.id,
            "planId": plan_id,
            "workPackageId": "pkg-upstream",
            "producingTaskId": producing_task_id,
            "baseCommit": "base",
            "status": "pending",
            "affectedPaths": ["src/demo.py"],
            "diff": "--- src/demo.py\n+++ src/demo.py\n@@ -0,0 +1 @@\n+demo\n",
        }
    )


def _persist_integrated_patch_set(repository: TaskRepository, work_item, plan_id: str, patch_set_id: str) -> None:
    repository.upsert_project_state(
        project_id=work_item.project_id,
        key=work_item_plan_integration_state_key(work_item.id, plan_id),
        value={"headCommit": "integrated", "appliedPatchSetIds": [patch_set_id]},
    )


class IntegrationResultHandle:
    def __init__(self, result: dict, on_result=None) -> None:
        self._result = result
        self._on_result = on_result

    async def result(self):
        if self._on_result is not None:
            self._on_result()
        return self._result


class IntegrationResultTemporalClient:
    def __init__(self, result: dict, on_result=None) -> None:
        self.result = result
        self.on_result = on_result
        self.calls = []

    async def start_workflow(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return IntegrationResultHandle(self.result, self.on_result)


async def test_execution_run_requires_batch_integration_without_temporal_client(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, downstream_task_id, _selected_task_ids, _unselected_task_ids, _execution = _create_dependent_materialized_execution_run(sqlite_path)
    _create_pending_patch_set(repository, work_item, plan_id, upstream_task_id)
    repository.update_task_status(upstream_task_id, TASK_STATUS_SUCCEEDED)
    repository.update_work_item_plan_execution_snapshot(work_item.id, plan_id, last_batch_task_ids=[upstream_task_id])

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=None,
        trigger="test_upstream_succeeded",
    )

    assert result.reason == "batch_integration_required"
    assert result.started_task_ids == []
    assert result.execution is not None
    assert result.execution.status == "running"
    assert result.execution.last_error["reason"] == "batch_integration_required"
    assert repository.get_task(downstream_task_id).status == TASK_STATUS_CREATED
    assert repository.get_workflow_start_outbox(downstream_task_id) is None


async def test_execution_run_starts_downstream_after_batch_integration_passes(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, downstream_task_id, _selected_task_ids, _unselected_task_ids, _execution = _create_dependent_materialized_execution_run(sqlite_path)
    patch_set = _create_pending_patch_set(repository, work_item, plan_id, upstream_task_id)
    repository.update_task_status(upstream_task_id, TASK_STATUS_SUCCEEDED)
    repository.update_work_item_plan_execution_snapshot(work_item.id, plan_id, last_batch_task_ids=[upstream_task_id])
    temporal = IntegrationResultTemporalClient(
        {"status": "passed"},
        on_result=lambda: _persist_integrated_patch_set(repository, work_item, plan_id, patch_set.id),
    )

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        trigger="test_upstream_succeeded",
    )

    assert len(temporal.calls) == 1
    assert result.started_task_ids == [downstream_task_id]
    assert repository.get_task(downstream_task_id).status == TASK_STATUS_QUEUED
    assert repository.get_workflow_start_outbox(downstream_task_id) is not None


async def test_execution_run_blocks_when_batch_integration_blocks(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, downstream_task_id, _selected_task_ids, _unselected_task_ids, _execution = _create_dependent_materialized_execution_run(sqlite_path)
    _create_pending_patch_set(repository, work_item, plan_id, upstream_task_id)
    repository.update_task_status(upstream_task_id, TASK_STATUS_SUCCEEDED)
    repository.update_work_item_plan_execution_snapshot(work_item.id, plan_id, last_batch_task_ids=[upstream_task_id])
    temporal = IntegrationResultTemporalClient({"status": "blocked", "reason": "missing_patch_sets"})

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        trigger="test_upstream_succeeded",
    )

    assert result.reason == "batch_integration_blocked"
    assert result.execution is not None
    assert result.execution.status == "blocked"
    assert repository.get_task(downstream_task_id).status == TASK_STATUS_CREATED
    assert repository.get_workflow_start_outbox(downstream_task_id) is None


async def test_execution_run_fails_when_batch_integration_does_not_pass(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, downstream_task_id, _selected_task_ids, _unselected_task_ids, _execution = _create_dependent_materialized_execution_run(sqlite_path)
    _create_pending_patch_set(repository, work_item, plan_id, upstream_task_id)
    repository.update_task_status(upstream_task_id, TASK_STATUS_SUCCEEDED)
    repository.update_work_item_plan_execution_snapshot(work_item.id, plan_id, last_batch_task_ids=[upstream_task_id])
    temporal = IntegrationResultTemporalClient({"status": "failed"})

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=temporal,
        trigger="test_upstream_succeeded",
    )

    assert result.reason == "batch_integration_failed"
    assert result.execution is not None
    assert result.execution.status == "failed"
    assert repository.get_task(downstream_task_id).status == TASK_STATUS_CREATED
    assert repository.get_workflow_start_outbox(downstream_task_id) is None


async def test_execution_run_does_not_complete_final_batch_until_integrated(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, _downstream_task_id, _selected_task_ids, _unselected_task_ids, _execution = _create_dependent_materialized_execution_run(sqlite_path)
    _create_pending_patch_set(repository, work_item, plan_id, upstream_task_id)
    repository.update_work_item_plan_execution_snapshot(
        work_item.id,
        plan_id,
        selected_task_ids=[upstream_task_id],
        last_batch_task_ids=[upstream_task_id],
    )
    repository.update_task_status(upstream_task_id, TASK_STATUS_SUCCEEDED)

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=None,
        trigger="test_upstream_succeeded",
    )

    assert result.reason == "batch_integration_required"
    assert result.execution is not None
    assert result.execution.status == "running"
    assert result.execution.completed_at is None


async def test_execution_run_completes_from_selected_task_ids_only(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, downstream_task_id, selected_task_ids, unselected_task_ids, _execution = _create_dependent_materialized_execution_run(sqlite_path)
    repository.update_task_status(upstream_task_id, TASK_STATUS_SUCCEEDED)
    await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=None,
        trigger="test_upstream_succeeded",
    )
    repository.ack_workflow_start_outbox(
        task_id=downstream_task_id,
        workflow_id=f"task-{downstream_task_id}",
        workflow_run_id=None,
    )
    repository.update_task_status(downstream_task_id, TASK_STATUS_SUCCEEDED)

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=None,
        trigger="test_downstream_succeeded",
    )

    assert result.reason == "selected_tasks_succeeded"
    assert result.execution is not None
    assert result.execution.status == "completed"
    assert result.execution.counts == {
        "total": len(selected_task_ids),
        "running": 0,
        "succeeded": len(selected_task_ids),
        "failed": 0,
        "blocked": 0,
        "pending": 0,
    }
    for task_id in unselected_task_ids:
        assert repository.get_task(task_id).status == TASK_STATUS_CREATED


async def test_execution_run_fails_before_any_selected_success(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, downstream_task_id, _selected_task_ids, _unselected_task_ids, execution = _create_dependent_materialized_execution_run(sqlite_path)
    repository.update_work_item_plan_execution_snapshot(
        work_item.id,
        plan_id,
        last_batch_task_ids=[upstream_task_id],
    )
    repository.update_task_status(upstream_task_id, TASK_STATUS_FAILED)

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=None,
        trigger="test_selected_failed",
    )

    assert execution.status == "running"
    assert result.reason == "selected_task_failed"
    assert result.execution is not None
    assert result.execution.status == "failed"
    assert result.execution.last_error["task_id"] == upstream_task_id
    assert repository.get_workflow_start_outbox(downstream_task_id) is None


async def test_execution_run_partial_fails_after_selected_success(sqlite_path):
    repository, work_item, plan_id, upstream_task_id, downstream_task_id, _selected_task_ids, _unselected_task_ids, _execution = _create_dependent_materialized_execution_run(sqlite_path)
    repository.update_task_status(upstream_task_id, TASK_STATUS_SUCCEEDED)
    await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=None,
        trigger="test_upstream_succeeded",
    )
    repository.ack_workflow_start_outbox(
        task_id=downstream_task_id,
        workflow_id=f"task-{downstream_task_id}",
        workflow_run_id=None,
    )
    repository.update_task_status(downstream_task_id, TASK_STATUS_FAILED)

    result = await continue_work_item_plan_execution_run(
        project_id=work_item.project_id,
        work_item_id=work_item.id,
        plan_id=plan_id,
        repository=repository,
        settings=Settings(sqlite_path=sqlite_path),
        temporal_client=None,
        trigger="test_downstream_failed",
    )

    assert result.reason == "selected_tasks_partial_failed"
    assert result.execution is not None
    assert result.execution.status == "partial_failed"
    assert result.execution.completed_at is not None
    assert result.execution.counts["succeeded"] == 1
    assert result.execution.counts["failed"] == 1


async def test_finalize_task_skips_materialized_continuation_when_auto_execution_disabled(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Disable scheduler continuation")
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
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_runtime_limits",
        lambda settings=None: SimpleNamespace(
            task_execution=SimpleNamespace(
                auto_execution=SimpleNamespace(enabled=False, scope="materialized_work_items")
            )
        ),
    )

    result = await activities.finalize_task(
        {"task_id": upstream.task_id, "status": TASK_STATUS_SUCCEEDED, "artifact_count": 1}
    )

    assert result["continuation"]["skipped"] == "task_auto_execution_disabled"
    assert result["continuation"]["enqueued_task_ids"] == []
    for task_id in downstream_task_ids:
        assert repository.get_task(task_id).status != TASK_STATUS_QUEUED
        assert repository.get_workflow_start_outbox(task_id) is None


async def test_finalize_task_does_not_continue_when_waiting_for_approval(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "/repo/planning")
    work_item = repository.create_work_item(project_id=project.id, title="Human gated continuation")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    linked = next(link for link in materialized.links if link.plan_step_id == approved.steps[0].id)
    workflow_run = repository.create_workflow_run(task_id=linked.task_id, status=WORKFLOW_RUN_RUNNING)
    patch_activity_repository(monkeypatch, sqlite_path)
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="Confirm",
        stage="PLAN",
        payload={"gate_type": "requirement_confirmation", "node_id": "confirm"},
    )
    activities.GraphProgressRecorder(repository, linked.task_id, workflow_run.id).record_artifact_completed(artifact)

    await activities.finalize_task(
        {
            "task_id": linked.task_id,
            "workflow_run_id": workflow_run.id,
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )

    assert not any(repository.get_workflow_start_outbox(link.task_id) for link in materialized.links)


async def test_finalize_task_marks_linked_backlog_item_succeeded(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Finish workflow")
    item = repository.create_backlog_item(
        project_id=task.project_id,
        title="Demo",
        description="Finish workflow",
        source_type="manual",
        source_id="finish",
    )
    repository.mark_backlog_item_queued(item.id, task_id=task.id, workflow_id=f"task-{task.id}")
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.finalize_task(
        {"task_id": task.id, "status": TASK_STATUS_SUCCEEDED, "artifact_count": 3}
    )

    updated = repository.get_backlog_item(item.id)
    assert updated is not None
    assert updated.status == TASK_STATUS_SUCCEEDED
    assert updated.result_summary == "Task completed successfully with 3 artifact(s)."


async def test_finalize_task_creates_human_gate_approval(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Confirm requirements")
    workflow_run = repository.get_or_create_workflow_run_for_task(
        task_id=task.id,
        input={"title": task.title, "description": task.description, "project_id": task.project_id},
        status=WORKFLOW_RUN_RUNNING,
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_human_gate_policy_config",
        lambda settings=None: HumanGatePolicyConfig.model_validate(
            {"task_workflow": {"human_gate_mode": "always_require"}}
        ),
    )
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="确认需求理解",
        stage="PLAN",
        payload={
            "gate_type": "requirement_confirmation",
            "title": "确认需求理解",
            "prompt": "请确认需求拆解是否准确。",
            "risk_level": "medium",
            "allowed_actions": ["approve", "request_changes", "reject"],
            "on_approve": "continue",
            "on_request_changes": "needs_human",
            "on_reject": "needs_human",
            "node_id": "confirm_requirements",
            "display_artifacts": [
                {"node": "requirement_breakdown", "artifact_type": "REQUIREMENT_PACKAGE"}
            ],
        },
    )
    activities.GraphProgressRecorder(
        repository,
        task.id,
        workflow_run.id,
    ).record_artifact_completed(artifact)

    result = await activities.finalize_task(
        {
            "task_id": task.id,
            "workflow_run_id": workflow_run.id,
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 3,
        }
    )
    retry_result = await activities.finalize_task(
        {
            "task_id": task.id,
            "workflow_run_id": workflow_run.id,
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 3,
        }
    )

    assert result["human_gate"]["gate_type"] == "requirement_confirmation"
    assert result["human_gate"]["node_id"] == "confirm_requirements"
    assert retry_result["human_gate"]["approval_request_id"] == result["human_gate"]["approval_request_id"]
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_WAITING_FOR_APPROVAL
    updated_run = repository.get_workflow_run(workflow_run.id)
    assert updated_run is not None
    assert updated_run.status == WORKFLOW_RUN_WAITING_FOR_APPROVAL
    assert updated_run.output["approval_request_id"] == result["human_gate"]["approval_request_id"]
    approvals = repository.list_approval_requests(task_id=task.id)
    assert len(approvals) == 1
    assert approvals[0].status == APPROVAL_STATUS_PENDING
    assert approvals[0].metadata["kind"] == "HUMAN_GATE"
    assert approvals[0].metadata["gate_type"] == "requirement_confirmation"
    assert approvals[0].metadata["resume_target"] == "task_workflow"
    assert approvals[0].metadata["workflow_run_id"] == workflow_run.id
    assert approvals[0].metadata["display_artifacts"] == [
        {"node": "requirement_breakdown", "artifact_type": "REQUIREMENT_PACKAGE"}
    ]
    assert detail.events[-1].type == "TASK_WAITING_FOR_HUMAN_GATE"
    assert not any(event.type == "TASK_FAILED" for event in detail.events)


async def test_finalize_task_auto_approves_human_gate_by_policy(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Confirm requirements")
    workflow_run = repository.get_or_create_workflow_run_for_task(
        task_id=task.id,
        input={"title": task.title, "description": task.description, "project_id": task.project_id},
        status=WORKFLOW_RUN_RUNNING,
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_human_gate_policy_config",
        lambda settings=None: HumanGatePolicyConfig.model_validate(
            {
                "task_workflow": {
                    "human_gate_mode": "always_skip",
                    "auto_decided_by": "test-policy",
                    "auto_decision_reason": "Skipped by test policy.",
                }
            }
        ),
    )
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="确认需求理解",
        stage="PLAN",
        payload={
            "gate_type": "requirement_confirmation",
            "title": "确认需求理解",
            "prompt": "请确认需求拆解是否准确。",
            "risk_level": "medium",
            "node_id": "confirm_requirements",
        },
    )
    activities.GraphProgressRecorder(
        repository,
        task.id,
        workflow_run.id,
    ).record_artifact_completed(artifact)

    result = await activities.finalize_task(
        {
            "task_id": task.id,
            "workflow_run_id": workflow_run.id,
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 3,
        }
    )
    retry_result = await activities.finalize_task(
        {
            "task_id": task.id,
            "workflow_run_id": workflow_run.id,
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 3,
        }
    )

    assert result["human_gate"]["auto_decision"]["action"] == APPROVAL_STATUS_APPROVED
    assert result["human_gate"]["auto_decision"]["decided_by"] == "test-policy"
    assert retry_result["human_gate"]["approval_request_id"] == result["human_gate"]["approval_request_id"]
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status != TASK_STATUS_WAITING_FOR_APPROVAL
    updated_run = repository.get_workflow_run(workflow_run.id)
    assert updated_run is not None
    assert updated_run.status == WORKFLOW_RUN_RUNNING
    approvals = repository.list_approval_requests(task_id=task.id)
    assert len(approvals) == 1
    assert approvals[0].status == APPROVAL_STATUS_APPROVED
    assert approvals[0].approved_by == "test-policy"
    assert approvals[0].decision_reason == "Skipped by test policy."
    assert approvals[0].metadata["auto_decided"] is True
    assert approvals[0].metadata["policy_mode"] == "always_skip"
    assert approvals[0].metadata["policy_source"] == "human_gate_policy.yaml"
    assert detail.events[-1].type == "TASK_HUMAN_GATE_AUTO_APPROVED"


async def test_resume_task_graph_after_human_gate_runs_downstream_deliver(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    workflow_yaml = """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: human-gate-deliver
  version: 1
  name: Human Gate Deliver
spec:
  entrypoint: intake
  nodes:
    - id: intake
      uses: builtin:intake
    - id: confirm_requirements
      uses: builtin:human_gate
      needs: [intake]
      with:
        gate_type: requirement_confirmation
        title: Confirm requirements
        prompt: Confirm requirements?
    - id: deliver
      uses: builtin:deliver
      needs: [confirm_requirements]
"""
    repository.create_workflow_definition(workflow_yaml, is_active=True)
    task = repository.create_task(
        "Demo",
        "Confirm then deliver",
        workflow_id="human-gate-deliver",
        workflow_version=1,
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    graph_result = await activities.run_task_graph(task.id)
    workflow_run = repository.get_latest_workflow_run_for_task(task.id)
    assert workflow_run is not None
    waiting = await activities.finalize_task({**graph_result, "workflow_run_id": workflow_run.id})

    assert waiting["human_gate"]["node_id"] == "confirm_requirements"
    assert repository.get_latest_artifact_for_task(task.id, "DELIVERY_REPORT") is None
    approval_request_id = waiting["human_gate"]["approval_request_id"]
    repository.approve_approval_request(approval_request_id, approved_by="test", reason="ok")

    decision_result = await activities.resolve_human_gate_decision(
        task.id,
        waiting["human_gate"],
        {
            "action": APPROVAL_STATUS_APPROVED,
            "approval_request_id": approval_request_id,
            "task_id": task.id,
            "workflow_run_id": workflow_run.id,
            "decided_by": "test",
            "reason": "ok",
        },
    )
    resumed = await activities.resume_task_graph_after_human_gate(task.id, waiting["human_gate"])

    assert decision_result["continue"] is True
    assert resumed["status"] == TASK_STATUS_SUCCEEDED
    assert resumed["artifact_count"] == 1
    delivery_report = repository.get_latest_artifact_for_task(task.id, "DELIVERY_REPORT")
    assert delivery_report is not None
    assert delivery_report.workflow_run_id == workflow_run.id
    assert delivery_report.node_run_id is not None
    assert delivery_report.payload["task_status"] == TASK_STATUS_SUCCEEDED
    artifacts = repository.list_artifacts_for_workflow_runs([workflow_run.id])
    assert [artifact.type for artifact in artifacts] == [
        "INTAKE_SUMMARY",
        "HUMAN_GATE_REQUEST",
        "DELIVERY_REPORT",
    ]
    with open_connection(sqlite_path) as connection:
        deliver_run = connection.execute(
            """
            SELECT * FROM workflow_node_runs
            WHERE workflow_run_id = ? AND node_id = ?
            """,
            (workflow_run.id, "deliver"),
        ).fetchone()
    assert deliver_run is not None
    assert deliver_run["status"] == "SUCCEEDED"

    finalized = await activities.finalize_task(resumed)

    assert finalized["status"] == TASK_STATUS_SUCCEEDED
    assert repository.get_task(task.id).status == TASK_STATUS_SUCCEEDED
    assert repository.get_workflow_run(workflow_run.id).status == WORKFLOW_RUN_SUCCEEDED


async def test_finalize_task_marks_failed_when_graph_result_failed(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail workflow")
    patch_activity_repository(monkeypatch, sqlite_path)
    result = {
        "task_id": task.id,
        "status": TASK_STATUS_FAILED,
        "artifact_count": 1,
        "error": "verify failed",
    }

    await activities.finalize_task(result)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_FAILED
    assert detail.events[-1].type == "TASK_FAILED"
    assert detail.events[-1].message == "Task graph returned a failed status"
    assert detail.events[-1].payload == result


async def test_finalize_task_marks_linked_backlog_item_failed(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail workflow")
    item = repository.create_backlog_item(
        project_id=task.project_id,
        title="Demo",
        description="Fail workflow",
        source_type="manual",
        source_id="fail",
    )
    repository.mark_backlog_item_queued(item.id, task_id=task.id, workflow_id=f"task-{task.id}")
    patch_activity_repository(monkeypatch, sqlite_path)
    result = {"task_id": task.id, "status": TASK_STATUS_FAILED, "error": "verify failed"}

    await activities.finalize_task(result)

    updated = repository.get_backlog_item(item.id)
    assert updated is not None
    assert updated.status == TASK_STATUS_FAILED
    assert updated.error == result


async def test_mark_task_blocked_by_resource_lock_updates_task_backlog_and_workflow(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    backlog = repository.create_backlog_item(
        project_id="default",
        title="Blocked",
        description="Blocked work",
        source_type="manual-approved",
    )
    task = repository.create_task("Blocked", "Blocked work")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.mark_backlog_item_queued(
        backlog.id,
        task_id=task.id,
        workflow_id=task.workflow_id,
        workflow_run_id=workflow_run.id,
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    conflict = {
        "requested_resource_key": f"path:{task.project_id}:app/db/repository.py",
        "blocking_resource_key": f"path:{task.project_id}:app/db/**",
        "blocking_task_id": "blocker",
    }

    result = await activities.mark_task_blocked_by_resource_lock(task.id, conflict)

    assert result["blocked"] is True
    assert repository.get_task(task.id).status == TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK
    assert repository.get_workflow_run(workflow_run.id).status == WORKFLOW_RUN_BLOCKED_BY_RESOURCE_LOCK
    updated_backlog = repository.get_backlog_item(backlog.id)
    assert updated_backlog.status == BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK
    assert updated_backlog.error["blocking_task_id"] == "blocker"
    assert repository.get_task_detail(task.id).events[-1].type == "TASK_BLOCKED_BY_RESOURCE_LOCK"


async def test_mark_task_cancelled_updates_status_and_reason(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Cancel workflow")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.update_task_status(task.id, TASK_STATUS_RUNNING)
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_cancelled(task.id, {"reason": "operator stop", "source": "test"})

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_CANCELLED
    assert detail.events[-1].type == "TASK_CANCELLED"
    assert detail.events[-1].payload["reason"] == "operator stop"
    assert repository.get_workflow_run(workflow_run.id).status == WORKFLOW_RUN_CANCELLED


async def test_mark_task_failed_updates_status_and_reason(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail workflow")
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_failed(task.id, "boom")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_FAILED
    assert detail.events[-1].type == "TASK_FAILED"
    assert detail.events[-1].payload == {"reason": "boom"}


async def test_mark_task_failed_uses_specific_graph_failure_for_generic_temporal_reason(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail workflow")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.append_event(
        task.id,
        "GRAPH_STEP_FAILED",
        "Graph step failed: EXPLORE",
        {
            "stage": "EXPLORE",
            "error_type": "RuntimeError",
            "error": "explore failed",
            "workflow_run_id": workflow_run.id,
        },
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_failed(task.id, "Activity task failed")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    expected_reason = "EXPLORE failed: RuntimeError: explore failed"
    assert detail.events[-1].type == "TASK_FAILED"
    assert detail.events[-1].payload == {
        "reason": expected_reason,
        "workflow_run_id": workflow_run.id,
    }
    assert repository.get_workflow_run(workflow_run.id).error == {"reason": expected_reason}


async def test_mark_task_failed_prefers_current_node_error_over_generic_graph_failure(
    sqlite_path,
    monkeypatch,
):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail workflow")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="implement",
        node_type="builtin:agent_implement_in_worktree",
    )
    repository.fail_workflow_node_run(
        workflow_run.id,
        "implement",
        error={
            "error_type": "ValueError",
            "error": "Patch creates existing file: frontend/tsconfig.json",
        },
    )
    repository.append_event(
        task.id,
        "GRAPH_STEP_FAILED",
        "Graph step failed: IMPLEMENT",
        {
            "stage": "IMPLEMENT",
            "error_type": "RuntimeError",
            "error": "Workflow node returned FAILED status",
            "workflow_run_id": workflow_run.id,
        },
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_failed(task.id, "Activity task failed")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.events[-1].payload == {
        "reason": "ValueError: Patch creates existing file: frontend/tsconfig.json",
        "workflow_run_id": workflow_run.id,
    }


async def test_mark_task_failed_preserves_generic_temporal_reason_without_specific_failure(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail workflow")
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_failed(task.id, "Activity task failed")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.events[-1].type == "TASK_FAILED"
    assert detail.events[-1].payload == {"reason": "Activity task failed"}


async def test_mark_task_failed_ignores_specific_failure_from_older_run(
    sqlite_path,
    monkeypatch,
):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail workflow")
    old_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.append_event(
        task.id,
        "GRAPH_STEP_FAILED",
        "Graph step failed: IMPLEMENT",
        {
            "stage": "IMPLEMENT",
            "error_type": "AgentBackendTimeoutError",
            "error": "Agent CLI timed out after 600 seconds",
            "workflow_run_id": old_run.id,
        },
    )
    repository.fail_workflow_run(
        old_run.id,
        {"reason": "IMPLEMENT failed: AgentBackendTimeoutError: Agent CLI timed out after 600 seconds"},
    )
    current_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.append_event(
        task.id,
        "GRAPH_STEP_FAILED",
        "Graph step failed: IMPLEMENT",
        {
            "stage": "IMPLEMENT",
            "error_type": "ValueError",
            "error": "Patch creates existing file: frontend/tsconfig.json",
            "workflow_run_id": current_run.id,
        },
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_failed(task.id, "Activity task failed")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    expected_reason = "IMPLEMENT failed: ValueError: Patch creates existing file: frontend/tsconfig.json"
    assert detail.events[-1].payload == {
        "reason": expected_reason,
        "workflow_run_id": current_run.id,
    }
    assert repository.get_workflow_run(old_run.id).error == {
        "reason": "IMPLEMENT failed: AgentBackendTimeoutError: Agent CLI timed out after 600 seconds"
    }
    assert repository.get_workflow_run(current_run.id).error == {"reason": expected_reason}


async def test_mark_task_running_missing_task_raises_value_error(sqlite_path, monkeypatch):
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="Task not found: missing"):
        await activities.mark_task_running("missing")


async def test_mark_task_failed_missing_task_raises_value_error(sqlite_path, monkeypatch):
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="Task not found: missing"):
        await activities.mark_task_failed("missing", "boom")


async def test_mark_task_cancelled_missing_task_raises_value_error(sqlite_path, monkeypatch):
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="Task not found: missing"):
        await activities.mark_task_cancelled("missing", "boom")


async def test_finalize_task_missing_task_raises_value_error(sqlite_path, monkeypatch):
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="Task not found: missing"):
        await activities.finalize_task(
            {"task_id": "missing", "status": TASK_STATUS_FAILED, "error": "boom"}
        )


async def test_complete_pipeline_step_rejects_mismatched_task_id(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run workflow")
    workflow_run = repository.create_workflow_run(task_id=task.id, status="RUNNING")
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(
        ValueError,
        match=f"Workflow run {workflow_run.id} does not belong to task missing",
    ):
        await activities.complete_pipeline_step(
            {
                "task_id": "missing",
                "workflow_run_id": workflow_run.id,
                "status": TASK_STATUS_SUCCEEDED,
            }
        )


async def test_run_task_graph_missing_task_raises_value_error(sqlite_path, monkeypatch):
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="Task not found: missing"):
        await activities.run_task_graph("missing")


async def test_run_task_graph_passes_project_context(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    project = repository.create_project(
        "Task Manager",
        "D:/work/prj_task_manager",
        default_branch="master",
    )
    task = repository.create_task("Demo", "Run verification", project_id=project.id)
    captured_project = None

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        nonlocal captured_project
        captured_project = project
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    result = await activities.run_task_graph(task.id)

    assert result == {"task_id": task.id, "status": "SUCCEEDED", "artifact_count": 0}
    assert captured_project == {
        "id": project.id,
        "name": "Task Manager",
        "repo_path": "D:/work/prj_task_manager",
        "default_branch": "master",
        "verify_command": "python -m pytest",
        "verify_timeout_seconds": 600.0,
        "human_gate_decisions": [],
    }


async def test_run_task_graph_forwards_runtime_context_to_compatible_runner(
    sqlite_path, monkeypatch
):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")
    captured_runtime_context = None

    def fake_run_langgraph_task(
        *, task_id, title, description, project=None, callbacks=None, runtime_context=None
    ):
        nonlocal captured_runtime_context
        captured_runtime_context = runtime_context
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    assert captured_runtime_context == {"execution_scope": None}


async def test_patch_set_diff_persists_and_scoped_context_filters(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Scoped", "D:/repo/scoped")
    work_item = repository.create_work_item(project_id=project.id, title="Scoped integration")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    first = materialized.links[0]
    second_task = repository.create_task("Second", "Second producer", project_id=project.id)
    diff = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    patch = repository.create_patch_set(
        {
            "id": "patch-scoped-1",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-a",
            "producingTaskId": first.task_id,
            "baseCommit": "base123",
            "diff": diff,
            "affectedPaths": ["a.txt"],
        }
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    context = await activities.load_integration_arbiter_context(
        {
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "options": {
                "producing_task_ids": [first.task_id],
                "require_patch_sets_for_task_ids": True,
            },
        }
    )
    blocked = await activities.load_integration_arbiter_context(
        {
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "options": {
                "producing_task_ids": [first.task_id, second_task.id],
                "require_patch_sets_for_task_ids": True,
            },
        }
    )

    assert patch.diff_text == diff
    assert context["status"] == "ok"
    assert [item["id"] for item in context["ordered_patch_sets"]] == ["patch-scoped-1"]
    assert context["ordered_patch_sets"][0]["diff"] == diff
    assert blocked["status"] == "blocked"
    assert blocked["reason"] == "missing_patch_sets"
    assert blocked["missing_producing_task_ids"] == [second_task.id]


async def test_acquire_integration_lock_stores_temporal_run_id_as_metadata(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Integration Lock", "D:/repo/integration-lock")
    work_item = repository.create_work_item(project_id=project.id, title="Acquire integration lock")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    run = repository.start_integration_run(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        workflow_id="integration-workflow",
        workflow_run_id="temporal-run-not-a-local-workflow-run",
        status="running",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.acquire_integration_lock(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "workflow_run_id": "temporal-run-not-a-local-workflow-run",
            "options": {},
        }
    )
    lock = repository.list_active_resource_locks(project_id=project.id)[0]

    assert result["acquired"] is True
    assert lock.workflow_run_id is None
    assert lock.metadata["integration_run_id"] == run.id
    assert lock.metadata["plan_id"] == approved.plan.id
    assert lock.metadata["temporal_workflow_run_id"] == "temporal-run-not-a-local-workflow-run"
    assert repository.get_integration_run(run.id).resource_lock_id == lock.id


async def test_complete_integration_persists_state_without_completing_work_item(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Integration", "D:/repo/integration")
    work_item = repository.create_work_item(project_id=project.id, title="Integrate batches")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, approved.plan.id)
    upstream_link = materialized.links[0]
    patch_set = repository.create_patch_set(
        {
            "id": f"patch-{upstream_link.task_id}",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-upstream",
            "producingTaskId": upstream_link.task_id,
            "baseCommit": "base",
            "status": "applied",
            "affectedPaths": ["src/demo.py"],
            "diff": "--- src/demo.py\n+++ src/demo.py\n@@ -0,0 +1 @@\n+demo\n",
        }
    )
    run = repository.start_integration_run(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        status="running",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.complete_integration_arbiter_run(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "verification": {"id": "verify-1", "finalCommit": "fallback"},
            "target": {
                "headRef": "task-manager/integration/wi/plan",
                "headCommit": "head123",
                "baseRef": "origin/main",
                "baseCommit": "base123",
            },
            "applied_patch_set_ids": [patch_set.id],
            "options": {
                "mark_work_item_completed": False,
                "persist_integration_state": True,
                "batch_index": 3,
                "parent_workflow_id": "parent-1",
            },
        }
    )
    state = repository.get_project_state(project.id, work_item_plan_integration_state_key(work_item.id, approved.plan.id))

    assert result["status"] == "passed"
    assert repository.get_work_item(work_item.id).status != "completed"
    assert repository.get_integration_run(run.id).target_head_commit == "head123"
    assert state.value["headRef"] == "task-manager/integration/wi/plan"
    assert state.value["headCommit"] == "head123"
    assert state.value["appliedPatchSetIds"] == [patch_set.id]
    assert state.value["batchIndex"] == 3
    assert repository.are_task_patch_sets_integrated(work_item.id, approved.plan.id, [upstream_link.task_id])


async def test_complete_integration_does_not_complete_work_item_with_unresolved_patch_set(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Integration", "D:/repo/integration")
    work_item = repository.create_work_item(project_id=project.id, title="Integrate batches")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, approved.plan.id)
    upstream_link = materialized.links[0]
    applied_patch = repository.create_patch_set(
        {
            "id": f"patch-{upstream_link.task_id}",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-upstream",
            "producingTaskId": upstream_link.task_id,
            "baseCommit": "base",
            "status": "applied",
            "affectedPaths": ["src/demo.py"],
            "diff": "--- a/src/demo.py\n+++ b/src/demo.py\n@@ -0,0 +1 @@\n+demo\n",
        }
    )
    repository.create_patch_set(
        {
            "id": "patch-needs-repair",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-repair",
            "producingTaskId": upstream_link.task_id,
            "baseCommit": "base",
            "status": "needs_repair",
            "affectedPaths": ["src/page.py"],
            "diff": "--- a/src/page.py\n+++ b/src/page.py\n@@ -0,0 +1 @@\n+page\n",
        }
    )
    run = repository.start_integration_run(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        status="running",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.complete_integration_arbiter_run(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "verification": {"id": "verify-1", "finalCommit": "fallback"},
            "target": {"headRef": "task-manager/integration/wi/plan", "headCommit": "head123"},
            "applied_patch_set_ids": [applied_patch.id],
            "options": {"mark_work_item_completed": True},
        }
    )

    assert result["status"] == "needs_repair"
    assert repository.get_work_item(work_item.id).status != "completed"


async def test_repair_package_materializes_and_resolves_with_superseding_patch_set(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Repair", "D:/repo/repair")
    work_item = repository.create_work_item(project_id=project.id, title="Repair patch")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    producer = repository.create_task("Producer", "Produce bad patch", project_id=project.id)
    source_patch = repository.create_patch_set(
        {
            "id": "patch-source",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-source",
            "producingTaskId": producer.id,
            "baseCommit": "base",
            "status": "needs_repair",
            "affectedPaths": ["src/demo.py"],
            "diff": "--- a/src/demo.py\n+++ b/src/demo.py\n@@ -0,0 +1 @@\n+bad\n",
        }
    )
    repair = repository.create_repair_work_package(
        {
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "sourcePatchSetIds": [source_patch.id],
            "appliedPatchSetIds": [],
            "repairGoal": "Repair bad patch",
            "error": {"status": "conflict"},
        }
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    materialized = await activities.materialize_repair_work_package_task(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "repair_package_id": repair.id,
            "target": {"headCommit": "head"},
            "failure": {"status": "conflict"},
        }
    )
    materialized_repair = repository.get_repair_work_package(repair.id)
    links = repository.list_materialized_task_links_for_task(materialized["task_id"])
    repair_task = repository.get_task(materialized["task_id"])

    assert materialized_repair.status == REPAIR_PACKAGE_STATUS_MATERIALIZED
    assert materialized_repair.created_task_id == materialized["task_id"]
    assert materialized_repair.attempt_count == 1
    assert any(link.link_type == "repair_task" for link in links)
    assert "REPAIR_CONTEXT" in repair_task.description

    replacement = repository.create_patch_set(
        {
            "id": "patch-replacement",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-source",
            "producingTaskId": materialized["task_id"],
            "baseCommit": "head",
            "status": "pending",
            "affectedPaths": ["src/demo.py"],
            "diff": "--- a/src/demo.py\n+++ b/src/demo.py\n@@ -0,0 +1 @@\n+good\n",
            "supersedesPatchSetId": source_patch.id,
        }
    )
    resolved = await activities.resolve_repair_work_package_from_task(
        {
            "repair_package_id": repair.id,
            "task_id": materialized["task_id"],
            "child_result": {"normalized_status": "succeeded"},
        }
    )

    assert resolved["status"] == REPAIR_PACKAGE_STATUS_RESOLVED
    assert resolved["patch_set"]["id"] == replacement.id
    assert repository.get_repair_work_package(repair.id).produced_patch_set_id == replacement.id
    assert repository.get_patch_set(source_patch.id).status == "superseded"


async def test_create_full_verification_repair_package_activity(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Repair", "D:/repo/repair")
    work_item = repository.create_work_item(project_id=project.id, title="Repair full verification")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    run = repository.start_integration_run(project_id=project.id, work_item_id=work_item.id, plan_id=approved.plan.id, status="running")
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.create_repair_work_package_for_integration_failure(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "applied_patch_set_ids": ["patch-a"],
            "verification": {"status": "failed", "commands": ["pytest"], "result": {"passed": False}},
            "failure_status": "full_verification_failed",
            "options": {"max_repair_attempts": 3},
        }
    )
    repair = result["repair_package"]
    persisted_run = repository.get_integration_run(run.id)

    assert result["status"] == "needs_repair"
    assert repair["source_patch_set_ids"] == ["patch-a"]
    assert repair["max_repair_attempts"] == 3
    assert persisted_run.repair_package_ids == [repair["id"]]


async def test_run_task_graph_injects_materialized_integration_base(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Planning", "D:/repo/planning", default_branch="master")
    work_item = repository.create_work_item(project_id=project.id, title="Use integrated base")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    materialized = repository.materialize_work_item_plan(work_item.id, detail.plan.id)
    linked = materialized.links[0]
    repository.upsert_project_state(
        project_id=project.id,
        key=work_item_plan_integration_state_key(work_item.id, approved.plan.id),
        value={
            "headRef": "task-manager/integration/wi/plan",
            "headCommit": "head123",
            "lastIntegrationRunId": "integration-1",
        },
    )
    workflow_run = repository.create_workflow_run(task_id=linked.task_id, status=WORKFLOW_RUN_RUNNING)
    captured_project = None

    def fake_run_langgraph_task(*, task_id, title, description, project=None, callbacks=None, workflow=None, initial_artifacts=None, entrypoint=None, initial_status=None):
        nonlocal captured_project
        captured_project = project
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph_for_workflow_run(linked.task_id, workflow_run.id)

    assert captured_project["base_ref"] == "task-manager/integration/wi/plan"
    assert captured_project["base_commit"] == "head123"
    assert captured_project["integration_run_id"] == "integration-1"
    assert captured_project["original_default_branch"] == "master"


def init_git_repo(path):
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "checkout", "-b", "main"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=path, check=True, capture_output=True, text=True)


def git_head(path):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def git_commit_all(path, message):
    subprocess.run(["git", "add", "--all"], cwd=path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", message], cwd=path, check=True, capture_output=True, text=True)
    return git_head(path)


async def test_real_git_integration_target_keeps_src_prefix_from_bare_diff(sqlite_path, tmp_path, monkeypatch):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    init_git_repo(repo_path)
    (repo_path / "src").mkdir()
    (repo_path / "src" / "a.txt").write_text("old\n", encoding="utf-8")
    base_commit = git_commit_all(repo_path, "initial")
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Git", str(repo_path), default_branch="main")
    task = repository.create_task("Patch producer", "Produce patch", project_id=project.id)
    work_item = repository.create_work_item(project_id=project.id, title="Apply patch")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    patch = repository.create_patch_set(
        {
            "id": "patch-git-src",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-git",
            "producingTaskId": task.id,
            "baseCommit": base_commit,
            "diff": "--- src/a.txt\n+++ src/a.txt\n@@ -1 +1 @@\n-old\n+new\n",
            "affectedPaths": ["src/a.txt"],
        }
    )
    run = repository.start_integration_run(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        status="running",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    target = await activities.prepare_integration_target(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "options": {},
        }
    )
    apply_result = await activities.apply_patch_set_to_integration_target(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "patch_set": activities._patch_set_payload(patch),
            "target": target,
            "options": {},
        }
    )

    assert apply_result["status"] == "applied"
    assert (Path(target["worktreePath"]) / "src" / "a.txt").read_text(encoding="utf-8") == "new\n"
    assert not (Path(target["worktreePath"]) / "a.txt").exists()


async def test_real_git_integration_target_applies_inline_diff(sqlite_path, tmp_path, monkeypatch):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    init_git_repo(repo_path)
    (repo_path / "a.txt").write_text("old\n", encoding="utf-8")
    base_commit = git_commit_all(repo_path, "initial")
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Git", str(repo_path), default_branch="main")
    task = repository.create_task("Patch producer", "Produce patch", project_id=project.id)
    work_item = repository.create_work_item(project_id=project.id, title="Apply patch")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    patch = repository.create_patch_set(
        {
            "id": "patch-git-1",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-git",
            "producingTaskId": task.id,
            "baseCommit": base_commit,
            "diff": "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n",
            "affectedPaths": ["a.txt"],
        }
    )
    run = repository.start_integration_run(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        status="running",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    target = await activities.prepare_integration_target(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "options": {},
        }
    )
    apply_result = await activities.apply_patch_set_to_integration_target(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "patch_set": activities._patch_set_payload(patch),
            "target": target,
            "options": {},
        }
    )
    updated_target = {**target, "headCommit": apply_result["targetCommitAfter"]}
    await activities.mark_patch_set_applied(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "patch_set_id": patch.id,
            "target": updated_target,
        }
    )

    assert target["mode"] == "git_worktree"
    assert apply_result["status"] == "applied"
    assert apply_result["targetCommitBefore"] == base_commit
    assert apply_result["targetCommitAfter"] != base_commit
    assert (repo_path / ".task-manager" / "integration").exists()
    assert repository.get_integration_run(run.id).target_head_commit == apply_result["targetCommitAfter"]

    verification = await activities.run_full_integration_verification(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "target": updated_target,
            "options": {},
        }
    )
    assert verification["finalCommit"] == apply_result["targetCommitAfter"]
    recorded = await activities.record_integration_full_verification(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "verification": verification,
        }
    )
    delivery = await activities.deliver_integration_result_to_project_worktree(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "verification": recorded,
            "target": updated_target,
            "options": {},
        }
    )
    completed = await activities.complete_integration_arbiter_run(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "verification": recorded,
            "target": updated_target,
            "applied_patch_set_ids": [patch.id],
            "delivery": delivery,
            "options": {"mark_work_item_completed": False, "persist_integration_state": True},
        }
    )
    state = repository.get_project_state(project.id, work_item_plan_integration_state_key(work_item.id, approved.plan.id))

    assert delivery["status"] == "delivered"
    assert delivery["targetCommitBefore"] == base_commit
    assert delivery["targetCommitAfter"] == apply_result["targetCommitAfter"]
    assert (repo_path / "a.txt").read_text(encoding="utf-8") == "new\n"
    assert git_head(repo_path) == apply_result["targetCommitAfter"]
    assert subprocess.run(["git", "status", "--porcelain"], cwd=repo_path, check=True, capture_output=True, text=True).stdout == ""
    assert completed["status"] == "passed"
    assert state.value["delivery"]["status"] == "delivered"
    assert state.value["delivery"]["targetCommitAfter"] == apply_result["targetCommitAfter"]


async def test_delivery_blocks_dirty_target_repository(sqlite_path, tmp_path, monkeypatch):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    init_git_repo(repo_path)
    (repo_path / "a.txt").write_text("old\n", encoding="utf-8")
    base_commit = git_commit_all(repo_path, "initial")
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Git Dirty", str(repo_path), default_branch="main")
    task = repository.create_task("Patch producer", "Produce patch", project_id=project.id)
    work_item = repository.create_work_item(project_id=project.id, title="Apply patch")
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    approved = repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    patch = repository.create_patch_set(
        {
            "id": "patch-git-dirty",
            "workItemId": work_item.id,
            "planId": approved.plan.id,
            "workPackageId": "pkg-git",
            "producingTaskId": task.id,
            "baseCommit": base_commit,
            "diff": "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n",
            "affectedPaths": ["a.txt"],
        }
    )
    run = repository.start_integration_run(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=approved.plan.id,
        status="running",
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    target = await activities.prepare_integration_target(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "options": {},
        }
    )
    apply_result = await activities.apply_patch_set_to_integration_target(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "patch_set": activities._patch_set_payload(patch),
            "target": target,
            "options": {},
        }
    )
    updated_target = {**target, "headCommit": apply_result["targetCommitAfter"]}
    (repo_path / "local.txt").write_text("local change\n", encoding="utf-8")

    delivery = await activities.deliver_integration_result_to_project_worktree(
        {
            "project_id": project.id,
            "work_item_id": work_item.id,
            "plan_id": approved.plan.id,
            "integration_run_id": run.id,
            "verification": {"status": "passed", "delivery_allowed": True, "final_commit": apply_result["targetCommitAfter"]},
            "target": updated_target,
            "options": {},
        }
    )

    assert delivery["status"] == "blocked"
    assert delivery["reason"] == "target_repository_dirty"
    assert (repo_path / "a.txt").read_text(encoding="utf-8") == "old\n"
    assert (repo_path / "local.txt").read_text(encoding="utf-8") == "local change\n"
    assert git_head(repo_path) == base_commit


async def test_delivery_rejects_when_verification_does_not_allow_delivery(sqlite_path, tmp_path, monkeypatch):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    init_git_repo(repo_path)
    (repo_path / "a.txt").write_text("old\n", encoding="utf-8")
    base_commit = git_commit_all(repo_path, "initial")
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="always_skip")
    project = repository.create_project("Git Rejected", str(repo_path), default_branch="main")
    patch_activity_repository(monkeypatch, sqlite_path)

    delivery = await activities.deliver_integration_result_to_project_worktree(
        {
            "project_id": project.id,
            "work_item_id": "work-item",
            "plan_id": "plan",
            "integration_run_id": "integration-run",
            "verification": {"status": "failed", "delivery_allowed": False, "final_commit": base_commit},
            "target": {"mode": "git_worktree", "repoPath": str(repo_path), "worktreePath": str(repo_path), "headCommit": base_commit},
            "options": {},
        }
    )

    assert delivery["status"] == "rejected"
    assert delivery["reason"] == "delivery_not_allowed"
    assert git_head(repo_path) == base_commit


async def test_run_task_graph_passes_selected_workflow_definition(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    task = repository.create_task(
        "Static files",
        "Use selected workflow",
        workflow_id="static_file_generation",
        workflow_version=1,
    )
    captured_workflow = None

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        workflow=None,
        callbacks=None,
    ):
        nonlocal captured_workflow
        captured_workflow = workflow
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    assert captured_workflow is not None
    assert captured_workflow.metadata.id == "static_file_generation"
    workflow_run = repository.get_latest_workflow_run_for_task(task.id)
    assert workflow_run is not None
    assert workflow_run.workflow_id == "static_file_generation"


async def test_run_task_graph_missing_project_raises_value_error(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")
    with open_connection(sqlite_path) as connection:
        connection.execute("UPDATE tasks SET project_id = ? WHERE id = ?", ("missing", task.id))
    patch_activity_repository(monkeypatch, sqlite_path)

    with pytest.raises(ValueError, match="Project not found: missing"):
        await activities.run_task_graph(task.id)


async def test_run_task_graph_simulated_mode_skips_real_graph(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Simulate execution")
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "get_settings",
        lambda: Settings(sqlite_path=sqlite_path, task_graph_runner_mode="simulated"),
    )

    def fail_real_graph(**_kwargs):
        raise AssertionError("real graph runner should not be called")

    monkeypatch.setattr(activities, "run_langgraph_task", fail_real_graph)

    result = await activities.run_task_graph(task.id)

    assert result == {"task_id": task.id, "status": TASK_STATUS_SUCCEEDED, "artifact_count": 1}
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert [artifact.type for artifact in detail.artifacts] == ["VERIFY_RESULT"]
    artifact = detail.artifacts[0]
    assert artifact.payload["simulated"] is True
    assert artifact.payload["runner_mode"] == "simulated"
    assert artifact.payload["task_id"] == task.id
    assert artifact.payload["status"] == TASK_STATUS_SUCCEEDED
    assert artifact.payload["passed"] is True
    assert artifact.workflow_run_id == repository.get_latest_workflow_run_for_task(task.id).id
    event_types = [event.type for event in detail.events]
    assert "GRAPH_STEP_STARTED" in event_types
    assert "GRAPH_STEP_COMPLETED" in event_types
    assert "VERIFY_COMPLETED" in event_types


async def test_run_task_graph_simulated_mode_can_fail_task(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Simulate failure")
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "get_settings",
        lambda: Settings(
            sqlite_path=sqlite_path,
            task_graph_runner_mode="simulated",
            task_graph_simulated_failed_task_ids=task.id,
        ),
    )

    result = await activities.run_task_graph(task.id)
    finalized = await activities.finalize_task(result)

    assert result == {"task_id": task.id, "status": TASK_STATUS_FAILED, "artifact_count": 1}
    assert finalized["status"] == TASK_STATUS_FAILED
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_FAILED
    assert detail.workflow_runs[0].status == WORKFLOW_RUN_FAILED
    assert detail.artifacts[0].payload["simulated"] is True
    assert detail.artifacts[0].payload["status"] == TASK_STATUS_FAILED
    assert any(event.type == "GRAPH_STEP_FAILED" for event in detail.events)
    assert any(event.type == "VERIFY_FAILED" for event in detail.events)


async def test_run_task_graph_simulated_delay_allows_overlapping_runs(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    first = repository.create_task("First", "Simulate first")
    second = repository.create_task("Second", "Simulate second")
    first_run = repository.create_workflow_run(task_id=first.id, status=WORKFLOW_RUN_RUNNING)
    second_run = repository.create_workflow_run(task_id=second.id, status=WORKFLOW_RUN_RUNNING)
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "get_settings",
        lambda: Settings(
            sqlite_path=sqlite_path,
            task_graph_runner_mode="simulated",
            task_graph_simulated_delay_seconds=0.1,
        ),
    )

    started_at = time.monotonic()
    results = await asyncio.gather(
        activities.run_task_graph_for_workflow_run(first.id, first_run.id),
        activities.run_task_graph_for_workflow_run(second.id, second_run.id),
    )
    elapsed = time.monotonic() - started_at

    assert [result["status"] for result in results] == [TASK_STATUS_SUCCEEDED, TASK_STATUS_SUCCEEDED]
    assert [result["artifact_count"] for result in results] == [1, 1]
    # Allow scheduler and SQLite overhead on slower CI/Windows runs while still
    # proving the two 0.1s simulated sleeps did not run serially for seconds.
    assert elapsed < 1.5
    assert repository.list_artifacts_for_workflow_runs([first_run.id])[0].payload["simulated"] is True
    assert repository.list_artifacts_for_workflow_runs([second_run.id])[0].payload["simulated"] is True


async def test_run_task_graph_stops_before_review_when_tests_fail(
    sqlite_path,
    monkeypatch,
):
    repository = TaskRepository(sqlite_path)
    workflow_yaml = """
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: failing-tests
  version: 1
  name: Failing Tests
spec:
  entrypoint: verify
  permissions:
    llm:
      allow: true
    commands:
      allow:
        - argv: ["python"]
        - profile: claude_patch
  nodes:
    - id: verify
      uses: builtin:run_tests
      with:
        argv: ["python", "-m", "pytest"]
    - id: review
      uses: builtin:agent_review
      needs: ["verify"]
      with: {}
"""
    repository.create_workflow_definition(workflow_yaml, is_active=True)
    task = repository.create_task(
        "Demo",
        "Run tests then review",
        workflow_id="failing-tests",
        workflow_version=1,
    )
    workflow_run = repository.create_workflow_run(
        task_id=task.id,
        status=WORKFLOW_RUN_RUNNING,
    )

    monkeypatch.setattr(
        platform.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv,
            1,
            stdout="1 failed\n",
            stderr="failed\n",
        ),
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.run_task_graph_for_workflow_run(task.id, workflow_run.id)
    await activities.finalize_task(result)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert result["status"] == TASK_STATUS_FAILED
    assert detail.task.status == TASK_STATUS_FAILED
    assert detail.workflow_runs[0].status == WORKFLOW_RUN_FAILED
    assert [artifact.type for artifact in detail.artifacts] == ["TEST_RESULT"]
    assert detail.artifacts[0].payload["passed"] is False
    assert detail.artifacts[0].payload["exit_code"] == 1
    assert detail.artifacts[0].payload["node_id"] == "verify"

    with open_connection(sqlite_path) as connection:
        rows = connection.execute(
            """
            SELECT node_id, status
            FROM workflow_node_runs
            WHERE workflow_run_id = ?
            ORDER BY created_at ASC
            """,
            (workflow_run.id,),
        ).fetchall()
    assert [(row["node_id"], row["status"]) for row in rows] == [("verify", "FAILED")]
    assert any(event.type == "VERIFY_FAILED" for event in detail.events)
    verify_event = next(event for event in detail.events if event.type == "VERIFY_FAILED")
    assert verify_event.payload["artifact_type"] == "TEST_RESULT"
    assert verify_event.payload["passed"] is False


async def test_run_task_graph_records_node_runs_for_yaml_node_identity(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run real graph")
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        task_graph,
        "run_verification_command",
        lambda *args, **kwargs: {
            "command": "python -m pytest",
            "stdout": "",
            "stderr": "failed",
            "exit_code": 1,
            "passed": False,
        },
    )

    await activities.run_task_graph(task.id)

    workflow_run = repository.get_latest_workflow_run_for_task(task.id)
    assert workflow_run is not None
    with open_connection(sqlite_path) as connection:
        rows = connection.execute(
            """
            SELECT node_id, node_type, status
            FROM workflow_node_runs
            WHERE workflow_run_id = ?
            ORDER BY created_at ASC
            """,
            (workflow_run.id,),
        ).fetchall()
    assert [row["node_id"] for row in rows] == ["intake", "explore", "plan", "verify"]
    assert rows[0]["node_type"] == "builtin:intake"
    assert [row["status"] for row in rows] == ["SUCCEEDED", "SUCCEEDED", "SUCCEEDED", "FAILED"]


async def test_run_task_graph_persists_verify_completed_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        artifact = graph_artifact(
            artifact_type="VERIFY_RESULT",
            name="Verification result",
            stage="VERIFY",
            sequence=4,
            payload={
                "command": "python -m pytest",
                "stdout": "passed",
                "stderr": "",
                "exit_code": 0,
                "passed": True,
            },
        )
        emit_artifact(callbacks, task_id, artifact)
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[artifact])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    result = await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert result == {"task_id": task.id, "status": "SUCCEEDED", "artifact_count": 1}
    assert detail is not None
    assert [artifact.type for artifact in detail.artifacts] == ["VERIFY_RESULT"]
    assert detail.artifacts[0].payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "COMPLETED",
        "command": "python -m pytest",
        "stdout": "passed",
        "stderr": "",
        "exit_code": 0,
        "passed": True,
        "artifact_type": "VERIFY_RESULT",
        "task_id": task.id,
        "workflow_run_id": detail.workflow_runs[0].id,
        "validation_errors": [],
    }
    started_event = detail.events[1]
    assert started_event.type == "GRAPH_STEP_STARTED"
    assert started_event.payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "STARTED",
        "sequence": 4,
        "artifact_type": "VERIFY_RESULT",
        "workflow_run_id": detail.workflow_runs[0].id,
    }
    verify_event = detail.events[-1]
    assert verify_event.type == "VERIFY_COMPLETED"
    assert verify_event.payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "COMPLETED",
        "artifact_id": detail.artifacts[0].id,
        "artifact_type": "VERIFY_RESULT",
        "workflow_run_id": detail.workflow_runs[0].id,
        "passed": True,
        "accepted": True,
        "allowed_exit_code": False,
        "exit_code": 0,
        "command": "python -m pytest",
        "summary": None,
    }


async def test_mark_task_failed_marks_running_node_failed_for_activity_timeout(
    sqlite_path,
    monkeypatch,
):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Timeout", "Agent timed out")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="implement_in_worktree",
        node_type="builtin:agent_implement_in_worktree",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_failed(task.id, "Activity task timed out")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_FAILED
    assert detail.workflow_runs[0].status == WORKFLOW_RUN_FAILED
    assert detail.workflow_node_runs[0].status == "FAILED"
    assert detail.workflow_node_runs[0].error["error_type"] == "TemporalActivityTimeout"
    graph_failed = [event for event in detail.events if event.type == "GRAPH_STEP_FAILED"]
    assert len(graph_failed) == 1
    assert graph_failed[0].payload["node_id"] == "implement_in_worktree"
    task_failed = [event for event in detail.events if event.type == "TASK_FAILED"][-1]
    assert task_failed.payload["reason"] == (
        "Graph step failed: TemporalActivityTimeout: "
        "Graph activity timed out while node implement_in_worktree was RUNNING"
    )


async def test_mark_task_failed_timeout_event_is_idempotent(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Timeout", "Agent timed out")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    repository.start_workflow_node_run(
        workflow_run_id=workflow_run.id,
        node_id="implement_in_worktree",
        node_type="builtin:agent_implement_in_worktree",
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    await activities.mark_task_failed(task.id, "Activity task timed out")
    await activities.mark_task_failed(task.id, "Activity task timed out")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    graph_failed = [event for event in detail.events if event.type == "GRAPH_STEP_FAILED"]
    assert len(graph_failed) == 1
    with open_connection(sqlite_path) as connection:
        row = connection.execute(
            "SELECT idempotency_key FROM task_events WHERE id = ?",
            (graph_failed[0].id,),
        ).fetchone()
    assert row["idempotency_key"] == (
        f"graph-timeout-node-failed:{workflow_run.id}:implement_in_worktree"
    )


async def test_run_task_graph_persists_verify_failed_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        artifact = graph_artifact(
            artifact_type="VERIFY_RESULT",
            name="Verification result",
            stage="VERIFY",
            stage_status="FAILED",
            sequence=4,
            payload={
                "command": "python -m pytest",
                "stdout": "",
                "stderr": "failed",
                "exit_code": 1,
                "passed": False,
            },
        )
        emit_artifact(callbacks, task_id, artifact)
        return GraphResult(task_id=task_id, status="FAILED", artifacts=[artifact])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.artifacts[0].payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "FAILED",
        "command": "python -m pytest",
        "stdout": "",
        "stderr": "failed",
        "exit_code": 1,
        "passed": False,
        "artifact_type": "VERIFY_RESULT",
        "task_id": task.id,
        "workflow_run_id": detail.workflow_runs[0].id,
        "validation_errors": [],
    }
    completed_event = next(event for event in detail.events if event.type == "GRAPH_STEP_COMPLETED")
    assert completed_event.payload["stage"] == "VERIFY"
    assert completed_event.payload["stage_status"] == "FAILED"
    verify_event = detail.events[-1]
    assert verify_event.type == "VERIFY_FAILED"
    assert verify_event.payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "FAILED",
        "artifact_id": detail.artifacts[0].id,
        "artifact_type": "VERIFY_RESULT",
        "workflow_run_id": detail.workflow_runs[0].id,
        "passed": False,
        "accepted": False,
        "allowed_exit_code": False,
        "exit_code": 1,
        "command": "python -m pytest",
        "summary": None,
    }


async def test_run_task_graph_persists_accepted_no_tests_as_verify_completed(
    sqlite_path, monkeypatch
):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Run verification")

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        artifact = graph_artifact(
            artifact_type="TEST_RESULT",
            name="Test result",
            stage="VERIFY",
            stage_status="SKIPPED",
            sequence=4,
            payload={
                "command": "python -m pytest",
                "stdout": "collected 0 items\nno tests ran\n",
                "stderr": "",
                "exit_code": 5,
                "passed": False,
                "accepted": True,
                "allowed_exit_code": True,
                "summary": "Test command collected no tests.",
            },
        )
        emit_artifact(callbacks, task_id, artifact)
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[artifact])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.artifacts[0].payload["stage_status"] == "SKIPPED"
    completed_event = next(event for event in detail.events if event.type == "GRAPH_STEP_COMPLETED")
    assert completed_event.payload["stage"] == "VERIFY"
    assert completed_event.payload["stage_status"] == "SKIPPED"
    assert all(event.type != "VERIFY_FAILED" for event in detail.events)
    verify_event = detail.events[-1]
    assert verify_event.type == "VERIFY_COMPLETED"
    assert verify_event.payload == {
        "schema_version": 1,
        "stage": "VERIFY",
        "stage_status": "SKIPPED",
        "artifact_id": detail.artifacts[0].id,
        "artifact_type": "TEST_RESULT",
        "workflow_run_id": detail.workflow_runs[0].id,
        "passed": False,
        "accepted": True,
        "allowed_exit_code": True,
        "exit_code": 5,
        "command": "python -m pytest",
        "summary": "Test command collected no tests.",
    }


async def test_run_task_graph_uses_explicit_plan_and_deliver_stages(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Check stages")

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        artifacts = [
            graph_artifact(
                artifact_type="IMPLEMENT_PLAN",
                name="Implementation plan",
                stage="PLAN",
                sequence=3,
                payload={"steps": ["Do it"]},
            ),
            graph_artifact(
                artifact_type="DELIVERY_REPORT",
                name="Delivery report",
                stage="DELIVER",
                sequence=5,
                payload={"status": "SUCCEEDED"},
            ),
        ]
        for artifact in artifacts:
            emit_artifact(callbacks, task_id, artifact)
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=artifacts)

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    completed_events = [event for event in detail.events if event.type == "GRAPH_STEP_COMPLETED"]
    assert [event.payload["stage"] for event in completed_events] == ["PLAN", "DELIVER"]
    assert [event.payload["artifact_type"] for event in completed_events] == [
        "IMPLEMENT_PLAN",
        "DELIVERY_REPORT",
    ]


async def test_run_task_graph_persists_progress_before_graph_returns(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Check live progress")

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        artifact = graph_artifact(
            artifact_type="IMPLEMENT_PLAN",
            name="Implementation plan",
            stage="PLAN",
            sequence=3,
            payload={"steps": ["Do it"]},
        )
        emit_artifact(callbacks, task_id, artifact)

        detail = repository.get_task_detail(task.id)
        assert detail is not None
        assert [event.type for event in detail.events] == [
            "TASK_CREATED",
            "GRAPH_STEP_STARTED",
            "ARTIFACT_CREATED",
            "GRAPH_STEP_COMPLETED",
        ]
        assert [artifact.type for artifact in detail.artifacts] == ["IMPLEMENT_PLAN"]

        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[artifact])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph(task.id)


async def test_run_task_graph_persists_step_failed_event(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail graph")

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        event = GraphStepEvent(
            task_id=task_id,
            stage="EXPLORE",
            stage_status="FAILED",
            sequence=2,
            artifact_type="EXPLORE_REPORT",
        )
        callbacks.on_step_started(event)
        callbacks.on_step_failed(event, RuntimeError("explore failed"))
        raise RuntimeError("explore failed")

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    try:
        await activities.run_task_graph(task.id)
    except RuntimeError as exc:
        assert str(exc) == "explore failed"
    else:
        raise AssertionError("Expected graph failure")

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    failed_event = detail.events[-1]
    assert failed_event.type == "GRAPH_STEP_FAILED"
    assert failed_event.payload == {
        "schema_version": 1,
        "stage": "EXPLORE",
        "stage_status": "FAILED",
        "sequence": 2,
        "artifact_type": "EXPLORE_REPORT",
        "error_type": "RuntimeError",
        "error": "explore failed",
        "workflow_run_id": detail.workflow_runs[0].id,
    }


async def test_run_task_graph_persists_agent_timeout_diagnostics(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Fail graph")
    failure = AgentBackendTimeoutError(
        "Agent CLI timed out after 600 seconds",
        diagnostics={
            "backend_type": "local_cli",
            "failure_kind": "local_cli_timeout_no_output",
            "timeout_seconds": 600,
            "stdout_bytes": 0,
            "stderr_bytes": 0,
            "no_output": True,
            "stalled_before_first_output": True,
            "retryable": False,
        },
    )

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
    ):
        event = GraphStepEvent(
            task_id=task_id,
            stage="IMPLEMENT",
            stage_status="FAILED",
            sequence=3,
            artifact_type="IMPLEMENT_RESULT",
            node_id="implement_in_worktree",
            node_type="builtin:agent_implement_in_worktree",
        )
        callbacks.on_step_started(event)
        callbacks.on_step_failed(event, failure)
        raise failure

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    with pytest.raises(AgentBackendTimeoutError):
        await activities.run_task_graph(task.id)

    detail = repository.get_task_detail(task.id)
    assert detail is not None
    node_run = detail.workflow_node_runs[0]
    assert node_run.status == "FAILED"
    assert node_run.error["error_type"] == "AgentBackendTimeoutError"
    assert node_run.error["diagnostics"]["failure_kind"] == "local_cli_timeout_no_output"
    assert node_run.error["diagnostics"]["stdout_bytes"] == 0
    assert node_run.error["safe_retry"]["activity_retry_safe"] is False
    failed_event = detail.events[-1]
    assert failed_event.type == "GRAPH_STEP_FAILED"
    assert failed_event.payload["node_run_id"] == node_run.id
    assert failed_event.payload["diagnostics"]["stalled_before_first_output"] is True
    assert failed_event.payload["safe_retry"]["retry_entrypoint"] == "implement_in_worktree"


async def test_pipeline_activities_run_distinct_steps_in_order(sqlite_path, monkeypatch):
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
    seen_steps = []

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
        workflow=None,
    ):
        seen_steps.append(project.get("pipeline_step_order"))
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    plan = await activities.plan_task_execution(task.id)
    results = []
    for step in plan["steps"]:
        started = await activities.start_pipeline_step(task.id, step["step_order"], results)
        result = await activities.run_task_graph_for_workflow_run(
            task.id,
            started["workflow_run_id"],
        )
        results.append(await activities.complete_pipeline_step(result))
    final = await activities.finalize_pipeline_task(task.id, results)

    assert seen_steps == [1, 2, 3]
    assert final["status"] == TASK_STATUS_SUCCEEDED
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_SUCCEEDED
    assert [run.pipeline_step_order for run in detail.workflow_runs] == [1, 2, 3]
    assert {run.status for run in detail.workflow_runs} == {"SUCCEEDED"}


async def test_run_task_graph_injects_human_gate_decisions(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task("Demo", "Inject approvals")
    workflow_run = repository.create_workflow_run(task_id=task.id, status=WORKFLOW_RUN_RUNNING)
    approval = repository.create_approval_request(
        project_id=task.project_id,
        risk_level="high",
        risk_reason="Review diff",
        task_id=task.id,
        workflow_id=task.workflow_id,
        workflow_run_id=workflow_run.id,
        metadata={
            "kind": "HUMAN_GATE",
            "gate_type": "diff_review",
            "artifact_id": 123,
            "display_artifacts": [{"node": "review", "artifact_type": "DIFF_REVIEW_PACKAGE"}],
        },
    )
    repository.approve_approval_request(approval.id, approved_by="alice", reason="ok")
    captured_project = {}

    def fake_run_langgraph_task(*, task_id, title, description, project=None, callbacks=None, workflow=None, initial_artifacts=None):
        captured_project.update(project or {})
        return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    await activities.run_task_graph_for_workflow_run(task.id, workflow_run.id)

    decisions = captured_project["human_gate_decisions"]
    assert decisions[0]["approval_request_id"] == approval.id
    assert decisions[0]["gate_type"] == "diff_review"
    assert decisions[0]["status"] == APPROVAL_STATUS_APPROVED
    assert decisions[0]["decided_by"] == "alice"
    assert decisions[0]["decision_reason"] == "ok"
    assert decisions[0]["linked_artifact"] == {
        "artifact_id": 123,
        "display_artifacts": [{"node": "review", "artifact_type": "DIFF_REVIEW_PACKAGE"}],
    }



async def test_pipeline_hydrates_artifacts_from_successful_previous_steps(sqlite_path, monkeypatch):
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
    captured_initial_artifacts = []

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
        workflow=None,
        initial_artifacts=None,
    ):
        initial_artifacts = list(initial_artifacts or [])
        captured_initial_artifacts.append(initial_artifacts)
        if project.get("pipeline_step_order") == 1:
            artifact = graph_artifact(
                artifact_type="REQUIREMENT_PACKAGE",
                name="Requirement package",
                stage="PLAN",
                payload={"node_id": "requirement_breakdown", "package": "Goal: ship it"},
            )
            emit_artifact(callbacks, task_id, artifact)
            return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[artifact])
        if project.get("pipeline_step_order") == 2:
            artifact = graph_artifact(
                artifact_type="IMPLEMENTATION_PLAN",
                name="Implementation plan",
                stage="PLAN",
                sequence=len(initial_artifacts) + 1,
                payload={"node_id": "plan_implementation", "plan": "Do it safely"},
            )
            emit_artifact(callbacks, task_id, artifact)
            return GraphResult(task_id=task_id, status="SUCCEEDED", artifacts=[*initial_artifacts, artifact])
        artifact = graph_artifact(
            artifact_type="IMPLEMENT_RESULT",
            name="Implementation result",
            stage="IMPLEMENT",
            sequence=len(initial_artifacts) + 1,
            payload={"node_id": "implement_in_worktree", "status": "ok"},
        )
        emit_artifact(callbacks, task_id, artifact)
        return GraphResult(
            task_id=task_id,
            status="SUCCEEDED",
            artifacts=[*initial_artifacts, artifact],
        )

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    first = await activities.start_pipeline_step(task.id, 1, [])
    first_result = await activities.run_task_graph_for_workflow_run(
        task.id,
        first["workflow_run_id"],
    )
    await activities.complete_pipeline_step(first_result)
    second = await activities.start_pipeline_step(task.id, 2, [first_result])
    second_result = await activities.run_task_graph_for_workflow_run(
        task.id,
        second["workflow_run_id"],
    )
    await activities.complete_pipeline_step(second_result)
    third = await activities.start_pipeline_step(task.id, 3, [first_result, second_result])
    await activities.run_task_graph_for_workflow_run(
        task.id,
        third["workflow_run_id"],
    )

    assert first_result["artifact_count"] == 1
    assert second_result["artifact_count"] == 1
    assert captured_initial_artifacts[0] == []
    assert captured_initial_artifacts[1][0]["type"] == "REQUIREMENT_PACKAGE"
    assert captured_initial_artifacts[1][0]["sequence"] == 1
    assert captured_initial_artifacts[1][0]["payload"]["node_id"] == "requirement_breakdown"
    assert captured_initial_artifacts[1][0]["payload"]["package"] == "Goal: ship it"
    assert [artifact["type"] for artifact in captured_initial_artifacts[2]] == [
        "REQUIREMENT_PACKAGE",
        "IMPLEMENTATION_PLAN",
    ]
    assert captured_initial_artifacts[2][1]["payload"]["node_id"] == "plan_implementation"
    assert captured_initial_artifacts[2][1]["payload"]["plan"] == "Do it safely"


async def test_complete_pipeline_step_creates_human_gate_approval(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Confirm requirements",
        pipeline_steps=[
            {
                "step_key": "requirements",
                "step_name": "Requirements",
                "workflow_id": "requirement_breakdown",
            },
            {
                "step_key": "implementation_planning",
                "step_name": "Implementation planning",
                "workflow_id": "implementation_planning",
            },
            {"step_key": "implement", "step_name": "Implement", "workflow_id": "default_builtin"},
            {"step_key": "integrate", "step_name": "Integrate", "workflow_id": "default_builtin"},
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_human_gate_policy_config",
        lambda settings=None: HumanGatePolicyConfig.model_validate(
            {"task_workflow": {"human_gate_mode": "always_require"}}
        ),
    )
    started = await activities.start_pipeline_step(task.id, 2, [])
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="确认实现方案",
        stage="PLAN",
        payload={
            "gate_type": "design_review",
            "title": "确认实现方案",
            "prompt": "请确认该实现方案是否合理。",
            "risk_level": "medium",
            "allowed_actions": ["approve", "request_changes", "reject"],
            "on_approve": "continue",
            "on_request_changes": "needs_human",
            "on_reject": "needs_human",
            "node_id": "design_gate",
            "display_artifacts": [
                {"node": "plan_implementation", "artifact_type": "IMPLEMENTATION_PLAN"}
            ],
        },
    )
    activities.GraphProgressRecorder(
        repository,
        task.id,
        started["workflow_run_id"],
    ).record_artifact_completed(artifact)

    result = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )
    retry_result = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )

    assert result["human_gate"]["gate_type"] == "design_review"
    assert "auto_decision" not in result["human_gate"]
    assert retry_result["human_gate"]["approval_request_id"] == result["human_gate"]["approval_request_id"]
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_WAITING_FOR_APPROVAL
    workflow_run = repository.get_workflow_run(started["workflow_run_id"])
    assert workflow_run is not None
    assert workflow_run.status == WORKFLOW_RUN_WAITING_FOR_APPROVAL
    approvals = repository.list_approval_requests(task_id=task.id)
    assert len(approvals) == 1
    assert approvals[0].status == APPROVAL_STATUS_PENDING
    assert approvals[0].metadata["kind"] == "HUMAN_GATE"


async def test_complete_pipeline_step_creates_diff_review_gate(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Review diff",
        pipeline_steps=[
            {
                "step_key": "diff_review",
                "step_name": "Diff review",
                "workflow_id": "diff_review_with_human_gate",
            },
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    started = await activities.start_pipeline_step(task.id, 1, [])
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="确认代码变更",
        stage="PLAN",
        payload={
            "gate_type": "diff_review",
            "title": "确认代码变更",
            "prompt": "请审核本次代码变更和测试结果，确认是否允许创建 PR。",
            "risk_level": "high",
            "allowed_actions": ["approve", "request_changes", "reject"],
            "on_approve": "continue",
            "on_request_changes": "needs_human",
            "on_reject": "needs_human",
            "node_id": "diff_review_gate",
            "display_artifacts": [
                {"node": "build_diff_review_package", "artifact_type": "DIFF_REVIEW_PACKAGE"}
            ],
        },
    )
    activities.GraphProgressRecorder(
        repository,
        task.id,
        started["workflow_run_id"],
    ).record_artifact_completed(artifact)

    result = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )

    assert result["human_gate"]["gate_type"] == "diff_review"
    approvals = repository.list_approval_requests(task_id=task.id)
    assert len(approvals) == 1
    assert approvals[0].metadata["gate_type"] == "diff_review"
    assert approvals[0].metadata["risk_level"] == "high"
    assert approvals[0].metadata["display_artifacts"] == [
        {"node": "build_diff_review_package", "artifact_type": "DIFF_REVIEW_PACKAGE"}
    ]


async def test_complete_pipeline_step_creates_manual_intervention_gate(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_human_gate_policy_config",
        lambda settings=None: HumanGatePolicyConfig.model_validate(
            {"task_workflow": {"human_gate_mode": "always_require"}}
        ),
    )
    task = repository.create_task(
        "Pipeline",
        "Verify implementation",
        pipeline_steps=[
            {
                "step_key": "verification",
                "step_name": "Verification",
                "workflow_id": "verification_autofix",
            },
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    started = await activities.start_pipeline_step(task.id, 1, [])
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="验证失败，需要人工介入",
        stage="PLAN",
        payload={
            "gate_type": "manual_intervention",
            "title": "验证失败，需要人工介入",
            "prompt": "Agent 已尝试自动修复但仍未通过验证，请确认下一步。",
            "risk_level": "high",
            "allowed_actions": ["request_changes", "reject"],
            "on_approve": "continue",
            "on_request_changes": "needs_human",
            "on_reject": "needs_human",
            "node_id": "verification_autofix",
            "display_artifacts": [
                {"node": "verification_autofix", "artifact_type": "VERIFY_RESULT"},
                {"node": "verification_autofix", "artifact_type": "FAILURE_ANALYSIS"},
                {"node": "verification_autofix", "artifact_type": "FIX_ATTEMPT_LOG"},
            ],
        },
    )
    activities.GraphProgressRecorder(
        repository,
        task.id,
        started["workflow_run_id"],
    ).record_artifact_completed(artifact)

    result = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )

    assert result["human_gate"]["gate_type"] == "manual_intervention"
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_WAITING_FOR_APPROVAL
    workflow_run = repository.get_workflow_run(started["workflow_run_id"])
    assert workflow_run is not None
    assert workflow_run.status == WORKFLOW_RUN_WAITING_FOR_APPROVAL
    approvals = repository.list_approval_requests(task_id=task.id)
    assert len(approvals) == 1
    assert approvals[0].metadata["risk_level"] == "high"
    assert approvals[0].metadata["allowed_actions"] == ["request_changes", "reject"]
    assert approvals[0].metadata["display_artifacts"] == [
        {"node": "verification_autofix", "artifact_type": "VERIFY_RESULT"},
        {"node": "verification_autofix", "artifact_type": "FAILURE_ANALYSIS"},
        {"node": "verification_autofix", "artifact_type": "FIX_ATTEMPT_LOG"},
    ]


async def test_complete_pipeline_step_uses_existing_approved_human_gate_decision(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Review diff",
        pipeline_steps=[
            {
                "step_key": "diff_review",
                "step_name": "Diff review",
                "workflow_id": "diff_review_with_human_gate",
            },
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_human_gate_policy_config",
        lambda settings=None: HumanGatePolicyConfig.model_validate(
            {"task_workflow": {"human_gate_mode": "always_require"}}
        ),
    )
    started = await activities.start_pipeline_step(task.id, 1, [])
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="确认代码变更",
        stage="PLAN",
        payload={
            "gate_type": "diff_review",
            "title": "确认代码变更",
            "prompt": "请审核本次代码变更和测试结果，确认是否允许创建 PR。",
            "risk_level": "high",
            "node_id": "diff_review_gate",
        },
    )
    activities.GraphProgressRecorder(
        repository,
        task.id,
        started["workflow_run_id"],
    ).record_artifact_completed(artifact)
    waiting = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )
    approval_request_id = waiting["human_gate"]["approval_request_id"]
    repository.approve_approval_request(
        approval_request_id,
        approved_by="ui",
        reason="Looks good.",
    )

    decided = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )
    decision_result = await activities.resolve_human_gate_decision(
        task.id,
        decided["human_gate"],
        decided["human_gate"]["auto_decision"],
    )

    decision = decided["human_gate"]["auto_decision"]
    assert decision["action"] == APPROVAL_STATUS_APPROVED
    assert decision["decided_by"] == "ui"
    assert decision["reason"] == "Looks good."
    assert decision["auto_decided"] is False
    assert decision_result["continue"] is True
    assert repository.get_task(task.id).status == TASK_STATUS_RUNNING
    assert repository.get_workflow_run(started["workflow_run_id"]).status == WORKFLOW_RUN_RUNNING
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.events[-2].type == "PIPELINE_STEP_HUMAN_GATE_ALREADY_DECIDED"
    assert detail.events[-1].type == "HUMAN_GATE_APPROVED"


async def test_complete_pipeline_step_uses_existing_changes_requested_human_gate_decision(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Review diff",
        pipeline_steps=[
            {
                "step_key": "diff_review",
                "step_name": "Diff review",
                "workflow_id": "diff_review_with_human_gate",
            },
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(
        activities,
        "resolve_human_gate_policy_config",
        lambda settings=None: HumanGatePolicyConfig.model_validate(
            {"task_workflow": {"human_gate_mode": "always_require"}}
        ),
    )
    started = await activities.start_pipeline_step(task.id, 1, [])
    artifact = graph_artifact(
        artifact_type="HUMAN_GATE_REQUEST",
        name="确认代码变更",
        stage="PLAN",
        payload={
            "gate_type": "diff_review",
            "title": "确认代码变更",
            "prompt": "请审核本次代码变更和测试结果，确认是否允许创建 PR。",
            "risk_level": "high",
            "node_id": "diff_review_gate",
        },
    )
    activities.GraphProgressRecorder(
        repository,
        task.id,
        started["workflow_run_id"],
    ).record_artifact_completed(artifact)
    waiting = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )
    approval_request_id = waiting["human_gate"]["approval_request_id"]
    repository.request_changes_approval_request(
        approval_request_id,
        requested_by="reviewer",
        reason="Please revise.",
    )

    decided = await activities.complete_pipeline_step(
        {
            "task_id": task.id,
            "workflow_run_id": started["workflow_run_id"],
            "status": TASK_STATUS_WAITING_FOR_APPROVAL,
            "artifact_count": 1,
        }
    )
    decision_result = await activities.resolve_human_gate_decision(
        task.id,
        decided["human_gate"],
        decided["human_gate"]["auto_decision"],
    )

    decision = decided["human_gate"]["auto_decision"]
    assert decision["action"] == APPROVAL_STATUS_CHANGES_REQUESTED
    assert decision["decided_by"] == "reviewer"
    assert decision["reason"] == "Please revise."
    assert decision["auto_decided"] is False
    assert decision_result["continue"] is False
    assert repository.get_task(task.id).status == TASK_STATUS_NEEDS_HUMAN
    assert repository.get_workflow_run(started["workflow_run_id"]).status == WORKFLOW_RUN_NEEDS_HUMAN
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.events[-2].type == "PIPELINE_STEP_HUMAN_GATE_ALREADY_DECIDED"
    assert detail.events[-1].type == "HUMAN_GATE_NEEDS_HUMAN"


async def test_resolve_human_gate_decision_updates_task_status(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Confirm requirements",
        pipeline_steps=[
            {"step_key": "requirements", "step_name": "Requirements", "workflow_id": "default_builtin"},
            {"step_key": "implement", "step_name": "Implement", "workflow_id": "default_builtin"},
            {"step_key": "integrate", "step_name": "Integrate", "workflow_id": "default_builtin"},
        ],
    )
    patch_activity_repository(monkeypatch, sqlite_path)
    started = await activities.start_pipeline_step(task.id, 1, [])
    approval = repository.create_approval_request(
        project_id=task.project_id,
        risk_level="medium",
        risk_reason="Confirm requirements",
        task_id=task.id,
        workflow_id=task.workflow_id,
        workflow_run_id=started["workflow_run_id"],
        metadata={"kind": "HUMAN_GATE", "gate_type": "requirement_confirmation"},
    )
    repository.mark_workflow_run_waiting_for_approval(started["workflow_run_id"])

    approved = await activities.resolve_human_gate_decision(
        task.id,
        {"approval_request_id": approval.id, "workflow_run_id": started["workflow_run_id"]},
        {"action": APPROVAL_STATUS_APPROVED, "reason": "ok"},
    )

    assert approved["continue"] is True
    assert repository.get_task(task.id).status == TASK_STATUS_RUNNING
    assert repository.get_workflow_run(started["workflow_run_id"]).status == WORKFLOW_RUN_RUNNING

    second = repository.create_workflow_run_for_task_step(task_id=task.id, step_order=1, input={}, status=WORKFLOW_RUN_RUNNING)
    changes = await activities.resolve_human_gate_decision(
        task.id,
        {"approval_request_id": "approval-2", "workflow_run_id": second.id},
        {"action": APPROVAL_STATUS_CHANGES_REQUESTED, "reason": "revise"},
    )

    assert changes["continue"] is False
    assert repository.get_task(task.id).status == TASK_STATUS_NEEDS_HUMAN
    assert repository.get_workflow_run(second.id).status == WORKFLOW_RUN_NEEDS_HUMAN

    third = repository.create_workflow_run_for_task_step(task_id=task.id, step_order=1, input={}, status=WORKFLOW_RUN_RUNNING)
    rejected = await activities.resolve_human_gate_decision(
        task.id,
        {"approval_request_id": "approval-3", "workflow_run_id": third.id},
        {"action": APPROVAL_STATUS_REJECTED, "reason": "stop"},
    )

    assert rejected["continue"] is False
    assert repository.get_task(task.id).status == TASK_STATUS_NEEDS_HUMAN
    assert repository.get_workflow_run(third.id).status == WORKFLOW_RUN_NEEDS_HUMAN


async def test_finalize_pipeline_task_references_latest_delivery_report(sqlite_path, monkeypatch):
    repository = TaskRepository(sqlite_path)
    task = repository.create_task(
        "Pipeline",
        "Run workflow",
        pipeline_steps=[
            {"step_key": "report", "step_name": "Report", "workflow_id": "default_builtin"},
        ],
    )
    workflow_run = repository.create_workflow_run_for_task_step(
        task_id=task.id,
        step_order=1,
        status=WORKFLOW_RUN_RUNNING,
    )
    report = repository.create_artifact(
        task.id,
        "DELIVERY_REPORT",
        "Delivery report",
        {"summary": "done"},
        workflow_run_id=workflow_run.id,
    )
    patch_activity_repository(monkeypatch, sqlite_path)

    result = await activities.finalize_pipeline_task(
        task.id,
        [{"workflow_run_id": workflow_run.id, "artifact_count": 1}],
    )

    detail = repository.get_task_detail(task.id)
    assert result["delivery_report_artifact_id"] == report.id
    assert detail.events[-1].payload["delivery_report_artifact_id"] == report.id



async def test_pipeline_step_failure_stops_before_downstream_step(sqlite_path, monkeypatch):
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
    calls = []

    def fake_run_langgraph_task(
        *,
        task_id: str,
        title: str,
        description: str,
        project=None,
        callbacks=None,
        workflow=None,
    ):
        calls.append(project.get("pipeline_step_order"))
        status = (
            TASK_STATUS_FAILED
            if project.get("pipeline_step_order") == 2
            else TASK_STATUS_SUCCEEDED
        )
        return GraphResult(task_id=task_id, status=status, artifacts=[])

    patch_activity_repository(monkeypatch, sqlite_path)
    monkeypatch.setattr(activities, "run_langgraph_task", fake_run_langgraph_task)

    first = await activities.start_pipeline_step(task.id, 1, [])
    first_result = await activities.run_task_graph_for_workflow_run(
        task.id,
        first["workflow_run_id"],
    )
    await activities.complete_pipeline_step(first_result)
    second = await activities.start_pipeline_step(task.id, 2, [first_result])
    second_result = await activities.run_task_graph_for_workflow_run(
        task.id,
        second["workflow_run_id"],
    )
    with pytest.raises(RuntimeError, match="Pipeline step failed"):
        await activities.complete_pipeline_step(second_result)

    assert calls == [1, 2]
    detail = repository.get_task_detail(task.id)
    assert detail is not None
    assert detail.task.status == TASK_STATUS_FAILED
    assert [run.pipeline_step_order for run in detail.workflow_runs] == [1, 2]
    assert detail.workflow_runs[-1].status == "FAILED"

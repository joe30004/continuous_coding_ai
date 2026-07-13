import asyncio
from contextlib import suppress

from temporalio.worker import Worker

from app.config import Settings, get_settings
from app.db.repository import (
    RUNTIME_COMPONENT_FAILED,
    RUNTIME_COMPONENT_OK,
    RUNTIME_COMPONENT_STOPPED,
    TaskRepository,
)
from app.db.schema import init_db
from app.services.reconciler import reconcile_once
from app.temporal_app.activities import (
    complete_pipeline_step,
    finalize_pipeline_task,
    finalize_task,
    mark_task_failed,
    mark_task_running,
    plan_task_execution,
    resolve_human_gate_decision,
    run_task_graph,
    run_task_graph_for_workflow_run,
    start_pipeline_step,
)
from app.temporal_app.client import get_temporal_client
from app.temporal_app.project_agent_activities import (
    apply_project_agent_enabled,
    complete_project_agent_cycle,
    create_auto_run_to_pr_task,
    create_project_agent_backlog_proposals,
    create_task_for_backlog_item,
    evaluate_project_agent_shadow_autonomy,
    expire_due_project_agent_approvals,
    fail_project_agent_cycle,
    load_project_agent_context,
    observe_project,
    record_project_child_completed,
    select_runnable_project_backlog,
)
from app.temporal_app.workflows import ProjectAgentWorkflow, TaskWorkflow


async def record_worker_heartbeats(
    repository: TaskRepository,
    settings: Settings,
) -> None:
    detail = {"task_queue": settings.temporal_task_queue}
    while True:
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=RUNTIME_COMPONENT_OK,
            detail=detail,
        )
        await asyncio.sleep(settings.worker_heartbeat_interval_seconds)


async def run_reconciler_loop(
    repository: TaskRepository,
    temporal_client: object,
    settings: Settings,
) -> None:
    while True:
        try:
            result = await reconcile_once(
                repository=repository,
                temporal_client=temporal_client,
                settings=settings,
                claimed_by=settings.worker_runtime_component_name,
            )
            if result.errors:
                repository.record_runtime_component_heartbeat(
                    settings.worker_runtime_component_name,
                    status=RUNTIME_COMPONENT_OK,
                    detail={
                        "task_queue": settings.temporal_task_queue,
                        "reconciler_errors": result.errors,
                    },
                )
        except Exception as exc:  # noqa: BLE001 - keep worker alive while isolating recovery failures.
            repository.record_runtime_component_heartbeat(
                settings.worker_runtime_component_name,
                status=RUNTIME_COMPONENT_OK,
                detail={
                    "task_queue": settings.temporal_task_queue,
                    "reconciler_error": str(exc),
                },
            )
        await asyncio.sleep(settings.worker_reconcile_interval_seconds)


async def main() -> None:
    settings = get_settings()
    init_db(settings.sqlite_path)
    repository = TaskRepository(settings.sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    client = await get_temporal_client()
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        workflows=[TaskWorkflow, ProjectAgentWorkflow],
        activities=[
            mark_task_running,
            plan_task_execution,
            run_task_graph,
            run_task_graph_for_workflow_run,
            start_pipeline_step,
            complete_pipeline_step,
            finalize_pipeline_task,
            finalize_task,
            mark_task_failed,
            resolve_human_gate_decision,
            apply_project_agent_enabled,
            load_project_agent_context,
            observe_project,
            create_project_agent_backlog_proposals,
            evaluate_project_agent_shadow_autonomy,
            expire_due_project_agent_approvals,
            select_runnable_project_backlog,
            create_auto_run_to_pr_task,
            create_task_for_backlog_item,
            record_project_child_completed,
            complete_project_agent_cycle,
            fail_project_agent_cycle,
        ],
    )
    repository.record_runtime_component_heartbeat(
        settings.worker_runtime_component_name,
        status=RUNTIME_COMPONENT_OK,
        detail={"task_queue": settings.temporal_task_queue},
    )
    heartbeat_task = asyncio.create_task(record_worker_heartbeats(repository, settings))
    reconciler_task = asyncio.create_task(run_reconciler_loop(repository, client, settings))
    try:
        await worker.run()
    except asyncio.CancelledError:
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=RUNTIME_COMPONENT_STOPPED,
            detail={"task_queue": settings.temporal_task_queue, "reason": "cancelled"},
        )
        raise
    except Exception as exc:
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=RUNTIME_COMPONENT_FAILED,
            detail={"task_queue": settings.temporal_task_queue, "error": str(exc)},
        )
        raise
    else:
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=RUNTIME_COMPONENT_STOPPED,
            detail={"task_queue": settings.temporal_task_queue, "reason": "worker stopped"},
        )
    finally:
        heartbeat_task.cancel()
        reconciler_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task
        with suppress(asyncio.CancelledError):
            await reconciler_task


if __name__ == "__main__":
    asyncio.run(main())

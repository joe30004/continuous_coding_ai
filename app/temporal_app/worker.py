import asyncio
import time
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
from app.observability.logging import configure_logging, get_logger, log_event, log_exception
from app.services.reconciler import reconcile_once
from app.temporal_app.activities import (
    acquire_code_write_lock,
    acquire_integration_lock,
    apply_patch_set_to_integration_target,
    begin_work_item_plan_execution,
    block_work_item_plan_execution,
    cancel_integration_arbiter_run,
    cancel_work_item_plan_execution,
    complete_integration_arbiter_run,
    complete_pipeline_step,
    complete_work_item_plan_execution,
    create_repair_work_package_for_integration_failure,
    create_repair_work_package_for_patch,
    deliver_integration_result_to_project_worktree,
    detect_patch_contract_drift,
    exhaust_repair_work_package,
    fail_integration_arbiter_run,
    fail_work_item_plan_execution,
    finalize_pipeline_task,
    finalize_task,
    heartbeat_code_write_lock,
    heartbeat_integration_lock,
    load_integration_arbiter_context,
    mark_patch_set_applied,
    mark_patch_set_applying,
    mark_repair_work_package_running,
    mark_task_blocked_by_resource_lock,
    mark_task_cancelled,
    mark_task_failed,
    mark_task_running,
    plan_task_execution,
    precheck_patch_for_integration,
    prepare_integration_target,
    prepare_work_item_plan_child_task_start,
    materialize_repair_work_package_task,
    record_integration_full_verification,
    record_patch_apply_attempt_for_integration,
    record_work_item_plan_child_completed,
    record_work_item_plan_child_started,
    release_code_write_lock,
    release_integration_lock,
    resolve_human_gate_decision,
    resolve_repair_work_package_from_task,
    resume_task_graph_after_human_gate,
    run_full_integration_verification,
    run_patch_targeted_verification,
    run_task_graph,
    run_task_graph_for_workflow_run,
    select_work_item_plan_ready_batch,
    start_integration_arbiter_run,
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
from app.temporal_app.workflows import (
    IntegrationArbiterWorkflow,
    ProjectAgentWorkflow,
    TaskWorkflow,
    WorkItemPlanExecutionWorkflow,
)

logger = get_logger(__name__)


def _safe_log_event(event: str, **fields: object) -> None:
    try:
        log_event(logger, event, **fields)
    except Exception:  # noqa: BLE001 - diagnostics must not stop worker background loops.
        pass


def _safe_log_exception(event: str, **fields: object) -> None:
    try:
        log_exception(logger, event, **fields)
    except Exception:  # noqa: BLE001 - diagnostics must not stop worker background loops.
        pass


def _safe_record_runtime_component_heartbeat(
    repository: TaskRepository,
    settings: Settings,
    *,
    status: str,
    detail: dict[str, object],
) -> bool:
    try:
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=status,
            detail=detail,
        )
        return True
    except Exception as exc:  # noqa: BLE001 - a failed health write must not kill the worker loop.
        _safe_log_event(
            "worker.heartbeat.record_failed",
            level="warning",
            component_name=settings.worker_runtime_component_name,
            task_queue=settings.temporal_task_queue,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return False


async def record_worker_heartbeats(
    repository: TaskRepository,
    settings: Settings,
) -> None:
    detail = {"task_queue": settings.temporal_task_queue}
    while True:
        if _safe_record_runtime_component_heartbeat(
            repository,
            settings,
            status=RUNTIME_COMPONENT_OK,
            detail=detail,
        ):
            _safe_log_event(
                "worker.heartbeat.recorded",
                level="debug",
                component_name=settings.worker_runtime_component_name,
                task_queue=settings.temporal_task_queue,
            )
        await asyncio.sleep(settings.worker_heartbeat_interval_seconds)


async def run_reconciler_loop(
    repository: TaskRepository,
    temporal_client: object,
    settings: Settings,
) -> None:
    while True:
        started_at = time.monotonic()
        _safe_log_event(
            "worker.reconciler.iteration.started",
            level="debug",
            task_queue=settings.temporal_task_queue,
        )
        try:
            result = await reconcile_once(
                repository=repository,
                temporal_client=temporal_client,
                settings=settings,
                claimed_by=settings.worker_runtime_component_name,
            )
            duration_ms = round((time.monotonic() - started_at) * 1000, 3)
            _safe_log_event(
                "worker.reconciler.iteration.completed",
                level="debug",
                task_queue=settings.temporal_task_queue,
                error_count=len(result.errors),
                resource_locks_expired=getattr(result, "resource_locks_expired", 0),
                resource_lock_backlog_requeued=getattr(result, "resource_lock_backlog_requeued", 0),
                duration_ms=duration_ms,
            )
            if result.errors:
                _safe_log_event(
                    "worker.reconciler.errors",
                    level="warning",
                    task_queue=settings.temporal_task_queue,
                    error_count=len(result.errors),
                    errors=result.errors,
                    duration_ms=duration_ms,
                )
                _safe_record_runtime_component_heartbeat(
                    repository,
                    settings,
                    status=RUNTIME_COMPONENT_OK,
                    detail={
                        "task_queue": settings.temporal_task_queue,
                        "reconciler_errors": result.errors,
                    },
                )
        except Exception as exc:  # noqa: BLE001 - keep worker alive while isolating recovery failures.
            duration_ms = round((time.monotonic() - started_at) * 1000, 3)
            _safe_log_exception(
                "worker.reconciler.iteration.failed",
                task_queue=settings.temporal_task_queue,
                error_type=type(exc).__name__,
                error=str(exc),
                duration_ms=duration_ms,
            )
            _safe_record_runtime_component_heartbeat(
                repository,
                settings,
                status=RUNTIME_COMPONENT_OK,
                detail={
                    "task_queue": settings.temporal_task_queue,
                    "reconciler_error": str(exc),
                },
            )
        await asyncio.sleep(settings.worker_reconcile_interval_seconds)


async def main() -> None:
    settings = get_settings()
    configure_logging(settings, component="temporal-worker")
    log_event(
        logger,
        "worker.startup.started",
        task_queue=settings.temporal_task_queue,
        sqlite_path=settings.sqlite_path,
    )
    init_db(settings.sqlite_path)
    repository = TaskRepository(settings.sqlite_path)
    repository.ensure_builtin_workflow_definitions()
    log_event(logger, "worker.temporal_client.connecting", address=settings.temporal_address)
    try:
        client = await get_temporal_client()
    except Exception:
        log_exception(logger, "worker.temporal_client.failed", address=settings.temporal_address)
        raise
    log_event(logger, "worker.temporal_client.connected", address=settings.temporal_address)
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        workflows=[TaskWorkflow, ProjectAgentWorkflow, WorkItemPlanExecutionWorkflow, IntegrationArbiterWorkflow],
        activities=[
            mark_task_running,
            plan_task_execution,
            acquire_code_write_lock,
            heartbeat_code_write_lock,
            release_code_write_lock,
            start_integration_arbiter_run,
            acquire_integration_lock,
            heartbeat_integration_lock,
            release_integration_lock,
            load_integration_arbiter_context,
            prepare_integration_target,
            precheck_patch_for_integration,
            mark_patch_set_applying,
            apply_patch_set_to_integration_target,
            run_patch_targeted_verification,
            detect_patch_contract_drift,
            record_patch_apply_attempt_for_integration,
            mark_patch_set_applied,
            create_repair_work_package_for_patch,
            create_repair_work_package_for_integration_failure,
            materialize_repair_work_package_task,
            mark_repair_work_package_running,
            resolve_repair_work_package_from_task,
            exhaust_repair_work_package,
            run_full_integration_verification,
            record_integration_full_verification,
            deliver_integration_result_to_project_worktree,
            complete_integration_arbiter_run,
            fail_integration_arbiter_run,
            cancel_integration_arbiter_run,
            run_task_graph,
            run_task_graph_for_workflow_run,
            start_pipeline_step,
            complete_pipeline_step,
            finalize_pipeline_task,
            finalize_task,
            mark_task_blocked_by_resource_lock,
            mark_task_cancelled,
            mark_task_failed,
            resolve_human_gate_decision,
            resume_task_graph_after_human_gate,
            begin_work_item_plan_execution,
            select_work_item_plan_ready_batch,
            prepare_work_item_plan_child_task_start,
            record_work_item_plan_child_started,
            record_work_item_plan_child_completed,
            complete_work_item_plan_execution,
            fail_work_item_plan_execution,
            block_work_item_plan_execution,
            cancel_work_item_plan_execution,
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
    log_event(
        logger,
        "worker.constructed",
        task_queue=settings.temporal_task_queue,
        workflow_count=4,
        activity_count=65,
    )
    repository.record_runtime_component_heartbeat(
        settings.worker_runtime_component_name,
        status=RUNTIME_COMPONENT_OK,
        detail={"task_queue": settings.temporal_task_queue},
    )
    heartbeat_task = asyncio.create_task(record_worker_heartbeats(repository, settings))
    reconciler_task = asyncio.create_task(run_reconciler_loop(repository, client, settings))
    log_event(logger, "worker.run.started", task_queue=settings.temporal_task_queue)
    try:
        await worker.run()
    except asyncio.CancelledError:
        log_event(logger, "worker.run.cancelled", level="warning", task_queue=settings.temporal_task_queue)
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=RUNTIME_COMPONENT_STOPPED,
            detail={"task_queue": settings.temporal_task_queue, "reason": "cancelled"},
        )
        raise
    except Exception as exc:
        log_exception(
            logger,
            "worker.run.failed",
            task_queue=settings.temporal_task_queue,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=RUNTIME_COMPONENT_FAILED,
            detail={"task_queue": settings.temporal_task_queue, "error": str(exc)},
        )
        raise
    else:
        log_event(logger, "worker.run.stopped", task_queue=settings.temporal_task_queue)
        repository.record_runtime_component_heartbeat(
            settings.worker_runtime_component_name,
            status=RUNTIME_COMPONENT_STOPPED,
            detail={"task_queue": settings.temporal_task_queue, "reason": "worker stopped"},
        )
    finally:
        log_event(logger, "worker.background_tasks.cancelling", task_queue=settings.temporal_task_queue)
        heartbeat_task.cancel()
        reconciler_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task
        with suppress(asyncio.CancelledError):
            await reconciler_task


if __name__ == "__main__":
    asyncio.run(main())

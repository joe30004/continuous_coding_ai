import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import CancelledError as TemporalCancelledError

from app.temporal_app.project_agent_scheduling import DEFAULT_WAKEUP_SECONDS, clamp_wakeup_seconds

SHORT_ACTIVITY_TIMEOUT = timedelta(seconds=30)
GRAPH_ACTIVITY_TIMEOUT = timedelta(minutes=12)
PROJECT_AGENT_ACTIVITY_TIMEOUT = timedelta(minutes=2)
PLAN_EXECUTION_ACTIVITY_TIMEOUT = timedelta(minutes=2)
INTEGRATION_ACTIVITY_TIMEOUT = timedelta(minutes=5)
PROJECT_AGENT_MAX_CYCLES = 25
SHORT_RETRY = RetryPolicy(maximum_attempts=5)
# A graph activity can mutate files and invoke external agents, so replay is not retry-safe.
GRAPH_RETRY = RetryPolicy(maximum_attempts=1)
GRAPH_ACTIVITY_TASK_QUEUE_KEY = "task_graph_task_queue"


def _graph_activity_task_queue_from_plan(plan: dict) -> str | None:
    value = plan.get(GRAPH_ACTIVITY_TASK_QUEUE_KEY)
    if value is None:
        return None
    task_queue = str(value).strip()
    return task_queue or None


def _graph_activity_timeout_from_plan(plan: dict) -> timedelta:
    value = plan.get("task_graph_activity_timeout_seconds")
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return GRAPH_ACTIVITY_TIMEOUT
    if seconds < 1 or seconds > 3600:
        return GRAPH_ACTIVITY_TIMEOUT
    return timedelta(seconds=seconds)


def _lock_heartbeat_interval_from_plan(plan: dict) -> timedelta:
    value = plan.get("resource_lock_heartbeat_interval_seconds")
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        seconds = 60
    seconds = max(10, min(seconds, 3600))
    return timedelta(seconds=seconds)


def _lock_ttl_seconds_from_plan(plan: dict) -> int | None:
    value = plan.get("resource_lock_ttl_seconds")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@workflow.defn
class TaskWorkflow:
    def __init__(self) -> None:
        self._human_gate_decisions: dict[str, dict] = {}

    @workflow.signal
    async def submit_human_gate_decision(self, decision: dict) -> None:
        approval_request_id = decision.get("approval_request_id")
        if isinstance(approval_request_id, str) and approval_request_id:
            self._human_gate_decisions[approval_request_id] = decision

    async def _heartbeat_locks(self, task_id: str, plan: dict, reason: str) -> None:
        await workflow.execute_activity(
            "heartbeat_code_write_lock",
            args=[task_id, reason, _lock_ttl_seconds_from_plan(plan)],
            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )

    async def _wait_for_human_gate_decision(self, task_id: str, plan: dict, approval_request_id: str) -> dict:
        interval = _lock_heartbeat_interval_from_plan(plan)
        while approval_request_id not in self._human_gate_decisions:
            try:
                await workflow.wait_condition(
                    lambda approval_request_id=approval_request_id: approval_request_id in self._human_gate_decisions,
                    timeout=interval,
                )
            except TimeoutError:
                await self._heartbeat_locks(task_id, plan, "human_gate_wait")
        return self._human_gate_decisions.pop(approval_request_id)

    @workflow.run
    async def run(self, task_id: str) -> dict:
        lock_acquired = False
        release_reason = "completed"
        try:
            await workflow.execute_activity(
                "mark_task_running",
                task_id,
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            plan = await workflow.execute_activity(
                "plan_task_execution",
                task_id,
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            lock_result = await workflow.execute_activity(
                "acquire_code_write_lock",
                args=[task_id, plan],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            if lock_result.get("blocked"):
                release_reason = "blocked_by_resource_lock"
                return await workflow.execute_activity(
                    "mark_task_blocked_by_resource_lock",
                    args=[task_id, lock_result],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            lock_acquired = bool(lock_result.get("acquired"))
            graph_activity_timeout = _graph_activity_timeout_from_plan(plan)
            graph_activity_task_queue = _graph_activity_task_queue_from_plan(plan)
            if lock_acquired:
                await self._heartbeat_locks(task_id, plan, "before_task_graph")
            if plan.get("mode") == "pipeline":
                workflow_attempt = {
                    "workflow_id": workflow.info().workflow_id,
                    "run_id": workflow.info().run_id,
                }
                results = []
                for step in plan.get("steps", []):
                    started = await workflow.execute_activity(
                        "start_pipeline_step",
                        args=[task_id, step["step_order"], results, workflow_attempt],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    result = await workflow.execute_activity(
                        "run_task_graph_for_workflow_run",
                        args=[task_id, started["workflow_run_id"], step.get("execution_scope")],
                        start_to_close_timeout=graph_activity_timeout,
                        retry_policy=GRAPH_RETRY,
                        task_queue=graph_activity_task_queue,
                    )
                    result = await workflow.execute_activity(
                        "complete_pipeline_step",
                        result,
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    if lock_acquired:
                        await self._heartbeat_locks(task_id, plan, "after_task_graph")
                    human_gate = result.get("human_gate")
                    if human_gate:
                        approval_request_id = human_gate["approval_request_id"]
                        decision = human_gate.get("auto_decision")
                        if decision is None:
                            if lock_acquired:
                                await self._heartbeat_locks(task_id, plan, "before_human_gate_wait")
                            decision = await self._wait_for_human_gate_decision(
                                task_id,
                                plan,
                                approval_request_id,
                            )
                        decision_result = await workflow.execute_activity(
                            "resolve_human_gate_decision",
                            args=[task_id, human_gate, decision],
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                        if not decision_result.get("continue"):
                            release_reason = "human_gate_stopped"
                            return decision_result
                        if lock_acquired:
                            await self._heartbeat_locks(task_id, plan, "before_human_gate_resume")
                        result = await workflow.execute_activity(
                            "resume_task_graph_after_human_gate",
                            args=[task_id, human_gate, step.get("execution_scope")],
                            start_to_close_timeout=graph_activity_timeout,
                            retry_policy=GRAPH_RETRY,
                            task_queue=graph_activity_task_queue,
                        )
                        result = await workflow.execute_activity(
                            "complete_pipeline_step",
                            result,
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                    results.append(result)
                return await workflow.execute_activity(
                    "finalize_pipeline_task",
                    args=[task_id, results],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

            result = await workflow.execute_activity(
                "run_task_graph",
                args=[task_id, plan.get("execution_scope")],
                start_to_close_timeout=graph_activity_timeout,
                retry_policy=GRAPH_RETRY,
                task_queue=graph_activity_task_queue,
            )
            if lock_acquired:
                await self._heartbeat_locks(task_id, plan, "after_task_graph")
            result = await workflow.execute_activity(
                "finalize_task",
                result,
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            human_gate = result.get("human_gate")
            if human_gate:
                approval_request_id = human_gate["approval_request_id"]
                decision = human_gate.get("auto_decision")
                if decision is None:
                    if lock_acquired:
                        await self._heartbeat_locks(task_id, plan, "before_human_gate_wait")
                    decision = await self._wait_for_human_gate_decision(
                        task_id,
                        plan,
                        approval_request_id,
                    )
                decision_result = await workflow.execute_activity(
                    "resolve_human_gate_decision",
                    args=[task_id, human_gate, decision],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                if not decision_result.get("continue"):
                    release_reason = "human_gate_stopped"
                    return decision_result
                if lock_acquired:
                    await self._heartbeat_locks(task_id, plan, "before_human_gate_resume")
                result = await workflow.execute_activity(
                    "resume_task_graph_after_human_gate",
                    args=[task_id, human_gate, plan.get("execution_scope")],
                    start_to_close_timeout=graph_activity_timeout,
                    retry_policy=GRAPH_RETRY,
                    task_queue=graph_activity_task_queue,
                )
                result = await workflow.execute_activity(
                    "finalize_task",
                    result,
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            return result
        except (asyncio.CancelledError, TemporalCancelledError):
            release_reason = "cancelled"
            await workflow.execute_activity(
                "mark_task_cancelled",
                args=[task_id, {"reason": "cancelled by temporal", "source": "workflow", "temporal_status": "CANCELLED"}],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            raise
        except Exception as exc:
            release_reason = "failed"
            await workflow.execute_activity(
                "mark_task_failed",
                args=[task_id, str(exc)],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            raise
        finally:
            if lock_acquired:
                await workflow.execute_activity(
                    "release_code_write_lock",
                    args=[task_id, release_reason],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )


@workflow.defn
class WorkItemPlanExecutionWorkflow:
    def __init__(self) -> None:
        self._cancel_requested = False
        self._cancel_reason: dict | None = None

    @workflow.signal
    async def cancel(self, reason: dict | None = None) -> None:
        self._cancel_requested = True
        self._cancel_reason = reason or {"reason": "cancelled by signal"}

    @workflow.run
    async def run(
        self,
        project_id: str,
        work_item_id: str,
        plan_id: str,
        options: dict | None = None,
    ) -> dict:
        options = options or {}
        workflow_id = str(options.get("workflow_id") or workflow.info().workflow_id)
        base_payload = {
            "project_id": project_id,
            "work_item_id": work_item_id,
            "plan_id": plan_id,
            "workflow_id": workflow_id,
            "workflow_run_id": getattr(workflow.info(), "run_id", None),
            "mode": options.get("mode") or "temporal_parent_workflow",
            "failure_policy": options.get("failure_policy") or "fail_fast",
            "max_parallel": options.get("max_parallel"),
            "force_new_attempt": bool(options.get("force_new_attempt")),
            "selected_task_ids": options.get("selected_task_ids") if isinstance(options.get("selected_task_ids"), list) else None,
        }
        execution = await workflow.execute_activity(
            "begin_work_item_plan_execution",
            base_payload,
            start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )

        async def run_child(task_id: str) -> dict:
            child = await workflow.execute_activity(
                "prepare_work_item_plan_child_task_start",
                args=[{**base_payload, "task_id": task_id, "workflow_id": f"task-{task_id}"}],
                start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            workflow_run_id = None
            try:
                handle = await workflow.start_child_workflow(
                    TaskWorkflow.run,
                    child["task_id"],
                    id=child["workflow_id"],
                )
                workflow_run_id = getattr(handle, "run_id", None) or getattr(handle, "first_execution_run_id", None)
                await workflow.execute_activity(
                    "record_work_item_plan_child_started",
                    args=[{**base_payload, **child, "workflow_run_id": workflow_run_id}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                result = await handle
                return await workflow.execute_activity(
                    "record_work_item_plan_child_completed",
                    args=[{**base_payload, **child, "workflow_run_id": workflow_run_id, "result": result, "error": None}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            except Exception as child_exc:
                return await workflow.execute_activity(
                    "record_work_item_plan_child_completed",
                    args=[
                        {
                            **base_payload,
                            **child,
                            "workflow_run_id": workflow_run_id,
                            "result": None,
                            "error": {"reason": str(child_exc)},
                        }
                    ],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

        batch_index = 0

        while True:
            if self._cancel_requested:
                return await workflow.execute_activity(
                    "cancel_work_item_plan_execution",
                    args=[{**base_payload, "error": self._cancel_reason or {"reason": "cancelled by signal"}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

            batch = await workflow.execute_activity(
                "select_work_item_plan_ready_batch",
                base_payload,
                start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            selected = batch.get("selected_task_ids") or []
            if not selected:
                execution = batch.get("execution") or execution
                counts = execution.get("counts") if isinstance(execution, dict) else {}
                if counts.get("total", 0) and counts.get("succeeded", 0) >= counts.get("total", 0):
                    return await workflow.execute_activity(
                        "complete_work_item_plan_execution",
                        base_payload,
                        start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                if counts.get("failed", 0):
                    return await workflow.execute_activity(
                        "fail_work_item_plan_execution",
                        args=[{**base_payload, "error": {"reason": "failed materialized task"}}],
                        start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                return await workflow.execute_activity(
                    "block_work_item_plan_execution",
                    args=[{**base_payload, "error": {"reason": "no ready materialized tasks"}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

            child_results = await asyncio.gather(*(run_child(task_id) for task_id in selected))
            if self._cancel_requested:
                return await workflow.execute_activity(
                    "cancel_work_item_plan_execution",
                    args=[{**base_payload, "error": self._cancel_reason or {"reason": "cancelled by signal"}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            if any(result.get("normalized_status") == "failed" for result in child_results):
                return await workflow.execute_activity(
                    "fail_work_item_plan_execution",
                    args=[{**base_payload, "error": {"reason": "child task failed", "child_results": child_results}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            if any(result.get("normalized_status") == "blocked" for result in child_results):
                return await workflow.execute_activity(
                    "block_work_item_plan_execution",
                    args=[{**base_payload, "error": {"reason": "child task blocked", "child_results": child_results}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            execution = child_results[-1].get("execution") if child_results else execution
            if self._cancel_requested:
                return await workflow.execute_activity(
                    "cancel_work_item_plan_execution",
                    args=[{**base_payload, "error": self._cancel_reason or {"reason": "cancelled by signal"}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            integration_workflow_id = f"{workflow_id}-integration-batch-{batch_index}"
            integration_options = {
                "scope": "work_item_plan_batch",
                "producing_task_ids": selected,
                "require_patch_sets_for_task_ids": True,
                "mark_work_item_completed": False,
                "persist_integration_state": True,
                "batch_index": batch_index,
                "parent_workflow_id": workflow_id,
                "workflow_id": integration_workflow_id,
                "force_new_attempt": True,
            }
            try:
                integration_handle = await workflow.start_child_workflow(
                    IntegrationArbiterWorkflow.run,
                    args=[project_id, work_item_id, plan_id, integration_options],
                    id=integration_workflow_id,
                )
                integration_result = await integration_handle
            except Exception as integration_exc:
                return await workflow.execute_activity(
                    "fail_work_item_plan_execution",
                    args=[{**base_payload, "error": {"reason": "batch integration failed", "batch_index": batch_index, "selected_task_ids": selected, "error": str(integration_exc)}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            if not isinstance(integration_result, dict):
                return await workflow.execute_activity(
                    "fail_work_item_plan_execution",
                    args=[{**base_payload, "error": {"reason": "batch integration returned malformed result", "batch_index": batch_index, "selected_task_ids": selected, "integration_result": integration_result}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            integration_status = integration_result.get("normalized_status") or integration_result.get("status")
            integration_error = integration_result.get("error")
            blocked_integration = (
                integration_status in {"blocked", "needs_repair", "paused_for_drift"}
                or (isinstance(integration_error, dict) and integration_error.get("blocked"))
                or integration_result.get("reason") == "missing_patch_sets"
            )
            if blocked_integration:
                return await workflow.execute_activity(
                    "block_work_item_plan_execution",
                    args=[{**base_payload, "error": {"reason": "batch integration blocked", "batch_index": batch_index, "selected_task_ids": selected, "integration_result": integration_result}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            if integration_status != "passed":
                return await workflow.execute_activity(
                    "fail_work_item_plan_execution",
                    args=[{**base_payload, "error": {"reason": "batch integration did not pass", "batch_index": batch_index, "selected_task_ids": selected, "integration_result": integration_result}}],
                    start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
            batch_index += 1


@workflow.defn
class IntegrationArbiterWorkflow:
    def __init__(self) -> None:
        self._cancel_requested = False
        self._cancel_reason: dict | None = None

    @workflow.signal
    async def cancel(self, reason: dict | None = None) -> None:
        self._cancel_requested = True
        self._cancel_reason = reason or {"reason": "cancelled by signal"}

    async def _run_repair_package(
        self,
        base_payload: dict,
        run_id: str,
        repair: dict,
        *,
        target: dict,
        failure: dict,
        repair_attempts: int,
        max_repair_attempts: int,
    ) -> dict:
        package = repair.get("repair_package") if isinstance(repair, dict) else None
        if not isinstance(package, dict) or not package.get("id"):
            return repair
        if repair_attempts >= max_repair_attempts:
            exhausted = await workflow.execute_activity(
                "exhaust_repair_work_package",
                args=[{"repair_package_id": package["id"], "error": {"reason": "max repair attempts exhausted", "failure": failure}}],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            failed = await workflow.execute_activity(
                "fail_integration_arbiter_run",
                args=[{**base_payload, "integration_run_id": run_id, "error": {"repair": exhausted, "blocked": True}}],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            return {**failed, "normalized_status": "blocked", "reason": "repair_exhausted", "repair": exhausted}
        materialized = await workflow.execute_activity(
            "materialize_repair_work_package_task",
            args=[
                {
                    **base_payload,
                    "integration_run_id": run_id,
                    "repair_package_id": package["id"],
                    "target": target,
                    "failure": failure,
                    "source": "integration_arbiter",
                }
            ],
            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )
        materialized_package = materialized.get("repair_package") if isinstance(materialized, dict) else None
        if materialized.get("status") == "exhausted":
            failed = await workflow.execute_activity(
                "fail_integration_arbiter_run",
                args=[{**base_payload, "integration_run_id": run_id, "error": {"repair": materialized, "blocked": True}}],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            return {**failed, "normalized_status": "blocked", "reason": "repair_exhausted", "repair": materialized}
        task_id = materialized.get("task_id")
        if not task_id:
            return {**repair, "normalized_status": "blocked", "reason": "repair_task_not_materialized"}
        prepared = await workflow.execute_activity(
            "prepare_work_item_plan_child_task_start",
            args=[{**base_payload, "task_id": task_id, "workflow_id": materialized.get("workflow_id") or f"task-{task_id}"}],
            start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )
        await workflow.execute_activity(
            "mark_repair_work_package_running",
            args=[{"repair_package_id": package["id"]}],
            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )
        handle = await workflow.start_child_workflow(
            TaskWorkflow.run,
            prepared["task_id"],
            id=prepared["workflow_id"],
        )
        workflow_run_id = getattr(handle, "run_id", None) or getattr(handle, "first_execution_run_id", None)
        await workflow.execute_activity(
            "record_work_item_plan_child_started",
            args=[{**base_payload, **prepared, "workflow_run_id": workflow_run_id}],
            start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )
        child_error = None
        child_result = None
        try:
            child_result = await handle
        except Exception as exc:
            child_error = {"reason": str(exc)}
        completed = await workflow.execute_activity(
            "record_work_item_plan_child_completed",
            args=[{**base_payload, **prepared, "workflow_run_id": workflow_run_id, "result": child_result, "error": child_error}],
            start_to_close_timeout=PLAN_EXECUTION_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )
        resolved = await workflow.execute_activity(
            "resolve_repair_work_package_from_task",
            args=[
                {
                    **base_payload,
                    "repair_package_id": package["id"],
                    "task_id": task_id,
                    "child_result": completed,
                }
            ],
            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )
        if resolved.get("status") == "resolved":
            return resolved
        if resolved.get("status") == "exhausted":
            failed = await workflow.execute_activity(
                "fail_integration_arbiter_run",
                args=[{**base_payload, "integration_run_id": run_id, "error": {"repair": resolved, "blocked": True}}],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            return {**failed, "normalized_status": "blocked", "reason": "repair_exhausted", "repair": resolved}
        return {**repair, "repair_result": resolved, "materialized_repair_package": materialized_package}

    @workflow.run
    async def run(
        self,
        project_id: str,
        work_item_id: str,
        plan_id: str,
        options: dict | None = None,
    ) -> dict:
        options = options or {}
        workflow_id = str(options.get("workflow_id") or workflow.info().workflow_id)
        base_payload = {
            "project_id": project_id,
            "work_item_id": work_item_id,
            "plan_id": plan_id,
            "workflow_id": workflow_id,
            "workflow_run_id": getattr(workflow.info(), "run_id", None),
            "options": options,
            "force_new_attempt": bool(options.get("force_new_attempt")),
        }
        run = await workflow.execute_activity(
            "start_integration_arbiter_run",
            base_payload,
            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )
        run_id = run["id"]
        lock_acquired = False
        release_reason = "completed"
        repair_attempts = 0
        try:
            lock = await workflow.execute_activity(
                "acquire_integration_lock",
                args=[{**base_payload, "integration_run_id": run_id}],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            if lock.get("blocked"):
                release_reason = "blocked_by_integration_lock"
                blocked = await workflow.execute_activity(
                    "fail_integration_arbiter_run",
                    args=[{**base_payload, "integration_run_id": run_id, "error": {**lock, "blocked": True}}],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                return {**blocked, "normalized_status": "blocked", "reason": "blocked_by_integration_lock"}
            lock_acquired = bool(lock.get("acquired"))
            max_repair_attempts = max(0, int(options.get("max_repair_attempts") or 2))
            while True:
                context = await workflow.execute_activity(
                    "load_integration_arbiter_context",
                    args=[{**base_payload, "integration_run_id": run_id}],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                if context.get("status") == "blocked":
                    release_reason = str(context.get("reason") or "blocked")
                    blocked = await workflow.execute_activity(
                        "fail_integration_arbiter_run",
                        args=[{**base_payload, "integration_run_id": run_id, "error": {"blocked": True, "context": context}}],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    return {**blocked, "normalized_status": "blocked", "reason": context.get("reason"), "context": context}
                target = await workflow.execute_activity(
                    "prepare_integration_target",
                    args=[{**base_payload, "integration_run_id": run_id, "context": context}],
                    start_to_close_timeout=INTEGRATION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                applied_patch_set_ids: list[str] = list(context.get("already_applied_patch_set_ids") or [])
                repaired = False
                for patch in context.get("ordered_patch_sets") or []:
                    if self._cancel_requested:
                        release_reason = "cancelled"
                        return await workflow.execute_activity(
                            "cancel_integration_arbiter_run",
                            args=[{**base_payload, "integration_run_id": run_id, "error": self._cancel_reason}],
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                    patch_set_id = patch["id"]
                    if patch_set_id in applied_patch_set_ids:
                        continue
                    precheck = await workflow.execute_activity(
                        "precheck_patch_for_integration",
                        args=[{**base_payload, "integration_run_id": run_id, "patch_set": patch, "target": target, "context": context, "applied_patch_set_ids": applied_patch_set_ids}],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    if precheck.get("status") not in {None, "ok", "applied"}:
                        release_reason = "needs_repair"
                        repair = await workflow.execute_activity(
                            "create_repair_work_package_for_patch",
                            args=[{**base_payload, "integration_run_id": run_id, "patch_set": patch, "target": target, "applied_patch_set_ids": applied_patch_set_ids, "failure": precheck}],
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                        repair_result = await self._run_repair_package(base_payload, run_id, repair, target=target, failure=precheck, repair_attempts=repair_attempts, max_repair_attempts=max_repair_attempts)
                        if repair_result.get("status") == "resolved":
                            repair_attempts += 1
                            repaired = True
                            break
                        return repair_result
                    await workflow.execute_activity(
                        "mark_patch_set_applying",
                        args=[{**base_payload, "integration_run_id": run_id, "patch_set_id": patch_set_id}],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    apply_result = await workflow.execute_activity(
                        "apply_patch_set_to_integration_target",
                        args=[{**base_payload, "integration_run_id": run_id, "patch_set": patch, "target": target}],
                        start_to_close_timeout=INTEGRATION_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    if apply_result.get("status") == "applied":
                        target = {**target, "headCommit": apply_result.get("targetCommitAfter") or target.get("headCommit")}
                        test_result = await workflow.execute_activity(
                            "run_patch_targeted_verification",
                            args=[{**base_payload, "integration_run_id": run_id, "patch_set": patch, "target": target, "apply_result": apply_result}],
                            start_to_close_timeout=INTEGRATION_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                        drift_result = await workflow.execute_activity(
                            "detect_patch_contract_drift",
                            args=[{**base_payload, "integration_run_id": run_id, "patch_set": patch, "target": target, "apply_result": apply_result}],
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                        if drift_result.get("status") not in {None, "ok", "applied"}:
                            result = drift_result
                        elif test_result.get("status") not in {None, "ok", "applied"}:
                            result = test_result
                        else:
                            result = {**apply_result, "status": "applied", "test_result": test_result}
                    else:
                        result = apply_result
                    attempt = await workflow.execute_activity(
                        "record_patch_apply_attempt_for_integration",
                        args=[{**base_payload, "integration_run_id": run_id, "patch_set": patch, "target": target, "result": result}],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    if attempt.get("status") == "applied":
                        await workflow.execute_activity(
                            "mark_patch_set_applied",
                            args=[{**base_payload, "integration_run_id": run_id, "patch_set_id": patch_set_id, "target": target}],
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                        applied_patch_set_ids.append(patch_set_id)
                        continue
                    release_reason = "needs_repair"
                    repair = await workflow.execute_activity(
                        "create_repair_work_package_for_patch",
                        args=[{**base_payload, "integration_run_id": run_id, "patch_set": patch, "target": target, "applied_patch_set_ids": applied_patch_set_ids, "failure": attempt}],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    repair_result = await self._run_repair_package(base_payload, run_id, repair, target=target, failure=attempt, repair_attempts=repair_attempts, max_repair_attempts=max_repair_attempts)
                    if repair_result.get("status") == "resolved":
                        repair_attempts += 1
                        repaired = True
                        break
                    return repair_result
                if repaired:
                    continue
                verification = await workflow.execute_activity(
                    "run_full_integration_verification",
                    args=[{**base_payload, "integration_run_id": run_id, "target": target, "applied_patch_set_ids": applied_patch_set_ids}],
                    start_to_close_timeout=INTEGRATION_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                recorded = await workflow.execute_activity(
                    "record_integration_full_verification",
                    args=[{**base_payload, "integration_run_id": run_id, "verification": verification}],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                if recorded.get("status") == "passed" and recorded.get("delivery_allowed"):
                    delivery = await workflow.execute_activity(
                        "deliver_integration_result_to_project_worktree",
                        args=[{**base_payload, "integration_run_id": run_id, "verification": recorded, "target": target, "applied_patch_set_ids": applied_patch_set_ids}],
                        start_to_close_timeout=INTEGRATION_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    if delivery.get("status") == "delivered":
                        return await workflow.execute_activity(
                            "complete_integration_arbiter_run",
                            args=[{**base_payload, "integration_run_id": run_id, "verification": recorded, "target": target, "applied_patch_set_ids": applied_patch_set_ids, "delivery": delivery}],
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                    if delivery.get("status") == "blocked":
                        release_reason = "delivery_blocked"
                        failed = await workflow.execute_activity(
                            "fail_integration_arbiter_run",
                            args=[{**base_payload, "integration_run_id": run_id, "error": {"delivery": delivery, "blocked": True}}],
                            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                        return {**failed, "normalized_status": "blocked", "reason": delivery.get("reason"), "delivery": delivery}
                    release_reason = "delivery_failed"
                    repair = await workflow.execute_activity(
                        "create_repair_work_package_for_integration_failure",
                        args=[{**base_payload, "integration_run_id": run_id, "target": target, "applied_patch_set_ids": applied_patch_set_ids, "delivery": delivery, "failure_status": "delivery_failed", "repair_goal": "Repair integrated PatchSets after delivery failure"}],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    repair_result = await self._run_repair_package(base_payload, run_id, repair, target=target, failure={"delivery": delivery}, repair_attempts=repair_attempts, max_repair_attempts=max_repair_attempts)
                    if repair_result.get("status") == "resolved":
                        repair_attempts += 1
                        continue
                    return repair_result
                release_reason = "full_verification_failed"
                repair = await workflow.execute_activity(
                    "create_repair_work_package_for_integration_failure",
                    args=[{**base_payload, "integration_run_id": run_id, "target": target, "applied_patch_set_ids": applied_patch_set_ids, "verification": recorded, "failure_status": "full_verification_failed", "repair_goal": "Repair integrated PatchSets after full verification failure"}],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                repair_result = await self._run_repair_package(base_payload, run_id, repair, target=target, failure={"verification": recorded}, repair_attempts=repair_attempts, max_repair_attempts=max_repair_attempts)
                if repair_result.get("status") == "resolved":
                    repair_attempts += 1
                    continue
                return repair_result
        except Exception as exc:
            release_reason = "failed"
            await workflow.execute_activity(
                "fail_integration_arbiter_run",
                args=[{**base_payload, "integration_run_id": run_id, "error": {"reason": str(exc)}}],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            raise
        finally:
            if lock_acquired:
                await workflow.execute_activity(
                    "release_integration_lock",
                    args=[{**base_payload, "integration_run_id": run_id, "reason": release_reason}],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )


@workflow.defn
class ProjectAgentWorkflow:
    def __init__(self) -> None:
        self._pending_triggers: list[dict] = []
        self._enabled_override: bool | None = None

    @workflow.signal
    async def wake(self, trigger: dict | None = None) -> None:
        self._pending_triggers.append(trigger or {"type": "signal"})

    @workflow.signal
    async def set_enabled(self, enabled: bool) -> None:
        self._enabled_override = enabled
        self._pending_triggers.append({"type": "config", "enabled": enabled})

    @workflow.signal
    async def run_backlog_now(self) -> None:
        self._pending_triggers.append({"type": "manual", "source": "run_backlog_now"})

    @workflow.run
    async def run(self, project_agent_id: str, pending_triggers: list[dict] | None = None, cycle_count: int = 0) -> dict:
        self._pending_triggers.extend(pending_triggers or [{"type": "started"}])
        cycles = cycle_count
        wakeup_seconds = DEFAULT_WAKEUP_SECONDS
        last_result: dict = {"project_agent_id": project_agent_id, "status": "STARTED"}

        while True:
            if cycles >= PROJECT_AGENT_MAX_CYCLES:
                return workflow.continue_as_new(
                    args=[project_agent_id, self._pending_triggers, 0]
                )

            if not self._pending_triggers:
                await workflow.wait_condition(
                    lambda: bool(self._pending_triggers) or self._enabled_override is not None,
                    timeout=timedelta(seconds=wakeup_seconds),
                )

            trigger = self._pending_triggers.pop(0) if self._pending_triggers else {"type": "timer"}
            if self._enabled_override is not None:
                enabled = self._enabled_override
                self._enabled_override = None
                await workflow.execute_activity(
                    "apply_project_agent_enabled",
                    args=[project_agent_id, enabled],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

            run_id = None
            try:
                context = await workflow.execute_activity(
                    "load_project_agent_context",
                    args=[project_agent_id, trigger],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                run_id = context["run_id"]
                settings = context.get("settings") or {}
                wakeup_seconds = clamp_wakeup_seconds(settings.get("wakeup_seconds"))
                if not context.get("enabled", False):
                    last_result = await workflow.execute_activity(
                        "complete_project_agent_cycle",
                        args=[project_agent_id, run_id, {"disabled": True}, {"skipped": "disabled"}, []],
                        start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    cycles += 1
                    continue

                await workflow.execute_activity(
                    "expire_due_project_agent_approvals",
                    args=[project_agent_id, run_id],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

                observation = await workflow.execute_activity(
                    "observe_project",
                    args=[project_agent_id, run_id],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                decision = await workflow.execute_activity(
                    "create_project_agent_backlog_proposals",
                    args=[project_agent_id, run_id, observation],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                shadow_summary = await workflow.execute_activity(
                    "evaluate_project_agent_shadow_autonomy",
                    args=[project_agent_id, run_id, observation, decision],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                decision = {**decision, "shadow_autonomy": shadow_summary}
                runnable = await workflow.execute_activity(
                    "select_runnable_project_backlog",
                    args=[project_agent_id, run_id, context.get("max_concurrent_tasks", 1)],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

                async def run_child(item: dict, run_id: str) -> dict:
                    if item.get("execution_mode") == "auto-run-to-pr":
                        child = await workflow.execute_activity(
                            "create_auto_run_to_pr_task",
                            args=[
                                project_agent_id,
                                run_id,
                                item["backlog_item_id"],
                                item["automation_decision_id"],
                            ],
                            start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                    else:
                        child = await workflow.execute_activity(
                            "create_task_for_backlog_item",
                            args=[project_agent_id, run_id, item["backlog_item_id"]],
                            start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                    try:
                        handle = await workflow.start_child_workflow(
                            TaskWorkflow.run,
                            child["task_id"],
                            id=child["workflow_id"],
                        )
                        result = await handle
                        return await workflow.execute_activity(
                            "record_project_child_completed",
                            args=[project_agent_id, run_id, child, result, None],
                            start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )
                    except Exception as child_exc:
                        return await workflow.execute_activity(
                            "record_project_child_completed",
                            args=[
                                project_agent_id,
                                run_id,
                                child,
                                None,
                                {"reason": str(child_exc)},
                            ],
                            start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                            retry_policy=SHORT_RETRY,
                        )

                child_results = await asyncio.gather(
                    *(run_child(item, run_id) for item in runnable)
                )

                last_result = await workflow.execute_activity(
                    "complete_project_agent_cycle",
                    args=[project_agent_id, run_id, observation, decision, child_results],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                cycles += 1
            except Exception as exc:
                last_result = await workflow.execute_activity(
                    "fail_project_agent_cycle",
                    args=[project_agent_id, run_id, str(exc)],
                    start_to_close_timeout=PROJECT_AGENT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )
                cycles += 1

        return last_result

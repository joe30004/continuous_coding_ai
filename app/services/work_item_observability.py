from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from app.db.repository import (
    APPROVAL_STATUS_PENDING,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_CREATED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_NEEDS_HUMAN,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TASK_STATUS_WAITING_FOR_APPROVAL,
    TaskRepository,
    WorkItemExecutionContext,
)

STEP_STATUS_PENDING = "pending"
STEP_STATUS_RUNNING = "running"
STEP_STATUS_COMPLETED = "completed"
STEP_STATUS_FAILED = "failed"
STEP_STATUS_BLOCKED = "blocked"
STEP_STATUS_CANCELLED = "cancelled"

VERIFICATION_ARTIFACT_TYPES = {"VERIFY_RESULT", "TEST_RESULT", "LINT_RESULT", "TYPECHECK_RESULT"}
DELIVERY_ARTIFACT_TYPES = {"DELIVERY_REPORT", "PR_RESULT", "MERGE_RESULT", "DEPLOYMENT_RESULT"}


@dataclass(frozen=True)
class StepState:
    status: str
    task_ids: list[str]
    blocking_reasons: list[str]


class WorkItemObservabilityService:
    def __init__(self, repository: TaskRepository) -> None:
        self.repository = repository

    def overview(self, work_item_id: str, plan_id: str | None = None) -> dict[str, Any] | None:
        context = self.repository.get_work_item_execution_context(work_item_id, plan_id)
        if context is None:
            return None
        return self._overview_from_context(context)

    def list_summary(self, work_item_id: str, plan_id: str | None = None) -> dict[str, Any] | None:
        work_item = self.repository.get_work_item(work_item_id)
        if work_item is None:
            return None
        overview = self.overview(work_item_id, plan_id)
        if overview is None:
            return {
                "work_item": self._record(work_item),
                "current_plan": None,
                "progress": None,
                "next_action": None,
                "open_risk_count": 0,
                "blocking_approval_count": 0,
                "failed_task_count": 0,
                "active_lock_count": 0,
            }
        return {
            "work_item": overview["work_item"],
            "current_plan": overview["current_plan"],
            "progress": overview["progress"],
            "next_action": overview["next_action"],
            "open_risk_count": len(overview["open_risks"]),
            "blocking_approval_count": len(overview["blocking_approvals"]),
            "failed_task_count": len(overview["failed_tasks"]),
            "active_lock_count": len(overview["active_locks"]),
        }

    def _overview_from_context(self, context: WorkItemExecutionContext) -> dict[str, Any]:
        step_states = self._step_states(context)
        progress = self._progress_summary(context, step_states)
        failed_task_ids = {
            task_id
            for step_state in step_states.values()
            if step_state.status == STEP_STATUS_FAILED
            for task_id in step_state.task_ids
        }
        failed_tasks = [task for task in context.tasks if task.id in failed_task_ids]
        blocking_approvals = [
            approval for approval in context.planning_approvals
            if approval.approval_status == APPROVAL_STATUS_PENDING
        ]
        return {
            "work_item": self._record(context.work_item),
            "current_plan": self._record(context.current_plan),
            "progress": progress,
            "open_risks": self._open_risks(context),
            "blocking_approvals": [self._record(approval) for approval in blocking_approvals],
            "failed_tasks": [self._task_summary(task) for task in failed_tasks],
            "active_locks": [self._record(lock) for lock in context.active_resource_locks],
            "next_action": self._next_action(context, progress, blocking_approvals),
            "scheduling_signal": self.scheduling_signal_from_context(context, step_states),
            "recovery_actions": self.recovery_actions_from_context(context, step_states),
            "parallelization": self._parallelization_summary(context),
        }

    def _parallelization_summary(self, context: WorkItemExecutionContext) -> dict[str, Any] | None:
        plan = context.current_plan
        if plan is None or not isinstance(plan.raw_plan, dict):
            return None
        execution_plan = plan.raw_plan.get("executionPlan")
        if not isinstance(execution_plan, dict):
            return None
        diagnostics = execution_plan.get("parallelizationDiagnostics")
        if not isinstance(diagnostics, dict):
            return None
        return {
            "diagnostics": diagnostics,
            "suggestions": diagnostics.get("suggestions") if isinstance(diagnostics.get("suggestions"), list) else [],
        }


    def plan_structure(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> dict[str, Any] | None:
        context = self.repository.get_work_item_execution_context(work_item_id, plan_id)
        if context is None or context.current_plan is None:
            return None
        step_states = self._step_states(context)
        return {
            "work_item": self._record(context.work_item),
            "plan": self._record(context.current_plan),
            "delivery_phases": self._delivery_phase_structure(context, step_states),
        }

    def execution_map(
        self,
        work_item_id: str,
        plan_id: str | None = None,
    ) -> dict[str, Any] | None:
        context = self.repository.get_work_item_execution_context(work_item_id, plan_id)
        if context is None:
            return None
        step_states = self._step_states(context)
        links_by_step = self._links_by_step_id(context)
        tasks_by_id = {task.id: task for task in context.tasks}
        pipeline_by_id = {step.id: step for step in context.pipeline_steps}
        pipeline_by_task = defaultdict(list)
        for pipeline_step in context.pipeline_steps:
            pipeline_by_task[pipeline_step.task_id].append(pipeline_step)
        runs_by_task = defaultdict(list)
        runs_by_pipeline = defaultdict(list)
        for run in context.workflow_runs:
            runs_by_task[run.task_id].append(run)
            if run.pipeline_step_order is not None:
                runs_by_pipeline[(run.task_id, run.pipeline_step_order)].append(run)
        node_runs_by_run = defaultdict(list)
        for node_run in context.workflow_node_runs:
            node_runs_by_run[node_run.workflow_run_id].append(node_run)
        artifacts_by_run = defaultdict(list)
        task_level_artifacts = defaultdict(list)
        for artifact in context.artifacts:
            if artifact.workflow_run_id:
                artifacts_by_run[artifact.workflow_run_id].append(artifact)
            else:
                task_level_artifacts[artifact.task_id].append(artifact)
        locks_by_task = defaultdict(list)
        for lock in context.active_resource_locks:
            if lock.task_id:
                locks_by_task[lock.task_id].append(lock)
        dependencies_by_downstream = defaultdict(list)
        dependencies_by_upstream = defaultdict(list)
        for dependency in context.task_dependencies:
            dependencies_by_downstream[dependency.downstream_task_id].append(dependency)
            dependencies_by_upstream[dependency.upstream_task_id].append(dependency)

        entries: list[dict[str, Any]] = []
        mapped_task_ids: set[str] = set()
        for step in context.steps:
            links = links_by_step.get(step.id, [])
            linked_task_ids = list(dict.fromkeys(link.task_id for link in links))
            if not linked_task_ids:
                entries.append(self._execution_entry(step, step_states[step.id], None, None, [], [], [], [], [], [], [], tasks_by_id))
                continue
            for task_id in linked_task_ids:
                task = tasks_by_id.get(task_id)
                mapped_task_ids.add(task_id)
                link = next((candidate for candidate in links if candidate.task_id == task_id), links[0])
                pipeline_steps = (
                    [pipeline_by_id[link.pipeline_step_id]]
                    if link.pipeline_step_id in pipeline_by_id
                    else [candidate for candidate in pipeline_by_task[task_id] if candidate.plan_step_id == step.id]
                )
                if not pipeline_steps:
                    pipeline_steps = pipeline_by_task[task_id]
                workflow_runs = []
                for pipeline_step in pipeline_steps:
                    workflow_runs.extend(runs_by_pipeline.get((task_id, pipeline_step.step_order), []))
                if not workflow_runs:
                    workflow_runs = runs_by_task[task_id]
                node_runs = [node for run in workflow_runs for node in node_runs_by_run.get(run.id, [])]
                artifacts = [artifact for run in workflow_runs for artifact in artifacts_by_run.get(run.id, [])]
                artifacts.extend(task_level_artifacts.get(task_id, []))
                entries.append(
                    self._execution_entry(
                        step,
                        step_states[step.id],
                        task,
                        link,
                        pipeline_steps,
                        workflow_runs,
                        node_runs,
                        artifacts,
                        locks_by_task.get(task_id, []),
                        dependencies_by_downstream.get(task_id, []),
                        dependencies_by_upstream.get(task_id, []),
                        tasks_by_id,
                    )
                )
        return {
            "work_item": self._record(context.work_item),
            "plan": self._record(context.current_plan),
            "entries": entries,
            "unmapped_tasks": [self._task_summary(task) for task in context.tasks if task.id not in mapped_task_ids],
        }

    def scheduling_signal(self, work_item_id: str, plan_id: str | None = None) -> dict[str, Any] | None:
        context = self.repository.get_work_item_execution_context(work_item_id, plan_id)
        if context is None:
            return None
        return self.scheduling_signal_from_context(context, self._step_states(context))

    def recovery_actions(self, work_item_id: str, plan_id: str | None = None) -> dict[str, Any] | None:
        context = self.repository.get_work_item_execution_context(work_item_id, plan_id)
        if context is None:
            return None
        return {
            "work_item": self._record(context.work_item),
            "plan": self._record(context.current_plan),
            "actions": self.recovery_actions_from_context(context, self._step_states(context)),
        }

    def delivery_report(self, work_item_id: str, plan_id: str | None = None) -> dict[str, Any] | None:
        context = self.repository.get_work_item_execution_context(work_item_id, plan_id)
        if context is None:
            return None
        step_states = self._step_states(context)
        steps_by_status = defaultdict(list)
        for step in context.steps:
            steps_by_status[step_states[step.id].status].append(self._record(step))
        verification_results = [
            artifact for artifact in context.artifacts if artifact.type in VERIFICATION_ARTIFACT_TYPES
        ]
        delivery_artifacts = [
            artifact for artifact in context.artifacts if artifact.type in DELIVERY_ARTIFACT_TYPES
        ]
        plan_id_value = context.current_plan.id if context.current_plan is not None else None
        integration = None
        if plan_id_value is not None:
            latest_run = self.repository.get_latest_integration_run(work_item_id, plan_id_value)
            latest_verification = self.repository.get_latest_integration_full_verification(work_item_id, plan_id_value)
            delivery_allowed = self.repository.is_work_item_delivery_allowed(work_item_id, plan_id_value)
            delivery_blocker = self.repository.get_work_item_integration_delivery_blocker(work_item_id, plan_id_value)
            integration = {
                "latestRun": self._record(latest_run),
                "fullVerification": self._record(latest_verification),
                "deliveryAllowed": delivery_allowed,
                "blockedReason": delivery_blocker.get("code") if delivery_blocker else None,
                "blockedLabel": delivery_blocker.get("label") if delivery_blocker else None,
                "blockedDetail": delivery_blocker,
            }
        return {
            "work_item": self._record(context.work_item),
            "plan": self._record(context.current_plan),
            "progress": self._progress_summary(context, step_states),
            "task_summaries": [self._task_summary(task) for task in context.tasks],
            "completed_steps": steps_by_status[STEP_STATUS_COMPLETED],
            "skipped_steps": [],
            "failed_steps": steps_by_status[STEP_STATUS_FAILED],
            "blocked_steps": steps_by_status[STEP_STATUS_BLOCKED],
            "verification_results": [self._record(artifact) for artifact in verification_results],
            "approvals": [self._record(approval) for approval in context.planning_approvals],
            "fallback_records": [self._planning_trace_summary(trace) for trace in context.planning_traces if trace.fallback_used],
            "delivery_artifacts": [self._record(artifact) for artifact in delivery_artifacts],
            "follow_up_recommendations": self._follow_up_recommendations(context, step_states),
            "integration": integration,
        }

    def scheduling_signal_from_context(
        self,
        context: WorkItemExecutionContext,
        step_states: dict[str, StepState],
    ) -> dict[str, Any] | None:
        if context.current_plan is None:
            return None
        completed_keys = {
            step.step_key for step in context.steps if step_states[step.id].status == STEP_STATUS_COMPLETED
        }
        ready_step_ids: list[str] = []
        blocked_step_ids: list[str] = []
        for step in context.steps:
            state = step_states[step.id]
            dependencies_satisfied = all(dependency in completed_keys for dependency in step.dependencies)
            if state.status == STEP_STATUS_PENDING and dependencies_satisfied:
                ready_step_ids.append(step.id)
            elif state.status in {STEP_STATUS_BLOCKED, STEP_STATUS_FAILED} or not dependencies_satisfied:
                blocked_step_ids.append(step.id)
        required_capabilities = sorted({
            capability
            for step in context.steps
            for capability in self._required_capabilities(step.metadata)
        })
        human_gate_blocked = any(
            approval.approval_status == APPROVAL_STATUS_PENDING for approval in context.planning_approvals
        )
        risk_level = self._max_risk_level([step.risk_level for step in context.steps])
        recommended_concurrency = 1 if human_gate_blocked or risk_level == "high" else min(len(ready_step_ids), 3)
        return {
            "work_item_id": context.work_item.id,
            "plan_id": context.current_plan.id,
            "ready_step_ids": ready_step_ids,
            "blocked_step_ids": blocked_step_ids,
            "required_capabilities": required_capabilities,
            "human_gate_blocked": human_gate_blocked,
            "risk_level": risk_level,
            "recommended_concurrency": max(1, recommended_concurrency),
            "blocking_reasons": self._progress_summary(context, step_states)["blocking_reasons"],
        }

    def recovery_actions_from_context(
        self,
        context: WorkItemExecutionContext,
        step_states: dict[str, StepState],
    ) -> list[dict[str, Any]]:
        failed_task_ids = sorted({
            task_id
            for step_state in step_states.values()
            if step_state.status == STEP_STATUS_FAILED
            for task_id in step_state.task_ids
        })
        actions = [
            {
                "action": "retry_failed_task",
                "label": "Retry failed task",
                "enabled": bool(failed_task_ids),
                "reason": None if failed_task_ids else "No failed materialized task is linked to this WorkItem.",
                "target_type": "task",
                "target_id": failed_task_ids[0] if failed_task_ids else None,
                "requires_human_approval": False,
            },
            {
                "action": "retry_failed_phase",
                "label": "Retry failed phase",
                "enabled": False,
                "reason": "Phase retry is not enabled until phase lifecycle is persisted.",
                "target_type": "phase",
                "target_id": None,
                "requires_human_approval": True,
            },
            {
                "action": "regenerate_plan_from_failed_step",
                "label": "Regenerate plan from failed step",
                "enabled": False,
                "reason": "Plan regeneration must create a new plan version and is not automated in this phase.",
                "target_type": "plan_step",
                "target_id": None,
                "requires_human_approval": True,
            },
            {
                "action": "create_follow_up_work_item",
                "label": "Create follow-up WorkItem",
                "enabled": False,
                "reason": "Follow-up creation is exposed as a recommendation only in this phase.",
                "target_type": "work_item",
                "target_id": context.work_item.id,
                "requires_human_approval": False,
            },
        ]
        return actions

    def _step_states(self, context: WorkItemExecutionContext) -> dict[str, StepState]:
        links_by_step = self._links_by_step_id(context)
        tasks_by_id = {task.id: task for task in context.tasks}
        states: dict[str, StepState] = {}
        step_by_key = {step.step_key: step for step in context.steps}
        for step in context.steps:
            links = links_by_step.get(step.id, [])
            task_ids = list(dict.fromkeys(link.task_id for link in links))
            task_statuses = [tasks_by_id[task_id].status for task_id in task_ids if task_id in tasks_by_id]
            blocking_reasons: list[str] = []
            missing_dependencies = [
                dependency for dependency in step.dependencies
                if dependency in step_by_key and states.get(step_by_key[dependency].id, StepState(STEP_STATUS_PENDING, [], [])).status != STEP_STATUS_COMPLETED
            ]
            if not task_statuses:
                status = STEP_STATUS_BLOCKED if missing_dependencies else STEP_STATUS_PENDING
            else:
                status_set = set(task_statuses)
                if status_set & {TASK_STATUS_FAILED, TASK_STATUS_DEAD_LETTER}:
                    status = STEP_STATUS_FAILED
                    blocking_reasons.append("Linked task failed")
                elif status_set & {TASK_STATUS_NEEDS_HUMAN, TASK_STATUS_WAITING_FOR_APPROVAL}:
                    status = STEP_STATUS_BLOCKED
                    blocking_reasons.append("Waiting for human approval")
                elif status_set & {TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK}:
                    status = STEP_STATUS_BLOCKED
                    blocking_reasons.append("Waiting for resource lock")
                elif status_set & {TASK_STATUS_RUNNING, TASK_STATUS_QUEUED, TASK_STATUS_RETRY_LATER}:
                    status = STEP_STATUS_RUNNING
                elif status_set and status_set <= {TASK_STATUS_SUCCEEDED}:
                    status = STEP_STATUS_COMPLETED
                elif status_set and status_set <= {TASK_STATUS_CANCELLED}:
                    status = STEP_STATUS_CANCELLED
                elif status_set & {TASK_STATUS_CREATED}:
                    status = STEP_STATUS_PENDING
                else:
                    status = STEP_STATUS_PENDING
            if missing_dependencies:
                blocking_reasons.append("Waiting for dependency: " + ", ".join(missing_dependencies))
            if step.human_gate_required and any(
                approval.approval_status == APPROVAL_STATUS_PENDING
                and (not approval.related_step_ids or step.step_key in approval.related_step_ids or step.id in approval.related_step_ids)
                for approval in context.planning_approvals
            ):
                blocking_reasons.append("Planning human gate is pending")
                if status == STEP_STATUS_PENDING:
                    status = STEP_STATUS_BLOCKED
            states[step.id] = StepState(
                status=status,
                task_ids=task_ids,
                blocking_reasons=list(dict.fromkeys(blocking_reasons)),
            )
        return states

    def _links_by_step_id(self, context: WorkItemExecutionContext) -> dict[str, list[Any]]:
        links_by_step: dict[str, list[Any]] = defaultdict(list)
        for link in context.task_links:
            step_ids = []
            if link.plan_step_id:
                step_ids.append(link.plan_step_id)
            step_ids.extend(link.source_plan_step_ids or [])
            for step_id in dict.fromkeys(step_ids):
                links_by_step[step_id].append(link)
        return links_by_step

    def _progress_summary(
        self,
        context: WorkItemExecutionContext,
        step_states: dict[str, StepState],
    ) -> dict[str, Any]:
        counts = defaultdict(int)
        for state in step_states.values():
            counts[state.status] += 1
        total_steps = len(context.steps)
        progress_percent = int(round((counts[STEP_STATUS_COMPLETED] / total_steps) * 100)) if total_steps else 0
        current_step = next(
            (
                step for wanted in (STEP_STATUS_RUNNING, STEP_STATUS_BLOCKED, STEP_STATUS_PENDING)
                for step in context.steps if step_states[step.id].status == wanted
            ),
            None,
        )
        blocking_reasons = []
        for state in step_states.values():
            blocking_reasons.extend(state.blocking_reasons)
        for approval in context.planning_approvals:
            if approval.approval_status == APPROVAL_STATUS_PENDING:
                blocking_reasons.append(f"Planning approval pending: {approval.gate_stage}")
        if context.active_resource_locks:
            blocking_reasons.append(f"Active resource locks: {len(context.active_resource_locks)}")
        return {
            "total_steps": total_steps,
            "completed_steps": counts[STEP_STATUS_COMPLETED],
            "running_steps": counts[STEP_STATUS_RUNNING],
            "failed_steps": counts[STEP_STATUS_FAILED],
            "blocked_steps": counts[STEP_STATUS_BLOCKED],
            "pending_steps": counts[STEP_STATUS_PENDING],
            "cancelled_steps": counts[STEP_STATUS_CANCELLED],
            "progress_percent": progress_percent,
            "current_delivery_phase": current_step.delivery_phase_name if current_step else None,
            "current_process_phase": current_step.process_phase_name if current_step else None,
            "current_step": current_step.title if current_step else None,
            "blocking_reasons": list(dict.fromkeys(blocking_reasons)),
        }

    def _delivery_phase_structure(
        self,
        context: WorkItemExecutionContext,
        step_states: dict[str, StepState],
    ) -> list[dict[str, Any]]:
        delivery_groups: dict[str, dict[str, Any]] = {}
        process_groups: dict[tuple[str, str], dict[str, Any]] = {}
        for step in context.steps:
            delivery_key = step.delivery_phase_id or f"delivery:{step.delivery_phase_name or 'unassigned'}"
            process_key = step.process_phase_id or f"process:{step.process_phase_name or 'unassigned'}"
            delivery = delivery_groups.setdefault(
                delivery_key,
                {
                    "phase_id": step.delivery_phase_id,
                    "phase_key": delivery_key,
                    "name": step.delivery_phase_name,
                    "order": step.delivery_phase_order,
                    "status": STEP_STATUS_PENDING,
                    "source": "derived",
                    "process_phases": [],
                    "_statuses": [],
                },
            )
            process = process_groups.setdefault(
                (delivery_key, process_key),
                {
                    "phase_id": step.process_phase_id,
                    "phase_key": process_key,
                    "name": step.process_phase_name,
                    "order": step.process_phase_order,
                    "status": STEP_STATUS_PENDING,
                    "source": "derived",
                    "steps": [],
                    "_statuses": [],
                },
            )
            if process not in delivery["process_phases"]:
                delivery["process_phases"].append(process)
            state = step_states[step.id]
            process["steps"].append({
                "step": self._record(step),
                "status": state.status,
                "task_ids": state.task_ids,
                "blocking_reasons": state.blocking_reasons,
            })
            process["_statuses"].append(state.status)
            delivery["_statuses"].append(state.status)
        deliveries = sorted(
            delivery_groups.values(),
            key=lambda item: (item["order"] is None, item["order"] or 0, item["phase_key"]),
        )
        for delivery in deliveries:
            delivery["status"] = self._aggregate_status(delivery.pop("_statuses"))
            delivery["process_phases"].sort(
                key=lambda item: (item["order"] is None, item["order"] or 0, item["phase_key"]),
            )
            for process in delivery["process_phases"]:
                process["status"] = self._aggregate_status(process.pop("_statuses"))
        return deliveries

    def _execution_entry(
        self,
        step,
        state,
        task,
        link,
        pipeline_steps,
        workflow_runs,
        node_runs,
        artifacts,
        locks,
        upstream_dependencies,
        downstream_dependencies,
        tasks_by_id,
    ) -> dict[str, Any]:
        return {
            "plan_step": self._record(step),
            "step_status": state.status,
            "task": self._task_summary(task) if task else None,
            "link": self._record(link),
            "pipeline_steps": [self._record(item) for item in pipeline_steps],
            "workflow_runs": [self._record(item) for item in workflow_runs],
            "node_runs": [self._record(item) for item in node_runs],
            "artifacts": [self._record(item) for item in artifacts],
            "locks": [self._record(item) for item in locks],
            "blocking_reasons": state.blocking_reasons,
            "upstream_dependencies": self._dependency_edges(upstream_dependencies, "upstream_task_id", tasks_by_id),
            "downstream_dependencies": self._dependency_edges(downstream_dependencies, "downstream_task_id", tasks_by_id),
            "dependency_summary": self._dependency_summary(upstream_dependencies, downstream_dependencies, tasks_by_id),
        }

    def _dependency_edges(self, dependencies, related_task_field: str, tasks_by_id) -> list[dict[str, Any]]:
        edges = []
        for dependency in dependencies:
            related_task_id = getattr(dependency, related_task_field)
            related_task = tasks_by_id.get(related_task_id)
            edges.append({
                **self._record(dependency),
                "related_task": self._task_summary(related_task) if related_task else None,
            })
        return edges

    def _dependency_summary(self, upstream_dependencies, downstream_dependencies, tasks_by_id) -> dict[str, Any]:
        upstream_task_ids = list(dict.fromkeys(dependency.upstream_task_id for dependency in upstream_dependencies))
        downstream_task_ids = list(dict.fromkeys(dependency.downstream_task_id for dependency in downstream_dependencies))
        satisfied_upstream_task_ids = [
            task_id for task_id in upstream_task_ids
            if tasks_by_id.get(task_id) and tasks_by_id[task_id].status == TASK_STATUS_SUCCEEDED
        ]
        unsatisfied_upstream_task_ids = [task_id for task_id in upstream_task_ids if task_id not in satisfied_upstream_task_ids]
        return {
            "upstream_total": len(upstream_task_ids),
            "upstream_satisfied": len(satisfied_upstream_task_ids),
            "upstream_unsatisfied": len(unsatisfied_upstream_task_ids),
            "upstream_task_ids": upstream_task_ids,
            "satisfied_upstream_task_ids": satisfied_upstream_task_ids,
            "unsatisfied_upstream_task_ids": unsatisfied_upstream_task_ids,
            "downstream_total": len(downstream_task_ids),
            "downstream_task_ids": downstream_task_ids,
        }

    def _aggregate_status(self, statuses: list[str]) -> str:
        status_set = set(statuses)
        if not status_set:
            return STEP_STATUS_PENDING
        if STEP_STATUS_FAILED in status_set:
            return STEP_STATUS_FAILED
        if STEP_STATUS_BLOCKED in status_set:
            return STEP_STATUS_BLOCKED
        if STEP_STATUS_RUNNING in status_set:
            return STEP_STATUS_RUNNING
        if status_set == {STEP_STATUS_COMPLETED}:
            return STEP_STATUS_COMPLETED
        if status_set == {STEP_STATUS_CANCELLED}:
            return STEP_STATUS_CANCELLED
        return STEP_STATUS_PENDING

    def _next_action(self, context, progress, blocking_approvals) -> str:
        if context.current_plan is None:
            return "generate_plan"
        if context.current_plan.status == "proposed":
            return "approve_plan"
        if blocking_approvals:
            return "resolve_human_gate"
        if progress["failed_steps"]:
            return "retry_failed_task"
        if progress["total_steps"] and progress["completed_steps"] == progress["total_steps"]:
            return "review_delivery_report"
        if not context.task_links:
            return "materialize_plan"
        return "continue_execution"

    def _open_risks(self, context) -> list[dict[str, Any]]:
        risks = []
        if context.current_plan:
            for risk in context.current_plan.risks:
                risks.append(risk if isinstance(risk, dict) else {"reason": risk})
        for step in context.steps:
            if step.risk_level in {"medium", "high"}:
                risks.append({
                    "step_id": step.id,
                    "step_key": step.step_key,
                    "risk_level": step.risk_level,
                    "affected_areas": step.affected_areas or [],
                })
        return risks

    def _required_capabilities(self, metadata: dict[str, Any] | None) -> list[str]:
        hints = (metadata or {}).get("automationImpactHints") or {}
        capabilities = hints.get("requiredCapabilities") or hints.get("capabilityLocks") or []
        result = []
        for capability in capabilities:
            if isinstance(capability, str):
                result.append(capability)
            elif isinstance(capability, dict):
                name = capability.get("name") or capability.get("capability") or capability.get("key")
                if name:
                    result.append(str(name))
        return result

    def _max_risk_level(self, levels: list[str]) -> str:
        order = {"low": 0, "medium": 1, "high": 2}
        return max((level for level in levels if level in order), key=lambda level: order[level], default="low")

    def _follow_up_recommendations(self, context, step_states) -> list[str]:
        recommendations = []
        if any(state.status == STEP_STATUS_FAILED for state in step_states.values()):
            recommendations.append("Review failed steps and retry the linked failed tasks after resolving blockers.")
        if any(approval.approval_status == APPROVAL_STATUS_PENDING for approval in context.planning_approvals):
            recommendations.append("Resolve pending planning approvals before continuing execution.")
        if context.active_resource_locks:
            recommendations.append("Check active resource locks before starting additional concurrent work.")
        return recommendations

    def _planning_trace_summary(self, trace) -> dict[str, Any]:
        return {
            "id": trace.id,
            "run_id": trace.run_id,
            "agent_provider": trace.agent_provider,
            "agent_role": trace.agent_role,
            "fallback_used": trace.fallback_used,
            "error_summary": trace.error_summary,
            "created_at": trace.created_at,
        }

    def _task_summary(self, task) -> dict[str, Any] | None:
        if task is None:
            return None
        return {
            "id": task.id,
            "project_id": task.project_id,
            "title": task.title,
            "status": task.status,
            "workflow_id": task.workflow_id,
            "workflow_run_id": task.workflow_run_id,
            "workflow_definition_id": task.workflow_definition_id,
            "workflow_definition_version": task.workflow_definition_version,
            "workflow_definition_sha256": task.workflow_definition_sha256,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
        }

    def _record(self, record) -> dict[str, Any] | None:
        if record is None:
            return None
        return dict(record.__dict__)

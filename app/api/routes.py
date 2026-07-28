import re
from datetime import UTC, datetime
from inspect import isawaitable
from pathlib import Path, PurePath
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, StreamingResponse

from app.api.schemas import (
    AgentBackendResponse,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalRequestResponse,
    ApproveWorkItemPlanRequest,
    ArtifactResponse,
    AutomationDecisionResponse,
    AutomationRuleResponse,
    BackendProfilesResponse,
    BacklogItemResponse,
    BatchDeleteTaskFailureResponse,
    BatchDeleteTasksCountsResponse,
    BatchDeleteTasksRequest,
    BatchDeleteTasksResponse,
    BatchStartTaskFailureResponse,
    BatchStartTasksCountsResponse,
    BatchStartTasksRequest,
    BatchStartTasksResponse,
    BuiltinNodeResponse,
    BulkStartMaterializedPlanExecutionRunRequest,
    BulkStartMaterializedPlanExecutionRunResponse,
    CancelExecutionRunRequest,
    CancelTaskRequest,
    CancelTaskResponse,
    ClarifyWorkItemPlanRequest,
    CreateAutomationRuleRequest,
    CreateBacklogItemRequest,
    CreateProjectAgentRequest,
    CreateProjectRequest,
    CreateTaskFromTemplateRequest,
    CreateTaskFromTemplateResponse,
    CreateTaskRequest,
    CreateTaskTemplateRequest,
    CreateWorkflowRequest,
    CreateWorkItemRequest,
    DiagnosticLogReadResponse,
    DiagnosticLogSummary,
    ExecutionRunDetailResponse,
    FireAutomationRuleRequest,
    FullVerificationResponse,
    HumanGatePolicyConfigResponse,
    HumanGatePolicyConfigValues,
    HumanParticipationItemResponse,
    HumanParticipationResponse,
    IntegrationCancelRequest,
    IntegrationRetryRequest,
    IntegrationRunResponse,
    IntegrationStartRequest,
    IntegrationStatusResponse,
    MaterializeWorkItemPlanRequest,
    MaterializeWorkItemPlanResponse,
    PatchQueueResponse,
    PatchSetDriftApprovalRequest,
    PatchSetDriftApprovalResponse,
    PatchSetRetryRequest,
    PatchSetSupersedeRequest,
    PlanningApprovalRecordResponse,
    PlanningSchedulingSignalResponse,
    PreviewWorkItemPlanMaterializationResponse,
    ProjectAgentObservabilityResponse,
    ProjectAgentResponse,
    ProjectAgentRunResponse,
    ProjectResponse,
    ProjectStateResponse,
    RejectWorkItemPlanRequest,
    RepairWorkPackageResponse,
    RepairWorkPackageRetryRequest,
    ReparallelizeWorkItemPlanRequest,
    ReparallelizeWorkItemPlanResponse,
    RecoveryOperationRequest,
    RecoveryOperationResponse,
    ResourceLockResponse,
    RunSchedulerRequest,
    TaskBlockerResponse,
    RunSchedulerResponse,
    RuntimeLimitsResponse,
    RuntimeLimitsValues,
    SchedulerFiringResponse,
    SignalProjectAgentRequest,
    SignalProjectAgentResponse,
    StartProjectAgentResponse,
    StartReadyMaterializedPlanRequest,
    StartReadyMaterializedPlanResponse,
    StartTaskResponse,
    TaskDetailResponse,
    TaskEventResponse,
    TaskPipelineStepResponse,
    TaskResponse,
    TaskSummary,
    TaskTemplatePipelineStepResponse,
    TaskTemplateResponse,
    TaskWorkItemMembershipResponse,
    TemplateTaskStartResponse,
    UpdateBackendProfilesRequest,
    UpdateHumanGatePolicyConfigRequest,
    UpdateProjectAgentRequest,
    UpdateRuntimeLimitsRequest,
    UpdateTaskTemplateRequest,
    UpdateWorkflowDisplayRequest,
    UpdateWorkflowDraftRequest,
    ValidateBackendProfilesResponse,
    ValidateWorkflowRequest,
    ValidateWorkflowResponse,
    WorkflowDefinitionResponse,
    WorkflowDefinitionSummary,
    WorkflowDraftResponse,
    WorkflowEditableResponse,
    WorkflowNodeRunResponse,
    WorkflowRunResponse,
    WorkItemDeliveryReportResponse,
    WorkItemExecutionMapResponse,
    WorkItemExecutionPlanResponse,
    WorkItemListSummaryResponse,
    WorkItemOverviewResponse,
    WorkItemPatchApplyAttemptResponse,
    WorkItemPatchSetResponse,
    WorkItemPlanDetailResponse,
    WorkItemPlanExecutionRetryRequest,
    WorkItemPlanExecutionRunResponse,
    WorkItemPlanExecutionStartRequest,
    WorkItemPlanGenerationJobResponse,
    WorkItemPlanGenerationJobStatusResponse,
    WorkItemPlanStepGroupResponse,
    WorkItemPlanStepResponse,
    WorkItemPlanStructureResponse,
    WorkItemPlanSummaryResponse,
    WorkItemRecoveryActionsResponse,
    WorkItemResponse,
    WorkItemSpecFreezeListResponse,
    WorkItemTaskLinkResponse,
)
from app.config import Settings, get_settings
from app.db.connection import check_connection
from app.db.repository import (
    APPROVAL_STATUS_APPROVED,
    APPROVAL_STATUS_CHANGES_REQUESTED,
    APPROVAL_STATUS_EXPIRED,
    APPROVAL_STATUS_PENDING,
    APPROVAL_STATUS_REJECTED,
    SCHEDULER_FIRING_SUCCEEDED,
    STARTABLE_STATUSES,
    TASK_CANCELLABLE_STATUSES,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DEAD_LETTER,
    TASK_STATUS_FAILED,
    TASK_STATUS_NEEDS_HUMAN,
    TASK_STATUS_QUEUED,
    TASK_STATUS_RETRY_LATER,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TASK_STATUS_WAITING_FOR_APPROVAL,
    WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES,
    WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
    WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
    WORK_ITEM_PLAN_STATUS_MATERIALIZED,
    RuntimeComponentHealth,
    TaskDeleteConflictError,
    TaskNotFoundError,
    TaskRepository,
    TaskTemplateConflictError,
    TaskTemplateDisabledError,
    TaskTemplateNotFoundError,
    WorkflowDefinitionConflictError,
    WorkflowDefinitionDeleteForbiddenError,
    WorkflowDefinitionNotFoundError,
    WorkItemMaterializationNotImplementedError,
    WorkItemNotFoundError,
    WorkItemPlanConflictError,
    WorkItemPlanNotFoundError,
)
from app.platform_nodes.agent_backends import AnthropicSdkBackendConfig, LocalCliBackendConfig
from app.platform_nodes.agent_backends.profiles import (
    read_backend_profiles_text,
    summarize_backend_profiles,
    validate_backend_profiles_yaml,
    write_backend_profiles_text,
)
from app.platform_nodes.agent_backends.registry import (
    BackendCatalogEntry,
    list_agent_backend_catalog,
)
from app.platform_nodes.builtins.current_graph import build_default_registry
from app.platform_nodes.registry import NodeRegistration
from app.platform_nodes.runtime_limits import (
    default_runtime_limits,
    read_runtime_limits_text,
    validate_runtime_limits_yaml,
    write_runtime_limits,
)
from app.services.backlog_scheduler import run_backlog_scheduler_once
from app.services.execution_run_continuation import (
    continue_work_item_plan_execution_run,
    refresh_service_scheduler_execution_run_terminal_state,
)
from app.services.execution_run_detail import build_execution_run_detail
from app.services.materialized_dag_scheduler import (
    StartMaterializedPlanConflictError,
    StartMaterializedPlanNotFoundError,
    start_ready_materialized_work_item_tasks,
)
from app.services.patch_queue import build_patch_queue
from app.services.project_agent_starter import (
    ProjectAgentStartNotFoundError,
    ProjectAgentStartTemporalError,
    ensure_project_agent_workflow,
    signal_project_agent_workflow,
)
from app.services.recovery_protocol import (
    RecoveryOperationResult,
    recover_execution_run,
    recover_task_start,
    recover_work_item,
)
from app.services.task_event_stream import TaskEventStreamService
from app.services.task_starter import (
    TaskStartConflictError,
    TaskStartNotFoundError,
    TaskStartTemporalError,
    start_existing_task_workflow,
)
from app.services.task_template_runner import (
    TEMPLATE_TASK_START_RETRY_LATER,
    create_and_start_task_from_template,
)
from app.services.work_item_observability import WorkItemObservabilityService
from app.services.work_item_plan_generation import WorkItemPlanGenerationService
from app.temporal_app.client import get_temporal_client
from app.temporal_app.project_agent_scheduling import clamp_wakeup_seconds
from app.temporal_app.workflows import (
    IntegrationArbiterWorkflow,
    TaskWorkflow,
    WorkItemPlanExecutionWorkflow,
)
from app.work_item_human_gate_config import (
    default_human_gate_policy_config,
    read_human_gate_policy_config_text,
    validate_human_gate_policy_config_yaml,
    write_human_gate_policy_config,
)
from app.workflows.loader import load_workflow_yaml_text, workflow_sha256
from app.workflows.validator import WorkflowValidationError, validate_workflow

router = APIRouter()


_work_item_plan_generation_service = WorkItemPlanGenerationService()
_task_event_stream_service = TaskEventStreamService()


SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_repository(settings: SettingsDep) -> TaskRepository:
    return TaskRepository(settings.sqlite_path, settings=settings)


RepositoryDep = Annotated[TaskRepository, Depends(get_repository)]


async def resolve_temporal_client(request: Request) -> object:
    dependency = request.app.dependency_overrides.get(get_temporal_client, get_temporal_client)
    result = dependency()
    if isawaitable(result):
        return await result
    return result


TemporalClientDep = Annotated[object, Depends(resolve_temporal_client)]


def get_work_item_plan_generation_service() -> WorkItemPlanGenerationService:
    return _work_item_plan_generation_service


def get_task_event_stream_service() -> TaskEventStreamService:
    return _task_event_stream_service


WorkItemPlanGenerationServiceDep = Annotated[
    WorkItemPlanGenerationService,
    Depends(get_work_item_plan_generation_service),
]
TaskEventStreamServiceDep = Annotated[
    TaskEventStreamService,
    Depends(get_task_event_stream_service),
]


def to_project_response(project) -> ProjectResponse:
    return ProjectResponse(**project.__dict__)


def to_work_item_response(work_item) -> WorkItemResponse:
    return WorkItemResponse(**work_item.__dict__)


def to_work_item_plan_summary_response(plan) -> WorkItemPlanSummaryResponse:
    return WorkItemPlanSummaryResponse(**plan.__dict__)


def to_work_item_plan_step_response(step) -> WorkItemPlanStepResponse:
    return WorkItemPlanStepResponse(**step.__dict__)


def to_planning_approval_record_response(record) -> PlanningApprovalRecordResponse:
    return PlanningApprovalRecordResponse(**record.__dict__)


def to_work_item_plan_detail_response(detail) -> WorkItemPlanDetailResponse:
    steps = [to_work_item_plan_step_response(step) for step in detail.steps]
    grouped_steps: list[WorkItemPlanStepGroupResponse] = []
    groups: dict[tuple[str | None, str | None], WorkItemPlanStepGroupResponse] = {}
    for step, response_step in zip(detail.steps, steps, strict=True):
        key = (step.delivery_phase_id, step.process_phase_id)
        group = groups.get(key)
        if group is None:
            group = WorkItemPlanStepGroupResponse(
                delivery_phase_id=step.delivery_phase_id,
                delivery_phase_name=step.delivery_phase_name,
                delivery_phase_order=step.delivery_phase_order,
                process_phase_id=step.process_phase_id,
                process_phase_name=step.process_phase_name,
                process_phase_order=step.process_phase_order,
                steps=[],
            )
            groups[key] = group
            grouped_steps.append(group)
        group.steps.append(response_step)
    return WorkItemPlanDetailResponse(
        work_item=to_work_item_response(detail.work_item),
        plan=to_work_item_plan_summary_response(detail.plan),
        steps=steps,
        grouped_steps=grouped_steps,
        execution_plan=detail.plan.raw_plan.get("executionPlan"),
    )


def ensure_project_work_item(repository: TaskRepository, project_id: str, work_item_id: str):
    work_item = repository.get_work_item(work_item_id)
    if work_item is None or work_item.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item not found")
    return work_item


def to_work_item_execution_plan_response(execution_plan) -> WorkItemExecutionPlanResponse:
    package_payloads = []
    for package in execution_plan.packages:
        payload = package.__dict__.copy()
        isolation_hints = payload.get("isolation_hints") or {}
        execution_hints = isolation_hints.get("executionPlan") if isinstance(isolation_hints, dict) else None
        if not isinstance(execution_hints, dict):
            execution_hints = {}
        payload["parallel_group"] = getattr(package, "parallel_group", None) or execution_hints.get("parallelGroup")
        package_payloads.append(payload)
    return WorkItemExecutionPlanResponse(
        work_item_id=execution_plan.work_item_id,
        plan_id=execution_plan.plan_id,
        source=execution_plan.source,
        packages=package_payloads,
        dependencies=[dependency.__dict__ for dependency in execution_plan.dependencies],
        conflicts=[conflict.__dict__ for conflict in execution_plan.conflicts],
    )


def to_work_item_spec_freeze_list_response(spec_freezes) -> WorkItemSpecFreezeListResponse:
    return WorkItemSpecFreezeListResponse(
        work_item_id=spec_freezes.work_item_id,
        plan_id=spec_freezes.plan_id,
        source=spec_freezes.source,
        items=[item.__dict__ for item in spec_freezes.items],
    )


def to_work_item_patch_set_response(patch_set) -> WorkItemPatchSetResponse:
    return WorkItemPatchSetResponse(**patch_set.__dict__)


def to_work_item_patch_apply_attempt_response(attempt) -> WorkItemPatchApplyAttemptResponse:
    return WorkItemPatchApplyAttemptResponse(**attempt.__dict__)


def to_integration_run_response(run) -> IntegrationRunResponse:
    return IntegrationRunResponse(**run.__dict__)


def to_full_verification_response(verification) -> FullVerificationResponse:
    return FullVerificationResponse(**verification.__dict__)


def to_patch_set_drift_approval_response(approval) -> PatchSetDriftApprovalResponse:
    return PatchSetDriftApprovalResponse(**approval.__dict__)


def to_repair_work_package_response(repair_package) -> RepairWorkPackageResponse:
    return RepairWorkPackageResponse(**repair_package.__dict__)


def to_task_response(task) -> TaskResponse:
    return TaskResponse(**task.__dict__)


def to_task_summary(task, parallel_status=None) -> TaskSummary:
    return TaskSummary(
        id=task.id,
        project_id=task.project_id,
        title=task.title,
        status=task.status,
        workflow_id=task.workflow_id,
        workflow_run_id=task.workflow_run_id,
        workflow_definition_id=task.workflow_definition_id,
        workflow_definition_version=task.workflow_definition_version,
        workflow_definition_sha256=task.workflow_definition_sha256,
        created_at=task.created_at,
        updated_at=task.updated_at,
        parallel_status=parallel_status.__dict__ if parallel_status is not None else None,
    )


def to_task_pipeline_step_response(step) -> TaskPipelineStepResponse:
    return TaskPipelineStepResponse(**step.__dict__)


def to_resource_lock_response(lock) -> ResourceLockResponse:
    return ResourceLockResponse(**lock.__dict__)


def resource_lock_blocking_from_task_detail(detail) -> dict[str, Any] | None:
    for event in reversed(detail.events):
        if event.type == "TASK_BLOCKED_BY_RESOURCE_LOCK" and isinstance(event.payload, dict):
            return event.payload
    for run in reversed(detail.workflow_runs):
        if isinstance(run.error, dict):
            error_type = str(run.error.get("type") or run.error.get("error_type") or "")
            reason = str(run.error.get("reason") or run.error.get("message") or "")
            if "RESOURCE_LOCK" in error_type.upper() or "resource_lock" in reason.lower():
                return run.error
    return None


def _payload_value(payload: dict[str, Any] | None, *keys: str) -> Any:
    if not isinstance(payload, dict):
        return None
    for key in keys:
        if key in payload and payload[key] not in (None, ""):
            return payload[key]
    return None


def _resource_lock_matches_blocking_payload(lock, payload: dict[str, Any]) -> bool:
    lock_id = _payload_value(payload, "blocking_lock_id", "blockingLockId", "lock_id", "lockId")
    blocking_task_id = _payload_value(payload, "blocking_task_id", "blockingTaskId", "conflicting_task_id", "conflictingTaskId")
    blocking_resource_key = _payload_value(
        payload,
        "blocking_resource_key",
        "blockingResourceKey",
        "resource_key",
        "resourceKey",
        "requested_resource_key",
        "requestedResourceKey",
    )
    blocking_holder_id = _payload_value(payload, "blocking_holder_id", "blockingHolderId", "holder_id", "holderId")
    return bool(
        (lock_id and lock.id == lock_id)
        or (blocking_task_id and lock.task_id == blocking_task_id)
        or (blocking_resource_key and lock.resource_key == blocking_resource_key)
        or (blocking_holder_id and lock.holder_id == blocking_holder_id)
    )


def _resource_lock_blocker_from_payload(
    payload: dict[str, Any] | None,
    *,
    active_locks: list[Any] | None = None,
    task_status: str | None = None,
) -> TaskBlockerResponse | None:
    active_locks = active_locks or []
    if not isinstance(payload, dict):
        if task_status != TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK:
            return None
        return TaskBlockerResponse(
            kind="resource_lock",
            reason="resource_lock_blocked",
            message="Task is blocked by a resource lock, but no detailed lock payload is available.",
            next_action="wait_for_lock_release",
        )

    matching_lock = next(
        (lock for lock in active_locks if _resource_lock_matches_blocking_payload(lock, payload)),
        None,
    )
    resource_key = _payload_value(payload, "requested_resource_key", "requestedResourceKey", "resource_key", "resourceKey")
    blocking_resource_key = _payload_value(payload, "blocking_resource_key", "blockingResourceKey")
    requested_mode = _payload_value(payload, "requested_mode", "requestedMode")
    blocking_mode = _payload_value(payload, "blocking_mode", "blockingMode")
    blocking_holder_id = _payload_value(payload, "blocking_holder_id", "blockingHolderId")
    blocking_task_id = _payload_value(payload, "blocking_task_id", "blockingTaskId", "conflicting_task_id", "conflictingTaskId")
    heartbeat_at = _payload_value(
        payload,
        "blocking_lock_heartbeat_at",
        "blockingLockHeartbeatAt",
        "lock_heartbeat_at",
        "lockHeartbeatAt",
        "heartbeat_at",
        "heartbeatAt",
    )
    expires_at = _payload_value(
        payload,
        "blocking_lock_expires_at",
        "blockingLockExpiresAt",
        "lock_expires_at",
        "lockExpiresAt",
        "expires_at",
        "expiresAt",
    )
    if matching_lock is not None:
        blocking_resource_key = blocking_resource_key or matching_lock.resource_key
        blocking_mode = blocking_mode or matching_lock.mode
        blocking_holder_id = blocking_holder_id or matching_lock.holder_id
        blocking_task_id = blocking_task_id or matching_lock.task_id
        heartbeat_at = heartbeat_at or matching_lock.heartbeat_at
        expires_at = expires_at or matching_lock.expires_at
    reason = str(_payload_value(payload, "reason", "conflict_reason", "conflictReason", "message") or "resource_lock_conflict")
    blocked_resource = resource_key or blocking_resource_key or "requested resource"
    holder = blocking_task_id or blocking_holder_id or "another holder"
    return TaskBlockerResponse(
        kind="resource_lock",
        reason=reason,
        message=f"Task cannot start because {blocked_resource} is held by {holder}.",
        resource_key=resource_key or blocking_resource_key,
        requested_mode=requested_mode,
        blocking_resource_key=blocking_resource_key or resource_key,
        blocking_mode=blocking_mode,
        blocking_holder_id=blocking_holder_id,
        blocking_task_id=blocking_task_id,
        blocking_lock_heartbeat_at=heartbeat_at,
        blocking_lock_expires_at=expires_at,
        next_action="wait_for_lock_release",
    )


def task_blockers_from_detail(repository: TaskRepository, detail) -> list[TaskBlockerResponse]:
    blockers: list[TaskBlockerResponse] = []
    task = detail.task
    task_id = task.id
    project_active_locks = repository.list_active_resource_locks(project_id=task.project_id, limit=500) if task.project_id else []
    task_active_locks = repository.list_active_resource_locks_for_task(task_id)
    active_locks = list({lock.id: lock for lock in [*project_active_locks, *task_active_locks]}.values())

    dependencies = repository.list_unsatisfied_task_dependencies(task_id)
    if dependencies:
        upstream_task_ids = list(dict.fromkeys(dependency.upstream_task_id for dependency in dependencies))
        blockers.append(
            TaskBlockerResponse(
                kind="dependency",
                reason="unsatisfied_dependencies",
                message="Task is waiting for upstream tasks to succeed.",
                upstream_task_ids=upstream_task_ids,
                next_action="wait_for_upstream_tasks",
            )
        )

    lock_blocker = _resource_lock_blocker_from_payload(
        resource_lock_blocking_from_task_detail(detail),
        active_locks=active_locks,
        task_status=task.status,
    )
    if lock_blocker is not None:
        blockers.append(lock_blocker)

    human_gates = [
        approval
        for approval in repository.list_approval_requests(
            task_id=task_id,
            status=APPROVAL_STATUS_PENDING,
            limit=200,
        )
        if (approval.metadata or {}).get("kind") == "HUMAN_GATE"
    ]
    if human_gates or task.status in {TASK_STATUS_NEEDS_HUMAN, TASK_STATUS_WAITING_FOR_APPROVAL}:
        blockers.append(
            TaskBlockerResponse(
                kind="human_gate",
                reason="human_gate_pending",
                message="Task is waiting for a human approval gate.",
                next_action="resolve_human_gate",
            )
        )

    if repository.is_materialized_task_blocked_by_spec_freeze(task_id):
        blockers.append(
            TaskBlockerResponse(
                kind="spec_freeze",
                reason="spec_freeze_not_approved",
                message="Task is blocked until the materialized plan spec freeze is approved.",
                next_action="approve_spec_freeze",
            )
        )

    if task.status in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING, TASK_STATUS_SUCCEEDED, TASK_STATUS_CANCELLED, TASK_STATUS_DEAD_LETTER}:
        blockers.append(
            TaskBlockerResponse(
                kind="workflow_state",
                reason="task_not_startable",
                message=f"Task cannot be started while status is {task.status}.",
                next_action="inspect_task_status",
            )
        )

    return blockers


def to_task_template_pipeline_step_response(step) -> TaskTemplatePipelineStepResponse:
    return TaskTemplatePipelineStepResponse(**step.__dict__)


def _work_package_id_from_materialization_key(materialization_key: str | None) -> str | None:
    if not materialization_key or ":package:" not in materialization_key:
        return None
    return materialization_key.split(":package:", 1)[1].rsplit(":", 1)[0]


def _role_from_link_type(link_type: str) -> str | None:
    if link_type == "integration_task":
        return "integration"
    if link_type == "verification_task":
        return "verification"
    if link_type == "repair_task":
        return "repair"
    if link_type == "work_package_task":
        return "implementation"
    return None


def to_work_item_task_link_response(link) -> WorkItemTaskLinkResponse:
    return WorkItemTaskLinkResponse(
        **link.__dict__,
        work_package_id=_work_package_id_from_materialization_key(link.materialization_key),
        role=_role_from_link_type(link.link_type),
    )


def to_task_work_item_membership_response(work_item, link) -> TaskWorkItemMembershipResponse:
    return TaskWorkItemMembershipResponse(
        work_item=to_work_item_response(work_item),
        link=to_work_item_task_link_response(link),
    )


def to_materialize_work_item_plan_response(
    result,
    *,
    execution=None,
    auto_start_result=None,
    auto_start_error: dict[str, Any] | None = None,
) -> MaterializeWorkItemPlanResponse:
    return MaterializeWorkItemPlanResponse(
        status="materialized" if result.created else "already_materialized",
        message=(
            "Work item plan materialized."
            if result.created
            else "Work item plan was already materialized."
        ),
        work_item_id=result.work_item_id,
        plan_id=result.plan_id,
        task_ids=result.task_ids,
        pipeline_step_ids=result.pipeline_step_ids,
        created=result.created,
        links=[to_work_item_task_link_response(link) for link in result.links],
        created_tasks=[
            {
                "taskId": link.task_id,
                "workPackageId": _work_package_id_from_materialization_key(link.materialization_key),
                "sourcePlanStepIds": link.source_plan_step_ids,
                "role": _role_from_link_type(link.link_type),
                "linkType": link.link_type,
            }
            for link in result.links
            if link.link_type in {"work_package_task", "integration_task", "verification_task", "repair_task"}
        ],
        dependencies=[
            {
                "upstreamTaskId": dependency.upstream_task_id,
                "downstreamTaskId": dependency.downstream_task_id,
                "type": dependency.dependency_type,
                "metadata": dependency.metadata,
            }
            for dependency in result.task_dependencies
        ],
        parallelization_mode=result.parallelization_mode,
        before_optimization=result.before_optimization,
        after_optimization=result.after_optimization,
        parallelization_diagnostics=result.parallelization_diagnostics,
        execution=to_work_item_plan_execution_response(execution) if execution is not None else None,
        auto_start_result=(
            to_start_ready_materialized_plan_response(auto_start_result).model_dump(by_alias=True)
            if auto_start_result is not None
            else None
        ),
        auto_start_error=auto_start_error,
    )


def execution_run_id(execution) -> str:
    return execution.workflow_id or f"{execution.work_item_id}:{execution.plan_id}:attempt-{execution.attempt}"


def to_recovery_operation_response(result: RecoveryOperationResult) -> RecoveryOperationResponse:
    return RecoveryOperationResponse(
        target_type=result.target_type,
        target_id=result.target_id,
        action=result.action,
        status=result.status,
        reason=result.reason,
        affected_task_ids=result.affected_task_ids,
        details=result.details,
    )


def to_work_item_plan_execution_response(execution) -> WorkItemPlanExecutionRunResponse:
    return WorkItemPlanExecutionRunResponse(
        work_item_id=execution.work_item_id,
        plan_id=execution.plan_id,
        execution_run_id=execution_run_id(execution),
        mode=execution.mode,
        workflow_id=execution.workflow_id,
        workflow_run_id=execution.workflow_run_id,
        status=execution.status,
        failure_policy=execution.failure_policy,
        max_parallel=execution.max_parallel,
        started_at=execution.started_at,
        completed_at=execution.completed_at,
        running_task_ids=execution.running_task_ids,
        succeeded_task_ids=execution.succeeded_task_ids,
        failed_task_ids=execution.failed_task_ids,
        blocked_task_ids=execution.blocked_task_ids,
        blocked_task_details=execution.blocked_task_details,
        skipped_task_ids=execution.skipped_task_ids,
        last_batch_task_ids=execution.last_batch_task_ids,
        selected_task_ids=execution.selected_task_ids,
        start_mode=execution.start_mode,
        counts=execution.counts,
        last_error=execution.last_error,
        attempt=execution.attempt,
    )


def _workflow_run_id_from_handle(handle: object) -> str | None:
    for attribute in ("result_run_id", "run_id", "first_execution_run_id"):
        value = getattr(handle, attribute, None)
        if isinstance(value, str) and value:
            return value
    execution = getattr(handle, "execution", None)
    value = getattr(execution, "run_id", None)
    return value if isinstance(value, str) and value else None


async def _start_work_item_plan_execution_workflow(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    mode: str = WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
    failure_policy: str = "fail_fast",
    max_parallel: int | None = None,
    force_restart: bool = False,
):
    workflow_id = f"work-item-plan-exec-{work_item_id}-{plan_id}"
    try:
        execution = repository.start_work_item_plan_execution_run(
            work_item_id=work_item_id,
            plan_id=plan_id,
            mode=mode,
            workflow_id=workflow_id,
            failure_policy=failure_policy,
            max_parallel=max_parallel,
            force_new_attempt=force_restart,
        )
        options = {
            "workflow_id": workflow_id,
            "mode": mode,
            "failure_policy": failure_policy,
            "max_parallel": max_parallel,
            "force_new_attempt": force_restart,
        }
        try:
            handle = await temporal_client.start_workflow(
                WorkItemPlanExecutionWorkflow.run,
                project_id,
                work_item_id,
                plan_id,
                options,
                id=workflow_id,
                task_queue=settings.temporal_task_queue,
            )
        except Exception as exc:  # noqa: BLE001 - support fake clients and Temporal already-started variants.
            if exc.__class__.__name__ != "WorkflowAlreadyStartedError":
                repository.fail_work_item_plan_execution_run(
                    work_item_id,
                    plan_id,
                    error={"reason": str(exc)},
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Failed to start plan execution workflow: {exc}",
                ) from exc
        else:
            execution = repository.mark_work_item_plan_execution_running(
                work_item_id,
                plan_id,
                workflow_id=workflow_id,
                workflow_run_id=_workflow_run_id_from_handle(handle),
            ) or execution
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return execution


def _start_ready_parallelization_diagnostics(result) -> dict[str, Any] | None:
    diagnostics = getattr(result, "parallelization_diagnostics", None)
    if isinstance(diagnostics, dict):
        payload: dict[str, Any] = dict(diagnostics)
    elif not getattr(result, "dry_run", False):
        return None
    else:
        payload = {}
    selected_task_ids = list(getattr(result, "selected_task_ids", []) or [])
    blocked = list(getattr(result, "blocked", []) or [])
    skipped = list(getattr(result, "skipped", []) or [])
    predicted_conflicts = list(getattr(result, "predicted_conflicts", []) or [])
    runtime_selection = {
        "selectedTaskIds": selected_task_ids,
        "blockedCount": len(blocked),
        "skippedCount": len(skipped),
        "remainingReadyCount": getattr(result, "remaining_ready_count", 0),
        "maxParallel": getattr(result, "max_parallel", None),
        "effectiveMaxParallel": getattr(result, "effective_max_parallel", None),
        "capacity": getattr(result, "capacity", None),
        "limits": getattr(getattr(result, "limits", None), "__dict__", {}),
        "activeCounts": getattr(getattr(result, "active_counts", None), "__dict__", {}),
        "predictedConflicts": [getattr(conflict, "__dict__", {}) for conflict in predicted_conflicts],
    }
    payload.setdefault("maxParallelism", getattr(result, "effective_max_parallel", None))
    payload["runtimeSelection"] = runtime_selection
    hints = []
    seen_hints: set[str] = set()
    for item in blocked:
        hint = getattr(item, "parallelization_hint", None)
        if isinstance(hint, str) and hint and hint not in seen_hints:
            hints.append({"type": getattr(item, "reason", "blocked"), "message": hint})
            seen_hints.add(hint)
    if hints and not isinstance(payload.get("suggestions"), list):
        payload["suggestions"] = hints
    elif hints:
        payload["suggestions"] = [*payload["suggestions"], *hints]
    return payload


def to_start_ready_materialized_plan_response(result) -> StartReadyMaterializedPlanResponse:
    return StartReadyMaterializedPlanResponse(
        work_item_id=result.work_item_id,
        plan_id=result.plan_id,
        started_task_ids=[task.task_id for task in result.started],
        selected_task_ids=list(getattr(result, "selected_task_ids", []) or []),
        started=[task.__dict__ for task in result.started],
        blocked=[task.__dict__ for task in result.blocked],
        skipped=[task.__dict__ for task in result.skipped],
        remaining_ready_count=result.remaining_ready_count,
        max_parallel=result.max_parallel,
        effective_max_parallel=result.effective_max_parallel,
        active_count=result.active_count,
        capacity=result.capacity,
        limits=result.limits.__dict__,
        active_counts=result.active_counts.__dict__,
        predicted_conflicts=[conflict.__dict__ for conflict in result.predicted_conflicts],
        parallelization_diagnostics=_start_ready_parallelization_diagnostics(result),
        dry_run=result.dry_run,
    )


def _dedupe_task_ids(task_ids: list[str]) -> list[str]:
    return list(dict.fromkeys(task_id for task_id in task_ids if task_id))


def to_task_template_response(template, repository: TaskRepository) -> TaskTemplateResponse:
    return TaskTemplateResponse(
        **template.__dict__,
        pipeline_steps=[
            to_task_template_pipeline_step_response(step)
            for step in repository.list_task_template_pipeline_steps(template.id)
        ],
    )


def to_workflow_run_response(workflow_run) -> WorkflowRunResponse:
    return WorkflowRunResponse(**workflow_run.__dict__)


def to_workflow_node_run_response(workflow_node_run) -> WorkflowNodeRunResponse:
    return WorkflowNodeRunResponse(**workflow_node_run.__dict__)


def to_backlog_item_response(item) -> BacklogItemResponse:
    return BacklogItemResponse(**item.__dict__)


def to_automation_rule_response(rule) -> AutomationRuleResponse:
    return AutomationRuleResponse(**rule.__dict__)


def to_automation_decision_response(decision) -> AutomationDecisionResponse:
    return AutomationDecisionResponse(**decision.__dict__)


def to_scheduler_firing_response(firing, backlog_item=None) -> SchedulerFiringResponse:
    return SchedulerFiringResponse(
        **firing.__dict__,
        backlog_item=to_backlog_item_response(backlog_item) if backlog_item else None,
    )


def to_project_agent_response(agent) -> ProjectAgentResponse:
    return ProjectAgentResponse(**agent.__dict__)


def normalize_project_agent_settings(settings: dict[str, Any] | None) -> dict[str, Any] | None:
    if settings is None:
        return None
    normalized = dict(settings)
    if "wakeup_seconds" in normalized:
        normalized["wakeup_seconds"] = clamp_wakeup_seconds(normalized.get("wakeup_seconds"))
    return normalized


def project_agent_update_changed_fields(request: UpdateProjectAgentRequest) -> list[str]:
    changed = []
    for field in ("mode", "enabled", "max_concurrent_tasks", "daily_budget", "next_wakeup_at", "state", "settings"):
        if getattr(request, field) is not None:
            changed.append(field)
    return changed


def to_project_agent_run_response(run) -> ProjectAgentRunResponse:
    return ProjectAgentRunResponse(**run.__dict__)


def to_project_state_response(state_record) -> ProjectStateResponse:
    return ProjectStateResponse(**state_record.__dict__)


def to_approval_request_response(approval_request) -> ApprovalRequestResponse:
    return ApprovalRequestResponse(**approval_request.__dict__)


def to_workflow_definition_summary(definition) -> WorkflowDefinitionSummary:
    return WorkflowDefinitionSummary(
        id=definition.id,
        version=definition.version,
        name=definition.name,
        description=definition.description,
        sha256=definition.sha256,
        is_active=definition.is_active,
        is_builtin=definition.is_builtin,
        can_delete=not definition.is_builtin,
        category=definition.category,
        pinned=definition.pinned,
        created_at=definition.created_at,
        updated_at=definition.updated_at,
    )


def to_workflow_definition_response(definition) -> WorkflowDefinitionResponse:
    return WorkflowDefinitionResponse(
        **to_workflow_definition_summary(definition).model_dump(),
        yaml_text=definition.yaml_text,
        normalized_json=definition.normalized_json,
    )


def to_workflow_draft_response(draft) -> WorkflowDraftResponse:
    return WorkflowDraftResponse(
        workflow_id=draft.workflow_id,
        yaml_text=draft.yaml_text,
        updated_at=draft.updated_at,
    )


def to_builtin_node_response(registration: NodeRegistration) -> BuiltinNodeResponse:
    return BuiltinNodeResponse(
        key=registration.key,
        title=registration.title,
        description=registration.description,
        category=registration.category,
        stage=registration.stage,
        artifact_type=registration.artifact_type,
        capabilities=list(registration.capabilities),
        side_effect_level=registration.side_effect_level,
        output_artifacts=list(registration.output_artifacts),
        config_schema=registration.config_schema.model_json_schema(),
    )


def to_agent_backend_response(entry: BackendCatalogEntry) -> AgentBackendResponse:
    return AgentBackendResponse(
        type=entry.type,
        title=entry.title,
        description=entry.description,
        capabilities=list(entry.capabilities),
        builtin_node_key=entry.builtin_node_key,
        config_schema=entry.config_schema,
        example_config=entry.example_config,
        workflow_example=entry.workflow_example,
    )


def backend_profiles_response(settings: Settings) -> BackendProfilesResponse:
    path, exists, yaml_text = read_backend_profiles_text(settings)
    config, errors = validate_backend_profiles_yaml(yaml_text)
    profiles = summarize_backend_profiles(config) if config else {}
    return BackendProfilesResponse(
        path=str(path),
        exists=exists,
        yaml_text=yaml_text,
        profiles=profiles,
        errors=errors,
    )


def runtime_limits_response(settings: Settings) -> RuntimeLimitsResponse:
    path, exists, yaml_text = read_runtime_limits_text(settings)
    config, errors = validate_runtime_limits_yaml(yaml_text)
    limits = config or default_runtime_limits()
    return RuntimeLimitsResponse(
        path=str(path),
        exists=exists,
        limits=RuntimeLimitsValues.model_validate(limits.model_dump(mode="json")),
        yaml_text=yaml_text,
        errors=errors,
    )


def human_gate_policy_config_response(settings: Settings) -> HumanGatePolicyConfigResponse:
    path, exists, yaml_text = read_human_gate_policy_config_text(settings)
    config, errors = validate_human_gate_policy_config_yaml(yaml_text)
    resolved_config = config or default_human_gate_policy_config()
    return HumanGatePolicyConfigResponse(
        path=str(path),
        exists=exists,
        config=HumanGatePolicyConfigValues.model_validate(resolved_config.model_dump(mode="json")),
        yaml_text=yaml_text,
        errors=errors,
    )


async def resolve_temporal_client_for_ready(request: Request) -> object:
    dependency = request.app.dependency_overrides.get(get_temporal_client, get_temporal_client)
    result = dependency()
    if isawaitable(result):
        return await result
    return result


def runtime_health_to_check(health: RuntimeComponentHealth) -> dict[str, Any]:
    check: dict[str, Any] = {
        "status": health.status,
        "detail": health.detail,
        "name": health.name,
    }
    if health.last_seen_at is not None:
        check["last_seen_at"] = health.last_seen_at
    if health.age_seconds is not None:
        check["age_seconds"] = round(health.age_seconds, 3)
    if health.reported_status is not None:
        check["reported_status"] = health.reported_status
    if health.metadata is not None:
        check["metadata"] = health.metadata
    return check


def project_agent_observability_response(
    *,
    repository: TaskRepository,
    settings: Settings,
    project_id: str | None = None,
) -> ProjectAgentObservabilityResponse:
    summary = repository.get_project_agent_observability(project_id=project_id)
    worker_health = repository.get_runtime_component_health(
        settings.worker_runtime_component_name,
        stale_after_seconds=settings.worker_heartbeat_stale_after_seconds,
    )
    summary["worker"] = runtime_health_to_check(worker_health)
    return ProjectAgentObservabilityResponse(**summary)


_LOG_FILE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+\.log(?:\.\d+)?$")
_MAX_LOG_TAIL_CHARS = 200_000


def _diagnostics_root(settings: Settings) -> Path:
    return Path(settings.diagnostics_log_dir).resolve()


def _diagnostics_modified_at(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()


def _is_allowed_log_name(log_name: str) -> bool:
    if not log_name or log_name in {".", ".."}:
        return False
    if log_name != PurePath(log_name).name:
        return False
    if "/" in log_name or "\\" in log_name or ".." in log_name:
        return False
    return bool(_LOG_FILE_PATTERN.fullmatch(log_name))


def _diagnostic_log_summary(path: Path) -> DiagnosticLogSummary:
    stat = path.stat()
    return DiagnosticLogSummary(
        name=path.name,
        size_bytes=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
        rotated=bool(re.search(r"\.log\.\d+$", path.name)),
    )


def _safe_diagnostics_log_path(settings: Settings, log_name: str) -> Path:
    if not _is_allowed_log_name(log_name):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Log file not found")
    root = _diagnostics_root(settings)
    raw_target = root / log_name
    if raw_target.is_symlink():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Log file not found")
    try:
        target = raw_target.resolve(strict=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Log file not found") from exc
    if root != target and root not in target.parents:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Log file not found")
    if target.is_symlink() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Log file not found")
    return target


def _tail_text(path: Path, tail_chars: int) -> tuple[str, bool]:
    data = path.read_bytes()
    text = data.decode("utf-8", errors="replace")
    if len(text) <= tail_chars:
        return text, False
    return text[-tail_chars:], True


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/diagnostics/logs", response_model=list[DiagnosticLogSummary])
def list_diagnostics_logs(settings: SettingsDep) -> list[DiagnosticLogSummary]:
    if not settings.diagnostics_enabled:
        return []
    root = _diagnostics_root(settings)
    if not root.exists() or not root.is_dir():
        return []
    summaries = []
    for path in root.iterdir():
        if path.is_symlink() or not path.is_file() or not _is_allowed_log_name(path.name):
            continue
        summaries.append(_diagnostic_log_summary(path))
    return sorted(summaries, key=lambda item: (item.name.count(".log."), item.name))


@router.get("/diagnostics/logs/{log_name}", response_model=DiagnosticLogReadResponse)
def read_diagnostics_log(
    log_name: str,
    settings: SettingsDep,
    tail_chars: Annotated[int | None, Query(ge=1, le=_MAX_LOG_TAIL_CHARS)] = None,
) -> DiagnosticLogReadResponse:
    if not settings.diagnostics_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Log file not found")
    path = _safe_diagnostics_log_path(settings, log_name)
    requested_tail_chars = tail_chars or min(
        max(1, settings.diagnostics_failure_tail_chars),
        _MAX_LOG_TAIL_CHARS,
    )
    content, truncated = _tail_text(path, requested_tail_chars)
    stat = path.stat()
    return DiagnosticLogReadResponse(
        name=path.name,
        size_bytes=stat.st_size,
        modified_at=_diagnostics_modified_at(path),
        content=content,
        tail_chars=requested_tail_chars,
        truncated=truncated,
    )


@router.get("/ready")
async def ready(
    request: Request,
    response: Response,
    settings: SettingsDep,
    repository: RepositoryDep,
) -> dict[str, Any]:
    checks: dict[str, dict[str, Any]] = {}

    try:
        check_connection(settings.sqlite_path)
        checks["sqlite"] = {"status": "ok"}
    except Exception as exc:
        checks["sqlite"] = {"status": "unavailable", "detail": str(exc)}

    try:
        await resolve_temporal_client_for_ready(request)
        checks["temporal"] = {"status": "ok"}
    except HTTPException as exc:
        checks["temporal"] = {"status": "unavailable", "detail": str(exc.detail)}
    except Exception as exc:
        checks["temporal"] = {"status": "unavailable", "detail": str(exc)}

    try:
        worker_health = repository.get_runtime_component_health(
            settings.worker_runtime_component_name,
            stale_after_seconds=settings.worker_heartbeat_stale_after_seconds,
        )
        checks["worker"] = runtime_health_to_check(worker_health)
    except Exception as exc:
        checks["worker"] = {"status": "unavailable", "detail": str(exc)}

    hard_checks_ok = all(
        checks[name]["status"] == "ok"
        for name in ("sqlite", "temporal")
        if name in checks
    )
    if not hard_checks_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ready" if hard_checks_ok else "not_ready",
        "checks": checks,
    }


@router.get("/ui", response_class=HTMLResponse)
def ui() -> str:
    return """
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Task Manager</title>
  <link rel="icon" href="data:,">
  <style>
    :root {
      color-scheme: light;
      --bg: #f8fafc;
      --panel: rgba(255, 255, 255, 0.92);
      --panel-soft: #f1f5f9;
      --text: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --border-strong: #cbd5e1;
      --primary: #2563eb;
      --primary-dark: #1d4ed8;
      --ok: #15803d;
      --warn: #b45309;
      --bad: #b91c1c;
      --soft-ok: #dcfce7;
      --soft-warn: #fef3c7;
      --soft-bad: #fee2e2;
      --soft-primary: #dbeafe;
      --shadow: 0 12px 34px rgb(15 23 42 / 0.07);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background:
        radial-gradient(circle at top left, rgb(37 99 235 / 0.08), transparent 28rem),
        linear-gradient(135deg, #fbfdff 0%, var(--bg) 46%, #eef4ff 100%);
      color: var(--text);
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
        "Segoe UI", sans-serif;
      font-size: 14px;
      line-height: 1.5;
    }
    h1, h2, h3 { margin: 0; letter-spacing: -0.02em; }
    h1 { font-size: 1.25rem; }
    h2 { font-size: 1.35rem; }
    h3 { font-size: 1rem; }
    p { margin-top: 0.35rem; margin-bottom: 0; }
    button {
      border: 1px solid transparent;
      border-radius: 0.55rem;
      background: var(--primary);
      color: white;
      cursor: pointer;
      font-weight: 700;
      padding: 0.48rem 0.78rem;
      transition: background 0.16s ease, border-color 0.16s ease, box-shadow 0.16s ease,
        transform 0.16s ease;
    }
    button:hover:not(:disabled) {
      background: var(--primary-dark);
      box-shadow: 0 8px 18px rgb(37 99 235 / 0.18);
      transform: translateY(-1px);
    }
    button:disabled { cursor: not-allowed; opacity: 0.55; }
    button.secondary {
      background: #f8fafc;
      border-color: var(--border);
      color: #334155;
    }
    button.secondary:hover:not(:disabled) {
      background: #eef2f7;
      box-shadow: none;
    }
    button:focus-visible, input:focus-visible, select:focus-visible, textarea:focus-visible,
    a:focus-visible, [role="button"]:focus-visible {
      outline: 3px solid rgb(147 197 253 / 0.75);
      outline-offset: 2px;
    }
    input, select, textarea {
      width: 100%;
      background: #fff;
      border: 1px solid var(--border);
      border-radius: 0.55rem;
      color: var(--text);
      font: inherit;
      padding: 0.5rem 0.65rem;
      transition: border-color 0.16s ease, box-shadow 0.16s ease;
    }
    input:hover, select:hover, textarea:hover { border-color: var(--border-strong); }
    input[type="checkbox"] { width: auto; accent-color: var(--primary); }
    textarea { min-height: 6rem; resize: vertical; }
    label { color: #334155; display: grid; gap: 0.32rem; font-size: 0.88rem; font-weight: 700; }
    .app-shell {
      display: grid;
      grid-template-columns: 238px minmax(0, 1fr);
      min-height: 100vh;
      transition: grid-template-columns 0.18s ease;
    }
    .app-shell.sidebar-collapsed {
      grid-template-columns: 72px minmax(0, 1fr);
    }
    .sidebar {
      align-content: start;
      background: linear-gradient(180deg, #0f172a 0%, #111827 58%, #172033 100%);
      color: white;
      display: grid;
      gap: 1rem;
      min-height: 100vh;
      padding: 1rem;
      position: sticky;
      top: 0;
    }
    .brand { display: grid; gap: 0.55rem; }
    .brand p { margin: 0; color: #94a3b8; font-size: 0.86rem; line-height: 1.45; }
    .sidebar-toggle {
      background: rgb(255 255 255 / 0.08);
      border: 1px solid rgb(255 255 255 / 0.14);
      justify-self: start;
      padding: 0.42rem 0.58rem;
    }
    .sidebar-toggle:hover:not(:disabled) {
      background: rgb(255 255 255 / 0.14);
      box-shadow: none;
    }
    .sidebar-nav { display: grid; gap: 0.28rem; }
    .nav-link {
      align-items: center;
      border-radius: 0.65rem;
      color: #cbd5e1;
      display: flex;
      font-weight: 750;
      gap: 0.58rem;
      padding: 0.58rem 0.68rem;
      text-decoration: none;
      transition: background 0.16s ease, color 0.16s ease;
    }
    .nav-icon { color: #93c5fd; width: 1.05rem; text-align: center; }
    .nav-section-label {
      color: #64748b;
      font-size: 0.68rem;
      font-weight: 800;
      letter-spacing: 0.08em;
      margin: 0.7rem 0 0.15rem;
      padding: 0 0.68rem;
      text-transform: uppercase;
    }
    .nav-link:hover,
    .nav-link.active {
      background: rgb(37 99 235 / 0.24);
      color: white;
    }
    .app-shell.sidebar-collapsed .brand h1,
    .app-shell.sidebar-collapsed .brand p,
    .app-shell.sidebar-collapsed .nav-label,
    .app-shell.sidebar-collapsed .nav-section-label,
    .app-shell.sidebar-collapsed .toolbar {
      display: none;
    }
    .app-shell.sidebar-collapsed .sidebar {
      justify-items: center;
      padding: 0.9rem 0.55rem;
    }
    .app-shell.sidebar-collapsed .sidebar-toggle,
    .app-shell.sidebar-collapsed .nav-link {
      justify-content: center;
      width: 100%;
    }
    .toolbar {
      align-items: stretch;
      border-top: 1px solid rgb(255 255 255 / 0.1);
      display: grid;
      gap: 0.55rem;
      padding-top: 0.85rem;
    }
    .auto-refresh {
      align-items: center;
      color: #cbd5e1;
      display: inline-flex;
      font-weight: 700;
      gap: 0.42rem;
    }
    .main-content {
      min-width: 0;
      padding: 1.25rem 1.5rem 1.75rem;
    }
    .page { display: grid; gap: 0.85rem; }
    .page[hidden] { display: none; }
    .page-header {
      align-items: flex-start;
      display: flex;
      justify-content: space-between;
      gap: 0.85rem;
      padding: 0.1rem 0.1rem 0.2rem;
    }
    .grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 360px;
      gap: 0.85rem;
    }
    .task-page-layout {
      align-items: start;
      display: grid;
      gap: 0.85rem;
      grid-template-columns: minmax(0, 1fr);
    }
    dialog.modal {
      border: 0;
      border-radius: 0.9rem;
      box-shadow: 0 24px 80px rgb(15 23 42 / 0.24);
      max-width: 540px;
      padding: 0;
      width: min(540px, calc(100vw - 2rem));
    }
    dialog.modal::backdrop {
      background: rgb(15 23 42 / 0.38);
    }
    dialog.modal form {
      padding: 0.9rem;
    }
    .panel {
      background: var(--panel);
      border: 1px solid rgb(226 232 240 / 0.9);
      border-radius: 0.85rem;
      box-shadow: var(--shadow);
      min-width: 0;
      padding: 0.85rem;
    }
    .status-grid, .summary-grid {
      display: grid;
      gap: 0.65rem;
      margin-bottom: 0.85rem;
    }
    .status-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); }
    .summary-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); }
    .status-card, .summary-card { display: grid; gap: 0.22rem; }
    .status-card.degraded {
      background: linear-gradient(135deg, var(--soft-bad), #fff7ed);
      border-color: #fca5a5;
      box-shadow: 0 12px 30px rgb(220 38 38 / 0.16);
    }
    .status-card.degraded > .muted:first-child {
      color: var(--bad);
      font-weight: 900;
    }
    .summary-card strong { font-size: 1.45rem; letter-spacing: -0.04em; }
    .muted { color: var(--muted); }
    .stack { display: grid; gap: 0.8rem; }
    .row { display: flex; align-items: center; justify-content: space-between; gap: 0.65rem; }
    .badge {
      align-items: center;
      border-radius: 999px;
      display: inline-flex;
      font-size: 0.72rem;
      font-weight: 800;
      line-height: 1;
      padding: 0.18rem 0.48rem;
      white-space: nowrap;
    }
    .ok { background: var(--soft-ok); color: var(--ok); }
    .warn { background: var(--soft-warn); color: var(--warn); }
    .bad { background: var(--soft-bad); color: var(--bad); }
    .neutral { background: #e2e8f0; color: #334155; }
    .primary-soft { background: var(--soft-primary); color: #1d4ed8; }
    .message {
      border-radius: 0.7rem;
      margin-bottom: 0.8rem;
      padding: 0.65rem 0.8rem;
    }
    .callout {
      border: 1px solid var(--border);
      border-radius: 0.7rem;
      margin: 0.65rem 0;
      padding: 0.65rem 0.8rem;
    }
    .callout.bad {
      background: var(--soft-bad);
      border-color: #fecaca;
      color: var(--bad);
    }
    .hidden { display: none; }
    .sr-only {
      height: 1px;
      margin: -1px;
      overflow: hidden;
      position: absolute;
      width: 1px;
    }
    .task-filter-row {
      align-items: flex-end;
      display: flex;
      flex-wrap: wrap;
      gap: 0.75rem;
      margin-bottom: 0.75rem;
      max-width: 100%;
      min-width: 0;
    }
    .task-filter-row label {
      display: grid;
      gap: 0.25rem;
      min-width: min(320px, 100%);
    }
    .status-filter {
      display: flex;
      flex: 1 1 100%;
      flex-wrap: nowrap;
      gap: 0.4rem;
      min-width: 0;
      overflow-x: auto;
      padding-bottom: 0.15rem;
      white-space: nowrap;
    }
    .filter-button {
      background: #f1f5f9;
      border-color: var(--border);
      color: #334155;
      padding: 0.4rem 0.65rem;
    }
    .filter-button.active {
      background: var(--primary);
      color: white;
    }
    .task-view-toggle {
      align-items: center;
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
      margin-bottom: 0.75rem;
    }
    .task-board {
      display: grid;
      gap: 0.65rem;
      grid-auto-flow: column;
      grid-auto-columns: minmax(220px, 1fr);
      grid-template-columns: none;
      overflow-x: auto;
      padding-bottom: 0.2rem;
    }
    .task-board--work-items {
      grid-auto-flow: row;
      grid-auto-columns: auto;
      grid-template-columns: minmax(0, 1fr);
      overflow-x: visible;
    }
    .work-item-task-group {
      background: rgb(248 250 252 / 0.82);
      border: 1px solid rgb(203 213 225 / 0.9);
      border-radius: 0.9rem;
      display: grid;
      gap: 0.7rem;
      padding: 0.72rem;
    }
    .work-item-task-group--standalone {
      background: rgb(241 245 249 / 0.7);
      border-style: dashed;
    }
    .work-item-task-group-header {
      align-items: start;
      display: flex;
      flex-wrap: wrap;
      gap: 0.75rem;
      justify-content: space-between;
    }
    .work-item-task-group-title { display: grid; gap: 0.25rem; min-width: min(22rem, 100%); }
    .work-item-task-group-title h3 { margin: 0; }
    .work-item-task-group-meta,
    .work-item-task-group-counts {
      display: flex;
      flex-wrap: wrap;
      gap: 0.35rem;
    }
    .work-item-task-group-body {
      display: grid;
      gap: 0.5rem;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
    }
    .lane {
      background: rgb(248 250 252 / 0.78);
      border: 1px solid rgb(226 232 240 / 0.9);
      border-radius: 0.85rem;
      min-width: 0;
      padding: 0.58rem;
    }
    .lane-header {
      align-items: start;
      margin-bottom: 0.4rem;
    }
    .lane-header h3 { color: #334155; font-size: 0.82rem; text-transform: uppercase; }
    .lane-title { display: grid; gap: 0.12rem; }
    .lane-status-breakdown {
      display: flex;
      flex-wrap: wrap;
      gap: 0.3rem;
      margin: 0 0 0.55rem;
    }
    .task-stack {
      display: grid;
      gap: 0.48rem;
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    .task-card {
      background: white;
      border: 1px solid var(--border);
      border-radius: 0.7rem;
      color: var(--text);
      cursor: pointer;
      min-width: 0;
      overflow: hidden;
      padding: 0.58rem;
      text-align: left;
      width: 100%;
    }
    .task-card:hover, .task-card.selected {
      border-color: var(--primary);
      box-shadow: 0 8px 18px rgb(15 23 42 / 0.06);
    }
    .task-card strong {
      display: block;
      line-height: 1.35;
      margin-bottom: 0.4rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .task-card-head { align-items: center; display: flex; justify-content: space-between; gap: 0.45rem; min-width: 0; }
    .task-card-head-main { align-items: center; display: flex; gap: 0.4rem; min-width: 0; }
    .task-card-head-main strong { margin-bottom: 0; min-width: 0; }
    .task-select-control { align-items: center; display: inline-flex; gap: 0.25rem; }
    .task-select-control input { accent-color: var(--primary); }
    .task-batch-bar {
      align-items: center;
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 0.8rem;
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
      justify-content: space-between;
      margin-bottom: 0.75rem;
      padding: 0.6rem 0.7rem;
    }
    .task-batch-actions { display: flex; flex-wrap: wrap; gap: 0.45rem; }
    .task-card-head strong { margin-bottom: 0; min-width: 0; }
    .task-meta { display: grid; gap: 0.15rem; margin-top: 0.45rem; }
    .task-meta-line { align-items: center; display: flex; justify-content: space-between; gap: 0.45rem; }
    .task-meta-line span:last-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .task-parallel-meta {
      border-top: 1px dashed #cbd5e1;
      display: grid;
      gap: 0.28rem;
      margin-top: 0.45rem;
      padding-top: 0.42rem;
    }
    .task-parallel-badges {
      display: flex;
      flex-wrap: wrap;
      gap: 0.25rem;
      min-width: 0;
    }
    .task-parallel-line {
      display: block;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .work-item-page-view[hidden] { display: none; }
    .work-item-list-view,
    .work-item-detail-view {
      display: grid;
      gap: 0.95rem;
    }
    .work-item-page-actions {
      align-items: end;
      display: flex;
      flex-wrap: wrap;
      gap: 0.55rem;
      justify-content: flex-end;
    }
    .work-item-page-actions label { min-width: 220px; }
    .work-item-list-panel,
    .work-item-detail-panel { align-self: start; }
    .work-item-detail-toolbar {
      align-items: center;
      display: flex;
      flex-wrap: wrap;
      gap: 0.55rem;
      justify-content: space-between;
    }
    .work-item-toolbar {
      align-items: end;
      display: grid;
      gap: 0.65rem;
      grid-template-columns: minmax(220px, 1fr) minmax(160px, 0.35fr) minmax(160px, 0.35fr) auto;
    }
    .work-item-toolbar button { justify-self: start; }
    .work-item-filter-summary {
      align-items: center;
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
      justify-content: space-between;
    }
    .workflow-definition-table--work-items { min-width: 1180px; }
    .work-item-title-cell { min-width: 0; width: 24%; }
    .work-item-title-cell strong { margin-bottom: 0.18rem; }
    .work-item-row { cursor: pointer; }
    .work-item-plan-cell { width: 11%; }
    .work-item-status-cell { width: 11%; }
    .work-item-progress-cell { width: 17%; }
    .work-item-signal-cell { width: 18%; }
    .work-item-time-cell { width: 11%; }
    .work-item-id-cell { width: 8%; }
    .work-item-card-list {
      display: grid;
      gap: 0.6rem;
    }
    .work-item-card {
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 0.78rem;
      cursor: pointer;
      display: grid;
      gap: 0.45rem;
      padding: 0.75rem;
      text-align: left;
      transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
      width: 100%;
    }
    .work-item-card:hover,
    .work-item-card.selected {
      border-color: var(--primary);
      box-shadow: 0 12px 28px rgb(37 99 235 / 0.12);
      transform: translateY(-1px);
    }
    .work-item-card.selected { background: #eff6ff; }
    .work-item-card-title {
      display: grid;
      gap: 0.18rem;
      min-width: 0;
    }
    .work-item-card-title strong,
    .work-item-card-description {
      display: block;
      overflow-wrap: anywhere;
      word-break: break-word;
      white-space: normal;
    }
    .work-item-rich-text {
      overflow-wrap: anywhere;
      word-break: break-word;
      line-height: 1.55;
    }
    .work-item-rich-text > :first-child { margin-top: 0; }
    .work-item-rich-text > :last-child { margin-bottom: 0; }
    .work-item-rich-text p,
    .work-item-rich-text ul,
    .work-item-rich-text ol,
    .work-item-rich-text blockquote {
      margin-top: 0.35rem;
      margin-bottom: 0;
    }
    .work-item-rich-text ul,
    .work-item-rich-text ol {
      padding-left: 1.25rem;
    }
    .work-item-rich-text pre {
      white-space: pre-wrap;
    }
    .work-item-card-meta {
      align-items: center;
      display: flex;
      flex-wrap: wrap;
      gap: 0.35rem;
    }
    .work-item-action-bar {
      align-items: end;
      display: flex;
      flex-wrap: wrap;
      gap: 0.55rem;
    }
    .work-item-action-group {
      background: #fbfdff;
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      display: grid;
      gap: 0.55rem;
      padding: 0.68rem;
    }
    .work-item-action-group h4 { margin: 0; }
    .work-item-module {
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 0.9rem;
      display: grid;
      gap: 0.7rem;
      padding: 0.85rem;
    }
    .work-item-module--soft { background: #fbfdff; }
    .work-item-module-header {
      align-items: start;
      display: flex;
      gap: 0.65rem;
      justify-content: space-between;
    }
    .work-item-module-header h3 { margin: 0; }
    .work-item-module-kicker {
      color: var(--primary);
      display: block;
      font-size: 0.72rem;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }
    .work-item-plan-progress {
      border-left: 3px solid var(--primary);
      margin-top: 0.65rem;
    }
    .work-item-plan-progress-events {
      display: grid;
      gap: 0.4rem;
      margin: 0;
      padding: 0;
    }
    .work-item-plan-progress-event {
      align-items: start;
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 0.55rem;
      display: grid;
      gap: 0.12rem;
      grid-template-columns: minmax(7.5rem, 0.3fr) minmax(0, 1fr);
      list-style: none;
      padding: 0.45rem 0.55rem;
    }
    .work-item-section-grid {
      display: grid;
      gap: 0.7rem;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
    }
    .work-item-detail-shell details { border-top: 1px solid var(--border); padding-top: 0.65rem; }
    .work-item-detail-shell details:first-of-type { border-top: 0; }
    .work-item-raw-json pre { max-height: 22rem; }
    .work-item-subnav {
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
      margin-top: -0.15rem;
    }
    .secondary-link {
      color: var(--primary);
      font-weight: 750;
      text-decoration: none;
    }
    .secondary-link:hover { text-decoration: underline; }
    .work-item-subnav-link {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 999px;
      color: var(--muted);
      font-size: 0.82rem;
      font-weight: 700;
      padding: 0.42rem 0.72rem;
      text-decoration: none;
      transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
    }
    .work-item-subnav-link:hover,
    .work-item-subnav-link.active {
      background: var(--soft-primary);
      border-color: #bfdbfe;
      color: var(--primary);
    }
    .work-item-subview {
      display: grid;
      gap: 0.7rem;
    }
    .work-item-subview[hidden] { display: none; }
    .work-item-package-board {
      display: grid;
      gap: 0.75rem;
      grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
      margin-top: 0.65rem;
    }
    .work-item-wave-column {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 0.85rem;
      display: grid;
      gap: 0.55rem;
      align-content: start;
      padding: 0.68rem;
    }
    .work-item-wave-header {
      align-items: start;
      display: flex;
      gap: 0.5rem;
      justify-content: space-between;
    }
    .work-item-wave-header h4 { margin: 0; }
    .work-item-package-card {
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 0.72rem;
      border-left: 4px solid #94a3b8;
      display: grid;
      gap: 0.45rem;
      padding: 0.62rem;
    }
    .work-item-package-card--gate { border-left-color: #f59e0b; }
    .work-item-package-card--materialized { border-left-color: #22c55e; }
    .work-item-package-card--parallel { border-left-color: #2563eb; }
    .work-item-parallel-lane {
      background: rgb(255 255 255 / 0.76);
      border: 1px dashed #cbd5e1;
      border-radius: 0.75rem;
      display: grid;
      gap: 0.5rem;
      padding: 0.55rem;
    }
    .work-item-parallel-lane-header {
      align-items: start;
      display: flex;
      gap: 0.45rem;
      justify-content: space-between;
    }
    .work-item-parallel-lane-header h5 { margin: 0; }
    .work-item-parallel-lane-grid {
      display: grid;
      gap: 0.5rem;
    }
    .work-item-package-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 0.32rem;
    }
    .work-item-edge-list {
      display: grid;
      gap: 0.5rem;
      margin-top: 0.6rem;
    }
    .work-item-edge-card,
    .work-item-conflict-card {
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 0.68rem;
      padding: 0.62rem;
    }
    .work-item-conflict-card--high,
    .work-item-conflict-card--critical,
    .work-item-conflict-card--error { border-left: 4px solid #ef4444; }
    .work-item-conflict-card--medium,
    .work-item-conflict-card--warning { border-left: 4px solid #f59e0b; }
    .work-item-conflict-card--low,
    .work-item-conflict-card--info { border-left: 4px solid #3b82f6; }
    .detail-grid {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 0.5rem;
      margin: 0.65rem 0;
    }
    .detail-item {
      background: var(--panel-soft);
      border: 1px solid var(--border);
      border-radius: 0.6rem;
      padding: 0.52rem 0.58rem;
      word-break: break-word;
    }
    .detail-item div { margin-top: 0.16rem; }
    .timeline, .artifact-list { display: grid; gap: 0.5rem; margin-top: 0.6rem; }
    .event, .artifact {
      border: 1px solid var(--border);
      border-radius: 0.68rem;
      padding: 0.62rem;
    }
    .event { border-left: 3px solid var(--primary); }
    .stage-card { background: #fbfdff; }
    .stage-card.pending { border-style: dashed; color: var(--muted); }
    .config-grid, .workflow-node-list, .execution-graph, .validation-result {
      display: grid;
      gap: 0.6rem;
      margin-top: 0.75rem;
    }
    .workflow-node-list,
    .execution-graph {
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    }
    .workflow-definition-list {
      background: rgb(255 255 255 / 0.86);
      border: 1px solid var(--border);
      border-radius: 0.85rem;
      box-shadow: inset 0 1px 0 rgb(255 255 255 / 0.75);
      overflow-x: auto;
      overflow-y: hidden;
    }
    .table-pagination {
      align-items: center;
      background: #f8fafc;
      border-top: 1px solid var(--border);
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
      justify-content: flex-end;
      padding: 0.65rem 0.72rem;
    }
    .table-pagination-summary {
      color: var(--muted);
      font-size: 0.82rem;
      margin-right: auto;
    }
    .table-pagination button {
      padding: 0.36rem 0.62rem;
    }
    .workflow-definition-table {
      border-collapse: separate;
      border-spacing: 0;
      min-width: 980px;
      table-layout: fixed;
      width: 100%;
    }
    .workflow-definition-table--workflows { min-width: 1080px; }
    .workflow-definition-table--builtins { min-width: 1120px; }
    .workflow-definition-table th,
    .workflow-definition-table td {
      border-bottom: 1px solid var(--border);
      line-height: 1.38;
      padding: 0.62rem 0.68rem;
      text-align: left;
      vertical-align: top;
    }
    .workflow-definition-table th {
      background: #f8fafc;
      color: var(--muted);
      font-size: 0.7rem;
      letter-spacing: 0.045em;
      position: sticky;
      text-transform: uppercase;
      top: 0;
      z-index: 1;
    }
    .workflow-definition-table tbody tr:last-child td { border-bottom: 0; }
    .workflow-definition-table tbody tr:hover td { background: #f8fafc; }
    .workflow-definition-table tr.selected td {
      background: var(--soft-primary);
    }
    .workflow-definition-table tr.selected:hover td {
      background: #bfdbfe;
    }
    .workflow-definition-table tr[data-builtin-key] {
      cursor: pointer;
    }
    .workflow-table-main { width: 18%; }
    .workflow-table-description { width: 24%; }
    .workflow-table-compact { width: 8%; }
    .workflow-table-pin { width: 8.5%; }
    .workflow-table-tiny { width: 6%; }
    .workflow-table-time { width: 11%; }
    .workflow-definition-table .workflow-table-actions-cell { text-align: right; width: 15%; }
    .workflow-table-list { width: 14%; }
    .workflow-table-title {
      display: block;
      line-height: 1.3;
      margin-bottom: 0.18rem;
    }
    .workflow-table-key,
    .workflow-table-mono,
    .workflow-table-time {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.78rem;
      overflow-wrap: anywhere;
    }
    .workflow-table-key,
    .workflow-table-time { color: var(--muted); }
    .workflow-table-clamp {
      display: -webkit-box;
      max-width: 100%;
      overflow: hidden;
      -webkit-box-orient: vertical;
      -webkit-line-clamp: 2;
    }
    .workflow-table-list,
    .workflow-table-description {
      overflow-wrap: anywhere;
    }
    .workflow-definition-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 0.38rem;
      justify-content: flex-end;
    }
    .workflow-definition-actions button {
      border-radius: 0.48rem;
      padding: 0.38rem 0.58rem;
    }
    .workflow-phase-list,
    .workflow-phase-groups {
      display: grid;
      gap: 0.6rem;
      margin-top: 0.65rem;
    }
    .workflow-phase-card,
    .workflow-phase-node-group {
      background: #fbfdff;
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      padding: 0.62rem;
    }
    .workflow-phase-card.referenced {
      border-color: #bfdbfe;
    }
    .workflow-phase-card.unassigned {
      border-style: dashed;
    }
    .workflow-phase-fields {
      display: grid;
      gap: 0.6rem;
      grid-template-columns: minmax(120px, 1fr) minmax(140px, 1fr) minmax(90px, 0.5fr);
    }
    .workflow-phase-panel-focus {
      box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.18);
    }
    button.danger {
      border-color: #fecaca;
      color: #b91c1c;
    }
    button.danger:hover {
      background: #fef2f2;
    }
    .node-card {
      background: #fbfdff;
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      padding: 0.75rem;
    }
    .node-card.pending { border-style: dashed; color: var(--muted); }
    .yaml-box pre { max-height: 24rem; }
    .workflow-editor textarea {
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      min-height: 28rem;
    }
    .workflow-title-editor {
      display: grid;
      gap: 0.35rem;
      min-width: min(28rem, 100%);
    }
    .workflow-title-editor input {
      font-size: 1.08rem;
      font-weight: 700;
    }
    .node-config-editor {
      border-top: 1px solid var(--border);
      padding-top: 1rem;
    }
    .node-config-form {
      display: grid;
      gap: 0.8rem;
      margin-top: 0.75rem;
    }
    .node-config-field,
    .node-config-nested {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      display: grid;
      gap: 0.45rem;
      padding: 0.75rem;
    }
    .node-config-nested {
      background: #ffffff;
    }
    .node-config-field small,
    .node-config-nested small {
      font-weight: 500;
    }
    .node-config-required {
      color: var(--bad);
    }
    .node-config-error {
      color: var(--bad);
      font-weight: 700;
    }
    .workflow-dag-editor {
      align-items: start;
      display: grid;
      gap: 0.8rem;
      grid-template-columns: minmax(210px, 0.8fr) minmax(420px, 1.6fr) minmax(280px, 1fr);
    }
    .workflow-dag-library,
    .workflow-dag-canvas-panel,
    .workflow-dag-inspector {
      background: #fbfdff;
      border: 1px solid var(--border);
      border-radius: 0.85rem;
      padding: 0.72rem;
    }
    .workflow-node-library {
      display: grid;
      gap: 0.5rem;
      max-height: 38rem;
      overflow: auto;
    }
    .workflow-library-card {
      background: white;
      border: 1px solid var(--border);
      border-radius: 0.68rem;
      cursor: grab;
      display: grid;
      gap: 0.28rem;
      padding: 0.58rem;
      text-align: left;
      width: 100%;
    }
    .workflow-library-card:active { cursor: grabbing; }
    .workflow-dag-canvas {
      background-color: #f8fbff;
      background-image:
        radial-gradient(circle at 1px 1px, rgb(148 163 184 / 0.28) 1px, transparent 0),
        linear-gradient(rgb(203 213 225 / 0.28) 1px, transparent 1px),
        linear-gradient(90deg, rgb(203 213 225 / 0.28) 1px, transparent 1px),
        radial-gradient(circle at top left, rgb(219 234 254 / 0.55), transparent 28rem);
      background-size: 22px 22px, 110px 110px, 110px 110px, 100% 100%;
      border: 1px solid var(--border);
      border-radius: 0.78rem;
      box-shadow: inset 0 1px 0 rgb(255 255 255 / 0.78), inset 0 0 30px rgb(15 23 42 / 0.04);
      min-height: 34rem;
      overflow: auto;
      position: relative;
    }
    .workflow-dag-canvas svg {
      height: 100%;
      left: 0;
      pointer-events: none;
      position: absolute;
      top: 0;
      width: 100%;
      z-index: 1;
    }
    .workflow-dag-nodes {
      min-height: 36rem;
      min-width: 100%;
      position: relative;
      z-index: 2;
    }
    .workflow-dag-node {
      background: white;
      border: 1px solid var(--border);
      border-radius: 0.7rem;
      box-shadow: 0 8px 18px rgb(15 23 42 / 0.07);
      cursor: grab;
      display: grid;
      gap: 0.35rem;
      padding: 0.58rem;
      position: absolute;
      text-align: left;
      width: 184px;
    }
    .workflow-dag-node:active { cursor: grabbing; }
    .workflow-dag-node.selected {
      border-color: var(--primary);
      box-shadow: 0 0 0 3px rgb(37 99 235 / 0.14);
    }
    .workflow-dag-node.connecting { border-color: var(--warn); }
    .workflow-dag-node.entrypoint { border-left: 5px solid var(--ok); }
    .workflow-dag-node-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 0.35rem;
    }
    .workflow-dag-node-actions button,
    .workflow-edge-remove,
    .workflow-dependency-button {
      font-size: 0.72rem;
      padding: 0.28rem 0.44rem;
    }
    .workflow-dag-edge-path {
      fill: none;
      stroke: var(--primary);
      stroke-width: 2;
    }
    .workflow-dag-edge-path.warn {
      stroke: var(--warn);
      stroke-dasharray: 6 4;
    }
    .workflow-edge-remove {
      position: absolute;
      z-index: 3;
    }
    .workflow-dag-warning {
      color: var(--bad);
      font-weight: 700;
    }
    .workflow-json-details textarea { min-height: 18rem; }
    .node-dependency-list,
    .workflow-permission-hints {
      display: flex;
      flex-wrap: wrap;
      gap: 0.35rem;
    }
    .workflow-permission-hint {
      background: #eef2ff;
      border: 1px solid #c7d2fe;
      border-radius: 999px;
      color: #3730a3;
      font-size: 0.82rem;
      padding: 0.25rem 0.55rem;
    }
    .workflow-permission-command {
      color: var(--warn);
      font-weight: 700;
      margin-top: 0.4rem;
    }
    .heartbeat-details,
    .event-summary,
    .verify-output,
    .patch-preview { display: grid; gap: 0.35rem; }
    .heartbeat-details { margin-top: 0.35rem; }
    .verify-output, .patch-preview { margin-top: 0.7rem; }
    .output-block pre { max-height: 18rem; }
    .log-viewer-layout {
      display: grid;
      gap: 1rem;
      grid-template-columns: minmax(220px, 0.35fr) minmax(0, 1fr);
    }
    .log-file-list {
      display: grid;
      gap: 0.45rem;
    }
    .log-file-button {
      background: #fff;
      border: 1px solid var(--border);
      border-radius: 0.65rem;
      color: var(--text);
      cursor: pointer;
      padding: 0.55rem 0.65rem;
      text-align: left;
    }
    .log-file-button.active {
      border-color: var(--primary);
      box-shadow: 0 0 0 2px rgb(37 99 235 / 0.12);
    }
    .log-content {
      max-height: 34rem;
      min-height: 18rem;
    }
    details { margin-top: 0.5rem; }
    pre {
      background: #0f172a;
      border-radius: 0.58rem;
      color: #dbeafe;
      font-size: 0.82rem;
      overflow: auto;
      padding: 0.62rem;
      white-space: pre-wrap;
    }
    @media (max-width: 1100px) {
      .app-shell { grid-template-columns: 216px minmax(0, 1fr); }
      .app-shell.sidebar-collapsed { grid-template-columns: 72px minmax(0, 1fr); }
      .grid,
      .workflow-dag-editor,
      .task-page-layout { grid-template-columns: 1fr; }
      .detail-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .task-board {
        grid-auto-columns: minmax(220px, 1fr);
        grid-template-columns: none;
      }
      .workflow-dag-canvas { min-height: 30rem; }
    }
    @media (max-width: 900px) {
      .app-shell { display: block; }
      .work-item-page-actions { justify-content: stretch; }
      .work-item-page-actions label,
      .work-item-page-actions button { width: 100%; }
      .work-item-toolbar { grid-template-columns: 1fr; }
      .work-item-toolbar button { width: 100%; }
      .work-item-module-header { display: grid; }
      .sidebar {
        min-height: auto;
        position: static;
      }
      .sidebar-nav {
        grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
      }
      .main-content { padding: 0.9rem; }
      .page-header { display: grid; }
      .status-grid, .summary-grid, .detail-grid { grid-template-columns: 1fr; }
      .workflow-definition-list { border-radius: 0.7rem; }
      .workflow-definition-table th,
      .workflow-definition-table td { padding: 0.52rem 0.56rem; }
    }
  </style>
</head>
<body>
  <div class="app-shell">
    <aside class="sidebar" aria-label="主导航">
      <div class="brand">
        <button id="sidebar-toggle" class="sidebar-toggle" type="button"
          aria-label="收起左侧菜单" aria-expanded="true">☰</button>
        <h1>Task Manager</h1>
        <p>可视化任务管理：按功能分区观察 readiness、workflow、任务和产物。</p>
      </div>
      <nav class="sidebar-nav">
        <a class="nav-link" data-route="overview" href="#/overview">
          <span class="nav-icon">⌂</span><span class="nav-label">概览</span>
        </a>

        <div class="nav-section-label">工作台</div>
        <a class="nav-link" data-route="work-items" href="#/work-items">
          <span class="nav-icon">▧</span><span class="nav-label">WorkItems</span>
        </a>
        <a class="nav-link" data-route="tasks" href="#/tasks">
          <span class="nav-icon">☷</span><span class="nav-label">任务</span>
        </a>
        <a class="nav-link" data-route="human-participation" href="#/human-participation">
          <span class="nav-icon">人</span><span class="nav-label">人工待办</span>
        </a>

        <div class="nav-section-label">自动化</div>
        <a class="nav-link" data-route="project-agent" href="#/project-agent">
          <span class="nav-icon">◉</span><span class="nav-label">Project Agent</span>
        </a>
        <a class="nav-link" data-route="workflows" href="#/workflows">
          <span class="nav-icon">◇</span><span class="nav-label">流程定义</span>
        </a>
        <a class="nav-link" data-route="builtins" href="#/builtins">
          <span class="nav-icon">✦</span><span class="nav-label">内置节点</span>
        </a>
        <a class="nav-link" data-route="task-templates" href="#/task-templates">
          <span class="nav-icon">▤</span><span class="nav-label">任务模板</span>
        </a>

        <div class="nav-section-label">配置</div>
        <a class="nav-link" data-route="projects" href="#/projects">
          <span class="nav-icon">▣</span><span class="nav-label">项目</span>
        </a>
        <a class="nav-link" data-route="backends" href="#/backends">
          <span class="nav-icon">⚙</span><span class="nav-label">Agent Backend</span>
        </a>
        <a class="nav-link" data-route="backend-profiles" href="#/backend-profiles">
          <span class="nav-icon">⌘</span><span class="nav-label">后端配置</span>
        </a>
        <a class="nav-link" data-route="human-gate-policy" href="#/human-gate-policy">
          <span class="nav-icon">✓</span><span class="nav-label">Human Gate 策略</span>
        </a>

        <div class="nav-section-label">诊断</div>
        <a class="nav-link" data-route="logs" href="#/logs">
          <span class="nav-icon">☰</span><span class="nav-label">日志</span>
        </a>
      </nav>
      <div class="toolbar">
        <label class="auto-refresh">
          <input id="auto-refresh" type="checkbox">
          自动刷新 5s
        </label>
        <button id="refresh-button" type="button">刷新当前页</button>
      </div>
    </aside>
    <main class="main-content">
      <div id="message-area" class="message hidden" aria-live="polite"></div>

      <section id="page-overview" class="page" data-page="overview">
        <div class="page-header">
          <div>
            <h2>概览</h2>
            <p class="muted">查看系统 readiness、worker heartbeat 和当前项目任务摘要。</p>
          </div>
        </div>
        <section id="readiness-panel" class="status-grid"></section>
        <section id="summary-panel" class="summary-grid"></section>
      </section>

      <section id="page-logs" class="page" data-page="logs" hidden>
        <div class="page-header">
          <div>
            <h2>日志</h2>
            <p class="muted">查看本机 diagnostics 日志尾部内容；只读且限制返回大小。</p>
          </div>
          <div class="row">
            <label>Tail chars
              <input id="logs-tail-chars" type="number" min="1" max="200000" step="1000" value="4000">
            </label>
            <button id="logs-refresh-button" type="button">刷新日志</button>
          </div>
        </div>
        <section class="log-viewer-layout">
          <div class="panel stack">
            <div class="row">
              <div>
                <h3>日志文件</h3>
                <p class="muted">仅显示 .log 和轮转 .log.N 文件。</p>
              </div>
              <span id="logs-count" class="badge primary-soft">0 files</span>
            </div>
            <div id="logs-list" class="log-file-list"></div>
          </div>
          <div class="panel stack">
            <div class="row">
              <div>
                <h3 id="logs-selected-title">未选择日志</h3>
                <p id="logs-selected-meta" class="muted">选择左侧日志文件查看尾部内容。</p>
              </div>
              <span id="logs-truncated" class="badge">-</span>
            </div>
            <pre id="logs-content" class="log-content">暂无日志内容。</pre>
          </div>
        </section>
      </section>

      <section id="page-projects" class="page" data-page="projects" hidden>
        <div class="page-header">
          <div>
            <h2>项目</h2>
            <p class="muted">选择任务所属项目；worker 会使用项目 repo path 作为执行目录。</p>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>项目配置</h3>
              <p class="muted">管理当前项目和执行目录。</p>
            </div>
            <label>当前项目
              <select id="project-select"></select>
            </label>
          </div>
          <div id="project-config" class="config-grid"></div>
          <div id="project-resource-locks" class="stack"></div>
          <form id="project-form" class="stack">
            <label>项目名称
              <input id="project-name" maxlength="200" required
                placeholder="例如：prj_task_manager">
            </label>
            <label>Repo Path
              <input id="project-repo-path" required placeholder="例如：D:/work/prj_task_manager">
            </label>
            <label>描述
              <input id="project-description" placeholder="项目说明（可选）">
            </label>
            <label>默认分支
              <input id="project-default-branch" maxlength="100" value="main" required>
            </label>
            <button type="submit">创建项目</button>
          </form>
        </section>
      </section>

      <section id="page-project-agent" class="page" data-page="project-agent" hidden>
        <div class="page-header">
          <div>
            <h2>Project Agent</h2>
            <p class="muted">长期运行的项目监督者；默认 assisted mode，只创建 backlog proposal，不自动执行高风险任务。</p>
          </div>
          <div class="workflow-definition-actions">
            <button id="project-agent-create-button" type="button">创建/获取 Agent</button>
            <button id="project-agent-start-button" type="button" class="secondary">确保 Supervisor 运行</button>
            <button id="project-agent-wake-button" type="button" class="secondary">Wake Now</button>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Assisted ProjectAgentWorkflow</h3>
              <p class="muted">proposal-first；只有明确允许的低风险 backlog 才会调度有限 TaskWorkflow。</p>
            </div>
            <span id="project-agent-status" class="badge primary-soft">未加载</span>
          </div>
          <div id="project-agent-config" class="config-grid"></div>
          <form id="project-agent-wakeup-form" class="row">
            <label>Supervisor wake interval
              <input id="project-agent-wakeup-seconds" type="number" min="60" max="86400" step="60" placeholder="900">
            </label>
            <button type="submit" class="secondary">保存间隔</button>
          </form>
          <div class="row">
            <button id="project-agent-enable-button" type="button" class="secondary">Enable</button>
            <button id="project-agent-disable-button" type="button" class="secondary">Disable</button>
          </div>
        </section>
        <section class="panel stack">
          <div class="row">
            <h3>最近运行</h3>
            <span class="badge primary-soft">project_agent_runs</span>
          </div>
          <div id="project-agent-runs" class="artifact-list"></div>
        </section>
        <section class="panel stack">
          <div class="row">
            <h3>项目状态 / Memory</h3>
            <span class="badge primary-soft">project_state</span>
          </div>
          <div id="project-agent-state" class="artifact-list"></div>
        </section>
        <section class="panel stack">
          <div class="row">
            <h3>Backlog Proposals</h3>
            <span class="badge primary-soft">assisted mode proposals</span>
          </div>
          <div id="project-agent-backlog" class="artifact-list"></div>
        </section>
      </section>

      <section id="page-workflows" class="page" data-page="workflows" hidden>
        <div class="page-header">
          <div>
            <h2>Workflow 列表</h2>
            <p class="muted">浏览 Workflow definitions；从列表进入查看、编辑或复制。</p>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Workflow Definitions</h3>
              <p class="muted">列表页只负责选择入口和复制，不再混合详情与编辑器。</p>
            </div>
            <span id="workflow-count" class="badge primary-soft">0 workflows</span>
          </div>
          <div class="row workflow-filter-bar">
            <label>Search
              <input id="workflow-search" placeholder="搜索名称、ID、描述或分类">
            </label>
            <label>Category
              <select id="workflow-category-filter">
                <option value="">全部分类</option>
              </select>
            </label>
            <label>Pinned
              <select id="workflow-pinned-filter">
                <option value="all">全部</option>
                <option value="pinned">仅置顶</option>
                <option value="unpinned">未置顶</option>
              </select>
            </label>
          </div>
          <div id="workflow-list" class="workflow-definition-list">
            <p class="muted">正在加载 workflow definitions...</p>
          </div>
        </section>
      </section>

      <dialog id="workflow-group-dialog" class="modal">
        <form id="workflow-group-form" class="stack">
          <div class="row">
            <div>
              <h3>管理工作流分组</h3>
              <p id="workflow-group-title" class="muted">选择 Workflow 后设置分组。</p>
            </div>
            <button id="close-workflow-group-dialog" class="secondary" type="button">关闭</button>
          </div>
          <label>分组名称
            <input id="workflow-group-category" list="workflow-group-category-options"
              maxlength="100" placeholder="例如：engineering、release、automation">
          </label>
          <datalist id="workflow-group-category-options"></datalist>
          <p class="muted">分组用于 Workflow 列表筛选和整理；留空会保存为 default。</p>
          <div id="workflow-group-result" class="muted"></div>
          <div class="row">
            <button id="cancel-workflow-group-dialog" class="secondary" type="button">取消</button>
            <button id="save-workflow-group-button" type="submit">保存分组</button>
          </div>
        </form>
      </dialog>

      <section id="page-workflow-view" class="page" data-page="workflow-view" hidden>
        <div class="page-header">
          <div>
            <h2>Workflow 查看</h2>
            <p class="muted">只读查看选中 workflow 的版本、节点和 YAML。</p>
          </div>
          <div class="workflow-definition-actions">
            <a class="nav-link" data-route="workflows" href="#/workflows">返回列表</a>
            <button id="workflow-view-edit-button" type="button" class="secondary">编辑</button>
          </div>
        </div>
        <section id="workflow-detail" class="panel stack">
          <p class="muted">请先从 Workflow 列表选择一项查看。</p>
        </section>
      </section>

      <section id="page-workflow-edit" class="page" data-page="workflow-edit" hidden>
        <div class="page-header">
          <div>
            <h2>Workflow 编辑</h2>
            <p class="muted">编辑草稿、可视化 DAG、校验并发布。</p>
          </div>
          <div class="workflow-definition-actions">
            <a class="nav-link" data-route="workflows" href="#/workflows">返回列表</a>
            <button id="workflow-edit-view-button" type="button" class="secondary">查看</button>
          </div>
        </div>
        <section id="workflow-panel" class="panel stack">
          <div class="row">
            <div id="workflow-edit-summary">
              <h3>Workflow Draft</h3>
              <p class="muted">选择 workflow 后加载当前草稿或 active/version JSON。</p>
            </div>
            <label>当前 Workflow
              <select id="workflow-select"></select>
            </label>
          </div>
          <form id="workflow-draft-form" class="stack workflow-editor">
            <section id="workflow-phases-panel" class="node-config-editor stack" aria-label="Workflow 阶段配置">
              <div class="row">
                <div>
                  <h3>Workflow 阶段配置</h3>
                  <p class="muted">
                    编辑 spec.phases，并在节点配置面板中把节点分配到阶段。阶段用于配置与展示，不改变 needs 执行顺序。
                  </p>
                </div>
                <span id="workflow-phases-status" class="badge primary-soft">phases</span>
              </div>
              <div id="workflow-phases-errors" class="node-config-error"></div>
              <div id="workflow-phases-list" class="workflow-phase-list"></div>
              <button id="workflow-add-phase-button" type="button" class="secondary">添加阶段</button>
            </section>
            <section class="workflow-dag-editor" aria-label="Workflow DAG 编辑器">
              <aside class="workflow-dag-library stack" aria-label="Builtin 节点库">
                <div>
                  <h3>Builtin 节点库</h3>
                  <p class="muted">拖拽节点到画布，或点击 Add 创建 workflow 节点。</p>
                </div>
                <label>过滤 builtin
                  <input id="workflow-node-library-filter" placeholder="按 key、title、stage 过滤">
                </label>
                <div id="workflow-node-library" class="workflow-node-library"></div>
              </aside>
              <section class="workflow-dag-canvas-panel stack" aria-label="DAG 画布">
                <div class="row">
                  <div>
                    <h3>Visual DAG</h3>
                    <p class="muted">
                      连线会保存为目标节点的 needs 数组；Validate/Publish 仍由后端校验。
                    </p>
                  </div>
                  <span id="workflow-dag-status" class="badge primary-soft">DAG</span>
                </div>
                <div id="workflow-dag-message" class="muted"></div>
                <div id="workflow-dag-canvas" class="workflow-dag-canvas">
                  <svg id="workflow-dag-edges" aria-hidden="true"></svg>
                  <div id="workflow-dag-nodes" class="workflow-dag-nodes"></div>
                </div>
              </section>
              <aside class="workflow-dag-inspector node-config-editor stack"
                aria-label="节点配置表单">
                <div class="row">
                  <div>
                    <h3>节点配置面板</h3>
                    <p class="muted">
                      选择节点、替换 builtin，并根据 config_schema 编辑 node.with。
                    </p>
                  </div>
                  <span id="workflow-node-form-status" class="badge primary-soft">schema form</span>
                </div>
                <div id="workflow-node-dag-inspector" class="config-grid"></div>
                <div class="detail-grid">
                  <label>Workflow 节点
                    <select id="workflow-node-select"></select>
                  </label>
                  <label>Builtin
                    <select id="workflow-node-builtin-select"></select>
                  </label>
                </div>
                <div id="workflow-node-config-form" class="node-config-form"></div>
              </aside>
            </section>
            <section id="workflow-permissions-editor" class="node-config-editor stack"
              aria-label="Workflow 权限设置">
              <div class="row">
                <div>
                  <h3>Workflow 权限设置</h3>
                  <p class="muted">
                    编辑 spec.permissions，用于 Validate/Publish 和运行时权限检查。
                  </p>
                </div>
                <span id="workflow-permissions-status" class="badge primary-soft">permissions</span>
              </div>
              <div id="workflow-permissions-form" class="node-config-form"></div>
              <div id="workflow-permissions-errors" class="node-config-error"></div>
            </section>
            <details class="workflow-json-details" open>
              <summary>Workflow Draft YAML/JSON</summary>
              <label>Workflow Draft YAML/JSON
                <textarea id="workflow-draft-text"
                  placeholder="选择 workflow 后会加载当前草稿或 active 版本 YAML"></textarea>
              </label>
            </details>
            <div class="row">
              <button id="save-draft-button" type="submit">保存 Draft</button>
              <button id="validate-draft-button" type="button" class="secondary">Validate</button>
              <button id="publish-draft-button" type="button" class="secondary">Publish</button>
            </div>
            <div id="workflow-draft-result" class="validation-result"></div>
          </form>
        </section>
      </section>

      <section id="page-builtins" class="page" data-page="builtins" hidden>
        <div class="page-header">
          <div>
            <h2>Builtins</h2>
            <p class="muted">查看平台内置节点、能力权限、产物类型和配置 schema。</p>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Builtin Nodes</h3>
              <p class="muted">此页面只读取节点目录元数据，不执行任务或访问项目仓库。</p>
            </div>
            <span id="builtins-count" class="badge primary-soft">0 nodes</span>
          </div>
          <div id="builtins-list" class="workflow-definition-list"></div>
        </section>
      </section>

      <section id="page-builtin-detail" class="page" data-page="builtin-detail" hidden>
        <div class="page-header">
          <div>
            <h2>Builtin 详情</h2>
            <p class="muted">查看选中 builtin 节点的完整元数据、能力权限和配置 schema。</p>
          </div>
          <a class="nav-link" data-route="builtins" href="#/builtins">返回 Builtins 列表</a>
        </div>
        <section id="builtin-detail" class="panel stack">
          <p class="muted">请先从 Builtins 列表选择一项查看。</p>
        </section>
      </section>

      <section id="page-backends" class="page" data-page="backends" hidden>
        <div class="page-header">
          <div>
            <h2>BACKEND</h2>
            <p class="muted">
              查看可用 Agent Backend、权限能力、配置 schema 和 Workflow YAML 示例。
            </p>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Agent Backends</h3>
              <p class="muted">
                此页面是只读 backend 目录；实际 backend 仍由 workflow 节点配置选择。
              </p>
            </div>
            <span id="backends-count" class="badge primary-soft">0 backends</span>
          </div>
          <div id="backends-list" class="workflow-node-list"></div>
        </section>
      </section>

      <section id="page-backend-profiles" class="page" data-page="backend-profiles" hidden>
        <div class="page-header">
          <div>
            <h2>Backend 配置</h2>
            <p class="muted">编辑本机 Agent CLI profiles，让 workflow 只引用 profile 名称而不是完整路径。</p>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Runtime Limits</h3>
              <p class="muted">
                配置 Claude / Agent backend 默认执行时长、Temporal task graph activity 超时，以及 Task execution 并发限制。
              </p>
            </div>
            <span id="runtime-limits-status" class="badge primary-soft">未加载</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">配置文件路径</small>
              <div id="runtime-limits-path">-</div>
            </div>
            <div class="detail-item">
              <small class="muted">覆盖优先级</small>
              <code>node &gt; workflow defaults &gt; profile &gt; global</code>
            </div>
          </div>
          <div class="form-grid two-columns">
            <label>默认 Claude 执行超时（秒）
              <input id="runtime-limit-agent-backend-timeout" type="number" min="1" max="3600" step="1">
            </label>
            <label>任务图执行超时（秒）
              <input id="runtime-limit-task-graph-timeout" type="number" min="1" max="3600" step="1">
            </label>
            <label>每项目运行中 Task 数
              <input id="runtime-limit-max-running-tasks-per-project" type="number" min="1" max="100" step="1">
            </label>
            <label>每 WorkItem 运行中 Task 数
              <input id="runtime-limit-max-running-tasks-per-work-item" type="number" min="1" max="100" step="1">
            </label>
            <label>每项目代码 Task 执行并发数
              <input id="runtime-limit-max-code-tasks-per-project" type="number" min="1" max="20" step="1">
            </label>
            <label>每项目文档/测试 Task 执行并发数
              <input id="runtime-limit-max-doc-test-tasks-per-project" type="number" min="1" max="50" step="1">
            </label>
          </div>
          <div class="section-divider"></div>
          <div class="stack">
            <div>
              <h4>任务自动执行</h4>
              <p class="muted">
                由后台 reconciler / worker 自动启动符合条件的已物化 WorkItem 任务；普通 CREATED 任务不会被全局自动启动。
              </p>
            </div>
            <div class="form-grid two-columns">
              <label class="checkbox-label">
                <input id="runtime-limit-auto-execution-enabled" type="checkbox">
                <span>启用后台任务自动执行</span>
              </label>
              <label>自动执行 scope
                <select id="runtime-limit-auto-execution-scope">
                  <option value="materialized_work_items">materialized_work_items</option>
                </select>
              </label>
            </div>
          </div>
          <p class="muted">
            节点级 <code>backend.timeout_seconds</code> 会覆盖全局 Claude 执行超时；显式 Local CLI profile
            timeout 会覆盖全局默认。任务图超时是每次 Temporal activity attempt 的限制，重试可能让总耗时更长；
            通常应大于最长 Claude 执行超时加 graph overhead。Task execution 并发限制只控制已物化 Task 的启动/运行容量，
            不限制 WorkItem 创建、规划或物化；请求里的 maxParallel 仅临时收紧本次 ready Task 启动批次。
          </p>
          <div class="row">
            <button id="save-runtime-limits-button" type="button">保存 Runtime Limits</button>
            <button id="reload-runtime-limits-button" type="button" class="secondary">Reload</button>
          </div>
          <div id="runtime-limits-result" class="validation-result"></div>
        </section>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Local CLI Backend Profiles</h3>
              <p class="muted">
                此配置文件属于本机信任边界；修改 profile 会影响所有通过该 profile 授权的 workflow 实际执行命令。
              </p>
            </div>
            <span id="backend-profiles-status" class="badge primary-soft">未加载</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">配置文件路径</small>
              <div id="backend-profiles-path">-</div>
            </div>
            <div class="detail-item">
              <small class="muted">Workflow 示例</small>
              <code>backend: { type: local_cli, profile: claude_code }</code>
            </div>
          </div>
          <label class="workflow-editor">Profiles YAML
            <textarea id="backend-profiles-text" placeholder="正在加载 backend profiles..."></textarea>
          </label>
          <div class="row">
            <button id="save-backend-profiles-button" type="button">保存配置</button>
            <button id="validate-backend-profiles-button" type="button" class="secondary">Validate</button>
            <button id="reload-backend-profiles-button" type="button" class="secondary">Reload</button>
          </div>
          <div id="backend-profiles-result" class="validation-result"></div>
        </section>
      </section>

      <section id="page-human-gate-policy" class="page" data-page="human-gate-policy" hidden>
        <div class="page-header">
          <div>
            <h2>WorkItem Human Gate 策略</h2>
            <p class="muted">WorkItem Human Gate Policy：统一控制 WorkItem planning 与运行时 Task workflow Human Gate。</p>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Unified Human Gate Policy</h3>
              <p class="muted">
                配置 WorkItem planning 与 Task workflow Human Gates 的全局模式。配置会写入当前项目的 human_gate_policy.yaml。
              </p>
            </div>
            <span id="human-gate-policy-status" class="badge primary-soft">未加载</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">配置文件路径</small>
              <div id="human-gate-policy-path">-</div>
            </div>
            <div class="detail-item">
              <small class="muted">作用范围</small>
              <code>WorkItem planning + Task workflow gates</code>
              <p class="muted">WorkItem planning gates only 可通过策略模式控制。</p>
            </div>
          </div>
          <label>Planning Human Gate 模式
            <select id="planning-human-gate-mode">
              <option value="policy_based">policy_based — 按风险策略判断</option>
              <option value="always_skip">always_skip — 全局跳过 planning Human Gates</option>
              <option value="always_require">always_require — 所有 Plan 都需要 planning Human Gates</option>
            </select>
          </label>
          <label>Task Workflow Human Gate 默认模式
            <select id="task-workflow-human-gate-mode">
              <option value="policy_based">policy_based — 按 gate type / 风险策略判断</option>
              <option value="always_skip">always_skip — 自动通过 Task workflow Human Gates</option>
              <option value="always_require">always_require — 所有 Task workflow Human Gates 都需要人工审批</option>
            </select>
          </label>
          <label>自动决策人
            <input id="task-workflow-auto-decided-by" type="text" placeholder="human_gate_policy" />
          </label>
          <label>自动决策原因
            <input id="task-workflow-auto-decision-reason" type="text" placeholder="Skipped by Human Gate policy." />
          </label>
          <label>Gate type overrides（JSON）
            <textarea id="task-workflow-gate-types" rows="5" placeholder='{"diff_review":"always_require"}'></textarea>
          </label>
          <div class="row">
            <button id="save-human-gate-policy-button" type="button">保存 Human Gate 策略</button>
            <button id="reload-human-gate-policy-button" type="button" class="secondary">Reload</button>
          </div>
          <div id="human-gate-policy-result" class="validation-result"></div>
        </section>
      </section>

      <section id="page-tasks" class="page" data-page="tasks" hidden>
        <div class="page-header">
          <div>
            <h2>任务</h2>
            <p class="muted">按状态分组展示任务；点击卡片进入独立详情页。</p>
          </div>
          <div class="stack">
            <label>当前项目
              <select id="task-project-select"></select>
            </label>
            <span id="last-refresh" class="muted">尚未刷新</span>
            <span id="task-project-scope" class="badge primary-soft">未选择项目</span>
          </div>
        </div>
        <div class="task-page-layout">
          <section class="panel">
            <div class="row">
              <div>
                <h3>任务看板</h3>
                <p class="muted">按项目和状态筛选任务。</p>
              </div>
              <div class="row">
                <a class="nav-link" data-route="task-templates" href="#/task-templates">管理模板</a>
                <button id="open-task-template-quick-dialog" type="button" class="secondary">按模板快速创建</button>
                <button id="open-task-create-dialog" type="button">创建任务</button>
              </div>
            </div>
            <div id="task-view-toggle" class="task-view-toggle"></div>
            <div class="task-filter-row">
              <div id="status-filter" class="status-filter"></div>
              <label>WorkItem
                <select id="task-work-item-filter"></select>
              </label>
            </div>
            <div id="task-batch-bar" class="task-batch-bar">
              <span id="task-batch-selection-label" class="muted">已选择 0 个 CREATED 任务</span>
              <div class="task-batch-actions">
                <button id="select-visible-created-tasks" type="button" class="secondary">选择当前可见 CREATED</button>
                <button id="select-current-work-item-dag-tasks" type="button" class="secondary" disabled>选择当前 WorkItem DAG CREATED</button>
                <button id="batch-start-selected-tasks" type="button" disabled>启动所选</button>
                <button id="batch-start-selected-tasks-as-dag" type="button" class="secondary" disabled>按 DAG 启动所选</button>
                <button id="batch-delete-selected-tasks" type="button" class="secondary danger" disabled>删除所选</button>
                <button id="clear-selected-tasks" type="button" class="secondary" disabled>清空选择</button>
              </div>
            </div>
            <div id="task-board" class="task-board"></div>
          </section>
        </div>
      </section>

      <section id="page-work-items" class="page" data-page="work-items" hidden>
        <div class="page-header">
          <div>
            <h2>WorkItems</h2>
            <p class="muted">默认查看需求级工作单元列表，点进 WorkItem 后处理详情。</p>
          </div>
          <div class="work-item-page-actions">
            <label>当前项目
              <select id="work-item-project-select"></select>
            </label>
            <span id="work-item-project-scope" class="badge primary-soft">未选择项目</span>
            <button id="refresh-work-items-button" type="button" class="secondary">刷新</button>
            <button id="open-work-item-create-dialog" type="button">创建 WorkItem</button>
          </div>
        </div>
        <div id="work-item-list-view" class="work-item-page-view work-item-list-view">
          <section class="panel stack">
            <div>
              <span class="work-item-module-kicker">Project health</span>
              <h3>工作总览</h3>
              <p class="muted">查看当前项目的 WorkItem 完成、执行和阻塞分布。</p>
            </div>
            <div id="work-item-summary" class="summary-grid"></div>
          </section>
          <section class="panel stack work-item-list-panel">
            <div>
              <span class="work-item-module-kicker">WorkItem list</span>
              <h3>WorkItems 列表</h3>
              <p class="muted">用搜索、状态和 Plan 筛选定位需求级工作单元；点击行进入详情页。</p>
            </div>
            <div class="work-item-toolbar">
              <label>搜索
                <input id="work-item-search" placeholder="搜索标题、描述、ID 或状态">
              </label>
              <label>WorkItem 状态
                <select id="work-item-status-filter"></select>
              </label>
              <label>Plan
                <select id="work-item-plan-filter">
                  <option value="ALL">全部</option>
                  <option value="WITH_PLAN">已生成 Plan</option>
                  <option value="NO_PLAN">未生成 Plan</option>
                </select>
              </label>
              <button id="clear-work-item-filters" class="secondary" type="button">清空筛选</button>
            </div>
            <div id="work-item-filter-summary" class="work-item-filter-summary"></div>
            <div id="work-item-list" class="workflow-definition-list"></div>
          </section>
        </div>
        <div id="work-item-detail-view" class="work-item-page-view work-item-detail-view" hidden>
          <div class="work-item-detail-toolbar">
            <a class="secondary-link" href="#/work-items">← 返回 WorkItems 列表</a>
            <span class="muted">详情页会按子视图加载 Overview、Pipeline、Plan、执行包、物化任务和诊断信息。</span>
          </div>
          <div class="panel stack work-item-detail-shell work-item-detail-panel">
            <div id="work-item-detail-header" class="work-item-module">
              <div class="work-item-module-header">
                <div>
                  <span class="work-item-module-kicker">Workspace</span>
                  <h3>选中项工作区</h3>
                  <p class="muted">请选择 WorkItem 后进入 Overview、Pipeline、Plan、执行包、物化任务或诊断视图。</p>
                </div>
              </div>
            </div>
            <nav id="work-item-subnav" class="work-item-subnav" aria-label="WorkItem subviews"></nav>
            <div id="work-item-view-overview" class="work-item-subview">
              <div id="work-item-overview" class="work-item-module">
                <div class="work-item-module-header">
                  <div>
                    <span class="work-item-module-kicker">Overview</span>
                    <h3>Overview / 当前状态</h3>
                    <p class="muted">请从左侧选择 WorkItem。</p>
                  </div>
                </div>
              </div>
            </div>
            <div id="work-item-view-pipeline" class="work-item-subview" hidden>
              <div id="work-item-actions"></div>
              <div id="work-item-plan-approvals"></div>
            </div>
            <div id="work-item-view-plan" class="work-item-subview" hidden>
              <div id="work-item-plan-detail"></div>
            </div>
            <div id="work-item-view-packages" class="work-item-subview" hidden>
              <div id="work-item-packages"></div>
            </div>
            <div id="work-item-view-tasks" class="work-item-subview" hidden>
              <div id="work-item-materialization-preview"></div>
              <div id="work-item-materialized-tasks"></div>
            </div>
            <div id="work-item-view-integration" class="work-item-subview" hidden>
              <div id="work-item-integration"></div>
            </div>
            <div id="work-item-view-diagnostics" class="work-item-subview" hidden>
              <section class="work-item-module work-item-module--soft">
                <div class="work-item-module-header">
                  <div>
                    <span class="work-item-module-kicker">Diagnostics</span>
                    <h3>诊断信息</h3>
                    <p class="muted">按需展开查看 Plan 结构、执行映射和交付报告原始信息。</p>
                  </div>
                </div>
                <details open>
                  <summary>Plan Structure</summary>
                  <div id="work-item-plan-structure" class="artifact-list"></div>
                </details>
                <details>
                  <summary>Execution Map</summary>
                  <div id="work-item-execution-map" class="artifact-list"></div>
                </details>
                <details>
                  <summary>Delivery Report</summary>
                  <div id="work-item-delivery-report"></div>
                </details>
              </section>
            </div>
          </div>
        </div>
      </section>

      <dialog id="work-item-create-dialog" class="modal">
        <form id="work-item-create-form" class="stack">
          <div class="row">
            <div>
              <h3>创建 WorkItem</h3>
              <p class="muted">为当前项目登记新的需求级工作单元。</p>
            </div>
            <button id="close-work-item-create-dialog" class="secondary" type="button">关闭</button>
          </div>
          <label>需求标题
            <input id="work-item-title" maxlength="200" required placeholder="例如：实现需求拆分计划入口">
          </label>
          <label>需求描述
            <textarea id="work-item-description" placeholder="补充背景、验收标准或约束（可选）"></textarea>
          </label>
          <div class="row">
            <button id="cancel-work-item-create-dialog" class="secondary" type="button">取消</button>
            <button type="submit">创建 WorkItem</button>
          </div>
        </form>
      </dialog>

      <section id="page-task-templates" class="page" data-page="task-templates" hidden>
        <div class="page-header">
          <div>
            <h2>任务模板</h2>
            <p class="muted">配置任务所属项目和 Workflow，供用户或外部系统只传任务说明创建任务。</p>
          </div>
          <div class="stack">
            <label>当前项目
              <select id="task-template-project-select"></select>
            </label>
            <span id="task-template-project-scope" class="badge primary-soft">未选择项目</span>
          </div>
        </div>
        <section class="grid">
          <div class="panel stack">
            <div class="row">
              <div>
                <h3>模板列表</h3>
                <p class="muted">禁用模板不会被快速创建使用。</p>
              </div>
              <button id="refresh-task-templates-button" type="button" class="secondary">刷新模板</button>
            </div>
            <div id="task-template-list" class="artifact-list"></div>
          </div>
          <form id="task-template-form" class="panel stack">
            <div class="row">
              <div>
                <h3 id="task-template-form-title">创建模板</h3>
                <p class="muted">模板保存时会校验引用的 Workflow。</p>
              </div>
              <button id="reset-task-template-form" type="button" class="secondary">新建</button>
            </div>
            <label>模板名称
              <input id="task-template-name" maxlength="200" required placeholder="例如：需求交付流程">
            </label>
            <label>模板描述
              <input id="task-template-description" placeholder="模板用途（可选）">
            </label>
            <label>标题模板
              <input id="task-template-title-template" maxlength="500" value="{description_first_line}">
            </label>
            <label class="auto-refresh">
              <input id="task-template-enabled" type="checkbox" checked>
              启用模板
            </label>
            <label>执行模式
              <select id="task-template-execution-mode">
                <option value="single">单 Workflow</option>
                <option value="pipeline">Human Gate Pipeline</option>
              </select>
            </label>
            <div id="task-template-single-workflow-fields">
              <label>Workflow
                <select id="task-template-workflow-select"></select>
              </label>
            </div>
            <div id="task-template-pipeline-workflow-fields" class="stack" hidden>
              <p class="muted">三段式模板会按 Stage 1 → Stage 2 → Stage 3 顺序串联执行。</p>
              <label>Stage 1 Workflow
                <select id="task-template-pipeline-workflow-a-select" data-task-template-pipeline-stage="1"></select>
              </label>
              <label>Stage 2 Workflow
                <select id="task-template-pipeline-workflow-b-select" data-task-template-pipeline-stage="2"></select>
              </label>
              <label>Stage 3 Workflow
                <select id="task-template-pipeline-workflow-c-select" data-task-template-pipeline-stage="3"></select>
              </label>
            </div>
            <div class="row">
              <button id="delete-task-template-button" type="button" class="secondary" disabled>删除模板</button>
              <button type="submit">保存模板</button>
            </div>
          </form>
        </section>
      </section>

      <section id="page-human-participation" class="page" data-page="human-participation" hidden>
        <div class="page-header">
          <div>
            <h2>人工参与</h2>
            <p class="muted">集中查看当前项目需要人工处理的任务，以及已经处理过的 human gate 历史。</p>
          </div>
          <div class="stack">
            <span id="human-participation-last-refresh" class="muted">尚未刷新</span>
            <span id="human-participation-project-scope" class="badge primary-soft">未选择项目</span>
          </div>
        </div>
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>人工参与任务</h3>
              <p class="muted">待处理项排在前面；已确认、要求修改、拒绝和过期记录也会保留在这里。</p>
            </div>
            <button id="human-participation-refresh-button" type="button" class="secondary">刷新人工参与</button>
          </div>
          <div id="human-participation-summary" class="summary-grid"></div>
          <div class="row workflow-filter-bar">
            <label>处理状态
              <select id="human-participation-filter">
                <option value="ALL">全部</option>
                <option value="PENDING">待处理</option>
                <option value="HANDLED">已处理</option>
              </select>
            </label>
            <label>审批结果
              <select id="human-participation-status-filter">
                <option value="ALL">全部</option>
                <option value="PENDING">PENDING</option>
                <option value="APPROVED">APPROVED</option>
                <option value="CHANGES_REQUESTED">CHANGES_REQUESTED</option>
                <option value="REJECTED">REJECTED</option>
                <option value="EXPIRED">EXPIRED</option>
              </select>
            </label>
            <label>Search
              <input id="human-participation-search" placeholder="搜索任务标题、ID、gate type 或原因">
            </label>
          </div>
          <div id="human-participation-list" class="artifact-list human-gate-list"></div>
        </section>
      </section>

      <dialog id="task-template-quick-dialog" class="modal">
        <form id="task-template-quick-form" class="stack">
          <div class="row">
            <div>
              <h3>模板快速创建</h3>
              <p class="muted">选择任务模板，只填写任务说明即可创建并启动流程。</p>
            </div>
            <button id="close-task-template-quick-dialog" class="secondary" type="button">关闭</button>
          </div>
          <label>任务模板
            <select id="task-template-quick-select"></select>
          </label>
          <label>任务说明
            <textarea id="task-template-quick-description" required
              placeholder="描述这次任务需要完成什么；系统会从说明生成任务标题"></textarea>
          </label>
          <div class="row">
            <span id="task-template-quick-hint" class="muted">未加载模板</span>
            <button id="cancel-task-template-quick-dialog" class="secondary" type="button">取消</button>
            <button type="submit">按模板创建并启动</button>
          </div>
        </form>
      </dialog>

      <dialog id="task-create-dialog" class="modal">
        <form id="task-form" class="stack">
          <div class="row">
            <div>
              <h3>创建任务</h3>
              <p class="muted">为当前项目创建一个任务。</p>
            </div>
            <button id="close-task-create-dialog" class="secondary" type="button">关闭</button>
          </div>
          <label>标题
            <input id="task-title" maxlength="200" required placeholder="例如：整理需求">
          </label>
          <label>描述
            <textarea id="task-description" required
              placeholder="描述这次长任务需要完成什么"></textarea>
          </label>
          <label>执行模式
            <select id="task-execution-mode">
              <option value="single">单 Workflow</option>
              <option value="pipeline">Human Gate Pipeline</option>
            </select>
          </label>
          <div id="task-single-workflow-fields">
            <label>Workflow
              <select id="task-workflow-select"></select>
            </label>
          </div>
          <div id="task-pipeline-workflow-fields" class="stack" hidden>
            <p class="muted">三段式配置会按 Stage 1 → Stage 2 → Stage 3 顺序串联执行三个独立 Workflow。</p>
            <label>Stage 1 Workflow
              <select id="task-pipeline-workflow-a-select" data-task-pipeline-stage="1"></select>
            </label>
            <label>Stage 2 Workflow
              <select id="task-pipeline-workflow-b-select" data-task-pipeline-stage="2"></select>
            </label>
            <label>Stage 3 Workflow
              <select id="task-pipeline-workflow-c-select" data-task-pipeline-stage="3"></select>
            </label>
          </div>
          <label class="checkbox-label">
            <input id="task-auto-start" type="checkbox">
            <span>创建后自动启动</span>
          </label>
          <p class="muted">自动启动会在创建成功后立即进入执行流程；并行数仅适用于 WorkItem 物化后的批量执行。</p>
          <div class="row">
            <button id="cancel-task-create-dialog" class="secondary" type="button">取消</button>
            <button type="submit">创建任务</button>
          </div>
        </form>
      </dialog>

      <section id="page-task-detail" class="page" data-page="task-detail" hidden>
        <div class="page-header">
          <div>
            <h2>任务详情</h2>
            <p class="muted">独立查看执行图、事件时间线、步骤产物和启动状态。</p>
          </div>
          <a class="nav-link" data-route="tasks" href="#/tasks">返回任务看板</a>
        </div>
        <section id="task-detail" class="panel">
          <h2>任务详情</h2>
          <p class="muted">请先在任务页选择或创建一个任务。</p>
        </section>
      </section>

      <section id="page-task-delivery-report" class="page" data-page="task-delivery-report" hidden>
        <div class="page-header">
          <div>
            <h2>交付报告</h2>
            <p class="muted">单独加载 DELIVERY_REPORT，避免在任务详情页渲染大型内容。</p>
          </div>
          <a id="delivery-report-back-link" class="nav-link" href="#/tasks">返回任务详情</a>
        </div>
        <section class="panel stack">
          <div id="delivery-report-summary">
            <h2>交付报告</h2>
            <p class="muted">请先从任务详情页打开交付报告。</p>
          </div>
          <details>
            <summary>Raw delivery report JSON</summary>
            <pre id="delivery-report-raw" class="log-content"></pre>
          </details>
        </section>
      </section>
    </main>
  </div>
  <script>
    const STATUSES = ['FAILED', 'RETRY_LATER', 'BLOCKED_BY_RESOURCE_LOCK', 'NEEDS_HUMAN', 'RUNNING', 'QUEUED', 'CREATED', 'SUCCEEDED'];
    const TASK_STATUS_GROUPS = [
      { key: 'failed', label: 'Failed', note: '失败', statuses: ['FAILED'] },
      { key: 'blocked_retry', label: 'Blocked / retry', note: '资源锁、人工或稍后重试', statuses: ['BLOCKED_BY_RESOURCE_LOCK', 'NEEDS_HUMAN', 'RETRY_LATER'] },
      { key: 'active', label: 'In progress', note: '排队或运行中', statuses: ['RUNNING', 'QUEUED'] },
      { key: 'created', label: 'Created', note: '尚未启动', statuses: ['CREATED'] },
      { key: 'succeeded', label: 'Succeeded', note: '已完成', statuses: ['SUCCEEDED'] },
    ];
    const FILTERS = [{ key: 'ALL', label: 'All', note: '全部任务', statuses: STATUSES }, ...TASK_STATUS_GROUPS];
    const ARTIFACT_STAGE_BY_TYPE = {
      INTAKE_SUMMARY: 'INTAKE',
      EXPLORE_REPORT: 'EXPLORE',
      IMPLEMENT_PLAN: 'PLAN',
      IMPLEMENTATION_PLAN: 'PLAN',
      REQUIREMENT_PACKAGE: 'PLAN',
      DIFF_PREVIEW: 'IMPLEMENT',
      DIFF_SUMMARY: 'IMPLEMENT',
      IMPLEMENT_RESULT: 'IMPLEMENT',
      NOOP_RESULT: 'PLAN',
      SWITCH_RESULT: 'PLAN',
      JOIN_RESULT: 'PLAN',
      MAP_RESULT: 'PLAN',
      SUSPEND_REQUEST: 'PLAN',
      MANUAL_APPROVAL_REQUEST: 'PLAN',
      HTTP_RESPONSE: 'IMPLEMENT',
      GIT_CHECKOUT_RESULT: 'IMPLEMENT',
      ARTIFACT_UPLOAD_RESULT: 'IMPLEMENT',
      ARTIFACT_DOWNLOAD_RESULT: 'IMPLEMENT',
      COMMAND_OUTPUT: 'VERIFY',
      VERIFY_RESULT: 'VERIFY',
      TEST_RESULT: 'VERIFY',
      LINT_RESULT: 'VERIFY',
      TYPECHECK_RESULT: 'VERIFY',
      FAILURE_ANALYSIS: 'VERIFY',
      FIX_ATTEMPT_LOG: 'VERIFY',
      AGENT_REVIEW_RESULT: 'VERIFY',
      DEBUG_INFO: 'VERIFY',
      DIFF_REVIEW_PACKAGE: 'VERIFY',
      HUMAN_GATE_REQUEST: 'PLAN',
      DELIVERY_REPORT: 'DELIVER',
    };
    const STAGE_ORDER = ['INTAKE', 'EXPLORE', 'PLAN', 'IMPLEMENT', 'VERIFY', 'DELIVER'];
    const STAGE_ARTIFACT_TYPE_BY_STAGE = Object.fromEntries(
      Object.entries(ARTIFACT_STAGE_BY_TYPE).map(([type, stage]) => [stage, type])
    );
    const PIPELINE_STAGE_WORKFLOW_IDS_BY_ORDER = [
      'requirement_breakdown',
      'implementation_planning',
      'development_implementation',
      'diff_review_with_human_gate',
      'pr_delivery',
      'delivery_report',
    ];
    const PIPELINE_STAGE_WORKFLOW_IDS = new Set(PIPELINE_STAGE_WORKFLOW_IDS_BY_ORDER);
    const DEFAULT_TABLE_PAGE_SIZE = 20;
    const WORK_ITEM_SUBVIEWS = ['overview', 'pipeline', 'plan', 'packages', 'tasks', 'integration', 'diagnostics'];
    const MATERIALIZATION_MODES = ['multi_task', 'single_pipeline_task', 'execution_plan'];
    const PARALLELIZATION_MODES = ['conservative', 'balanced', 'maximize_safe'];
    const WORK_ITEM_SUBVIEW_LABELS = {
      overview: 'Overview',
      pipeline: 'Pipeline',
      plan: 'Plan',
      packages: '执行包',
      tasks: '物化任务',
      integration: '集成',
      diagnostics: 'Diagnostics',
    };
    const state = {
      route: 'overview',
      projects: [],
      selectedProjectId: null,
      workflows: [],
      taskTemplates: [],
      selectedTaskTemplateId: null,
      selectedWorkflowKey: null,
      workflowSearch: '',
      workflowCategoryFilter: '',
      workflowPinnedFilter: 'all',
      workflowPage: 1,
      workflowDetailsByKey: {},
      workflowGroupKey: null,
      builtins: [],
      selectedBuiltinKey: null,
      builtinPage: 1,
      backends: [],
      backendProfiles: null,
      runtimeLimits: null,
      humanGatePolicy: null,
      editableWorkflow: null,
      draftValidation: null,
      selectedWorkflowNodeId: null,
      dagNodePositions: {},
      dagConnectionSourceId: null,
      dagDraggingNodeId: null,
      dagDragOffset: null,
      dagLibraryFilter: '',
      tasksByStatus: Object.fromEntries(STATUSES.map((status) => [status, []])),
      projectAgent: null,
      projectAgentRuns: [],
      projectAgentState: [],
      projectAgentBacklog: [],
      projectResourceLocks: [],
      projectStaleResourceLocks: [],
      selectedTaskId: null,
      selectedTaskWorkItemId: 'ALL',
      selectedTaskIds: new Set(),
      selectedTaskDetail: null,
      selectedTaskWorkflowDefinition: null,
      selectedTaskHumanGates: [],
      selectedTaskBlockers: [],
      taskExecutionEventSource: null,
      taskExecutionEvents: [],
      taskExecutionLastEventId: null,
      taskExecutionConnectionState: 'closed',
      taskExecutionStreamTaskId: null,
      taskExecutionStartedAt: null,
      taskExecutionLastHeartbeatAt: null,
      taskExecutionRefreshPending: false,
      batchStarting: false,
      batchDeleting: false,
      selectedDeliveryReport: null,
      workItems: [],
      workItemSearch: '',
      workItemStatusFilter: 'ALL',
      workItemPlanFilter: 'ALL',
      selectedWorkItemId: null,
      selectedWorkItemSubview: 'overview',
      selectedWorkItemOverview: null,
      selectedWorkItemPlanDetail: null,
      selectedWorkItemApprovals: [],
      selectedWorkItemMaterializationPreview: null,
      selectedWorkItemMaterializationPreviewError: null,
      selectedWorkItemReparallelizationPreview: null,
      selectedWorkItemAutoStartError: null,
      selectedWorkItemStructure: null,
      selectedWorkItemExecutionPlan: null,
      selectedWorkItemExecutionMap: null,
      selectedWorkItemExecutionRun: null,
      selectedWorkItemExecutionDetail: null,
      selectedWorkItemPatchQueue: null,
      selectedWorkItemIntegrationStatus: null,
      selectedWorkItemDeliveryReport: null,
      selectedWorkItemMaterializationMode: 'multi_task',
      selectedWorkItemParallelizationMode: localStorage.getItem('workItemParallelizationMode') || 'balanced',
      workItemActionPending: false,
      planningJob: null,
      planningEvents: [],
      planningEventSource: null,
      planningStartedAt: null,
      humanParticipation: [],
      humanParticipationCounts: {},
      humanParticipationFilter: 'ALL',
      humanParticipationStatusFilter: 'ALL',
      humanParticipationSearch: '',
      selectedFilter: 'ALL',
      taskBoardView: localStorage.getItem('taskBoardView') || 'status',
      workerStatus: 'unknown',
      autoRefreshTimer: null,
      sidebarCollapsed: localStorage.getItem('sidebarCollapsed') === 'true',
      loadedEditableWorkflowId: null,
      workflowEditFocus: null,
      workflowEditDefinition: null,
      logs: [],
      selectedLogName: null,
      selectedLog: null,
      logTailChars: 4000,
    };
    const messageArea = document.querySelector('#message-area');

    function requiredElement(selector) {
      const element = document.querySelector(selector);
      if (!element) {
        throw new Error(`UI initialization failed: missing required element ${selector}`);
      }
      return element;
    }

    function bindRequired(selector, eventName, handler, options) {
      requiredElement(selector).addEventListener(eventName, handler, options);
    }

    function escapeHtml(value) {
      return String(value ?? '').replace(/[&<>"']/g, (char) => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;',
      }[char]));
    }

    function sanitizeUrl(url) {
      const value = String(url ?? '').trim();
      if (!value) return null;
      try {
        const parsed = new URL(value, window.location.origin);
        if (['http:', 'https:', 'mailto:'].includes(parsed.protocol)) return parsed.href;
      } catch (error) {
        if (value.startsWith('/') || value.startsWith('#') || value.startsWith('./') || value.startsWith('../')) return value;
      }
      return null;
    }

    function renderMarkdownInline(text) {
      const tokens = [];
      const store = (html) => {
        const token = `%%WORK_ITEM_INLINE_${tokens.length}%%`;
        tokens.push(html);
        return token;
      };
      let html = escapeHtml(text);
      html = html.replace(/`([^`]+)`/g, (_, code) => store(`<code>${code}</code>`));
      html = html.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
        const safeUrl = sanitizeUrl(url);
        if (!safeUrl) return label;
        return store(`<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noreferrer noopener">${label}</a>`);
      });
      html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      html = html.replace(/__([^_]+)__/g, '<strong>$1</strong>');
      html = html.replace(/\\n/g, '<br>');
      return html.replace(/%%WORK_ITEM_INLINE_(\d+)%%/g, (_, index) => tokens[Number(index)] || '');
    }

    function renderRichText(value) {
      if (value === null || value === undefined || value === '') return '<span class="muted">-</span>';
      const text = String(value).replace(/\\r\\n?/g, '\\n');
      const blocks = text.split(/\\n{2,}/);
      const html = blocks.map((block) => {
        const trimmed = block.trim();
        const lines = block.split('\\n').filter((line) => line.trim() !== '');
        if (!trimmed) return '';
        if (/^#{1,6}\s+/.test(trimmed) && lines.length === 1) {
          const level = Math.min(trimmed.match(/^#{1,6}/)[0].length, 4);
          return `<h${level}>${renderMarkdownInline(trimmed.replace(/^#{1,6}\s+/, ''))}</h${level}>`;
        }
        if (lines.length && lines.every((line) => /^\s*[-*+]\s+/.test(line))) {
          return `<ul>${lines.map((line) => `<li>${renderMarkdownInline(line.replace(/^\s*[-*+]\s+/, ''))}</li>`).join('')}</ul>`;
        }
        if (lines.length && lines.every((line) => /^\s*\d+\.\s+/.test(line))) {
          return `<ol>${lines.map((line) => `<li>${renderMarkdownInline(line.replace(/^\s*\d+\.\s+/, ''))}</li>`).join('')}</ol>`;
        }
        if (/^>\s?/.test(trimmed)) {
          return `<blockquote>${renderMarkdownInline(lines.map((line) => line.replace(/^>\s?/, '')).join('\\n'))}</blockquote>`;
        }
        return `<p>${renderMarkdownInline(block)}</p>`;
      }).filter(Boolean);
      return html.join('') || '<span class="muted">-</span>';
    }

    function renderDisplayText(value) {
      if (value === null || value === undefined || value === '') return '<span class="muted">-</span>';
      if (typeof value === 'string') return renderRichText(value);
      if (typeof value === 'number' || typeof value === 'boolean') return escapeHtml(value);
      return `<pre class="log-content">${escapeHtml(formatPayload(value))}</pre>`;
    }

    function renderRichListItems(items) {
      if (!Array.isArray(items) || !items.length) return '<p class="muted">无。</p>';
      return `<ul>${items.map((item) => `<li><div class="work-item-rich-text">${renderDisplayText(item)}</div></li>`).join('')}</ul>`;
    }

    function badgeClass(status) {
      if (['ok', 'ready', 'SUCCEEDED', 'COMPLETED', 'APPROVED', 'approved', 'materialized', 'succeeded'].includes(status)) return 'ok';
      if (['unavailable', 'not_ready', 'failed', 'FAILED', 'REJECTED', 'rejected', 'EXPIRED'].includes(status)) return 'bad';
      if (['CANCELLED', 'cancelled'].includes(status)) return 'neutral';
      if ([
        'stale', 'QUEUED', 'RUNNING', 'CREATED', 'STARTED', 'SKIPPED',
        'WAITING_FOR_APPROVAL', 'NEEDS_HUMAN', 'BLOCKED_BY_RESOURCE_LOCK', 'RETRY_LATER', 'CHANGES_REQUESTED',
        'awaiting_approval', 'proposed', 'superseded', 'queued', 'running',
      ].includes(status)) return 'warn';
      if (['PENDING', 'draft'].includes(status)) return 'neutral';
      return 'neutral';
    }

    function showMessage(text, kind = 'neutral') {
      messageArea.textContent = text;
      messageArea.className = `message ${kind}`;
    }

    function clearMessage() {
      messageArea.textContent = '';
      messageArea.className = 'message hidden';
    }

    function openTaskCreateDialog() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const dialog = document.querySelector('#task-create-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      document.querySelector('#task-title').focus();
    }

    function closeTaskCreateDialog() {
      const dialog = document.querySelector('#task-create-dialog');
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function openTaskTemplateQuickDialog() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      renderTaskTemplateQuickCreate();
      const dialog = document.querySelector('#task-template-quick-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      const select = document.querySelector('#task-template-quick-select');
      const description = document.querySelector('#task-template-quick-description');
      if (select && !select.disabled) {
        select.focus();
      } else if (description) {
        description.focus();
      }
    }

    function closeTaskTemplateQuickDialog() {
      const dialog = document.querySelector('#task-template-quick-dialog');
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function openWorkItemCreateDialog() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const dialog = document.querySelector('#work-item-create-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      document.querySelector('#work-item-title').focus();
    }

    function closeWorkItemCreateDialog() {
      const dialog = document.querySelector('#work-item-create-dialog');
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function closeWorkflowGroupDialog() {
      const dialog = document.querySelector('#workflow-group-dialog');
      state.workflowGroupKey = null;
      document.querySelector('#workflow-group-result').textContent = '';
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function routePartsFromHash() {
      const raw = location.hash.replace(/^#\\/?/, '') || 'overview';
      const [route, ...parts] = raw.split('/').filter(Boolean);
      return { route, parts };
    }

    function workflowKeyFromRouteParts(parts) {
      if (!parts.length) return null;
      const [id, version] = parts.map((part) => decodeURIComponent(part));
      return id && version ? workflowKey(id, version) : null;
    }

    function builtinKeyFromRouteParts(parts) {
      if (!parts.length) return null;
      return decodeURIComponent(parts[0]);
    }

    function taskIdFromRouteParts(parts) {
      if (!parts.length) return null;
      return decodeURIComponent(parts[0]);
    }

    function getRouteFromHash() {
      const { route, parts } = routePartsFromHash();
      const allowedRoutes = [
        'overview', 'projects', 'project-agent', 'workflows', 'workflow-view', 'workflow-edit',
        'builtins', 'builtin-detail', 'backends', 'backend-profiles', 'human-gate-policy', 'tasks', 'work-items', 'task-templates',
        'task-detail', 'task-delivery-report', 'human-participation', 'logs',
      ];
      if (!allowedRoutes.includes(route)) return 'overview';
      if (['workflow-view', 'workflow-edit'].includes(route)) {
        const key = workflowKeyFromRouteParts(parts);
        if (key) state.selectedWorkflowKey = key;
      }
      if (route === 'builtin-detail') {
        state.selectedBuiltinKey = builtinKeyFromRouteParts(parts);
      }
      if (['task-detail', 'task-delivery-report'].includes(route)) {
        const taskId = taskIdFromRouteParts(parts);
        if (taskId) state.selectedTaskId = taskId;
      }
      if (route === 'work-items' && parts.length) {
        state.selectedWorkItemId = decodeURIComponent(parts[0]);
        state.selectedWorkItemSubview = normalizeWorkItemSubview(parts[1]);
      } else if (route === 'work-items') {
        state.selectedWorkItemId = null;
        state.selectedWorkItemSubview = 'overview';
        state.selectedWorkItemOverview = null;
        resetSelectedWorkItemPlanningState();
      }
      return route;
    }

    function workflowRouteHash(route, key) {
      if (!key) return `#/${route}`;
      const workflow = parseWorkflowKey(key);
      if (!workflow.id || !workflow.version) return `#/${route}`;
      return [
        `#/${route}`,
        encodeURIComponent(workflow.id),
        encodeURIComponent(workflow.version),
      ].join('/');
    }

    function navigate(route) {
      const nextHash = `#/${route}`;
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateWorkflowView(key = state.selectedWorkflowKey) {
      if (key) state.selectedWorkflowKey = key;
      const nextHash = workflowRouteHash('workflow-view', state.selectedWorkflowKey);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateWorkflowEdit(key = state.selectedWorkflowKey, focus = null) {
      if (key) state.selectedWorkflowKey = key;
      state.workflowEditFocus = focus;
      const nextHash = workflowRouteHash('workflow-edit', state.selectedWorkflowKey);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function builtinRouteHash(key) {
      if (!key) return '#/builtins';
      return `#/builtin-detail/${encodeURIComponent(key)}`;
    }

    function taskDetailRouteHash(taskId) {
      return taskId ? `#/task-detail/${encodeURIComponent(taskId)}` : '#/task-detail';
    }

    function taskDeliveryReportRouteHash(taskId) {
      return taskId ? `#/task-delivery-report/${encodeURIComponent(taskId)}` : '#/tasks';
    }

    function normalizeWorkItemSubview(subview) {
      return WORK_ITEM_SUBVIEWS.includes(subview) ? subview : 'overview';
    }

    function workItemRouteHash(workItemId = state.selectedWorkItemId, subview = state.selectedWorkItemSubview) {
      if (!workItemId) return '#/work-items';
      return `#/work-items/${encodeURIComponent(workItemId)}/${normalizeWorkItemSubview(subview)}`;
    }

    function navigateWorkItemSubview(subview, workItemId = state.selectedWorkItemId) {
      state.selectedWorkItemSubview = normalizeWorkItemSubview(subview);
      if (!workItemId) {
        renderWorkItemDetail();
        return;
      }
      const nextHash = workItemRouteHash(workItemId, state.selectedWorkItemSubview);
      if (location.hash === nextHash) {
        renderWorkItemDetail();
        return;
      }
      location.hash = nextHash;
    }

    function navigateTaskDetail(taskId = state.selectedTaskId) {
      if (taskId) state.selectedTaskId = taskId;
      const nextHash = taskDetailRouteHash(state.selectedTaskId);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateTaskDeliveryReport(taskId = state.selectedTaskId) {
      if (taskId) state.selectedTaskId = taskId;
      const nextHash = taskDeliveryReportRouteHash(state.selectedTaskId);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateBuiltinDetail(key = state.selectedBuiltinKey) {
      if (key) state.selectedBuiltinKey = key;
      const nextHash = builtinRouteHash(state.selectedBuiltinKey);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function renderEmptyTaskDetail() {
      resetTaskExecutionStream();
      document.querySelector('#task-detail').innerHTML = `
        <h2>任务详情</h2>
        <p class="muted">请先在任务页选择或创建一个任务。</p>
      `;
    }

    function renderEmptyDeliveryReport(message = '请先从任务详情页打开交付报告。') {
      document.querySelector('#delivery-report-back-link').href = state.selectedTaskId
        ? taskDetailRouteHash(state.selectedTaskId)
        : '#/tasks';
      document.querySelector('#delivery-report-summary').innerHTML = `
        <h2>交付报告</h2>
        <p class="muted">${escapeHtml(message)}</p>
      `;
      document.querySelector('#delivery-report-raw').textContent = '';
    }

    function applySidebarState() {
      const shell = document.querySelector('.app-shell');
      const toggle = document.querySelector('#sidebar-toggle');
      shell.classList.toggle('sidebar-collapsed', state.sidebarCollapsed);
      toggle.setAttribute('aria-expanded', String(!state.sidebarCollapsed));
      toggle.setAttribute('aria-label', state.sidebarCollapsed ? '展开左侧菜单' : '收起左侧菜单');
      toggle.textContent = state.sidebarCollapsed ? '☰' : '‹';
    }

    function toggleSidebar() {
      state.sidebarCollapsed = !state.sidebarCollapsed;
      localStorage.setItem('sidebarCollapsed', String(state.sidebarCollapsed));
      applySidebarState();
    }

    async function renderRoute({ refresh = true } = {}) {
      state.route = getRouteFromHash();
      document.querySelectorAll('[data-page]').forEach((section) => {
        section.hidden = section.dataset.page !== state.route;
      });
      document.querySelectorAll('.sidebar [data-route]').forEach((link) => {
        const activeRoute = state.route.startsWith('workflow-')
          ? 'workflows'
          : state.route === 'builtin-detail'
            ? 'builtins'
            : ['task-detail', 'task-delivery-report'].includes(state.route)
              ? 'tasks'
              : state.route;
        link.classList.toggle('active', link.dataset.route === activeRoute);
      });
      if (state.route === 'task-detail' && !state.selectedTaskId) {
        renderEmptyTaskDetail();
      }
      if (state.route === 'task-delivery-report' && !state.selectedTaskId) {
        renderEmptyDeliveryReport();
      }
      if (refresh) await refreshCurrentPage({ keepMessage: true });
    }

    function formatPayload(value) {
      if (value === null || value === undefined) return '';
      return JSON.stringify(value, null, 2);
    }

    function formatBytes(value) {
      const bytes = Number(value || 0);
      if (bytes < 1024) return `${bytes} B`;
      if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
      return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
    }

    function formatDateTime(value) {
      if (!value) return '-';
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return value;
      return date.toLocaleString();
    }

    function allTasks() {
      return STATUSES.flatMap((status) => state.tasksByStatus[status] || []);
    }

    function selectedProject() {
      return state.projects.find((project) => project.id === state.selectedProjectId) || null;
    }

    function workflowKey(id, version) {
      return `${id}@${version}`;
    }

    function parseWorkflowKey(key) {
      const index = key.lastIndexOf('@');
      if (index < 0) return { id: key, version: '' };
      return { id: key.slice(0, index), version: key.slice(index + 1) };
    }

    function workflowCategory(workflow) {
      const category = String(workflow?.category || '').trim();
      return category || 'default';
    }

    function workflowPinned(workflow) {
      return Boolean(workflow?.pinned);
    }

    function workflowLabel(workflow) {
      const active = workflow.is_active ? ' · active' : '';
      const pinned = workflowPinned(workflow) ? '★ ' : '';
      const category = workflowCategory(workflow);
      const identity = `${workflow.name} (${workflow.id}@${workflow.version})`;
      return `${pinned}${identity} · ${category}${active}`;
    }

    function compareWorkflows(a, b) {
      if (workflowPinned(a) !== workflowPinned(b)) return workflowPinned(a) ? -1 : 1;
      const categoryCompare = workflowCategory(a).localeCompare(workflowCategory(b));
      if (categoryCompare) return categoryCompare;
      const nameCompare = String(a.name || '').localeCompare(String(b.name || ''));
      if (nameCompare) return nameCompare;
      const idCompare = String(a.id || '').localeCompare(String(b.id || ''));
      if (idCompare) return idCompare;
      return String(a.version || '').localeCompare(
        String(b.version || ''),
        undefined,
        { numeric: true },
      );
    }

    function sortedWorkflows(workflows = state.workflows) {
      return [...workflows].sort(compareWorkflows);
    }

    function workflowExecutionMode(workflow) {
      return PIPELINE_STAGE_WORKFLOW_IDS.has(workflow?.id) ? 'pipeline' : 'single';
    }

    function workflowExecutionModeLabel(mode) {
      return mode === 'pipeline' ? '多 Workflow' : '单 Workflow';
    }

    function taskWorkflowOptionsForMode(mode) {
      return sortedWorkflows().filter((workflow) => workflowExecutionMode(workflow) === mode);
    }

    function pipelineStageWorkflows() {
      const workflowsById = new Map();
      sortedWorkflows().forEach((workflow) => {
        if (!PIPELINE_STAGE_WORKFLOW_IDS.has(workflow.id) || workflowsById.has(workflow.id)) return;
        workflowsById.set(workflow.id, workflow);
      });
      return PIPELINE_STAGE_WORKFLOW_IDS_BY_ORDER
        .map((workflowId) => workflowsById.get(workflowId))
        .filter(Boolean);
    }

    function workflowMatchesFilters(workflow) {
      const search = state.workflowSearch.trim().toLowerCase();
      const category = workflowCategory(workflow);
      if (state.workflowCategoryFilter && category !== state.workflowCategoryFilter) return false;
      if (state.workflowPinnedFilter === 'pinned' && !workflowPinned(workflow)) return false;
      if (state.workflowPinnedFilter === 'unpinned' && workflowPinned(workflow)) return false;
      if (!search) return true;
      return [workflow.id, workflow.name, workflow.description, category]
        .some((value) => String(value || '').toLowerCase().includes(search));
    }

    function filteredWorkflows() {
      return sortedWorkflows(state.workflows).filter(workflowMatchesFilters);
    }

    function totalPagesFor(totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      if (!totalRows) return 1;
      return Math.max(1, Math.ceil(totalRows / pageSize));
    }

    function clampPage(page, totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      const numericPage = Number.parseInt(page, 10);
      const safePage = Number.isFinite(numericPage) && numericPage > 0 ? numericPage : 1;
      return Math.min(safePage, totalPagesFor(totalRows, pageSize));
    }

    function pageSlice(rows, page, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      const start = (clampPage(page, rows.length, pageSize) - 1) * pageSize;
      return rows.slice(start, start + pageSize);
    }

    function paginationRangeLabel(page, totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      if (!totalRows) return '0 / 0';
      const safePage = clampPage(page, totalRows, pageSize);
      const start = (safePage - 1) * pageSize + 1;
      const end = Math.min(start + pageSize - 1, totalRows);
      return `${start}-${end} / ${totalRows}`;
    }

    function renderPaginationControls(kind, page, totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      const safePage = clampPage(page, totalRows, pageSize);
      const totalPages = totalPagesFor(totalRows, pageSize);
      const previousDisabled = safePage <= 1 ? 'disabled' : '';
      const nextDisabled = safePage >= totalPages ? 'disabled' : '';
      return `
        <div class="table-pagination" aria-label="${escapeHtml(kind)} pagination">
          <span class="table-pagination-summary">
            ${escapeHtml(paginationRangeLabel(safePage, totalRows, pageSize))}
            · 第 ${escapeHtml(safePage)} / ${escapeHtml(totalPages)} 页
          </span>
          <button type="button" class="secondary" data-${escapeHtml(kind)}-page="previous" ${previousDisabled}>上一页</button>
          <button type="button" class="secondary" data-${escapeHtml(kind)}-page="next" ${nextDisabled}>下一页</button>
        </div>
      `;
    }

    function workflowCategories() {
      return [...new Set(state.workflows.map(workflowCategory))].sort((a, b) => a.localeCompare(b));
    }

    function renderWorkflowFilters() {
      const categorySelect = document.querySelector('#workflow-category-filter');
      const searchInput = document.querySelector('#workflow-search');
      const pinnedSelect = document.querySelector('#workflow-pinned-filter');
      if (!categorySelect || !searchInput || !pinnedSelect) return;
      searchInput.value = state.workflowSearch;
      pinnedSelect.value = state.workflowPinnedFilter;
      const categories = workflowCategories();
      categorySelect.innerHTML = `
        <option value="">全部分类</option>
        ${categories.map((category) => `
          <option value="${escapeHtml(category)}"
            ${category === state.workflowCategoryFilter ? 'selected' : ''}>
            ${escapeHtml(category)}
          </option>
        `).join('')}
      `;
    }

    function workflowSummaryByKey(key) {
      return state.workflows.find((workflow) => workflowKey(workflow.id, workflow.version) === key) || null;
    }

    function renderWorkflowGroupCategoryOptions() {
      const options = document.querySelector('#workflow-group-category-options');
      if (!options) return;
      options.innerHTML = workflowCategories().map((category) => `
        <option value="${escapeHtml(category)}"></option>
      `).join('');
    }

    function openWorkflowGroupDialog(key) {
      const workflow = workflowSummaryByKey(key);
      if (!workflow) {
        showMessage('未找到要分组的 Workflow。', 'bad');
        return;
      }
      state.workflowGroupKey = key;
      renderWorkflowGroupCategoryOptions();
      document.querySelector('#workflow-group-title').textContent = [
        workflow.name,
        `(${workflow.id}@${workflow.version})`,
      ].join(' ');
      document.querySelector('#workflow-group-category').value = workflowCategory(workflow);
      document.querySelector('#workflow-group-result').textContent = '';
      const dialog = document.querySelector('#workflow-group-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      document.querySelector('#workflow-group-category').focus();
    }

    async function saveWorkflowGroup(event) {
      event.preventDefault();
      const key = state.workflowGroupKey;
      const workflow = workflowSummaryByKey(key);
      if (!workflow) {
        showMessage('未找到要分组的 Workflow。', 'bad');
        closeWorkflowGroupDialog();
        return;
      }
      const button = document.querySelector('#save-workflow-group-button');
      const result = document.querySelector('#workflow-group-result');
      const categoryInput = document.querySelector('#workflow-group-category');
      const category = categoryInput.value.trim() || 'default';
      button.disabled = true;
      result.textContent = '正在保存 Workflow 分组...';
      try {
        const updated = await updateWorkflowDisplay(key, { category });
        closeWorkflowGroupDialog();
        showMessage(`Workflow 分组已更新为 ${workflowCategory(updated)}。`, 'ok');
      } catch (error) {
        result.textContent = `更新 Workflow 分组失败：${error.message}`;
        showMessage(`更新 Workflow 分组失败：${error.message}`, 'bad');
      } finally {
        button.disabled = false;
      }
    }

    function selectedWorkflowSummary() {
      const existing = state.workflows.find(
        (workflow) => workflowKey(workflow.id, workflow.version) === state.selectedWorkflowKey
      );
      if (existing) return existing;
      const routeWorkflow = parseWorkflowKey(state.selectedWorkflowKey || '');
      if (routeWorkflow.id && routeWorkflow.version) {
        return {
          id: routeWorkflow.id,
          version: routeWorkflow.version,
          name: routeWorkflow.id,
          description: null,
          sha256: '',
          is_active: false,
          created_at: '',
          updated_at: '',
        };
      }
      return null;
    }

    function selectedBuiltin() {
      if (!state.selectedBuiltinKey) return null;
      return state.builtins.find((node) => node.key === state.selectedBuiltinKey) || null;
    }

    function nodeConfig(node) {
      return node?.with || node?.config || {};
    }

    const PERMISSION_HINTS_BY_CAPABILITY = {
      'process.exec': 'commands.allow',
      'filesystem.read': 'filesystem.read',
      'filesystem.write': 'filesystem.write',
      'llm.call': 'llm.allow',
      'network.http': 'network.http.allow',
    };

    function permissionHintsForNode(selectedNode, builtin) {
      if (!selectedNode || !builtin) return [];
      const capabilities = Array.isArray(builtin.capabilities) ? builtin.capabilities : [];
      return capabilities
        .filter((capability) => PERMISSION_HINTS_BY_CAPABILITY[capability])
        .map((capability) => ({
          capability,
          permission: PERMISSION_HINTS_BY_CAPABILITY[capability],
        }));
    }

    function agentCliCommandHint(selectedNode) {
      if (selectedNode?.uses !== 'builtin:agent_implement_cli') return '';
      const command = nodeConfig(selectedNode)?.backend?.command;
      if (!Array.isArray(command) || command[0] !== 'claude') return '';
      return '当前需要允许命令：claude';
    }

    function renderPermissionHints(selectedNode, builtin) {
      const hints = permissionHintsForNode(selectedNode, builtin);
      const commandHint = agentCliCommandHint(selectedNode);
      const hintHtml = hints.length
        ? `<div class="workflow-permission-hints">
            ${hints.map((hint) => `
              <span class="workflow-permission-hint">
                ${escapeHtml(hint.capability)} → ${escapeHtml(hint.permission)}
              </span>
            `).join('')}
          </div>`
        : '<span class="muted">无额外权限提示</span>';
      return `
        ${hintHtml}
        ${commandHint
          ? `<div class="workflow-permission-command">${escapeHtml(commandHint)}</div>`
          : ''}
      `;
    }

    function setNodeConfig(node, config) {
      if (!node || typeof node !== 'object') return;
      if (config && Object.keys(config).length) {
        node.with = config;
      } else {
        delete node.with;
      }
      delete node.config;
    }

    function isObject(value) {
      return value !== null && typeof value === 'object' && !Array.isArray(value);
    }

    function parseDraftDocument() {
      const yamlText = document.querySelector('#workflow-draft-text').value.trim();
      if (!yamlText) return null;
      try {
        return JSON.parse(yamlText);
      } catch (_) {
        return null;
      }
    }

    function writeDraftDocument(documentValue) {
      document.querySelector('#workflow-draft-text').value = JSON.stringify(documentValue, null, 2);
    }

    function yamlStringScalar(value) {
      return JSON.stringify(String(value));
    }

    function readYamlScalar(value) {
      const withoutComment = String(value || '').replace(/\\s+#.*$/, '').trim();
      if (!withoutComment) return '';
      if (withoutComment.startsWith('"')) {
        try {
          return JSON.parse(withoutComment);
        } catch (_) {
          return withoutComment.slice(1, withoutComment.endsWith('"') ? -1 : undefined);
        }
      }
      if (withoutComment.startsWith("'")) {
        const body = withoutComment.endsWith("'")
          ? withoutComment.slice(1, -1)
          : withoutComment.slice(1);
        return body.replace(/''/g, "'");
      }
      return withoutComment;
    }

    function readDraftYamlMetadataName(yamlText) {
      const lines = String(yamlText || '').split(/\\r?\\n/);
      let metadataIndent = null;
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const indent = line.match(/^\\s*/)[0].length;
        if (metadataIndent === null) {
          if (/^metadata\\s*:\\s*(?:#.*)?$/.test(trimmed)) metadataIndent = indent;
          continue;
        }
        if (indent <= metadataIndent) break;
        const nameMatch = line.match(/^\\s*name\\s*:\\s*(.*)$/);
        if (nameMatch) return readYamlScalar(nameMatch[1]);
      }
      return null;
    }

    function writeDraftYamlMetadataName(yamlText, nextName) {
      const source = String(yamlText || '');
      const newline = source.includes('\\r\\n') ? '\\r\\n' : '\\n';
      const lines = source.split(/\\r?\\n/);
      let metadataLineIndex = -1;
      let metadataIndent = 0;
      let insertIndex = -1;
      let childIndent = null;
      let nameLineIndex = -1;
      for (let index = 0; index < lines.length; index += 1) {
        const line = lines[index];
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const indent = line.match(/^\\s*/)[0].length;
        if (metadataLineIndex < 0) {
          if (/^metadata\\s*:\\s*(?:#.*)?$/.test(trimmed)) {
            metadataLineIndex = index;
            metadataIndent = indent;
            insertIndex = index + 1;
          }
          continue;
        }
        if (indent <= metadataIndent) break;
        if (childIndent === null) childIndent = line.match(/^\\s*/)[0];
        insertIndex = index + 1;
        if (/^\\s*name\\s*:/.test(line)) {
          nameLineIndex = index;
          childIndent = line.match(/^\\s*/)[0];
          break;
        }
      }
      if (metadataLineIndex < 0) return null;
      const indentText = childIndent || `${' '.repeat(metadataIndent)}  `;
      const nameLine = `${indentText}name: ${yamlStringScalar(nextName)}`;
      if (nameLineIndex >= 0) {
        lines[nameLineIndex] = nameLine;
      } else {
        lines.splice(insertIndex, 0, nameLine);
      }
      return lines.join(newline);
    }

    function draftWorkflowTitle(fallbackDefinition = null) {
      const documentValue = parseDraftDocument();
      const yamlText = document.querySelector('#workflow-draft-text').value;
      return documentValue?.metadata?.name
        || readDraftYamlMetadataName(yamlText)
        || fallbackDefinition?.name
        || 'Workflow Draft';
    }

    function updateDraftWorkflowTitle(nextName) {
      const documentValue = parseDraftDocument();
      const title = String(nextName || '').trim();
      if (!title) return false;
      if (documentValue) {
        if (!isObject(documentValue.metadata)) documentValue.metadata = {};
        documentValue.metadata.name = title;
        writeDraftDocument(documentValue);
        renderDraftValidation('#workflow-draft-result', null);
        return true;
      }
      const textarea = document.querySelector('#workflow-draft-text');
      const updatedYaml = writeDraftYamlMetadataName(textarea.value, title);
      if (updatedYaml === null) return false;
      textarea.value = updatedYaml;
      renderDraftValidation('#workflow-draft-result', null);
      return true;
    }

    function renderWorkflowTitleEditor(fallbackDefinition = null) {
      const target = document.querySelector('#workflow-edit-summary');
      if (!target) return;
      const selected = selectedWorkflowSummary();
      const title = draftWorkflowTitle(fallbackDefinition);
      const id = fallbackDefinition?.id || selected?.id || '-';
      const version = fallbackDefinition?.version || selected?.version || '-';
      target.innerHTML = `
        <label class="workflow-title-editor" for="workflow-title-input">
          <span>Workflow 标题</span>
          <input id="workflow-title-input" value="${escapeHtml(title)}"
            placeholder="Workflow title">
          <small class="muted">
            正在编辑 ${escapeHtml(id)}@${escapeHtml(version)}；标题会写入 draft metadata.name。
          </small>
        </label>
      `;
      const input = target.querySelector('#workflow-title-input');
      input.addEventListener('change', () => {
        if (!updateDraftWorkflowTitle(input.value)) {
          input.value = draftWorkflowTitle(fallbackDefinition);
          showMessage('无法更新当前草稿的 metadata.name；请检查 Workflow YAML/JSON。', 'warn');
          return;
        }
        renderWorkflowTitleEditor(fallbackDefinition);
      });
    }

    function workflowPhases(documentValue) {
      return Array.isArray(documentValue?.spec?.phases) ? documentValue.spec.phases : [];
    }

    function sortedWorkflowPhases(documentValue) {
      return workflowPhases(documentValue)
        .map((phase, index) => ({ phase, index }))
        .sort((a, b) => {
          const aOrder = Number.isFinite(Number(a.phase.order)) ? Number(a.phase.order) : null;
          const bOrder = Number.isFinite(Number(b.phase.order)) ? Number(b.phase.order) : null;
          if (aOrder !== null && bOrder !== null && aOrder !== bOrder) return aOrder - bOrder;
          if (aOrder !== null && bOrder === null) return -1;
          if (aOrder === null && bOrder !== null) return 1;
          return a.index - b.index;
        })
        .map(({ phase }) => phase);
    }

    function phaseLabel(phase) {
      if (!phase) return '未分配';
      return phase.name ? `${phase.name} (${phase.id})` : phase.id;
    }

    function phaseById(documentValue) {
      return Object.fromEntries(workflowPhases(documentValue).map((phase) => [phase.id, phase]));
    }

    function nodePhaseLabel(documentValue, node) {
      const phases = phaseById(documentValue);
      return node?.phase && phases[node.phase] ? phaseLabel(phases[node.phase]) : '未分配';
    }

    function phaseBadgeHtml(documentValue, node) {
      const phaseId = node?.phase || '';
      const label = nodePhaseLabel(documentValue, node);
      const badge = phaseId ? 'primary-soft' : 'neutral';
      return `<span class="badge ${badge}">${escapeHtml(label)}</span>`;
    }

    function nodesByPhase(documentValue, nodes = null) {
      const workflowNodes = nodes || (Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : []);
      const phases = sortedWorkflowPhases(documentValue);
      const groups = phases.map((phase) => ({ phase, nodes: [] }));
      const groupById = Object.fromEntries(groups.map((group) => [group.phase.id, group]));
      const unassigned = { phase: null, nodes: [] };
      workflowNodes.forEach((node) => {
        if (node.phase && groupById[node.phase]) {
          groupById[node.phase].nodes.push(node);
        } else {
          unassigned.nodes.push(node);
        }
      });
      if (unassigned.nodes.length || !groups.length) groups.push(unassigned);
      return groups;
    }

    function renderPhaseSummary(documentValue) {
      const groups = nodesByPhase(documentValue);
      if (!groups.length) return '<p class="muted">该 Workflow 未定义阶段。</p>';
      return `
        <div class="workflow-phase-groups">
          ${groups.map((group) => `
            <article class="workflow-phase-card ${group.phase ? 'referenced' : 'unassigned'}">
              <div class="row">
                <div>
                  <strong>${escapeHtml(group.phase ? phaseLabel(group.phase) : '未分配')}</strong>
                  ${group.phase?.description ? `<p class="muted">${escapeHtml(group.phase.description)}</p>` : ''}
                </div>
                <span class="badge primary-soft">${escapeHtml(group.nodes.length)} nodes</span>
              </div>
              ${group.phase ? `
                <small class="muted">
                  id: ${escapeHtml(group.phase.id)} · order: ${escapeHtml(group.phase.order ?? '-')}
                </small>
              ` : '<small class="muted">未设置 node.phase 或引用了不存在的 phase。</small>'}
            </article>
          `).join('')}
        </div>
      `;
    }

    function phaseOptionsHtml(documentValue, selectedPhaseId = '') {
      return `
        <option value="" ${selectedPhaseId ? '' : 'selected'}>未分配</option>
        ${sortedWorkflowPhases(documentValue).map((phase) => `
          <option value="${escapeHtml(phase.id)}" ${phase.id === selectedPhaseId ? 'selected' : ''}>
            ${escapeHtml(phaseLabel(phase))}
          </option>
        `).join('')}
      `;
    }

    function ensureWorkflowPermissions(documentValue) {
      if (!isObject(documentValue.spec)) documentValue.spec = {};
      if (!isObject(documentValue.spec.permissions)) documentValue.spec.permissions = {};
      return documentValue.spec.permissions;
    }

    function linesToArray(value) {
      return String(value || '')
        .split('\\n')
        .map((item) => item.trim())
        .filter(Boolean);
    }

    function arrayToLines(value) {
      return Array.isArray(value) ? value.map((item) => String(item)).join('\\n') : '';
    }

    function commandAllowsToLines(value) {
      if (!Array.isArray(value)) return '';
      return value
        .map((entry) => (Array.isArray(entry?.argv) ? entry.argv[0] : ''))
        .filter(Boolean)
        .map((command) => String(command))
        .join('\\n');
    }

    function linesToCommandAllows(value) {
      return linesToArray(value).map((command) => ({ argv: [command] }));
    }

    function deleteEmptyBranch(target, path) {
      const parent = valueAtPath(target, path.slice(0, -1));
      if (!isObject(parent)) return;
      const key = path[path.length - 1];
      if (isObject(parent[key]) && !Object.keys(parent[key]).length) delete parent[key];
    }

    function setOrDeleteKnownPermission(permissions, path, value) {
      const shouldDelete = Array.isArray(value) ? !value.length : value === undefined;
      if (!shouldDelete) {
        setValueAtPath(permissions, path, value);
        return;
      }
      const parent = valueAtPath(permissions, path.slice(0, -1));
      if (isObject(parent)) delete parent[path[path.length - 1]];
      for (let index = path.length - 1; index > 0; index -= 1) {
        deleteEmptyBranch(permissions, path.slice(0, index));
      }
    }

    function readWorkflowPermissionsFromForm() {
      const llmAllow = document.querySelector('#workflow-permissions-llm-allow')?.checked || false;
      const filesystemRead = document.querySelector(
        '#workflow-permissions-filesystem-read',
      )?.value;
      const filesystemWrite = document.querySelector(
        '#workflow-permissions-filesystem-write',
      )?.value;
      return {
        llmAllow,
        filesystemRead: linesToArray(filesystemRead),
        filesystemWrite: linesToArray(filesystemWrite),
        commandsAllow: linesToCommandAllows(
          document.querySelector('#workflow-permissions-commands-allow')?.value,
        ),
        networkHttpAllow: linesToArray(
          document.querySelector('#workflow-permissions-network-http-allow')?.value,
        ),
      };
    }

    function writeWorkflowPermissionsToDraft(documentValue, formPermissions) {
      const current = ensureWorkflowPermissions(documentValue);
      const permissions = JSON.parse(JSON.stringify(current));
      setOrDeleteKnownPermission(
        permissions,
        ['llm', 'allow'],
        formPermissions.llmAllow ? true : undefined,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['filesystem', 'read'],
        formPermissions.filesystemRead,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['filesystem', 'write'],
        formPermissions.filesystemWrite,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['commands', 'allow'],
        formPermissions.commandsAllow,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['network', 'http', 'allow'],
        formPermissions.networkHttpAllow,
      );
      documentValue.spec.permissions = permissions;
    }

    function selectedWorkflowNode(documentValue) {
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      return nodes.find((node) => node.id === state.selectedWorkflowNodeId) || nodes[0] || null;
    }

    function addCommandAllow(permissions, command) {
      if (!command) return;
      const existing = valueAtPath(permissions, ['commands', 'allow']);
      const allows = Array.isArray(existing) ? existing : [];
      const hasCommand = allows.some(
        (entry) => Array.isArray(entry?.argv) && entry.argv[0] === command,
      );
      if (!hasCommand) {
        setValueAtPath(permissions, ['commands', 'allow'], [...allows, { argv: [command] }]);
      }
    }

    function applySelectedNodePermissionHints() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const selectedNode = selectedWorkflowNode(documentValue);
      const builtin = selectedBuiltin(selectedNode?.uses);
      if (!selectedNode || !builtin) return;
      const permissions = ensureWorkflowPermissions(documentValue);
      const capabilities = Array.isArray(builtin.capabilities) ? builtin.capabilities : [];
      if (capabilities.includes('llm.call')) setValueAtPath(permissions, ['llm', 'allow'], true);
      if (capabilities.includes('filesystem.read')) {
        const current = valueAtPath(permissions, ['filesystem', 'read']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['filesystem', 'read'], []);
      }
      if (capabilities.includes('filesystem.write')) {
        const current = valueAtPath(permissions, ['filesystem', 'write']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['filesystem', 'write'], []);
      }
      if (capabilities.includes('network.http')) {
        const current = valueAtPath(permissions, ['network', 'http', 'allow']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['network', 'http', 'allow'], []);
      }
      if (capabilities.includes('process.exec')) {
        const command = nodeConfig(selectedNode)?.backend?.command;
        if (Array.isArray(command) && command[0]) addCommandAllow(permissions, String(command[0]));
        const current = valueAtPath(permissions, ['commands', 'allow']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['commands', 'allow'], []);
      }
      writeDraftDocument(documentValue);
      renderWorkflowPermissionsEditor();
      renderDagInspector(documentValue, selectedNode);
      renderDraftValidation('#workflow-draft-result', null);
    }

    function dagLayoutKey() {
      return selectedEditableWorkflowId() || state.selectedWorkflowKey || 'workflow-draft';
    }

    function currentDagPositions() {
      const key = dagLayoutKey();
      if (!state.dagNodePositions[key]) state.dagNodePositions[key] = {};
      return state.dagNodePositions[key];
    }

    function graphEdgesFromNeeds(nodes) {
      const nodeIds = new Set(nodes.map((node) => node.id));
      return nodes.flatMap((node) => (node.needs || []).map((need) => ({
        from: need,
        to: node.id,
        dangling: !nodeIds.has(need),
      })));
    }

    function draftToGraph(documentValue) {
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      return {
        nodes,
        edges: graphEdgesFromNeeds(nodes),
        entrypoint: documentValue?.spec?.entrypoint || '',
      };
    }

    function dependentsByNode(nodes) {
      const dependents = Object.fromEntries(nodes.map((node) => [node.id, []]));
      nodes.forEach((node) => {
        (node.needs || []).forEach((need) => {
          if (!dependents[need]) dependents[need] = [];
          dependents[need].push(node.id);
        });
      });
      return dependents;
    }

    function graphShapeWarnings(nodes) {
      const dependents = dependentsByNode(nodes);
      const branching = Object.entries(dependents)
        .filter(([, values]) => values.length > 1)
        .map(([nodeId]) => nodeId);
      const fanIn = nodes.filter((node) => (node.needs || []).length > 1).map((node) => node.id);
      return { branching, fanIn };
    }

    function setNodeNeeds(documentValue, nodeId, needs) {
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const node = nodes.find((item) => item.id === nodeId);
      if (!node) return false;
      node.needs = [...new Set((needs || []).filter((need) => need && need !== nodeId))];
      return true;
    }

    function wouldCreateCycle(nodes, fromId, toId) {
      const dependents = dependentsByNode(nodes);
      const stack = [toId];
      const seen = new Set();
      while (stack.length) {
        const current = stack.pop();
        if (current === fromId) return true;
        if (seen.has(current)) continue;
        seen.add(current);
        stack.push(...(dependents[current] || []));
      }
      return false;
    }

    function addGraphEdge(fromId, toId) {
      const documentValue = parseDraftDocument();
      if (!documentValue || !fromId || !toId) return;
      if (fromId === toId) {
        showMessage('不能连接节点到自身。', 'warn');
        return;
      }
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const target = nodes.find((node) => node.id === toId);
      if (!nodes.some((node) => node.id === fromId) || !target) return;
      if ((target.needs || []).includes(fromId)) {
        showMessage('该连线已存在。', 'warn');
        return;
      }
      if (wouldCreateCycle(nodes, fromId, toId)) {
        showMessage('该连线会形成环，已取消。', 'warn');
        return;
      }
      setNodeNeeds(documentValue, toId, [...(target.needs || []), fromId]);
      writeDraftDocument(documentValue);
      state.dagConnectionSourceId = null;
      state.selectedWorkflowNodeId = toId;
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function removeGraphEdge(fromId, toId) {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const target = nodes.find((node) => node.id === toId);
      if (!target) return;
      setNodeNeeds(documentValue, toId, (target.needs || []).filter((need) => need !== fromId));
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function deleteWorkflowNode(nodeId) {
      const documentValue = parseDraftDocument();
      if (!documentValue?.spec || !nodeId) return;
      const nodes = Array.isArray(documentValue.spec.nodes) ? documentValue.spec.nodes : [];
      const removedIndex = nodes.findIndex((node) => node.id === nodeId);
      if (removedIndex === -1) return;
      const dependents = dependentsByNode(nodes)[nodeId] || [];
      const message = dependents.length
        ? `删除节点 ${nodeId}？这也会移除 ${dependents.length} 条依赖引用。`
        : `删除节点 ${nodeId}？`;
      if (!window.confirm(message)) return;
      const remainingNodes = nodes.filter((node) => node.id !== nodeId);
      documentValue.spec.nodes = remainingNodes;
      remainingNodes.forEach((node) => {
        setNodeNeeds(documentValue, node.id, (node.needs || []).filter((need) => need !== nodeId));
      });
      if (documentValue.spec.entrypoint === nodeId) {
        if (remainingNodes.length) {
          documentValue.spec.entrypoint = remainingNodes[0].id;
        } else {
          delete documentValue.spec.entrypoint;
        }
      }
      delete currentDagPositions()[nodeId];
      if (state.dagConnectionSourceId === nodeId) state.dagConnectionSourceId = null;
      if (state.dagDraggingNodeId === nodeId) {
        state.dagDraggingNodeId = null;
        state.dagDragOffset = null;
      }
      if (state.selectedWorkflowNodeId === nodeId) {
        const nextNode = remainingNodes[Math.min(removedIndex, remainingNodes.length - 1)];
        state.selectedWorkflowNodeId = nextNode?.id || null;
      }
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function uniqueNodeId(baseId, nodes) {
      const existing = new Set(nodes.map((node) => node.id));
      let candidate = baseId || 'node';
      let index = 2;
      while (existing.has(candidate)) {
        candidate = `${baseId || 'node'}_${index}`;
        index += 1;
      }
      return candidate;
    }

    function createWorkflowNodeFromBuiltin(builtinKey, position = null) {
      const documentValue = parseDraftDocument();
      if (!documentValue || !builtinKey) return;
      if (!documentValue.spec || typeof documentValue.spec !== 'object') documentValue.spec = {};
      if (!Array.isArray(documentValue.spec.nodes)) documentValue.spec.nodes = [];
      const nodes = documentValue.spec.nodes;
      const baseId = builtinKey.replace(/^builtin:/, '').replace(/[^a-zA-Z0-9_-]+/g, '_') || 'node';
      const id = uniqueNodeId(baseId, nodes);
      nodes.push({ id, uses: builtinKey, needs: [] });
      if (!documentValue.spec.entrypoint) documentValue.spec.entrypoint = id;
      if (position) currentDagPositions()[id] = position;
      state.selectedWorkflowNodeId = id;
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function setWorkflowEntrypoint(nodeId) {
      const documentValue = parseDraftDocument();
      if (!documentValue?.spec || !nodeId) return;
      documentValue.spec.entrypoint = nodeId;
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function editableDraftNodes() {
      const documentValue = parseDraftDocument();
      return Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
    }

    function selectedBuiltin(key) {
      return state.builtins.find((node) => node.key === key) || null;
    }

    function schemaProperties(schema) {
      if (!schema || typeof schema !== 'object') return {};
      return schema.properties && typeof schema.properties === 'object' ? schema.properties : {};
    }

    function schemaRequired(schema) {
      return Array.isArray(schema?.required) ? schema.required : [];
    }

    async function ensureBuiltinsLoaded() {
      if (state.builtins.length) return;
      state.builtins = await api('/builtins');
    }

    async function api(path, options = {}) {
      const response = await fetch(path, {
        headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
        ...options,
      });
      const text = await response.text();
      let body = text;
      try { body = text ? JSON.parse(text) : null; } catch (_) {}
      if (!response.ok) {
        const detail = body && body.detail ? body.detail : body;
        const error = new Error(typeof detail === 'string' ? detail : formatPayload(detail));
        error.status = response.status;
        error.body = body;
        throw error;
      }
      return body;
    }

    async function requestAllowingError(path) {
      const response = await fetch(path);
      const text = await response.text();
      let body = text;
      try { body = text ? JSON.parse(text) : null; } catch (_) {}
      return { status: response.status, body };
    }

    function renderReadinessCard(name, status, detail = '', detailsHtml = '', extraClass = '') {
      const label = status || 'unknown';
      const className = ['panel status-card', extraClass].filter(Boolean).join(' ');
      return `
        <article class="${escapeHtml(className)}">
          <span class="muted">${escapeHtml(name)}</span>
          <strong class="badge ${badgeClass(label)}">${escapeHtml(label)}</strong>
          ${detail ? `<small class="muted">${escapeHtml(detail)}</small>` : ''}
          ${detailsHtml}
        </article>
      `;
    }

    function renderWorkerReadinessCard(worker) {
      const metadata = worker.metadata && typeof worker.metadata === 'object'
        ? worker.metadata
        : {};
      const rows = [
        ['Runtime', worker.name],
        ['Last heartbeat', worker.last_seen_at],
        ['Heartbeat age', worker.age_seconds === undefined ? undefined : `${worker.age_seconds}s`],
        ['Reported status', worker.reported_status],
      ].filter(([, value]) => value !== undefined && value !== null && value !== '');
      const details = rows.length ? `
        <div class="heartbeat-details">
          ${rows.map(([label, value]) => `
            <small><span class="muted">${escapeHtml(label)}:</span> ${escapeHtml(value)}</small>
          `).join('')}
        </div>
      ` : '';
      const stale = worker.status === 'stale' ? `
        <div class="callout bad"><strong>Worker heartbeat 已过期：</strong>后台自动执行可能已停摆，QUEUED / CREATED 的物化任务可能不会被消费。请检查或重启 worker/reconciler。</div>
      ` : '';
      const error = metadata.error ? `
        <div class="callout bad"><strong>Worker error:</strong> ${escapeHtml(metadata.error)}</div>
      ` : '';
      const metadataJson = Object.keys(metadata).length ? `
        <details>
          <summary>Worker metadata</summary>
          <pre>${escapeHtml(formatPayload(metadata))}</pre>
        </details>
      ` : '';
      return renderReadinessCard(
        'Worker',
        worker.status,
        worker.detail,
        `${details}${stale}${error}${metadataJson}`,
        worker.status === 'stale' ? 'degraded' : '',
      );
    }

    async function loadReadiness() {
      const health = await requestAllowingError('/health');
      const ready = await requestAllowingError('/ready');
      const readyBody = ready.body || {};
      const checks = readyBody.checks || {};
      const temporal = checks.temporal || {};
      const worker = checks.worker || {};
      state.workerStatus = worker.status || 'unknown';
      const temporalHint = temporal.status === 'unavailable'
        ? 'Temporal 不可用：可创建/查看任务，启动任务会返回受控 503。'
        : temporal.detail;
      const workerHint = worker.status === 'ok'
        ? 'Worker heartbeat 正常，任务应会被消费。'
        : worker.status === 'stale'
          ? `${worker.detail || 'Worker heartbeat 已过期'}：后台自动执行可能已停摆。`
          : worker.detail || '未检测到 worker，QUEUED 任务可能不会继续执行。';
      const cards = [
        renderReadinessCard('/health', health.body?.status || health.status),
        renderReadinessCard('/ready', readyBody.status || ready.status),
        renderReadinessCard('SQLite', checks.sqlite?.status, checks.sqlite?.detail),
        renderReadinessCard('Temporal', temporal.status, temporalHint),
        renderWorkerReadinessCard({ ...worker, detail: workerHint }),
      ];
      document.querySelector('#readiness-panel').innerHTML = cards.join('');
    }

    function renderProjects() {
      const options = state.projects.length
        ? state.projects.map((project) => `
          <option
            value="${escapeHtml(project.id)}"
            ${project.id === state.selectedProjectId ? 'selected' : ''}
          >
            ${escapeHtml(project.name)} · ${escapeHtml(project.repo_path)}
          </option>
        `).join('')
        : '<option value="">暂无项目</option>';
      document.querySelectorAll('#project-select, #task-project-select, #work-item-project-select, #task-template-project-select').forEach((select) => {
        select.innerHTML = options;
        select.disabled = !state.projects.length;
      });
      renderHumanParticipationProjectScope();
      renderWorkItemProjectScope();
      const taskSubmitButton = document.querySelector('#task-form button[type="submit"]');
      if (taskSubmitButton) taskSubmitButton.disabled = !state.selectedProjectId;
      const taskCreateButton = document.querySelector('#open-task-create-dialog');
      if (taskCreateButton) taskCreateButton.disabled = !state.selectedProjectId;
    }

    function renderProjectConfig() {
      const target = document.querySelector('#project-config');
      const project = selectedProject();
      if (!project) {
        target.innerHTML = '<p class="muted">暂无项目配置。请先创建项目。</p>';
        return;
      }
      const rows = [
        ['Project ID', project.id],
        ['名称', project.name],
        ['Repo Path', project.repo_path],
        ['默认分支', project.default_branch],
        ['描述', project.description || '未设置'],
      ];
      target.innerHTML = rows.map(([label, value]) => `
        <div class="detail-item">
          <small class="muted">${escapeHtml(label)}</small>
          <div>${escapeHtml(value)}</div>
        </div>
      `).join('');
    }

    function renderProjectResourceLocks() {
      const target = document.querySelector('#project-resource-locks');
      if (!target) return;
      if (!selectedProject()) {
        target.innerHTML = '';
        return;
      }
      const activeLocks = state.projectResourceLocks || [];
      const staleLocks = state.projectStaleResourceLocks || [];
      target.innerHTML = `
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Active Locks panel</h3>
              <p class="muted">Resource Lock 控制面：查看谁持有锁、holder task link、heartbeat 与过期时间。</p>
            </div>
            <span class="badge ${staleLocks.length ? 'warn' : 'primary-soft'}">${escapeHtml(activeLocks.length)} active · ${escapeHtml(staleLocks.length)} stale</span>
          </div>
          ${staleLocks.length ? renderResourceLocks(staleLocks, { title: 'Stale lock warning', staleWarning: true }) : '<p class="muted">暂无 stale locks。</p>'}
          ${activeLocks.length ? renderResourceLocks(activeLocks, { title: 'Active Locks' }) : '<p class="muted">当前项目暂无 active resource locks。</p>'}
        </section>
      `;
    }

    async function loadProjectResourceLocks() {
      if (!state.selectedProjectId) {
        state.projectResourceLocks = [];
        state.projectStaleResourceLocks = [];
        renderProjectResourceLocks();
        return;
      }
      const projectId = encodeURIComponent(state.selectedProjectId);
      const [activeLocks, staleLocks] = await Promise.all([
        api(`/projects/${projectId}/resource-locks/active`),
        api(`/projects/${projectId}/resource-locks/stale`),
      ]);
      state.projectResourceLocks = activeLocks || [];
      state.projectStaleResourceLocks = staleLocks || [];
      renderProjectResourceLocks();
    }

    function renderTaskProjectScope() {
      const target = document.querySelector('#task-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `当前项目：${project.name}` : '未选择项目';
    }

    function renderWorkItemProjectScope() {
      const target = document.querySelector('#work-item-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `当前项目：${project.name}` : '未选择项目';
    }

    function renderHumanParticipationProjectScope() {
      const target = document.querySelector('#human-participation-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `当前项目：${project.name}` : '未选择项目';
    }

    function renderProjectAgentPanel() {
      const statusTarget = document.querySelector('#project-agent-status');
      const configTarget = document.querySelector('#project-agent-config');
      const runsTarget = document.querySelector('#project-agent-runs');
      const stateTarget = document.querySelector('#project-agent-state');
      const backlogTarget = document.querySelector('#project-agent-backlog');
      const wakeupInput = document.querySelector('#project-agent-wakeup-seconds');
      const agent = state.projectAgent;
      if (!selectedProject()) {
        statusTarget.textContent = '未选择项目';
        configTarget.innerHTML = '<p class="muted">请先创建或选择项目。</p>';
        runsTarget.innerHTML = '';
        stateTarget.innerHTML = '';
        backlogTarget.innerHTML = '';
        if (wakeupInput) wakeupInput.value = '';
        return;
      }
      if (!agent) {
        statusTarget.textContent = '未创建';
        configTarget.innerHTML = '<p class="muted">当前项目还没有 Project Agent。点击“创建/获取 Agent”创建默认 assisted supervisor。</p>';
        if (wakeupInput) wakeupInput.value = '';
      } else {
        statusTarget.textContent = `${agent.mode} · ${agent.enabled ? 'enabled' : 'disabled'} · ${agent.state}`;
        const settings = agent.settings || {};
        const wakeupSeconds = settings.wakeup_seconds ?? 900;
        if (wakeupInput) wakeupInput.value = wakeupSeconds;
        const rows = [
          ['Agent ID', agent.id],
          ['Mode', agent.mode],
          ['Enabled', agent.enabled ? 'true' : 'false'],
          ['State', agent.state],
          ['Max concurrency', agent.max_concurrent_tasks],
          ['Daily budget', agent.daily_budget ?? '未设置'],
          ['Wake interval', `${wakeupSeconds} seconds`],
          ['Last observed', agent.last_observed_at || '未观察'],
          ['Next wakeup', agent.next_wakeup_at || '未设置'],
          ['Wake mechanism', 'signal or timer wake'],
          ['Settings', formatPayload(settings)],
        ];
        configTarget.innerHTML = rows.map(([label, value]) => `
          <div class="detail-item">
            <small class="muted">${escapeHtml(label)}</small>
            <div>${escapeHtml(value)}</div>
          </div>
        `).join('');
      }
      runsTarget.innerHTML = state.projectAgentRuns.length
        ? state.projectAgentRuns.map((run) => `
          <article class="artifact-card">
            <div class="row">
              <strong>${escapeHtml(run.trigger_type)}</strong>
              <span class="badge ${badgeClass(run.status)}">${escapeHtml(run.status)}</span>
            </div>
            <small class="muted">created ${escapeHtml(run.created_at)} · proposals ${run.proposals_created} · tasks ${run.tasks_started}</small>
            ${run.error ? `<pre>${escapeHtml(formatPayload(run.error))}</pre>` : ''}
          </article>
        `).join('')
        : '<p class="muted">暂无 project agent runs。</p>';
      stateTarget.innerHTML = state.projectAgentState.length
        ? state.projectAgentState.map((item) => `
          <article class="artifact-card">
            <strong>${escapeHtml(item.key)}</strong>
            <small class="muted">source run ${escapeHtml(item.source_run_id || '-')} · ${escapeHtml(item.updated_at)}</small>
            <pre>${escapeHtml(formatPayload(item.value || {}))}</pre>
          </article>
        `).join('')
        : '<p class="muted">暂无 durable project state。</p>';
      backlogTarget.innerHTML = state.projectAgentBacklog.length
        ? state.projectAgentBacklog.map((item) => `
          <article class="artifact-card">
            <div class="row">
              <strong>${escapeHtml(item.title)}</strong>
              <span class="badge ${badgeClass(item.status)}">${escapeHtml(item.status)}</span>
            </div>
            <small class="muted">${escapeHtml(item.source_type)} · risk ${escapeHtml(item.risk_level)} · ${escapeHtml(item.created_at)}</small>
            <p>${escapeHtml(item.description)}</p>
          </article>
        `).join('')
        : '<p class="muted">暂无 backlog proposals。</p>';
    }

    async function loadProjectAgent() {
      if (!state.selectedProjectId) {
        state.projectAgent = null;
        state.projectAgentRuns = [];
        state.projectAgentState = [];
        state.projectAgentBacklog = [];
        renderProjectAgentPanel();
        return;
      }
      try {
        state.projectAgent = await api(`/projects/${state.selectedProjectId}/agent`);
      } catch (error) {
        if (error.status !== 404) throw error;
        state.projectAgent = null;
      }
      state.projectAgentRuns = state.projectAgent
        ? await api(`/projects/${state.selectedProjectId}/agent/runs?limit=10`)
        : [];
      state.projectAgentState = state.projectAgent
        ? await api(`/projects/${state.selectedProjectId}/agent/state?limit=20`)
        : [];
      state.projectAgentBacklog = await api(`/projects/${state.selectedProjectId}/backlog-items?limit=10`);
      renderProjectAgentPanel();
    }

    async function createOrGetProjectAgent() {
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        state.projectAgent = await api(`/projects/${state.selectedProjectId}/agent`, {
          method: 'POST',
          body: JSON.stringify({
            mode: 'ASSISTED',
            enabled: true,
            max_concurrent_tasks: 1,
            settings: { wakeup_seconds: 900 },
          }),
        });
        showMessage('Project Agent 已就绪（assisted mode）。', 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 创建失败：${error.message}`, 'bad');
      }
    }

    async function startProjectAgent() {
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        const result = await api(`/projects/${state.selectedProjectId}/agent/start`, { method: 'POST' });
        const startMessage = result.status === 'ALREADY_RUNNING'
          ? `ProjectAgentWorkflow 已在运行：${result.workflow_id}`
          : `ProjectAgentWorkflow 已启动：${result.workflow_id}`;
        showMessage(startMessage, 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      }
    }

    async function wakeProjectAgent() {
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        const result = await api(`/projects/${state.selectedProjectId}/agent/wake`, {
          method: 'POST',
          body: JSON.stringify({ trigger: { type: 'manual', source: 'ui-wake' } }),
        });
        showMessage(`Project Agent 已唤醒：${result.workflow_id}`, 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent wake 失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      }
    }

    async function setProjectAgentEnabled(enabled) {
      if (!state.selectedProjectId || !state.projectAgent) return showMessage('请先创建 Project Agent。', 'warn');
      try {
        await api(`/projects/${state.selectedProjectId}/agent`, {
          method: 'PATCH',
          body: JSON.stringify({ enabled }),
        });
        showMessage(enabled ? 'Project Agent 已启用。' : 'Project Agent 已禁用。', 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 更新失败：${error.message}`, 'bad');
      }
    }

    async function updateProjectAgentWakeupSeconds(event) {
      event.preventDefault();
      if (!state.selectedProjectId || !state.projectAgent) return showMessage('请先创建 Project Agent。', 'warn');
      const input = document.querySelector('#project-agent-wakeup-seconds');
      const wakeupSeconds = Number.parseInt(input.value, 10);
      if (!Number.isFinite(wakeupSeconds) || wakeupSeconds < 60 || wakeupSeconds > 86400) {
        return showMessage('唤醒间隔必须在 60 到 86400 秒之间。', 'warn');
      }
      try {
        const settings = { ...(state.projectAgent.settings || {}), wakeup_seconds: wakeupSeconds };
        await api(`/projects/${state.selectedProjectId}/agent`, {
          method: 'PATCH',
          body: JSON.stringify({ settings }),
        });
        showMessage('Project Agent 唤醒间隔已保存。', 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 唤醒间隔保存失败：${error.message}`, 'bad');
      }
    }

    async function loadProjects() {
      state.projects = await api('/projects');
      const selectedProjectExists = state.projects.some(
        (project) => project.id === state.selectedProjectId
      );
      if (!state.selectedProjectId || !selectedProjectExists) {
        state.selectedProjectId = state.projects[0]?.id || null;
        state.selectedTaskId = null;
        state.selectedTaskWorkItemId = 'ALL';
      }
      renderProjects();
      renderProjectConfig();
      renderProjectResourceLocks();
      renderTaskProjectScope();
    }

    function renderWorkflowSelectOptions(workflows, emptyText, { selectedKey = null, groupByMode = false } = {}) {
      if (!workflows.length) return `<option value="">${escapeHtml(emptyText)}</option>`;
      const groupedOptions = (groupLabel, groupWorkflows) => {
        const optionHtml = groupWorkflows.map((workflow) => {
          const key = workflowKey(workflow.id, workflow.version);
          const selected = key === selectedKey ? 'selected' : '';
          return `
            <option value="${escapeHtml(key)}" ${selected}>
              ${escapeHtml(workflowLabel(workflow))}
            </option>
          `;
        }).join('');
        return `<optgroup label="${escapeHtml(groupLabel)}">${optionHtml}</optgroup>`;
      };
      if (groupByMode) {
        return ['single', 'pipeline'].map((mode) => {
          const modeWorkflows = workflows.filter((workflow) => workflowExecutionMode(workflow) === mode);
          return modeWorkflows.length
            ? groupedOptions(workflowExecutionModeLabel(mode), modeWorkflows)
            : '';
        }).join('');
      }
      return [...new Set(workflows.map(workflowCategory))]
        .sort((a, b) => a.localeCompare(b))
        .map((category) => {
          const categoryWorkflows = workflows.filter((workflow) => workflowCategory(workflow) === category);
          return groupedOptions(category, categoryWorkflows);
        }).join('');
    }

    function renderTaskWorkflowSelectors() {
      const singleSelect = document.querySelector('#task-workflow-select');
      if (singleSelect) {
        singleSelect.innerHTML = renderWorkflowSelectOptions(
          taskWorkflowOptionsForMode('single'),
          '暂无单 Workflow',
        );
      }
      const pipelineOptions = renderWorkflowSelectOptions(
        taskWorkflowOptionsForMode('pipeline'),
        '暂无多 Workflow',
      );
      document.querySelectorAll('[data-task-pipeline-stage]').forEach((select) => {
        select.innerHTML = pipelineOptions;
      });
      const pipelineDefaults = pipelineStageWorkflows();
      document.querySelectorAll('[data-task-pipeline-stage]').forEach((select, index) => {
        const defaultWorkflow = pipelineDefaults[index];
        if (defaultWorkflow) select.value = workflowKey(defaultWorkflow.id, defaultWorkflow.version);
      });
    }

    function selectedTaskTemplate() {
      return state.taskTemplates.find((template) => template.id === state.selectedTaskTemplateId) || null;
    }

    function renderTaskTemplateWorkflowSelectors() {
      const singleSelect = document.querySelector('#task-template-workflow-select');
      if (singleSelect) {
        singleSelect.innerHTML = renderWorkflowSelectOptions(
          taskWorkflowOptionsForMode('single'),
          '暂无单 Workflow',
        );
      }
      const pipelineOptions = renderWorkflowSelectOptions(
        taskWorkflowOptionsForMode('pipeline'),
        '暂无多 Workflow',
      );
      document.querySelectorAll('[data-task-template-pipeline-stage]').forEach((select) => {
        select.innerHTML = pipelineOptions;
      });
      const pipelineDefaults = pipelineStageWorkflows();
      document.querySelectorAll('[data-task-template-pipeline-stage]').forEach((select, index) => {
        const defaultWorkflow = pipelineDefaults[index];
        if (defaultWorkflow) select.value = workflowKey(defaultWorkflow.id, defaultWorkflow.version);
      });
    }

    function renderTaskTemplateQuickCreate() {
      const select = document.querySelector('#task-template-quick-select');
      const hint = document.querySelector('#task-template-quick-hint');
      if (!select || !hint) return;
      const enabledTemplates = state.taskTemplates.filter((template) => template.enabled);
      select.innerHTML = enabledTemplates.length
        ? enabledTemplates.map((template) => `
          <option value="${escapeHtml(template.id)}">
            ${escapeHtml(template.name)} · ${escapeHtml(template.execution_mode)}
          </option>
        `).join('')
        : '<option value="">暂无可用模板</option>';
      select.disabled = !enabledTemplates.length;
      hint.textContent = enabledTemplates.length
        ? `已加载 ${enabledTemplates.length} 个启用模板`
        : '当前项目暂无启用模板';
      const submitButton = document.querySelector('#task-template-quick-form button[type="submit"]');
      if (submitButton) submitButton.disabled = !enabledTemplates.length;
    }

    function renderTaskTemplateProjectScope() {
      const target = document.querySelector('#task-template-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `${project.name} · ${project.repo_path}` : '未选择项目';
    }

    function renderTaskTemplateList() {
      renderTaskTemplateProjectScope();
      renderTaskTemplateQuickCreate();
      const target = document.querySelector('#task-template-list');
      if (!target) return;
      target.innerHTML = state.taskTemplates.length
        ? state.taskTemplates.map((template) => `
          <article class="artifact-card ${template.id === state.selectedTaskTemplateId ? 'selected' : ''}">
            <div class="row">
              <strong>${escapeHtml(template.name)}</strong>
              <span class="badge ${template.enabled ? 'ok' : 'neutral'}">${template.enabled ? 'ENABLED' : 'DISABLED'}</span>
            </div>
            <small class="muted">${escapeHtml(template.execution_mode)} · ${escapeHtml(template.workflow_id || `${template.pipeline_steps?.length || 0} steps`)}</small>
            ${template.description ? `<p>${escapeHtml(template.description)}</p>` : ''}
            <button type="button" class="secondary" data-task-template-select="${escapeHtml(template.id)}">编辑</button>
          </article>
        `).join('')
        : '<p class="muted">当前项目暂无任务模板。</p>';
      target.querySelectorAll('[data-task-template-select]').forEach((button) => {
        button.addEventListener('click', () => selectTaskTemplate(button.dataset.taskTemplateSelect));
      });
    }

    function resetTaskTemplateForm() {
      state.selectedTaskTemplateId = null;
      const form = document.querySelector('#task-template-form');
      if (form) form.reset();
      const title = document.querySelector('#task-template-form-title');
      if (title) title.textContent = '创建模板';
      const titleTemplate = document.querySelector('#task-template-title-template');
      if (titleTemplate) titleTemplate.value = '{description_first_line}';
      const enabled = document.querySelector('#task-template-enabled');
      if (enabled) enabled.checked = true;
      const deleteButton = document.querySelector('#delete-task-template-button');
      if (deleteButton) deleteButton.disabled = true;
      renderTaskTemplateExecutionMode();
      renderTaskTemplateList();
    }

    function selectTaskTemplate(templateId) {
      const template = state.taskTemplates.find((item) => item.id === templateId);
      if (!template) return;
      state.selectedTaskTemplateId = template.id;
      document.querySelector('#task-template-form-title').textContent = `编辑模板：${template.name}`;
      document.querySelector('#task-template-name').value = template.name || '';
      document.querySelector('#task-template-description').value = template.description || '';
      document.querySelector('#task-template-title-template').value = template.title_template || '{description_first_line}';
      document.querySelector('#task-template-enabled').checked = Boolean(template.enabled);
      const mode = template.execution_mode === 'pipeline' ? 'pipeline' : 'single';
      document.querySelector('#task-template-execution-mode').value = mode;
      renderTaskTemplateExecutionMode();
      if (mode === 'single' && template.workflow_id) {
        const version = template.workflow_version || (state.workflows.find((workflow) => workflow.id === template.workflow_id)?.version);
        document.querySelector('#task-template-workflow-select').value = workflowKey(template.workflow_id, version);
      }
      if (mode === 'pipeline') {
        const steps = template.pipeline_steps || [];
        document.querySelectorAll('[data-task-template-pipeline-stage]').forEach((select, index) => {
          const step = steps[index];
          if (step) select.value = workflowKey(step.workflow_id, step.workflow_version);
        });
      }
      const deleteButton = document.querySelector('#delete-task-template-button');
      if (deleteButton) deleteButton.disabled = false;
      renderTaskTemplateList();
    }

    function renderTaskTemplateExecutionMode() {
      const mode = document.querySelector('#task-template-execution-mode')?.value || 'single';
      const singleFields = document.querySelector('#task-template-single-workflow-fields');
      const pipelineFields = document.querySelector('#task-template-pipeline-workflow-fields');
      if (singleFields) singleFields.hidden = mode !== 'single';
      if (pipelineFields) pipelineFields.hidden = mode !== 'pipeline';
    }

    function renderWorkflowSelectors() {
      const workflows = sortedWorkflows();
      const options = renderWorkflowSelectOptions(
        workflows,
        '暂无 Workflow',
        { selectedKey: state.selectedWorkflowKey },
      );
      document.querySelector('#workflow-select').innerHTML = options;
      renderTaskWorkflowSelectors();
      renderTaskTemplateWorkflowSelectors();
    }

    function workflowVersionSummary(workflow) {
      const versions = state.workflows.filter((item) => item.id === workflow.id);
      const active = versions.find((item) => item.is_active);
      return {
        count: versions.length,
        activeLabel: active ? `${active.id}@${active.version}` : '无 active 版本',
      };
    }

    function renderWorkflowList() {
      const countTarget = document.querySelector('#workflow-count');
      const listTarget = document.querySelector('#workflow-list');
      renderWorkflowFilters();
      const workflows = filteredWorkflows();
      countTarget.textContent = `${workflows.length}/${state.workflows.length} workflows`;
      if (!state.workflows.length) {
        listTarget.innerHTML = '<p class="muted">暂无 Workflow。</p>';
        return;
      }
      if (!workflows.length) {
        listTarget.innerHTML = '<p class="muted">没有匹配当前筛选条件的 Workflow。</p>';
        return;
      }
      state.workflowPage = clampPage(state.workflowPage, workflows.length);
      const pageWorkflows = pageSlice(workflows, state.workflowPage);
      const rows = pageWorkflows.map((workflow) => {
        const key = workflowKey(workflow.id, workflow.version);
        const selected = key === state.selectedWorkflowKey ? 'selected' : '';
        const activeStatus = workflow.is_active ? 'SUCCEEDED' : 'PENDING';
        const activeLabel = workflow.is_active ? 'active' : 'inactive';
        const pinned = workflowPinned(workflow);
        const versionSummary = workflowVersionSummary(workflow);
        return `
          <tr class="${selected}" data-workflow-card-key="${escapeHtml(key)}">
            <td class="workflow-table-main">
              <strong class="workflow-table-title">${escapeHtml(workflow.name)}</strong>
              <div class="workflow-table-key">${escapeHtml(workflow.id)}@${escapeHtml(workflow.version)}</div>
            </td>
            <td class="workflow-table-compact"><span class="badge neutral">${escapeHtml(workflowCategory(workflow))}</span></td>
            <td class="workflow-table-pin">
              <button type="button" class="secondary" data-workflow-pin="${escapeHtml(key)}"
                aria-label="${pinned ? '取消置顶' : '置顶'} ${escapeHtml(workflow.name)}">
                ${pinned ? '★ 已置顶' : '☆ 置顶'}
              </button>
            </td>
            <td class="workflow-table-description"><span class="workflow-table-clamp">${escapeHtml(workflow.description || '未设置描述')}</span></td>
            <td class="workflow-table-compact">
              <span class="badge ${badgeClass(activeStatus)}">${escapeHtml(activeLabel)}</span>
            </td>
            <td class="workflow-table-tiny">${escapeHtml(versionSummary.count)}</td>
            <td class="workflow-table-compact"><span class="workflow-table-key">${escapeHtml(versionSummary.activeLabel)}</span></td>
            <td class="workflow-table-time">${escapeHtml(workflow.updated_at)}</td>
            <td class="workflow-table-actions-cell">
              <div class="workflow-definition-actions">
                <button type="button" data-workflow-view="${escapeHtml(key)}">查看</button>
                <button type="button" class="secondary"
                  data-workflow-edit="${escapeHtml(key)}">编辑</button>
                <button type="button" class="secondary"
                  data-workflow-group="${escapeHtml(key)}">工作流分组</button>
                <button type="button" class="secondary"
                  data-workflow-copy="${escapeHtml(key)}">复制</button>
                ${workflow.can_delete ? `
                  <button type="button" class="secondary danger"
                    data-workflow-delete="${escapeHtml(workflow.id)}">删除</button>
                ` : ''}
              </div>
            </td>
          </tr>
        `;
      }).join('');
      listTarget.innerHTML = `
        <table class="workflow-definition-table workflow-definition-table--workflows">
          <thead>
            <tr>
              <th class="workflow-table-main">Workflow</th>
              <th class="workflow-table-compact">Category</th>
              <th class="workflow-table-pin">Pinned</th>
              <th class="workflow-table-description">Description</th>
              <th class="workflow-table-compact">Status</th>
              <th class="workflow-table-tiny">Versions</th>
              <th class="workflow-table-compact">Active</th>
              <th class="workflow-table-time">Updated</th>
              <th class="workflow-table-actions-cell">Actions</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
        ${renderPaginationControls('workflow', state.workflowPage, workflows.length)}
      `;
      listTarget.querySelectorAll('[data-workflow-pin]').forEach((button) => {
        button.addEventListener('click', () => toggleWorkflowPinned(button.dataset.workflowPin));
      });
      listTarget.querySelectorAll('[data-workflow-view]').forEach((button) => {
        button.addEventListener('click', () => navigateWorkflowView(button.dataset.workflowView));
      });
      listTarget.querySelectorAll('[data-workflow-edit]').forEach((button) => {
        button.addEventListener('click', () => navigateWorkflowEdit(button.dataset.workflowEdit));
      });
      listTarget.querySelectorAll('[data-workflow-group]').forEach((button) => {
        button.addEventListener('click', () => openWorkflowGroupDialog(button.dataset.workflowGroup));
      });
      listTarget.querySelectorAll('[data-workflow-copy]').forEach((button) => {
        button.addEventListener('click', () => copyWorkflow(button.dataset.workflowCopy));
      });
      listTarget.querySelectorAll('[data-workflow-delete]').forEach((button) => {
        button.addEventListener('click', () => deleteWorkflow(button.dataset.workflowDelete));
      });
      listTarget.querySelectorAll('[data-workflow-page]').forEach((button) => {
        button.addEventListener('click', () => {
          const totalPages = totalPagesFor(workflows.length);
          if (button.dataset.workflowPage === 'previous') {
            state.workflowPage = clampPage(state.workflowPage - 1, workflows.length);
          } else if (button.dataset.workflowPage === 'next') {
            state.workflowPage = Math.min(state.workflowPage + 1, totalPages);
          }
          renderWorkflowList();
        });
      });
    }

    async function updateWorkflowDisplay(key, payload) {
      const workflow = workflowSummaryByKey(key);
      if (!workflow) throw new Error('Workflow not found');
      const updated = await api(
        `/workflows/${encodeURIComponent(workflow.id)}/versions/${encodeURIComponent(workflow.version)}/display`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      );
      const index = state.workflows.findIndex(
        (item) => workflowKey(item.id, item.version) === key
      );
      if (index >= 0) state.workflows[index] = updated;
      state.workflowDetailsByKey[key] = updated;
      renderWorkflowSelectors();
      renderWorkflowList();
      return updated;
    }

    async function toggleWorkflowPinned(key) {
      const workflow = workflowSummaryByKey(key);
      if (!workflow) return;
      try {
        const updated = await updateWorkflowDisplay(key, { pinned: !workflowPinned(workflow) });
        showMessage(updated.pinned ? 'Workflow 已置顶。' : 'Workflow 已取消置顶。', 'ok');
      } catch (error) {
        showMessage(`更新置顶状态失败：${error.message}`, 'bad');
      }
    }

    async function getWorkflowDetail(id, version, { force = false } = {}) {
      const key = workflowKey(id, version);
      if (force || !state.workflowDetailsByKey[key]) {
        state.workflowDetailsByKey[key] = await api(
          `/workflows/${encodeURIComponent(id)}/versions/${encodeURIComponent(version)}`
        );
      }
      return state.workflowDetailsByKey[key];
    }

    function invalidateWorkflowDetails(workflowId = null) {
      Object.keys(state.workflowDetailsByKey).forEach((key) => {
        if (!workflowId || parseWorkflowKey(key).id === workflowId) {
          delete state.workflowDetailsByKey[key];
        }
      });
    }

    function setWorkflowEditorLoading(isLoading, message = '') {
      const textarea = document.querySelector('#workflow-draft-text');
      const result = document.querySelector('#workflow-draft-result');
      const controls = [
        document.querySelector('#save-draft-button'),
        document.querySelector('#validate-draft-button'),
        document.querySelector('#publish-draft-button'),
      ];
      textarea.disabled = isLoading;
      controls.forEach((control) => { control.disabled = isLoading; });
      if (isLoading) {
        state.loadedEditableWorkflowId = null;
        textarea.value = '';
        result.innerHTML = message ? `<p class="muted">${escapeHtml(message)}</p>` : '';
      }
    }

    async function getEditableWorkflow(id) {
      state.editableWorkflow = await api(`/workflows/${encodeURIComponent(id)}`);
      return state.editableWorkflow;
    }

    function renderWorkflowNodeList(definition) {
      const documentValue = definition?.normalized_json || {};
      const nodes = documentValue?.spec?.nodes || [];
      if (!nodes.length) return '<p class="muted">该 Workflow 没有节点。</p>';
      return `
        <div class="workflow-phase-groups">
          ${nodesByPhase(documentValue, nodes).map((group) => `
            <section class="workflow-phase-node-group ${group.phase ? '' : 'unassigned'}">
              <div class="row">
                <div>
                  <h4>${escapeHtml(group.phase ? phaseLabel(group.phase) : '未分配')}</h4>
                  ${group.phase?.description ? `<p class="muted">${escapeHtml(group.phase.description)}</p>` : ''}
                </div>
                <span class="badge primary-soft">${escapeHtml(group.nodes.length)} nodes</span>
              </div>
              <div class="workflow-node-list">
                ${group.nodes.map((node) => `
                  <article class="node-card">
                    <div class="row">
                      <strong>${escapeHtml(node.id)}</strong>
                      <span class="badge primary-soft">${escapeHtml(node.uses)}</span>
                      ${phaseBadgeHtml(documentValue, node)}
                    </div>
                    <small class="muted">
                      needs: ${escapeHtml((node.needs || []).join(', ') || '-')}
                    </small>
                    <details>
                      <summary>节点配置</summary>
                      <pre>${escapeHtml(formatPayload(nodeConfig(node)))}</pre>
                    </details>
                  </article>
                `).join('')}
              </div>
            </section>
          `).join('')}
        </div>
      `;
    }

    function renderDraftValidation(targetSelector, result) {
      const target = document.querySelector(targetSelector);
      if (!result) {
        target.innerHTML = '';
        return;
      }
      if (result.valid) {
        target.innerHTML = `
          <div class="callout ok">
            <strong>Workflow 有效</strong>
            <div class="detail-grid">
              <div class="detail-item">
                <small class="muted">Workflow ID</small><div>${escapeHtml(result.workflow_id)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Version</small>
                <div>${escapeHtml(result.workflow_version)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Name</small><div>${escapeHtml(result.name)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">SHA256</small><div>${escapeHtml(result.sha256)}</div>
              </div>
            </div>
          </div>
        `;
        return;
      }
      const errors = result.errors || ['Workflow 校验失败。'];
      target.innerHTML = `
        <div class="callout bad">
          <strong>Workflow 无效</strong>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        </div>
      `;
    }

    function renderWorkflowDraftEditor(editable, fallbackDefinition) {
      const textarea = document.querySelector('#workflow-draft-text');
      const draft = editable?.draft;
      const fallbackJson = fallbackDefinition?.normalized_json
        ? JSON.stringify(fallbackDefinition.normalized_json, null, 2)
        : '';
      textarea.value = draft?.yaml_text || fallbackJson || fallbackDefinition?.yaml_text || '';
      state.loadedEditableWorkflowId = editable?.id || fallbackDefinition?.id || null;
      state.workflowEditDefinition = fallbackDefinition || null;
      setWorkflowEditorLoading(false);
      const statusText = draft
        ? `Draft updated: ${draft.updated_at}`
        : '未保存 draft；编辑器加载当前 active/version JSON，保存时仍走 YAML/JSON draft API。';
      document.querySelector('#workflow-draft-result').innerHTML = `
        <div class="callout">
          <strong>Draft 状态</strong>
          <p>${escapeHtml(statusText)}</p>
        </div>
      `;
      renderWorkflowTitleEditor(fallbackDefinition);
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
      renderWorkflowDagEditor();
    }

    function resolveSchemaReference(schema, rootSchema) {
      if (!schema || typeof schema !== 'object' || !schema.$ref) return schema;
      const prefix = '#/$defs/';
      if (!schema.$ref.startsWith(prefix)) return schema;
      return rootSchema?.$defs?.[schema.$ref.slice(prefix.length)] || schema;
    }

    function normalizeFieldSchema(schema, rootSchema) {
      const resolved = resolveSchemaReference(schema, rootSchema);
      if (!resolved || typeof resolved !== 'object') return {};
      const nullable = Array.isArray(resolved.anyOf)
        ? resolved.anyOf.find((item) => item && item.type !== 'null')
        : null;
      if (!nullable) return resolved;
      return {
        ...resolveSchemaReference(nullable, rootSchema),
        title: resolved.title || nullable.title,
        description: resolved.description || nullable.description,
        default: resolved.default,
      };
    }

    function valueAtPath(value, path) {
      return path.reduce((current, part) => (isObject(current) ? current[part] : undefined), value);
    }

    function setValueAtPath(target, path, value) {
      let cursor = target;
      path.slice(0, -1).forEach((part) => {
        if (!isObject(cursor[part])) cursor[part] = {};
        cursor = cursor[part];
      });
      cursor[path[path.length - 1]] = value;
    }

    function defaultValueForSchema(schema, rootSchema) {
      const normalized = normalizeFieldSchema(schema, rootSchema);
      if ('default' in normalized) return normalized.default;
      if ('const' in normalized) return normalized.const;
      if (normalized.type === 'object') return {};
      if (normalized.type === 'array') return [];
      if (normalized.type === 'boolean') return false;
      return '';
    }

    function fieldDomId(path) {
      return `node-config-${path.join('-').replace(/[^a-zA-Z0-9_-]/g, '-')}`;
    }

    function renderSchemaField(name, schema, rootSchema, path, value, requiredFields) {
      const normalized = normalizeFieldSchema(schema, rootSchema);
      const label = normalized.title || name;
      const description = normalized.description || '';
      const required = requiredFields.includes(name);
      const currentValue = value === undefined
        ? defaultValueForSchema(normalized, rootSchema)
        : value;
      const domId = fieldDomId(path);
      const pathValue = escapeHtml(path.join('.'));
      const requiredMark = required ? '<span class="node-config-required">*</span>' : '';
      const help = description ? `<small class="muted">${escapeHtml(description)}</small>` : '';
      const common = `data-config-path="${pathValue}" data-config-required="${required}"`;

      if (normalized.type === 'object' || normalized.properties) {
        const properties = schemaProperties(normalized);
        const nestedRequired = schemaRequired(normalized);
        const nestedValue = isObject(currentValue) ? currentValue : {};
        const fields = Object.entries(properties).map(([childName, childSchema]) => (
          renderSchemaField(
            childName,
            childSchema,
            rootSchema,
            [...path, childName],
            nestedValue[childName],
            nestedRequired,
          )
        )).join('');
        return `
          <fieldset class="node-config-nested">
            <legend>${escapeHtml(label)} ${requiredMark}</legend>
            ${help}
            ${fields || '<p class="muted">该对象没有可配置字段。</p>'}
          </fieldset>
        `;
      }

      if (Array.isArray(normalized.enum)) {
        const blank = required ? '' : '<option value="">未设置</option>';
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <select id="${domId}" ${common} data-config-kind="string">
              ${blank}
              ${normalized.enum.map((item) => `
                <option value="${escapeHtml(item)}" ${item === currentValue ? 'selected' : ''}>
                  ${escapeHtml(item)}
                </option>
              `).join('')}
            </select>
            ${help}
          </label>
        `;
      }

      if ('const' in normalized) {
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <input id="${domId}" value="${escapeHtml(normalized.const)}" ${common}
              data-config-kind="const" readonly>
            ${help}
          </label>
        `;
      }

      if (normalized.type === 'boolean') {
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <input id="${domId}" type="checkbox" ${common} data-config-kind="boolean"
              ${currentValue === true ? 'checked' : ''}>
            ${help}
          </label>
        `;
      }

      if (normalized.type === 'integer' || normalized.type === 'number') {
        const step = normalized.type === 'integer' ? '1' : 'any';
        const numberAttrs = [];
        if (normalized.minimum !== undefined) numberAttrs.push(`min="${escapeHtml(normalized.minimum)}"`);
        if (normalized.maximum !== undefined) numberAttrs.push(`max="${escapeHtml(normalized.maximum)}"`);
        if (normalized.exclusiveMinimum !== undefined && normalized.minimum === undefined) {
          const minValue = normalized.type === 'integer'
            ? Number(normalized.exclusiveMinimum) + 1
            : normalized.exclusiveMinimum;
          numberAttrs.push(`min="${escapeHtml(minValue)}"`);
        }
        if (normalized.exclusiveMaximum !== undefined && normalized.maximum === undefined) {
          const maxValue = normalized.type === 'integer'
            ? Number(normalized.exclusiveMaximum) - 1
            : normalized.exclusiveMaximum;
          numberAttrs.push(`max="${escapeHtml(maxValue)}"`);
        }
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <input id="${domId}" type="number" step="${step}" ${numberAttrs.join(' ')} value="${escapeHtml(currentValue)}"
              ${common} data-config-kind="${escapeHtml(normalized.type)}">
            ${help}
          </label>
        `;
      }

      if (normalized.type === 'array') {
        const itemSchema = normalizeFieldSchema(normalized.items || {}, rootSchema);
        const complexItems = (
          itemSchema.type === 'object' || itemSchema.properties || itemSchema.$ref
        );
        const serialized = complexItems
          ? JSON.stringify(currentValue || [], null, 2)
          : (Array.isArray(currentValue) ? currentValue.join('\\n') : '');
        const hint = complexItems ? '请输入 JSON 数组。' : '每行一个数组元素。';
        const arrayControl = [
          `<textarea id="${domId}" ${common}`,
          ` data-config-kind="${complexItems ? 'json' : 'array'}">`,
          escapeHtml(serialized),
          '</textarea>',
        ].join('');
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            ${arrayControl}
            <small class="muted">${escapeHtml(hint)}</small>
            ${help}
          </label>
        `;
      }

      const longText = String(currentValue || '').length > 80;
      const control = longText
        ? [
          `<textarea id="${domId}" ${common} data-config-kind="string">`,
          escapeHtml(currentValue),
          '</textarea>',
        ].join('')
        : `<input id="${domId}" value="${escapeHtml(currentValue)}" ${common}
            data-config-kind="string">`;
      return `
        <label class="node-config-field" for="${domId}">
          <span>${escapeHtml(label)} ${requiredMark}</span>
          ${control}
          ${help}
        </label>
      `;
    }

    function readConfigValue(control) {
      const kind = control.dataset.configKind;
      if (kind === 'boolean') return control.checked;
      if (kind === 'integer') {
        return control.value.trim() ? Number.parseInt(control.value, 10) : undefined;
      }
      if (kind === 'number') {
        return control.value.trim() ? Number.parseFloat(control.value) : undefined;
      }
      if (kind === 'array') {
        return control.value.split('\\n').map((item) => item.trim()).filter(Boolean);
      }
      if (kind === 'json') return control.value.trim() ? JSON.parse(control.value) : undefined;
      if (kind === 'const') return control.value;
      return control.value.trim() ? control.value : undefined;
    }

    function readConfigFromForm(container) {
      const config = {};
      const errors = [];
      container.querySelectorAll('[data-config-path]').forEach((control) => {
        try {
          const value = readConfigValue(control);
          const required = control.dataset.configRequired === 'true';
          if (value === undefined || (Array.isArray(value) && !value.length && !required)) return;
          if (value === undefined && required) return;
          setValueAtPath(config, control.dataset.configPath.split('.'), value);
        } catch (error) {
          errors.push(`${control.dataset.configPath}: ${error.message}`);
        }
      });
      return { config, errors };
    }

    function dagLayout(nodes, entrypoint) {
      const nodeIds = new Set(nodes.map((node) => node.id));
      const dependents = dependentsByNode(nodes);
      const indegree = Object.fromEntries(nodes.map((node) => [node.id, 0]));
      nodes.forEach((node) => {
        (node.needs || []).forEach((need) => {
          if (nodeIds.has(need)) indegree[node.id] += 1;
        });
      });
      const roots = nodes.filter((node) => indegree[node.id] === 0).map((node) => node.id);
      const orderedRoots = [entrypoint, ...roots].filter((id, index, values) => (
        id && nodeIds.has(id) && values.indexOf(id) === index
      ));
      const layerById = {};
      const queue = orderedRoots.map((id) => [id, 0]);
      nodes.forEach((node) => {
        if (!orderedRoots.includes(node.id)) queue.push([node.id, 0]);
      });
      while (queue.length) {
        const [nodeId, layer] = queue.shift();
        if (layerById[nodeId] !== undefined && layerById[nodeId] >= layer) continue;
        layerById[nodeId] = layer;
        (dependents[nodeId] || []).forEach((dependent) => queue.push([dependent, layer + 1]));
      }
      const layers = {};
      nodes.forEach((node, index) => {
        const layer = layerById[node.id] ?? index;
        if (!layers[layer]) layers[layer] = [];
        layers[layer].push(node.id);
      });
      const positions = {};
      Object.entries(layers).forEach(([layerText, ids]) => {
        const layer = Number.parseInt(layerText, 10);
        ids.forEach((id, index) => {
          positions[id] = { x: 36 + layer * 300, y: 36 + index * 150 };
        });
      });
      return positions;
    }

    function ensureDagNodePositions(documentValue) {
      const { nodes, entrypoint } = draftToGraph(documentValue);
      const stored = currentDagPositions();
      const defaults = dagLayout(nodes, entrypoint);
      const nodeIds = new Set(nodes.map((node) => node.id));
      Object.keys(stored).forEach((nodeId) => {
        if (!nodeIds.has(nodeId)) delete stored[nodeId];
      });
      nodes.forEach((node) => {
        if (!stored[node.id]) stored[node.id] = defaults[node.id] || { x: 36, y: 36 };
      });
      return stored;
    }

    function renderWorkflowNodeLibrary() {
      const target = document.querySelector('#workflow-node-library');
      if (!target) return;
      const filter = state.dagLibraryFilter.trim().toLowerCase();
      const nodes = state.builtins.filter((builtin) => [
        builtin.key,
        builtin.title,
        builtin.description,
        builtin.category,
        builtin.stage,
      ].filter(Boolean).join(' ').toLowerCase().includes(filter));
      target.innerHTML = nodes.length ? nodes.map((builtin) => `
        <button type="button" class="workflow-library-card" draggable="true"
          data-builtin-key="${escapeHtml(builtin.key)}">
          <strong>${escapeHtml(builtin.title || builtin.key)}</strong>
          <span class="badge primary-soft">${escapeHtml(builtin.stage)}</span>
          <small class="muted">${escapeHtml(builtin.key)}</small>
          <small class="muted">${escapeHtml(builtin.description || 'No description')}</small>
          <span>Add</span>
        </button>
      `).join('') : '<p class="muted">没有匹配的 builtin 节点。</p>';
      target.querySelectorAll('[data-builtin-key]').forEach((card) => {
        card.addEventListener('dragstart', (event) => {
          event.dataTransfer.setData('application/x-builtin-node-key', card.dataset.builtinKey);
          event.dataTransfer.effectAllowed = 'copy';
        });
        card.addEventListener('click', () => {
          createWorkflowNodeFromBuiltin(card.dataset.builtinKey, nextNodeDropPosition());
        });
      });
    }

    function nextNodeDropPosition() {
      const documentValue = parseDraftDocument();
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      return { x: 36 + Math.max(0, nodes.length) * 36, y: 36 + Math.max(0, nodes.length) * 24 };
    }

    function canvasPointFromEvent(event) {
      const canvas = document.querySelector('#workflow-dag-canvas');
      const rect = canvas.getBoundingClientRect();
      return {
        x: Math.max(12, event.clientX - rect.left + canvas.scrollLeft - 95),
        y: Math.max(12, event.clientY - rect.top + canvas.scrollTop - 43),
      };
    }

    function renderDagInspector(documentValue, selectedNode) {
      const target = document.querySelector('#workflow-node-dag-inspector');
      if (!target) return;
      if (!documentValue || !selectedNode) {
        target.innerHTML = '<p class="muted">请选择一个 DAG 节点。</p>';
        return;
      }
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const dependents = dependentsByNode(nodes)[selectedNode.id] || [];
      const needs = selectedNode.needs || [];
      const builtin = selectedBuiltin(selectedNode.uses);
      target.innerHTML = `
        <div class="detail-item">
          <small class="muted">Node ID</small>
          <div>${escapeHtml(selectedNode.id)}</div>
        </div>
        <div class="detail-item">
          <small class="muted">Entrypoint</small>
          <div>
            ${documentValue.spec?.entrypoint === selectedNode.id
              ? '<span class="badge ok">entrypoint</span>'
              : `<button type="button" class="secondary workflow-dependency-button"
                  data-entrypoint-node="${escapeHtml(selectedNode.id)}">Set as entrypoint</button>`}
          </div>
        </div>
        <div class="detail-item">
          <small class="muted">Phase</small>
          <div>
            <select data-node-phase-select="${escapeHtml(selectedNode.id)}">
              ${phaseOptionsHtml(documentValue, selectedNode.phase || '')}
            </select>
          </div>
        </div>
        <div class="detail-item">
          <small class="muted">Incoming needs</small>
          <div class="node-dependency-list">
            ${needs.length ? needs.map((need) => `
              <button type="button" class="secondary workflow-dependency-button"
                data-remove-need-from="${escapeHtml(need)}"
                data-remove-need-to="${escapeHtml(selectedNode.id)}">${escapeHtml(need)} ×</button>
            `).join('') : '<span class="muted">无</span>'}
          </div>
        </div>
        <div class="detail-item">
          <small class="muted">Outgoing dependents</small>
          <div>${escapeHtml(dependents.join(', ') || '无')}</div>
        </div>
        <div class="detail-item">
          <small class="muted">Permissions</small>
          <div>${renderPermissionHints(selectedNode, builtin)}</div>
        </div>
        <div class="detail-item">
          <small class="muted">Danger zone</small>
          <button type="button" class="secondary danger workflow-dependency-button"
            data-delete-dag-node="${escapeHtml(selectedNode.id)}">Delete node</button>
        </div>
      `;
      target.querySelectorAll('[data-node-phase-select]').forEach((select) => {
        select.addEventListener('change', () => {
          setWorkflowNodePhase(select.dataset.nodePhaseSelect, select.value);
        });
      });
      target.querySelectorAll('[data-entrypoint-node]').forEach((button) => {
        button.addEventListener('click', () => {
          setWorkflowEntrypoint(button.dataset.entrypointNode);
        });
      });
      target.querySelectorAll('[data-remove-need-from]').forEach((button) => {
        button.addEventListener('click', () => {
          removeGraphEdge(button.dataset.removeNeedFrom, button.dataset.removeNeedTo);
        });
      });
      target.querySelectorAll('[data-delete-dag-node]').forEach((button) => {
        button.addEventListener('click', () => {
          deleteWorkflowNode(button.dataset.deleteDagNode);
        });
      });
    }

    function renderWorkflowDagEditor() {
      renderWorkflowNodeLibrary();
      const canvas = document.querySelector('#workflow-dag-canvas');
      const nodesTarget = document.querySelector('#workflow-dag-nodes');
      const edgesTarget = document.querySelector('#workflow-dag-edges');
      const status = document.querySelector('#workflow-dag-status');
      const message = document.querySelector('#workflow-dag-message');
      if (!canvas || !nodesTarget || !edgesTarget) return;
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        status.textContent = 'JSON required';
        message.innerHTML = [
          '<span class="workflow-dag-warning">',
          '当前草稿不是 JSON，无法进行可视化 DAG 编辑。',
          '</span>',
        ].join('');
        nodesTarget.innerHTML = '<p class="muted">请先加载或保存 JSON draft。</p>';
        edgesTarget.innerHTML = '';
        return;
      }
      const { nodes, edges, entrypoint } = draftToGraph(documentValue);
      const positions = ensureDagNodePositions(documentValue);
      const warnings = graphShapeWarnings(nodes);
      const hasSerialWarning = warnings.branching.length || warnings.fanIn.length;
      status.textContent = `${nodes.length} nodes · ${edges.length} edges`;
      const serialWarningHtml = `
        <span class="workflow-dag-warning">
          当前后端 MVP publish validation only supports serial node chains；
          branching: ${escapeHtml(warnings.branching.join(', ') || '-')}；
          fan-in: ${escapeHtml(warnings.fanIn.join(', ') || '-')}
        </span>
      `;
      const readyHintHtml = [
        '<span class="muted">',
        '拖拽节点调整位置；点击 Connect 后选择目标节点创建 needs 连线。',
        '</span>',
      ].join('');
      message.innerHTML = hasSerialWarning ? serialWarningHtml : readyHintHtml;
      const maxX = Math.max(720, ...nodes.map((node) => (positions[node.id]?.x || 0) + 240));
      const maxY = Math.max(560, ...nodes.map((node) => (positions[node.id]?.y || 0) + 140));
      nodesTarget.style.width = `${maxX}px`;
      nodesTarget.style.height = `${maxY}px`;
      edgesTarget.setAttribute('viewBox', `0 0 ${maxX} ${maxY}`);
      edgesTarget.style.width = `${maxX}px`;
      edgesTarget.style.height = `${maxY}px`;
      const nodeIds = new Set(nodes.map((node) => node.id));
      const visibleEdges = edges.filter((edge) => nodeIds.has(edge.from) && nodeIds.has(edge.to));
      const edgePaths = visibleEdges.map((edge) => {
        const from = positions[edge.from];
        const to = positions[edge.to];
        const startX = from.x + 190;
        const startY = from.y + 43;
        const endX = to.x;
        const endY = to.y + 43;
        const mid = Math.max(40, (endX - startX) / 2);
        const path = [
          `M ${startX} ${startY}`,
          `C ${startX + mid} ${startY},`,
          `${endX - mid} ${endY},`,
          `${endX} ${endY}`,
        ].join(' ');
        return `<path class="workflow-dag-edge-path ${edge.dangling ? 'warn' : ''}"
          d="${path}" />`;
      });
      edgesTarget.innerHTML = edgePaths.join('');
      const removeButtons = visibleEdges.map((edge) => {
        const from = positions[edge.from];
        const to = positions[edge.to];
        const left = (from.x + 190 + to.x) / 2;
        const top = (from.y + to.y) / 2 + 34;
        return `<button type="button" class="secondary workflow-edge-remove"
          style="left: ${left}px; top: ${top}px;"
          data-remove-edge-from="${escapeHtml(edge.from)}"
          data-remove-edge-to="${escapeHtml(edge.to)}">×</button>`;
      }).join('');
      nodesTarget.innerHTML = nodes.map((node) => {
        const builtin = selectedBuiltin(node.uses);
        const position = positions[node.id] || { x: 36, y: 36 };
        const selected = node.id === state.selectedWorkflowNodeId ? 'selected' : '';
        const connecting = node.id === state.dagConnectionSourceId ? 'connecting' : '';
        const entrypointClass = node.id === entrypoint ? 'entrypoint' : '';
        return `
          <article class="workflow-dag-node ${selected} ${connecting} ${entrypointClass}"
            style="left: ${position.x}px; top: ${position.y}px;"
            data-dag-node-id="${escapeHtml(node.id)}">
            <div class="row">
              <strong>${escapeHtml(node.id)}</strong>
              ${node.id === entrypoint ? '<span class="badge ok">entry</span>' : ''}
              ${phaseBadgeHtml(documentValue, node)}
            </div>
            <small class="muted">${escapeHtml(builtin?.title || node.uses)}</small>
            <small class="muted">needs: ${escapeHtml((node.needs || []).join(', ') || '-')}</small>
            <div class="workflow-dag-node-actions">
              <button type="button" class="secondary"
                data-connect-from="${escapeHtml(node.id)}">Connect</button>
              <button type="button" class="secondary danger"
                data-delete-dag-node="${escapeHtml(node.id)}">Delete</button>
            </div>
          </article>
        `;
      }).join('') + removeButtons;
      nodesTarget.querySelectorAll('[data-dag-node-id]').forEach((card) => {
        card.addEventListener('click', (event) => {
          if (event.target.closest('button')) return;
          if (
            state.dagConnectionSourceId
            && state.dagConnectionSourceId !== card.dataset.dagNodeId
          ) {
            addGraphEdge(state.dagConnectionSourceId, card.dataset.dagNodeId);
            return;
          }
          selectWorkflowNode(card.dataset.dagNodeId);
        });
        card.addEventListener('pointerdown', handleDagNodePointerDown);
      });
      nodesTarget.querySelectorAll('[data-connect-from]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          state.dagConnectionSourceId = button.dataset.connectFrom;
          renderWorkflowDagEditor();
        });
      });
      nodesTarget.querySelectorAll('[data-delete-dag-node]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          deleteWorkflowNode(button.dataset.deleteDagNode);
        });
      });
      nodesTarget.querySelectorAll('[data-remove-edge-from]').forEach((button) => {
        button.addEventListener('click', () => {
          removeGraphEdge(button.dataset.removeEdgeFrom, button.dataset.removeEdgeTo);
        });
      });
    }

    function handleDagNodePointerDown(event) {
      if (event.target.closest('button, input, select, textarea')) return;
      const card = event.currentTarget;
      const position = currentDagPositions()[card.dataset.dagNodeId] || { x: 0, y: 0 };
      const canvas = document.querySelector('#workflow-dag-canvas');
      const rect = canvas.getBoundingClientRect();
      state.dagDraggingNodeId = card.dataset.dagNodeId;
      state.dagDragOffset = {
        x: event.clientX - rect.left + canvas.scrollLeft - position.x,
        y: event.clientY - rect.top + canvas.scrollTop - position.y,
      };
      card.setPointerCapture(event.pointerId);
      state.selectedWorkflowNodeId = card.dataset.dagNodeId;
      renderWorkflowNodeConfigEditor();
    }

    function handleDagCanvasPointerMove(event) {
      if (!state.dagDraggingNodeId || !state.dagDragOffset) return;
      const canvas = document.querySelector('#workflow-dag-canvas');
      const rect = canvas.getBoundingClientRect();
      currentDagPositions()[state.dagDraggingNodeId] = {
        x: Math.max(
          12,
          event.clientX - rect.left + canvas.scrollLeft - state.dagDragOffset.x,
        ),
        y: Math.max(
          12,
          event.clientY - rect.top + canvas.scrollTop - state.dagDragOffset.y,
        ),
      };
      renderWorkflowDagEditor();
    }

    function handleDagCanvasPointerUp() {
      state.dagDraggingNodeId = null;
      state.dagDragOffset = null;
    }

    function handleDagCanvasDragOver(event) {
      event.preventDefault();
      event.dataTransfer.dropEffect = 'copy';
    }

    function handleDagCanvasDrop(event) {
      event.preventDefault();
      const builtinKey = event.dataTransfer.getData('application/x-builtin-node-key');
      if (!builtinKey) return;
      createWorkflowNodeFromBuiltin(builtinKey, canvasPointFromEvent(event));
    }

    function renderWorkflowPhasesEditor() {
      const target = document.querySelector('#workflow-phases-list');
      const status = document.querySelector('#workflow-phases-status');
      const errors = document.querySelector('#workflow-phases-errors');
      const addButton = document.querySelector('#workflow-add-phase-button');
      if (!target || !status) return;
      if (errors) errors.textContent = '';
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        status.textContent = 'JSON required';
        target.innerHTML = `
          <p class="muted">
            当前草稿不是 JSON。请先保存/加载 JSON draft，再配置 spec.phases。
          </p>
        `;
        if (addButton) addButton.disabled = true;
        return;
      }
      if (addButton) addButton.disabled = false;
      const phases = workflowPhases(documentValue);
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const counts = Object.fromEntries(phases.map((phase) => [phase.id, 0]));
      let unassignedCount = 0;
      nodes.forEach((node) => {
        if (node.phase && counts[node.phase] !== undefined) counts[node.phase] += 1;
        else unassignedCount += 1;
      });
      status.textContent = `${phases.length} phases · ${nodes.length} nodes`;
      target.innerHTML = phases.length ? phases.map((phase, index) => `
        <article class="workflow-phase-card" data-phase-row="${index}">
          <div class="row">
            <strong>${escapeHtml(phaseLabel(phase))}</strong>
            <div class="workflow-definition-actions">
              <span class="badge primary-soft">${escapeHtml(counts[phase.id] || 0)} nodes</span>
              <button type="button" class="secondary danger" data-delete-phase-index="${index}">删除</button>
            </div>
          </div>
          <div class="workflow-phase-fields">
            <label>Phase ID
              <input data-phase-field="id" value="${escapeHtml(phase.id)}" required>
            </label>
            <label>Name
              <input data-phase-field="name" value="${escapeHtml(phase.name || '')}" required>
            </label>
            <label>Order
              <input data-phase-field="order" type="number" step="1" value="${escapeHtml(phase.order ?? '')}">
            </label>
          </div>
          <label>Description
            <textarea data-phase-field="description">${escapeHtml(phase.description || '')}</textarea>
          </label>
        </article>
      `).join('') : '<p class="muted">尚未定义阶段。点击“添加阶段”创建 spec.phases。</p>';
      if (unassignedCount) {
        target.innerHTML += `
          <article class="workflow-phase-card unassigned">
            <strong>未分配</strong>
            <p class="muted">${escapeHtml(unassignedCount)} 个节点未设置 node.phase 或引用了不存在的 phase。</p>
          </article>
        `;
      }
      target.querySelectorAll('[data-phase-field]').forEach((control) => {
        control.addEventListener('change', () => {
          if (syncWorkflowPhasesFromForm()) {
            renderWorkflowDagEditor();
            renderWorkflowNodeConfigEditor();
          }
        });
      });
      target.querySelectorAll('[data-delete-phase-index]').forEach((button) => {
        button.addEventListener('click', () => deleteWorkflowPhase(Number.parseInt(button.dataset.deletePhaseIndex, 10)));
      });
    }

    function readWorkflowPhasesFromForm() {
      const rows = [...document.querySelectorAll('[data-phase-row]')];
      return rows.map((row) => {
        const value = (field) => row.querySelector(`[data-phase-field="${field}"]`)?.value.trim() || '';
        const phase = {
          id: value('id'),
          name: value('name'),
        };
        const description = value('description');
        const order = value('order');
        if (description) phase.description = description;
        if (order) phase.order = Number.parseInt(order, 10);
        return phase;
      });
    }

    function phaseSyncError(message) {
      const errors = document.querySelector('#workflow-phases-errors');
      if (errors) errors.textContent = message;
      renderDraftValidation('#workflow-draft-result', { valid: false, errors: [message] });
      return false;
    }

    function syncWorkflowPhasesFromForm() {
      if (!document.querySelector('#workflow-phases-list')) return true;
      const documentValue = parseDraftDocument();
      if (!documentValue) return true;
      const rows = document.querySelectorAll('[data-phase-row]');
      if (!rows.length && !workflowPhases(documentValue).length) return true;
      const phases = readWorkflowPhasesFromForm();
      const ids = phases.map((phase) => phase.id).filter(Boolean);
      if (ids.length !== phases.length) return phaseSyncError('阶段 ID 不能为空。');
      const duplicate = ids.find((id, index) => ids.indexOf(id) !== index);
      if (duplicate) return phaseSyncError(`阶段 ID 重复：${duplicate}`);
      const idSet = new Set(ids);
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const missing = [...new Set(nodes.map((node) => node.phase).filter((phase) => phase && !idSet.has(phase)))];
      if (missing.length) {
        return phaseSyncError(`仍有节点引用不存在的阶段：${missing.join(', ')}。请先在节点配置面板调整 node.phase。`);
      }
      if (!isObject(documentValue.spec)) documentValue.spec = {};
      if (phases.length) documentValue.spec.phases = phases;
      else delete documentValue.spec.phases;
      writeDraftDocument(documentValue);
      const errors = document.querySelector('#workflow-phases-errors');
      if (errors) errors.textContent = '';
      return true;
    }

    function addWorkflowPhase() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      if (!isObject(documentValue.spec)) documentValue.spec = {};
      if (!Array.isArray(documentValue.spec.phases)) documentValue.spec.phases = [];
      const existing = new Set(documentValue.spec.phases.map((phase) => phase.id));
      let index = documentValue.spec.phases.length + 1;
      let id = `phase_${index}`;
      while (existing.has(id)) {
        index += 1;
        id = `phase_${index}`;
      }
      documentValue.spec.phases.push({ id, name: `阶段 ${index}`, order: index });
      writeDraftDocument(documentValue);
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderDraftValidation('#workflow-draft-result', null);
    }

    function deleteWorkflowPhase(index) {
      const documentValue = parseDraftDocument();
      const phases = workflowPhases(documentValue);
      const phase = phases[index];
      if (!phase) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const referenced = nodes.filter((node) => node.phase === phase.id).map((node) => node.id);
      if (referenced.length) {
        phaseSyncError(`阶段 ${phase.id} 仍被节点引用：${referenced.join(', ')}。请先调整节点阶段。`);
        return;
      }
      documentValue.spec.phases = phases.filter((_, phaseIndex) => phaseIndex !== index);
      if (!documentValue.spec.phases.length) delete documentValue.spec.phases;
      writeDraftDocument(documentValue);
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderDraftValidation('#workflow-draft-result', null);
    }

    function setWorkflowNodePhase(nodeId, phaseId) {
      const documentValue = parseDraftDocument();
      if (!documentValue || !nodeId) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const node = nodes.find((item) => item.id === nodeId);
      if (!node) return;
      if (phaseId) node.phase = phaseId;
      else delete node.phase;
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPermissionsEditor();
    }

    function renderWorkflowPermissionsEditor() {
      const target = document.querySelector('#workflow-permissions-form');
      const status = document.querySelector('#workflow-permissions-status');
      const errors = document.querySelector('#workflow-permissions-errors');
      if (!target || !status) return;
      if (errors) errors.textContent = '';
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        status.textContent = 'JSON required';
        target.innerHTML = `
          <p class="muted">
            当前草稿不是 JSON。请先保存/加载 JSON draft，再设置 spec.permissions。
          </p>
        `;
        return;
      }
      const permissions = isObject(documentValue?.spec?.permissions)
        ? documentValue.spec.permissions
        : {};
      const filesystem = isObject(permissions.filesystem) ? permissions.filesystem : {};
      const commands = isObject(permissions.commands) ? permissions.commands : {};
      const llm = isObject(permissions.llm) ? permissions.llm : {};
      const network = isObject(permissions.network) ? permissions.network : {};
      const networkHttp = isObject(network.http) ? network.http : {};
      const selectedNode = selectedWorkflowNode(documentValue);
      status.textContent = selectedNode ? `selected: ${selectedNode.id}` : 'permissions';
      target.innerHTML = `
        <div class="callout">
          <strong>spec.permissions</strong>
          <p class="muted">
            按行填写 pattern 或命令；修改会同步写回 draft JSON 的 spec.permissions。
          </p>
          <button id="workflow-permissions-apply-selected-node" type="button" class="secondary">
            应用选中节点提示
          </button>
        </div>
        <label class="node-config-field" for="workflow-permissions-llm-allow">
          <span>permissions.llm.allow</span>
          <input id="workflow-permissions-llm-allow" type="checkbox"
            ${llm.allow === true ? 'checked' : ''}>
          <small class="muted">允许 llm.call 节点调用模型。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-filesystem-read">
          <span>permissions.filesystem.read</span>
          <textarea id="workflow-permissions-filesystem-read"
            placeholder="app/**&#10;tests/**">${escapeHtml(arrayToLines(filesystem.read))}</textarea>
          <small class="muted">一行一个可读路径 pattern。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-filesystem-write">
          <span>permissions.filesystem.write</span>
          <textarea id="workflow-permissions-filesystem-write"
            placeholder="app/**&#10;tests/**">${escapeHtml(arrayToLines(filesystem.write))}</textarea>
          <small class="muted">一行一个可写路径 pattern；不会自动授予 **/*。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-commands-allow">
          <span>permissions.commands.allow</span>
          <textarea id="workflow-permissions-commands-allow"
            placeholder="python&#10;claude">${escapeHtml(commandAllowsToLines(commands.allow))}</textarea>
          <small class="muted">一行一个允许的命令可执行文件，会保存为 { argv: [command] }。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-network-http-allow">
          <span>permissions.network.http.allow</span>
          <textarea id="workflow-permissions-network-http-allow"
            placeholder="example.com&#10;*.example.org">${escapeHtml(arrayToLines(networkHttp.allow))}</textarea>
          <small class="muted">一行一个允许访问的 HTTP host pattern。</small>
        </label>
      `;
      target.querySelectorAll('input, textarea').forEach((control) => {
        control.addEventListener('input', syncWorkflowPermissionsFromForm);
        control.addEventListener('change', syncWorkflowPermissionsFromForm);
      });
      target.querySelector('#workflow-permissions-apply-selected-node')
        ?.addEventListener('click', applySelectedNodePermissionHints);
    }

    function syncWorkflowPermissionsFromForm() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      if (!document.querySelector('#workflow-permissions-llm-allow')) return;
      writeWorkflowPermissionsToDraft(documentValue, readWorkflowPermissionsFromForm());
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
    }

    function renderWorkflowNodeConfigEditor() {
      const nodeSelect = document.querySelector('#workflow-node-select');
      const builtinSelect = document.querySelector('#workflow-node-builtin-select');
      const target = document.querySelector('#workflow-node-config-form');
      const status = document.querySelector('#workflow-node-form-status');
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        renderDagInspector(null, null);
        nodeSelect.innerHTML = '<option value="">需要 JSON draft</option>';
        nodeSelect.disabled = true;
        builtinSelect.innerHTML = '<option value="">需要 JSON draft</option>';
        builtinSelect.disabled = true;
        status.textContent = 'JSON required';
        target.innerHTML = `
          <p class="muted">
            当前草稿不是 JSON。请先保存/加载 JSON draft，再使用 schema 表单编辑 node.with。
          </p>
        `;
        return;
      }
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      if (!nodes.length) {
        renderDagInspector(documentValue, null);
        nodeSelect.innerHTML = '<option value="">暂无节点</option>';
        nodeSelect.disabled = true;
        builtinSelect.innerHTML = '<option value="">暂无节点</option>';
        builtinSelect.disabled = true;
        status.textContent = '0 nodes';
        target.innerHTML = '<p class="muted">spec.nodes 为空，暂无节点配置表单。</p>';
        return;
      }
      if (!nodes.some((node) => node.id === state.selectedWorkflowNodeId)) {
        state.selectedWorkflowNodeId = nodes[0].id;
      }
      const selectedNode = (
        nodes.find((node) => node.id === state.selectedWorkflowNodeId) || nodes[0]
      );
      nodeSelect.disabled = false;
      nodeSelect.innerHTML = nodes.map((node) => `
        <option value="${escapeHtml(node.id)}" ${node.id === selectedNode.id ? 'selected' : ''}>
          ${escapeHtml(node.id)} · ${escapeHtml(node.uses)}
        </option>
      `).join('');
      builtinSelect.disabled = !state.builtins.length;
      builtinSelect.innerHTML = state.builtins.length
        ? state.builtins.map((builtin) => `
          <option
            value="${escapeHtml(builtin.key)}"
            ${builtin.key === selectedNode.uses ? 'selected' : ''}
          >
            ${escapeHtml(builtin.title || builtin.key)} · ${escapeHtml(builtin.key)}
          </option>
        `).join('')
        : '<option value="">正在加载 builtin...</option>';
      const builtin = selectedBuiltin(selectedNode.uses);
      renderDagInspector(documentValue, selectedNode);
      status.textContent = builtin ? builtin.key : 'unknown builtin';
      if (!builtin) {
        target.innerHTML = `
          <p class="node-config-error">未知 builtin：${escapeHtml(selectedNode.uses)}</p>
        `;
        return;
      }
      const schema = builtin.config_schema || {};
      const properties = schemaProperties(schema);
      const propertyEntries = Object.entries(properties);
      if (!propertyEntries.length) {
        target.innerHTML = `
          <div class="callout">
            <strong>${escapeHtml(builtin.title || builtin.key)}</strong>
            <p>该 builtin 的 config_schema 为空，不需要 node.with 配置。</p>
          </div>
        `;
        return;
      }
      const config = nodeConfig(selectedNode);
      const required = schemaRequired(schema);
      target.innerHTML = `
        <div class="callout">
          <strong>${escapeHtml(selectedNode.id)} uses ${escapeHtml(builtin.key)}</strong>
          <p class="muted">
            表单字段来自 builtin.config_schema；修改会同步写回 draft JSON 的 node.with。
          </p>
        </div>
        ${propertyEntries.map(([name, fieldSchema]) => renderSchemaField(
          name,
          fieldSchema,
          schema,
          [name],
          config[name],
          required,
        )).join('')}
        <div class="node-config-error" id="workflow-node-config-errors"></div>
      `;
      target.querySelectorAll('[data-config-path]').forEach((control) => {
        control.addEventListener('input', syncWorkflowNodeConfigFromForm);
        control.addEventListener('change', syncWorkflowNodeConfigFromForm);
      });
    }

    function syncWorkflowNodeConfigFromForm() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const selectedNode = nodes.find((node) => node.id === state.selectedWorkflowNodeId);
      if (!selectedNode) return;
      const target = document.querySelector('#workflow-node-config-form');
      const { config, errors } = readConfigFromForm(target);
      const errorTarget = document.querySelector('#workflow-node-config-errors');
      if (errorTarget) {
        errorTarget.textContent = errors.length ? `配置解析失败：${errors.join('; ')}` : '';
      }
      if (errors.length) return;
      setNodeConfig(selectedNode, config);
      writeDraftDocument(documentValue);
      renderDagInspector(documentValue, selectedNode);
      renderWorkflowDagEditor();
    }

    function selectWorkflowNode(nodeId) {
      state.selectedWorkflowNodeId = nodeId || null;
      renderWorkflowNodeConfigEditor();
      renderWorkflowPermissionsEditor();
      renderWorkflowDagEditor();
    }

    function replaceSelectedWorkflowNodeBuiltin(nextBuiltinKey) {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const selectedNode = nodes.find((node) => node.id === state.selectedWorkflowNodeId);
      if (!selectedNode || !nextBuiltinKey) return;
      selectedNode.uses = nextBuiltinKey;
      setNodeConfig(selectedNode, {});
      writeDraftDocument(documentValue);
      renderWorkflowNodeConfigEditor();
      renderWorkflowPermissionsEditor();
      renderWorkflowDagEditor();
      renderDraftValidation('#workflow-draft-result', null);
    }

    function renderWorkflowDetail(definition) {
      const target = document.querySelector('#workflow-detail');
      if (!definition) {
        target.innerHTML = '<p class="muted">请选择 Workflow。</p>';
        return;
      }
      const activeStatus = definition.is_active ? 'SUCCEEDED' : 'PENDING';
      const activeLabel = definition.is_active ? 'active' : 'inactive';
      target.innerHTML = `
        <div class="detail-grid">
          <div class="detail-item">
            <small class="muted">ID</small><div>${escapeHtml(definition.id)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Version</small><div>${escapeHtml(definition.version)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Name</small><div>${escapeHtml(definition.name)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Category</small>
            <div>${escapeHtml(workflowCategory(definition))}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Pinned</small>
            <div>${workflowPinned(definition) ? '★ 已置顶' : '未置顶'}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Active</small>
            <div>
              <span class="badge ${badgeClass(activeStatus)}">${escapeHtml(activeLabel)}</span>
            </div>
          </div>
          <div class="detail-item">
            <small class="muted">SHA256</small><div>${escapeHtml(definition.sha256)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Description</small>
            <div>${escapeHtml(definition.description || '未设置')}</div>
          </div>
        </div>
        <h3>Workflow 阶段</h3>
        ${renderPhaseSummary(definition.normalized_json || {})}
        <h3>节点 DAG</h3>
        ${renderWorkflowNodeList(definition)}
        <details class="yaml-box">
          <summary>Workflow YAML</summary>
          <pre>${escapeHtml(definition.yaml_text)}</pre>
        </details>
      `;
    }

    async function loadSelectedWorkflowView() {
      const selected = selectedWorkflowSummary();
      if (!selected) {
        renderWorkflowDetail(null);
        return null;
      }
      const definition = await getWorkflowDetail(selected.id, selected.version, { force: true });
      renderWorkflowDetail(definition);
      return definition;
    }

    async function loadSelectedWorkflowEdit() {
      const selected = selectedWorkflowSummary();
      setWorkflowEditorLoading(
        true,
        selected ? '正在加载 Workflow draft...' : '请先选择 Workflow。',
      );
      if (!selected) {
        renderWorkflowNodeConfigEditor();
        renderWorkflowDagEditor();
        return null;
      }
      const [definition, editable] = await Promise.all([
        getWorkflowDetail(selected.id, selected.version, { force: true }),
        getEditableWorkflow(selected.id),
        ensureBuiltinsLoaded(),
      ]);
      renderWorkflowDraftEditor(editable, definition);
      if (state.workflowEditFocus === 'phases') {
        const panel = document.querySelector('#workflow-phases-panel');
        if (panel) {
          panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
          panel.classList.add('workflow-phase-panel-focus');
          setTimeout(() => panel.classList.remove('workflow-phase-panel-focus'), 1600);
        }
        state.workflowEditFocus = null;
      }
      return definition;
    }

    async function loadWorkflows({ mode = 'list' } = {}) {
      state.workflows = await api('/workflows?limit=200');
      const selectedExists = state.workflows.some(
        (workflow) => workflowKey(workflow.id, workflow.version) === state.selectedWorkflowKey
      );
      const routeWorkflow = parseWorkflowKey(state.selectedWorkflowKey || '');
      const explicitWorkflowSelection = Boolean(routeWorkflow.id && routeWorkflow.version);
      if (!state.selectedWorkflowKey || (!selectedExists && !explicitWorkflowSelection)) {
        const active = (
          state.workflows.find((workflow) => workflow.is_active) || state.workflows[0]
        );
        state.selectedWorkflowKey = active ? workflowKey(active.id, active.version) : null;
      }
      renderWorkflowSelectors();
      if (mode === 'view') {
        await loadSelectedWorkflowView();
      } else if (mode === 'edit') {
        await loadSelectedWorkflowEdit();
      } else {
        renderWorkflowList();
      }
    }

    function renderBuiltinDetail(node) {
      const target = document.querySelector('#builtin-detail');
      if (!node) {
        target.innerHTML = '<p class="muted">请先从 Builtins 列表选择一项查看。</p>';
        return;
      }
      target.innerHTML = `
        <div class="row">
          <div>
            <h3>${escapeHtml(node.title || node.key)}</h3>
            <p class="muted">${escapeHtml(node.description || 'No description')}</p>
          </div>
          <span class="badge primary-soft">${escapeHtml(node.key)}</span>
        </div>
        <div class="detail-grid">
          <div class="detail-item">
            <small class="muted">Category</small><div>${escapeHtml(node.category || '-')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Stage</small><div>${escapeHtml(node.stage)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Artifact</small><div>${escapeHtml(node.artifact_type)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Side effects</small>
            <div>${escapeHtml(node.side_effect_level)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Capabilities</small>
            <div>${escapeHtml((node.capabilities || []).join(', ') || '-')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Output artifacts</small>
            <div>${escapeHtml((node.output_artifacts || []).join(', ') || '-')}</div>
          </div>
        </div>
        <details open>
          <summary>Config schema</summary>
          <pre>${escapeHtml(formatPayload(node.config_schema))}</pre>
        </details>
      `;
    }

    function renderEmptyBuiltinDetail(message = '请先从 Builtins 列表选择一项查看。') {
      document.querySelector('#builtin-detail').innerHTML = `
        <p class="muted">${escapeHtml(message)}</p>
        <a class="nav-link" data-route="builtins" href="#/builtins">返回 Builtins 列表</a>
      `;
    }

    function renderBuiltins() {
      const listTarget = document.querySelector('#builtins-list');
      document.querySelector('#builtins-count').textContent = `${state.builtins.length} nodes`;
      if (!state.builtins.length) {
        listTarget.innerHTML = '<p class="muted">暂无 builtin 节点。</p>';
        return;
      }
      state.builtinPage = clampPage(state.builtinPage, state.builtins.length);
      const pageBuiltins = pageSlice(state.builtins, state.builtinPage);
      const rows = pageBuiltins.map((node) => {
        const selected = node.key === state.selectedBuiltinKey ? 'selected' : '';
        return `
          <tr class="${selected}" data-builtin-key="${escapeHtml(node.key)}">
            <td class="workflow-table-main">
              <strong class="workflow-table-title">${escapeHtml(node.title || node.key)}</strong>
              <div class="workflow-table-key">${escapeHtml(node.key)}</div>
            </td>
            <td class="workflow-table-description"><span class="workflow-table-clamp">${escapeHtml(node.description || 'No description')}</span></td>
            <td class="workflow-table-compact"><span class="badge neutral">${escapeHtml(node.category || '-')}</span></td>
            <td class="workflow-table-compact">${escapeHtml(node.stage)}</td>
            <td class="workflow-table-list workflow-table-mono">${escapeHtml(node.artifact_type)}</td>
            <td class="workflow-table-compact">${escapeHtml(node.side_effect_level)}</td>
            <td class="workflow-table-list workflow-table-mono">${escapeHtml((node.capabilities || []).join(', ') || '-')}</td>
            <td class="workflow-table-list workflow-table-mono">${escapeHtml((node.output_artifacts || []).join(', ') || '-')}</td>
            <td class="workflow-table-actions-cell">
              <div class="workflow-definition-actions">
                <button type="button" data-builtin-view="${escapeHtml(node.key)}">查看</button>
              </div>
            </td>
          </tr>
        `;
      }).join('');
      listTarget.innerHTML = `
        <table class="workflow-definition-table workflow-definition-table--builtins">
          <thead>
            <tr>
              <th class="workflow-table-main">Builtin</th>
              <th class="workflow-table-description">Description</th>
              <th class="workflow-table-compact">Category</th>
              <th class="workflow-table-compact">Stage</th>
              <th class="workflow-table-list">Artifact</th>
              <th class="workflow-table-compact">Side effects</th>
              <th class="workflow-table-list">Capabilities</th>
              <th class="workflow-table-list">Output artifacts</th>
              <th class="workflow-table-actions-cell">Actions</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
        ${renderPaginationControls('builtin', state.builtinPage, state.builtins.length)}
      `;
      listTarget.querySelectorAll('[data-builtin-key]').forEach((row) => {
        row.addEventListener('click', () => navigateBuiltinDetail(row.dataset.builtinKey));
      });
      listTarget.querySelectorAll('[data-builtin-view]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          navigateBuiltinDetail(button.dataset.builtinView);
        });
      });
      listTarget.querySelectorAll('[data-builtin-page]').forEach((button) => {
        button.addEventListener('click', () => {
          const totalPages = totalPagesFor(state.builtins.length);
          if (button.dataset.builtinPage === 'previous') {
            state.builtinPage = clampPage(state.builtinPage - 1, state.builtins.length);
          } else if (button.dataset.builtinPage === 'next') {
            state.builtinPage = Math.min(state.builtinPage + 1, totalPages);
          }
          renderBuiltins();
        });
      });
    }

    async function loadBuiltins() {
      state.builtins = await api('/builtins');
      state.builtinPage = 1;
      renderBuiltins();
      if (state.route === 'builtin-detail') renderBuiltinDetail(selectedBuiltin());
    }

    async function loadSelectedBuiltinDetail() {
      if (!state.selectedBuiltinKey) {
        renderEmptyBuiltinDetail();
        return null;
      }
      if (!state.builtins.length) await loadBuiltins();
      const node = selectedBuiltin();
      if (!node) {
        renderEmptyBuiltinDetail(`未找到 Builtin：${state.selectedBuiltinKey}`);
        return null;
      }
      renderBuiltinDetail(node);
      renderBuiltins();
      return node;
    }

    function renderBackendCard(backend) {
      return `
        <article class="node-card">
          <div class="row">
            <strong>${escapeHtml(backend.title || backend.type)}</strong>
            <span class="badge primary-soft">${escapeHtml(backend.type)}</span>
          </div>
          <p class="muted">${escapeHtml(backend.description || 'No description')}</p>
          ${backend.type === 'local_cli' ? `
            <p><a class="nav-link" data-route="backend-profiles" href="#/backend-profiles">编辑 Local CLI Backend Profiles</a></p>
          ` : ''}
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">Builtin node</small>
              <div>${escapeHtml(backend.builtin_node_key)}</div>
            </div>
            <div class="detail-item">
              <small class="muted">Capabilities</small>
              <div>${escapeHtml((backend.capabilities || []).join(', ') || '-')}</div>
            </div>
          </div>
          <details>
            <summary>Example config</summary>
            <pre>${escapeHtml(formatPayload(backend.example_config))}</pre>
          </details>
          <details>
            <summary>Config schema</summary>
            <pre>${escapeHtml(formatPayload(backend.config_schema))}</pre>
          </details>
          <details>
            <summary>Workflow YAML example</summary>
            <pre>${escapeHtml(backend.workflow_example || '')}</pre>
          </details>
        </article>
      `;
    }

    function renderBackends() {
      document.querySelector('#backends-count').textContent = `${state.backends.length} backends`;
      document.querySelector('#backends-list').innerHTML = state.backends.length
        ? state.backends.map(renderBackendCard).join('')
        : '<p class="muted">暂无 Agent Backend。</p>';
    }

    async function loadBackends() {
      document.querySelector('#backends-list').innerHTML = [
        '<p class="muted">正在加载 Agent Backend...</p>',
      ].join('');
      state.backends = await api('/backends');
      renderBackends();
    }

    function runtimeLimitsResultHtml(result) {
      if (!result) return '<p class="muted">加载后可保存 Task execution 并发与运行时长配置。</p>';
      const errors = result.errors || [];
      if (errors.length) {
        return `
          <div class="message bad">Runtime limits 配置无效，运行时将使用默认值。</div>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        `;
      }
      const limits = result.limits || {};
      const legacyConcurrency = limits.code_task_isolation?.concurrency || {};
      const concurrency = limits.task_execution?.concurrency || legacyConcurrency || {};
      const autoExecution = limits.task_execution?.auto_execution || {};
      return `
        <div class="message ok">Runtime limits 配置有效</div>
        <p class="muted">
          Claude backend: ${escapeHtml(limits.agent_backend_timeout_seconds || '-')}s ·
          Task graph activity: ${escapeHtml(limits.task_graph_activity_timeout_seconds || '-')}s ·
          Running Tasks/project: ${escapeHtml(concurrency.max_running_tasks_per_project || '-')} ·
          Running Tasks/WorkItem: ${escapeHtml(concurrency.max_running_tasks_per_work_item || '-')} ·
          Code Tasks/project: ${escapeHtml(concurrency.max_code_tasks_per_project || '-')} ·
          Docs/tests Tasks/project: ${escapeHtml(concurrency.max_doc_test_tasks_per_project || '-')}
        </p>
        <p class="muted">
          任务自动执行：${autoExecution.enabled === false ? '关闭' : '开启'} ·
          scope: ${escapeHtml(autoExecution.scope || 'materialized_work_items')}
        </p>
      `;
    }

    function renderRuntimeLimits() {
      const data = state.runtimeLimits;
      const limits = data?.limits || {};
      document.querySelector('#runtime-limits-path').textContent = data?.path || '-';
      document.querySelector('#runtime-limits-status').textContent = data
        ? (data.exists ? '已保存' : '使用默认值')
        : '未加载';
      document.querySelector('#runtime-limits-status').className = `badge ${data?.errors?.length ? 'bad' : 'primary-soft'}`;
      const legacyConcurrency = limits.code_task_isolation?.concurrency || {};
      const concurrency = limits.task_execution?.concurrency || legacyConcurrency || {};
      const autoExecution = limits.task_execution?.auto_execution || {};
      document.querySelector('#runtime-limit-agent-backend-timeout').value = limits.agent_backend_timeout_seconds || '';
      document.querySelector('#runtime-limit-task-graph-timeout').value = limits.task_graph_activity_timeout_seconds || '';
      document.querySelector('#runtime-limit-max-running-tasks-per-project').value = concurrency.max_running_tasks_per_project || 3;
      document.querySelector('#runtime-limit-max-running-tasks-per-work-item').value = concurrency.max_running_tasks_per_work_item || 2;
      document.querySelector('#runtime-limit-max-code-tasks-per-project').value = concurrency.max_code_tasks_per_project || 1;
      document.querySelector('#runtime-limit-max-doc-test-tasks-per-project').value = concurrency.max_doc_test_tasks_per_project || 2;
      document.querySelector('#runtime-limit-auto-execution-enabled').checked = autoExecution.enabled !== false;
      document.querySelector('#runtime-limit-auto-execution-scope').value = autoExecution.scope || 'materialized_work_items';
      document.querySelector('#runtime-limits-result').innerHTML = runtimeLimitsResultHtml(data);
    }

    async function loadRuntimeLimits() {
      document.querySelector('#runtime-limits-result').innerHTML = '<p class="muted">正在加载 runtime limits...</p>';
      state.runtimeLimits = await api('/runtime-limits');
      renderRuntimeLimits();
    }

    async function saveRuntimeLimits() {
      const agentBackendTimeout = Number(document.querySelector('#runtime-limit-agent-backend-timeout').value);
      const taskGraphTimeout = Number(document.querySelector('#runtime-limit-task-graph-timeout').value);
      const maxRunningTasksPerProject = Number(document.querySelector('#runtime-limit-max-running-tasks-per-project').value);
      const maxRunningTasksPerWorkItem = Number(document.querySelector('#runtime-limit-max-running-tasks-per-work-item').value);
      const maxCodeTasks = Number(document.querySelector('#runtime-limit-max-code-tasks-per-project').value);
      const maxDocTestTasks = Number(document.querySelector('#runtime-limit-max-doc-test-tasks-per-project').value);
      const autoExecutionEnabled = document.querySelector('#runtime-limit-auto-execution-enabled').checked;
      const autoExecutionScope = document.querySelector('#runtime-limit-auto-execution-scope').value || 'materialized_work_items';
      const currentTaskExecution = state.runtimeLimits?.limits?.task_execution || {};
      const currentTaskExecutionConcurrency = currentTaskExecution.concurrency || {};
      const currentIsolation = state.runtimeLimits?.limits?.code_task_isolation || {};
      const currentConcurrency = currentIsolation.concurrency || {};
      state.runtimeLimits = await api('/runtime-limits', {
        method: 'PUT',
        body: JSON.stringify({
          agent_backend_timeout_seconds: agentBackendTimeout,
          task_graph_activity_timeout_seconds: taskGraphTimeout,
          task_execution: {
            ...currentTaskExecution,
            concurrency: {
              ...currentTaskExecutionConcurrency,
              max_running_tasks_per_project: maxRunningTasksPerProject,
              max_running_tasks_per_work_item: maxRunningTasksPerWorkItem,
              max_code_tasks_per_project: maxCodeTasks,
              max_doc_test_tasks_per_project: maxDocTestTasks,
            },
            auto_execution: {
              ...(currentTaskExecution.auto_execution || {}),
              enabled: autoExecutionEnabled,
              scope: autoExecutionScope,
            },
          },
          code_task_isolation: {
            ...currentIsolation,
            concurrency: {
              ...currentConcurrency,
              max_code_tasks_per_project: maxCodeTasks,
              max_doc_test_tasks_per_project: maxDocTestTasks,
            },
          },
        }),
      });
      renderRuntimeLimits();
      showMessage('Runtime limits 已保存。', 'ok');
    }

    function humanGatePolicyModeLabel(mode, scope = 'planning') {
      const labels = scope === 'task_workflow'
        ? {
            always_skip: '自动通过 Task workflow Human Gates',
            policy_based: '按 gate type / 风险策略判断',
            always_require: '所有 Task workflow Human Gates 都需要人工审批',
          }
        : {
            always_skip: '全局跳过 WorkItem planning Human Gates',
            policy_based: '按风险策略判断',
            always_require: '所有 WorkItem Plan 都需要 planning Human Gates',
          };
      return labels[mode] || mode || '-';
    }

    function defaultTaskWorkflowGateTypes() {
      return {
        requirement_confirmation: 'always_skip',
        requirement_analysis_review: 'always_skip',
        diff_review: 'always_require',
        patch_review: 'always_require',
      };
    }

    function humanGatePolicyResultHtml(result) {
      if (!result) return '<p class="muted">加载后可保存 Human Gate 策略。</p>';
      const errors = result.errors || [];
      if (errors.length) {
        return `
          <div class="message bad">Human Gate policy 配置无效，运行时将使用默认值。</div>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        `;
      }
      const planningMode = result.config?.work_item_planning?.human_gate_mode || 'policy_based';
      const taskWorkflowMode = result.config?.task_workflow?.human_gate_mode || 'policy_based';
      return `
        <div class="message ok">Human Gate policy 配置有效</div>
        <p class="muted">Planning：${escapeHtml(planningMode)} · ${escapeHtml(humanGatePolicyModeLabel(planningMode))}</p>
        <p class="muted">Task workflow：${escapeHtml(taskWorkflowMode)} · ${escapeHtml(humanGatePolicyModeLabel(taskWorkflowMode, 'task_workflow'))}</p>
      `;
    }

    function renderHumanGatePolicy() {
      const data = state.humanGatePolicy;
      const mode = data?.config?.work_item_planning?.human_gate_mode || 'policy_based';
      const taskWorkflow = data?.config?.task_workflow || {};
      const taskWorkflowMode = taskWorkflow.human_gate_mode || 'policy_based';
      const gateTypes = taskWorkflow.gate_types || defaultTaskWorkflowGateTypes();
      document.querySelector('#human-gate-policy-path').textContent = data?.path || '-';
      document.querySelector('#human-gate-policy-status').textContent = data
        ? (data.exists ? '已保存' : '使用默认值')
        : '未加载';
      document.querySelector('#human-gate-policy-status').className = `badge ${data?.errors?.length ? 'bad' : 'primary-soft'}`;
      document.querySelector('#planning-human-gate-mode').value = mode;
      document.querySelector('#task-workflow-human-gate-mode').value = taskWorkflowMode;
      document.querySelector('#task-workflow-auto-decided-by').value = taskWorkflow.auto_decided_by || 'human_gate_policy';
      document.querySelector('#task-workflow-auto-decision-reason').value = taskWorkflow.auto_decision_reason || 'Skipped by Human Gate policy.';
      document.querySelector('#task-workflow-gate-types').value = JSON.stringify(gateTypes, null, 2);
      document.querySelector('#human-gate-policy-result').innerHTML = humanGatePolicyResultHtml(data);
    }

    async function loadHumanGatePolicy() {
      document.querySelector('#human-gate-policy-result').innerHTML = '<p class="muted">正在加载 Human Gate policy...</p>';
      state.humanGatePolicy = await api('/human-gate-policy');
      renderHumanGatePolicy();
      renderWorkItemApprovals();
    }

    async function saveHumanGatePolicy() {
      const mode = document.querySelector('#planning-human-gate-mode').value || 'policy_based';
      const taskWorkflowMode = document.querySelector('#task-workflow-human-gate-mode').value || 'policy_based';
      const autoDecidedBy = document.querySelector('#task-workflow-auto-decided-by').value.trim() || 'human_gate_policy';
      const autoDecisionReason = document.querySelector('#task-workflow-auto-decision-reason').value.trim() || 'Skipped by Human Gate policy.';
      let gateTypes = defaultTaskWorkflowGateTypes();
      try {
        gateTypes = JSON.parse(document.querySelector('#task-workflow-gate-types').value || '{}');
      } catch (error) {
        showMessage(`Gate type overrides JSON 无效：${error.message}`, 'bad');
        return;
      }
      state.humanGatePolicy = await api('/human-gate-policy', {
        method: 'PUT',
        body: JSON.stringify({
          work_item_planning: { human_gate_mode: mode },
          task_workflow: {
            human_gate_mode: taskWorkflowMode,
            auto_decided_by: autoDecidedBy,
            auto_decision_reason: autoDecisionReason,
            gate_types: gateTypes,
          },
        }),
      });
      renderHumanGatePolicy();
      renderWorkItemApprovals();
      showMessage('Human Gate policy 已保存。', 'ok');
    }

    function backendProfilesResultHtml(result) {
      if (!result) return '<p class="muted">加载后可校验或保存配置。</p>';
      const errors = result.errors || [];
      if (errors.length) {
        return `
          <div class="message bad">Backend profiles 配置无效</div>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        `;
      }
      const profileNames = Object.keys(result.profiles || {});
      return `
        <div class="message ok">Backend profiles 配置有效</div>
        <p class="muted">Profiles: ${escapeHtml(profileNames.join(', ') || '无')}</p>
      `;
    }

    function renderBackendProfiles() {
      const data = state.backendProfiles;
      document.querySelector('#backend-profiles-path').textContent = data?.path || '-';
      document.querySelector('#backend-profiles-status').textContent = data
        ? (data.exists ? '已保存' : '使用默认模板')
        : '未加载';
      document.querySelector('#backend-profiles-status').className = `badge ${data?.errors?.length ? 'bad' : 'primary-soft'}`;
      document.querySelector('#backend-profiles-text').value = data?.yaml_text || '';
      document.querySelector('#backend-profiles-result').innerHTML = backendProfilesResultHtml(data);
    }

    async function loadBackendProfiles() {
      document.querySelector('#backend-profiles-result').innerHTML = '<p class="muted">正在加载 backend profiles...</p>';
      state.backendProfiles = await api('/backend-profiles');
      renderBackendProfiles();
    }

    async function validateBackendProfiles() {
      const yamlText = document.querySelector('#backend-profiles-text').value;
      const result = await api('/backend-profiles/validate', {
        method: 'POST',
        body: JSON.stringify({ yaml_text: yamlText }),
      });
      state.backendProfiles = {
        ...(state.backendProfiles || {}),
        yaml_text: yamlText,
        profiles: result.profiles || {},
        errors: result.errors || [],
      };
      renderBackendProfiles();
      showMessage(result.valid ? 'Backend profiles 校验通过。' : 'Backend profiles 校验失败。', result.valid ? 'ok' : 'bad');
    }

    async function saveBackendProfiles() {
      const yamlText = document.querySelector('#backend-profiles-text').value;
      state.backendProfiles = await api('/backend-profiles', {
        method: 'PUT',
        body: JSON.stringify({ yaml_text: yamlText }),
      });
      renderBackendProfiles();
      showMessage('Backend profiles 已保存。', 'ok');
    }

    function renderSummary() {
      const counts = Object.fromEntries(
        STATUSES.map((status) => [status, state.tasksByStatus[status].length])
      );
      const total = allTasks().length;
      const blocked = (counts.BLOCKED_BY_RESOURCE_LOCK || 0) + (counts.NEEDS_HUMAN || 0) + (counts.RETRY_LATER || 0);
      const items = [
        ['Total', total, '全部任务'],
        ['Created', counts.CREATED || 0, '尚未启动'],
        ['In progress', (counts.QUEUED || 0) + (counts.RUNNING || 0), '排队或运行中'],
        ['Blocked / retry', blocked, '资源锁、人工或稍后重试'],
        ['Succeeded', counts.SUCCEEDED || 0, '已完成'],
        ['Failed', counts.FAILED || 0, '失败'],
      ];
      document.querySelector('#summary-panel').innerHTML = items.map(([label, value, note]) => `
        <article class="panel summary-card">
          <span class="muted">${escapeHtml(label)}</span>
          <strong>${escapeHtml(value)}</strong>
          <small class="muted">${escapeHtml(note)}</small>
        </article>
      `).join('');
    }

    function renderTaskBoardViewToggle() {
      const views = [
        ['status', '按状态'],
        ['workItem', '按 WorkItem'],
      ];
      document.querySelector('#task-view-toggle').innerHTML = `
        <span class="muted">任务视图</span>
        ${views.map(([view, label]) => `
          <button type="button" class="filter-button ${state.taskBoardView === view ? 'active' : ''}"
            data-task-board-view="${escapeHtml(view)}">
            ${escapeHtml(label)}
          </button>
        `).join('')}
      `;
      document.querySelectorAll('[data-task-board-view]').forEach((button) => {
        button.addEventListener('click', () => {
          state.taskBoardView = button.dataset.taskBoardView || 'status';
          localStorage.setItem('taskBoardView', state.taskBoardView);
          renderTaskBoardViewToggle();
          renderBoard();
        });
      });
    }

    function renderFilters() {
      document.querySelector('#status-filter').innerHTML = FILTERS.map((filter) => {
        const active = filter.key === state.selectedFilter ? 'active' : '';
        const title = filter.note || filter.statuses.join(', ');
        return `
          <button type="button" class="filter-button ${active}"
            data-filter="${escapeHtml(filter.key)}"
            title="${escapeHtml(title)}">
            ${escapeHtml(filter.label)}
          </button>
        `;
      }).join('');
      document.querySelectorAll('[data-filter]').forEach((button) => {
        button.addEventListener('click', () => {
          state.selectedFilter = button.dataset.filter || 'ALL';
          renderFilters();
          renderBoard();
        });
      });
      renderTaskWorkItemFilter();
    }

    function taskWorkItemFilterOptions() {
      return [
        '<option value="ALL">全部 WorkItems</option>',
        ...state.workItems.map((item) => {
          const selected = item.id === state.selectedTaskWorkItemId ? 'selected' : '';
          return `<option value="${escapeHtml(item.id)}" ${selected}>${escapeHtml(item.title)} · ${escapeHtml(shortId(item.id))}</option>`;
        }),
      ].join('');
    }

    function renderTaskWorkItemFilter() {
      const select = document.querySelector('#task-work-item-filter');
      if (!select) return;
      if (state.selectedTaskWorkItemId !== 'ALL' && !state.workItems.some((item) => item.id === state.selectedTaskWorkItemId)) {
        state.selectedTaskWorkItemId = 'ALL';
      }
      select.innerHTML = taskWorkItemFilterOptions();
      select.disabled = !state.workItems.length;
      select.value = state.selectedTaskWorkItemId;
      select.onchange = async () => {
        state.selectedTaskWorkItemId = select.value || 'ALL';
        state.selectedTaskIds.clear();
        await loadBoard();
      };
    }

    function executionWaitingCategory(reason) {
      const text = String(reason || '').toLowerCase();
      if (!text) return 'scheduled';
      if (text === 'unsatisfied_dependency') return 'dependencies';
      if (text.includes('human_gate') || text.includes('approval')) return 'human';
      if (text.includes('resource_lock') || text.includes('resource_conflict')) return 'resource';
      if (text.includes('capacity') || text === 'parallelism_limit_reached') return 'capacity';
      return 'other';
    }

    function executionWaitingLabel(reason) {
      const category = executionWaitingCategory(reason);
      if (category === 'dependencies') return '等待依赖';
      if (category === 'human') return '等待 human gate';
      if (category === 'resource') return '等待资源锁';
      if (category === 'capacity') return '等待并发槽位';
      if (category === 'scheduled') return '等待调度';
      return materializedStartReasonLabel(reason);
    }

    function executionTaskIdList(value) {
      return Array.isArray(value) ? value.filter(Boolean) : [];
    }

    function executionRunTaskState(taskId) {
      const execution = state.selectedWorkItemExecutionRun;
      if (!execution || !taskId) return null;
      const selectedTaskIds = new Set(executionTaskIdList(execution.selectedTaskIds || execution.selected_task_ids));
      if (!selectedTaskIds.has(taskId)) return null;
      const blockedDetails = executionTaskIdList(execution.blockedTaskDetails || execution.blocked_task_details);
      const blocked = blockedDetails.find((item) => (item.taskId || item.task_id) === taskId) || null;
      return {
        included: true,
        executionRunId: execution.executionRunId || execution.execution_run_id || execution.workflowId || execution.workflow_id || null,
        status: execution.status || null,
        blocked,
        blockedReason: blocked?.reason || null,
      };
    }

    function renderTaskParallelStatus(task) {
      const parallelStatus = task.parallelStatus || task.parallel_status;
      if (!parallelStatus) return '';
      const packageText = parallelStatus.packageTitle || parallelStatus.workPackageId || 'WorkPackage';
      const laneText = parallelStatus.parallelGroup || 'ungrouped';
      const laneSize = parallelStatus.laneSize || 1;
      const includedInExecution = Boolean(parallelStatus.includedInExecution || parallelStatus.included_in_execution);
      const blockedReason = parallelStatus.blockedReason || parallelStatus.blocked_reason || null;
      const executionRunId = parallelStatus.executionRunId || parallelStatus.execution_run_id || null;
      const executionBadges = includedInExecution ? `
            <span class="badge primary-soft">已纳入执行</span>
            <span class="badge ${blockedReason ? 'warn' : 'neutral'}">${escapeHtml(blockedReason ? executionWaitingLabel(blockedReason) : (parallelStatus.ready ? 'Ready 可启动' : '等待调度'))}</span>` : '';
      const executionLine = includedInExecution && executionRunId
        ? ` · execution ${escapeHtml(shortId(executionRunId))}`
        : '';
      return `
        <div class="task-parallel-meta" title="同一 Wave/Lane 仅表示候选并行分组；实际启动仍受依赖、human gate、资源锁和最大并行数限制。">
          <div class="task-parallel-badges">
            ${parallelStatus.waveId ? `<span class="badge neutral">Wave ${escapeHtml(parallelStatus.waveId)}</span>` : ''}
            <span class="badge neutral">Group ${escapeHtml(laneText)}</span>
            ${parallelStatus.role ? `<span class="badge neutral">role ${escapeHtml(parallelStatus.role)}</span>` : ''}
            ${parallelStatus.isParallelCandidate ? '<span class="badge ok">parallel candidate</span>' : ''}
            ${executionBadges}
          </div>
          <small class="muted task-parallel-line">${escapeHtml(packageText)}${laneSize > 1 ? ` · lane ${escapeHtml(laneSize)} tasks` : ''}${executionLine}</small>
        </div>
      `;
    }

    function isTaskBatchStartable(task) {
      return task.status === 'CREATED' && !task.workflow_id;
    }

    function isTaskDeletable(task) {
      return task.status === 'CREATED' && !task.workflow_id && !task.workflow_run_id;
    }

    function taskCard(task) {
      const selected = task.id === state.selectedTaskId ? 'selected' : '';
      const runtimeText = task.workflow_id ? 'Temporal 已创建' : '尚未启动';
      const definitionText = task.workflow_definition_id
        ? `${task.workflow_definition_id}@${task.workflow_definition_version}`
        : '默认 Workflow';
      const canBatchStart = isTaskBatchStartable(task);
      const canDelete = isTaskDeletable(task);
      const canBatchSelect = canBatchStart || canDelete;
      const checked = state.selectedTaskIds.has(task.id) ? 'checked' : '';
      const selectControl = canBatchSelect
        ? `<label class="task-select-control" title="选择用于批量启动或删除" data-task-select-wrapper>
             <input type="checkbox" data-task-select data-task-select-id="${escapeHtml(task.id)}" ${checked} />
             <span class="sr-only">选择任务</span>
           </label>`
        : '';
      const deleteControl = canDelete
        ? `<button type="button" class="secondary danger" data-task-delete data-task-delete-id="${escapeHtml(task.id)}" title="删除任务">删除</button>`
        : '';
      return `
        <article class="task-card ${selected}" data-task-id="${escapeHtml(task.id)}" role="button" tabindex="0">
          <div class="task-card-head">
            <div class="task-card-head-main">
              ${selectControl}
              <strong title="${escapeHtml(task.title)}">${escapeHtml(task.title)}</strong>
            </div>
            <div class="row">
              ${deleteControl}
              <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status)}</span>
            </div>
          </div>
          <div class="task-meta">
            <small class="muted task-meta-line"><span>更新</span><span>${escapeHtml(task.updated_at)}</span></small>
            <small class="muted task-meta-line"><span>Workflow</span><span>${escapeHtml(definitionText)}</span></small>
            <small class="muted task-meta-line"><span>${escapeHtml(runtimeText)}</span><span>${escapeHtml(task.id.slice(0, 8))}</span></small>
          </div>
          ${renderTaskParallelStatus(task)}
        </article>
      `;
    }

    function statusGroupByKey(key) {
      return FILTERS.find((filter) => filter.key === key) || FILTERS[0];
    }

    function selectedStatusFilter() {
      return statusGroupByKey(state.selectedFilter).statuses;
    }

    function tasksForStatusGroup(group) {
      return group.statuses.flatMap((status) => state.tasksByStatus[status] || []);
    }

    function renderLaneStatusBreakdown(counts, statuses) {
      const badges = statuses.filter((status) => counts[status]).map((status) => `
        <span class="badge ${badgeClass(status)}">${escapeHtml(status)} ${escapeHtml(counts[status])}</span>
      `).join('');
      return badges ? `<div class="lane-status-breakdown">${badges}</div>` : '';
    }

    function renderStatusGroupLane(group) {
      const visible = state.selectedFilter === 'ALL' || state.selectedFilter === group.key;
      if (!visible) return '';
      const tasks = tasksForStatusGroup(group);
      const counts = statusCountsForTasks(tasks);
      const empty = `<p class="muted">暂无 ${escapeHtml(group.label)} 任务。</p>`;
      const content = tasks.length ? tasks.map(taskCard).join('') : empty;
      return `
        <section class="lane" aria-label="${escapeHtml(group.label)} tasks">
          <div class="row lane-header">
            <div class="lane-title">
              <h3>${escapeHtml(group.label)}</h3>
              <small class="muted">${escapeHtml(group.note)}</small>
            </div>
            <span class="badge ${badgeClass(group.statuses[0])}">${tasks.length}</span>
          </div>
          ${renderLaneStatusBreakdown(counts, group.statuses)}
          <div class="task-stack">
            ${content}
          </div>
        </section>
      `;
    }

    function taskParallelStatus(task) {
      return task.parallelStatus || task.parallel_status || null;
    }

    function taskWorkItemId(task) {
      const memberships = task.workItems || task.work_items || [];
      const firstMembership = Array.isArray(memberships) ? memberships[0] : null;
      const membershipWorkItem = firstMembership?.work_item || firstMembership?.workItem || null;
      const membershipLink = firstMembership?.link || null;
      const parallelStatus = taskParallelStatus(task);
      return membershipWorkItem?.id
        || membershipLink?.work_item_id
        || membershipLink?.workItemId
        || firstMembership?.work_item_id
        || firstMembership?.workItemId
        || parallelStatus?.workItemId
        || parallelStatus?.work_item_id
        || null;
    }

    function taskPlanId(task) {
      const memberships = task.workItems || task.work_items || [];
      const firstMembership = Array.isArray(memberships) ? memberships[0] : null;
      const membershipLink = firstMembership?.link || null;
      const parallelStatus = taskParallelStatus(task);
      return parallelStatus?.planId
        || parallelStatus?.plan_id
        || membershipLink?.plan_id
        || membershipLink?.planId
        || firstMembership?.plan_id
        || firstMembership?.planId
        || null;
    }

    function workItemLookup() {
      return new Map(state.workItems.map((item) => [item.id, item]));
    }

    function statusCountsForTasks(tasks) {
      return tasks.reduce((counts, task) => {
        counts[task.status] = (counts[task.status] || 0) + 1;
        return counts;
      }, {});
    }

    function taskStatusPriority(status) {
      const order = STATUSES;
      const index = order.indexOf(status);
      return index === -1 ? order.length : index;
    }

    function visibleTasksForBoard() {
      const statuses = selectedStatusFilter();
      return allTasks().filter((task) => statuses.includes(task.status));
    }

    function groupTasksByWorkItem(tasks = visibleTasksForBoard()) {
      const lookup = workItemLookup();
      const groupsById = new Map();
      const standaloneTasks = [];
      tasks.forEach((task) => {
        const workItemId = taskWorkItemId(task);
        if (!workItemId) {
          standaloneTasks.push(task);
          return;
        }
        if (!groupsById.has(workItemId)) {
          groupsById.set(workItemId, {
            id: workItemId,
            workItem: lookup.get(workItemId) || null,
            tasks: [],
            countsByStatus: {},
            isStandalone: false,
          });
        }
        groupsById.get(workItemId).tasks.push(task);
      });
      const sortTasks = (items) => [...items].sort((left, right) => {
        const statusDelta = taskStatusPriority(left.status) - taskStatusPriority(right.status);
        if (statusDelta !== 0) return statusDelta;
        return String(right.updated_at || '').localeCompare(String(left.updated_at || ''));
      });
      const groups = Array.from(groupsById.values()).map((group) => ({
        ...group,
        tasks: sortTasks(group.tasks),
        countsByStatus: statusCountsForTasks(group.tasks),
      })).sort((left, right) => {
        const leftKnown = left.workItem ? 0 : 1;
        const rightKnown = right.workItem ? 0 : 1;
        if (leftKnown !== rightKnown) return leftKnown - rightKnown;
        const leftTime = left.workItem?.updated_at || left.workItem?.created_at || '';
        const rightTime = right.workItem?.updated_at || right.workItem?.created_at || '';
        const timeDelta = String(rightTime).localeCompare(String(leftTime));
        if (timeDelta !== 0) return timeDelta;
        return String(left.workItem?.title || left.id).localeCompare(String(right.workItem?.title || right.id));
      });
      if (standaloneTasks.length) {
        groups.push({
          id: 'standalone',
          workItem: null,
          tasks: sortTasks(standaloneTasks),
          countsByStatus: statusCountsForTasks(standaloneTasks),
          isStandalone: true,
        });
      }
      return groups;
    }

    function renderWorkItemTaskGroupCounts(group) {
      const statuses = STATUSES;
      return `
        <span class="badge primary-soft">${escapeHtml(group.tasks.length)} tasks</span>
        ${statuses.filter((status) => group.countsByStatus[status]).map((status) => `
          <span class="badge ${badgeClass(status)}">${escapeHtml(status)} ${escapeHtml(group.countsByStatus[status])}</span>
        `).join('')}
      `;
    }

    function renderWorkItemGroupedBoard() {
      const groups = groupTasksByWorkItem();
      if (!groups.length) return '<p class="muted">当前筛选条件下暂无任务。</p>';
      return groups.map((group) => {
        const workItem = group.workItem;
        const currentPlanId = workItem?.current_plan_id || workItem?.list_summary?.current_plan?.id || null;
        const title = group.isStandalone
          ? '独立任务 / 未关联 WorkItem'
          : (workItem?.title || `WorkItem ${shortId(group.id)}`);
        const subtitle = group.isStandalone
          ? '没有关联 WorkItem 的任务'
          : `${shortId(group.id)}${currentPlanId ? ` · Plan ${shortId(currentPlanId)}` : ''}`;
        const linkHtml = group.isStandalone ? '' : `
          <a class="secondary-link" href="${escapeHtml(workItemRouteHash(group.id, 'tasks'))}">查看 WorkItem</a>
        `;
        return `
          <section class="work-item-task-group ${group.isStandalone ? 'work-item-task-group--standalone' : ''}">
            <div class="work-item-task-group-header">
              <div class="work-item-task-group-title">
                <div class="row">
                  <h3>${escapeHtml(title)}</h3>
                  ${workItem?.status ? `<span class="badge ${badgeClass(workItem.status)}">${escapeHtml(workItem.status)}</span>` : ''}
                </div>
                <div class="work-item-task-group-meta">
                  <span class="muted">${escapeHtml(subtitle)}</span>
                  ${linkHtml}
                </div>
              </div>
              <div class="work-item-task-group-counts">
                ${renderWorkItemTaskGroupCounts(group)}
              </div>
            </div>
            <div class="work-item-task-group-body">
              ${group.tasks.map(taskCard).join('')}
            </div>
          </section>
        `;
      }).join('');
    }

    function visibleCreatedTaskIds() {
      if (!selectedStatusFilter().includes('CREATED')) return [];
      return (state.tasksByStatus.CREATED || []).filter(isTaskBatchStartable).map((task) => task.id);
    }

    function selectedTaskObjects() {
      const selectedIds = new Set(state.selectedTaskIds);
      return allTasks().filter((task) => selectedIds.has(task.id));
    }

    function currentWorkItemDagCreatedTaskIds() {
      if (!state.selectedTaskWorkItemId || state.selectedTaskWorkItemId === 'ALL') return [];
      const candidates = allTasks().filter((task) => (
        isTaskBatchStartable(task)
        && taskWorkItemId(task) === state.selectedTaskWorkItemId
        && taskPlanId(task)
      ));
      const planIds = [...new Set(candidates.map(taskPlanId))];
      if (planIds.length !== 1) return [];
      return candidates.map((task) => task.id);
    }

    function selectedDagExecutionContext() {
      const tasks = selectedTaskObjects();
      if (!tasks.length) {
        return { ok: false, message: '请先选择要作为 DAG 执行的 CREATED 任务。' };
      }
      if (state.selectedTaskIds.size !== tasks.length) {
        return { ok: false, message: '部分所选任务不在当前看板数据中，请刷新后重试。' };
      }
      const notStartable = tasks.filter((task) => !isTaskBatchStartable(task));
      if (notStartable.length) {
        return { ok: false, message: '只能选择尚未启动的 CREATED 任务作为 DAG 执行。' };
      }
      const contexts = tasks.map((task) => ({
        task,
        taskId: task.id,
        workItemId: taskWorkItemId(task),
        planId: taskPlanId(task),
      }));
      if (contexts.some((item) => !item.workItemId || !item.planId)) {
        return { ok: false, message: '所选任务中包含非物化 WorkItem Plan 任务，无法作为 DAG 执行启动。' };
      }
      const workItemIds = [...new Set(contexts.map((item) => item.workItemId))];
      const planIds = [...new Set(contexts.map((item) => item.planId))];
      if (workItemIds.length !== 1 || planIds.length !== 1) {
        return { ok: false, message: '请只选择同一个已物化 WorkItem Plan 下的 CREATED 任务后再按 DAG 启动。' };
      }
      return {
        ok: true,
        workItemId: workItemIds[0],
        planId: planIds[0],
        taskIds: contexts.map((item) => item.taskId),
        workItem: state.workItems.find((item) => item.id === workItemIds[0]) || null,
      };
    }

    function pruneSelectedTaskIds() {
      const selectableIds = new Set(
        (state.tasksByStatus.CREATED || [])
          .filter((task) => isTaskBatchStartable(task) || isTaskDeletable(task))
          .map((task) => task.id)
      );
      Array.from(state.selectedTaskIds).forEach((taskId) => {
        if (!selectableIds.has(taskId)) state.selectedTaskIds.delete(taskId);
      });
    }

    function renderTaskBatchBar() {
      const selectedCount = state.selectedTaskIds.size;
      const batchBusy = state.batchStarting || state.batchDeleting;
      const label = document.querySelector('#task-batch-selection-label');
      if (label) label.textContent = `已选择 ${selectedCount} 个 CREATED 任务`;
      const startButton = document.querySelector('#batch-start-selected-tasks');
      const dagStartButton = document.querySelector('#batch-start-selected-tasks-as-dag');
      const deleteButton = document.querySelector('#batch-delete-selected-tasks');
      const clearButton = document.querySelector('#clear-selected-tasks');
      const selectVisibleButton = document.querySelector('#select-visible-created-tasks');
      const selectWorkItemDagButton = document.querySelector('#select-current-work-item-dag-tasks');
      const dagContext = selectedCount ? selectedDagExecutionContext() : { ok: false, message: '请选择同一个已物化 WorkItem Plan 下的 CREATED 任务' };
      if (startButton) startButton.disabled = selectedCount === 0 || batchBusy;
      if (dagStartButton) {
        dagStartButton.disabled = selectedCount === 0 || batchBusy || !dagContext.ok;
        dagStartButton.title = dagContext.ok ? '将所选任务作为同一个 WorkItem Plan 的 DAG execution run 启动' : dagContext.message;
      }
      if (deleteButton) deleteButton.disabled = selectedCount === 0 || batchBusy;
      if (clearButton) clearButton.disabled = selectedCount === 0 || batchBusy;
      if (selectVisibleButton) selectVisibleButton.disabled = batchBusy || visibleCreatedTaskIds().length === 0;
      if (selectWorkItemDagButton) {
        selectWorkItemDagButton.disabled = batchBusy || currentWorkItemDagCreatedTaskIds().length === 0;
      }
    }

    function renderBoard() {
      pruneSelectedTaskIds();
      const board = document.querySelector('#task-board');
      const groupedView = state.taskBoardView === 'workItem';
      board.className = groupedView ? 'task-board task-board--work-items' : 'task-board';
      board.innerHTML = groupedView ? renderWorkItemGroupedBoard() : TASK_STATUS_GROUPS.map(renderStatusGroupLane).join('');
      document.querySelectorAll('[data-task-id]').forEach((item) => {
        item.addEventListener('click', () => selectTask(item.dataset.taskId));
        item.addEventListener('keydown', (event) => {
          if (!['Enter', ' '].includes(event.key)) return;
          event.preventDefault();
          selectTask(item.dataset.taskId);
        });
      });
      document.querySelectorAll('[data-task-select]').forEach((input) => {
        input.addEventListener('click', (event) => event.stopPropagation());
        input.addEventListener('change', (event) => {
          event.stopPropagation();
          toggleTaskSelection(input.dataset.taskSelectId, input.checked);
        });
      });
      document.querySelectorAll('[data-task-delete]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          deleteTaskById(button.dataset.taskDeleteId);
        });
      });
      renderTaskBatchBar();
    }

    async function loadBoard() {
      if (!state.selectedProjectId) {
        state.tasksByStatus = Object.fromEntries(STATUSES.map((status) => [status, []]));
        state.workItems = [];
        state.selectedTaskWorkItemId = 'ALL';
        state.selectedTaskIds.clear();
        renderSummary();
        renderTaskBoardViewToggle();
        renderFilters();
        renderBoard();
        document.querySelector('#last-refresh').textContent = '请先创建或选择项目';
        return;
      }
      state.workItems = await fetchWorkItemSummariesForSelectedProject();
      if (state.selectedTaskWorkItemId !== 'ALL' && !state.workItems.some((item) => item.id === state.selectedTaskWorkItemId)) {
        state.selectedTaskWorkItemId = 'ALL';
      }
      const entries = await Promise.all(STATUSES.map(async (status) => {
        let path = `/projects/${state.selectedProjectId}/tasks?status=${encodeURIComponent(status)}&limit=200`;
        if (state.selectedTaskWorkItemId !== 'ALL') {
          path += `&work_item_id=${encodeURIComponent(state.selectedTaskWorkItemId)}`;
        }
        const tasks = await api(path);
        return [status, tasks];
      }));
      state.tasksByStatus = Object.fromEntries(entries);
      renderSummary();
      renderTaskBoardViewToggle();
      renderFilters();
      renderBoard();
      const refreshTime = new Date().toLocaleTimeString();
      document.querySelector('#last-refresh').textContent = `刷新于 ${refreshTime}`;
    }

    function shortId(value) {
      const text = String(value || '');
      return text.length > 12 ? `${text.slice(0, 8)}…${text.slice(-4)}` : text;
    }

    function workItemPlanState(item) {
      return item?.current_plan_id ? 'WITH_PLAN' : 'NO_PLAN';
    }

    function workItemSearchText(item) {
      return [item.title, item.description, item.id, item.status, item.current_plan_id]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
    }

    function filteredWorkItems() {
      const search = state.workItemSearch.trim().toLowerCase();
      return state.workItems.filter((item) => {
        if (state.workItemStatusFilter !== 'ALL' && item.status !== state.workItemStatusFilter) return false;
        if (state.workItemPlanFilter !== 'ALL' && workItemPlanState(item) !== state.workItemPlanFilter) return false;
        return !search || workItemSearchText(item).includes(search);
      });
    }

    function workItemStatusOptions() {
      return [...new Set(state.workItems.map((item) => item.status).filter(Boolean))].sort();
    }

    function workItemListSummary(item) {
      return item?.list_summary || null;
    }

    function workItemProgress(item) {
      return workItemListSummary(item)?.progress || null;
    }

    function isWorkItemDone(item) {
      const progress = workItemProgress(item);
      if (progress && progress.total_steps > 0 && progress.completed_steps >= progress.total_steps) return true;
      return ['approved', 'materialized', 'completed', 'COMPLETED'].includes(item.status);
    }

    function isWorkItemFailed(item) {
      const progress = workItemProgress(item);
      if (progress && (progress.failed_steps || 0) > 0) return true;
      return ['failed', 'FAILED', 'rejected', 'REJECTED', 'partially_failed'].includes(item.status);
    }

    function workItemSummaryCounts() {
      const total = state.workItems.length;
      const withPlan = state.workItems.filter((item) => workItemPlanState(item) === 'WITH_PLAN').length;
      const done = state.workItems.filter(isWorkItemDone).length;
      const failed = state.workItems.filter(isWorkItemFailed).length;
      const blocked = state.workItems.filter((item) => (workItemProgress(item)?.blocked_steps || 0) > 0).length;
      return {
        total,
        withPlan,
        noPlan: total - withPlan,
        active: Math.max(total - done - failed, 0),
        done,
        blocked,
      };
    }

    function selectedWorkItem() {
      return state.workItems.find((item) => item.id === state.selectedWorkItemId) || null;
    }

    function selectedWorkItemPlanId() {
      return state.selectedWorkItemPlanDetail?.plan?.id
        || state.selectedWorkItemOverview?.current_plan?.id
        || selectedWorkItem()?.current_plan_id
        || null;
    }

    function workItemBasePath() {
      if (!state.selectedProjectId || !state.selectedWorkItemId) return null;
      return `/projects/${state.selectedProjectId}/work-items/${encodeURIComponent(state.selectedWorkItemId)}`;
    }

    function workItemMaterializationMode() {
      const value = document.querySelector('#work-item-materialization-mode')?.value || state.selectedWorkItemMaterializationMode || 'multi_task';
      return MATERIALIZATION_MODES.includes(value) ? value : 'multi_task';
    }

    function rememberWorkItemMaterializationMode(mode) {
      state.selectedWorkItemMaterializationMode = MATERIALIZATION_MODES.includes(mode) ? mode : 'multi_task';
    }

    function workItemParallelizationMode() {
      const value = document.querySelector('#work-item-parallelization-mode')?.value || state.selectedWorkItemParallelizationMode || 'balanced';
      return PARALLELIZATION_MODES.includes(value) ? value : 'balanced';
    }

    function parallelizationModeLabel(mode) {
      const labels = {
        conservative: 'Conservative / 保守',
        balanced: 'Balanced / 均衡',
        maximize_safe: 'Maximize safe / 最大安全并行',
      };
      return labels[mode] || mode || 'balanced';
    }

    function parallelizationModeDescription(mode) {
      const descriptions = {
        conservative: '保留旧式严格依赖和优化前 waves，用于回退或排查。',
        balanced: '默认安全优化：typed deps、诊断和轻量 contract 转换。',
        maximize_safe: '尽可能增加安全并行度，同时继续遵守 hard deps、资源锁和 human gate。',
      };
      return descriptions[mode] || descriptions.balanced;
    }

    function rememberWorkItemParallelizationMode(mode) {
      state.selectedWorkItemParallelizationMode = PARALLELIZATION_MODES.includes(mode) ? mode : 'balanced';
      localStorage.setItem('workItemParallelizationMode', state.selectedWorkItemParallelizationMode);
    }

    function workItemMaterializationAutoStart() {
      return Boolean(document.querySelector('#work-item-materialization-auto-start')?.checked);
    }

    function workItemMaterializationMaxParallel() {
      const value = document.querySelector('#work-item-materialization-max-parallel')?.value;
      const parsed = Number.parseInt(value || '', 10);
      return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
    }

    function updateWorkItemMaterializationAutoStartFields() {
      const checkbox = document.querySelector('#work-item-materialization-auto-start');
      const maxParallel = document.querySelector('#work-item-materialization-max-parallel');
      if (!checkbox || !maxParallel) return;
      maxParallel.disabled = checkbox.disabled || !checkbox.checked;
    }

    function closePlanningEventSource() {
      if (state.planningEventSource) {
        state.planningEventSource.close();
        state.planningEventSource = null;
      }
    }

    function resetWorkItemPlanGenerationStream() {
      closePlanningEventSource();
      state.planningJob = null;
      state.planningEvents = [];
      state.planningStartedAt = null;
    }

    function closeTaskExecutionEventSource() {
      if (state.taskExecutionEventSource) {
        state.taskExecutionEventSource.close();
        state.taskExecutionEventSource = null;
      }
      state.taskExecutionConnectionState = 'closed';
    }

    function resetTaskExecutionStream() {
      closeTaskExecutionEventSource();
      state.taskExecutionEvents = [];
      state.taskExecutionLastEventId = null;
      state.taskExecutionConnectionState = 'closed';
      state.taskExecutionStreamTaskId = null;
      state.taskExecutionStartedAt = null;
      state.taskExecutionLastHeartbeatAt = null;
      state.taskExecutionRefreshPending = false;
    }

    function isTaskExecutionActive(status) {
      return ['QUEUED', 'RUNNING', 'WAITING_FOR_APPROVAL', 'NEEDS_HUMAN', 'BLOCKED_BY_RESOURCE_LOCK'].includes(status);
    }

    function isTaskExecutionTerminal(status) {
      return ['SUCCEEDED', 'FAILED', 'CANCELLED', 'DEAD_LETTER'].includes(status);
    }

    function renderSelectedTaskDetail() {
      if (!state.selectedTaskDetail) return;
      renderDetail(state.selectedTaskDetail, state.selectedTaskWorkflowDefinition || null);
    }

    function resetSelectedWorkItemPlanningState() {
      state.selectedWorkItemPlanDetail = null;
      state.selectedWorkItemApprovals = [];
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemReparallelizationPreview = null;
      state.selectedWorkItemAutoStartError = null;
      state.selectedWorkItemStructure = null;
      state.selectedWorkItemExecutionPlan = null;
      state.selectedWorkItemExecutionMap = null;
      state.selectedWorkItemExecutionRun = null;
      state.selectedWorkItemExecutionDetail = null;
      state.selectedWorkItemPatchQueue = null;
      state.selectedWorkItemIntegrationStatus = null;
      state.selectedWorkItemDeliveryReport = null;
      state.workItemActionPending = false;
      resetWorkItemPlanGenerationStream();
    }

    async function optionalApi(path) {
      try {
        return await api(path);
      } catch (error) {
        if (error.status === 404) return null;
        throw error;
      }
    }

    function setWorkItemActionPending(isPending) {
      state.workItemActionPending = isPending;
      renderWorkItemActions();
      renderWorkItemPlanDetail();
      renderWorkItemApprovals();
      renderWorkItemMaterializedTasks();
      renderWorkItemIntegration();
    }

    function renderWorkItemPlanGenerationStream() {
      renderWorkItemActions();
    }

    function workItemPlanGenerationEventMessage(event) {
      return event?.message || event?.data?.message || event?.type || 'Plan 生成状态已更新。';
    }

    function workItemPlanGenerationElapsedLabel(event) {
      const elapsed = event?.data?.elapsed_seconds;
      if (Number.isFinite(elapsed)) return `已等待 ${elapsed} 秒`;
      if (event?.created_at) return formatDateTime(event.created_at);
      return '-';
    }

    function workItemMutationMessageKind(error) {
      return error.status === 400 || error.status === 409 ? 'warn' : 'bad';
    }

    async function refreshSelectedWorkItemAfterMutation() {
      const workItemId = state.selectedWorkItemId;
      await loadWorkItems();
      if (workItemId && state.workItems.some((item) => item.id === workItemId)) {
        await selectWorkItem(workItemId, { navigateToDetail: false });
      }
    }

    function renderWorkItemPageMode() {
      const listView = document.querySelector('#work-item-list-view');
      const detailView = document.querySelector('#work-item-detail-view');
      const showingDetail = Boolean(state.selectedWorkItemId);
      if (listView) listView.hidden = showingDetail;
      if (detailView) detailView.hidden = !showingDetail;
    }

    function renderWorkItemList() {
      renderWorkItemPageMode();
      const target = document.querySelector('#work-item-list');
      const summaryTarget = document.querySelector('#work-item-summary');
      const filterSummary = document.querySelector('#work-item-filter-summary');
      const searchInput = document.querySelector('#work-item-search');
      const statusFilter = document.querySelector('#work-item-status-filter');
      const planFilter = document.querySelector('#work-item-plan-filter');
      if (!target) return;
      if (searchInput && searchInput.value !== state.workItemSearch) searchInput.value = state.workItemSearch;
      if (statusFilter) {
        const options = ['ALL', ...workItemStatusOptions()];
        statusFilter.innerHTML = options.map((status) => `
          <option value="${escapeHtml(status)}" ${status === state.workItemStatusFilter ? 'selected' : ''}>${escapeHtml(status === 'ALL' ? '全部状态' : status)}</option>
        `).join('');
      }
      if (planFilter) planFilter.value = state.workItemPlanFilter;
      const counts = workItemSummaryCounts();
      if (summaryTarget) {
        summaryTarget.innerHTML = `
          <article class="panel summary-card"><span class="muted">Total</span><strong>${escapeHtml(counts.total)}</strong><small class="muted">全部 WorkItems</small></article>
          <article class="panel summary-card"><span class="muted">Active</span><strong>${escapeHtml(counts.active)}</strong><small class="muted">待推进</small></article>
          <article class="panel summary-card"><span class="muted">With Plan</span><strong>${escapeHtml(counts.withPlan)}</strong><small class="muted">已生成 Plan</small></article>
          <article class="panel summary-card"><span class="muted">No Plan</span><strong>${escapeHtml(counts.noPlan)}</strong><small class="muted">待拆分</small></article>
          <article class="panel summary-card"><span class="muted">Done</span><strong>${escapeHtml(counts.done)}</strong><small class="muted">已完成/批准</small></article>
          <article class="panel summary-card"><span class="muted">Blocked</span><strong>${escapeHtml(counts.blocked)}</strong><small class="muted">存在阻塞步骤</small></article>
        `;
      }
      if (!state.selectedProjectId) {
        if (filterSummary) filterSummary.innerHTML = '<span class="muted">请先创建或选择项目。</span>';
        target.innerHTML = '<p class="muted">请先创建或选择项目。</p>';
        return;
      }
      const items = filteredWorkItems();
      const selectedHidden = state.selectedWorkItemId && !items.some((item) => item.id === state.selectedWorkItemId);
      if (filterSummary) {
        filterSummary.innerHTML = `
          <span class="muted">显示 ${escapeHtml(items.length)} / ${escapeHtml(state.workItems.length)} 个 WorkItems</span>
          ${selectedHidden ? '<span class="badge warn">当前选中项被筛选隐藏</span>' : ''}
        `;
      }
      if (!state.workItems.length) {
        target.innerHTML = '<p class="muted">当前项目暂无 WorkItem。</p>';
        return;
      }
      if (!items.length) {
        target.innerHTML = '<p class="muted">没有符合筛选条件的 WorkItem。</p>';
        return;
      }
      target.innerHTML = `
        <table class="workflow-definition-table workflow-definition-table--work-items">
          <thead>
            <tr>
              <th class="work-item-title-cell">WorkItem</th>
              <th class="work-item-status-cell">状态</th>
              <th class="work-item-plan-cell">Plan</th>
              <th class="work-item-progress-cell">完成度</th>
              <th class="work-item-signal-cell">当前推进</th>
              <th class="work-item-time-cell">更新时间</th>
              <th class="work-item-id-cell">ID</th>
            </tr>
          </thead>
          <tbody>
            ${items.map((item) => {
              const summary = workItemListSummary(item) || {};
              const progress = summary.progress || {};
              const blockingReason = (progress.blocking_reasons || [])[0] || '';
              const progressLabel = summary.progress
                ? `${progress.progress_percent || 0}% · ${progress.completed_steps || 0}/${progress.total_steps || 0}`
                : '暂无执行进度';
              return `
                <tr class="work-item-row ${item.id === state.selectedWorkItemId ? 'selected' : ''}" data-work-item-id="${escapeHtml(item.id)}">
                  <td class="work-item-title-cell">
                    <strong class="workflow-table-title">${escapeHtml(item.title)}</strong>
                    <div class="workflow-table-description workflow-table-clamp work-item-rich-text">${renderDisplayText(item.description || '无描述')}</div>
                  </td>
                  <td class="work-item-status-cell">
                    <span class="badge ${badgeClass(item.status)}">${escapeHtml(item.status)}</span>
                  </td>
                  <td class="work-item-plan-cell">
                    <span class="badge ${item.current_plan_id ? 'primary-soft' : 'neutral'}">${escapeHtml(item.current_plan_id ? '已生成 Plan' : '未生成 Plan')}</span>
                  </td>
                  <td class="work-item-progress-cell">
                    <strong>${escapeHtml(progressLabel)}</strong>
                    <div class="work-item-card-meta muted">
                      <span>运行 ${escapeHtml(progress.running_steps || 0)}</span>
                      <span>阻塞 ${escapeHtml(progress.blocked_steps || 0)}</span>
                      <span>失败 ${escapeHtml(summary.failed_task_count || progress.failed_steps || 0)}</span>
                    </div>
                  </td>
                  <td class="work-item-signal-cell">
                    <div class="workflow-table-clamp">${escapeHtml(summary.next_action || '暂无下一步')}</div>
                    <small class="muted">${escapeHtml(progress.current_step || progress.current_delivery_phase || progress.current_process_phase || '-')}</small>
                    ${blockingReason ? `<div><span class="badge warn">${escapeHtml(blockingReason)}</span></div>` : ''}
                  </td>
                  <td class="work-item-time-cell workflow-table-time">${escapeHtml(formatDateTime(item.updated_at || item.created_at))}</td>
                  <td class="work-item-id-cell"><span class="badge neutral" title="${escapeHtml(item.id)}">${escapeHtml(shortId(item.id))}</span></td>
                </tr>
              `;
            }).join('')}
          </tbody>
        </table>
      `;
      target.querySelectorAll('[data-work-item-id]').forEach((row) => {
        row.addEventListener('click', () => {
          location.hash = workItemRouteHash(row.dataset.workItemId, 'overview');
        });
      });
    }

    function renderEmptyWorkItemDetail(message = '请选择 WorkItem。') {
      const header = document.querySelector('#work-item-detail-header');
      const subnav = document.querySelector('#work-item-subnav');
      const overview = document.querySelector('#work-item-overview');
      const actions = document.querySelector('#work-item-actions');
      const planDetail = document.querySelector('#work-item-plan-detail');
      const approvals = document.querySelector('#work-item-plan-approvals');
      const packages = document.querySelector('#work-item-packages');
      const preview = document.querySelector('#work-item-materialization-preview');
      const materializedTasks = document.querySelector('#work-item-materialized-tasks');
      const structure = document.querySelector('#work-item-plan-structure');
      const executionMap = document.querySelector('#work-item-execution-map');
      const integration = document.querySelector('#work-item-integration');
      const report = document.querySelector('#work-item-delivery-report');
      if (header) header.innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Workspace</span>
            <h3>选中项工作区</h3>
            <p class="muted">${escapeHtml(message)} 从左侧选择 WorkItem 后，这里会拆分展示 Overview、Pipeline、Plan、执行包、物化任务和诊断信息。</p>
          </div>
        </div>
      `;
      if (subnav) subnav.innerHTML = '';
      document.querySelectorAll('.work-item-subview').forEach((view) => {
        view.hidden = view.id !== 'work-item-view-overview';
      });
      if (overview) overview.innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Overview</span>
            <h3>Overview / 当前状态</h3>
            <p class="muted">${escapeHtml(message)} 从左侧选择 WorkItem 后，这里会展示 Plan、审批、物化和执行信息。</p>
          </div>
        </div>
      `;
      if (actions) actions.innerHTML = '';
      if (planDetail) planDetail.innerHTML = '';
      if (approvals) approvals.innerHTML = '';
      if (packages) packages.innerHTML = '';
      if (preview) preview.innerHTML = '';
      if (materializedTasks) materializedTasks.innerHTML = '';
      if (integration) integration.innerHTML = '';
      if (structure) structure.innerHTML = '';
      if (executionMap) executionMap.innerHTML = '';
      if (report) report.innerHTML = '';
    }

    function renderWorkItemDetailHeader() {
      const target = document.querySelector('#work-item-detail-header');
      if (!target) return;
      const overview = state.selectedWorkItemOverview;
      const item = selectedWorkItem();
      if (!overview && !item) {
        target.innerHTML = '';
        return;
      }
      const workItem = overview?.work_item || item || {};
      const currentPlanId = overview?.current_plan?.id || selectedWorkItemPlanId();
      target.innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Workspace</span>
            <h3>${escapeHtml(workItem.title || '选中项工作区')}</h3>
            <p class="muted">${escapeHtml(workItem.id || state.selectedWorkItemId || '-')} · Plan ${escapeHtml(currentPlanId || '未生成')}</p>
          </div>
          <div class="row">
            <span class="badge ${badgeClass(workItem.status)}">${escapeHtml(workItem.status || '-')}</span>
            <span class="badge primary-soft">${escapeHtml(WORK_ITEM_SUBVIEW_LABELS[state.selectedWorkItemSubview] || state.selectedWorkItemSubview)}</span>
          </div>
        </div>
      `;
    }

    function renderWorkItemSubviewNav() {
      const target = document.querySelector('#work-item-subnav');
      if (!target) return;
      const workItemId = state.selectedWorkItemId;
      if (!workItemId) {
        target.innerHTML = '';
        return;
      }
      target.innerHTML = WORK_ITEM_SUBVIEWS.map((subview) => `
        <a class="work-item-subnav-link ${subview === state.selectedWorkItemSubview ? 'active' : ''}" href="${workItemRouteHash(workItemId, subview)}" data-work-item-subview="${escapeHtml(subview)}">${escapeHtml(WORK_ITEM_SUBVIEW_LABELS[subview] || subview)}</a>
      `).join('');
    }

    function workItemIntegrationStatus() {
      return state.selectedWorkItemIntegrationStatus || {};
    }

    function workItemIntegrationBlocker() {
      return workItemIntegrationStatus().deliveryBlocker
        || state.selectedWorkItemDeliveryReport?.integration?.blockedDetail
        || null;
    }

    function workItemIntegrationPatchSets() {
      return workItemIntegrationStatus().patchSets || [];
    }

    function workItemIntegrationPendingPatchSets() {
      return workItemIntegrationPatchSets().filter((patchSet) => ['pending', 'ready_to_apply'].includes(patchSet.status));
    }

    function isIntegrationRunActive(run) {
      return ['pending', 'running', 'paused_for_drift', 'verifying'].includes(run?.status);
    }

    function patchSetLabel(patchSet) {
      return patchSet.workPackageId || patchSet.work_package_id || patchSet.id || '-';
    }

    function renderPatchSetCards(patchSets, emptyText = '暂无 PatchSet。') {
      if (!patchSets.length) return `<p class="muted">${escapeHtml(emptyText)}</p>`;
      return patchSets.map((patchSet) => {
        const paths = patchSet.affectedPaths || patchSet.affected_paths || [];
        return `
          <article class="artifact stage-card">
            <div class="row spread">
              <div>
                <strong>${escapeHtml(patchSetLabel(patchSet))}</strong>
                <div class="workflow-table-mono muted">${escapeHtml(patchSet.id)}</div>
              </div>
              <span class="badge ${badgeClass(patchSet.status)}">${escapeHtml(patchSet.status || '-')}</span>
            </div>
            <div class="detail-grid">
              <div class="detail-item"><small class="muted">Producing task</small><div class="workflow-table-mono">${escapeHtml(shortId(patchSet.producingTaskId || patchSet.producing_task_id || '-'))}</div></div>
              <div class="detail-item"><small class="muted">Base commit</small><div class="workflow-table-mono">${escapeHtml(shortId(patchSet.baseCommit || patchSet.base_commit || '-'))}</div></div>
              <div class="detail-item"><small class="muted">Risk</small><div>${escapeHtml(patchSet.riskLevel || patchSet.risk_level || '-')}</div></div>
              <div class="detail-item"><small class="muted">Affected paths</small><div>${escapeHtml(paths.length)}</div></div>
            </div>
            ${paths.length ? `<div class="work-item-rich-text muted">${renderDisplayText(paths.slice(0, 6).join('\\n'))}</div>` : ''}
          </article>
        `;
      }).join('');
    }

    function renderIntegrationBlockerCallout({ compact = false } = {}) {
      const blocker = workItemIntegrationBlocker();
      if (!blocker) return '';
      const kind = blocker.code === 'pending_integration' ? 'warn' : (blocker.code === 'integration_running' ? '' : 'bad');
      return `
        <div class="callout ${escapeHtml(kind)} stack">
          <div class="row spread">
            <div>
              <strong>${escapeHtml(blocker.label || '集成状态')}</strong>
              <p class="muted">${escapeHtml(blocker.message || blocker.code || '当前 WorkItem 仍有集成阻塞。')}</p>
            </div>
            <span class="badge ${badgeClass(blocker.code)}">${escapeHtml(blocker.code || '-')}</span>
          </div>
          ${compact ? `
            <div class="work-item-action-bar">
              <a class="button secondary" href="${workItemRouteHash(state.selectedWorkItemId, 'integration')}">查看集成</a>
              <button type="button" data-work-item-integration-start ${state.workItemActionPending ? 'disabled' : ''}>启动集成 / Apply PatchSet</button>
            </div>
          ` : ''}
        </div>
      `;
    }

    function renderWorkItemOverview() {
      const overview = state.selectedWorkItemOverview;
      if (!overview) return renderEmptyWorkItemDetail();
      const progress = overview.progress || {};
      const signal = overview.scheduling_signal || {};
      const parallelizationDiagnostics = overview.parallelization?.diagnostics || overview.parallelization?.parallelizationDiagnostics || null;
      const activeLocksHtml = renderResourceLocks(overview.activeLocks || overview.active_locks || []);
      document.querySelector('#work-item-overview').innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Step 1</span>
            <h3>Overview / 当前状态</h3>
            <p class="muted">${escapeHtml(overview.work_item.id)} · ${escapeHtml(overview.current_plan?.id || '未生成 Plan')}</p>
          </div>
          <span class="badge ${badgeClass(overview.work_item.status)}">${escapeHtml(overview.work_item.status)}</span>
        </div>
        ${renderIntegrationBlockerCallout({ compact: true })}
        <div>
          <strong>${escapeHtml(overview.work_item.title)}</strong>
          <div class="work-item-rich-text muted">${renderRichText(overview.work_item.description || '无描述')}</div>
          <p class="muted">下一步：${escapeHtml(overview.next_action)}</p>
        </div>
        <div class="summary-grid">
          <article class="panel summary-card"><span class="muted">Progress</span><strong>${escapeHtml(progress.progress_percent || 0)}%</strong><small class="muted">${escapeHtml(progress.completed_steps || 0)} / ${escapeHtml(progress.total_steps || 0)} steps</small></article>
          <article class="panel summary-card"><span class="muted">Running</span><strong>${escapeHtml(progress.running_steps || 0)}</strong><small class="muted">当前步骤：${escapeHtml(progress.current_step || '-')}</small></article>
          <article class="panel summary-card"><span class="muted">Blocked</span><strong>${escapeHtml(progress.blocked_steps || 0)}</strong><small class="muted">${escapeHtml((progress.blocking_reasons || [])[0] || '无阻塞')}</small></article>
          <article class="panel summary-card"><span class="muted">Next Action</span><strong>${escapeHtml(overview.next_action)}</strong><small class="muted">Concurrency ${escapeHtml(signal.recommended_concurrency || '-')}</small></article>
        </div>
        <div class="detail-grid">
          <div class="detail-item"><small class="muted">Delivery Phase</small><div>${escapeHtml(progress.current_delivery_phase || '-')}</div></div>
          <div class="detail-item"><small class="muted">Process Phase</small><div>${escapeHtml(progress.current_process_phase || '-')}</div></div>
          <div class="detail-item"><small class="muted">Ready Steps</small><div>${escapeHtml((signal.ready_step_ids || []).length)}</div></div>
          <div class="detail-item"><small class="muted">Failed Tasks</small><div>${escapeHtml((overview.failed_tasks || []).length)}</div></div>
          <div class="detail-item"><small class="muted">Active Locks</small><div>${escapeHtml((overview.activeLocks || overview.active_locks || []).length)}</div></div>
        </div>
        ${renderParallelizationDiagnostics(parallelizationDiagnostics)}
        ${activeLocksHtml}
        <div class="callout row spread">
          <div>
            <strong>拆分任务列表</strong>
            <p class="muted">完整拆分任务列表在“物化任务”视图中展示。</p>
          </div>
          <a class="button secondary" href="${workItemRouteHash(overview.work_item.id, 'tasks')}">查看物化任务</a>
        </div>
        ${(progress.blocking_reasons || []).length ? `<div class="callout"><strong>Blocking reasons</strong>${renderListItems(progress.blocking_reasons)}</div>` : ''}
      `;
    }

    function renderWorkItemIntegration() {
      const target = document.querySelector('#work-item-integration');
      if (!target) return;
      const planId = selectedWorkItemPlanId();
      const status = workItemIntegrationStatus();
      const patchQueue = state.selectedWorkItemPatchQueue || {};
      const patchSets = workItemIntegrationPatchSets();
      const attempts = status.applyAttempts || [];
      const run = status.integrationRun || null;
      const verification = status.fullVerification || null;
      const blocker = workItemIntegrationBlocker();
      const pendingPatchSets = workItemIntegrationPendingPatchSets();
      const activeRun = isIntegrationRunActive(run);
      const disableStart = !planId || !pendingPatchSets.length || activeRun || state.workItemActionPending;
      const patchSetCounts = patchSets.reduce((counts, patchSet) => {
        const key = patchSet.status || 'unknown';
        counts[key] = (counts[key] || 0) + 1;
        return counts;
      }, {});
      target.innerHTML = `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Integration</span>
              <h3>PatchSet 集成 / Integration Arbiter</h3>
              <p class="muted">将隔离 worktree 产出的 PatchSet 应用到目标仓库，并在全量验证通过后允许交付。</p>
            </div>
            <div class="row">
              <span class="badge ${badgeClass(status.deliveryAllowed ? 'ok' : blocker?.code || 'pending')}">${status.deliveryAllowed ? '可交付' : escapeHtml(blocker?.label || '未交付')}</span>
              <span class="badge neutral">${escapeHtml(patchSets.length)} PatchSet</span>
            </div>
          </div>
          ${renderIntegrationBlockerCallout()}
          <div class="work-item-action-bar">
            <button type="button" data-work-item-integration-start ${disableStart ? 'disabled' : ''}>启动集成 / Apply PatchSet</button>
            <button type="button" class="secondary" data-work-item-integration-force ${(!planId || state.workItemActionPending) ? 'disabled' : ''}>强制重新集成</button>
            <a class="button secondary" href="${workItemRouteHash(state.selectedWorkItemId, 'diagnostics')}">查看诊断</a>
          </div>
          <div class="summary-grid">
            <article class="panel summary-card"><span class="muted">Pending</span><strong>${escapeHtml(pendingPatchSets.length)}</strong><small class="muted">待 Integration Arbiter 应用</small></article>
            <article class="panel summary-card"><span class="muted">Applied</span><strong>${escapeHtml(patchSetCounts.applied || 0)}</strong><small class="muted">已应用 PatchSet</small></article>
            <article class="panel summary-card"><span class="muted">Apply attempts</span><strong>${escapeHtml(attempts.length)}</strong><small class="muted">应用尝试记录</small></article>
            <article class="panel summary-card"><span class="muted">Verification</span><strong>${escapeHtml(verification?.status || '-')}</strong><small class="muted">deliveryAllowed=${escapeHtml(status.deliveryAllowed || false)}</small></article>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Latest run</small><div class="workflow-table-mono">${escapeHtml(run?.id || '-')}</div></div>
            <div class="detail-item"><small class="muted">Run status</small><div><span class="badge ${badgeClass(run?.status)}">${escapeHtml(run?.status || '-')}</span></div></div>
            <div class="detail-item"><small class="muted">Attempt</small><div>${escapeHtml(run?.attempt || '-')}</div></div>
            <div class="detail-item"><small class="muted">Current PatchSet</small><div class="workflow-table-mono">${escapeHtml(shortId(run?.currentPatchSetId || '-'))}</div></div>
          </div>
          <details open>
            <summary>PatchSet 队列</summary>
            <div class="detail-grid">
              <div class="detail-item"><small class="muted">Queue source</small><div>${escapeHtml(patchQueue.source || '-')}</div></div>
              <div class="detail-item"><small class="muted">Ready to apply</small><div>${escapeHtml((patchQueue.readyToApply || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Pending/Applying</small><div>${escapeHtml((patchQueue.pending || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Needs repair</small><div>${escapeHtml((patchQueue.needsRepair || []).length)}</div></div>
            </div>
            <div class="artifact-list">${renderPatchSetCards(patchSets)}</div>
          </details>
          <details>
            <summary>Apply attempts / 应用尝试</summary>
            <div class="artifact-list">
              ${attempts.length ? attempts.map((attempt) => `
                <article class="artifact stage-card">
                  <div class="row spread">
                    <strong>${escapeHtml(attempt.patchSetId || attempt.patch_set_id || '-')}</strong>
                    <span class="badge ${badgeClass(attempt.status)}">${escapeHtml(attempt.status || '-')}</span>
                  </div>
                  <div class="detail-grid">
                    <div class="detail-item"><small class="muted">Before</small><div class="workflow-table-mono">${escapeHtml(shortId(attempt.targetCommitBefore || '-'))}</div></div>
                    <div class="detail-item"><small class="muted">After</small><div class="workflow-table-mono">${escapeHtml(shortId(attempt.targetCommitAfter || '-'))}</div></div>
                    <div class="detail-item"><small class="muted">Conflicts</small><div>${escapeHtml((attempt.conflictFiles || []).length)}</div></div>
                    <div class="detail-item"><small class="muted">Created</small><div>${escapeHtml(formatDateTime(attempt.createdAt || attempt.created_at))}</div></div>
                  </div>
                  ${attempt.error ? `<pre class="log-content">${escapeHtml(formatPayload(attempt.error))}</pre>` : ''}
                </article>
              `).join('') : '<p class="muted">暂无 apply attempt；PatchSet 还没有进入真实集成应用流程。</p>'}
            </div>
          </details>
          <details>
            <summary>Raw integration status</summary>
            <pre class="log-content">${escapeHtml(formatPayload(status))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemActions() {
      const target = document.querySelector('#work-item-actions');
      if (!target) return;
      const item = selectedWorkItem();
      if (!state.selectedProjectId || !item) {
        target.innerHTML = '';
        return;
      }
      const planId = selectedWorkItemPlanId();
      const isGeneratingPlan = Boolean(state.planningJob) && !['succeeded', 'failed'].includes(state.planningJob.status);
      const disabled = state.workItemActionPending ? 'disabled' : '';
      const planDisabled = !planId || state.workItemActionPending ? 'disabled' : '';
      const latestPlanningEvent = state.planningEvents[state.planningEvents.length - 1] || null;
      const planningStatus = state.planningJob?.status || latestPlanningEvent?.data?.status || 'queued';
      const planningPanel = state.planningJob ? `
        <section class="callout stack work-item-plan-progress">
          <div class="row">
            <div>
              <h4>Plan 生成动态</h4>
              <p class="muted">${escapeHtml(workItemPlanGenerationEventMessage(latestPlanningEvent))}</p>
            </div>
            <span class="badge ${badgeClass(planningStatus)}">${escapeHtml(planningStatus)}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Job</small><div class="workflow-table-mono">${escapeHtml(shortId(state.planningJob.job_id))}</div></div>
            <div class="detail-item"><small class="muted">事件数</small><div>${escapeHtml(state.planningEvents.length)}</div></div>
            <div class="detail-item"><small class="muted">最新更新</small><div>${escapeHtml(workItemPlanGenerationElapsedLabel(latestPlanningEvent))}</div></div>
          </div>
          <ul class="work-item-plan-progress-events">
            ${(state.planningEvents.slice(-8)).map((event) => `
              <li class="work-item-plan-progress-event">
                <span class="badge ${badgeClass(event.data?.status || event.type)}">${escapeHtml(event.type)}</span>
                <span>${escapeHtml(workItemPlanGenerationEventMessage(event))}</span>
              </li>
            `).join('') || '<li class="muted">等待后台任务返回进度...</li>'}
          </ul>
        </section>
      ` : '';
      target.innerHTML = `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Step 2</span>
              <h3>Plan Pipeline / 拆分 → 审批 → 物化</h3>
              <p class="muted">按阶段生成 Plan、完成审批，并物化为可执行 Task。</p>
            </div>
            <div class="row">
              <span class="badge ${badgeClass(item.status)}">WorkItem ${escapeHtml(item.status)}</span>
              <span class="badge ${badgeClass(state.selectedWorkItemPlanDetail?.plan?.status || 'draft')}">Plan ${escapeHtml(state.selectedWorkItemPlanDetail?.plan?.status || '未生成')}</span>
            </div>
          </div>
          <div class="work-item-section-grid">
            <div class="work-item-action-group">
              <div>
                <h4>1. 拆分</h4>
                <p class="muted">从需求生成可审批、可物化的 Plan。</p>
              </div>
              <button type="button" data-work-item-action="generate-plan" ${disabled}>${isGeneratingPlan ? '生成中...' : '生成拆分 Plan'}</button>
            </div>
            <div class="work-item-action-group">
              <div>
                <h4>2. 审批</h4>
                <p class="muted">批准或拒绝当前 Plan。</p>
              </div>
              <div class="work-item-action-bar">
                <button type="button" data-work-item-action="approve-plan" ${planDisabled}>批准 Plan</button>
                <button type="button" class="secondary" data-work-item-action="reject-plan" ${planDisabled}>拒绝 Plan</button>
              </div>
              <label>拒绝原因
                <input id="work-item-reject-reason" placeholder="拒绝 Plan 时填写（可选）">
              </label>
            </div>
            <div class="work-item-action-group">
              <div>
                <h4>3. 物化</h4>
                <p class="muted">预览并创建实际任务。</p>
              </div>
              <label>物化模式
                <select id="work-item-materialization-mode" ${planDisabled}>
                  ${MATERIALIZATION_MODES.map((mode) => `<option value="${escapeHtml(mode)}" ${mode === state.selectedWorkItemMaterializationMode ? 'selected' : ''}>${escapeHtml(mode)}</option>`).join('')}
                </select>
              </label>
              <label>并行化策略
                <select id="work-item-parallelization-mode" ${planDisabled}>
                  ${PARALLELIZATION_MODES.map((mode) => `<option value="${escapeHtml(mode)}" ${mode === state.selectedWorkItemParallelizationMode ? 'selected' : ''}>${escapeHtml(parallelizationModeLabel(mode))}</option>`).join('')}
                </select>
                <small class="muted">${escapeHtml(parallelizationModeDescription(state.selectedWorkItemParallelizationMode))}</small>
              </label>
              <details class="stack">
                <summary>高级：物化后立即启动 ready 任务</summary>
                <label class="checkbox-label">
                  <input id="work-item-materialization-auto-start" type="checkbox" ${planDisabled}>
                  <span>物化后立即启动当前 Plan 中已 ready 的任务</span>
                </label>
                <label>并行数
                  <input id="work-item-materialization-max-parallel" type="number" min="1" step="1" placeholder="留空则使用默认限制，例如：2" ${planDisabled} disabled>
                </label>
              </details>
              <p class="muted">自动启动会按依赖、资源锁、Runtime Limits 和并发限制启动已物化且 ready 的任务；未 ready 的任务会等待后续 reconciler / worker 继续推进。</p>
              <div class="work-item-action-bar">
                <button type="button" class="secondary" data-work-item-action="preview-materialization" ${planDisabled}>预览物化</button>
                <button type="button" class="secondary" data-work-item-action="reparallelize-plan" ${planDisabled}>重新并行化 Plan / Reparallelize Plan</button>
                <button type="button" data-work-item-action="materialize-plan" ${planDisabled}>物化为任务</button>
              </div>
            </div>
          </div>
          ${planningPanel}
          ${planId ? '' : '<p class="muted">请先生成 Plan，再进行审批或物化。</p>'}
        </section>
      `;
      updateWorkItemMaterializationAutoStartFields();
    }

    function renderWorkItemOpenQuestions(plan) {
      const openQuestions = plan.open_questions || [];
      if (!openQuestions.length) return '';
      const disabled = state.workItemActionPending ? 'disabled' : '';
      return `
        <div class="callout stack">
          <div>
            <strong>Open questions / 待补全问题</strong>
            <p class="muted">补全所有问题后会保存到当前 WorkItem，并在同一会话中重新生成新版 Plan。</p>
          </div>
          <div class="artifact-list">
            ${openQuestions.map((question, index) => `
              <label class="detail-item">
                <small class="muted">Question ${escapeHtml(index + 1)}</small>
                <div class="work-item-rich-text">${renderDisplayText(question)}</div>
                <textarea data-open-question-answer-index="${escapeHtml(index)}" rows="3" placeholder="填写补充信息..." ${disabled}></textarea>
              </label>
            `).join('')}
          </div>
          <button type="button" data-work-item-plan-clarify-submit ${disabled}>提交补充信息并重新生成 Plan</button>
        </div>
      `;
    }

    function workItemPlanExecutionPlan(detail) {
      return detail?.executionPlan || detail?.execution_plan || detail?.plan?.raw_plan?.executionPlan || detail?.plan?.raw_plan?.execution_plan || null;
    }

    function renderWorkItemPlanParallelization(detail) {
      const plan = detail?.plan || {};
      const openQuestions = plan.open_questions || [];
      const executionPlan = workItemPlanExecutionPlan(detail);
      if (!executionPlan) {
        const message = openQuestions.length
          ? '当前 PLAN 仍有待澄清问题；提交答案后会重新生成最终 PLAN，并在最终 PLAN 中持久化并行执行 DAG。'
          : '当前 PLAN 未满足 execution plan compiler policy，将在物化时使用 fallback 策略。';
        return `<div class="callout ${openQuestions.length ? 'warn' : ''}"><strong>PLAN 并行化 / Execution DAG</strong><p class="muted">${escapeHtml(message)}</p></div>`;
      }
      const packages = diagnosticList(executionPlan.packages);
      const waves = diagnosticList(executionPlan.waves);
      const dependencyEdges = diagnosticList(executionPlan.dependencyEdges || executionPlan.dependency_edges);
      const conflictEdges = diagnosticList(executionPlan.conflictEdges || executionPlan.conflict_edges);
      const metadata = diagnosticObject(executionPlan.metadata);
      const diagnostics = executionPlan.parallelizationDiagnostics || metadata.parallelizationDiagnostics || metadata.parallelization_diagnostics || null;
      const parallelizationMode = executionPlan.parallelizationMode || metadata.parallelizationMode || metadata.parallelization_mode || 'balanced';
      const beforeOptimization = executionPlan.beforeOptimization || metadata.beforeOptimization || metadata.before_optimization || null;
      const afterOptimization = executionPlan.afterOptimization || metadata.afterOptimization || metadata.after_optimization || null;
      const waveSizes = waves.map((wave) => diagnosticList(wave.packageIds || wave.package_ids).length).filter((size) => size > 0);
      return `
        <div class="callout stack">
          <div>
            <strong>PLAN 并行化 / Execution DAG</strong>
            <p class="muted">最终 PLAN 已持久化并行执行结构；物化阶段会消费这里的 packages、dependency edges 和 waves。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Parallelization mode</small><div>${escapeHtml(parallelizationModeLabel(parallelizationMode))}</div></div>
            <div class="detail-item"><small class="muted">Max parallelism</small><div>${escapeHtml(executionPlan.maxParallelism || executionPlan.max_parallelism || '-')}</div></div>
            <div class="detail-item"><small class="muted">Packages</small><div>${escapeHtml(packages.length)}</div></div>
            <div class="detail-item"><small class="muted">Waves</small><div>${escapeHtml(waves.length)}</div></div>
            <div class="detail-item"><small class="muted">Wave sizes</small><div>${escapeHtml(waveSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Dependency / conflict edges</small><div>${escapeHtml(`${dependencyEdges.length} / ${conflictEdges.length}`)}</div></div>
          </div>
          ${renderParallelCapacityCallout(parallelizationMode, diagnostics)}
          ${renderParallelizationOptimizationComparison(beforeOptimization, afterOptimization)}
          ${renderParallelizationDiagnostics(diagnostics)}
          ${renderOptimizationEdgeDiagnostics(diagnostics)}
          ${renderPreviewConflictEdges({ executionPlan })}
        </div>
      `;
    }

    function renderWorkItemPlanDetail() {
      const target = document.querySelector('#work-item-plan-detail');
      if (!target) return;
      const detail = state.selectedWorkItemPlanDetail;
      if (!detail) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">Step 3</span>
                <h3>Plan & Human Gates / Plan 详情与审批</h3>
                <p class="muted">暂无 Plan 详情。先在 Plan Pipeline 中生成拆分 Plan。</p>
              </div>
            </div>
          </section>
        `;
        return;
      }
      const plan = detail.plan || {};
      const groups = detail.grouped_steps || [];
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Step 3</span>
              <h3>Plan & Human Gates / Plan 详情与审批</h3>
              <p class="muted">Plan v${escapeHtml(plan.version)} · ${escapeHtml(plan.id)}</p>
            </div>
            <span class="badge ${badgeClass(plan.status)}">${escapeHtml(plan.status)}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Complexity</small><div>${escapeHtml(plan.complexity_size)} / ${escapeHtml(plan.complexity_score)}</div></div>
            <div class="detail-item"><small class="muted">Strategy</small><div>${escapeHtml(plan.decomposition_strategy)}</div></div>
            <div class="detail-item"><small class="muted">Validation</small><div>${escapeHtml(plan.validation_status)}</div></div>
            <div class="detail-item"><small class="muted">Steps</small><div>${escapeHtml((detail.steps || []).length)}</div></div>
          </div>
          <div class="callout"><strong>Requirement summary</strong><div class="work-item-rich-text">${renderRichText(plan.requirement_summary)}</div></div>
          ${renderWorkItemOpenQuestions(plan)}
          ${renderWorkItemPlanParallelization(detail)}
          ${(plan.risks || []).length ? `<div class="callout"><strong>Risks</strong>${renderRichListItems(plan.risks)}</div>` : ''}
          ${(plan.human_gates || []).length ? `<div class="callout"><strong>Human gates</strong>${renderRichListItems(plan.human_gates)}</div>` : ''}
          ${(plan.validation_errors || []).length ? `<div class="callout"><strong>Validation errors</strong>${renderRichListItems(plan.validation_errors)}</div>` : ''}
          <div class="artifact-list">
            ${groups.length ? groups.map((group) => `
              <article class="artifact stage-card">
                <div class="row">
                  <strong>${escapeHtml(group.delivery_phase_name || group.delivery_phase_id || 'Delivery phase')} / ${escapeHtml(group.process_phase_name || group.process_phase_id || 'Process phase')}</strong>
                  <span class="badge neutral">${escapeHtml((group.steps || []).length)} steps</span>
                </div>
                ${(group.steps || []).map((step) => `
                  <div class="detail-item">
                    <small class="muted">${escapeHtml(step.step_key)} · ${escapeHtml(step.risk_level)}${step.human_gate_required ? ' · Human gate' : ''}</small>
                    <div>${escapeHtml(step.title)}</div>
                    <div class="work-item-rich-text">${renderDisplayText(step.description)}</div>
                  </div>
                `).join('')}
              </article>
            `).join('') : '<p class="muted">暂无拆分步骤。</p>'}
          </div>
          <details>
            <summary>Raw plan JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(plan.raw_plan || plan))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemApprovals() {
      const target = document.querySelector('#work-item-plan-approvals');
      if (!target) return;
      if (!selectedWorkItemPlanId()) {
        target.innerHTML = '';
        return;
      }
      const approvals = state.selectedWorkItemApprovals || [];
      const planningGateMode = state.humanGatePolicy?.config?.work_item_planning?.human_gate_mode || null;
      const planGates = state.selectedWorkItemPlanDetail?.plan?.human_gates || [];
      const emptyApprovalMessage = planningGateMode === 'always_skip'
        ? 'WorkItem planning Human Gates 已全局跳过；pending planning gate 不会阻塞物化。'
        : (planGates.length ? '暂无审批记录。' : '当前 Plan 不需要 planning Human Gate。');
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Gate Review</span>
              <h3>审批记录 / Human Gates</h3>
              <p class="muted">${escapeHtml(planningGateMode === 'always_skip' ? emptyApprovalMessage : '批准 pending gate 后才能继续物化。')}</p>
            </div>
            <span class="badge neutral">${escapeHtml(approvals.length)} records</span>
          </div>
          <div class="artifact-list">
            ${approvals.length ? approvals.map((record) => `
              <article class="artifact stage-card ${escapeHtml(record.approval_status)}">
                <div class="row">
                  <div>
                    <strong>${escapeHtml(record.gate_stage)}</strong>
                    <div class="work-item-rich-text muted">${renderDisplayText(record.required_reason)}</div>
                  </div>
                  <span class="badge ${badgeClass(record.approval_status)}">${escapeHtml(record.approval_status)}</span>
                </div>
                <div class="detail-grid">
                  <div class="detail-item"><small class="muted">Approver</small><div>${escapeHtml(record.approver || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Comment</small><div class="work-item-rich-text">${renderDisplayText(record.comment || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Requested</small><div>${escapeHtml(formatDateTime(record.requested_at))}</div></div>
                  <div class="detail-item"><small class="muted">Decided</small><div>${escapeHtml(formatDateTime(record.decided_at))}</div></div>
                </div>
              ${(record.related_step_ids || []).length ? `<div class="work-item-rich-text muted">Related steps: ${escapeHtml(record.related_step_ids.join(', '))}</div>` : ''}
                ${record.approval_status === 'PENDING' ? `<button type="button" data-work-item-gate-stage="${escapeHtml(record.gate_stage)}" ${state.workItemActionPending ? 'disabled' : ''}>批准 Gate</button>` : ''}
              </article>
            `).join('') : `<p class="muted">${escapeHtml(emptyApprovalMessage)}</p>`}
          </div>
        </section>
      `;
    }

    function diagnosticList(value) {
      return Array.isArray(value) ? value : [];
    }

    function diagnosticObject(value) {
      return value && typeof value === 'object' ? value : {};
    }

    function parallelizationWaveSizes(diagnostics) {
      return diagnosticList(diagnostics?.waveSizes || diagnostics?.wave_sizes);
    }

    function parallelizationMaxWaveSize(diagnostics, waveSizes = null) {
      const explicit = diagnostics?.maxWaveSize ?? diagnostics?.max_wave_size;
      if (Number.isFinite(Number(explicit))) return Number(explicit);
      const sizes = waveSizes || parallelizationWaveSizes(diagnostics);
      return sizes.length ? Math.max(...sizes.map((size) => Number(size) || 0)) : 0;
    }

    function isParallelCapacityUnderutilized(mode, diagnostics) {
      if (!diagnostics || mode !== 'maximize_safe') return false;
      const maxParallelism = Number(diagnostics.maxParallelism ?? diagnostics.max_parallelism ?? 0);
      return maxParallelism > 1 && parallelizationMaxWaveSize(diagnostics) <= 1;
    }

    function normalizedSerializationReasonLabel(reason) {
      const labels = {
        linear_hard_dependency_chain: 'Hard dependency chain',
        capacity_underutilized: 'Capacity underutilized',
        broad_path_overlap: 'Broad path overlap',
        blocking_conflict: 'Blocking path/resource conflict',
        human_gate: 'Human gate',
        human_gate_required: 'Human gate required',
        human_gate_pending: 'Human gate pending',
        non_contractable_role: 'Role cannot be safely contract-softened',
        high_risk_package: 'High-risk package',
        high_risk_capability: 'High-risk capability',
        blocking_artifact: 'Blocking artifact ownership',
        same_exact_path: 'Same exact owned path',
        explicit_manifest_write: 'Explicit manifest/lockfile write',
        final_gate_required: 'Final integration/verification gate',
        inferred_manifest_artifact: 'Inferred manifest/lockfile ownership',
        broad_context_owned_artifact: 'Broad context owned artifact',
        broad_or_inferred_artifact: 'Broad or inferred artifact ownership',
      };
      return labels[reason] || String(reason || 'Other serialization reason').replace(/_/g, ' ');
    }

    function diagnosticPackageIds(item) {
      return diagnosticList(item?.packageIds || item?.package_ids || [item?.packageId || item?.package_id].filter(Boolean));
    }

    function diagnosticEdgeCount(item) {
      const explicit = item?.count;
      if (Number.isFinite(Number(explicit))) return Number(explicit);
      const packageIds = diagnosticPackageIds(item);
      return packageIds.length || 1;
    }

    function renderParallelCapacityCallout(mode, diagnostics) {
      if (!diagnostics) return '';
      const waveSizes = parallelizationWaveSizes(diagnostics);
      const maxParallelism = diagnostics.maxParallelism ?? diagnostics.max_parallelism ?? '-';
      const maxWaveSize = parallelizationMaxWaveSize(diagnostics, waveSizes) || '-';
      const underutilized = isParallelCapacityUnderutilized(mode, diagnostics);
      return `
        <div class="callout stack ${underutilized ? 'warn' : ''}">
          <div>
            <strong>Parallel capacity vs actual wave width / 并行容量与实际宽度</strong>
            <p class="muted">${underutilized
              ? 'Maximize Safe 有并行容量，但当前 Plan 仍被 hard dependencies、blocking conflicts、human gate 或资源约束串行化。'
              : '展示编译后的最大并行容量与实际 wave 宽度。'}</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Max parallelism</small><div>${escapeHtml(maxParallelism)}</div></div>
            <div class="detail-item"><small class="muted">Actual max wave width</small><div>${escapeHtml(maxWaveSize)}</div></div>
            <div class="detail-item"><small class="muted">Wave sizes</small><div>${escapeHtml(waveSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Hard dependencies</small><div>${escapeHtml(diagnostics.hardDependencyCount ?? diagnostics.hard_dependency_count ?? 0)}</div></div>
            <div class="detail-item"><small class="muted">Blocking conflicts</small><div>${escapeHtml(diagnostics.blockingConflictCount ?? diagnostics.blocking_conflict_count ?? 0)}</div></div>
            <div class="detail-item"><small class="muted">Critical path</small><div>${escapeHtml(diagnostics.criticalPathLength ?? diagnostics.critical_path_length ?? '-')}</div></div>
          </div>
          ${underutilized ? `<p class="muted">Reason: ${escapeHtml(diagnostics.hardDependencyCount ?? 0)} hard deps + ${escapeHtml(diagnostics.blockingConflictCount ?? 0)} blocking conflicts.</p>` : ''}
        </div>
      `;
    }

    function collectOptimizerReasonItems(diagnostics) {
      const lightweight = diagnosticObject(diagnostics?.lightweightContract || diagnostics?.lightweight_contract);
      const rewrite = diagnosticObject(diagnostics?.maximizeSafeRewrite || diagnostics?.maximize_safe_rewrite);
      const skippedEdges = diagnosticList(lightweight.skippedEdges || lightweight.skipped_edges);
      const preservedHardBlockers = diagnosticList(rewrite.preservedHardBlockers || rewrite.preserved_hard_blockers);
      return [
        ...skippedEdges.map((edge) => ({
          type: edge.reason || edge.skipReason || edge.skip_reason || 'skipped_edge',
          message: edge.message || edge.reasonMessage || edge.reason_message || '',
          packageIds: [edge.upstreamPackageId || edge.upstream_package_id, edge.downstreamPackageId || edge.downstream_package_id].filter(Boolean),
          count: 1,
        })),
        ...preservedHardBlockers.map((blocker) => ({
          type: blocker.preservationReason || blocker.preservation_reason || blocker.reason || 'preserved_hard_blocker',
          message: blocker.message || blocker.reason || '',
          packageIds: [blocker.leftPackageId || blocker.left_package_id, blocker.rightPackageId || blocker.right_package_id].filter(Boolean),
          count: 1,
        })),
      ];
    }

    function renderTopSerializationReasons(diagnostics) {
      if (!diagnostics) return '';
      const reasonMap = new Map();
      const addReason = (item) => {
        const type = item.type || item.reason || item.message || 'serialization_reason';
        const existing = reasonMap.get(type) || { type, count: 0, messages: [], packageIds: new Set(), path: item.path || null };
        existing.count += diagnosticEdgeCount(item);
        const message = item.message || item.reason || '';
        if (message && existing.messages.length < 3) existing.messages.push(message);
        diagnosticPackageIds(item).forEach((packageId) => existing.packageIds.add(packageId));
        if (!existing.path && item.path) existing.path = item.path;
        reasonMap.set(type, existing);
      };
      diagnosticList(diagnostics.bottlenecks).forEach(addReason);
      collectOptimizerReasonItems(diagnostics).forEach(addReason);
      const reasons = [...reasonMap.values()].sort((left, right) => right.count - left.count).slice(0, 5);
      if (!reasons.length) return '';
      return `
        <details open>
          <summary>Top serialization reasons / 串行原因 Top ${escapeHtml(reasons.length)}</summary>
          <div class="artifact-list">
            ${reasons.map((reason) => `
              <article class="artifact stage-card">
                <div class="row spread">
                  <strong>${escapeHtml(normalizedSerializationReasonLabel(reason.type))}</strong>
                  <span class="badge neutral">${escapeHtml(reason.count)} hit${reason.count === 1 ? '' : 's'}</span>
                </div>
                ${reason.messages.length ? `<div class="work-item-rich-text muted">${renderDisplayText(reason.messages[0])}</div>` : ''}
                ${reason.path ? `<div class="workflow-table-mono muted">${escapeHtml(reason.path)}</div>` : ''}
                ${reason.packageIds.size ? `<div class="muted">Packages: ${escapeHtml([...reason.packageIds].slice(0, 8).join(', '))}</div>` : ''}
              </article>
            `).join('')}
          </div>
        </details>
      `;
    }

    function renderDiagnosticEdge(edge) {
      const upstream = edge.upstreamPackageId || edge.upstream_package_id || edge.leftPackageId || edge.left_package_id || '-';
      const downstream = edge.downstreamPackageId || edge.downstream_package_id || edge.rightPackageId || edge.right_package_id || '-';
      const reason = edge.reason || edge.preservationReason || edge.preservation_reason || edge.message || '';
      return `<li><span class="workflow-table-mono">${escapeHtml(upstream)} → ${escapeHtml(downstream)}</span>${reason ? ` <span class="muted">${escapeHtml(normalizedSerializationReasonLabel(reason))}</span>` : ''}</li>`;
    }

    function renderOptimizationEdgeDiagnostics(diagnostics) {
      if (!diagnostics) return '';
      const lightweight = diagnosticObject(diagnostics.lightweightContract || diagnostics.lightweight_contract);
      const rewrite = diagnosticObject(diagnostics.maximizeSafeRewrite || diagnostics.maximize_safe_rewrite);
      const transformedEdges = diagnosticList(lightweight.transformedEdges || lightweight.transformed_edges);
      const skippedEdges = diagnosticList(lightweight.skippedEdges || lightweight.skipped_edges);
      const downgradedConflicts = diagnosticList(rewrite.downgradedConflicts || rewrite.downgraded_conflicts);
      const preservedHardBlockers = diagnosticList(rewrite.preservedHardBlockers || rewrite.preserved_hard_blockers);
      const total = transformedEdges.length + skippedEdges.length + downgradedConflicts.length + preservedHardBlockers.length;
      if (!total) return '';
      return `
        <div class="callout stack">
          <div>
            <strong>Edge optimization diagnostics / Edge softening 诊断</strong>
            <p class="muted">展示哪些 dependency/conflict 已被安全 softening 或 downgrade，以及哪些仍必须保持 hard。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Edges softened</small><div>${escapeHtml(transformedEdges.length)}</div></div>
            <div class="detail-item"><small class="muted">Edges skipped</small><div>${escapeHtml(skippedEdges.length)}</div></div>
            <div class="detail-item"><small class="muted">Conflicts downgraded</small><div>${escapeHtml(downgradedConflicts.length)}</div></div>
            <div class="detail-item"><small class="muted">Hard blockers kept</small><div>${escapeHtml(preservedHardBlockers.length)}</div></div>
          </div>
          ${transformedEdges.length ? `<details><summary>Softened edges</summary><ul>${transformedEdges.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
          ${skippedEdges.length ? `<details open><summary>Skipped edges / cannot soften</summary><ul>${skippedEdges.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
          ${downgradedConflicts.length ? `<details><summary>Downgraded conflicts</summary><ul>${downgradedConflicts.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
          ${preservedHardBlockers.length ? `<details open><summary>Preserved hard blockers</summary><ul>${preservedHardBlockers.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
        </div>
      `;
    }

    function renderParallelizationDiagnostics(diagnostics) {
      if (!diagnostics) return '';
      const waveSizes = parallelizationWaveSizes(diagnostics);
      const bottlenecks = diagnosticList(diagnostics.bottlenecks);
      const suggestions = diagnosticList(diagnostics.suggestions);
      return `
        <div class="callout stack">
          <div>
            <strong>Plan parallelization diagnostics / 并行诊断</strong>
            <p class="muted">解释编译后的 Wave 宽度、利用率，以及哪些依赖/资源/人工门禁限制了并行。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Max parallelism</small><div>${escapeHtml(diagnostics.maxParallelism ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Actual max wave width</small><div>${escapeHtml(parallelizationMaxWaveSize(diagnostics, waveSizes) || '-')}</div></div>
            <div class="detail-item"><small class="muted">Wave sizes</small><div>${escapeHtml(waveSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Average wave size</small><div>${escapeHtml(diagnostics.averageWaveSize ?? diagnostics.average_wave_size ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Utilization</small><div>${escapeHtml(diagnostics.parallelismUtilization ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Critical path</small><div>${escapeHtml(diagnostics.criticalPathLength ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Hard / Soft deps</small><div>${escapeHtml(`${diagnostics.hardDependencyCount ?? 0} / ${diagnostics.softDependencyCount ?? 0}`)}</div></div>
            <div class="detail-item"><small class="muted">Blocking / warning conflicts</small><div>${escapeHtml(`${diagnostics.blockingConflictCount ?? 0} / ${diagnostics.warningConflictCount ?? 0}`)}</div></div>
          </div>
          ${renderTopSerializationReasons(diagnostics)}
          ${bottlenecks.length ? `<details><summary>Raw bottlenecks / 原始瓶颈</summary>${renderRichListItems(bottlenecks.map((item) => `${normalizedSerializationReasonLabel(item.type || item.reason)}: ${item.message || item.reason || ''}`))}</details>` : ''}
          ${suggestions.length ? `<details open><summary>Suggestions / 优化建议</summary>${renderRichListItems(suggestions.map((item) => `${item.type || 'suggestion'}: ${item.message || ''}`))}</details>` : ''}
        </div>
      `;
    }

    function optimizationWaveSizes(optimization) {
      return optimization?.waveSizes || optimization?.wave_sizes || (optimization?.waves || []).map((wave) => wave.size ?? (wave.packageIds || wave.package_ids || []).length);
    }

    function renderParallelizationOptimizationComparison(before, after) {
      if (!before && !after) return '';
      const beforeSizes = optimizationWaveSizes(before);
      const afterSizes = optimizationWaveSizes(after);
      const beforeCount = before?.waveCount ?? before?.wave_count ?? beforeSizes.length;
      const afterCount = after?.waveCount ?? after?.wave_count ?? afterSizes.length;
      const beforeMax = before?.maxWaveSize ?? before?.max_wave_size ?? (beforeSizes.length ? Math.max(...beforeSizes) : 0);
      const afterMax = after?.maxWaveSize ?? after?.max_wave_size ?? (afterSizes.length ? Math.max(...afterSizes) : 0);
      return `
        <div class="callout stack">
          <div>
            <strong>Before / After optimization waves</strong>
            <p class="muted">对比优化前后的 wave 数量和实际 wave 宽度；运行时仍会继续遵守 hard deps、human gate、资源锁和 maxParallel。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Before waves</small><div>${escapeHtml(beforeCount || '-')}</div></div>
            <div class="detail-item"><small class="muted">Before sizes</small><div>${escapeHtml(beforeSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Before max width</small><div>${escapeHtml(beforeMax || '-')}</div></div>
            <div class="detail-item"><small class="muted">After waves</small><div>${escapeHtml(afterCount || '-')}</div></div>
            <div class="detail-item"><small class="muted">After sizes</small><div>${escapeHtml(afterSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">After max width</small><div>${escapeHtml(afterMax || '-')}</div></div>
          </div>
        </div>
      `;
    }

    function previewExecutionPlan(preview) {
      return preview?.executionPlan || preview?.execution_plan || null;
    }

    function executionPlanPackages(preview) {
      const plan = previewExecutionPlan(preview);
      return diagnosticList(plan?.packages);
    }

    function packageIdentity(packageItem) {
      return packageItem?.id || packageItem?.packageId || packageItem?.package_id || packageItem?.workPackageId || packageItem?.work_package_id || '-';
    }

    function packageDisplayName(packageItem) {
      return packageItem?.title || packageItem?.name || packageIdentity(packageItem);
    }

    function uniqueStrings(values) {
      return [...new Set(diagnosticList(values).filter(Boolean).map((value) => String(value)))];
    }

    function packageOwnershipPaths(packageItem) {
      const metadata = diagnosticObject(packageItem?.metadata);
      const hints = diagnosticObject(packageItem?.isolationHints || packageItem?.isolation_hints);
      const hintMetadata = diagnosticObject(hints.metadata);
      const executionPlanHints = diagnosticObject(hints.executionPlan || hints.execution_plan);
      const sources = [packageItem, metadata, hintMetadata, executionPlanHints];
      const pick = (key, snakeKey) => uniqueStrings(sources.flatMap((source) => diagnosticList(source?.[key] || source?.[snakeKey])));
      return {
        ownedPaths: pick('ownedPaths', 'owned_paths'),
        readOnlyPaths: pick('readOnlyPaths', 'read_only_paths'),
        mustNotModify: pick('mustNotModify', 'must_not_modify'),
      };
    }

    function isManifestLikePath(path) {
      const normalized = String(path || '').replaceAll('\\\\', '/').toLowerCase();
      return /(^|\/)(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb|requirements\.txt|pyproject\.toml|poetry\.lock|cargo\.toml|cargo\.lock|go\.mod|go\.sum|gemfile|gemfile\.lock)$/.test(normalized);
    }

    function conflictPathFromReason(reason) {
      const text = String(reason || '');
      const markers = [
        'Manifest/lockfile path requires serialized ownership:',
        'Both packages own overlapping path:',
        'Shared broad affected path:',
        'shared path:',
      ];
      for (const marker of markers) {
        const index = text.toLowerCase().indexOf(marker.toLowerCase());
        if (index >= 0) return text.slice(index + marker.length).trim().replace(/[.。]$/, '');
      }
      return null;
    }

    function deriveSharedManifestOwnership(preview) {
      const groups = new Map();
      const ensureGroup = (path) => {
        if (!groups.has(path)) groups.set(path, { path, ownedBy: new Set(), readOnlyBy: new Set(), mustNotModifyBy: new Set(), conflictPackages: new Set() });
        return groups.get(path);
      };
      executionPlanPackages(preview).forEach((packageItem) => {
        const label = `${packageIdentity(packageItem)} · ${packageDisplayName(packageItem)}`;
        const paths = packageOwnershipPaths(packageItem);
        paths.ownedPaths.filter(isManifestLikePath).forEach((path) => ensureGroup(path).ownedBy.add(label));
        paths.readOnlyPaths.filter(isManifestLikePath).forEach((path) => ensureGroup(path).readOnlyBy.add(label));
        paths.mustNotModify.filter(isManifestLikePath).forEach((path) => ensureGroup(path).mustNotModifyBy.add(label));
      });
      diagnosticList(previewExecutionPlan(preview)?.conflictEdges || previewExecutionPlan(preview)?.conflict_edges).forEach((conflict) => {
        const path = conflictPathFromReason(conflict.reason);
        if (!path || !isManifestLikePath(path)) return;
        const group = ensureGroup(path);
        [conflict.leftPackageId || conflict.left_package_id, conflict.rightPackageId || conflict.right_package_id].filter(Boolean).forEach((packageId) => {
          group.conflictPackages.add(packageId);
          if (!group.ownedBy.size) group.ownedBy.add(packageId);
        });
      });
      return [...groups.values()].filter((group) => group.ownedBy.size > 1 || group.conflictPackages.size > 1);
    }

    function renderSharedManifestOwnership(preview) {
      const groups = deriveSharedManifestOwnership(preview);
      if (!groups.length) return '';
      return `
        <div class="callout stack warn">
          <div>
            <strong>Shared manifest / lockfile ownership</strong>
            <p class="muted">这些 dependency/config 文件被多个 package 共同 owned，可能导致 maximize_safe 仍然串行。</p>
          </div>
          <div class="artifact-list">
            ${groups.map((group) => `
              <article class="artifact stage-card">
                <div class="row spread">
                  <strong class="workflow-table-mono">${escapeHtml(group.path)}</strong>
                  <span class="badge warn">shared owned</span>
                </div>
                <div class="detail-grid">
                  <div class="detail-item"><small class="muted">Owned by</small><div>${escapeHtml([...group.ownedBy].join(', ') || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Read-only by</small><div>${escapeHtml([...group.readOnlyBy].join(', ') || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Must not modify by</small><div>${escapeHtml([...group.mustNotModifyBy].join(', ') || '-')}</div></div>
                </div>
              </article>
            `).join('')}
          </div>
        </div>
      `;
    }

    function renderPreviewConflictEdges(preview) {
      const conflicts = diagnosticList(previewExecutionPlan(preview)?.conflictEdges || previewExecutionPlan(preview)?.conflict_edges);
      if (!conflicts.length) return '';
      return `
        <details open class="callout stack">
          <summary>Execution plan conflict edges / 冲突边</summary>
          <div class="artifact-list">
            ${conflicts.slice(0, 30).map((conflict) => `
              <article class="artifact stage-card">
                <div class="row spread">
                  <strong>${escapeHtml(conflict.leftPackageId || conflict.left_package_id || '-')} ↔ ${escapeHtml(conflict.rightPackageId || conflict.right_package_id || '-')}</strong>
                  <span class="badge ${badgeClass(conflict.severity || 'warning')}">${escapeHtml(conflict.severity || 'warning')}</span>
                </div>
                <small class="muted">${escapeHtml(conflict.conflictType || conflict.conflict_type || 'conflict')}</small>
                <div class="work-item-rich-text">${renderDisplayText(conflict.reason || '')}</div>
              </article>
            `).join('')}
          </div>
          ${conflicts.length > 30 ? `<p class="muted">Only first 30 conflict edges are shown. Full payload remains in Preview JSON.</p>` : ''}
        </details>
      `;
    }

    function renderWorkItemReparallelizationPreview() {
      const preview = state.selectedWorkItemReparallelizationPreview;
      if (!preview) return '';
      const executionPlan = preview.executionPlan || preview.execution_plan || null;
      const diagnostics = preview.diagnostics || executionPlan?.parallelizationDiagnostics || executionPlan?.parallelization_diagnostics || null;
      const parallelizationMode = executionPlan?.parallelizationMode || executionPlan?.parallelization_mode || diagnostics?.parallelizationMode || 'maximize_safe';
      const changes = diagnosticList(preview.changes);
      return `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">PLAN reparallelization</span>
              <h3>重新并行化 Plan 预览</h3>
              <p class="muted">调用 /reparallelize 重新编译当前 Plan 的 execution DAG；preview-only 不会创建任务或新 Plan 版本。</p>
            </div>
            <span class="badge ${badgeClass(preview.persisted ? 'persisted' : 'preview')}">${preview.persisted ? 'persisted' : 'preview-only'}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Source plan</small><div class="workflow-table-mono">${escapeHtml(shortId(preview.sourcePlanId || preview.source_plan_id || '-'))}</div></div>
            <div class="detail-item"><small class="muted">Result plan</small><div class="workflow-table-mono">${escapeHtml(shortId(preview.planId || preview.plan_id || '-'))}</div></div>
            <div class="detail-item"><small class="muted">Mode</small><div>${escapeHtml(parallelizationModeLabel(parallelizationMode))}</div></div>
            <div class="detail-item"><small class="muted">Changes</small><div>${escapeHtml(changes.length)}</div></div>
          </div>
          ${renderParallelCapacityCallout(parallelizationMode, diagnostics)}
          ${renderParallelizationOptimizationComparison(preview.beforeOptimization || preview.before_optimization, preview.afterOptimization || preview.after_optimization)}
          ${renderParallelizationDiagnostics(diagnostics)}
          ${renderOptimizationEdgeDiagnostics(diagnostics)}
          ${renderPreviewConflictEdges({ executionPlan })}
          ${changes.length ? `<details open><summary>Plan changes / 变更摘要</summary>${renderRichListItems(changes.map((change) => `${change.type || change.kind || 'change'}: ${change.message || change.summary || formatPayload(change)}`))}</details>` : ''}
          <details>
            <summary>Reparallelize JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(preview))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemMaterializationPreview() {
      const target = document.querySelector('#work-item-materialization-preview');
      if (!target) return;
      const preview = state.selectedWorkItemMaterializationPreview;
      const previewError = state.selectedWorkItemMaterializationPreviewError;
      if (previewError) {
        target.innerHTML = `
          ${renderWorkItemReparallelizationPreview()}
          <section class="work-item-module danger">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">Step 4</span>
                <h3>Execution & Delivery / 物化与执行</h3>
                <p class="muted">物化预览未写入任何任务。请处理以下问题后重试。</p>
              </div>
            </div>
            <p>${escapeHtml(previewError)}</p>
          </section>
        `;
        return;
      }
      if (!preview) {
        target.innerHTML = renderWorkItemReparallelizationPreview();
        return;
      }
      const taskSpecs = preview.task_specs || [];
      const dependencies = preview.dependencies || [];
      const warnings = preview.warnings || [];
      const diagnostics = preview.parallelizationDiagnostics || preview.parallelization_diagnostics || preview.parallelization_policy?.parallelizationDiagnostics || null;
      const parallelizationMode = preview.parallelizationMode || preview.parallelization_mode || preview.parallelization_policy?.parallelizationMode || 'balanced';
      const beforeOptimization = preview.beforeOptimization || preview.before_optimization || preview.executionPlan?.beforeOptimization || preview.execution_plan?.beforeOptimization || null;
      const afterOptimization = preview.afterOptimization || preview.after_optimization || preview.executionPlan?.afterOptimization || preview.execution_plan?.afterOptimization || null;
      target.innerHTML = `
        ${renderWorkItemReparallelizationPreview()}
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Step 4</span>
              <h3>Execution & Delivery / 物化预览</h3>
              <p class="muted">仅预览即将创建的任务规格和依赖关系，不会写入 Task 或关联记录。</p>
            </div>
            <span class="badge neutral">${escapeHtml(taskSpecs.length)} tasks</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Parallelization mode</small><div>${escapeHtml(parallelizationModeLabel(parallelizationMode))}</div></div>
            <div class="detail-item"><small class="muted">Task Specs</small><div>${escapeHtml(taskSpecs.length)}</div></div>
            <div class="detail-item"><small class="muted">Dependencies</small><div>${escapeHtml(dependencies.length)}</div></div>
            <div class="detail-item"><small class="muted">Warnings</small><div>${escapeHtml(warnings.length)}</div></div>
          </div>
          <p class="muted">${escapeHtml(parallelizationModeDescription(parallelizationMode))}</p>
          ${renderParallelCapacityCallout(parallelizationMode, diagnostics)}
          ${renderParallelizationOptimizationComparison(beforeOptimization, afterOptimization)}
          ${renderParallelizationDiagnostics(diagnostics)}
          ${renderOptimizationEdgeDiagnostics(diagnostics)}
          ${renderSharedManifestOwnership(preview)}
          ${renderPreviewConflictEdges(preview)}
          ${renderMaterializationPreviewParallelBoard(taskSpecs)}
          ${dependencies.length ? `<div><strong>Dependencies</strong><ul>${dependencies.map((dependency) => `
            <li>${escapeHtml(dependency.upstream_task_key || dependency.source_upstream_plan_step_id || '-')} → ${escapeHtml(dependency.downstream_task_key || dependency.source_downstream_plan_step_id || '-')} <span class="muted">${escapeHtml(dependency.dependency_type || '')}</span></li>
          `).join('')}</ul></div>` : '<p class="muted">无任务依赖。</p>'}
          ${warnings.length ? `<div><strong>Warnings</strong>${renderRichListItems(warnings)}</div>` : ''}
          <details>
            <summary>Preview JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(preview))}</pre>
          </details>
        </section>
      `;
    }

    function renderExecutionRunProgressSummary(execution) {
      if (!execution) return '';
      const selectedTaskIds = executionTaskIdList(execution.selectedTaskIds || execution.selected_task_ids);
      if (!selectedTaskIds.length) return '';
      const blockedDetails = executionTaskIdList(execution.blockedTaskDetails || execution.blocked_task_details);
      const waiting = { dependencies: 0, human: 0, resource: 0, capacity: 0, other: 0 };
      blockedDetails.forEach((item) => {
        const category = executionWaitingCategory(item.reason);
        waiting[category] = (waiting[category] || 0) + 1;
      });
      const running = executionTaskIdList(execution.runningTaskIds || execution.running_task_ids).length;
      const succeeded = executionTaskIdList(execution.succeededTaskIds || execution.succeeded_task_ids).length;
      const failed = executionTaskIdList(execution.failedTaskIds || execution.failed_task_ids).length;
      const total = selectedTaskIds.length;
      const statusText = execution.status ? ` · ${execution.status}` : '';
      return `
        <div class="callout stack">
          <div>
            <strong>执行计划进度${escapeHtml(statusText)}</strong>
            <p class="muted">已纳入执行的任务会保持原主状态；未 ready 的 CREATED 任务按依赖和调度条件自动续跑。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">已完成</small><div>${escapeHtml(succeeded)} / ${escapeHtml(total)}</div></div>
            <div class="detail-item"><small class="muted">执行中</small><div>${escapeHtml(running)}</div></div>
            <div class="detail-item"><small class="muted">失败</small><div>${escapeHtml(failed)}</div></div>
            <div class="detail-item"><small class="muted">等待依赖</small><div>${escapeHtml(waiting.dependencies || 0)}</div></div>
            <div class="detail-item"><small class="muted">等待 human gate</small><div>${escapeHtml(waiting.human || 0)}</div></div>
            <div class="detail-item"><small class="muted">等待资源锁</small><div>${escapeHtml(waiting.resource || 0)}</div></div>
            <div class="detail-item"><small class="muted">等待并发槽位</small><div>${escapeHtml(waiting.capacity || 0)}</div></div>
          </div>
        </div>
      `;
    }

    function executionRunActionLabel(action) {
      const labels = {
        wait_running_tasks: '等待运行任务',
        continue_ready_tasks: '继续 Ready 任务',
        resolve_human_gate: '处理 human gate',
        release_or_wait_resource_lock: '等待/释放资源锁',
        retry_failed_tasks: '重试失败任务',
        cancel_available: '可取消执行',
        completed: '已完成',
        failed_terminal: '失败终态',
        no_action_available: '暂无可用操作',
      };
      return labels[action] || action || '-';
    }

    function blockedCategoryLabel(category) {
      const labels = {
        dependency: '依赖',
        resource: '资源锁',
        capacity: '并发容量',
        human: 'Human gate',
        hard_failed: '上游失败',
        unknown: '未知',
      };
      return labels[category] || category || '未知';
    }

    function renderExecutionRunTaskList(title, tasks) {
      const list = Array.isArray(tasks) ? tasks : [];
      if (!list.length) return '';
      return `
        <div>
          <strong>${escapeHtml(title)}</strong>
          <ul>${list.slice(0, 5).map((task) => `<li>${escapeHtml(task.title || task.id)} <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status || '-')}</span></li>`).join('')}</ul>
          ${list.length > 5 ? `<p class="muted">另有 ${escapeHtml(list.length - 5)} 个任务。</p>` : ''}
        </div>
      `;
    }

    function renderExecutionRunDetailPanel(detail) {
      if (!detail?.execution) return renderExecutionRunProgressSummary(state.selectedWorkItemExecutionRun);
      const execution = detail.execution;
      const nextAction = detail.nextAction || detail.next_action || {};
      const blockedDetails = detail.blockedDetails || detail.blocked_details || [];
      const humanGates = detail.humanGates || detail.human_gates || [];
      const resourceLocks = detail.resourceLocks || detail.resource_locks || [];
      const retryableTaskIds = detail.retryableTaskIds || detail.retryable_task_ids || [];
      const total = (detail.tasks || []).length || executionTaskIdList(execution.selectedTaskIds || execution.selected_task_ids).length;
      const runId = execution.executionRunId || execution.execution_run_id || execution.workflowId || execution.workflow_id || '-';
      const canContinue = Boolean(detail.continuable) && !state.workItemActionPending;
      const canCancel = Boolean(detail.cancellable) && !state.workItemActionPending;
      const canRetry = retryableTaskIds.length > 0 && !state.workItemActionPending;
      const categoryBadges = blockedDetails.length
        ? `<div class="task-parallel-badges">${blockedDetails.slice(0, 8).map((item) => `<span class="badge ${item.category === 'resource' || item.category === 'human' ? 'warn' : 'neutral'}">${escapeHtml(blockedCategoryLabel(item.category))}: ${escapeHtml(shortId(item.taskId || item.task_id || '-'))}</span>`).join('')}</div>`
        : '<p class="muted">当前没有 blocked detail。</p>';
      return `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Execution Run</span>
              <h3>Execution Run 控制面</h3>
              <p class="muted">后端聚合当前 run 状态、阻塞原因和下一步动作，UI 不再自行拼接多组底层接口。</p>
            </div>
            <span class="badge ${badgeClass(execution.status)}">${escapeHtml(execution.status || '-')}</span>
          </div>
          <div class="callout stack">
            <div>
              <strong>Next action：${escapeHtml(executionRunActionLabel(nextAction.action))}</strong>
              <p class="muted">${escapeHtml(nextAction.reason || nextAction.label || '暂无下一步说明。')}</p>
            </div>
            <div class="work-item-action-bar">
              <button type="button" data-work-item-execution-continue ${canContinue ? '' : 'disabled'}>Continue</button>
              <button type="button" class="secondary" data-work-item-execution-retry ${canRetry ? '' : 'disabled'}>Retry failed</button>
              <button type="button" class="secondary" data-work-item-execution-cancel ${canCancel ? '' : 'disabled'}>Cancel</button>
            </div>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Run</small><div>${escapeHtml(shortId(runId))}</div></div>
            <div class="detail-item"><small class="muted">Tasks</small><div>${escapeHtml(total)}</div></div>
            <div class="detail-item"><small class="muted">Running</small><div>${escapeHtml((detail.running || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Succeeded</small><div>${escapeHtml((detail.succeeded || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Failed</small><div>${escapeHtml((detail.failed || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Blocked</small><div>${escapeHtml((detail.blocked || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Human gates</small><div>${escapeHtml(humanGates.length)}</div></div>
            <div class="detail-item"><small class="muted">Resource locks</small><div>${escapeHtml(resourceLocks.length)}</div></div>
          </div>
          ${categoryBadges}
          ${renderExecutionRunTaskList('Running tasks', detail.running)}
          ${renderExecutionRunTaskList('Blocked tasks', detail.blocked)}
          ${humanGates.length ? `<details><summary>Related human gates</summary><ul>${humanGates.map((gate) => `<li>${escapeHtml(gate.id)} <span class="badge ${badgeClass(gate.status)}">${escapeHtml(gate.status)}</span> ${escapeHtml(gate.risk_reason || '')}</li>`).join('')}</ul></details>` : ''}
          ${renderResourceLocks(resourceLocks, { title: 'Related resource locks' })}
        </section>
      `;
    }

    function renderWorkItemExecutionRunPanel() {
      return renderExecutionRunDetailPanel(state.selectedWorkItemExecutionDetail);
    }

    function renderWorkItemMaterializedTasks() {
      const target = document.querySelector('#work-item-materialized-tasks');
      if (!target) return;
      const map = state.selectedWorkItemExecutionMap;
      const entries = map?.entries || [];
      if (!selectedWorkItemPlanId()) {
        target.innerHTML = '';
        return;
      }
      const materializedEntries = entries.filter((entry) => entry.task || (entry.pipeline_steps || []).length);
      const autoStartError = state.selectedWorkItemAutoStartError;
      const autoStartErrorCallout = autoStartError ? `
        <div class="callout bad"><strong>自动执行启动失败：</strong>${escapeHtml(autoStartError.reason || '未知错误')}<br><span>Plan 已物化，但自动启动执行工作流失败。请检查 Temporal / worker 状态后手动启动执行。</span></div>
      ` : '';
      if (!materializedEntries.length) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">Execution</span>
                <h3>分拆任务详情</h3>
                <p class="muted">Plan 尚未物化为 Task。物化后这里会显示拆分任务详情。</p>
              </div>
            </div>
            ${autoStartErrorCallout}
          </section>
        `;
        return;
      }
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Execution</span>
              <h3>分拆任务详情</h3>
              <p class="muted">直接查看当前 WorkItem 物化出的 Task、Pipeline Step、指令和执行状态。</p>
            </div>
            <span class="badge neutral">${escapeHtml(materializedEntries.length)} tasks</span>
          </div>
          ${autoStartErrorCallout}
          ${renderWorkItemExecutionRunPanel()}
          <div class="callout stack">
            <div>
              <strong>Ready 任务启动</strong>
              <p class="muted">按依赖、human gate、资源锁和并发限制启动当前可运行的物化任务；下游任务会在依赖完成后继续保持待启动。</p>
            </div>
            <div class="work-item-action-bar">
              <button type="button" class="secondary" data-work-item-plan-start-ready-dry-run ${state.workItemActionPending ? 'disabled' : ''}>预检可启动任务</button>
              <button type="button" data-work-item-plan-start-ready ${state.workItemActionPending ? 'disabled' : ''}>启动 Ready 任务</button>
            </div>
          </div>
          ${renderMaterializedDependencyOverview(materializedEntries)}
          ${renderMaterializedTaskParallelBoard(materializedEntries, state.selectedWorkItemExecutionPlan)}
        </section>
      `;
    }

    function packageDisplayId(packageItem) {
      return packageItem?.packageId || packageItem?.id || '-';
    }

    function packageTitle(packageItem) {
      const hints = packageItem?.isolationHints || {};
      const metadata = hints.metadata || packageItem?.metadata || {};
      return packageItem?.title || metadata.title || metadata.stepTitle || packageDisplayId(packageItem);
    }

    function packageLookup(plan) {
      return new Map((plan?.packages || []).map((packageItem) => [packageDisplayId(packageItem), packageItem]));
    }

    function packageWaveId(packageItem) {
      return packageItem?.waveId || packageItem?.executionWaveId || packageItem?.execution_wave_id || packageItem?.isolationHints?.waveId || packageItem?.isolationHints?.executionPlan?.waveId || 'unassigned';
    }

    function packageParallelGroup(packageItem) {
      const executionHints = packageItem?.isolationHints?.executionPlan || packageItem?.isolation_hints?.executionPlan || {};
      return packageItem?.parallelGroup || packageItem?.parallel_group || executionHints.parallelGroup || executionHints.parallel_group || 'ungrouped';
    }

    function parallelGroupLabel(groupId) {
      if (!groupId || groupId === 'ungrouped' || groupId === 'unassigned') return 'Ungrouped / serial';
      return `Group ${groupId}`;
    }

    function groupItemsByParallelGroup(items, groupAccessor) {
      const groups = new Map();
      (items || []).forEach((item) => {
        const groupId = groupAccessor(item) || 'ungrouped';
        if (!groups.has(groupId)) groups.set(groupId, []);
        groups.get(groupId).push(item);
      });
      return [...groups.entries()].map(([groupId, groupItems]) => ({
        groupId,
        items: groupItems,
        isParallel: groupItems.length > 1 && groupId !== 'ungrouped',
      }));
    }

    function executionPlanWaves(plan) {
      const packages = plan?.packages || [];
      const packageMap = new Map(packages.map((packageItem) => [packageDisplayId(packageItem), packageItem]));
      const waves = [];
      const seenPackages = new Set();
      (plan?.waves || []).forEach((wave, index) => {
        const waveId = wave.id || wave.waveId || `wave-${index}`;
        const packageIds = wave.packageIds || wave.package_ids || [];
        const wavePackages = packageIds.map((packageId) => packageMap.get(packageId)).filter(Boolean);
        wavePackages.forEach((packageItem) => seenPackages.add(packageDisplayId(packageItem)));
        waves.push({
          waveId,
          index: Number.isFinite(Number(wave.index)) ? Number(wave.index) : index,
          maxParallelism: wave.maxParallelism || wave.max_parallelism || null,
          packages: wavePackages,
          groups: groupItemsByParallelGroup(wavePackages, packageParallelGroup),
        });
      });
      const fallbackGroups = new Map();
      packages.forEach((packageItem) => {
        const packageId = packageDisplayId(packageItem);
        if (seenPackages.has(packageId)) return;
        const waveId = packageWaveId(packageItem);
        if (!fallbackGroups.has(waveId)) fallbackGroups.set(waveId, []);
        fallbackGroups.get(waveId).push(packageItem);
      });
      fallbackGroups.forEach((wavePackages, waveId) => {
        waves.push({
          waveId,
          index: waves.length,
          maxParallelism: null,
          packages: wavePackages,
          groups: groupItemsByParallelGroup(wavePackages, packageParallelGroup),
        });
      });
      return waves.sort((left, right) => left.index - right.index || String(left.waveId).localeCompare(String(right.waveId)));
    }

    function groupTaskSpecsByWaveAndParallelGroup(taskSpecs) {
      const waveGroups = new Map();
      (taskSpecs || []).forEach((spec) => {
        const waveId = spec.executionWaveId || spec.execution_wave_id || 'unassigned';
        if (!waveGroups.has(waveId)) waveGroups.set(waveId, []);
        waveGroups.get(waveId).push(spec);
      });
      return [...waveGroups.entries()].map(([waveId, specs], index) => ({
        waveId,
        index,
        specs,
        groups: groupItemsByParallelGroup(specs, (spec) => spec.parallelGroup || spec.parallel_group || 'ungrouped'),
      }));
    }

    function enrichMaterializedEntriesWithExecutionPackage(entries, plan) {
      const packages = plan?.packages || [];
      const byPackageId = packageLookup(plan);
      const byTaskId = new Map(packages.filter((packageItem) => packageItem.materializedTaskId).map((packageItem) => [packageItem.materializedTaskId, packageItem]));
      return (entries || []).map((entry) => {
        const task = entry.task || {};
        const packageId = entry.link?.workPackageId || entry.link?.work_package_id || '';
        const packageItem = byPackageId.get(packageId) || byTaskId.get(task.id) || null;
        return {
          ...entry,
          executionPackage: packageItem,
          executionPackageId: packageDisplayId(packageItem) !== '-' ? packageDisplayId(packageItem) : packageId,
          executionPackageTitle: packageItem ? packageTitle(packageItem) : (entry.plan_step?.title || task.title || '未映射任务'),
          executionWaveId: packageItem ? packageWaveId(packageItem) : 'legacy',
          executionParallelGroup: packageItem ? packageParallelGroup(packageItem) : 'ungrouped',
          executionRole: packageItem?.role || entry.link?.role || '',
        };
      });
    }

    function materializedEntryDependencySummary(entry) {
      return entry.dependencySummary || entry.dependency_summary || {};
    }

    function materializedEntryUpstreamDependencies(entry) {
      return entry.upstreamDependencies || entry.upstream_dependencies || [];
    }

    function materializedEntryDownstreamDependencies(entry) {
      return entry.downstreamDependencies || entry.downstream_dependencies || [];
    }

    function dependencyRelatedTask(dependency) {
      return dependency.relatedTask || dependency.related_task || null;
    }

    function dependencyTaskLabel(taskId, task) {
      if (!task) return shortId(taskId || '-');
      return `${task.title || '未命名任务'} (${shortId(task.id || taskId)})`;
    }

    function materializedDependencyState(entry) {
      const task = entry.task || {};
      const status = task.status || entry.step_status || 'UNKNOWN';
      const summary = materializedEntryDependencySummary(entry);
      const upstreamTotal = Number(summary.upstreamTotal ?? summary.upstream_total ?? 0);
      const upstreamSatisfied = Number(summary.upstreamSatisfied ?? summary.upstream_satisfied ?? 0);
      const upstreamUnsatisfied = Number(summary.upstreamUnsatisfied ?? summary.upstream_unsatisfied ?? 0);
      const blockingReasons = entry.blocking_reasons || entry.blockingReasons || [];
      const executionState = executionRunTaskState(task.id);
      if (status === 'SUCCEEDED') return { key: 'succeeded', label: '已完成', badge: 'ok', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'BLOCKED_BY_RESOURCE_LOCK' || (entry.locks || []).length) return { key: 'resource_blocked', label: '等待资源锁', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'NEEDS_HUMAN' || status === 'WAITING_FOR_APPROVAL') return { key: 'gate_blocked', label: '等待人工审批', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'RETRY_LATER') return { key: 'retry_later', label: '稍后重试', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'RUNNING' || status === 'QUEUED') return { key: 'running', label: '执行中', badge: 'primary-soft', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (executionState?.blockedReason) return { key: `execution_${executionWaitingCategory(executionState.blockedReason)}`, label: `已纳入执行 · ${executionWaitingLabel(executionState.blockedReason)}`, badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (executionState?.included && status === 'CREATED') return { key: 'execution_scheduled', label: '已纳入执行 · 等待调度', badge: 'primary-soft', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (upstreamUnsatisfied > 0) return { key: 'dependency_blocked', label: `等待依赖 ${upstreamSatisfied}/${upstreamTotal}`, badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (blockingReasons.some((reason) => String(reason).toLowerCase().includes('human'))) return { key: 'gate_blocked', label: '等待人工审批', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'CREATED') return { key: 'ready', label: upstreamTotal ? `Ready ${upstreamSatisfied}/${upstreamTotal}` : 'Ready 可启动', badge: 'ok', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      return { key: 'other', label: status, badge: badgeClass(status), upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
    }

    function materializedDependencyCounts(entries) {
      const counts = { ready: 0, dependency_blocked: 0, gate_blocked: 0, resource_blocked: 0, retry_later: 0, running: 0, succeeded: 0, execution_dependencies: 0, execution_human: 0, execution_resource: 0, execution_capacity: 0, execution_scheduled: 0, other: 0 };
      (entries || []).forEach((entry) => {
        const key = materializedDependencyState(entry).key;
        counts[key] = (counts[key] || 0) + 1;
      });
      return counts;
    }

    function renderMaterializedDependencyOverview(entries) {
      const counts = materializedDependencyCounts(entries);
      return `
        <div class="callout stack">
          <div>
            <strong>依赖关系概览</strong>
            <p class="muted">Ready 表示当前可由“启动 Ready 任务”调度；等待依赖的任务会显示还缺哪些上游任务。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Ready 可启动</small><div>${escapeHtml(counts.ready)}</div></div>
            <div class="detail-item"><small class="muted">依赖阻塞</small><div>${escapeHtml(counts.dependency_blocked)}</div></div>
            <div class="detail-item"><small class="muted">等待资源锁</small><div>${escapeHtml(counts.resource_blocked + counts.execution_resource)}</div></div>
            <div class="detail-item"><small class="muted">等待人工</small><div>${escapeHtml(counts.gate_blocked + counts.execution_human)}</div></div>
            <div class="detail-item"><small class="muted">稍后重试</small><div>${escapeHtml(counts.retry_later)}</div></div>
            <div class="detail-item"><small class="muted">执行中</small><div>${escapeHtml(counts.running)}</div></div>
            <div class="detail-item"><small class="muted">已完成</small><div>${escapeHtml(counts.succeeded)}</div></div>
          </div>
        </div>
      `;
    }

    function renderMaterializedTaskDependencies(entry) {
      const upstreamDependencies = materializedEntryUpstreamDependencies(entry);
      const downstreamDependencies = materializedEntryDownstreamDependencies(entry);
      const state = materializedDependencyState(entry);
      if (!upstreamDependencies.length && !downstreamDependencies.length) {
        return '<p class="muted">无任务依赖，可作为根任务启动。</p>';
      }
      const upstreamItems = upstreamDependencies.map((dependency) => {
        const taskId = dependency.upstreamTaskId || dependency.upstream_task_id;
        const relatedTask = dependencyRelatedTask(dependency);
        const done = relatedTask?.status === 'SUCCEEDED';
        return `<li><span class="badge ${done ? 'ok' : 'warn'}">${done ? '✅ 已完成' : '⏳ 未完成'}</span> ${escapeHtml(dependencyTaskLabel(taskId, relatedTask))}</li>`;
      }).join('');
      const downstreamItems = downstreamDependencies.map((dependency) => {
        const taskId = dependency.downstreamTaskId || dependency.downstream_task_id;
        const relatedTask = dependencyRelatedTask(dependency);
        return `<li><span class="badge neutral">下游</span> ${escapeHtml(dependencyTaskLabel(taskId, relatedTask))}</li>`;
      }).join('');
      return `
        <div class="work-item-dependency-panel">
          <div class="work-item-package-meta">
            <span class="badge ${state.badge}">${escapeHtml(state.label)}</span>
            <span class="badge neutral">上游 ${escapeHtml(state.upstreamSatisfied)}/${escapeHtml(state.upstreamTotal)}</span>
            <span class="badge neutral">下游 ${escapeHtml(downstreamDependencies.length)}</span>
          </div>
          ${upstreamItems ? `<details ${state.key === 'dependency_blocked' ? 'open' : ''}><summary>上游依赖</summary><ul>${upstreamItems}</ul></details>` : ''}
          ${downstreamItems ? `<details><summary>下游任务</summary><ul>${downstreamItems}</ul></details>` : ''}
        </div>
      `;
    }

    function renderMaterializationPreviewParallelBoard(taskSpecs) {
      const waves = groupTaskSpecsByWaveAndParallelGroup(taskSpecs);
      if (!waves.length) return '<p class="muted">暂无任务规格。</p>';
      return `
        <div class="callout">
          <strong>并行执行提示</strong>
          <p class="muted">同一 Wave 表示同一依赖层；同一并行 Lane/Group 中的任务是候选并行执行项。实际启动还会受 human gate、资源锁和最大并行数限制。</p>
        </div>
        <div class="work-item-package-board">
          ${waves.map((wave) => `
            <section class="work-item-wave-column" data-preview-wave="${escapeHtml(wave.waveId)}">
              <div class="work-item-wave-header">
                <div>
                  <h4>Wave ${escapeHtml(wave.index + 1)}</h4>
                  <p class="muted">${escapeHtml(wave.waveId)}</p>
                </div>
                <span class="badge primary-soft">${escapeHtml(wave.specs.length)} tasks</span>
              </div>
              ${wave.groups.map((group) => `
                <div class="work-item-parallel-lane" data-preview-parallel-group="${escapeHtml(group.groupId)}">
                  <div class="work-item-parallel-lane-header">
                    <div>
                      <h5>${escapeHtml(parallelGroupLabel(group.groupId))}</h5>
                      <p class="muted">${group.isParallel ? 'Can run in parallel / 候选并行执行' : 'Single package lane / 单任务 Lane'}</p>
                    </div>
                    <span class="badge ${group.isParallel ? 'ok' : 'neutral'}">${group.isParallel ? 'parallel candidate' : 'single'}</span>
                  </div>
                  <div class="work-item-parallel-lane-grid">
                    ${group.items.map((spec) => `
                      <article class="artifact stage-card work-item-package-card ${group.isParallel ? 'work-item-package-card--parallel' : ''}">
                        <div class="row">
                          <div>
                            <strong>${escapeHtml(spec.title || '未命名任务')}</strong>
                            <p class="muted">${escapeHtml(spec.linkType || '-')} · Plan steps: ${escapeHtml((spec.sourcePlanStepIds || []).join(', ') || spec.planStepId || '-')}</p>
                          </div>
                          <span class="badge ${spec.humanGateRequired ? 'warn' : 'neutral'}">${spec.humanGateRequired ? 'Human gate' : 'No gate'}</span>
                        </div>
                        <div class="work-item-rich-text">${renderDisplayText(spec.description || '')}</div>
                        <div class="work-item-package-meta">
                          <span class="badge neutral">Wave ${escapeHtml(spec.executionWaveId || '-')}</span>
                          <span class="badge neutral">Group ${escapeHtml(spec.parallelGroup || 'ungrouped')}</span>
                          ${group.isParallel ? '<span class="badge ok">Can run in parallel</span>' : ''}
                          ${spec.integrationRequired ? '<span class="badge warn">Integration</span>' : ''}
                        </div>
                        <div class="detail-grid">
                          <div class="detail-item"><small class="muted">WorkPackage</small><div class="workflow-table-mono">${escapeHtml(spec.workPackageId || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Execution Wave</small><div>${escapeHtml(spec.executionWaveId || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Role / Group</small><div>${escapeHtml([spec.role, spec.parallelGroup].filter(Boolean).join(' / ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Integration</small><div>${escapeHtml(spec.integrationRequired ? 'required' : 'not required')}</div></div>
                          <div class="detail-item"><small class="muted">Affected Paths</small><div>${escapeHtml((spec.affectedPaths || []).join(', ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Required Capabilities</small><div>${escapeHtml((spec.requiredCapabilities || []).join(', ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Verification Strategy</small><div>${escapeHtml((spec.verificationStrategy || []).join(' / ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Idempotency Key</small><div class="workflow-table-mono">${escapeHtml(spec.idempotencyKey || '-')}</div></div>
                        </div>
                      </article>
                    `).join('')}
                  </div>
                </div>
              `).join('')}
            </section>
          `).join('')}
        </div>
      `;
    }

    function renderMaterializedTaskCard(entry) {
      const task = entry.task || {};
      const pipelineSteps = entry.pipeline_steps || [];
      return `
        <article class="artifact stage-card ${escapeHtml(entry.step_status)}">
          <div class="row">
            <div>
              <strong>${escapeHtml(entry.plan_step?.step_key || '-')} · ${escapeHtml(entry.plan_step?.title || '未命名步骤')}</strong>
              <p class="muted">Task ${escapeHtml(task.id || '未创建')} · ${escapeHtml(task.title || '未命名任务')}</p>
            </div>
            <span class="badge ${badgeClass(task.status || entry.step_status)}">${escapeHtml(task.status || entry.step_status)}</span>
          </div>
          <div class="work-item-package-meta">
            <span class="badge neutral">Wave ${escapeHtml(entry.executionWaveId || 'legacy')}</span>
            <span class="badge neutral">Group ${escapeHtml(entry.executionParallelGroup || 'ungrouped')}</span>
            ${entry.executionRole ? `<span class="badge neutral">role ${escapeHtml(entry.executionRole)}</span>` : ''}
            <span class="badge ${materializedDependencyState(entry).badge}">${escapeHtml(materializedDependencyState(entry).label)}</span>
          </div>
          ${renderMaterializedTaskDependencies(entry)}
          ${renderResourceLocks(entry.locks || [])}
          <div class="work-item-rich-text muted">${renderDisplayText(entry.plan_step?.description || '')}</div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">WorkPackage</small><div class="workflow-table-mono">${escapeHtml(entry.executionPackageId || '-')}</div></div>
            <div class="detail-item"><small class="muted">Package title</small><div>${escapeHtml(entry.executionPackageTitle || '-')}</div></div>
            <div class="detail-item"><small class="muted">Step status</small><div>${escapeHtml(entry.step_status || '-')}</div></div>
            <div class="detail-item"><small class="muted">Task status</small><div>${escapeHtml(task.status || '未创建')}</div></div>
            <div class="detail-item"><small class="muted">Workflow Runs</small><div>${escapeHtml((entry.workflow_runs || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Artifacts</small><div>${escapeHtml((entry.artifacts || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Created</small><div>${escapeHtml(task.created_at || '-')}</div></div>
            <div class="detail-item"><small class="muted">Updated</small><div>${escapeHtml(task.updated_at || '-')}</div></div>
          </div>
          ${pipelineSteps.length ? `
            <details open>
              <summary>Pipeline Steps</summary>
              <div class="artifact-list">
                ${pipelineSteps.map((step) => `
                  <article class="artifact stage-card">
                    <div class="row">
                      <div>
                        <strong>${escapeHtml(step.step_order)}. ${escapeHtml(step.step_name)}</strong>
                        <p class="muted">${escapeHtml(step.workflow_id)}@${escapeHtml(step.workflow_version)} · ${escapeHtml(step.step_key)}</p>
                      </div>
                      <span class="badge ${badgeClass(step.status || 'PENDING')}">${escapeHtml(step.status || 'PENDING')}</span>
                    </div>
                    <div class="detail-grid">
                      <div class="detail-item"><small class="muted">Expected output</small><div class="work-item-rich-text">${renderDisplayText(step.expected_output || '-')}</div></div>
                      <div class="detail-item"><small class="muted">Needs</small><div>${escapeHtml((step.needs || []).join(', ') || '无')}</div></div>
                      <div class="detail-item"><small class="muted">Risk</small><div>${escapeHtml(step.metadata?.riskLevel || '-')}</div></div>
                      <div class="detail-item"><small class="muted">Affected areas</small><div>${escapeHtml((step.metadata?.affectedAreas || []).join(', ') || '-')}</div></div>
                    </div>
                    ${step.instructions ? `<div class="callout"><strong>Instructions</strong><div class="work-item-rich-text">${renderDisplayText(step.instructions)}</div></div>` : ''}
                    ${(step.metadata?.acceptanceCriteria || []).length ? `<div class="callout"><strong>Acceptance criteria</strong>${renderRichListItems(step.metadata.acceptanceCriteria)}</div>` : ''}
                    ${(step.metadata?.verificationStrategy || []).length ? `<div class="callout"><strong>Verification strategy</strong>${renderRichListItems(step.metadata.verificationStrategy)}</div>` : ''}
                  </article>
                `).join('')}
              </div>
            </details>
          ` : '<p class="muted">该任务暂无 Pipeline Step。</p>'}
          <div class="row">
            ${task.id ? `<button type="button" class="secondary" data-work-item-task-view="${escapeHtml(task.id)}">查看完整 Task</button>` : ''}
            ${task.id && task.status === 'FAILED' ? `<button type="button" data-work-item-task-retry="${escapeHtml(task.id)}" ${state.workItemActionPending ? 'disabled' : ''}>重试失败任务</button>` : ''}
            ${task.id && task.status === 'CREATED' ? '<span class="muted">由“启动 Ready 任务”按依赖调度</span>' : ''}
          </div>
        </article>
      `;
    }

    function renderMaterializedTaskParallelBoard(entries, plan) {
      const enrichedEntries = enrichMaterializedEntriesWithExecutionPackage(entries, plan);
      const waveGroups = new Map();
      enrichedEntries.forEach((entry) => {
        const waveId = entry.executionWaveId || 'legacy';
        if (!waveGroups.has(waveId)) waveGroups.set(waveId, []);
        waveGroups.get(waveId).push(entry);
      });
      const planWaveOrder = new Map(executionPlanWaves(plan).map((wave, index) => [wave.waveId, index]));
      const waves = [...waveGroups.entries()].map(([waveId, waveEntries], index) => ({
        waveId,
        index: planWaveOrder.has(waveId) ? planWaveOrder.get(waveId) : 1000 + index,
        entries: waveEntries,
        groups: groupItemsByParallelGroup(waveEntries, (entry) => entry.executionParallelGroup || 'ungrouped'),
      })).sort((left, right) => left.index - right.index || String(left.waveId).localeCompare(String(right.waveId)));
      if (!waves.length) return '<p class="muted">暂无物化任务。</p>';
      return `
        <div class="callout">
          <strong>物化任务并行视图</strong>
          <p class="muted">这里按执行计划的 Wave 和并行 Lane 展示已物化 Task。同一 Lane 中的多个 CREATED 任务是候选并行启动项；实际启动仍以依赖、human gate、资源锁和最大并行数为准。</p>
        </div>
        <div class="work-item-package-board">
          ${waves.map((wave) => {
            const statuses = wave.entries.map((entry) => entry.task?.status || entry.step_status || 'UNKNOWN');
            const running = statuses.filter((status) => status === 'RUNNING' || status === 'QUEUED').length;
            const created = statuses.filter((status) => status === 'CREATED').length;
            const succeeded = statuses.filter((status) => status === 'SUCCEEDED').length;
            return `
              <section class="work-item-wave-column" data-materialized-wave="${escapeHtml(wave.waveId)}">
                <div class="work-item-wave-header">
                  <div>
                    <h4>${wave.waveId === 'legacy' ? 'Legacy / ungrouped tasks' : `Wave ${escapeHtml(wave.index + 1)}`}</h4>
                    <p class="muted">${escapeHtml(wave.waveId)} · ${escapeHtml(wave.groups.length)} lanes</p>
                  </div>
                  <span class="badge primary-soft">${escapeHtml(wave.entries.length)} tasks</span>
                </div>
                <div class="work-item-package-meta">
                  <span class="badge neutral">created ${escapeHtml(created)}</span>
                  <span class="badge neutral">running ${escapeHtml(running)}</span>
                  <span class="badge ok">succeeded ${escapeHtml(succeeded)}</span>
                </div>
                ${wave.groups.map((group) => `
                  <div class="work-item-parallel-lane" data-materialized-parallel-group="${escapeHtml(group.groupId)}">
                    <div class="work-item-parallel-lane-header">
                      <div>
                        <h5>${escapeHtml(parallelGroupLabel(group.groupId))}</h5>
                        <p class="muted">${group.isParallel ? 'Can run in parallel / 候选并行启动' : 'Single package lane / 单任务 Lane'}</p>
                      </div>
                      <span class="badge ${group.isParallel ? 'ok' : 'neutral'}">${group.isParallel ? 'parallel candidate' : 'single'}</span>
                    </div>
                    <div class="work-item-parallel-lane-grid">
                      ${group.items.map(renderMaterializedTaskCard).join('')}
                    </div>
                  </div>
                `).join('')}
              </section>
            `;
          }).join('')}
        </div>
      `;
    }

    function packageReadableLabel(packageItem, fallbackId) {
      if (!packageItem) return fallbackId || '-';
      const id = packageDisplayId(packageItem);
      const title = packageTitle(packageItem);
      return title && title !== id ? `${title} (${id})` : id;
    }

    function renderExecutionPlanWaveBoard(plan) {
      const waves = executionPlanWaves(plan);
      if (!waves.length) return '<p class="muted">暂无 WorkPackage。生成支持 execution_plan 的 Plan 后，这里会显示按 Wave 分组的执行包。</p>';
      return `
        <div class="callout">
          <strong>Wave / Lane 并行说明</strong>
          <p class="muted">同一 Wave 表示同一依赖层；同一 Lane 中的多个 WorkPackage 是 parallel candidate / 候选并行执行项。实际启动仍以依赖、human gate、资源锁和最大并行数为准。</p>
        </div>
        <div class="work-item-package-board" id="work-item-execution-plan-visual">
          ${waves.map((wave) => `
            <section class="work-item-wave-column" data-execution-plan-wave="${escapeHtml(wave.waveId)}">
              <div class="work-item-wave-header">
                <div>
                  <h4>Wave ${escapeHtml(wave.index + 1)}</h4>
                  <p class="muted">${escapeHtml(wave.waveId)}${wave.maxParallelism ? ` · max ${escapeHtml(wave.maxParallelism)}` : ''}</p>
                </div>
                <span class="badge primary-soft">${escapeHtml(wave.packages.length)} packages</span>
              </div>
              ${wave.groups.map((group) => `
                <div class="work-item-parallel-lane" data-execution-plan-parallel-group="${escapeHtml(group.groupId)}">
                  <div class="work-item-parallel-lane-header">
                    <div>
                      <h5>${escapeHtml(parallelGroupLabel(group.groupId))}</h5>
                      <p class="muted">${group.isParallel ? 'Can run in parallel / 候选并行执行' : 'Single package lane / 单包 Lane'}</p>
                    </div>
                    <span class="badge ${group.isParallel ? 'ok' : 'neutral'}">${group.isParallel ? 'parallel candidate' : 'single'}</span>
                  </div>
                  <div class="work-item-parallel-lane-grid">
                    ${group.items.map((packageItem) => {
                      const packageId = packageDisplayId(packageItem);
                      const affectedPaths = packageItem.affectedPaths || [];
                      const capabilities = packageItem.requiredCapabilities || [];
                      const cardClasses = [
                        'work-item-package-card',
                        group.isParallel ? 'work-item-package-card--parallel' : '',
                        packageItem.humanGateRequired ? 'work-item-package-card--gate' : '',
                        packageItem.materializedTaskId ? 'work-item-package-card--materialized' : '',
                      ].filter(Boolean).join(' ');
                      return `
                        <article class="${cardClasses}" data-execution-plan-package="${escapeHtml(packageId)}">
                          <div class="row">
                            <div>
                              <strong>${escapeHtml(packageTitle(packageItem))}</strong>
                              <p class="muted workflow-table-mono">${escapeHtml(packageId)}</p>
                            </div>
                            <span class="badge ${badgeClass(packageItem.status || 'pending')}">${escapeHtml(packageItem.status || 'pending')}</span>
                          </div>
                          <div class="work-item-package-meta">
                            <span class="badge neutral">Wave ${escapeHtml(wave.waveId)}</span>
                            <span class="badge neutral">Group ${escapeHtml(packageParallelGroup(packageItem))}</span>
                            ${group.isParallel ? '<span class="badge ok">Can run in parallel</span>' : ''}
                            <span class="badge neutral">role ${escapeHtml(packageItem.role || '-')}</span>
                            <span class="badge neutral">type ${escapeHtml(packageItem.taskType || '-')}</span>
                            <span class="badge ${packageItem.humanGateRequired ? 'warn' : 'neutral'}">${packageItem.humanGateRequired ? 'Human gate' : 'No gate'}</span>
                            ${packageItem.materializedTaskId ? `<span class="badge ok">Task ${escapeHtml(shortId(packageItem.materializedTaskId))}</span>` : '<span class="badge neutral">planned, not materialized</span>'}
                          </div>
                          <div class="detail-grid">
                            <div class="detail-item"><small class="muted">Affected Paths</small><div>${escapeHtml(affectedPaths.length)}</div></div>
                            <div class="detail-item"><small class="muted">Capabilities</small><div>${escapeHtml(capabilities.length ? capabilities.join(', ') : '-')}</div></div>
                            <div class="detail-item"><small class="muted">Source Steps</small><div>${escapeHtml((packageItem.sourcePlanStepIds || []).join(', ') || '-')}</div></div>
                          </div>
                          ${affectedPaths.length ? `<details><summary>Affected paths</summary><div class="work-item-rich-text muted">${renderRichListItems(affectedPaths)}</div></details>` : ''}
                        </article>
                      `;
                    }).join('')}
                  </div>
                </div>
              `).join('')}
            </section>
          `).join('')}
        </div>
      `;
    }

    function renderExecutionPlanEdges(plan) {
      const dependencies = plan?.dependencies || [];
      const lookup = packageLookup(plan);
      if (!dependencies.length) return '<p class="muted">无包级依赖。</p>';
      return `
        <div class="work-item-edge-list">
          ${dependencies.map((dependency) => {
            const upstreamId = dependency.upstreamPackageId || dependency.upstream_package_id;
            const downstreamId = dependency.downstreamPackageId || dependency.downstream_package_id;
            return `
              <article class="work-item-edge-card" data-execution-plan-edge="${escapeHtml(upstreamId || '-')}-${escapeHtml(downstreamId || '-')}">
                <div class="row">
                  <strong>${escapeHtml(packageReadableLabel(lookup.get(upstreamId), upstreamId))} → ${escapeHtml(packageReadableLabel(lookup.get(downstreamId), downstreamId))}</strong>
                  <span class="badge neutral">${escapeHtml(dependency.dependencyType || dependency.type || 'dependency')}</span>
                </div>
                ${dependency.metadata ? `<pre class="log-content">${escapeHtml(formatPayload(dependency.metadata))}</pre>` : ''}
              </article>
            `;
          }).join('')}
        </div>
      `;
    }

    function renderExecutionPlanConflicts(plan) {
      const conflicts = plan?.conflicts || [];
      const lookup = packageLookup(plan);
      if (!conflicts.length) return '<p class="muted">未发现包级冲突。</p>';
      return `
        <div class="work-item-edge-list">
          ${conflicts.map((conflict) => {
            const leftId = conflict.leftPackageId || conflict.left_package_id;
            const rightId = conflict.rightPackageId || conflict.right_package_id;
            const severity = String(conflict.severity || 'warning').toLowerCase();
            return `
              <article class="work-item-conflict-card work-item-conflict-card--${escapeHtml(severity)}" data-execution-plan-conflict="${escapeHtml(leftId || '-')}-${escapeHtml(rightId || '-')}">
                <div class="row">
                  <strong>${escapeHtml(packageReadableLabel(lookup.get(leftId), leftId))} ↔ ${escapeHtml(packageReadableLabel(lookup.get(rightId), rightId))}</strong>
                  <span class="badge ${badgeClass(severity)}">${escapeHtml(severity)}</span>
                </div>
                <p class="muted">${escapeHtml(conflict.reason || '无冲突说明')}</p>
                ${conflict.metadata ? `<pre class="log-content">${escapeHtml(formatPayload(conflict.metadata))}</pre>` : ''}
              </article>
            `;
          }).join('')}
        </div>
      `;
    }

    function renderWorkItemPackages() {
      const target = document.querySelector('#work-item-packages');
      if (!target) return;
      const plan = state.selectedWorkItemExecutionPlan;
      if (!selectedWorkItemPlanId()) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">WorkPackages</span>
                <h3>执行包 / Wave Board</h3>
                <p class="muted">暂无 Plan。先生成拆分 Plan 后，这里会显示 WorkPackage 波次看板。</p>
              </div>
            </div>
          </section>
        `;
        return;
      }
      if (!plan) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">WorkPackages</span>
                <h3>执行包 / Wave Board</h3>
                <p class="muted">暂无可视化执行计划。当前 Plan 可能还未编译 execution_plan，或仍是 legacy 步骤拆分。</p>
              </div>
            </div>
          </section>
        `;
        return;
      }
      const packages = plan.packages || [];
      const waves = executionPlanWaves(plan);
      const dependencies = plan.dependencies || [];
      const conflicts = plan.conflicts || [];
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">WorkPackages</span>
              <h3>执行包 / Wave Board</h3>
              <p class="muted">按 Wave 展示可并行推进的 WorkPackage，并把依赖、冲突和物化状态放到同一个视图。</p>
            </div>
            <span class="badge primary-soft">${escapeHtml(plan.source || 'unknown')}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">WorkPackages</small><div>${escapeHtml(packages.length)}</div></div>
            <div class="detail-item"><small class="muted">Waves</small><div>${escapeHtml(waves.length)}</div></div>
            <div class="detail-item"><small class="muted">Dependencies</small><div>${escapeHtml(dependencies.length)}</div></div>
            <div class="detail-item"><small class="muted">Conflicts</small><div>${escapeHtml(conflicts.length)}</div></div>
          </div>
          ${renderExecutionPlanWaveBoard(plan)}
          <details open>
            <summary>Dependency edges / 包依赖</summary>
            ${renderExecutionPlanEdges(plan)}
          </details>
          <details ${conflicts.length ? 'open' : ''}>
            <summary>Conflict edges / 包冲突</summary>
            ${renderExecutionPlanConflicts(plan)}
          </details>
          <details>
            <summary>Execution plan JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(plan))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemStructure() {
      const structure = state.selectedWorkItemStructure;
      const target = document.querySelector('#work-item-plan-structure');
      if (!target) return;
      if (!structure) {
        target.innerHTML = '<p class="muted">暂无 Plan structure。</p>';
        return;
      }
      target.innerHTML = `
        <h3>Plan Structure</h3>
        <div class="artifact-list">
          ${(structure.delivery_phases || []).map((delivery) => `
            <article class="artifact stage-card ${escapeHtml(delivery.status)}">
              <div class="row"><strong>${escapeHtml(delivery.name || delivery.phase_key)}</strong><span class="badge ${badgeClass(delivery.status)}">${escapeHtml(delivery.status)}</span></div>
              ${(delivery.process_phases || []).map((phase) => `
                <div class="callout">
                  <div class="row"><strong>${escapeHtml(phase.name || phase.phase_key)}</strong><span class="badge ${badgeClass(phase.status)}">${escapeHtml(phase.status)}</span></div>
                  ${(phase.steps || []).map((entry) => `
                    <div class="detail-item">
                      <small class="muted">${escapeHtml(entry.step.step_key)} · ${escapeHtml(entry.status)}</small>
                      <div>${escapeHtml(entry.step.title)}</div>
                    </div>
                  `).join('')}
                </div>
              `).join('')}
            </article>
          `).join('')}
        </div>
      `;
    }

    function renderWorkItemExecutionMap() {
      const map = state.selectedWorkItemExecutionMap;
      const target = document.querySelector('#work-item-execution-map');
      if (!target) return;
      if (!map) {
        target.innerHTML = '<p class="muted">暂无执行映射。</p>';
        return;
      }
      target.innerHTML = (map.entries || []).length
        ? map.entries.map((entry) => `
          <article class="artifact stage-card ${escapeHtml(entry.step_status)}">
            <div class="row">
              <div>
                <strong>${escapeHtml(entry.plan_step.title)}</strong>
                <p class="muted">${escapeHtml(entry.plan_step.step_key)} → Task ${escapeHtml(entry.task?.id || '未映射')}</p>
              </div>
              <span class="badge ${badgeClass(entry.step_status)}">${escapeHtml(entry.step_status)}</span>
            </div>
            <div class="detail-grid">
              <div class="detail-item"><small class="muted">Pipeline Steps</small><div>${escapeHtml((entry.pipeline_steps || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Workflow Runs</small><div>${escapeHtml((entry.workflow_runs || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Artifacts</small><div>${escapeHtml((entry.artifacts || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Locks</small><div>${escapeHtml((entry.locks || []).length)}</div></div>
            </div>
            ${(entry.blocking_reasons || []).length ? `<div class="work-item-rich-text">${renderRichListItems(entry.blocking_reasons)}</div>` : ''}
            ${renderResourceLocks(entry.locks || [])}
          </article>
        `).join('')
        : '<p class="muted">暂无执行映射。</p>';
    }

    function renderWorkItemDeliveryReport() {
      const target = document.querySelector('#work-item-delivery-report');
      if (!target) return;
      const report = state.selectedWorkItemDeliveryReport;
      if (!report) {
        target.innerHTML = '<p class="muted">暂无交付报告。</p>';
        return;
      }
      const progress = report.progress || {};
      const recommendations = report.follow_up_recommendations || [];
      target.innerHTML = `
        <section class="stack">
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Progress</small><div>${escapeHtml(progress.progress_percent || 0)}%</div></div>
            <div class="detail-item"><small class="muted">Tasks</small><div>${escapeHtml((report.task_summaries || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Completed Steps</small><div>${escapeHtml((report.completed_steps || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Failed Steps</small><div>${escapeHtml((report.failed_steps || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Blocked Steps</small><div>${escapeHtml((report.blocked_steps || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Artifacts</small><div>${escapeHtml((report.delivery_artifacts || []).length)}</div></div>
          </div>
          ${(report.failed_steps || []).length ? `<div class="callout bad"><strong>Failed steps</strong>${renderListItems((report.failed_steps || []).map((step) => `${step.step_key || '-'} · ${step.title || '-'}`))}</div>` : ''}
          ${(report.blocked_steps || []).length ? `<div class="callout"><strong>Blocked steps</strong>${renderListItems((report.blocked_steps || []).map((step) => `${step.step_key || '-'} · ${step.title || '-'}`))}</div>` : ''}
          ${recommendations.length ? `<div class="callout"><strong>后续建议</strong>${renderListItems(recommendations)}</div>` : ''}
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Verification Results</small><div>${escapeHtml((report.verification_results || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Approvals</small><div>${escapeHtml((report.approvals || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Fallback Records</small><div>${escapeHtml((report.fallback_records || []).length)}</div></div>
          </div>
          <details class="work-item-raw-json">
            <summary>Delivery Report JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(report))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemDetail() {
      renderWorkItemPageMode();
      renderWorkItemDetailHeader();
      renderWorkItemSubviewNav();
      document.querySelectorAll('.work-item-subview').forEach((view) => {
        view.hidden = view.id !== `work-item-view-${state.selectedWorkItemSubview}`;
      });
      if (state.selectedWorkItemSubview === 'overview') {
        renderWorkItemOverview();
      } else if (state.selectedWorkItemSubview === 'pipeline') {
        renderWorkItemActions();
        renderWorkItemApprovals();
      } else if (state.selectedWorkItemSubview === 'plan') {
        renderWorkItemPlanDetail();
      } else if (state.selectedWorkItemSubview === 'packages') {
        renderWorkItemPackages();
      } else if (state.selectedWorkItemSubview === 'tasks') {
        renderWorkItemMaterializationPreview();
        renderWorkItemMaterializedTasks();
      } else if (state.selectedWorkItemSubview === 'integration') {
        renderWorkItemIntegration();
      } else if (state.selectedWorkItemSubview === 'diagnostics') {
        renderWorkItemStructure();
        renderWorkItemExecutionMap();
        renderWorkItemDeliveryReport();
      }
    }

    async function fetchWorkItemSummariesForSelectedProject() {
      if (!state.selectedProjectId) return [];
      const summaries = await api(`/projects/${state.selectedProjectId}/work-items/summaries?limit=200`);
      return summaries.map((summary) => ({
        ...summary.work_item,
        list_summary: summary,
      }));
    }

    async function loadWorkItems() {
      renderWorkItemProjectScope();
      if (!state.selectedProjectId) {
        state.workItems = [];
        resetSelectedWorkItemPlanningState();
        renderWorkItemList();
        renderWorkItemPageMode();
        renderEmptyWorkItemDetail('请先创建或选择项目。');
        return;
      }
      state.workItems = await fetchWorkItemSummariesForSelectedProject();
      if (state.selectedWorkItemId && !state.workItems.some((item) => item.id === state.selectedWorkItemId)) {
        state.selectedWorkItemId = null;
        resetSelectedWorkItemPlanningState();
      }
      renderWorkItemList();
      if (state.selectedWorkItemId) await selectWorkItem(state.selectedWorkItemId, { navigateToDetail: false });
      else renderEmptyWorkItemDetail();
    }

    async function selectWorkItem(workItemId, { navigateToDetail = true } = {}) {
      if (!state.selectedProjectId || !workItemId) return;
      if (state.selectedWorkItemId !== workItemId) resetWorkItemPlanGenerationStream();
      state.selectedWorkItemId = workItemId;
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemAutoStartError = null;
      renderWorkItemList();
      renderEmptyWorkItemDetail('正在加载 WorkItem 详情...');
      const base = `/projects/${state.selectedProjectId}/work-items/${encodeURIComponent(workItemId)}`;
      state.selectedWorkItemOverview = await api(`${base}/overview`);
      const planId = state.selectedWorkItemOverview.current_plan?.id;
      if (planId) {
        const encodedPlanId = encodeURIComponent(planId);
        const [detail, approvals, structure, executionPlan, executionDetail, executionRunFallback, patchQueue, integrationStatus] = await Promise.all([
          api(`${base}/plans/${encodedPlanId}`),
          api(`${base}/plans/${encodedPlanId}/approvals`),
          api(`${base}/plans/${encodedPlanId}/structure`),
          optionalApi(`${base}/execution-plan?plan_id=${encodedPlanId}`),
          optionalApi(`${base}/plans/${encodedPlanId}/execution/detail`),
          optionalApi(`${base}/plans/${encodedPlanId}/execution/status`),
          optionalApi(`${base}/patch-queue?plan_id=${encodedPlanId}`),
          optionalApi(`${base}/integration/status?plan_id=${encodedPlanId}`),
        ]);
        state.selectedWorkItemPlanDetail = detail;
        state.selectedWorkItemApprovals = approvals;
        state.selectedWorkItemStructure = structure;
        state.selectedWorkItemExecutionPlan = executionPlan;
        state.selectedWorkItemExecutionDetail = executionDetail;
        state.selectedWorkItemExecutionRun = executionDetail?.execution || executionRunFallback;
        state.selectedWorkItemPatchQueue = patchQueue;
        state.selectedWorkItemIntegrationStatus = integrationStatus;
      } else {
        state.selectedWorkItemPlanDetail = null;
        state.selectedWorkItemApprovals = [];
        state.selectedWorkItemStructure = null;
        state.selectedWorkItemExecutionPlan = null;
        state.selectedWorkItemExecutionRun = null;
        state.selectedWorkItemExecutionDetail = null;
        state.selectedWorkItemPatchQueue = null;
        state.selectedWorkItemIntegrationStatus = null;
      }
      const executionMapPath = planId ? `${base}/execution-map?plan_id=${encodeURIComponent(planId)}` : `${base}/execution-map`;
      state.selectedWorkItemExecutionMap = await optionalApi(executionMapPath);
      state.selectedWorkItemDeliveryReport = await optionalApi(`${base}/delivery-report`);
      renderWorkItemDetail();
      if (navigateToDetail) location.hash = workItemRouteHash(workItemId, state.selectedWorkItemSubview);
    }

    async function createWorkItem(event) {
      event.preventDefault();
      clearMessage();
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const titleInput = document.querySelector('#work-item-title');
      const descriptionInput = document.querySelector('#work-item-description');
      const title = titleInput.value.trim();
      if (!title) {
        showMessage('请输入需求标题。', 'warn');
        titleInput.focus();
        return;
      }
      try {
        const workItem = await api(`/projects/${state.selectedProjectId}/work-items`, {
          method: 'POST',
          body: JSON.stringify({
            title,
            description: descriptionInput.value.trim() || null,
            source: 'manual',
            requester: 'ui',
            metadata: {},
          }),
        });
        titleInput.value = '';
        descriptionInput.value = '';
        closeWorkItemCreateDialog();
        state.selectedWorkItemId = workItem.id;
        showMessage(`WorkItem 已创建：${workItem.id}`, 'ok');
        location.hash = workItemRouteHash(workItem.id, 'overview');
      } catch (error) {
        showMessage(`创建 WorkItem 失败：${error.message}`, workItemMutationMessageKind(error));
      }
    }

    function updateTaskExecutionFromEvent(event) {
      if (!event) return;
      if (event.type === 'heartbeat') {
        state.taskExecutionLastHeartbeatAt = event.created_at || new Date().toISOString();
      } else {
        state.taskExecutionLastEventId = event.id ?? state.taskExecutionLastEventId;
        state.taskExecutionEvents = [...state.taskExecutionEvents, event].slice(-80);
      }
      if (state.taskExecutionConnectionState !== 'closed') {
        state.taskExecutionConnectionState = 'live';
      }
      renderSelectedTaskDetail();
    }

    async function refreshSelectedTaskDetailFromStream() {
      const taskId = state.taskExecutionStreamTaskId;
      if (!taskId || taskId !== state.selectedTaskId || state.taskExecutionRefreshPending) return;
      state.taskExecutionRefreshPending = true;
      try {
        const detail = await api(`/tasks/${encodeURIComponent(taskId)}?include_delivery_report_payload=false`);
        if (taskId !== state.selectedTaskId) return;
        state.selectedTaskDetail = detail;
        renderSelectedTaskDetail();
        if (isTaskExecutionTerminal(detail.task?.status)) {
          closeTaskExecutionEventSource();
          state.taskExecutionConnectionState = 'closed';
          renderSelectedTaskDetail();
        }
      } catch (error) {
        showMessage(`Task 实时详情刷新失败：${error.message}`, 'warn');
      } finally {
        state.taskExecutionRefreshPending = false;
      }
    }

    async function handleTaskExecutionStreamEvent(streamEvent) {
      let event;
      try {
        event = JSON.parse(streamEvent.data);
      } catch (error) {
        return;
      }
      updateTaskExecutionFromEvent(event);
      if (event.type !== 'heartbeat') {
        await refreshSelectedTaskDetailFromStream();
      }
    }

    function startTaskExecutionStream(taskId) {
      if (!taskId || typeof EventSource !== 'function') {
        state.taskExecutionConnectionState = typeof EventSource === 'function' ? 'closed' : 'unavailable';
        renderSelectedTaskDetail();
        return;
      }
      if (state.taskExecutionEventSource && state.taskExecutionStreamTaskId === taskId) return;
      resetTaskExecutionStream();
      state.taskExecutionStreamTaskId = taskId;
      state.taskExecutionConnectionState = 'connecting';
      state.taskExecutionStartedAt = new Date().toISOString();
      renderSelectedTaskDetail();
      const source = new EventSource(`/tasks/${encodeURIComponent(taskId)}/events`);
      state.taskExecutionEventSource = source;
      [
        'TASK_CREATED',
        'TASK_QUEUED',
        'TASK_RUNNING',
        'TASK_SUCCEEDED',
        'TASK_FAILED',
        'TASK_CANCELLED',
        'TASK_BLOCKED_BY_RESOURCE_LOCK',
        'TASK_WAITING_FOR_HUMAN_GATE',
        'TASK_HUMAN_GATE_AUTO_APPROVED',
        'TASK_HUMAN_GATE_ALREADY_DECIDED',
        'TASK_RETRY_REQUESTED',
        'WORKFLOW_ALREADY_STARTED',
        'WORKFLOW_RUN_RETRY_REQUESTED',
        'GRAPH_STEP_STARTED',
        'GRAPH_STEP_COMPLETED',
        'GRAPH_STEP_FAILED',
        'ARTIFACT_CREATED',
        'VERIFY_COMPLETED',
        'VERIFY_FAILED',
        'PIPELINE_STEP_STARTED',
        'PIPELINE_STEP_SUCCEEDED',
        'PIPELINE_STEP_FAILED',
        'PIPELINE_STEP_WAITING_FOR_HUMAN_GATE',
        'PIPELINE_STEP_HUMAN_GATE_AUTO_APPROVED',
        'PIPELINE_STEP_HUMAN_GATE_ALREADY_DECIDED',
        'RESOURCE_LOCK_ACQUIRED',
        'RESOURCE_LOCK_CONFLICT',
        'RESOURCE_LOCK_RENEWED',
        'RESOURCE_LOCK_RELEASED',
        'HUMAN_GATE_APPROVED',
        'HUMAN_GATE_NEEDS_HUMAN',
        'MATERIALIZED_PLAN_CONTINUATION_ENQUEUED',
        'heartbeat',
      ].forEach((eventType) => {
        source.addEventListener(eventType, (event) => {
          handleTaskExecutionStreamEvent(event);
        });
      });
      source.onopen = () => {
        state.taskExecutionConnectionState = 'live';
        renderSelectedTaskDetail();
      };
      source.onerror = () => {
        if (state.selectedTaskDetail && isTaskExecutionTerminal(state.selectedTaskDetail.task?.status)) {
          closeTaskExecutionEventSource();
          state.taskExecutionConnectionState = 'closed';
        } else {
          state.taskExecutionConnectionState = 'reconnecting';
        }
        renderSelectedTaskDetail();
      };
    }

    function updatePlanningJobFromEvent(event) {
      const status = event?.data?.status;
      if (state.planningJob && status) {
        state.planningJob = { ...state.planningJob, status };
      }
      state.planningEvents = [...state.planningEvents, event].slice(-30);
      renderWorkItemPlanGenerationStream();
    }

    async function handlePlanningStreamEvent(streamEvent) {
      let event;
      try {
        event = JSON.parse(streamEvent.data);
      } catch (error) {
        return;
      }
      updatePlanningJobFromEvent(event);
      if (event.type === 'plan_completed') {
        closePlanningEventSource();
        state.planningJob = { ...state.planningJob, status: 'succeeded' };
        const detail = event.data?.detail;
        if (detail) state.selectedWorkItemPlanDetail = detail;
        setWorkItemActionPending(false);
        showMessage(`Plan 已生成：${event.data?.plan_id || detail?.plan?.id || '-'}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } else if (event.type === 'job_failed') {
        closePlanningEventSource();
        state.planningJob = { ...state.planningJob, status: 'failed' };
        setWorkItemActionPending(false);
        renderWorkItemPlanGenerationStream();
        showMessage(`Plan 生成失败：${event.data?.error || event.message || '未知错误'}`, 'bad');
      }
    }

    async function startWorkItemPlanGenerationStream(base) {
      if (typeof EventSource !== 'function') {
        throw new Error('当前浏览器不支持 EventSource，无法实时接收 Plan 生成动态。');
      }
      resetWorkItemPlanGenerationStream();
      const job = await api(`${base}/plans/generate-jobs`, { method: 'POST' });
      state.planningJob = job;
      state.planningEvents = [];
      state.planningStartedAt = new Date().toISOString();
      renderWorkItemPlanGenerationStream();
      const source = new EventSource(job.stream_url);
      state.planningEventSource = source;
      [
        'job_started',
        'work_item_loaded',
        'status_updated',
        'context_started',
        'context_completed',
        'rule_analysis_started',
        'rule_analysis_completed',
        'complexity_started',
        'complexity_completed',
        'complexity_failed',
        'plan_generation_started',
        'plan_generation_completed',
        'plan_generation_failed',
        'validation_started',
        'validation_completed',
        'persistence_started',
        'persistence_completed',
        'heartbeat',
        'plan_completed',
        'job_failed',
      ].forEach((eventType) => {
        source.addEventListener(eventType, (event) => {
          handlePlanningStreamEvent(event);
        });
      });
      source.onerror = () => {
        if (!state.planningJob || ['succeeded', 'failed'].includes(state.planningJob.status)) return;
        updatePlanningJobFromEvent({
          type: 'stream_reconnecting',
          message: '进度连接暂时中断，浏览器正在自动重连。',
          data: { status: state.planningJob.status || 'running' },
          created_at: new Date().toISOString(),
        });
      };
    }

    async function previewSelectedWorkItemMaterialization(base, encodedPlanId, materializationMode, parallelizationMode) {
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemReparallelizationPreview = null;
      state.selectedWorkItemAutoStartError = null;
      renderWorkItemMaterializationPreview();
      renderWorkItemMaterializedTasks();
      state.selectedWorkItemMaterializationPreview = await api(`${base}/plans/${encodedPlanId}/preview-materialization`, {
        method: 'POST',
        body: JSON.stringify({ mode: materializationMode, parallelizationMode, require_preview_accepted: false }),
      });
      renderWorkItemMaterializationPreview();
      return state.selectedWorkItemMaterializationPreview;
    }

    async function runWorkItemAction(action) {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      if (!state.selectedWorkItemId) {
        showMessage('请先选择 WorkItem。', 'warn');
        return;
      }
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      const rejectReason = document.querySelector('#work-item-reject-reason')?.value.trim() || null;
      const materializationMode = workItemMaterializationMode();
      const parallelizationMode = workItemParallelizationMode();
      rememberWorkItemMaterializationMode(materializationMode);
      clearMessage();
      setWorkItemActionPending(true);
      try {
        if (action === 'generate-plan') {
          await startWorkItemPlanGenerationStream(base);
          showMessage('Plan 生成任务已提交，正在接收实时动态。', 'ok');
          return;
        }
        if (!planId) {
          showMessage('请先生成 Plan。', 'warn');
          return;
        }
        const encodedPlanId = encodeURIComponent(planId);
        if (action === 'approve-plan') {
          await api(`${base}/plans/${encodedPlanId}/approve`, {
            method: 'POST',
            body: JSON.stringify({ decided_by: 'ui', comment: 'Approved from UI' }),
          });
          showMessage('Plan 已批准。', 'ok');
          await refreshSelectedWorkItemAfterMutation();
        } else if (action === 'reject-plan') {
          await api(`${base}/plans/${encodedPlanId}/reject`, {
            method: 'POST',
            body: JSON.stringify({ decided_by: 'ui', reason: rejectReason }),
          });
          showMessage('Plan 已拒绝。', 'ok');
          await refreshSelectedWorkItemAfterMutation();
        } else if (action === 'preview-materialization') {
          try {
            await previewSelectedWorkItemMaterialization(base, encodedPlanId, materializationMode, parallelizationMode);
            showMessage('物化预览已生成。', 'ok');
          } catch (error) {
            state.selectedWorkItemMaterializationPreview = null;
            state.selectedWorkItemMaterializationPreviewError = error.message;
            renderWorkItemMaterializationPreview();
            showMessage(`物化预览失败：${error.message}`, workItemMutationMessageKind(error));
          }
        } else if (action === 'reparallelize-plan') {
          const previewMode = 'maximize_safe';
          if (parallelizationMode !== previewMode) {
            rememberWorkItemParallelizationMode(previewMode);
            renderWorkItemActions();
          }
          try {
            state.selectedWorkItemReparallelizationPreview = null;
            state.selectedWorkItemMaterializationPreviewError = null;
            renderWorkItemMaterializationPreview();
            const preview = await api(`${base}/plans/${encodedPlanId}/reparallelize`, {
              method: 'POST',
              body: JSON.stringify({
                parallelizationMode: previewMode,
                manifestNormalization: true,
                contractTransform: true,
                persist: false,
              }),
            });
            state.selectedWorkItemReparallelizationPreview = preview;
            renderWorkItemMaterializationPreview();
            const diagnostics = preview.diagnostics || preview.executionPlan?.parallelizationDiagnostics || null;
            if (isParallelCapacityUnderutilized(previewMode, diagnostics)) {
              showMessage('已调用 /reparallelize 重新编译 Maximize Safe 预览，但 Plan 仍被 hard deps / conflicts 串行化。请查看下方诊断。', 'warn');
            } else {
              showMessage('已调用 /reparallelize 重新编译当前 Plan（仅预览，未持久化）。', 'ok');
            }
          } catch (error) {
            state.selectedWorkItemReparallelizationPreview = null;
            state.selectedWorkItemMaterializationPreviewError = error.message;
            renderWorkItemMaterializationPreview();
            showMessage(`重新并行化预览失败：${error.message}`, workItemMutationMessageKind(error));
          }
        } else if (action === 'materialize-plan') {
          const autoStart = workItemMaterializationAutoStart();
          const maxParallel = workItemMaterializationMaxParallel();
          if (!window.confirm('确认要将当前 Plan 物化为任务吗？该操作会写入任务和关联关系。')) return;
          const payload = {
            mode: materializationMode,
            parallelizationMode,
            require_preview_accepted: false,
            autoStart,
          };
          if (autoStart) payload.maxParallel = maxParallel;
          const result = await api(`${base}/plans/${encodedPlanId}/materialize`, {
            method: 'POST',
            body: JSON.stringify(payload),
          });
          const taskLabel = (result.task_ids || []).join(', ') || 'none';
          const autoStartError = result.autoStartError || null;
          const autoStartResult = result.autoStartResult || null;
          if (autoStartError) {
            showMessage(`${result.message} Tasks: ${taskLabel}。Plan 已物化，但自动启动 ready 任务失败：${autoStartError.reason || '未知错误'}。请检查 Temporal / worker 状态后手动启动 ready 任务。`, 'bad');
          } else if (autoStartResult) {
            state.selectedWorkItemAutoStartError = null;
            const startedCount = (autoStartResult.startedTaskIds || []).length;
            const blockedCount = (autoStartResult.blocked || []).length;
            const skippedCount = (autoStartResult.skipped || []).length;
            showMessage(`${result.message} Tasks: ${taskLabel}。已自动启动 ${startedCount} 个 ready 任务（阻塞 ${blockedCount}，跳过 ${skippedCount}，并行数 ${autoStartResult.maxParallel || '-'}）。`, 'ok');
          } else {
            state.selectedWorkItemAutoStartError = null;
            showMessage(`${result.message} Tasks: ${taskLabel}`, 'ok');
          }
          await refreshSelectedWorkItemAfterMutation();
          if (autoStartError) {
            state.selectedWorkItemAutoStartError = autoStartError;
            renderWorkItemMaterializedTasks();
          }
        }
      } catch (error) {
        if (action === 'materialize-plan') {
          state.selectedWorkItemMaterializationPreview = null;
          state.selectedWorkItemMaterializationPreviewError = error.message;
          state.selectedWorkItemAutoStartError = null;
          renderWorkItemMaterializationPreview();
          renderWorkItemMaterializedTasks();
        }
        showMessage(`WorkItem 操作失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        if (action !== 'generate-plan' || !state.planningJob || ['succeeded', 'failed'].includes(state.planningJob.status)) {
          setWorkItemActionPending(false);
        }
      }
    }

    async function approveSelectedWorkItemGate(gateStage) {
      if (!gateStage) return;
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已生成 Plan 的 WorkItem。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/human-gates/${encodeURIComponent(gateStage)}/approve`, {
          method: 'POST',
          body: JSON.stringify({ decided_by: 'ui', reason: 'Approved from UI' }),
        });
        showMessage(`Gate 已批准：${gateStage}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`批准 Gate 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function submitWorkItemPlanClarifications() {
      if (!state.selectedProjectId || !state.selectedWorkItemId) {
        showMessage('请先选择 WorkItem。', 'warn');
        return;
      }
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      const openQuestions = state.selectedWorkItemPlanDetail?.plan?.open_questions || [];
      if (!base || !planId || !openQuestions.length) {
        showMessage('当前 Plan 没有待补全问题。', 'warn');
        return;
      }
      const fields = [...document.querySelectorAll('[data-open-question-answer-index]')];
      const answers = fields.map((field) => ({
        question_index: Number.parseInt(field.dataset.openQuestionAnswerIndex, 10),
        answer: field.value.trim(),
      })).sort((left, right) => left.question_index - right.question_index);
      if (answers.length !== openQuestions.length || answers.some((answer) => !answer.answer || Number.isNaN(answer.question_index))) {
        showMessage('请补全所有 Open questions 后再提交。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemAutoStartError = null;
      renderWorkItemMaterializationPreview();
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/clarifications`, {
          method: 'POST',
          body: JSON.stringify({ answers, answered_by: 'ui' }),
        });
        showMessage('补充信息已保存，正在重新生成 Plan。', 'ok');
        await startWorkItemPlanGenerationStream(base);
      } catch (error) {
        showMessage(`提交补充信息失败：${error.message}`, workItemMutationMessageKind(error));
        setWorkItemActionPending(false);
      }
    }

    function handleWorkItemPlanDetailClick(event) {
      const button = event.target.closest('[data-work-item-plan-clarify-submit]');
      if (!button) return;
      event.preventDefault();
      event.stopPropagation();
      submitWorkItemPlanClarifications();
    }

    async function startSelectedWorkItemIntegration({ forceRestart = false } = {}) {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已生成 Plan 的 WorkItem。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        const run = await api(`${base}/integration/start`, {
          method: 'POST',
          body: JSON.stringify({ planId, forceRestart }),
        });
        showMessage(`Integration Arbiter 已启动：${run.workflowId || run.workflow_id || run.id}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`启动集成失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    function handleWorkItemIntegrationClick(event) {
      const startButton = event.target.closest('[data-work-item-integration-start]');
      if (startButton) {
        event.preventDefault();
        event.stopPropagation();
        startSelectedWorkItemIntegration({ forceRestart: false });
        return;
      }
      const forceButton = event.target.closest('[data-work-item-integration-force]');
      if (forceButton) {
        event.preventDefault();
        event.stopPropagation();
        if (!window.confirm('确认要强制重新启动 Integration Arbiter 吗？已有活动集成可能会被新 attempt 替代。')) return;
        startSelectedWorkItemIntegration({ forceRestart: true });
      }
    }

    function handleWorkItemActionsClick(event) {
      const button = event.target.closest('[data-work-item-action]');
      if (!button) return;
      event.preventDefault();
      event.stopPropagation();
      runWorkItemAction(button.dataset.workItemAction);
    }

    function handleWorkItemActionsChange(event) {
      if (event.target.matches('#work-item-materialization-auto-start')) {
        updateWorkItemMaterializationAutoStartFields();
      }
      if (event.target.matches('#work-item-materialization-mode')) {
        rememberWorkItemMaterializationMode(event.target.value);
      }
      if (event.target.matches('#work-item-parallelization-mode')) {
        rememberWorkItemParallelizationMode(event.target.value);
        renderWorkItemActions();
      }
    }

    function materializedStartReasonLabel(reason) {
      const labels = {
        unsatisfied_dependency: '依赖未完成',
        human_gate_pending: '等待人工审批',
        human_gate_required: '需要人工介入',
        resource_lock_conflict: '资源锁冲突',
        predicted_resource_conflict: '预计资源冲突',
        parallelism_limit_reached: '达到最大并行数',
        already_running: '已在运行',
        already_succeeded: '已完成',
        not_startable_status: '状态不可启动',
        blocked_by_resource_lock: '被资源锁阻塞',
        project_task_capacity_full: '项目并发已满',
        work_item_task_capacity_full: 'WorkItem 并发已满',
        code_capacity_full: '代码任务并发已满',
        doc_test_capacity_full: '文档/测试任务并发已满',
        dry_run: '预检可启动',
      };
      return labels[reason] || reason || '未知原因';
    }

    function startReadyTaskId(item) {
      return item.taskId || item.task_id || item.task_id || '-';
    }

    function readyTaskIdsFromDryRun(result) {
      const explicit = result.selectedTaskIds || result.selected_task_ids || [];
      if (explicit.length) return explicit;
      return (result.skipped || [])
        .filter((item) => item.reason === 'dry_run')
        .map(startReadyTaskId)
        .filter(Boolean);
    }

    function startReadyBlockedPreview(blocked) {
      if (!blocked.length) return '';
      const preview = blocked.slice(0, 3).map((item) => {
        const hint = item.parallelizationHint || item.parallelization_hint || '';
        return `${startReadyTaskId(item)}: ${materializedStartReasonLabel(item.reason)}${hint ? `（${hint}` : ''}${hint ? '）' : ''}`;
      }).join('；');
      const suffix = blocked.length > 3 ? `；另有 ${blocked.length - 3} 个暂不可启动` : '';
      return `${preview}${suffix}`;
    }

    function startReadyDiagnosticsSummary(result) {
      const diagnostics = result.parallelizationDiagnostics || result.parallelization_diagnostics || null;
      if (!diagnostics) return '';
      const runtime = diagnostics.runtimeSelection || diagnostics.runtime_selection || {};
      const suggestions = diagnostics.suggestions || [];
      const fields = [];
      const effective = runtime.effectiveMaxParallel ?? runtime.effective_max_parallel ?? diagnostics.maxParallelism;
      const remaining = runtime.remainingReadyCount ?? runtime.remaining_ready_count;
      if (effective !== undefined && effective !== null) fields.push(`effectiveMaxParallel=${effective}`);
      if (remaining !== undefined && remaining !== null) fields.push(`remainingReady=${remaining}`);
      if (suggestions.length) fields.push(`建议：${suggestions.slice(0, 2).map((item) => item.message || item.type || '').filter(Boolean).join('；')}`);
      return fields.length ? ` 并行诊断：${fields.join('，')}。` : '';
    }

    function summarizeStartReadyResult(result, { dryRun = false } = {}) {
      const startedIds = result.startedTaskIds || result.started_task_ids || [];
      const readyIds = dryRun ? readyTaskIdsFromDryRun(result) : startedIds;
      const blocked = result.blocked || [];
      const skipped = (result.skipped || []).filter((item) => !dryRun || item.reason !== 'dry_run');
      const prefix = dryRun ? `预检完成：${readyIds.length} 个 ready 任务可启动` : `已启动 ${startedIds.length} 个 ready 任务`;
      const blockedText = blocked.length ? `，${blocked.length} 个暂不可启动` : '';
      const skippedText = skipped.length ? `，${skipped.length} 个已跳过` : '';
      const preview = startReadyBlockedPreview(blocked);
      const diagnostics = dryRun ? startReadyDiagnosticsSummary(result) : '';
      return `${prefix}${blockedText}${skippedText}。${preview}${diagnostics}`;
    }

    async function startSelectedWorkItemPlanReadyTasks({ dryRun = false } = {}) {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已物化的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        const body = { dryRun };
        const result = await api(`${base}/plans/${encodeURIComponent(planId)}/execution/start-ready`, {
          method: 'POST',
          body: JSON.stringify(body),
        });
        if (dryRun) {
          showMessage(summarizeStartReadyResult(result, { dryRun: true }), readyTaskIdsFromDryRun(result).length ? 'ok' : 'warn');
          return;
        }
        showMessage(summarizeStartReadyResult(result), (result.startedTaskIds || []).length ? 'ok' : 'warn');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`启动 Ready 任务失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function retrySelectedWorkItemMaterializedTask(taskId) {
      const base = workItemBasePath();
      if (!base || !taskId) {
        showMessage('请先选择 WorkItem 和失败任务。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        const result = await api(`${base}/tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' });
        showMessage(`已重新启动失败任务：${result.task_id || taskId}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`重试失败任务失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function continueSelectedWorkItemPlanExecution() {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已启动 execution run 的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        const detail = await api(`${base}/plans/${encodeURIComponent(planId)}/execution/continue`, { method: 'POST' });
        state.selectedWorkItemExecutionDetail = detail;
        state.selectedWorkItemExecutionRun = detail.execution;
        showMessage(`已继续执行：${executionRunActionLabel(detail.nextAction?.action || detail.next_action?.action)}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`继续 Execution Run 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function cancelSelectedWorkItemPlanExecution() {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已启动 execution run 的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/execution/cancel`, { method: 'POST' });
        showMessage('已取消 Execution Run。', 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`取消 Execution Run 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function retrySelectedWorkItemPlanExecution() {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已启动 execution run 的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/execution/retry`, {
          method: 'POST',
          body: JSON.stringify({ failedOnly: true }),
        });
        showMessage('已重试 Execution Run 的失败任务。', 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`重试 Execution Run 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    function handleWorkItemApprovalsClick(event) {
      const button = event.target.closest('[data-work-item-gate-stage]');
      if (!button) return;
      approveSelectedWorkItemGate(button.dataset.workItemGateStage);
    }

    function handleWorkItemMaterializedTasksClick(event) {
      const continueExecutionButton = event.target.closest('[data-work-item-execution-continue]');
      if (continueExecutionButton) {
        continueSelectedWorkItemPlanExecution();
        return;
      }
      const retryExecutionButton = event.target.closest('[data-work-item-execution-retry]');
      if (retryExecutionButton) {
        retrySelectedWorkItemPlanExecution();
        return;
      }
      const cancelExecutionButton = event.target.closest('[data-work-item-execution-cancel]');
      if (cancelExecutionButton) {
        cancelSelectedWorkItemPlanExecution();
        return;
      }
      const dryRunButton = event.target.closest('[data-work-item-plan-start-ready-dry-run]');
      if (dryRunButton) {
        startSelectedWorkItemPlanReadyTasks({ dryRun: true });
        return;
      }
      const startReadyButton = event.target.closest('[data-work-item-plan-start-ready]');
      if (startReadyButton) {
        startSelectedWorkItemPlanReadyTasks({ dryRun: false });
        return;
      }
      const retryButton = event.target.closest('[data-work-item-task-retry]');
      if (retryButton) {
        retrySelectedWorkItemMaterializedTask(retryButton.dataset.workItemTaskRetry);
        return;
      }
      const viewButton = event.target.closest('[data-work-item-task-view]');
      if (viewButton) {
        selectTask(viewButton.dataset.workItemTaskView);
        return;
      }
    }

    function humanParticipationStatusGroup(item) {
      return item?.human_gate?.status === 'PENDING' ? 'PENDING' : 'HANDLED';
    }

    function filteredHumanParticipationItems() {
      const search = state.humanParticipationSearch.trim().toLowerCase();
      return [...state.humanParticipation]
        .filter((item) => {
          const gate = item.human_gate || {};
          const task = item.task || {};
          const metadata = gate.metadata || {};
          if (state.humanParticipationFilter !== 'ALL'
            && humanParticipationStatusGroup(item) !== state.humanParticipationFilter) {
            return false;
          }
          if (state.humanParticipationStatusFilter !== 'ALL'
            && gate.status !== state.humanParticipationStatusFilter) {
            return false;
          }
          if (!search) return true;
          return [
            task.title,
            task.id,
            gate.id,
            gate.status,
            gate.risk_reason,
            gate.decision_reason,
            metadata.gate_type,
            metadata.node_id,
          ].some((value) => String(value || '').toLowerCase().includes(search));
        })
        .sort((left, right) => {
          const leftPending = left.human_gate?.status === 'PENDING' ? 0 : 1;
          const rightPending = right.human_gate?.status === 'PENDING' ? 0 : 1;
          if (leftPending !== rightPending) return leftPending - rightPending;
          return String(right.human_gate?.requested_at || '').localeCompare(String(left.human_gate?.requested_at || ''));
        });
    }

    function renderHumanParticipationSummary(counts = state.humanParticipationCounts) {
      const summary = [
        ['Total', counts.TOTAL || state.humanParticipation.length, '全部人工参与记录'],
        ['Pending', counts.PENDING || 0, '等待人工处理'],
        ['Approved', counts.APPROVED || 0, '已确认继续'],
        ['Changes', counts.CHANGES_REQUESTED || 0, '要求修改'],
        ['Rejected/Expired', (counts.REJECTED || 0) + (counts.EXPIRED || 0), '拒绝或过期'],
      ];
      document.querySelector('#human-participation-summary').innerHTML = summary.map(([label, value, note]) => `
        <article class="panel summary-card">
          <span class="muted">${escapeHtml(label)}</span>
          <strong>${escapeHtml(value)}</strong>
          <small class="muted">${escapeHtml(note)}</small>
        </article>
      `).join('');
    }

    function renderHumanParticipationItem(item) {
      const gate = item.human_gate || {};
      const task = item.task || {};
      const metadata = gate.metadata || {};
      const isPending = gate.status === 'PENDING';
      const isAutoDecided = metadata.auto_decided === true;
      const gateType = metadata.gate_type || 'human_gate';
      const actions = isPending ? `
        <div class="row">
          <button type="button" data-human-gate-action="approve" data-human-gate-id="${escapeHtml(gate.id)}">确认</button>
          <button class="secondary" type="button" data-human-gate-action="request-changes" data-human-gate-id="${escapeHtml(gate.id)}">要求修改</button>
          <button class="secondary" type="button" data-human-gate-action="reject" data-human-gate-id="${escapeHtml(gate.id)}">拒绝</button>
        </div>
      ` : '';
      return `
        <article class="artifact stage-card ${isPending ? 'pending' : 'completed'}">
          <div class="row">
            <div>
              <strong title="${escapeHtml(task.id || '')}">${escapeHtml(task.title || task.id || '未知任务')}</strong>
              <p class="muted">Gate Type：${escapeHtml(gateType)} · ${escapeHtml(gate.id || '')}</p>
            </div>
            <div class="row">
              ${isAutoDecided ? '<span class="badge ok">AUTO APPROVED</span>' : ''}
              <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status || 'UNKNOWN')}</span>
              <span class="badge ${badgeClass(gate.status)}">${escapeHtml(gate.status || 'UNKNOWN')}</span>
            </div>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">风险等级</small>
              <div>${escapeHtml(gate.risk_level || metadata.risk_level || 'medium')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">请求时间</small>
              <div>${escapeHtml(formatDateTime(gate.requested_at))}</div>
            </div>
            <div class="detail-item">
              <small class="muted">处理时间</small>
              <div>${escapeHtml(formatDateTime(gate.decided_at))}</div>
            </div>
            <div class="detail-item">
              <small class="muted">原因</small>
              <div>${escapeHtml(gate.decision_reason || gate.risk_reason || '')}</div>
            </div>
          </div>
          <div class="row">
            <button class="secondary" type="button" data-human-participation-task-id="${escapeHtml(task.id || '')}">查看任务</button>
          </div>
          ${actions}
        </article>
      `;
    }

    function renderHumanParticipation(counts = state.humanParticipationCounts) {
      renderHumanParticipationProjectScope();
      renderHumanParticipationSummary(counts);
      const groupFilter = document.querySelector('#human-participation-filter');
      const statusFilter = document.querySelector('#human-participation-status-filter');
      const searchInput = document.querySelector('#human-participation-search');
      if (groupFilter) groupFilter.value = state.humanParticipationFilter;
      if (statusFilter) statusFilter.value = state.humanParticipationStatusFilter;
      if (searchInput) searchInput.value = state.humanParticipationSearch;
      const items = filteredHumanParticipationItems();
      document.querySelector('#human-participation-list').innerHTML = items.length
        ? items.map(renderHumanParticipationItem).join('')
        : '<p class="muted">暂无需要人工参与或已处理的任务。</p>';
      document.querySelectorAll('[data-human-participation-task-id]').forEach((button) => {
        button.addEventListener('click', () => selectTask(button.dataset.humanParticipationTaskId));
      });
      bindHumanGateActions();
    }

    async function loadHumanParticipation() {
      renderHumanParticipationProjectScope();
      if (!state.selectedProjectId) {
        state.humanParticipation = [];
        state.humanParticipationCounts = {};
        renderHumanParticipation();
        document.querySelector('#human-participation-last-refresh').textContent = '请先创建或选择项目';
        return;
      }
      const response = await api(`/projects/${state.selectedProjectId}/human-participation?limit=200`);
      state.humanParticipation = response.items || [];
      state.humanParticipationCounts = response.counts || {};
      renderHumanParticipation(state.humanParticipationCounts);
      const refreshTime = new Date().toLocaleTimeString();
      document.querySelector('#human-participation-last-refresh').textContent = `刷新于 ${refreshTime}`;
    }

    function previewValue(value) {
      if (Array.isArray(value)) return value.join(', ');
      if (value && typeof value === 'object') return JSON.stringify(value);
      return value;
    }

    function previewRowsFromFields(fields) {
      if (!Array.isArray(fields)) return [];
      return fields.map((field) => `
        <div class="detail-item">
          <small class="muted">${escapeHtml(field.label || field.key || 'value')}</small>
          <div>${escapeHtml(previewValue(field.value))}</div>
        </div>
      `);
    }

    function payloadPreview(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const uiRows = previewRowsFromFields(payload.ui?.preview_fields);
      if (uiRows.length) return `<div class="detail-grid">${uiRows.join('')}</div>`;
      const keys = [
        'summary',
        'normalized_request',
        'title',
        'risks',
        'steps',
        'passed',
        'checks',
        'notes',
        'status',
      ];
      const rows = keys.filter((key) => key in payload).map((key) => {
        const value = previewValue(payload[key]);
        return `
          <div class="detail-item">
            <small class="muted">${escapeHtml(key)}</small>
            <div>${escapeHtml(value)}</div>
          </div>
        `;
      });
      return rows.length ? `<div class="detail-grid">${rows.join('')}</div>` : '';
    }

    function artifactStage(artifact) {
      return artifact.payload?.stage || ARTIFACT_STAGE_BY_TYPE[artifact.type] || 'UNKNOWN';
    }

    function artifactStageStatus(artifact) {
      return artifact.payload?.stage_status || 'COMPLETED';
    }

    function eventStage(event) {
      return event.payload?.stage || event.payload?.graph_stage || event.payload?.step || null;
    }

    function artifactForStage(stage, artifacts) {
      return artifacts.find((artifact) => artifactStage(artifact) === stage) || null;
    }

    function latestArtifactOfType(artifacts, type) {
      return [...(artifacts || [])].reverse().find((artifact) => artifact.type === type) || null;
    }

    function eventsForStage(stage, events) {
      return events.filter((event) => eventStage(event) === stage);
    }

    function stageStatusFromDetail(stage, artifacts, events) {
      const artifact = artifactForStage(stage, artifacts);
      if (artifact) return artifactStageStatus(artifact);
      const stageEvents = eventsForStage(stage, events);
      if (stageEvents.some((event) => event.type === 'GRAPH_STEP_FAILED')) return 'FAILED';
      if (stageEvents.some((event) => event.type === 'GRAPH_STEP_COMPLETED')) return 'COMPLETED';
      if (stageEvents.some((event) => event.type === 'GRAPH_STEP_STARTED')) return 'STARTED';
      return 'PENDING';
    }

    function errorReason(error) {
      if (!error || typeof error !== 'object') return '';
      if (typeof error.reason === 'string' && error.reason.trim()) return error.reason.trim();
      if (typeof error.error === 'string' && error.error.trim()) {
        const prefix = typeof error.error_type === 'string' && error.error_type.trim() ? `${error.error_type.trim()}: ` : '';
        return `${prefix}${error.error.trim()}`;
      }
      return '';
    }

    function isGenericTemporalFailureReason(reason) {
      return ['activity task failed', 'task failed: activity task failed'].includes(
        String(reason || '').trim().toLowerCase().replace(/\s+/g, ' '),
      );
    }

    function graphStepFailureReason(event) {
      const payload = event.payload || {};
      const message = payload.error || event.message;
      if (!message) return '';
      const prefix = payload.error_type ? `${payload.error_type}: ` : '';
      return `${eventStage(event) || 'Graph step'} failed: ${prefix}${message}`;
    }

    function verificationFailureReason(event) {
      const payload = event.payload || {};
      if (payload.accepted || payload.allowed_exit_code || payload.stage_status === 'SKIPPED') {
        return '';
      }
      const command = payload.command || 'verify command';
      const exitCode = payload.exit_code ?? 'unknown';
      return `Verification failed: ${command} exited with ${exitCode}`;
    }

    function failureReasonFromDetail(detail) {
      const events = [...(detail.events || [])].reverse();
      let taskFailureFallback = '';
      let genericTaskFailureFallback = '';
      for (const event of events) {
        const payload = event.payload || {};
        if (event.type === 'GRAPH_STEP_FAILED') {
          const reason = graphStepFailureReason(event);
          if (reason) return reason;
        }
        if (event.type === 'VERIFY_FAILED') {
          const reason = verificationFailureReason(event);
          if (reason) return reason;
        }
        if (event.type === 'TASK_FAILED' && payload.reason) {
          const reason = `Task failed: ${payload.reason}`;
          if (isGenericTemporalFailureReason(payload.reason)) {
            genericTaskFailureFallback = genericTaskFailureFallback || reason;
          } else {
            taskFailureFallback = taskFailureFallback || reason;
          }
        }
      }
      const failedNodeRuns = [...(detail.workflow_node_runs || [])].reverse();
      for (const run of failedNodeRuns) {
        if (run.status !== 'FAILED') continue;
        const reason = errorReason(run.error);
        if (reason) return `${run.node_id || 'Workflow node'} failed: ${reason}`;
      }
      const failedWorkflowRuns = [...(detail.workflow_runs || [])].reverse();
      for (const run of failedWorkflowRuns) {
        if (run.status !== 'FAILED') continue;
        const reason = errorReason(run.error);
        if (reason && !isGenericTemporalFailureReason(reason)) return `Workflow failed: ${reason}`;
      }
      return taskFailureFallback || genericTaskFailureFallback;
    }

    function resourceLockValue(lock, camelKey, snakeKey) {
      return lock?.[camelKey] ?? lock?.[snakeKey] ?? null;
    }

    function renderTaskLink(taskId) {
      if (!taskId || taskId === '-') return escapeHtml(taskId || '-');
      return `<a href="${taskDetailRouteHash(taskId)}" data-task-id="${escapeHtml(taskId)}">${escapeHtml(shortId(taskId))}</a>`;
    }

    function isStaleResourceLock(lock) {
      const status = String(lock?.status || '').toUpperCase();
      const expiresAt = resourceLockValue(lock, 'expiresAt', 'expires_at');
      if (status !== 'ACTIVE' || !expiresAt) return false;
      const parsed = Date.parse(expiresAt);
      return Number.isFinite(parsed) && parsed <= Date.now();
    }

    function renderResourceLocks(locks, { title = 'Resource locks', staleWarning = false } = {}) {
      if (!Array.isArray(locks) || !locks.length) return '';
      const hasStale = staleWarning || locks.some(isStaleResourceLock);
      return `
        <div class="callout ${hasStale ? 'warn' : ''} stack">
          <strong>${escapeHtml(title)}</strong>
          ${hasStale ? '<p class="muted">Stale lock warning：部分 active locks 的 TTL 已过期但尚未被 reconciler 回收。</p>' : ''}
          <div class="artifact-list">
            ${locks.map((lock) => {
              const resourceKey = resourceLockValue(lock, 'resourceKey', 'resource_key') || '-';
              const holderType = resourceLockValue(lock, 'holderType', 'holder_type') || '-';
              const holderId = resourceLockValue(lock, 'holderId', 'holder_id') || '-';
              const taskId = resourceLockValue(lock, 'taskId', 'task_id') || '-';
              const workflowRunId = resourceLockValue(lock, 'workflowRunId', 'workflow_run_id') || '-';
              const acquiredAt = resourceLockValue(lock, 'acquiredAt', 'acquired_at') || '-';
              const heartbeatAt = resourceLockValue(lock, 'heartbeatAt', 'heartbeat_at') || '-';
              const expiresAt = resourceLockValue(lock, 'expiresAt', 'expires_at') || '-';
              const stale = isStaleResourceLock(lock);
              return `
                <article class="artifact stage-card ${stale ? 'warn' : ''}">
                  <div class="row">
                    <strong class="workflow-table-mono">${escapeHtml(resourceKey)}</strong>
                    <span class="badge ${stale ? 'warn' : badgeClass(lock.status || 'active')}">${escapeHtml(lock.mode || '-')} · ${escapeHtml(lock.status || '-')}${stale ? ' · stale' : ''}</span>
                  </div>
                  <div class="detail-grid">
                    <div class="detail-item"><small class="muted">Holder</small><div>${escapeHtml(holderType)} · ${escapeHtml(shortId(holderId))}</div></div>
                    <div class="detail-item"><small class="muted">Holder task link</small><div>${renderTaskLink(taskId)}</div></div>
                    <div class="detail-item"><small class="muted">Workflow Run</small><div>${escapeHtml(shortId(workflowRunId))}</div></div>
                    <div class="detail-item"><small class="muted">Acquired</small><div>${escapeHtml(acquiredAt)}</div></div>
                    <div class="detail-item"><small class="muted">Heartbeat</small><div>${escapeHtml(heartbeatAt)}</div></div>
                    <div class="detail-item"><small class="muted">Expires</small><div>${escapeHtml(expiresAt)}</div></div>
                  </div>
                  ${lock.metadata ? `<pre class="log-content">${escapeHtml(formatPayload(lock.metadata))}</pre>` : ''}
                </article>
              `;
            }).join('')}
          </div>
        </div>
      `;
    }

    function renderResourceLockBlocking(detail) {
      const task = detail.task || {};
      const blocking = detail.resourceLockBlocking || detail.resource_lock_blocking || null;
      if (task.status !== 'BLOCKED_BY_RESOURCE_LOCK' && !blocking) return '';
      const resourceKey = blocking?.resource_key || blocking?.resourceKey || blocking?.requested_resource_key || blocking?.requestedResourceKey || '-';
      const requestedMode = blocking?.requested_mode || blocking?.requestedMode || '-';
      const blockingResourceKey = blocking?.blocking_resource_key || blocking?.blockingResourceKey || resourceKey;
      const blockingMode = blocking?.blocking_mode || blocking?.blockingMode || '-';
      const blockingHolderId = blocking?.blocking_holder_id || blocking?.blockingHolderId || blocking?.holder_id || blocking?.holderId || '-';
      const blockingTaskId = blocking?.blocking_task_id || blocking?.blockingTaskId || blocking?.conflicting_task_id || blocking?.conflictingTaskId || '-';
      const conflictReason = blocking?.conflict_reason || blocking?.conflictReason || blocking?.reason || blocking?.message || 'resource_lock_conflict';
      const heartbeatAt = blocking?.blocking_lock_heartbeat_at || blocking?.blockingLockHeartbeatAt || blocking?.lock_heartbeat_at || blocking?.lockHeartbeatAt || blocking?.heartbeat_at || blocking?.heartbeatAt || '-';
      const expiresAt = blocking?.blocking_lock_expires_at || blocking?.blockingLockExpiresAt || blocking?.expires_at || blocking?.expiresAt || blocking?.lock_expires_at || blocking?.lockExpiresAt || '-';
      return `
        <div class="callout warn stack">
          <strong>Blocked by resource lock</strong>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Requested resource</small><div class="workflow-table-mono">${escapeHtml(resourceKey)} · ${escapeHtml(requestedMode)}</div></div>
            <div class="detail-item"><small class="muted">Blocking resource</small><div class="workflow-table-mono">${escapeHtml(blockingResourceKey)} · ${escapeHtml(blockingMode)}</div></div>
            <div class="detail-item"><small class="muted">Blocking holder</small><div>${escapeHtml(shortId(blockingHolderId))}</div></div>
            <div class="detail-item"><small class="muted">Blocking task</small><div>${renderTaskLink(blockingTaskId)}</div></div>
            <div class="detail-item"><small class="muted">Conflict reason</small><div>${escapeHtml(conflictReason)}</div></div>
            <div class="detail-item"><small class="muted">Heartbeat</small><div>${escapeHtml(heartbeatAt)}</div></div>
            <div class="detail-item"><small class="muted">Lock expires</small><div>${escapeHtml(expiresAt)}</div></div>
          </div>
          <p class="muted">下一步：等待锁释放后重试该任务，或重新运行 start-ready 调度。</p>
          ${blocking ? `<details><summary>Resource lock payload</summary><pre class="log-content">${escapeHtml(formatPayload(blocking))}</pre></details>` : ''}
        </div>
      `;
    }

    function blockerValue(blocker, camelKey, snakeKey) {
      return blocker?.[camelKey] ?? blocker?.[snakeKey] ?? null;
    }

    function renderTaskBlockers(blockers) {
      if (!Array.isArray(blockers) || !blockers.length) return '';
      return `
        <div class="callout warn stack">
          <strong>Task Blockers</strong>
          <div class="artifact-list">
            ${blockers.map((blocker) => {
              const kind = blocker.kind || 'workflow_state';
              const resourceKey = blockerValue(blocker, 'resourceKey', 'resource_key');
              const blockingResourceKey = blockerValue(blocker, 'blockingResourceKey', 'blocking_resource_key');
              const blockingTaskId = blockerValue(blocker, 'blockingTaskId', 'blocking_task_id');
              const heartbeatAt = blockerValue(blocker, 'blockingLockHeartbeatAt', 'blocking_lock_heartbeat_at');
              const expiresAt = blockerValue(blocker, 'blockingLockExpiresAt', 'blocking_lock_expires_at');
              const upstreamTaskIds = blockerValue(blocker, 'upstreamTaskIds', 'upstream_task_ids') || [];
              return `
                <article class="artifact stage-card">
                  <div class="row">
                    <strong>${escapeHtml(kind)}</strong>
                    <span class="badge warn">${escapeHtml(blocker.reason || '-')}</span>
                  </div>
                  <p class="muted">${escapeHtml(blocker.message || '')}</p>
                  <div class="detail-grid">
                    ${resourceKey ? `<div class="detail-item"><small class="muted">Requested resource</small><div class="workflow-table-mono">${escapeHtml(resourceKey)} · ${escapeHtml(blockerValue(blocker, 'requestedMode', 'requested_mode') || '-')}</div></div>` : ''}
                    ${blockingResourceKey ? `<div class="detail-item"><small class="muted">Blocking resource</small><div class="workflow-table-mono">${escapeHtml(blockingResourceKey)} · ${escapeHtml(blockerValue(blocker, 'blockingMode', 'blocking_mode') || '-')}</div></div>` : ''}
                    ${blockerValue(blocker, 'blockingHolderId', 'blocking_holder_id') ? `<div class="detail-item"><small class="muted">Blocking holder</small><div>${escapeHtml(shortId(blockerValue(blocker, 'blockingHolderId', 'blocking_holder_id')))}</div></div>` : ''}
                    ${blockingTaskId ? `<div class="detail-item"><small class="muted">Blocking task</small><div>${renderTaskLink(blockingTaskId)}</div></div>` : ''}
                    ${heartbeatAt ? `<div class="detail-item"><small class="muted">Heartbeat</small><div>${escapeHtml(heartbeatAt)}</div></div>` : ''}
                    ${expiresAt ? `<div class="detail-item"><small class="muted">Expires</small><div>${escapeHtml(expiresAt)}</div></div>` : ''}
                    ${upstreamTaskIds.length ? `<div class="detail-item"><small class="muted">Upstream tasks</small><div>${upstreamTaskIds.map(renderTaskLink).join(', ')}</div></div>` : ''}
                    ${blockerValue(blocker, 'nextAction', 'next_action') ? `<div class="detail-item"><small class="muted">Next action</small><div>${escapeHtml(blockerValue(blocker, 'nextAction', 'next_action'))}</div></div>` : ''}
                  </div>
                </article>
              `;
            }).join('')}
          </div>
        </div>
      `;
    }

    function eventSummary(event) {
      const payload = event.payload || {};
      if (event.type === 'TASK_FAILED' && payload.reason) {
        return `
          <div class="event-summary">
            <strong>Failure reason:</strong> ${escapeHtml(payload.reason)}
          </div>
        `;
      }
      if (event.type === 'GRAPH_STEP_FAILED') {
        const error = [payload.error_type, payload.error || event.message]
          .filter(Boolean)
          .join(': ');
        const stage = eventStage(event) || 'UNKNOWN';
        return `
          <div class="event-summary">
            <strong>Step failure:</strong> ${escapeHtml(stage)} · ${escapeHtml(error)}
          </div>
        `;
      }
      if (event.type === 'VERIFY_COMPLETED' && (payload.stage_status === 'SKIPPED' || (payload.accepted && payload.passed === false) || payload.allowed_exit_code)) {
        const command = payload.command || 'verify command';
        const exitCode = payload.exit_code ?? 'unknown';
        const summary = payload.summary || 'Verification accepted.';
        return `
          <div class="event-summary">
            <strong>Verify accepted:</strong> ${escapeHtml(command)} · exit ${escapeHtml(exitCode)} · ${escapeHtml(summary)}
          </div>
        `;
      }
      if (event.type === 'VERIFY_FAILED') {
        const command = payload.command || 'verify command';
        const exitCode = payload.exit_code ?? 'unknown';
        if (payload.accepted || payload.allowed_exit_code || payload.stage_status === 'SKIPPED') {
          const summary = payload.summary || 'Verification accepted.';
          return `
            <div class="event-summary">
              <strong>Verify accepted:</strong> ${escapeHtml(command)} · exit ${escapeHtml(exitCode)} · ${escapeHtml(summary)}
            </div>
          `;
        }
        return `
          <div class="event-summary">
            <strong>Verify failed:</strong> ${escapeHtml(command)} · exit ${escapeHtml(exitCode)}
          </div>
        `;
      }
      return '';
    }

    function stageSummary(payload) {
      if (!payload || typeof payload !== 'object' || !payload.stage) return '';
      const status = payload.stage_status ? ` · ${payload.stage_status}` : '';
      const badge = badgeClass(payload.stage_status || payload.stage);
      return `
        <p>
          <span class="badge ${badge}">
            ${escapeHtml(payload.stage)}${escapeHtml(status)}
          </span>
        </p>
      `;
    }

    function renderEvent(event) {
      const payload = event.payload ? formatPayload(event.payload) : '';
      return `
        <article class="event">
          <div class="row">
            <strong>${escapeHtml(event.type)}</strong>
            <small class="muted">${escapeHtml(event.created_at)}</small>
          </div>
          ${stageSummary(event.payload)}
          <p>${escapeHtml(event.message)}</p>
          ${eventSummary(event)}
          ${payload ? `
            <details>
              <summary>Payload</summary>
              <pre>${escapeHtml(payload)}</pre>
            </details>
          ` : ''}
        </article>
      `;
    }

    function renderOutputBlock(label, output, open = false) {
      if (!output) return '';
      return `
        <details class="output-block" ${open ? 'open' : ''}>
          <summary>${escapeHtml(label)}</summary>
          <pre>${escapeHtml(output)}</pre>
        </details>
      `;
    }

    function renderVerifyOutput(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const rows = [
        ['Passed', payload.passed],
        ['Exit code', payload.exit_code],
        ['Command', payload.command],
        ['CWD', payload.cwd],
        [
          'Duration',
          payload.duration_ms === undefined ? undefined : `${payload.duration_ms}ms`,
        ],
        ['Timed out', payload.timed_out],
      ].filter(([, value]) => value !== undefined && value !== null && value !== '');
      const output = [
        renderOutputBlock('stdout', payload.stdout),
        renderOutputBlock('stderr', payload.stderr, Boolean(payload.stderr)),
      ].join('');
      return `
        <section class="verify-output" aria-label="Verification output">
          <h4>验证输出</h4>
          ${rows.length ? `<div class="detail-grid">${rows.map(([label, value]) => `
            <div class="detail-item">
              <small class="muted">${escapeHtml(label)}</small>
              <div>${escapeHtml(previewValue(value))}</div>
            </div>
          `).join('')}</div>` : ''}
          ${output || '<p class="muted">无验证输出。</p>'}
        </section>
      `;
    }

    function renderPatchPreview(payload) {
      if (!payload || typeof payload !== 'object' || !payload.diff) return '';
      const applied = payload.applied === true ? '已应用' : '未应用 / patch proposal only';
      return `
        <section class="patch-preview" aria-label="Patch proposal">
          <h4>Patch 提案</h4>
          <p><span class="badge ${payload.applied === true ? 'ok' : 'warn'}">${applied}</span></p>
          <pre>${escapeHtml(payload.diff)}</pre>
        </section>
      `;
    }

    function renderListItems(items) {
      if (!Array.isArray(items) || !items.length) return '<p class="muted">无。</p>';
      return `<ul>${items.map((item) => `<li>${escapeHtml(previewValue(item))}</li>`).join('')}</ul>`;
    }

    function renderDiffReviewPackage(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const commands = payload.test_results?.commands || [];
      return `
        <section class="diff-review-package" aria-label="Diff review package">
          <h4>变更审核包</h4>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">测试状态</small>
              <div>${escapeHtml(payload.test_results?.status || 'UNKNOWN')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">建议</small>
              <div>${escapeHtml(payload.recommendation || 'manual_review')}</div>
            </div>
          </div>
          <h5>变更摘要</h5>
          <p>${escapeHtml(payload.summary || '')}</p>
          <h5>修改文件列表</h5>
          ${renderListItems(payload.changed_files)}
          <h5>关键 diff</h5>
          ${renderListItems(payload.notable_diffs)}
          ${payload.diff_preview ? `<details><summary>Diff preview</summary><pre>${escapeHtml(payload.diff_preview)}</pre></details>` : ''}
          <h5>测试结果</h5>
          ${commands.length ? `<div class="detail-grid">${commands.map((command) => `
            <div class="detail-item">
              <small class="muted">${escapeHtml(command.artifact_type || 'command')}</small>
              <div>${escapeHtml(command.command || (command.argv || []).join(' ') || 'unknown')}</div>
              <small class="muted">${escapeHtml(command.stage_status || command.exit_code || '')}</small>
            </div>
          `).join('')}</div>` : '<p class="muted">无测试结果。</p>'}
          <h5>风险点</h5>
          ${renderListItems(payload.risk_notes)}
          <h5>未解决问题</h5>
          ${renderListItems(payload.unresolved_issues)}
        </section>
      `;
    }

    function renderDeliveryReport(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const commands = payload.test_results?.commands || [];
      const decisions = Array.isArray(payload.human_gate_decisions) ? payload.human_gate_decisions : [];
      return `
        <section class="delivery-report" aria-label="Delivery report">
          <h3>交付总结</h3>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">任务状态</small>
              <div>${escapeHtml(payload.task_status || payload.status || 'UNKNOWN')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">验证结果</small>
              <div>${escapeHtml(payload.test_results?.status || 'UNKNOWN')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">PR 链接</small>
              <div>${payload.pr_link ? `<a href="${escapeHtml(payload.pr_link)}" target="_blank" rel="noreferrer">${escapeHtml(payload.pr_link)}</a>` : '无'}</div>
            </div>
          </div>
          <h4>需求摘要</h4>
          <p>${escapeHtml(payload.requirement_summary || '无。')}</p>
          <h4>实现摘要</h4>
          <p>${escapeHtml(payload.implementation_summary || payload.task_summary || '无。')}</p>
          <h4>修改文件</h4>
          ${renderListItems(payload.changed_files)}
          <h4>验证结果</h4>
          ${commands.length ? `<div class="detail-grid">${commands.map((command) => `
            <div class="detail-item">
              <small class="muted">${escapeHtml(command.artifact_type || 'command')}</small>
              <div>${escapeHtml(command.command || (command.argv || []).join(' ') || 'unknown')}</div>
              <small class="muted">${escapeHtml(command.stage_status || command.exit_code || '')}</small>
            </div>
          `).join('')}</div>` : '<p class="muted">无验证命令记录。</p>'}
          <h4>人工审批记录</h4>
          ${decisions.length ? `<ul>${decisions.map((decision) => `
            <li>
              ${escapeHtml(decision.gate_type || 'human_gate')}：${escapeHtml(decision.decision || decision.status || 'UNKNOWN')}
              by ${escapeHtml(decision.decided_by || 'unknown')}
              ${decision.decision_reason ? `，${escapeHtml(decision.decision_reason)}` : ''}
            </li>
          `).join('')}</ul>` : '<p class="muted">无人工审批记录。</p>'}
          <h4>PR / 发布结果</h4>
          <pre>${escapeHtml(formatPayload({ pr_result: payload.pr_result, merge_result: payload.merge_result, deployment_result: payload.deployment_result }))}</pre>
          <h4>遗留问题</h4>
          ${renderListItems(payload.known_issues)}
          <h4>后续建议</h4>
          ${renderListItems(payload.follow_up_recommendations)}
        </section>
      `;
    }

    function renderDeliveryReportLink(taskId, artifact = null) {
      if (!taskId || !artifact) return '';
      const href = taskDeliveryReportRouteHash(taskId);
      return `
        <article class="artifact">
          <div class="row">
            <div>
              <strong>交付报告已生成</strong>
              <p class="muted">${escapeHtml(artifact.type || 'DELIVERY_REPORT')} · ${escapeHtml(artifact.name || `Artifact ${artifact.id}`)}</p>
              <small class="muted">${escapeHtml(artifact.created_at || '')}</small>
            </div>
            <a class="nav-link" href="${escapeHtml(href)}">查看交付报告</a>
          </div>
          <p class="muted">报告可能较大，将在独立页面按需加载完整内容。</p>
        </article>
      `;
    }

    function renderArtifact(artifact) {
      if (artifact.type === 'DELIVERY_REPORT') {
        return renderDeliveryReportLink(state.selectedTaskId, artifact);
      }
      const payload = formatPayload(artifact.payload);
      const stage = artifactStage(artifact);
      const stageStatus = artifactStageStatus(artifact);
      const linkage = [
        artifact.workflow_run_id ? `workflow_run_id: ${artifact.workflow_run_id}` : '',
        artifact.node_run_id ? `node_run_id: ${artifact.node_run_id}` : '',
      ].filter(Boolean).join(' · ');
      return `
        <article class="artifact">
          <div class="row">
            <div>
              <strong>${escapeHtml(stage)} · ${escapeHtml(stageStatus)}</strong>
              <p class="muted">${escapeHtml(artifact.type)} · ${escapeHtml(artifact.name)}</p>
              ${linkage ? `<small class="muted">${escapeHtml(linkage)}</small>` : ''}
            </div>
            <small class="muted">${escapeHtml(artifact.created_at)}</small>
          </div>
          ${payloadPreview(artifact.payload)}
          ${artifact.type === 'DIFF_PREVIEW' ? renderPatchPreview(artifact.payload) : ''}
          ${artifact.type === 'DIFF_REVIEW_PACKAGE' ? renderDiffReviewPackage(artifact.payload) : ''}
          ${artifact.type === 'DELIVERY_REPORT' ? renderDeliveryReport(artifact.payload) : ''}
          ${['VERIFY_RESULT', 'COMMAND_OUTPUT'].includes(artifact.type)
            ? renderVerifyOutput(artifact.payload)
            : ''}
          <details>
            <summary>Raw artifact JSON</summary>
            <pre>${escapeHtml(payload)}</pre>
          </details>
        </article>
      `;
    }

    function eventsForNode(nodeId, events) {
      return events.filter((event) => event.payload?.node_id === nodeId);
    }

    function artifactsForNode(nodeId, artifacts) {
      return artifacts.filter((artifact) => artifact.payload?.node_id === nodeId);
    }

    function nodeRunsForWorkflowRun(workflowRunId, detail) {
      if (!workflowRunId) return [];
      return (detail.workflow_node_runs || []).filter(
        (nodeRun) => nodeRun.workflow_run_id === workflowRunId,
      );
    }

    function nodeRunsForNode(nodeId, workflowRunId, detail) {
      return nodeRunsForWorkflowRun(workflowRunId, detail).filter(
        (nodeRun) => nodeRun.node_id === nodeId,
      );
    }

    function latestNodeRunForNode(nodeId, workflowRunId, detail) {
      return [...nodeRunsForNode(nodeId, workflowRunId, detail)].reverse()[0] || null;
    }

    function artifactsForNodeRun(nodeRun, artifacts) {
      if (!nodeRun) return [];
      return artifacts.filter((artifact) => (
        artifact.node_run_id === nodeRun.id || (
          !artifact.node_run_id &&
          artifact.workflow_run_id === nodeRun.workflow_run_id &&
          artifact.payload?.node_id === nodeRun.node_id
        )
      ));
    }

    function renderNodeRunPayloadBlocks(nodeRun, linkedArtifacts) {
      const blocks = [
        renderOutputBlock('Node input JSON', formatPayload(nodeRun.input)),
        renderOutputBlock('Node output JSON', formatPayload(nodeRun.output), Boolean(nodeRun.output)),
        renderOutputBlock('Node error JSON', formatPayload(nodeRun.error), Boolean(nodeRun.error)),
      ];
      if (linkedArtifacts.length) {
        blocks.push(`
          <details>
            <summary>Linked artifacts (${escapeHtml(linkedArtifacts.length)})</summary>
            <div class="artifact-list">${linkedArtifacts.map(renderArtifact).join('')}</div>
          </details>
        `);
      }
      const rendered = blocks.filter(Boolean).join('');
      return rendered || '<p class="muted">暂无节点输出。</p>';
    }

    function renderNodeRunDetails(nodeRun, artifacts) {
      const linkedArtifacts = artifactsForNodeRun(nodeRun, artifacts);
      return `
        <article class="artifact stage-card ${String(nodeRun.status || '').toLowerCase()}">
          <div class="row">
            <div>
              <strong>${escapeHtml(nodeRun.node_id)}</strong>
              <p class="muted">${escapeHtml(nodeRun.node_type)} · attempt ${escapeHtml(nodeRun.attempt)}</p>
              <small class="muted">node_run_id: ${escapeHtml(nodeRun.id)}</small>
            </div>
            <span class="badge ${badgeClass(nodeRun.status)}">${escapeHtml(nodeRun.status)}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">Started</small>
              <div>${escapeHtml(nodeRun.started_at || '未开始')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">Completed</small>
              <div>${escapeHtml(nodeRun.completed_at || '未完成')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">Artifacts</small>
              <div>${escapeHtml(linkedArtifacts.length)}</div>
            </div>
          </div>
          ${renderNodeRunPayloadBlocks(nodeRun, linkedArtifacts)}
        </article>
      `;
    }

    function taskExecutionConnectionLabel() {
      const labels = {
        connecting: 'Connecting',
        live: 'Live',
        reconnecting: 'Reconnecting',
        closed: 'Closed',
        unavailable: 'Unavailable',
      };
      return labels[state.taskExecutionConnectionState] || state.taskExecutionConnectionState || 'Closed';
    }

    function taskExecutionConnectionBadge() {
      const badge = state.taskExecutionConnectionState === 'live'
        ? 'ok'
        : state.taskExecutionConnectionState === 'reconnecting'
          ? 'warn'
          : state.taskExecutionConnectionState === 'connecting'
            ? 'primary-soft'
            : 'neutral';
      return `<span class="badge ${badge}">${escapeHtml(taskExecutionConnectionLabel())}</span>`;
    }

    function latestTaskExecutionEvent(detail, types = null) {
      const streamEvents = state.taskExecutionStreamTaskId === detail.task?.id ? state.taskExecutionEvents : [];
      const allEvents = [...(detail.events || []), ...streamEvents];
      return [...allEvents].reverse().find((event) => !types || types.includes(event.type)) || null;
    }

    function latestTaskExecutionNodeRun(detail, nodeId = null) {
      const runs = detail.workflow_node_runs || [];
      const candidates = nodeId ? runs.filter((run) => run.node_id === nodeId) : runs;
      return [...candidates].reverse()[0] || null;
    }

    function latestTaskExecutionArtifact(detail, nodeRun = null) {
      const artifacts = detail.artifacts || [];
      const candidates = nodeRun ? artifactsForNodeRun(nodeRun, artifacts) : artifacts;
      return [...candidates].reverse().find((artifact) => artifact.type !== 'DELIVERY_REPORT') || null;
    }

    function boundedOutput(value, maxChars = 6000) {
      if (!value) return '';
      const text = String(value);
      return text.length <= maxChars ? text : `... [truncated] ${text.slice(-maxChars)}`;
    }

    function renderTaskExecutionLiveEvent(event) {
      const payload = event.payload || {};
      const meta = [
        payload.stage,
        payload.stage_status,
        payload.node_id,
        payload.node_type,
        payload.artifact_type,
      ].filter(Boolean).join(' · ');
      return `
        <article class="event">
          <div class="row">
            <strong>${escapeHtml(event.type)}</strong>
            <small class="muted">${escapeHtml(event.created_at || '')}</small>
          </div>
          ${meta ? `<small class="muted">${escapeHtml(meta)}</small>` : ''}
          <p>${escapeHtml(event.message || '')}</p>
        </article>
      `;
    }

    function renderTaskExecutionOutput(detail, nodeRun, artifact) {
      const artifactPayload = artifact?.payload || null;
      const stdout = boundedOutput(artifactPayload?.stdout);
      const stderr = boundedOutput(artifactPayload?.stderr);
      const blocks = [
        nodeRun ? renderOutputBlock('Latest node output JSON', formatPayload(nodeRun.output), Boolean(nodeRun.output)) : '',
        nodeRun ? renderOutputBlock('Latest node error JSON', formatPayload(nodeRun.error), Boolean(nodeRun.error)) : '',
        artifact ? renderOutputBlock(`Latest artifact JSON · ${artifact.type}`, formatPayload(artifactPayload)) : '',
        stdout ? renderOutputBlock('stdout tail', stdout, true) : '',
        stderr ? renderOutputBlock('stderr tail', stderr, true) : '',
      ].filter(Boolean).join('');
      return blocks || '<p class="muted">暂未产生节点输出或 artifact；请观察实时事件和 heartbeat。</p>';
    }

    function renderTaskExecutionLivePanel(detail) {
      const task = detail.task || {};
      const isSelectedStream = state.taskExecutionStreamTaskId === task.id;
      const streamEvents = isSelectedStream ? state.taskExecutionEvents : [];
      const latestNodeEvent = latestTaskExecutionEvent(detail, ['GRAPH_STEP_STARTED', 'GRAPH_STEP_COMPLETED', 'GRAPH_STEP_FAILED']);
      const nodeId = latestNodeEvent?.payload?.node_id || null;
      const nodeRun = latestTaskExecutionNodeRun(detail, nodeId);
      const artifact = latestTaskExecutionArtifact(detail, nodeRun);
      const nodePayload = latestNodeEvent?.payload || {};
      const stageValue = nodePayload.stage || (artifact ? artifactStage(artifact) : '-');
      const visibleEvents = streamEvents.length ? [...streamEvents].slice(-10).reverse() : [...(detail.events || [])].slice(-10).reverse();
      const streamHint = isTaskExecutionActive(task.status)
        ? '正在通过 SSE 接收该 Task 的执行事件；节点输出会随事件刷新。'
        : 'Task 未处于运行态，显示最近的执行记录。';
      const heartbeat = state.taskExecutionLastHeartbeatAt ? ` · heartbeat ${formatDateTime(state.taskExecutionLastHeartbeatAt)}` : '';
      return `
        <section class="panel stack" aria-label="Running task live process">
          <div class="row">
            <div>
              <h3>实时执行过程</h3>
              <p class="muted">${escapeHtml(streamHint)}${escapeHtml(heartbeat)}</p>
            </div>
            <div class="row">
              ${taskExecutionConnectionBadge()}
              <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status || '-')}</span>
            </div>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Current stage</small><div>${escapeHtml(stageValue)}</div></div>
            <div class="detail-item"><small class="muted">Node</small><div>${escapeHtml(nodePayload.node_id || nodeRun?.node_id || '-')}</div></div>
            <div class="detail-item"><small class="muted">Node type</small><div>${escapeHtml(nodePayload.node_type || nodeRun?.node_type || '-')}</div></div>
            <div class="detail-item"><small class="muted">Node status</small><div>${escapeHtml(nodeRun?.status || nodePayload.stage_status || '-')}</div></div>
            <div class="detail-item"><small class="muted">Workflow run</small><div>${escapeHtml(shortId(nodePayload.workflow_run_id || nodeRun?.workflow_run_id || '-'))}</div></div>
            <div class="detail-item"><small class="muted">Latest event id</small><div>${escapeHtml(state.taskExecutionLastEventId || latestTaskExecutionEvent(detail)?.id || '-')}</div></div>
          </div>
          <details open>
            <summary>最新输出 / Artifact</summary>
            ${renderTaskExecutionOutput(detail, nodeRun, artifact)}
          </details>
          <details open>
            <summary>实时事件流 (${escapeHtml(visibleEvents.length)})</summary>
            <div class="timeline">${visibleEvents.length ? visibleEvents.map(renderTaskExecutionLiveEvent).join('') : '<p class="muted">等待事件。</p>'}</div>
          </details>
        </section>
      `;
    }

    function primaryWorkflowRun(detail) {
      const runs = detail.workflow_runs || [];
      return runs.find((run) => run.pipeline_step_order === null || run.pipeline_step_order === undefined)
        || runs[0]
        || null;
    }

    function nodeStatus(nodeId, events, artifacts) {
      const nodeEvents = eventsForNode(nodeId, events);
      if (nodeEvents.some((event) => event.type === 'GRAPH_STEP_FAILED')) return 'FAILED';
      const completed = [...nodeEvents].reverse().find(
        (event) => event.type === 'GRAPH_STEP_COMPLETED'
      );
      if (completed) return completed.payload?.stage_status === 'FAILED' ? 'FAILED' : 'SUCCEEDED';
      if (nodeEvents.some((event) => event.type === 'GRAPH_STEP_STARTED')) return 'RUNNING';
      const nodeArtifacts = artifactsForNode(nodeId, artifacts);
      if (nodeArtifacts.length) {
        return nodeArtifacts.some((artifact) => artifact.payload?.stage_status === 'FAILED')
          ? 'FAILED'
          : 'SUCCEEDED';
      }
      return 'PENDING';
    }

    function latestNodeEvent(nodeId, events) {
      return [...eventsForNode(nodeId, events)].reverse()[0] || null;
    }

    function nodeFailureMessage(nodeId, events) {
      const failed = [...eventsForNode(nodeId, events)].reverse().find(
        (event) => event.type === 'GRAPH_STEP_FAILED'
      );
      if (!failed) return '';
      const payload = failed.payload || {};
      return [payload.error_type, payload.error || failed.message].filter(Boolean).join(': ');
    }

    function renderExecutionGraph(detail, workflowDefinition) {
      const documentValue = workflowDefinition?.normalized_json || {};
      const nodes = documentValue?.spec?.nodes || [];
      if (!nodes.length) {
        return `
          <div id="execution-graph" class="execution-graph">
            <p class="muted">暂无 Workflow 节点信息。</p>
          </div>
        `;
      }
      const workflowRun = primaryWorkflowRun(detail);
      const events = detail.events || [];
      const artifacts = detail.artifacts || [];
      return `
        <div id="execution-graph" class="workflow-phase-groups">
          ${nodesByPhase(documentValue, nodes).map((group) => `
            <section class="workflow-phase-node-group ${group.phase ? '' : 'unassigned'}">
              <div class="row">
                <div>
                  <h4>${escapeHtml(group.phase ? phaseLabel(group.phase) : '未分配')}</h4>
                  ${group.phase?.description ? `<p class="muted">${escapeHtml(group.phase.description)}</p>` : ''}
                </div>
                <span class="badge primary-soft">${escapeHtml(group.nodes.length)} nodes</span>
              </div>
              <div class="execution-graph">
                ${group.nodes.map((node) => {
                  const latestRun = latestNodeRunForNode(node.id, workflowRun?.id, detail);
                  const nodeRuns = nodeRunsForNode(node.id, workflowRun?.id, detail);
                  const status = latestRun?.status || nodeStatus(node.id, events, artifacts);
                  const latestEvent = latestNodeEvent(node.id, events);
                  const failure = latestRun?.error
                    ? formatPayload(latestRun.error)
                    : nodeFailureMessage(node.id, events);
                  const nodeArtifacts = latestRun
                    ? artifactsForNodeRun(latestRun, artifacts)
                    : artifactsForNode(node.id, artifacts);
                  return `
                    <article class="node-card ${String(status).toLowerCase()}">
                      <div class="row">
                        <strong>${escapeHtml(node.id)}</strong>
                        <span class="badge ${badgeClass(status)}">${escapeHtml(status)}</span>
                        ${phaseBadgeHtml(documentValue, node)}
                      </div>
                      <small class="muted">uses: ${escapeHtml(node.uses)}</small>
                      <small class="muted">
                        needs: ${escapeHtml((node.needs || []).join(', ') || '-')}
                      </small>
                      ${latestRun ? `
                        <small class="muted">
                          node_run_id: ${escapeHtml(latestRun.id)} · attempt ${escapeHtml(latestRun.attempt)}
                        </small>
                        <small class="muted">
                          started: ${escapeHtml(latestRun.started_at || '未开始')} ·
                          completed: ${escapeHtml(latestRun.completed_at || '未完成')}
                        </small>
                      ` : '<small class="muted">暂无 node run 记录。</small>'}
                      ${latestEvent ? `
                        <small class="muted">
                          最近事件：${escapeHtml(latestEvent.type)} ·
                          ${escapeHtml(latestEvent.created_at)}
                        </small>
                      ` : ''}
                      ${nodeArtifacts.length ? `
                        <small class="muted">
                          Artifacts：${escapeHtml(
                            nodeArtifacts.map((artifact) => artifact.type).join(', ')
                          )}
                        </small>
                      ` : ''}
                      ${failure ? `
                        <div class="callout bad"><strong>失败：</strong><pre>${escapeHtml(failure)}</pre></div>
                      ` : ''}
                      ${nodeRuns.length ? `
                        <details open>
                          <summary>节点输出 (${escapeHtml(nodeRuns.length)} run${nodeRuns.length > 1 ? 's' : ''})</summary>
                          <div class="artifact-list">
                            ${nodeRuns.map((nodeRun) => renderNodeRunDetails(nodeRun, artifacts)).join('')}
                          </div>
                        </details>
                      ` : '<p class="muted">暂无节点输出。</p>'}
                      <details>
                        <summary>节点配置</summary>
                        <pre>${escapeHtml(formatPayload(nodeConfig(node)))}</pre>
                      </details>
                    </article>
                  `;
                }).join('')}
              </div>
            </section>
          `).join('')}
        </div>
      `;
    }

    async function workflowDefinitionForTask(task) {
      if (!task.workflow_definition_id || !task.workflow_definition_version) return null;
      return getWorkflowDetail(task.workflow_definition_id, task.workflow_definition_version);
    }

    function renderPipelineStages(detail) {
      const steps = detail.pipeline_steps || [];
      if (!steps.length) return '';
      const runs = detail.workflow_runs || [];
      const artifacts = detail.artifacts || [];
      const events = detail.events || [];
      const stageCards = steps.map((step) => {
        const run = runs.find((item) => item.pipeline_step_order === step.step_order) || null;
        const runArtifacts = run
          ? artifacts.filter((artifact) => artifact.workflow_run_id === run.id)
          : [];
        const runEvents = run
          ? events.filter((event) => event.payload?.workflow_run_id === run.id)
          : [];
        const runNodeRuns = run ? nodeRunsForWorkflowRun(run.id, detail) : [];
        const status = run?.status || 'PENDING';
        return `
          <article class="artifact stage-card ${status.toLowerCase()}">
            <div class="row">
              <div>
                <strong>${escapeHtml(step.step_order)}. ${escapeHtml(step.step_name)}</strong>
                <p class="muted">
                  ${escapeHtml(step.workflow_id)}@${escapeHtml(step.workflow_version)}
                </p>
                <small class="muted">sha256: ${escapeHtml(step.workflow_sha256)}</small>
              </div>
              <span class="badge ${badgeClass(status)}">${escapeHtml(status)}</span>
            </div>
            <div class="detail-grid">
              <div class="detail-item">
                <small class="muted">Workflow Run</small>
                <div>${escapeHtml(run?.id || '未创建')}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Started</small>
                <div>${escapeHtml(run?.started_at || '未开始')}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Completed</small>
                <div>${escapeHtml(run?.completed_at || '未完成')}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Artifacts</small>
                <div>${escapeHtml(runArtifacts.length)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Node runs</small>
                <div>${escapeHtml(runNodeRuns.length)}</div>
              </div>
            </div>
            ${run?.error ? `<div class="callout bad"><pre>${escapeHtml(formatPayload(run.error))}</pre></div>` : ''}
            ${runNodeRuns.length ? `
              <details open>
                <summary>Node runs</summary>
                <div class="artifact-list">
                  ${runNodeRuns.map((nodeRun) => renderNodeRunDetails(nodeRun, artifacts)).join('')}
                </div>
              </details>
            ` : '<p class="muted">该阶段暂无 node run 输出。</p>'}
            ${runArtifacts.length ? `
              <details>
                <summary>Stage artifacts</summary>
                <div class="artifact-list">${runArtifacts.map(renderArtifact).join('')}</div>
              </details>
            ` : '<p class="muted">该阶段暂无产物。</p>'}
            ${runEvents.length ? `
              <details>
                <summary>Stage events</summary>
                <div class="timeline">${runEvents.map(renderEvent).join('')}</div>
              </details>
            ` : ''}
          </article>
        `;
      }).join('');
      return `
        <h3>Pipeline 执行阶段</h3>
        <div id="pipeline-stage-list" class="artifact-list pipeline-stage-list">
          ${stageCards}
        </div>
      `;
    }

    function renderStageArtifact(stage, artifact, artifacts, events) {
      const status = stageStatusFromDetail(stage, artifacts, events);
      if (!artifact) {
        return `
          <article class="artifact stage-card pending">
            <div class="row">
              <div>
                <strong>${escapeHtml(stage)} · ${escapeHtml(status)}</strong>
                <p class="muted">
                  ${escapeHtml(STAGE_ARTIFACT_TYPE_BY_STAGE[stage] || 'artifact')} 尚未生成。
                </p>
              </div>
              <span class="badge ${badgeClass(status)}">${escapeHtml(status)}</span>
            </div>
          </article>
        `;
      }
      return renderArtifact(artifact).replace('class="artifact"', 'class="artifact stage-card"');
    }

    function renderHumanGateCard(gate) {
      const metadata = gate.metadata || {};
      const isPending = gate.status === 'PENDING';
      const gateType = metadata.gate_type || 'human_gate';
      const title = gateType === 'diff_review' ? 'HUMAN_GATE：确认代码变更' : `HUMAN_GATE：${gateType}`;
      const actions = isPending ? `
        <div class="row">
          <button type="button" data-human-gate-action="approve" data-human-gate-id="${escapeHtml(gate.id)}">确认并创建 PR</button>
          <button class="secondary" type="button" data-human-gate-action="request-changes" data-human-gate-id="${escapeHtml(gate.id)}">要求修改</button>
          <button class="secondary" type="button" data-human-gate-action="reject" data-human-gate-id="${escapeHtml(gate.id)}">拒绝</button>
        </div>
      ` : '';
      return `
        <article class="artifact stage-card ${isPending ? 'pending' : 'completed'}">
          <div class="row">
            <div>
              <strong>${escapeHtml(title)}</strong>
              <p class="muted">Gate Type：${escapeHtml(gateType)}</p>
            </div>
            <span class="badge ${badgeClass(gate.status)}">${escapeHtml(gate.status)}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">风险等级</small>
              <div>${escapeHtml(gate.risk_level || metadata.risk_level || 'medium')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">显示产物</small>
              <div>${escapeHtml(previewValue(metadata.display_artifacts || []))}</div>
            </div>
            <div class="detail-item">
              <small class="muted">原因</small>
              <div>${escapeHtml(gate.risk_reason || '')}</div>
            </div>
          </div>
          ${actions}
        </article>
      `;
    }

    function renderHumanGates(gates) {
      if (!Array.isArray(gates) || !gates.length) return '';
      return `
        <h3>Human Gates</h3>
        <div class="artifact-list human-gate-list">
          ${gates.map(renderHumanGateCard).join('')}
        </div>
      `;
    }

    function renderTaskWorkItems(detail) {
      const memberships = detail.work_items || [];
      if (!Array.isArray(memberships) || !memberships.length) return '';
      return `
        <section class="callout stack">
          <div>
            <strong>所属 WorkItem</strong>
            <p class="muted">该任务由以下 WorkItem / Plan 物化生成。</p>
          </div>
          <div class="artifact-list">
            ${memberships.map((membership) => {
              const workItem = membership.work_item || {};
              const link = membership.link || {};
              const workItemHref = workItem.id ? workItemRouteHash(workItem.id, 'tasks') : '#/work-items';
              const packageText = link.workPackageId ? ` · Package ${escapeHtml(link.workPackageId)}` : '';
              const roleText = link.role || link.link_type || '-';
              return `
                <article class="artifact">
                  <div class="row">
                    <div>
                      <strong>${escapeHtml(workItem.title || workItem.id || '-')}</strong>
                      <p class="muted">
                        ${escapeHtml(workItem.id || '-')}
                        · Plan ${escapeHtml(link.plan_id || '-')}${packageText}
                      </p>
                    </div>
                    <span class="badge ${badgeClass(workItem.status)}">${escapeHtml(workItem.status || '-')}</span>
                  </div>
                  <div class="row">
                    <span class="badge neutral">${escapeHtml(roleText)}</span>
                    <a class="secondary-link" href="${escapeHtml(workItemHref)}">查看 WorkItem</a>
                  </div>
                </article>
              `;
            }).join('')}
          </div>
        </section>
      `;
    }

    async function decideHumanGate(approvalRequestId, action) {
      const reason = action === 'approve' ? null : window.prompt('请输入原因（可选）') || null;
      await api(`/human-gates/${approvalRequestId}/${action}`, {
        method: 'POST',
        body: JSON.stringify({ decided_by: 'ui', reason }),
      });
      showMessage('Human gate decision submitted.', 'ok');
      if (state.route === 'human-participation') await loadHumanParticipation();
      if (state.selectedTaskId) await selectTask(state.selectedTaskId, { navigateToDetail: false });
    }

    function bindHumanGateActions() {
      document.querySelectorAll('[data-human-gate-action]').forEach((button) => {
        button.addEventListener('click', async () => {
          try {
            await decideHumanGate(button.dataset.humanGateId, button.dataset.humanGateAction);
          } catch (error) {
            showMessage(`Human gate decision failed: ${error.message}`, 'bad');
          }
        });
      });
    }

    function renderDetail(detail, workflowDefinition = null) {
      const task = detail.task;
      const events = detail.events || [];
      const artifacts = detail.artifacts || [];
      const canStart = task.status === 'CREATED' && !task.workflow_id;
      const canDelete = task.status === 'CREATED' && !task.workflow_id && !task.workflow_run_id;
      const cancellableStatuses = new Set(['QUEUED', 'RUNNING', 'WAITING_FOR_APPROVAL', 'BLOCKED_BY_RESOURCE_LOCK']);
      const canCancel = cancellableStatuses.has(task.status) && Boolean(task.workflow_id || task.workflow_run_id);
      const workerBlocked = task.status === 'QUEUED' && state.workerStatus !== 'ok';
      const helper = workerBlocked
        ? '任务已排队，但未检测到可用 worker，可能会停留在 QUEUED。'
        : canStart
          ? '该任务可以启动 Temporal workflow。'
          : '只有 CREATED 且没有 workflow metadata 的任务可以启动。';
      const deleteHelper = canDelete
        ? '未启动任务可删除，删除后不可恢复。'
        : '只有 CREATED 且没有 workflow metadata 的任务可以删除。';
      const cancelHelper = canCancel
        ? '该任务正在执行或等待执行，可以请求终止 Temporal workflow。'
        : '只有已启动且未结束的任务可以终止。';
      const startDisabled = canStart ? '' : 'disabled';
      const deleteDisabled = canDelete ? '' : 'disabled';
      const cancelDisabled = canCancel ? '' : 'disabled';
      const failureReason = failureReasonFromDetail(detail);
      const failureHtml = failureReason ? `
        <div class="callout bad"><strong>失败原因：</strong>${escapeHtml(failureReason)}</div>
      ` : '';
      const resourceLockBlockingHtml = renderResourceLockBlocking(detail);
      const taskBlockersHtml = renderTaskBlockers(state.selectedTaskBlockers);
      const resourceLocksHtml = renderResourceLocks(detail.activeLocks || detail.active_locks || [], { title: 'Task active locks' });
      const eventsHtml = events.length
        ? events.map(renderEvent).join('')
        : '<p class="muted">暂无事件。</p>';
      const artifactsHtml = STAGE_ORDER.map((stage) => (
        renderStageArtifact(stage, artifactForStage(stage, artifacts), artifacts, events)
      )).join('');
      const humanGatesHtml = renderHumanGates(state.selectedTaskHumanGates);
      const deliveryReport = latestArtifactOfType(artifacts, 'DELIVERY_REPORT');
      const deliveryReportHtml = renderDeliveryReportLink(task.id, deliveryReport);
      const workItemsHtml = renderTaskWorkItems(detail);
      const liveProcessHtml = renderTaskExecutionLivePanel(detail);
      const pipelineStagesHtml = renderPipelineStages(detail);
      const workflowDefinitionText = (detail.pipeline_steps || []).length
        ? 'Human Gate Pipeline'
        : task.workflow_definition_id
          ? `${task.workflow_definition_id}@${task.workflow_definition_version}`
          : '未设置';
      document.querySelector('#task-detail').innerHTML = `
        <div class="row">
          <div>
            <h2>${escapeHtml(task.title)}</h2>
            <p class="muted">${escapeHtml(task.id)}</p>
          </div>
          <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status)}</span>
        </div>
        <p>${escapeHtml(task.description)}</p>
        ${failureHtml}
        ${resourceLockBlockingHtml}
        ${taskBlockersHtml}
        ${resourceLocksHtml}
        ${humanGatesHtml}
        ${deliveryReportHtml}
        ${workItemsHtml}
        <div class="detail-grid">
          <div class="detail-item">
            <small class="muted">Project</small>
            <div>${escapeHtml(selectedProject()?.name || task.project_id || '未设置')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Created</small>
            <div>${escapeHtml(task.created_at)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Updated</small>
            <div>${escapeHtml(task.updated_at)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Workflow Definition</small>
            <div>${escapeHtml(workflowDefinitionText)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Definition SHA256</small>
            <div>${escapeHtml(task.workflow_definition_sha256 || '未设置')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Temporal Workflow ID</small>
            <div>${escapeHtml(task.workflow_id || '未创建')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Temporal Run ID</small>
            <div>${escapeHtml(task.workflow_run_id || '未创建')}</div>
          </div>
        </div>
        <div class="row">
          <small class="muted">${escapeHtml(helper)}</small>
          <button id="start-task-button" type="button" ${startDisabled}>启动任务</button>
        </div>
        <div class="row">
          <small class="muted">${escapeHtml(deleteHelper)}</small>
          <button id="delete-task-button" type="button" class="secondary danger" ${deleteDisabled}>删除任务</button>
        </div>
        <div class="row">
          <small class="muted">${escapeHtml(cancelHelper)}</small>
          <button id="cancel-task-button" type="button" class="secondary danger" ${cancelDisabled}>终止任务</button>
        </div>
        ${liveProcessHtml}
        ${pipelineStagesHtml}
        <h3>执行图</h3>
        ${pipelineStagesHtml ? '<p class="muted">Pipeline 任务的节点执行图按各阶段 Workflow Run 记录在上方阶段卡片中。</p>' : renderExecutionGraph(detail, workflowDefinition)}
        <h3>事件时间线</h3>
        <div class="timeline">
          ${eventsHtml}
        </div>
        <h3>步骤产物</h3>
        <div class="artifact-list">
          ${artifactsHtml}
        </div>
      `;
      document.querySelector('#start-task-button').addEventListener('click', startSelectedTask);
      document.querySelector('#delete-task-button').addEventListener('click', deleteSelectedTask);
      document.querySelector('#cancel-task-button').addEventListener('click', cancelSelectedTask);
      bindHumanGateActions();
    }

    async function selectTask(taskId, { navigateToDetail = true } = {}) {
      if (state.selectedTaskId !== taskId) {
        resetTaskExecutionStream();
        state.selectedTaskWorkflowDefinition = null;
      }
      state.selectedTaskId = taskId;
      renderBoard();
      const detail = await api(`/tasks/${encodeURIComponent(taskId)}?include_delivery_report_payload=false`);
      state.selectedTaskDetail = detail;
      try {
        state.selectedTaskHumanGates = await api(`/tasks/${taskId}/human-gates`);
      } catch (error) {
        state.selectedTaskHumanGates = [];
        showMessage(`Human gates 加载失败：${error.message}`, 'warn');
      }
      try {
        state.selectedTaskBlockers = await api(`/tasks/${taskId}/blockers`);
      } catch (error) {
        state.selectedTaskBlockers = [];
        showMessage(`Task Blockers 加载失败：${error.message}`, 'warn');
      }
      let workflowDefinition = null;
      try {
        workflowDefinition = await workflowDefinitionForTask(detail.task);
      } catch (error) {
        showMessage(`Workflow 详情加载失败：${error.message}`, 'warn');
      }
      state.selectedTaskWorkflowDefinition = workflowDefinition;
      renderDetail(detail, workflowDefinition);
      if (isTaskExecutionActive(detail.task?.status)) {
        startTaskExecutionStream(taskId);
      } else {
        closeTaskExecutionEventSource();
        state.taskExecutionConnectionState = isTaskExecutionTerminal(detail.task?.status) ? 'closed' : state.taskExecutionConnectionState;
        renderSelectedTaskDetail();
      }
      if (navigateToDetail) navigateTaskDetail(taskId);
    }

    async function loadTaskDeliveryReport() {
      const taskId = state.selectedTaskId;
      if (!taskId) {
        renderEmptyDeliveryReport('缺少任务 ID。请从任务详情页进入交付报告。');
        return;
      }
      const backLink = document.querySelector('#delivery-report-back-link');
      const summaryTarget = document.querySelector('#delivery-report-summary');
      const rawTarget = document.querySelector('#delivery-report-raw');
      backLink.href = taskDetailRouteHash(taskId);
      summaryTarget.innerHTML = '<p class="muted">正在加载交付报告...</p>';
      rawTarget.textContent = '';
      const artifact = await api(`/tasks/${encodeURIComponent(taskId)}/delivery-report`);
      state.selectedDeliveryReport = artifact;
      summaryTarget.innerHTML = `
        <div class="row">
          <div>
            <h2>${escapeHtml(artifact.name || 'Delivery report')}</h2>
            <p class="muted">${escapeHtml(artifact.type)} · Artifact ${escapeHtml(artifact.id)} · ${escapeHtml(artifact.created_at || '')}</p>
          </div>
          <span class="badge primary-soft">${escapeHtml(artifact.type || 'DELIVERY_REPORT')}</span>
        </div>
        ${renderDeliveryReport(artifact.payload)}
      `;
      rawTarget.textContent = formatPayload(artifact.payload);
    }

    function updateTaskExecutionMode() {
      const mode = document.querySelector('#task-execution-mode')?.value || 'single';
      const singleFields = document.querySelector('#task-single-workflow-fields');
      const pipelineFields = document.querySelector('#task-pipeline-workflow-fields');
      if (singleFields) singleFields.hidden = mode !== 'single';
      if (pipelineFields) pipelineFields.hidden = mode !== 'pipeline';
      renderTaskWorkflowSelectors();
    }

    async function loadTaskTemplates() {
      if (!state.selectedProjectId) {
        state.taskTemplates = [];
        state.selectedTaskTemplateId = null;
        renderTaskTemplateList();
        return;
      }
      state.taskTemplates = await api(`/projects/${state.selectedProjectId}/task-templates?limit=200`);
      if (!state.taskTemplates.some((template) => template.id === state.selectedTaskTemplateId)) {
        state.selectedTaskTemplateId = null;
      }
      renderTaskTemplateList();
    }

    function taskTemplatePayloadFromForm() {
      const payload = {
        name: document.querySelector('#task-template-name').value.trim(),
        description: document.querySelector('#task-template-description').value.trim() || null,
        title_template: document.querySelector('#task-template-title-template').value.trim() || '{description_first_line}',
        enabled: document.querySelector('#task-template-enabled').checked,
      };
      const mode = document.querySelector('#task-template-execution-mode').value;
      if (mode === 'pipeline') {
        const stageSelectors = Array.from(document.querySelectorAll('[data-task-template-pipeline-stage]'));
        const steps = stageSelectors.map((select, index) => {
          const workflow = parseWorkflowKey(select.value);
          return {
            step_key: `workflow_${index + 1}`,
            step_name: `Workflow ${index + 1}`,
            workflow_id: workflow.id,
            workflow_version: workflow.version,
          };
        });
        if (steps.some((step) => !step.workflow_id)) {
          throw new Error('请选择三个模板 Pipeline Stage Workflow。');
        }
        payload.pipeline = { steps };
      } else {
        const selectedWorkflowKey = document.querySelector('#task-template-workflow-select').value;
        const workflow = parseWorkflowKey(selectedWorkflowKey);
        if (!workflow.id) throw new Error('请选择模板 Workflow。');
        payload.workflow_id = workflow.id;
        payload.workflow_version = workflow.version;
      }
      return payload;
    }

    async function saveTaskTemplate(event) {
      event.preventDefault();
      clearMessage();
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        const payload = taskTemplatePayloadFromForm();
        if (state.selectedTaskTemplateId) {
          await api(`/task-templates/${state.selectedTaskTemplateId}`, {
            method: 'PATCH',
            body: JSON.stringify(payload),
          });
          showMessage('任务模板已更新。', 'ok');
        } else {
          await api(`/projects/${state.selectedProjectId}/task-templates`, {
            method: 'POST',
            body: JSON.stringify(payload),
          });
          showMessage('任务模板已创建。', 'ok');
        }
        resetTaskTemplateForm();
        await loadTaskTemplates();
      } catch (error) {
        showMessage(`模板保存失败：${error.message}`, 'bad');
      }
    }

    async function deleteSelectedTaskTemplate() {
      if (!state.selectedTaskTemplateId) return;
      const template = selectedTaskTemplate();
      if (!window.confirm(`删除任务模板「${template?.name || state.selectedTaskTemplateId}」？`)) return;
      try {
        await api(`/task-templates/${state.selectedTaskTemplateId}`, { method: 'DELETE' });
        showMessage('任务模板已删除。', 'ok');
        resetTaskTemplateForm();
        await loadTaskTemplates();
      } catch (error) {
        showMessage(`模板删除失败：${error.message}`, 'bad');
      }
    }

    async function createTaskFromTemplate(event) {
      event.preventDefault();
      clearMessage();
      const templateId = document.querySelector('#task-template-quick-select').value;
      const description = document.querySelector('#task-template-quick-description').value.trim();
      if (!templateId) return showMessage('请选择任务模板。', 'warn');
      if (!description) return showMessage('请填写任务说明。', 'warn');
      try {
        const result = await api(`/task-templates/${templateId}/tasks`, {
          method: 'POST',
          body: JSON.stringify({ description }),
        });
        document.querySelector('#task-template-quick-description').value = '';
        closeTaskTemplateQuickDialog();
        const startStatus = result.start?.status || result.task.status;
        showMessage(`已按模板创建任务并进入流程：${result.task.title}（${startStatus}）`, startStatus === 'START_RETRY_LATER' ? 'warn' : 'ok');
        await loadBoard();
        await selectTask(result.task.id);
      } catch (error) {
        showMessage(`按模板创建失败：${error.message}`, 'bad');
      }
    }

    async function createTask(event) {
      event.preventDefault();
      clearMessage();
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const title = document.querySelector('#task-title').value.trim();
      const description = document.querySelector('#task-description').value.trim();
      const executionMode = document.querySelector('#task-execution-mode').value;
      const autoStart = Boolean(document.querySelector('#task-auto-start')?.checked);
      const payload = { title, description, autoStart };
      if (executionMode === 'pipeline') {
        const stageSelectors = Array.from(document.querySelectorAll('[data-task-pipeline-stage]'));
        const steps = stageSelectors.map((select, index) => {
          const workflow = parseWorkflowKey(select.value);
          return {
            step_key: `workflow_${index + 1}`,
            step_name: `Workflow ${index + 1}`,
            workflow_id: workflow.id,
            workflow_version: workflow.version,
          };
        });
        if (steps.some((step) => !step.workflow_id)) {
          showMessage('请选择三个 Pipeline Stage Workflow。', 'warn');
          return;
        }
        payload.pipeline = { steps };
      } else {
        const selectedTaskWorkflowKey = document.querySelector('#task-workflow-select').value;
        if (selectedTaskWorkflowKey) {
          const workflow = parseWorkflowKey(selectedTaskWorkflowKey);
          payload.workflow_id = workflow.id;
          payload.workflow_version = workflow.version;
        }
      }
      try {
        const task = await api(`/projects/${state.selectedProjectId}/tasks`, {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        event.target.reset();
        closeTaskCreateDialog();
        const started = autoStart && task.status !== 'CREATED';
        showMessage(started ? `已创建并启动任务：${task.title}（${task.status}）` : `已创建任务：${task.title}`, 'ok');
        await loadBoard();
        await selectTask(task.id);
      } catch (error) {
        showMessage(`创建失败：${error.message}`, 'bad');
      }
    }

    function workflowCopyBaseId(workflowId) {
      return `${workflowId}_copy`.replace(/[^a-zA-Z0-9_-]+/g, '_');
    }

    async function workflowIdExists(workflowId) {
      const definitions = await api(
        `/workflows?workflow_id=${encodeURIComponent(workflowId)}&limit=1`
      );
      return definitions.length > 0;
    }

    async function uniqueWorkflowCopyId(workflowId) {
      const baseId = workflowCopyBaseId(workflowId);
      let candidate = baseId;
      let index = 2;
      while (await workflowIdExists(candidate)) {
        candidate = `${baseId}_${index}`;
        index += 1;
      }
      return candidate;
    }

    async function copyWorkflow(key) {
      clearMessage();
      const selected = key
        ? parseWorkflowKey(key)
        : parseWorkflowKey(state.selectedWorkflowKey || '');
      if (!selected.id || !selected.version) {
        showMessage('请选择要复制的 Workflow。', 'warn');
        return;
      }
      try {
        const definition = await getWorkflowDetail(selected.id, selected.version);
        const documentValue = JSON.parse(JSON.stringify(definition.normalized_json || {}));
        if (!documentValue.metadata || typeof documentValue.metadata !== 'object') {
          documentValue.metadata = {};
        }
        documentValue.metadata.id = await uniqueWorkflowCopyId(definition.id);
        documentValue.metadata.name = `${definition.name} COPY`;
        documentValue.metadata.category = workflowCategory(definition);
        documentValue.metadata.pinned = false;
        const copied = await api('/workflows', {
          method: 'POST',
          body: JSON.stringify({
            yaml_text: JSON.stringify(documentValue, null, 2),
            is_active: true,
          }),
        });
        const copiedKey = workflowKey(copied.id, copied.version);
        state.workflowDetailsByKey[copiedKey] = copied;
        state.selectedWorkflowKey = copiedKey;
        showMessage(`已复制 Workflow：${copied.name}`, 'ok');
        await loadWorkflows({ mode: 'list' });
      } catch (error) {
        showMessage(`复制失败：${error.message}`, 'bad');
      }
    }

    async function deleteWorkflow(workflowId) {
      clearMessage();
      if (!workflowId) {
        showMessage('请选择要删除的 Workflow。', 'warn');
        return;
      }
      const confirmed = window.confirm(
        `确定删除 Workflow ${workflowId} 吗？将删除该 Workflow 的所有版本和草稿，该操作不可恢复。`
      );
      if (!confirmed) return;
      try {
        await api(`/workflows/${encodeURIComponent(workflowId)}`, { method: 'DELETE' });
        invalidateWorkflowDetails(workflowId);
        const selected = parseWorkflowKey(state.selectedWorkflowKey || '');
        if (selected.id === workflowId) {
          state.selectedWorkflowKey = null;
        }
        showMessage(`已删除 Workflow：${workflowId}`, 'ok');
        await loadWorkflows({ mode: 'list' });
      } catch (error) {
        showMessage(`删除失败：${error.message}`, 'bad');
      }
    }

    function selectedEditableWorkflowId() {
      const selected = selectedWorkflowSummary();
      return selected?.id || state.editableWorkflow?.id || null;
    }

    function editorMatchesSelectedWorkflow() {
      const workflowId = selectedEditableWorkflowId();
      return Boolean(workflowId && state.loadedEditableWorkflowId === workflowId);
    }

    async function saveWorkflowDraft(event) {
      event.preventDefault();
      if (!syncWorkflowPhasesFromForm()) return;
      syncWorkflowNodeConfigFromForm();
      syncWorkflowPermissionsFromForm();
      clearMessage();
      const workflowId = selectedEditableWorkflowId();
      const yamlText = document.querySelector('#workflow-draft-text').value.trim();
      if (!workflowId || !yamlText || !editorMatchesSelectedWorkflow()) {
        renderDraftValidation('#workflow-draft-result', {
          valid: false,
          errors: ['请选择 workflow，等待草稿加载完成，并输入 YAML/JSON 内容。'],
        });
        return;
      }
      try {
        const draft = await api(`/workflows/${encodeURIComponent(workflowId)}/draft`, {
          method: 'PUT',
          body: JSON.stringify({ yaml_text: yamlText }),
        });
        state.editableWorkflow = { ...(state.editableWorkflow || { id: workflowId }), draft };
        showMessage(`Draft 已保存：${workflowId}`, 'ok');
        document.querySelector('#workflow-draft-result').innerHTML = `
          <div class="callout ok">
            <strong>Draft 已保存</strong>
            <p>${escapeHtml(draft.updated_at)}</p>
          </div>
        `;
      } catch (error) {
        renderDraftValidation('#workflow-draft-result', { valid: false, errors: [error.message] });
      }
    }

    async function validateWorkflowDraft() {
      if (!syncWorkflowPhasesFromForm()) return null;
      syncWorkflowNodeConfigFromForm();
      syncWorkflowPermissionsFromForm();
      clearMessage();
      const workflowId = selectedEditableWorkflowId();
      const yamlText = document.querySelector('#workflow-draft-text').value.trim();
      if (!workflowId || !yamlText || !editorMatchesSelectedWorkflow()) {
        renderDraftValidation('#workflow-draft-result', {
          valid: false,
          errors: ['请选择 workflow，等待草稿加载完成，并输入 YAML/JSON 内容。'],
        });
        return null;
      }
      try {
        const result = await api(`/workflows/${encodeURIComponent(workflowId)}/validate`, {
          method: 'POST',
          body: JSON.stringify({ yaml_text: yamlText }),
        });
        renderDraftValidation('#workflow-draft-result', result);
        renderWorkflowPhasesEditor();
        renderWorkflowDagEditor();
        return result;
      } catch (error) {
        renderDraftValidation('#workflow-draft-result', { valid: false, errors: [error.message] });
        renderWorkflowPhasesEditor();
        renderWorkflowDagEditor();
        return null;
      }
    }

    async function publishWorkflowDraft() {
      clearMessage();
      const workflowId = selectedEditableWorkflowId();
      if (!workflowId) return;
      const validation = await validateWorkflowDraft();
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      if (!validation?.valid) return;
      try {
        const draftYamlText = document.querySelector('#workflow-draft-text').value.trim();
        await api(`/workflows/${encodeURIComponent(workflowId)}/draft`, {
          method: 'PUT',
          body: JSON.stringify({ yaml_text: draftYamlText }),
        });
        const published = await api(`/workflows/${encodeURIComponent(workflowId)}/publish`, {
          method: 'POST',
        });
        invalidateWorkflowDetails(published.id);
        state.workflowDetailsByKey[workflowKey(published.id, published.version)] = published;
        state.selectedWorkflowKey = workflowKey(published.id, published.version);
        showMessage(`已发布 Workflow：${published.id}@${published.version}`, 'ok');
        await loadWorkflows({ mode: 'edit' });
      } catch (error) {
        renderDraftValidation('#workflow-draft-result', { valid: false, errors: [error.message] });
      }
    }

    function preferredLogName(logs) {
      const names = logs.map((log) => log.name);
      if (names.includes(state.selectedLogName)) return state.selectedLogName;
      if (names.includes('temporal-worker.log')) return 'temporal-worker.log';
      if (names.includes('api.log')) return 'api.log';
      return names[0] || null;
    }

    function renderLogs() {
      document.querySelector('#logs-count').textContent = `${state.logs.length} files`;
      const list = document.querySelector('#logs-list');
      if (!state.logs.length) {
        list.innerHTML = '<p class="muted">暂无可查看日志。请确认 diagnostics 已启用且日志目录存在。</p>';
      } else {
        list.innerHTML = state.logs.map((log) => `
          <button class="log-file-button ${log.name === state.selectedLogName ? 'active' : ''}"
            type="button" data-log-name="${escapeHtml(log.name)}">
            <strong>${escapeHtml(log.name)}</strong>
            <small class="muted">${formatBytes(log.size_bytes)} · ${formatDateTime(log.modified_at)}</small>
          </button>
        `).join('');
      }

      const selected = state.selectedLog;
      document.querySelector('#logs-selected-title').textContent = selected?.name || '未选择日志';
      document.querySelector('#logs-selected-meta').textContent = selected
        ? `${formatBytes(selected.size_bytes)} · modified ${formatDateTime(selected.modified_at)} · tail ${selected.tail_chars} chars`
        : '选择左侧日志文件查看尾部内容。';
      const truncated = document.querySelector('#logs-truncated');
      truncated.textContent = selected ? (selected.truncated ? '已截断' : '完整') : '-';
      truncated.className = selected?.truncated ? 'badge warn' : 'badge primary-soft';
      document.querySelector('#logs-content').textContent = selected?.content || '暂无日志内容。';
    }

    async function loadLogs() {
      state.logTailChars = Math.min(
        200000,
        Math.max(1, Number(document.querySelector('#logs-tail-chars').value || state.logTailChars || 4000)),
      );
      const logs = await api('/diagnostics/logs');
      state.logs = logs;
      state.selectedLogName = preferredLogName(logs);
      state.selectedLog = null;
      if (state.selectedLogName) {
        state.selectedLog = await api(
          `/diagnostics/logs/${encodeURIComponent(state.selectedLogName)}?tail_chars=${state.logTailChars}`,
        );
      }
      renderLogs();
    }

    async function selectLog(logName) {
      state.selectedLogName = logName;
      await loadLogs();
    }

    async function createProject(event) {
      event.preventDefault();
      clearMessage();
      const name = document.querySelector('#project-name').value.trim();
      const repoPath = document.querySelector('#project-repo-path').value.trim();
      const description = document.querySelector('#project-description').value.trim() || null;
      const defaultBranch = (
        document.querySelector('#project-default-branch').value.trim() || 'main'
      );
      try {
        const project = await api('/projects', {
          method: 'POST',
          body: JSON.stringify({
            name,
            repo_path: repoPath,
            description,
            default_branch: defaultBranch,
          }),
        });
        event.target.reset();
        document.querySelector('#project-default-branch').value = 'main';
        state.selectedProjectId = project.id;
        state.selectedTaskWorkItemId = 'ALL';
        showMessage(`已创建项目：${project.name}`, 'ok');
        await loadProjects();
        await loadBoard();
      } catch (error) {
        showMessage(`项目创建失败：${error.message}`, 'bad');
      }
    }

    function toggleTaskSelection(taskId, selected) {
      if (!taskId) return;
      if (selected) {
        state.selectedTaskIds.add(taskId);
      } else {
        state.selectedTaskIds.delete(taskId);
      }
      renderTaskBatchBar();
    }

    function selectVisibleCreatedTasks() {
      visibleCreatedTaskIds().forEach((taskId) => state.selectedTaskIds.add(taskId));
      renderBoard();
    }

    function selectCurrentWorkItemDagTasks() {
      if (!state.selectedTaskWorkItemId || state.selectedTaskWorkItemId === 'ALL') {
        showMessage('请先在 TASK WorkItem 过滤器中选择一个具体 WorkItem。', 'warn');
        return;
      }
      const taskIds = currentWorkItemDagCreatedTaskIds();
      if (!taskIds.length) {
        showMessage('当前 WorkItem 没有可选择的 CREATED DAG 任务。', 'warn');
        return;
      }
      taskIds.forEach((taskId) => state.selectedTaskIds.add(taskId));
      renderBoard();
    }

    function clearSelectedTasks() {
      state.selectedTaskIds.clear();
      renderBoard();
    }

    function batchStartedTaskIds(result) {
      return result.startedTaskIds
        || result.started_task_ids
        || (result.started || []).map((item) => item.taskId || item.task_id).filter(Boolean);
    }

    function batchHasDependencyFailures(failed) {
      return failed.some((item) => String(item.message || '').includes('Task dependencies are not satisfied'));
    }

    function batchFailurePreview(failed) {
      const preview = failed.slice(0, 3).map((item) => `${item.taskId || item.task_id}: ${item.message}`).join('；');
      const suffix = failed.length > 3 ? `；另有 ${failed.length - 3} 个失败` : '';
      const guidance = batchHasDependencyFailures(failed) ? '。依赖未满足的 DAG 任务请到对应 WorkItem 使用“启动 Ready 任务”按依赖启动。' : '';
      return `${preview}${suffix}${guidance}`;
    }

    function batchDeletedTaskIds(result) {
      return result.deletedTaskIds || result.deleted_task_ids || [];
    }

    function batchDeleteFailurePreview(failed) {
      const preview = failed.slice(0, 3).map((item) => `${item.taskId || item.task_id}: ${item.message}`).join('；');
      const suffix = failed.length > 3 ? `；另有 ${failed.length - 3} 个失败` : '';
      return `${preview}${suffix}`;
    }

    function executionRunStartResult(result) {
      return result.startResult || result.start_result || {};
    }

    function executionRunSelectedTaskIds(result) {
      const execution = result.execution || {};
      return execution.selectedTaskIds || execution.selected_task_ids || [];
    }

    function summarizeDagExecutionRunStart(result, selectedCount) {
      const startResult = executionRunStartResult(result);
      const startedIds = startResult.startedTaskIds || startResult.started_task_ids || [];
      const blocked = startResult.blocked || [];
      const skipped = startResult.skipped || [];
      const execution = result.execution || {};
      const executionId = execution.executionRunId || execution.execution_run_id || '';
      const executionText = executionId ? ` execution ${shortId(executionId)}` : '';
      const blockedText = blocked.length ? `，${blocked.length} 个等待依赖/调度条件` : '';
      const skippedText = skipped.length ? `，${skipped.length} 个已跳过` : '';
      return `已创建 DAG 执行${executionText}：纳入 ${selectedCount} 个所选任务，已启动 ${startedIds.length} 个 ready 任务${blockedText}${skippedText}。`;
    }

    async function startSelectedTasks() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const taskIds = Array.from(state.selectedTaskIds);
      if (!taskIds.length) {
        showMessage('请先选择要启动的 CREATED 任务。', 'warn');
        return;
      }
      clearMessage();
      state.batchStarting = true;
      renderTaskBatchBar();
      try {
        const preflight = await api(`/projects/${state.selectedProjectId}/tasks/start`, {
          method: 'POST',
          body: JSON.stringify({ taskIds, dryRun: true }),
        });
        const readyTaskIds = batchStartedTaskIds(preflight);
        const preflightFailed = preflight.failed || [];
        if (!readyTaskIds.length) {
          showMessage(`所选 ${taskIds.length} 个任务当前都不能启动。${batchFailurePreview(preflightFailed)}`, 'bad');
          return;
        }
        const blockedText = preflightFailed.length ? `；将跳过 ${preflightFailed.length} 个暂不可启动任务` : '';
        if (!window.confirm(`将启动 ${readyTaskIds.length} 个可启动任务${blockedText}。继续？`)) return;
        const result = await api(`/projects/${state.selectedProjectId}/tasks/start`, {
          method: 'POST',
          body: JSON.stringify({ taskIds: readyTaskIds }),
        });
        const startedIds = batchStartedTaskIds(result);
        const failed = [...preflightFailed, ...(result.failed || [])];
        startedIds.forEach((taskId) => state.selectedTaskIds.delete(taskId));
        if (failed.length) {
          showMessage(`批量启动完成：已启动 ${startedIds.length} 个，跳过/失败 ${failed.length} 个。${batchFailurePreview(failed)}`, startedIds.length ? 'warn' : 'bad');
        } else {
          showMessage(`已批量启动 ${startedIds.length} 个任务。`, 'ok');
        }
        await loadBoard();
        if (state.selectedTaskId && taskIds.includes(state.selectedTaskId)) {
          await selectTask(state.selectedTaskId, { navigateToDetail: false });
        }
      } catch (error) {
        showMessage(`批量启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        state.batchStarting = false;
        renderTaskBatchBar();
      }
    }

    async function startSelectedTasksAsDagExecutionRun() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const context = selectedDagExecutionContext();
      if (!context.ok) {
        showMessage(context.message, 'warn');
        return;
      }
      const workItemLabel = context.workItem?.title
        ? `${context.workItem.title} (${shortId(context.workItemId)})`
        : shortId(context.workItemId);
      if (!window.confirm(`将把 ${context.taskIds.length} 个所选 CREATED 任务作为 WorkItem「${workItemLabel}」Plan ${shortId(context.planId)} 的 DAG 执行启动。调度器会立即启动 ready 任务，并在依赖满足后继续启动所选下游任务。继续？`)) return;
      clearMessage();
      state.batchStarting = true;
      renderTaskBatchBar();
      try {
        const result = await api(`/projects/${state.selectedProjectId}/work-items/${encodeURIComponent(context.workItemId)}/plans/${encodeURIComponent(context.planId)}/execution-runs`, {
          method: 'POST',
          body: JSON.stringify({ taskIds: context.taskIds, startMode: 'enqueue' }),
        });
        const selectedIds = executionRunSelectedTaskIds(result);
        selectedIds.forEach((taskId) => state.selectedTaskIds.delete(taskId));
        showMessage(
          summarizeDagExecutionRunStart(result, selectedIds.length || context.taskIds.length),
          (executionRunStartResult(result).startedTaskIds || executionRunStartResult(result).started_task_ids || []).length ? 'ok' : 'warn',
        );
        await loadBoard();
        if (state.selectedTaskId && context.taskIds.includes(state.selectedTaskId)) {
          await selectTask(state.selectedTaskId, { navigateToDetail: false });
        }
      } catch (error) {
        showMessage(`DAG 执行启动失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        state.batchStarting = false;
        renderTaskBatchBar();
      }
    }

    async function startSelectedTask() {
      if (!state.selectedTaskId) return;
      clearMessage();
      const button = document.querySelector('#start-task-button');
      button.disabled = true;
      try {
        const result = await api(`/tasks/${state.selectedTaskId}/start`, { method: 'POST' });
        showMessage(`任务已启动：${result.workflow_id}`, 'ok');
        await loadBoard();
        await selectTask(state.selectedTaskId, { navigateToDetail: false });
      } catch (error) {
        showMessage(`启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        button.disabled = false;
      }
    }

    async function cancelSelectedTask() {
      if (!state.selectedTaskId) return;
      const task = state.selectedTaskDetail?.task;
      const taskLabel = task?.title || state.selectedTaskId;
      if (!window.confirm(`终止运行中的任务「${taskLabel}」？`)) return;
      clearMessage();
      const button = document.querySelector('#cancel-task-button');
      button.disabled = true;
      try {
        const result = await api(`/tasks/${encodeURIComponent(state.selectedTaskId)}/cancel`, {
          method: 'POST',
          body: JSON.stringify({ reason: 'cancelled from UI' }),
        });
        showMessage(`任务已终止：${result.status}`, 'ok');
        await loadBoard();
        await selectTask(state.selectedTaskId, { navigateToDetail: false });
      } catch (error) {
        showMessage(`终止失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        button.disabled = false;
      }
    }

    function clearSelectedTaskDetailIfNeeded(taskId) {
      if (state.selectedTaskId !== taskId) return;
      state.selectedTaskId = null;
      state.selectedTaskDetail = null;
      state.selectedTaskWorkflowDefinition = null;
      state.selectedTaskHumanGates = [];
      resetTaskExecutionStream();
      renderEmptyTaskDetail();
      if (state.route === 'task-detail') location.hash = '#/tasks';
    }

    async function refreshSelectedTaskDetailAfterBatch(taskIds, deletedIds) {
      if (!state.selectedTaskId || !taskIds.includes(state.selectedTaskId)) return;
      if (deletedIds.includes(state.selectedTaskId)) {
        clearSelectedTaskDetailIfNeeded(state.selectedTaskId);
        return;
      }
      try {
        await selectTask(state.selectedTaskId, { navigateToDetail: false });
      } catch (refreshError) {
        clearSelectedTaskDetailIfNeeded(state.selectedTaskId);
      }
    }

    async function deleteTaskById(taskId, { taskLabel = taskId, detailButton = null } = {}) {
      if (!taskId) return;
      if (!window.confirm(`删除任务「${taskLabel}」？该操作不可恢复。`)) return;
      clearMessage();
      if (detailButton) detailButton.disabled = true;
      try {
        await api(`/tasks/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
        state.selectedTaskIds.delete(taskId);
        clearSelectedTaskDetailIfNeeded(taskId);
        showMessage('任务已删除。', 'ok');
        await loadBoard();
      } catch (error) {
        showMessage(`任务删除失败：${error.message}`, error.status === 409 ? 'warn' : 'bad');
        await loadBoard();
        if (state.selectedTaskId === taskId) {
          try {
            await selectTask(taskId, { navigateToDetail: false });
          } catch (refreshError) {
            clearSelectedTaskDetailIfNeeded(taskId);
          }
        }
      } finally {
        if (detailButton) detailButton.disabled = false;
      }
    }

    async function deleteSelectedTask() {
      if (!state.selectedTaskId) return;
      const task = state.selectedTaskDetail?.task;
      const taskLabel = task?.title || state.selectedTaskId;
      await deleteTaskById(state.selectedTaskId, {
        taskLabel,
        detailButton: document.querySelector('#delete-task-button'),
      });
    }

    async function deleteSelectedTasks() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const taskIds = Array.from(state.selectedTaskIds);
      if (!taskIds.length) {
        showMessage('请先选择要删除的 CREATED 任务。', 'warn');
        return;
      }
      if (!window.confirm(`将删除 ${taskIds.length} 个所选任务；不能删除的任务将保留。继续？`)) return;
      clearMessage();
      state.batchDeleting = true;
      renderTaskBatchBar();
      try {
        const result = await api(`/projects/${state.selectedProjectId}/tasks/delete`, {
          method: 'POST',
          body: JSON.stringify({ taskIds }),
        });
        const deletedIds = batchDeletedTaskIds(result);
        const failed = result.failed || [];
        deletedIds.forEach((taskId) => state.selectedTaskIds.delete(taskId));
        if (failed.length) {
          const preview = batchDeleteFailurePreview(failed);
          showMessage(`批量删除完成：已删除 ${deletedIds.length} 个，失败 ${failed.length} 个。${preview}`, deletedIds.length ? 'warn' : 'bad');
        } else {
          showMessage(`已批量删除 ${deletedIds.length} 个任务。`, 'ok');
        }
        await loadBoard();
        await refreshSelectedTaskDetailAfterBatch(taskIds, deletedIds);
      } catch (error) {
        showMessage(`批量删除失败：${error.message}`, error.status === 409 ? 'warn' : 'bad');
      } finally {
        state.batchDeleting = false;
        renderTaskBatchBar();
      }
    }

    async function refreshCurrentPage({ keepMessage = false } = {}) {
      if (!keepMessage) clearMessage();
      try {
        if (state.route === 'overview') {
          await loadReadiness();
          await loadProjects();
          await loadBoard();
        } else if (state.route === 'projects') {
          await loadProjects();
          await loadProjectResourceLocks();
        } else if (state.route === 'project-agent') {
          await loadProjects();
          await loadProjectAgent();
        } else if (state.route === 'workflows') {
          await loadWorkflows({ mode: 'list' });
        } else if (state.route === 'workflow-view') {
          await loadWorkflows({ mode: 'view' });
        } else if (state.route === 'workflow-edit') {
          await loadWorkflows({ mode: 'edit' });
        } else if (state.route === 'builtins') {
          await loadBuiltins();
        } else if (state.route === 'builtin-detail') {
          await loadSelectedBuiltinDetail();
        } else if (state.route === 'backends') {
          await loadBackends();
        } else if (state.route === 'backend-profiles') {
          await loadRuntimeLimits();
          await loadBackendProfiles();
        } else if (state.route === 'human-gate-policy') {
          await loadHumanGatePolicy();
        } else if (state.route === 'tasks') {
          await loadProjects();
          await loadWorkflows({ mode: 'list' });
          await loadTaskTemplates();
          await loadBoard();
        } else if (state.route === 'work-items') {
          await loadProjects();
          await loadWorkItems();
        } else if (state.route === 'task-templates') {
          await loadProjects();
          await loadWorkflows({ mode: 'list' });
          await loadTaskTemplates();
        } else if (state.route === 'human-participation') {
          await loadProjects();
          await loadHumanParticipation();
        } else if (state.route === 'task-detail') {
          await loadReadiness();
          if (state.selectedTaskId) {
            await selectTask(state.selectedTaskId, { navigateToDetail: false });
          } else {
            renderEmptyTaskDetail();
          }
        } else if (state.route === 'task-delivery-report') {
          if (state.selectedTaskId) {
            await loadTaskDeliveryReport();
          } else {
            renderEmptyDeliveryReport('缺少任务 ID。请从任务详情页进入交付报告。');
          }
        } else if (state.route === 'logs') {
          await loadLogs();
        }
      } catch (error) {
        showMessage(`刷新失败：${error.message}`, 'bad');
      }
    }

    async function refreshAll(options = {}) {
      await refreshCurrentPage(options);
    }

    function setAutoRefresh(enabled) {
      if (state.autoRefreshTimer) {
        clearInterval(state.autoRefreshTimer);
        state.autoRefreshTimer = null;
      }
      if (enabled) {
        state.autoRefreshTimer = setInterval(() => refreshCurrentPage({ keepMessage: true }), 5000);
      }
    }

    async function changeSelectedProject(projectId) {
      resetWorkItemPlanGenerationStream();
      resetTaskExecutionStream();
      state.selectedProjectId = projectId || null;
      state.selectedTaskId = null;
      state.selectedTaskBlockers = [];
      state.selectedTaskWorkItemId = 'ALL';
      state.selectedWorkItemId = null;
      state.workItemSearch = '';
      state.workItemStatusFilter = 'ALL';
      state.workItemPlanFilter = 'ALL';
      state.selectedWorkItemOverview = null;
      resetSelectedWorkItemPlanningState();
      state.projectAgent = null;
      state.projectAgentRuns = [];
      state.projectAgentState = [];
      state.projectAgentBacklog = [];
      renderProjects();
      renderProjectConfig();
      renderTaskProjectScope();
      renderWorkItemProjectScope();
      renderHumanParticipationProjectScope();
      renderTaskTemplateProjectScope();
      renderProjectAgentPanel();
      if (state.route === 'project-agent') await loadProjectAgent();
      if (state.route === 'human-participation') await loadHumanParticipation();
      if (state.route === 'work-items') await loadWorkItems();
      if (state.route === 'task-templates' || state.route === 'tasks') await loadTaskTemplates();
      await loadBoard();
      renderEmptyTaskDetail();
      renderEmptyWorkItemDetail();
    }

    async function initUi() {
      window.addEventListener('hashchange', () => renderRoute());
      window.addEventListener('beforeunload', () => {
        closePlanningEventSource();
        closeTaskExecutionEventSource();
      });

      requiredElement('.sidebar-nav').addEventListener('click', (event) => {
        const link = event.target.closest('[data-route]');
        if (!link) return;
        event.preventDefault();
        navigate(link.dataset.route);
      });
      bindRequired('#sidebar-toggle', 'click', toggleSidebar);
      applySidebarState();

      bindRequired('#project-form', 'submit', createProject);
      bindRequired('#project-agent-create-button', 'click', createOrGetProjectAgent);
      bindRequired('#project-agent-start-button', 'click', startProjectAgent);
      bindRequired('#project-agent-wake-button', 'click', wakeProjectAgent);
      bindRequired('#project-agent-wakeup-form', 'submit', updateProjectAgentWakeupSeconds);
      bindRequired('#project-agent-enable-button', 'click', () => setProjectAgentEnabled(true));
      bindRequired('#project-agent-disable-button', 'click', () => setProjectAgentEnabled(false));
      document.querySelectorAll('#project-select, #task-project-select, #work-item-project-select, #task-template-project-select').forEach((select) => {
        select.addEventListener('change', async (event) => {
          await changeSelectedProject(event.target.value);
        });
      });
      bindRequired('#open-task-create-dialog', 'click', openTaskCreateDialog);
      bindRequired('#close-task-create-dialog', 'click', closeTaskCreateDialog);
      bindRequired('#cancel-task-create-dialog', 'click', closeTaskCreateDialog);
      bindRequired('#task-create-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeTaskCreateDialog();
      });
      bindRequired('#task-form', 'submit', createTask);
      bindRequired('#open-task-template-quick-dialog', 'click', openTaskTemplateQuickDialog);
      bindRequired('#close-task-template-quick-dialog', 'click', closeTaskTemplateQuickDialog);
      bindRequired('#cancel-task-template-quick-dialog', 'click', closeTaskTemplateQuickDialog);
      bindRequired('#task-template-quick-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeTaskTemplateQuickDialog();
      });
      bindRequired('#task-template-quick-form', 'submit', createTaskFromTemplate);
      bindRequired('#select-visible-created-tasks', 'click', selectVisibleCreatedTasks);
      bindRequired('#select-current-work-item-dag-tasks', 'click', selectCurrentWorkItemDagTasks);
      bindRequired('#batch-start-selected-tasks', 'click', startSelectedTasks);
      bindRequired('#batch-start-selected-tasks-as-dag', 'click', startSelectedTasksAsDagExecutionRun);
      bindRequired('#batch-delete-selected-tasks', 'click', deleteSelectedTasks);
      bindRequired('#clear-selected-tasks', 'click', clearSelectedTasks);
      bindRequired('#task-template-form', 'submit', saveTaskTemplate);
      bindRequired('#reset-task-template-form', 'click', resetTaskTemplateForm);
      bindRequired('#delete-task-template-button', 'click', deleteSelectedTaskTemplate);
      bindRequired('#refresh-task-templates-button', 'click', () => loadTaskTemplates());
      bindRequired('#open-work-item-create-dialog', 'click', openWorkItemCreateDialog);
      bindRequired('#close-work-item-create-dialog', 'click', closeWorkItemCreateDialog);
      bindRequired('#cancel-work-item-create-dialog', 'click', closeWorkItemCreateDialog);
      bindRequired('#work-item-create-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeWorkItemCreateDialog();
      });
      bindRequired('#work-item-create-form', 'submit', createWorkItem);
      bindRequired('#work-item-search', 'input', (event) => {
        state.workItemSearch = event.target.value;
        renderWorkItemList();
      });
      bindRequired('#work-item-status-filter', 'change', (event) => {
        state.workItemStatusFilter = event.target.value || 'ALL';
        renderWorkItemList();
      });
      bindRequired('#work-item-plan-filter', 'change', (event) => {
        state.workItemPlanFilter = event.target.value || 'ALL';
        renderWorkItemList();
      });
      bindRequired('#clear-work-item-filters', 'click', () => {
        state.workItemSearch = '';
        state.workItemStatusFilter = 'ALL';
        state.workItemPlanFilter = 'ALL';
        renderWorkItemList();
      });
      bindRequired('#work-item-subnav', 'click', (event) => {
        const link = event.target.closest('[data-work-item-subview]');
        if (!link) return;
        event.preventDefault();
        navigateWorkItemSubview(link.dataset.workItemSubview);
      });
      bindRequired('#work-item-actions', 'click', handleWorkItemActionsClick);
      bindRequired('#work-item-actions', 'change', handleWorkItemActionsChange);
      bindRequired('#work-item-plan-detail', 'click', handleWorkItemPlanDetailClick);
      bindRequired('#work-item-plan-approvals', 'click', handleWorkItemApprovalsClick);
      bindRequired('#work-item-materialized-tasks', 'click', handleWorkItemMaterializedTasksClick);
      bindRequired('#work-item-integration', 'click', handleWorkItemIntegrationClick);
      bindRequired('#work-item-overview', 'click', handleWorkItemIntegrationClick);
      bindRequired('#refresh-work-items-button', 'click', () => loadWorkItems());
      bindRequired('#task-template-execution-mode', 'change', renderTaskTemplateExecutionMode);
      bindRequired('#close-workflow-group-dialog', 'click', closeWorkflowGroupDialog);
      bindRequired('#cancel-workflow-group-dialog', 'click', closeWorkflowGroupDialog);
      bindRequired('#workflow-group-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeWorkflowGroupDialog();
      });
      bindRequired('#workflow-group-form', 'submit', saveWorkflowGroup);
      bindRequired('#task-execution-mode', 'change', updateTaskExecutionMode);
      bindRequired('#workflow-search', 'input', (event) => {
        state.workflowSearch = event.target.value;
        state.workflowPage = 1;
        renderWorkflowList();
      });
      bindRequired('#workflow-category-filter', 'change', (event) => {
        state.workflowCategoryFilter = event.target.value;
        state.workflowPage = 1;
        renderWorkflowList();
      });
      bindRequired('#workflow-pinned-filter', 'change', (event) => {
        state.workflowPinnedFilter = event.target.value || 'all';
        state.workflowPage = 1;
        renderWorkflowList();
      });
      bindRequired('#workflow-select', 'change', async (event) => {
        state.selectedWorkflowKey = event.target.value || null;
        state.selectedWorkflowNodeId = null;
        document.querySelector('#task-workflow-select').value = state.selectedWorkflowKey || '';
        try {
          if (state.route === 'workflow-view') {
            await loadSelectedWorkflowView();
          } else {
            await loadSelectedWorkflowEdit();
          }
        } catch (error) {
          showMessage(`Workflow 加载失败：${error.message}`, 'bad');
        }
      });
      bindRequired('#task-workflow-select', 'change', (event) => {
        state.selectedWorkflowKey = event.target.value || null;
        document.querySelector('#workflow-select').value = state.selectedWorkflowKey || '';
      });
      document.querySelectorAll('[data-task-pipeline-stage]').forEach((select) => {
        select.addEventListener('change', () => {});
      });
      bindRequired('#workflow-view-edit-button', 'click', () => navigateWorkflowEdit());
      bindRequired('#workflow-edit-view-button', 'click', () => navigateWorkflowView());
      bindRequired('#workflow-draft-form', 'submit', saveWorkflowDraft);
      bindRequired('#workflow-draft-text', 'change', () => {
        renderWorkflowTitleEditor(state.workflowEditDefinition);
        renderWorkflowNodeConfigEditor();
        renderWorkflowPhasesEditor();
        renderWorkflowPermissionsEditor();
        renderWorkflowDagEditor();
      });
      bindRequired('#workflow-add-phase-button', 'click', addWorkflowPhase);
      bindRequired('#workflow-node-library-filter', 'input', (event) => {
        state.dagLibraryFilter = event.target.value;
        renderWorkflowNodeLibrary();
      });
      bindRequired('#workflow-dag-canvas', 'dragover', handleDagCanvasDragOver);
      bindRequired('#workflow-dag-canvas', 'drop', handleDagCanvasDrop);
      bindRequired('#workflow-dag-canvas', 'pointermove', handleDagCanvasPointerMove);
      bindRequired('#workflow-dag-canvas', 'pointerup', handleDagCanvasPointerUp);
      bindRequired('#workflow-dag-canvas', 'pointerleave', handleDagCanvasPointerUp);
      bindRequired('#workflow-node-select', 'change', (event) => {
        selectWorkflowNode(event.target.value);
      });
      bindRequired('#workflow-node-builtin-select', 'change', (event) => {
        replaceSelectedWorkflowNodeBuiltin(event.target.value);
      });
      bindRequired('#validate-draft-button', 'click', validateWorkflowDraft);
      bindRequired('#publish-draft-button', 'click', publishWorkflowDraft);
      bindRequired('#validate-backend-profiles-button', 'click', validateBackendProfiles);
      bindRequired('#save-backend-profiles-button', 'click', saveBackendProfiles);
      bindRequired('#reload-backend-profiles-button', 'click', loadBackendProfiles);
      bindRequired('#save-runtime-limits-button', 'click', saveRuntimeLimits);
      bindRequired('#reload-runtime-limits-button', 'click', loadRuntimeLimits);
      bindRequired('#save-human-gate-policy-button', 'click', saveHumanGatePolicy);
      bindRequired('#reload-human-gate-policy-button', 'click', loadHumanGatePolicy);
      bindRequired('#human-participation-refresh-button', 'click', () => loadHumanParticipation());
      bindRequired('#human-participation-filter', 'change', (event) => {
        state.humanParticipationFilter = event.target.value || 'ALL';
        renderHumanParticipation();
      });
      bindRequired('#human-participation-status-filter', 'change', (event) => {
        state.humanParticipationStatusFilter = event.target.value || 'ALL';
        renderHumanParticipation();
      });
      bindRequired('#human-participation-search', 'input', (event) => {
        state.humanParticipationSearch = event.target.value;
        renderHumanParticipation();
      });
      bindRequired('#logs-refresh-button', 'click', () => loadLogs());
      bindRequired('#logs-tail-chars', 'change', () => loadLogs());
      requiredElement('#logs-list').addEventListener('click', async (event) => {
        const button = event.target.closest('[data-log-name]');
        if (!button) return;
        await selectLog(button.dataset.logName);
      });
      bindRequired('#refresh-button', 'click', () => refreshCurrentPage());
      bindRequired('#auto-refresh', 'change', (event) => {
        setAutoRefresh(event.target.checked);
      });

      if (!location.hash) {
        location.hash = '#/overview';
      } else {
        await renderRoute();
      }
    }

    initUi().catch((error) => {
      console.error(error);
      showMessage(error.message || 'UI 初始化失败', 'bad');
    });
  </script>
</body>
</html>
"""


@router.get("/builtins", response_model=list[BuiltinNodeResponse])
def list_builtins() -> list[BuiltinNodeResponse]:
    registry = build_default_registry()
    return [to_builtin_node_response(registry.get(key)) for key in registry.keys()]


@router.get("/builtin-nodes", response_model=list[BuiltinNodeResponse])
def list_builtin_nodes() -> list[BuiltinNodeResponse]:
    return list_builtins()


@router.get("/backends", response_model=list[AgentBackendResponse])
def list_agent_backends() -> list[AgentBackendResponse]:
    catalog = list_agent_backend_catalog(
        config_schemas={
            "anthropic_sdk": AnthropicSdkBackendConfig.model_json_schema(),
            "local_cli": LocalCliBackendConfig.model_json_schema(),
        }
    )
    return [to_agent_backend_response(entry) for entry in catalog]


@router.get("/runtime-limits", response_model=RuntimeLimitsResponse)
def get_runtime_limits(settings: SettingsDep) -> RuntimeLimitsResponse:
    return runtime_limits_response(settings)


@router.put("/runtime-limits", response_model=RuntimeLimitsResponse)
def update_runtime_limits(
    request: UpdateRuntimeLimitsRequest,
    settings: SettingsDep,
) -> RuntimeLimitsResponse:
    try:
        _path, _exists, yaml_text = read_runtime_limits_text(settings)
        current, _errors = validate_runtime_limits_yaml(yaml_text)
        merged = (current or default_runtime_limits()).model_dump(mode="json")
        for field_name in request.model_fields_set:
            value = getattr(request, field_name)
            merged[field_name] = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
        if "code_task_isolation" in request.model_fields_set and "task_execution" not in request.model_fields_set:
            legacy_concurrency = (merged.get("code_task_isolation") or {}).get("concurrency") or {}
            task_execution = merged.setdefault("task_execution", {})
            task_concurrency = task_execution.setdefault("concurrency", {})
            if "max_code_tasks_per_project" in legacy_concurrency:
                task_concurrency["max_code_tasks_per_project"] = legacy_concurrency["max_code_tasks_per_project"]
            if "max_doc_test_tasks_per_project" in legacy_concurrency:
                task_concurrency["max_doc_test_tasks_per_project"] = legacy_concurrency["max_doc_test_tasks_per_project"]
        write_runtime_limits(merged, settings)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return runtime_limits_response(settings)


@router.get("/human-gate-policy", response_model=HumanGatePolicyConfigResponse)
def get_human_gate_policy(settings: SettingsDep) -> HumanGatePolicyConfigResponse:
    return human_gate_policy_config_response(settings)


@router.put("/human-gate-policy", response_model=HumanGatePolicyConfigResponse)
def update_human_gate_policy(
    request: UpdateHumanGatePolicyConfigRequest,
    settings: SettingsDep,
) -> HumanGatePolicyConfigResponse:
    try:
        write_human_gate_policy_config(request.model_dump(mode="json"), settings)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return human_gate_policy_config_response(settings)


@router.get("/backend-profiles", response_model=BackendProfilesResponse)
def get_backend_profiles(settings: SettingsDep) -> BackendProfilesResponse:
    return backend_profiles_response(settings)


@router.post("/backend-profiles/validate", response_model=ValidateBackendProfilesResponse)
def validate_backend_profiles(
    request: UpdateBackendProfilesRequest,
) -> ValidateBackendProfilesResponse:
    config, errors = validate_backend_profiles_yaml(request.yaml_text)
    return ValidateBackendProfilesResponse(
        valid=not errors,
        profiles=summarize_backend_profiles(config) if config else {},
        errors=errors,
    )


@router.put("/backend-profiles", response_model=BackendProfilesResponse)
def update_backend_profiles(
    request: UpdateBackendProfilesRequest,
    settings: SettingsDep,
) -> BackendProfilesResponse:
    try:
        write_backend_profiles_text(request.yaml_text, settings)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return backend_profiles_response(settings)


@router.get("/workflows", response_model=list[WorkflowDefinitionSummary])
def list_workflows(
    repository: RepositoryDep,
    workflow_id: str | None = None,
    active_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[WorkflowDefinitionSummary]:
    repository.ensure_builtin_workflow_definitions()
    return [
        to_workflow_definition_summary(definition)
        for definition in repository.list_workflow_definitions(
            workflow_id=workflow_id,
            active_only=active_only,
            limit=limit,
        )
    ]


@router.post(
    "/workflows",
    response_model=WorkflowDefinitionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_workflow(
    request: CreateWorkflowRequest,
    repository: RepositoryDep,
) -> WorkflowDefinitionResponse:
    try:
        definition = repository.create_workflow_definition(
            request.yaml_text,
            is_active=request.is_active,
        )
    except WorkflowDefinitionConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (ValueError, WorkflowValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return to_workflow_definition_response(definition)


@router.delete("/workflows/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workflow(
    workflow_id: str,
    repository: RepositoryDep,
) -> Response:
    repository.ensure_builtin_workflow_definitions()
    try:
        repository.delete_workflow_definition_family(workflow_id)
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkflowDefinitionDeleteForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/workflows/{workflow_id}", response_model=WorkflowEditableResponse)
def get_editable_workflow(
    workflow_id: str,
    repository: RepositoryDep,
) -> WorkflowEditableResponse:
    repository.ensure_builtin_workflow_definitions()
    versions = repository.list_workflow_definitions(workflow_id=workflow_id, limit=200)
    draft = repository.get_workflow_draft(workflow_id)
    if not versions and draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    active = repository.get_active_workflow_definition(workflow_id)
    return WorkflowEditableResponse(
        id=workflow_id,
        active_version=active.version if active else None,
        active=to_workflow_definition_response(active) if active else None,
        draft=to_workflow_draft_response(draft) if draft else None,
        versions=[to_workflow_definition_summary(definition) for definition in versions],
    )


@router.patch(
    "/workflows/{workflow_id}/versions/{version}/display",
    response_model=WorkflowDefinitionResponse,
)
def update_workflow_display(
    workflow_id: str,
    version: str,
    request: UpdateWorkflowDisplayRequest,
    repository: RepositoryDep,
) -> WorkflowDefinitionResponse:
    try:
        definition = repository.update_workflow_display_metadata(
            workflow_id,
            version,
            category=request.category,
            pinned=request.pinned,
        )
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return to_workflow_definition_response(definition)


@router.put("/workflows/{workflow_id}/draft", response_model=WorkflowDraftResponse)
def update_workflow_draft(
    workflow_id: str,
    request: UpdateWorkflowDraftRequest,
    repository: RepositoryDep,
) -> WorkflowDraftResponse:
    try:
        draft = repository.save_workflow_draft(workflow_id, request.yaml_text)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return to_workflow_draft_response(draft)


@router.post("/workflows/{workflow_id}/validate", response_model=ValidateWorkflowResponse)
def validate_editable_workflow(
    workflow_id: str,
    repository: RepositoryDep,
    request: ValidateWorkflowRequest | None = None,
) -> ValidateWorkflowResponse:
    yaml_text = request.yaml_text if request and request.yaml_text else None
    if yaml_text is None:
        draft = repository.get_workflow_draft(workflow_id)
        if draft is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow draft not found",
            )
        yaml_text = draft.yaml_text
    return validate_workflow_text(yaml_text, expected_workflow_id=workflow_id)


@router.post("/workflows/{workflow_id}/publish", response_model=WorkflowDefinitionResponse)
def publish_workflow(
    workflow_id: str,
    repository: RepositoryDep,
) -> WorkflowDefinitionResponse:
    try:
        definition = repository.publish_workflow_draft(workflow_id)
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkflowDefinitionConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (ValueError, WorkflowValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return to_workflow_definition_response(definition)


@router.get(
    "/workflows/{workflow_id}/versions/{version}",
    response_model=WorkflowDefinitionResponse,
)
def get_workflow(
    workflow_id: str,
    version: str,
    repository: RepositoryDep,
) -> WorkflowDefinitionResponse:
    definition = repository.get_workflow_definition(workflow_id, version)
    if definition is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    return to_workflow_definition_response(definition)


def validate_workflow_text(
    yaml_text: str,
    *,
    expected_workflow_id: str | None = None,
) -> ValidateWorkflowResponse:
    try:
        workflow = load_workflow_yaml_text(yaml_text)
        if expected_workflow_id is not None and workflow.metadata.id != expected_workflow_id:
            raise ValueError(
                f"Workflow id mismatch: expected {expected_workflow_id}, got {workflow.metadata.id}"
            )
        validate_workflow(workflow, build_default_registry())
    except Exception as exc:
        return ValidateWorkflowResponse(valid=False, errors=[str(exc)])
    return ValidateWorkflowResponse(
        valid=True,
        workflow_id=workflow.metadata.id,
        workflow_version=str(workflow.metadata.version),
        name=workflow.metadata.name,
        sha256=workflow_sha256(workflow),
    )


@router.post("/workflows/validate", response_model=ValidateWorkflowResponse)
def validate_workflow_definition(request: ValidateWorkflowRequest) -> ValidateWorkflowResponse:
    if request.yaml_text is None:
        return ValidateWorkflowResponse(valid=False, errors=["yaml_text is required"])
    return validate_workflow_text(request.yaml_text)


@router.post("/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(request: CreateProjectRequest, repository: RepositoryDep) -> ProjectResponse:
    project = repository.create_project(
        request.name,
        request.repo_path,
        request.description,
        request.default_branch,
    )
    return to_project_response(project)


@router.get("/projects", response_model=list[ProjectResponse])
def list_projects(
    repository: RepositoryDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[ProjectResponse]:
    return [to_project_response(project) for project in repository.list_projects(limit=limit)]


@router.get("/projects/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str, repository: RepositoryDep) -> ProjectResponse:
    project = repository.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return to_project_response(project)


@router.post(
    "/projects/{project_id}/work-items",
    response_model=WorkItemResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_project_work_item(
    project_id: str,
    request: CreateWorkItemRequest,
    repository: RepositoryDep,
) -> WorkItemResponse:
    try:
        work_item = repository.create_work_item(
            project_id=project_id,
            title=request.title,
            description=request.description,
            source=request.source,
            requester=request.requester,
            metadata=request.metadata,
        )
    except WorkItemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_work_item_response(work_item)


@router.get("/projects/{project_id}/work-items", response_model=list[WorkItemResponse])
def list_project_work_items(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[WorkItemResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_work_item_response(work_item)
        for work_item in repository.list_work_items(
            project_id,
            status=status_filter,
            limit=limit,
        )
    ]


@router.get("/projects/{project_id}/work-items/summaries", response_model=list[WorkItemListSummaryResponse])
def list_project_work_item_summaries(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[WorkItemListSummaryResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    service = WorkItemObservabilityService(repository)
    summaries = []
    for work_item in repository.list_work_items(project_id, status=status_filter, limit=limit):
        summary = service.list_summary(work_item.id)
        if summary is not None:
            summaries.append(WorkItemListSummaryResponse(**summary))
    return summaries


@router.get("/projects/{project_id}/work-items/{work_item_id}", response_model=WorkItemResponse)
def get_project_work_item(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
) -> WorkItemResponse:
    return to_work_item_response(ensure_project_work_item(repository, project_id, work_item_id))


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/overview",
    response_model=WorkItemOverviewResponse,
)
def get_project_work_item_overview(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
) -> WorkItemOverviewResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    overview = WorkItemObservabilityService(repository).overview(work_item_id)
    if overview is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item not found")
    return WorkItemOverviewResponse(**overview)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/execution-map",
    response_model=WorkItemExecutionMapResponse,
)
def get_project_work_item_execution_map(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> WorkItemExecutionMapResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    execution_map = WorkItemObservabilityService(repository).execution_map(work_item_id, plan_id)
    if execution_map is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return WorkItemExecutionMapResponse(**execution_map)


def _patch_set_record_payload(record) -> dict[str, Any]:
    return {
        "id": record.id,
        "type": "PATCH_SET",
        "name": f"PatchSet {record.id}",
        "payload": {
            "schemaVersion": 1,
            "artifactType": "PATCH_SET",
            "patchSet": {
                "id": record.id,
                "workItemId": record.work_item_id,
                "planId": record.plan_id,
                "workPackageId": record.work_package_id,
                "producingTaskId": record.producing_task_id,
                "baseCommit": record.base_commit,
                "status": record.status,
                "diffArtifactPath": record.diff_artifact_path,
                "affectedPaths": record.affected_paths,
                "addedTests": record.added_tests,
                "verificationCommands": record.verification_commands,
                "verificationResult": record.verification_result,
                "assumptions": record.assumptions,
                "integrationNotes": record.integration_notes,
                "riskLevel": record.risk_level,
                "specFreezeId": record.spec_freeze_id,
                "declaredSpecDrift": record.declared_spec_drift,
            },
        },
        "created_at": record.created_at,
    }


def _patch_queue_from_records(repository: TaskRepository, work_item_id: str, plan_id: str) -> PatchQueueResponse | None:
    records = repository.list_patch_sets(work_item_id, plan_id)
    if not records:
        return None
    patch_sets = [_patch_set_record_payload(record) for record in records]
    pending: list[dict[str, Any]] = []
    ready: list[dict[str, Any]] = []
    needs_repair: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for record, payload in zip(records, patch_sets, strict=False):
        if record.status == "needs_repair" or record.declared_spec_drift:
            needs_repair.append(payload)
        elif record.status == "rejected":
            rejected.append(payload)
        elif record.status == "pending":
            ready.append(payload)
        elif record.status in {"applying", "applied"}:
            pending.append(payload)
    return PatchQueueResponse(
        patchSets=patch_sets,
        pending=pending,
        readyToApply=ready,
        needsRepair=needs_repair,
        rejected=rejected,
        latestArbiterReport=None,
        validationIssues=[],
        source="db",
    )


def _patch_queue_response(repository: TaskRepository, work_item_id: str, plan_id: str | None) -> PatchQueueResponse:
    if plan_id is not None:
        db_response = _patch_queue_from_records(repository, work_item_id, plan_id)
        if db_response is not None:
            return db_response
    context = repository.get_work_item_execution_context(work_item_id, plan_id)
    if context is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    response = build_patch_queue(context, plan_id)
    response.setdefault("source", "artifacts")
    return PatchQueueResponse(**response)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/execution-plan",
    response_model=WorkItemExecutionPlanResponse,
)
def get_project_work_item_execution_plan(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> WorkItemExecutionPlanResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    execution_plan = repository.get_work_item_execution_plan(work_item_id, plan_id or work_item.current_plan_id)
    if execution_plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return to_work_item_execution_plan_response(execution_plan)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/spec-freezes",
    response_model=WorkItemSpecFreezeListResponse,
)
def list_project_work_item_spec_freezes(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> WorkItemSpecFreezeListResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    spec_freezes = repository.get_work_item_spec_freezes(work_item_id, plan_id or work_item.current_plan_id)
    if spec_freezes is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return to_work_item_spec_freeze_list_response(spec_freezes)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/patch-queue",
    response_model=PatchQueueResponse,
)
def get_project_work_item_patch_queue(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> PatchQueueResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    return _patch_queue_response(repository, work_item_id, plan_id or work_item.current_plan_id)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/apply-attempts",
    response_model=list[WorkItemPatchApplyAttemptResponse],
)
def list_project_work_item_patch_apply_attempts(
    project_id: str,
    work_item_id: str,
    patch_set_id: str,
    repository: RepositoryDep,
) -> list[WorkItemPatchApplyAttemptResponse]:
    ensure_project_work_item(repository, project_id, work_item_id)
    patch_set = repository.get_patch_set(patch_set_id)
    if patch_set is None or patch_set.work_item_id != work_item_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PatchSet not found")
    return [
        to_work_item_patch_apply_attempt_response(attempt)
        for attempt in repository.list_patch_apply_attempts(patch_set_id)
    ]


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/supersede",
    response_model=WorkItemPatchSetResponse,
)
def supersede_project_work_item_patch_set(
    project_id: str,
    work_item_id: str,
    patch_set_id: str,
    request: PatchSetSupersedeRequest,
    repository: RepositoryDep,
) -> WorkItemPatchSetResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    patch_set = repository.get_patch_set(patch_set_id)
    if patch_set is None or patch_set.work_item_id != work_item_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PatchSet not found")
    try:
        updated = repository.supersede_patch_set(patch_set_id, request.new_patch_set_id)
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_work_item_patch_set_response(updated)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/retry",
    response_model=WorkItemPatchSetResponse,
)
def retry_project_work_item_patch_set(
    project_id: str,
    work_item_id: str,
    patch_set_id: str,
    repository: RepositoryDep,
    request: Annotated[PatchSetRetryRequest | None, Body()] = None,
) -> WorkItemPatchSetResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    patch_set = repository.get_patch_set(patch_set_id)
    if patch_set is None or patch_set.work_item_id != work_item_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PatchSet not found")
    try:
        updated = repository.retry_patch_set(patch_set_id)
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_work_item_patch_set_response(updated)


def _resolve_work_item_plan_id(work_item, request_plan_id: str | None = None) -> str:
    plan_id = request_plan_id or work_item.current_plan_id
    if not plan_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return plan_id


def _integration_workflow_options(workflow_id: str, request: IntegrationStartRequest | IntegrationRetryRequest) -> dict[str, Any]:
    return {
        "workflow_id": workflow_id,
        "force_new_attempt": request.force_restart,
        "full_verification_commands": request.full_verification_commands,
        "stop_on_first_repair": request.stop_on_first_repair,
        "max_repair_attempts": request.max_repair_attempts,
    }


async def _start_integration_workflow(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: TaskRepository,
    settings: Settings,
    temporal_client: object,
    request: IntegrationStartRequest | IntegrationRetryRequest,
    force_new_attempt: bool,
) -> IntegrationRunResponse:
    latest = repository.get_latest_integration_run(work_item_id, plan_id)
    next_attempt = (latest.attempt + 1) if latest is not None else 1
    workflow_id = f"integration-arbiter-{work_item_id}-{plan_id}"
    if force_new_attempt or next_attempt > 1:
        workflow_id = f"{workflow_id}-attempt-{next_attempt}"
    run = repository.start_integration_run(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        workflow_id=workflow_id,
        force_new_attempt=force_new_attempt or request.force_restart,
    )
    options = _integration_workflow_options(workflow_id, request)
    options["force_new_attempt"] = force_new_attempt or request.force_restart
    try:
        handle = await temporal_client.start_workflow(
            IntegrationArbiterWorkflow.run,
            project_id,
            work_item_id,
            plan_id,
            options,
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except Exception as exc:  # noqa: BLE001
        repository.update_integration_run(
            run.id,
            status="failed",
            error={"reason": str(exc)},
            completed_at=datetime.now(UTC).isoformat(),
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to start integration arbiter workflow: {exc}",
        ) from exc
    run = repository.update_integration_run(
        run.id,
        status="running",
        workflow_run_id=_workflow_run_id_from_handle(handle),
        started_at=datetime.now(UTC).isoformat(),
    )
    return to_integration_run_response(run)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/integration/start",
    response_model=IntegrationRunResponse,
)
async def start_project_work_item_integration(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[IntegrationStartRequest | None, Body()] = None,
) -> IntegrationRunResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    request = request or IntegrationStartRequest()
    plan_id = _resolve_work_item_plan_id(work_item, request.plan_id)
    try:
        return await _start_integration_workflow(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            request=request,
            force_new_attempt=request.force_restart,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/integration/status",
    response_model=IntegrationStatusResponse,
)
def get_project_work_item_integration_status(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> IntegrationStatusResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    resolved_plan_id = _resolve_work_item_plan_id(work_item, plan_id)
    patch_sets = repository.list_patch_sets(work_item_id, resolved_plan_id)
    attempts = [
        attempt
        for patch_set in patch_sets
        for attempt in repository.list_patch_apply_attempts(patch_set.id)
    ]
    run = repository.get_latest_integration_run(work_item_id, resolved_plan_id)
    verification = repository.get_latest_integration_full_verification(work_item_id, resolved_plan_id)
    repairs = repository.list_repair_work_packages(work_item_id, resolved_plan_id)
    delivery_blocker = repository.get_work_item_integration_delivery_blocker(work_item_id, resolved_plan_id)
    active_locks = [
        lock
        for lock in repository.list_active_resource_locks(project_id=project_id)
        if lock.resource_key == f"integration:{work_item_id}:{resolved_plan_id}"
    ]
    return IntegrationStatusResponse(
        workItemId=work_item_id,
        planId=resolved_plan_id,
        integrationRun=to_integration_run_response(run) if run else None,
        patchSets=[to_work_item_patch_set_response(patch_set) for patch_set in patch_sets],
        applyAttempts=[to_work_item_patch_apply_attempt_response(attempt) for attempt in attempts],
        repairWorkPackages=[to_repair_work_package_response(repair) for repair in repairs],
        fullVerification=to_full_verification_response(verification) if verification else None,
        deliveryAllowed=repository.is_work_item_delivery_allowed(work_item_id, resolved_plan_id),
        deliveryBlocker=delivery_blocker,
        activeLocks=[to_resource_lock_response(lock) for lock in active_locks],
    )


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/integration/cancel",
    response_model=IntegrationRunResponse,
)
async def cancel_project_work_item_integration(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
    request: Annotated[IntegrationCancelRequest | None, Body()] = None,
) -> IntegrationRunResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    plan_id = _resolve_work_item_plan_id(work_item)
    run = repository.get_latest_integration_run(work_item_id, plan_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Integration run has not been started")
    if run.workflow_id:
        handle = temporal_client.get_workflow_handle(run.workflow_id)
        cancel = getattr(handle, "cancel", None)
        if cancel is not None:
            result = cancel()
            if isawaitable(result):
                await result
    repository.release_resource_locks_for_holder(
        holder_type="integration_arbiter",
        holder_id=run.id,
        metadata={"release_reason": "cancelled by api"},
    )
    updated = repository.update_integration_run(
        run.id,
        status="cancelled",
        error={"reason": (request.reason if request else None) or "cancelled by api"},
        completed_at=datetime.now(UTC).isoformat(),
    )
    return to_integration_run_response(updated)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/integration/retry",
    response_model=IntegrationRunResponse,
)
async def retry_project_work_item_integration(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[IntegrationRetryRequest | None, Body()] = None,
) -> IntegrationRunResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    request = request or IntegrationRetryRequest()
    plan_id = _resolve_work_item_plan_id(work_item, request.plan_id)
    latest = repository.get_latest_integration_run(work_item_id, plan_id)
    if latest is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Integration run has not been started")
    if latest.status in {"pending", "running", "paused_for_drift", "verifying"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Integration run is still active")
    try:
        return await _start_integration_workflow(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            request=request,
            force_new_attempt=True,
        )
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/approve-drift",
    response_model=PatchSetDriftApprovalResponse,
)
def approve_project_work_item_patch_set_drift(
    project_id: str,
    work_item_id: str,
    patch_set_id: str,
    repository: RepositoryDep,
    request: PatchSetDriftApprovalRequest,
) -> PatchSetDriftApprovalResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    patch_set = repository.get_patch_set(patch_set_id)
    if patch_set is None or patch_set.work_item_id != work_item_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PatchSet not found")
    approval = repository.approve_patch_set_drift(
        patch_set_id,
        approved_by=request.approved_by,
        reason=request.reason,
        scope=request.scope,
    )
    return to_patch_set_drift_approval_response(approval)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/repair-work-packages/{package_id}/retry",
    response_model=RepairWorkPackageResponse,
)
def retry_project_work_item_repair_work_package(
    project_id: str,
    work_item_id: str,
    package_id: str,
    repository: RepositoryDep,
    request: Annotated[RepairWorkPackageRetryRequest | None, Body()] = None,
) -> RepairWorkPackageResponse:
    del request
    ensure_project_work_item(repository, project_id, work_item_id)
    repair = repository.get_repair_work_package(package_id)
    if repair is None or repair.work_item_id != work_item_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repair WorkPackage not found")
    try:
        updated = repository.retry_repair_work_package(package_id)
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_repair_work_package_response(updated)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/integration-arbiter-report",
    response_model=PatchQueueResponse,
)
def get_project_work_item_integration_arbiter_report(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> PatchQueueResponse:
    work_item = ensure_project_work_item(repository, project_id, work_item_id)
    return _patch_queue_response(repository, work_item_id, plan_id or work_item.current_plan_id)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/delivery-report",
    response_model=WorkItemDeliveryReportResponse,
)
def get_project_work_item_delivery_report(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> WorkItemDeliveryReportResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    report = WorkItemObservabilityService(repository).delivery_report(work_item_id, plan_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item not found")
    return WorkItemDeliveryReportResponse(**report)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/scheduling-signal",
    response_model=PlanningSchedulingSignalResponse,
)
def get_project_work_item_scheduling_signal(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> PlanningSchedulingSignalResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    signal = WorkItemObservabilityService(repository).scheduling_signal(work_item_id, plan_id)
    if signal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return PlanningSchedulingSignalResponse(**signal)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/recovery-actions",
    response_model=WorkItemRecoveryActionsResponse,
)
def get_project_work_item_recovery_actions(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    plan_id: str | None = None,
) -> WorkItemRecoveryActionsResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    recovery_actions = WorkItemObservabilityService(repository).recovery_actions(work_item_id, plan_id)
    if recovery_actions is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item not found")
    return WorkItemRecoveryActionsResponse(**recovery_actions)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/recover",
    response_model=RecoveryOperationResponse,
)
async def recover_project_work_item(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[RecoveryOperationRequest | None, Body()] = None,
    plan_id: str | None = None,
) -> RecoveryOperationResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    request = request or RecoveryOperationRequest()
    result = await recover_work_item(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        action=request.action,
        target_id=request.target_id,
        reason=request.reason,
        dry_run=request.dry_run,
        repository=repository,
        settings=settings,
        temporal_client=temporal_client,
    )
    return to_recovery_operation_response(result)


@router.post("/execution-runs/{execution_run_id}/recover", response_model=RecoveryOperationResponse)
async def recover_execution_run_endpoint(
    execution_run_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[RecoveryOperationRequest | None, Body()] = None,
) -> RecoveryOperationResponse:
    request = request or RecoveryOperationRequest()
    result = await recover_execution_run(
        execution_run_id=execution_run_id,
        reason=request.reason,
        dry_run=request.dry_run,
        repository=repository,
        settings=settings,
        temporal_client=temporal_client,
    )
    if result.reason == "execution_run_not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution run not found")
    return to_recovery_operation_response(result)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/generate",
    response_model=WorkItemPlanDetailResponse,
)
def generate_project_work_item_plan(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
) -> WorkItemPlanDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        detail = repository.generate_work_item_plan(work_item_id)
    except WorkItemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_work_item_plan_detail_response(detail)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/generate-jobs",
    response_model=WorkItemPlanGenerationJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_project_work_item_plan_generation_job(
    project_id: str,
    work_item_id: str,
    request: Request,
    repository: RepositoryDep,
    service: WorkItemPlanGenerationServiceDep,
) -> WorkItemPlanGenerationJobResponse:
    ensure_project_work_item(repository, project_id, work_item_id)

    def stream_url_factory(job_id: str) -> str:
        return str(
            request.url_for(
                "stream_project_work_item_plan_generation_job_events",
                project_id=project_id,
                work_item_id=work_item_id,
                job_id=job_id,
            )
        )

    def runner(progress_callback):
        worker_repository = repository.__class__(
            repository.sqlite_path,
            settings=repository.settings,
            planning_human_gate_mode=repository._planning_human_gate_mode_override,
        )
        detail = worker_repository.generate_work_item_plan(work_item_id, progress_callback=progress_callback)
        return to_work_item_plan_detail_response(detail).model_dump(mode="json")

    job = service.start_job(
        project_id=project_id,
        work_item_id=work_item_id,
        stream_url_factory=stream_url_factory,
        runner=runner,
    )
    return WorkItemPlanGenerationJobResponse(**service.job_response(job))


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/generate-jobs/{job_id}",
    response_model=WorkItemPlanGenerationJobStatusResponse,
)
def get_project_work_item_plan_generation_job(
    project_id: str,
    work_item_id: str,
    job_id: str,
    repository: RepositoryDep,
    service: WorkItemPlanGenerationServiceDep,
) -> WorkItemPlanGenerationJobStatusResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    job = service.get_job(job_id)
    if job is None or job.project_id != project_id or job.work_item_id != work_item_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan generation job not found")
    return WorkItemPlanGenerationJobStatusResponse(**service.job_status_response(job))


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/generate-jobs/{job_id}/events",
)
async def stream_project_work_item_plan_generation_job_events(
    project_id: str,
    work_item_id: str,
    job_id: str,
    request: Request,
    repository: RepositoryDep,
    service: WorkItemPlanGenerationServiceDep,
    last_event_id: int | None = Query(default=None),
):
    ensure_project_work_item(repository, project_id, work_item_id)
    job = service.get_job(job_id)
    if job is None or job.project_id != project_id or job.work_item_id != work_item_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan generation job not found")
    header_last_event_id = request.headers.get("last-event-id")
    if last_event_id is None and header_last_event_id:
        try:
            last_event_id = int(header_last_event_id)
        except ValueError:
            last_event_id = None
    return StreamingResponse(
        service.stream_events(job_id, last_event_id=last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans",
    response_model=list[WorkItemPlanSummaryResponse],
)
def list_project_work_item_plans(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
) -> list[WorkItemPlanSummaryResponse]:
    ensure_project_work_item(repository, project_id, work_item_id)
    return [
        to_work_item_plan_summary_response(plan)
        for plan in repository.list_work_item_plans(work_item_id)
    ]


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}",
    response_model=WorkItemPlanDetailResponse,
)
def get_project_work_item_plan(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
) -> WorkItemPlanDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    detail = repository.get_work_item_plan_detail(work_item_id, plan_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return to_work_item_plan_detail_response(detail)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/structure",
    response_model=WorkItemPlanStructureResponse,
)
def get_project_work_item_plan_structure(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
) -> WorkItemPlanStructureResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    structure = WorkItemObservabilityService(repository).plan_structure(work_item_id, plan_id)
    if structure is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return WorkItemPlanStructureResponse(**structure)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/clarifications",
    response_model=WorkItemResponse,
)
def clarify_project_work_item_plan(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    request: ClarifyWorkItemPlanRequest,
    repository: RepositoryDep,
) -> WorkItemResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        work_item = repository.save_work_item_plan_clarifications(
            work_item_id,
            plan_id,
            [answer.model_dump() for answer in request.answers],
            answered_by=request.answered_by,
        )
    except (WorkItemNotFoundError, WorkItemPlanNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_work_item_response(work_item)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/approve",
    response_model=WorkItemPlanDetailResponse,
)
def approve_project_work_item_plan(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    request: ApproveWorkItemPlanRequest | None = None,
) -> WorkItemPlanDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        detail = repository.approve_work_item_plan(
            work_item_id,
            plan_id,
            approver=request.decided_by if request else None,
            comment=request.comment if request else None,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_work_item_plan_detail_response(detail)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/reject",
    response_model=WorkItemPlanDetailResponse,
)
def reject_project_work_item_plan(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    request: RejectWorkItemPlanRequest,
    repository: RepositoryDep,
) -> WorkItemPlanDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        detail = repository.reject_work_item_plan(
            work_item_id,
            plan_id,
            reason=request.reason,
            approver=request.decided_by,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_work_item_plan_detail_response(detail)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/approvals",
    response_model=list[PlanningApprovalRecordResponse],
)
def list_project_work_item_plan_approvals(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
) -> list[PlanningApprovalRecordResponse]:
    ensure_project_work_item(repository, project_id, work_item_id)
    if repository.get_work_item_plan_detail(work_item_id, plan_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item plan not found")
    return [
        to_planning_approval_record_response(record)
        for record in repository.list_planning_approval_records(work_item_id, plan_id)
    ]


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/human-gates/{gate_stage}/approve",
    response_model=PlanningApprovalRecordResponse,
)
async def approve_project_work_item_plan_gate(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    gate_stage: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> PlanningApprovalRecordResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        record = repository.approve_work_item_plan_gate(
            work_item_id,
            plan_id,
            gate_stage,
            approver=request.decided_by,
            comment=request.reason,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    try:
        await continue_work_item_plan_execution_run(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            trigger="human_gate_approved",
        )
    except Exception:
        pass
    return to_planning_approval_record_response(record)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/spec-freeze/approve",
    response_model=PlanningApprovalRecordResponse,
)
async def approve_project_work_item_plan_spec_freeze(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> PlanningApprovalRecordResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        record = repository.decide_work_item_plan_spec_freeze(
            work_item_id,
            plan_id,
            approval_status="APPROVED",
            approver=request.decided_by,
            comment=request.reason,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    try:
        await continue_work_item_plan_execution_run(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            trigger="spec_freeze_approved",
        )
    except Exception:
        pass
    return to_planning_approval_record_response(record)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/spec-freeze/reject",
    response_model=PlanningApprovalRecordResponse,
)
def reject_project_work_item_plan_spec_freeze(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
) -> PlanningApprovalRecordResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        record = repository.decide_work_item_plan_spec_freeze(
            work_item_id,
            plan_id,
            approval_status="REJECTED",
            approver=request.decided_by,
            comment=request.reason,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_planning_approval_record_response(record)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/preview-materialization",
    response_model=PreviewWorkItemPlanMaterializationResponse,
)
def preview_project_work_item_plan_materialization(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    request: Annotated[MaterializeWorkItemPlanRequest | None, Body()] = None,
) -> PreviewWorkItemPlanMaterializationResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    request = request or MaterializeWorkItemPlanRequest()
    try:
        plan = repository.preview_work_item_plan_materialization(
            work_item_id,
            plan_id,
            mode=request.mode,
            parallelization_mode=request.parallelization_mode,
            source="api",
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemMaterializationNotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    policy = plan.parallelization_policy
    execution_metadata = plan.execution_plan.get("metadata") if isinstance(plan.execution_plan, dict) else None
    if not isinstance(execution_metadata, dict):
        execution_metadata = {}
    parallelization_mode = request.parallelization_mode
    before_optimization = None
    after_optimization = None
    parallelization_diagnostics = None
    if isinstance(plan.execution_plan, dict):
        mode = plan.execution_plan.get("parallelizationMode") or execution_metadata.get("parallelizationMode")
        if isinstance(mode, str) and mode:
            parallelization_mode = mode
        diagnostics = plan.execution_plan.get("parallelizationDiagnostics") or execution_metadata.get("parallelizationDiagnostics")
        if isinstance(diagnostics, dict):
            parallelization_diagnostics = diagnostics
        before = plan.execution_plan.get("beforeOptimization") or execution_metadata.get("beforeOptimization")
        if isinstance(before, dict):
            before_optimization = before
        after = plan.execution_plan.get("afterOptimization") or execution_metadata.get("afterOptimization")
        if isinstance(after, dict):
            after_optimization = after
    parallelization_policy = {
        "schemaVersion": policy.schema_version,
        "strategy": policy.strategy,
        "eligible": policy.eligible,
        "downgradeReasons": policy.downgrade_reasons,
        "maxRecommendedParallelism": policy.max_recommended_parallelism,
        "requiresExecutionPlan": policy.requires_execution_plan,
        "requiresHumanGate": policy.requires_human_gate,
        "requiresSpecFreeze": policy.requires_spec_freeze,
        "requiresPatchQueue": policy.requires_patch_queue,
        "fallbackStrategy": policy.fallback_strategy,
        "materializationOnly": policy.materialization_only,
        "autoExecution": policy.auto_execution,
        "parallelizationMode": parallelization_mode,
        "parallelizationDiagnostics": parallelization_diagnostics,
    }
    return PreviewWorkItemPlanMaterializationResponse(
        task_specs=[
            {
                "idempotencyKey": spec.materialization_key,
                "sourcePlanStepIds": spec.source_plan_step_ids,
                "title": spec.title,
                "description": spec.description,
                "taskType": "pipeline",
                "linkType": spec.link_type,
                "planStepId": spec.plan_step_id,
                "affectedPaths": spec.affected_paths or [],
                "requiredCapabilities": spec.required_capabilities or [],
                "resourceLockHints": spec.resource_lock_hints or [],
                "isolationHints": spec.isolation_hints or {},
                "humanGateRequired": spec.human_gate_required,
                "verificationStrategy": spec.verification_strategy or [],
                "workPackageId": spec.work_package_id,
                "executionWaveId": spec.execution_wave_id,
                "role": spec.work_package_role,
                "parallelGroup": spec.parallel_group,
                "integrationRequired": spec.integration_required,
            }
            for spec in plan.task_specs
        ],
        dependencies=[dependency.__dict__ for dependency in plan.task_dependencies],
        warnings=plan.warnings,
        execution_plan=plan.execution_plan,
        spec_freeze=plan.spec_freeze,
        acceptance_test_skeleton=plan.acceptance_test_skeleton,
        strategy=policy.strategy,
        fallback_strategy=policy.fallback_strategy,
        parallelization_eligible=policy.eligible,
        downgrade_reasons=policy.downgrade_reasons,
        max_recommended_parallelism=policy.max_recommended_parallelism,
        requires_human_gate=policy.requires_human_gate,
        requires_execution_plan=policy.requires_execution_plan,
        requires_spec_freeze=policy.requires_spec_freeze,
        requires_patch_queue=policy.requires_patch_queue,
        materialization_only=policy.materialization_only,
        auto_execution=policy.auto_execution,
        parallelization_policy=parallelization_policy,
        parallelization_mode=parallelization_mode,
        before_optimization=before_optimization,
        after_optimization=after_optimization,
        parallelization_diagnostics=parallelization_diagnostics,
    )


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/reparallelize",
    response_model=ReparallelizeWorkItemPlanResponse,
)
def reparallelize_project_work_item_plan(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    request: Annotated[ReparallelizeWorkItemPlanRequest | None, Body()] = None,
) -> ReparallelizeWorkItemPlanResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    request = request or ReparallelizeWorkItemPlanRequest()
    try:
        result = repository.reparallelize_work_item_plan(
            work_item_id,
            plan_id,
            parallelization_mode=request.parallelization_mode,
            manifest_normalization=request.manifest_normalization,
            contract_transform=request.contract_transform,
            persist=request.persist,
            source="api",
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ReparallelizeWorkItemPlanResponse(
        work_item_id=result.work_item_id,
        source_plan_id=result.source_plan.id,
        plan_id=result.plan.id,
        version=result.plan.version,
        persisted=result.persisted,
        execution_plan=result.execution_plan,
        spec_freeze=result.spec_freeze,
        acceptance_test_skeleton=result.acceptance_test_skeleton,
        before_optimization=result.before_optimization,
        after_optimization=result.after_optimization,
        diagnostics=result.diagnostics,
        changes=result.changes,
    )


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/materialize",
    response_model=MaterializeWorkItemPlanResponse,
)
async def materialize_project_work_item_plan(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[MaterializeWorkItemPlanRequest | None, Body()] = None,
) -> MaterializeWorkItemPlanResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    request = request or MaterializeWorkItemPlanRequest()
    try:
        result = repository.materialize_work_item_plan(
            work_item_id,
            plan_id,
            source="api",
            mode=request.mode,
            parallelization_mode=request.parallelization_mode,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemMaterializationNotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    auto_start_result = None
    auto_start_error = None
    if request.auto_start:
        try:
            auto_start_result = await start_ready_materialized_work_item_tasks(
                project_id=project_id,
                work_item_id=work_item_id,
                plan_id=plan_id,
                requested_by="materialize_auto_start",
                repository=repository,
                settings=settings,
                temporal_client=temporal_client,
                max_parallel=request.max_parallel,
                dry_run=False,
            )
        except StartMaterializedPlanNotFoundError as exc:
            auto_start_error = {"statusCode": status.HTTP_404_NOT_FOUND, "reason": str(exc)}
        except StartMaterializedPlanConflictError as exc:
            auto_start_error = {"statusCode": status.HTTP_409_CONFLICT, "reason": str(exc)}
        except TaskStartTemporalError as exc:
            auto_start_error = {"statusCode": status.HTTP_503_SERVICE_UNAVAILABLE, "reason": str(exc)}
        except ValueError as exc:
            auto_start_error = {"statusCode": status.HTTP_400_BAD_REQUEST, "reason": str(exc)}
    return to_materialize_work_item_plan_response(
        result,
        auto_start_result=auto_start_result,
        auto_start_error=auto_start_error,
    )


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start",
    response_model=WorkItemPlanExecutionRunResponse,
)
async def start_project_work_item_plan_execution(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[WorkItemPlanExecutionStartRequest | None, Body()] = None,
) -> WorkItemPlanExecutionRunResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    request = request or WorkItemPlanExecutionStartRequest()
    execution = await _start_work_item_plan_execution_workflow(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        repository=repository,
        settings=settings,
        temporal_client=temporal_client,
        mode=request.mode,
        failure_policy=request.failure_policy,
        max_parallel=request.max_parallel,
        force_restart=request.force_restart,
    )
    return to_work_item_plan_execution_response(execution)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/status",
    response_model=WorkItemPlanExecutionRunResponse,
)
def get_project_work_item_plan_execution_status(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
) -> WorkItemPlanExecutionRunResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    execution = refresh_service_scheduler_execution_run_terminal_state(
        repository=repository,
        work_item_id=work_item_id,
        plan_id=plan_id,
        trigger="api_execution_status",
    )
    if execution is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan execution has not been started")
    return to_work_item_plan_execution_response(execution)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/detail",
    response_model=ExecutionRunDetailResponse,
)
def get_project_work_item_plan_execution_detail(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
) -> ExecutionRunDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    detail = build_execution_run_detail(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        repository=repository,
    )
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan execution has not been started")
    return detail


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/cancel",
    response_model=WorkItemPlanExecutionRunResponse,
)
async def cancel_project_work_item_plan_execution(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
    request: Annotated[CancelExecutionRunRequest | None, Body()] = None,
) -> WorkItemPlanExecutionRunResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    execution = repository.get_work_item_plan_execution_run(work_item_id, plan_id)
    if execution is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan execution has not been started")
    reason = (request.reason if request else None) or "cancelled by api"
    error = {"reason": reason, "source": "api"}
    if execution.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES:
        execution = repository.cancel_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            cancelling=True,
            error=error,
        ) or execution
    if execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT and execution.workflow_id:
        handle = temporal_client.get_workflow_handle(execution.workflow_id)
        signal = getattr(handle, "signal", None)
        if signal is not None:
            signal_result = signal("cancel", error)
            if isawaitable(signal_result):
                await signal_result
        cancel = getattr(handle, "cancel", None)
        if cancel is not None:
            try:
                result = cancel(error)
            except TypeError:
                result = cancel()
            if isawaitable(result):
                await result
    for task_id in list(dict.fromkeys(execution.running_task_ids)):
        task = repository.get_task(task_id)
        if task is None or task.status not in TASK_CANCELLABLE_STATUSES:
            continue
        workflow_id = task.workflow_id
        if workflow_id:
            try:
                handle = temporal_client.get_workflow_handle(workflow_id)
                cancel = getattr(handle, "cancel", None)
                if cancel is not None:
                    result = cancel()
                    if isawaitable(result):
                        await result
            except Exception:
                pass
        repository.cancel_task(task_id, reason=reason, source="execution_cancel_api")
    execution = repository.cancel_work_item_plan_execution_run(
        work_item_id,
        plan_id,
        error=error,
    ) or execution
    return to_work_item_plan_execution_response(execution)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry",
    response_model=WorkItemPlanExecutionRunResponse,
)
async def retry_project_work_item_plan_execution(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[WorkItemPlanExecutionRetryRequest | None, Body()] = None,
) -> WorkItemPlanExecutionRunResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    request = request or WorkItemPlanExecutionRetryRequest()
    execution = repository.get_work_item_plan_execution_run(work_item_id, plan_id)
    if execution is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan execution has not been started")
    if execution.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Plan execution is still active")
    succeeded_task_ids = set(execution.succeeded_task_ids)
    if request.failed_only:
        retry_task_ids = [*execution.failed_task_ids, *execution.blocked_task_ids]
    else:
        retry_task_ids = [task_id for task_id in execution.selected_task_ids if task_id not in succeeded_task_ids]
    reset_task_ids: list[str] = []
    skipped_task_ids: list[str] = []
    for task_id in list(dict.fromkeys(retry_task_ids)):
        if task_id in succeeded_task_ids:
            skipped_task_ids.append(task_id)
            continue
        task = repository.get_task(task_id)
        if task is None:
            skipped_task_ids.append(task_id)
            continue
        if task.status not in {TASK_STATUS_FAILED, TASK_STATUS_RETRY_LATER, TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK}:
            skipped_task_ids.append(task_id)
            continue
        try:
            repository.reset_materialized_work_item_task_for_retry(work_item_id, task_id, actor="api")
            reset_task_ids.append(task_id)
        except WorkItemPlanConflictError:
            skipped_task_ids.append(task_id)
        except TaskNotFoundError:
            skipped_task_ids.append(task_id)
    selected_task_ids = (
        reset_task_ids
        if request.failed_only
        else [task_id for task_id in execution.selected_task_ids if task_id not in succeeded_task_ids]
    )
    next_attempt = execution.attempt + 1
    workflow_id = f"work-item-plan-exec-{work_item_id}-{plan_id}-attempt-{next_attempt}"
    try:
        execution = repository.start_work_item_plan_execution_run(
            work_item_id=work_item_id,
            plan_id=plan_id,
            mode=WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
            workflow_id=workflow_id,
            failure_policy=request.failure_policy,
            max_parallel=request.max_parallel,
            force_new_attempt=True,
            selected_task_ids=selected_task_ids,
        )
        handle = await temporal_client.start_workflow(
            WorkItemPlanExecutionWorkflow.run,
            project_id,
            work_item_id,
            plan_id,
            {
                "workflow_id": workflow_id,
                "mode": WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
                "failure_policy": request.failure_policy,
                "max_parallel": request.max_parallel,
                "force_new_attempt": True,
                "selected_task_ids": selected_task_ids,
                "retry_reset_task_ids": reset_task_ids,
                "retry_skipped_task_ids": skipped_task_ids,
            },
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
        execution = repository.mark_work_item_plan_execution_running(
            work_item_id,
            plan_id,
            workflow_id=workflow_id,
            workflow_run_id=_workflow_run_id_from_handle(handle),
        ) or execution
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        repository.fail_work_item_plan_execution_run(work_item_id, plan_id, error={"reason": str(exc)})
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return to_work_item_plan_execution_response(execution)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/continue",
    response_model=ExecutionRunDetailResponse,
)
async def continue_project_work_item_plan_execution(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> ExecutionRunDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    execution = repository.get_work_item_plan_execution_run(work_item_id, plan_id)
    if execution is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan execution has not been started")
    try:
        await continue_work_item_plan_execution_run(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            trigger="api_execution_continue",
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (WorkItemPlanConflictError, StartMaterializedPlanConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except StartMaterializedPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    detail = build_execution_run_detail(
        project_id=project_id,
        work_item_id=work_item_id,
        plan_id=plan_id,
        repository=repository,
    )
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan execution has not been started")
    return detail


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution-runs",
    response_model=BulkStartMaterializedPlanExecutionRunResponse,
)
async def bulk_start_project_work_item_plan_execution_run(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: BulkStartMaterializedPlanExecutionRunRequest,
) -> BulkStartMaterializedPlanExecutionRunResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    requested_task_ids = _dedupe_task_ids(request.task_ids)
    if not requested_task_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="taskIds must contain at least one task id")
    detail = repository.get_work_item_plan_detail(work_item_id, plan_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work item plan not found: {plan_id}")
    if detail.plan.status != WORK_ITEM_PLAN_STATUS_MATERIALIZED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Work item plan is not materialized")

    readiness = repository.list_materialized_plan_task_readiness(work_item_id, plan_id)
    records_by_task_id = {record.task.id: record for record in readiness}
    invalid_task_ids = [task_id for task_id in requested_task_ids if task_id not in records_by_task_id]
    if invalid_task_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Task is not part of the materialized plan: {invalid_task_ids[0]}",
        )
    includable_task_ids = [
        task_id
        for task_id in requested_task_ids
        if records_by_task_id[task_id].task.status in STARTABLE_STATUSES and not records_by_task_id[task_id].task.workflow_id
    ]
    if not includable_task_ids:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No selected tasks can be included in execution")

    workflow_id = f"service-scheduler-{work_item_id}-{plan_id}"
    try:
        execution = repository.start_work_item_plan_execution_run(
            work_item_id=work_item_id,
            plan_id=plan_id,
            mode=WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER,
            workflow_id=workflow_id,
            max_parallel=request.max_parallel,
            selected_task_ids=includable_task_ids,
            start_mode=request.start_mode,
        )
        continuation = await continue_work_item_plan_execution_run(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            trigger="api_bulk_execution_run",
        )
        if continuation.start_result is None:
            raise WorkItemPlanConflictError(continuation.reason or "Execution run was not continued")
        result = continuation.start_result
        execution = continuation.execution or execution
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (WorkItemPlanConflictError, StartMaterializedPlanConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except StartMaterializedPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return BulkStartMaterializedPlanExecutionRunResponse(
        execution=to_work_item_plan_execution_response(execution),
        start_result=to_start_ready_materialized_plan_response(result),
    )


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start-ready",
    response_model=StartReadyMaterializedPlanResponse,
)
async def start_ready_project_work_item_plan_execution(
    project_id: str,
    work_item_id: str,
    plan_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[StartReadyMaterializedPlanRequest | None, Body()] = None,
) -> StartReadyMaterializedPlanResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    request = request or StartReadyMaterializedPlanRequest()
    try:
        result = await start_ready_materialized_work_item_tasks(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            requested_by="api",
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            max_parallel=request.max_parallel,
            dry_run=request.dry_run,
        )
    except StartMaterializedPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except StartMaterializedPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TaskStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_start_ready_materialized_plan_response(result)


@router.post(
    "/projects/{project_id}/work-items/{work_item_id}/tasks/{task_id}/retry",
    response_model=StartTaskResponse,
)
async def retry_project_work_item_task(
    project_id: str,
    work_item_id: str,
    task_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> StartTaskResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        repository.reset_materialized_work_item_task_for_retry(work_item_id, task_id, actor="api")
        result = await start_existing_task_workflow(
            task_id=task_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
        )
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TaskStartNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskStartConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TaskStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return StartTaskResponse(
        task_id=result.task_id,
        workflow_id=result.workflow_id,
        status=result.status,
    )


@router.post(
    "/projects/{project_id}/task-templates",
    response_model=TaskTemplateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_project_task_template(
    project_id: str,
    request: CreateTaskTemplateRequest,
    repository: RepositoryDep,
) -> TaskTemplateResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    try:
        pipeline_steps = (
            [step.model_dump() for step in request.pipeline.steps]
            if request.pipeline is not None
            else None
        )
        template = repository.create_task_template(
            project_id=project_id,
            name=request.name,
            description=request.description,
            workflow_id=request.workflow_id,
            workflow_version=request.workflow_version,
            pipeline_steps=pipeline_steps,
            title_template=request.title_template,
            enabled=request.enabled,
            metadata=request.metadata,
        )
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskTemplateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_task_template_response(template, repository)


@router.get("/projects/{project_id}/task-templates", response_model=list[TaskTemplateResponse])
def list_project_task_templates(
    project_id: str,
    repository: RepositoryDep,
    enabled: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[TaskTemplateResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_task_template_response(template, repository)
        for template in repository.list_task_templates(
            project_id=project_id,
            enabled=enabled,
            limit=limit,
        )
    ]


@router.get("/task-templates/{template_id}", response_model=TaskTemplateResponse)
def get_task_template(template_id: str, repository: RepositoryDep) -> TaskTemplateResponse:
    template = repository.get_task_template(template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task template not found")
    return to_task_template_response(template, repository)


@router.patch("/task-templates/{template_id}", response_model=TaskTemplateResponse)
def update_task_template(
    template_id: str,
    request: UpdateTaskTemplateRequest,
    repository: RepositoryDep,
) -> TaskTemplateResponse:
    try:
        pipeline_steps = (
            [step.model_dump() for step in request.pipeline.steps]
            if request.pipeline is not None
            else None
        )
        template = repository.update_task_template(
            template_id,
            name=request.name,
            description=request.description,
            enabled=request.enabled,
            workflow_id=request.workflow_id,
            workflow_version=request.workflow_version,
            pipeline_steps=pipeline_steps,
            title_template=request.title_template,
            metadata=request.metadata,
            replace_workflow=request.workflow_id is not None or request.workflow_version is not None,
            replace_pipeline=request.pipeline is not None,
            replace_description="description" in request.model_fields_set,
            replace_metadata="metadata" in request.model_fields_set,
        )
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskTemplateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task template not found")
    return to_task_template_response(template, repository)


@router.delete("/task-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task_template(template_id: str, repository: RepositoryDep) -> Response:
    if not repository.delete_task_template(template_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task template not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/task-templates/{template_id}/tasks", response_model=CreateTaskFromTemplateResponse)
async def create_task_from_template(
    template_id: str,
    request: CreateTaskFromTemplateRequest,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    response: Response,
) -> CreateTaskFromTemplateResponse:
    try:
        result = await create_and_start_task_from_template(
            template_id=template_id,
            description=request.description,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
        )
    except TaskTemplateNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskTemplateDisabledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if result.start_error is not None:
        response.status_code = status.HTTP_202_ACCEPTED
    return CreateTaskFromTemplateResponse(
        template_id=result.template.id,
        task=to_task_response(result.task),
        start=TemplateTaskStartResponse(
            task_id=result.task.id,
            workflow_id=result.start_workflow_id,
            workflow_run_id=result.start_workflow_run_id,
            status=result.start_status if result.start is not None else TEMPLATE_TASK_START_RETRY_LATER,
            error=result.start_error,
        ),
    )


@router.get("/project-agents/observability", response_model=ProjectAgentObservabilityResponse)
def get_project_agents_observability(
    repository: RepositoryDep,
    settings: SettingsDep,
) -> ProjectAgentObservabilityResponse:
    return project_agent_observability_response(repository=repository, settings=settings)


@router.get("/projects/{project_id}/project-agent-observability", response_model=ProjectAgentObservabilityResponse)
def get_project_agent_observability(
    project_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
) -> ProjectAgentObservabilityResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project_agent_observability_response(
        repository=repository,
        settings=settings,
        project_id=project_id,
    )


@router.post(
    "/projects/{project_id}/agent",
    response_model=ProjectAgentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_project_agent(
    project_id: str,
    request: CreateProjectAgentRequest,
    repository: RepositoryDep,
) -> ProjectAgentResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    try:
        agent = repository.create_project_agent(
            project_id=project_id,
            mode=request.mode,
            enabled=request.enabled,
            max_concurrent_tasks=request.max_concurrent_tasks,
            daily_budget=request.daily_budget,
            next_wakeup_at=request.next_wakeup_at,
            settings=normalize_project_agent_settings(request.settings),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_project_agent_response(agent)


@router.get("/projects/{project_id}/agent", response_model=ProjectAgentResponse)
def get_project_agent(project_id: str, repository: RepositoryDep) -> ProjectAgentResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    agent = repository.get_project_agent_for_project(project_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project agent not found")
    return to_project_agent_response(agent)


@router.patch("/projects/{project_id}/agent", response_model=ProjectAgentResponse)
async def update_project_agent(
    project_id: str,
    request: UpdateProjectAgentRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> ProjectAgentResponse:
    agent = repository.get_project_agent_for_project(project_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project agent not found")
    updated = repository.update_project_agent(
        agent.id,
        mode=request.mode,
        enabled=request.enabled,
        max_concurrent_tasks=request.max_concurrent_tasks,
        daily_budget=request.daily_budget,
        next_wakeup_at=request.next_wakeup_at,
        state=request.state,
        settings=normalize_project_agent_settings(request.settings),
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project agent not found")
    await _signal_project_agent_for_project(
        project_id=project_id,
        repository=repository,
        temporal_client=temporal_client,
        project_agent_id=updated.id,
        trigger={
            "type": "config",
            "source": "project_agent_update",
            "changed": project_agent_update_changed_fields(request),
        },
    )
    return to_project_agent_response(updated)


@router.post("/projects/{project_id}/agent/start", response_model=StartProjectAgentResponse)
async def start_project_agent(
    project_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> StartProjectAgentResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    agent = repository.get_project_agent_for_project(project_id)
    if agent is None:
        agent = repository.create_project_agent(project_id=project_id)
    try:
        result = await ensure_project_agent_workflow(
            project_agent_id=agent.id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
        )
    except ProjectAgentStartNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ProjectAgentStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return StartProjectAgentResponse(**result.__dict__)


@router.post("/projects/{project_id}/agent/wake", response_model=SignalProjectAgentResponse)
async def wake_project_agent(
    project_id: str,
    request: SignalProjectAgentRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> SignalProjectAgentResponse:
    agent = repository.get_project_agent_for_project(project_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project agent not found")
    try:
        workflow_id = await signal_project_agent_workflow(
            project_agent_id=agent.id,
            trigger=request.trigger,
            temporal_client=temporal_client,
        )
    except ProjectAgentStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return SignalProjectAgentResponse(
        project_agent_id=agent.id,
        workflow_id=workflow_id,
        status="SIGNALED",
    )


@router.get("/projects/{project_id}/agent/runs", response_model=list[ProjectAgentRunResponse])
def list_project_agent_runs(
    project_id: str,
    repository: RepositoryDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ProjectAgentRunResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_project_agent_run_response(run)
        for run in repository.list_project_agent_runs(project_id=project_id, limit=limit)
    ]


@router.get("/projects/{project_id}/agent/state", response_model=list[ProjectStateResponse])
def list_project_agent_state(
    project_id: str,
    repository: RepositoryDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[ProjectStateResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_project_state_response(state_record)
        for state_record in repository.list_project_state(project_id=project_id, limit=limit)
    ]


@router.get("/projects/{project_id}/approval-requests", response_model=list[ApprovalRequestResponse])
def list_project_approval_requests(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ApprovalRequestResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_approval_request_response(approval_request)
        for approval_request in repository.list_approval_requests(
            project_id=project_id,
            status=status_filter,
            limit=limit,
        )
    ]


HUMAN_PARTICIPATION_HANDLED_STATUSES = {
    APPROVAL_STATUS_APPROVED,
    APPROVAL_STATUS_CHANGES_REQUESTED,
    APPROVAL_STATUS_REJECTED,
    APPROVAL_STATUS_EXPIRED,
}
HUMAN_PARTICIPATION_STATUSES = HUMAN_PARTICIPATION_HANDLED_STATUSES | {APPROVAL_STATUS_PENDING}


@router.get("/projects/{project_id}/human-participation", response_model=HumanParticipationResponse)
def list_project_human_participation(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
) -> HumanParticipationResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    normalized_status = (status_filter or "ALL").upper()
    if normalized_status == "ALL":
        approval_status = None
    elif normalized_status == "HANDLED":
        approval_status = None
    elif normalized_status in HUMAN_PARTICIPATION_STATUSES:
        approval_status = normalized_status
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported human participation status")

    approvals = repository.list_human_gate_approval_requests(
        project_id=project_id,
        status=approval_status,
        limit=limit,
    )
    if normalized_status == "HANDLED":
        approvals = [approval for approval in approvals if approval.status in HUMAN_PARTICIPATION_HANDLED_STATUSES]

    counts = {approval_status: 0 for approval_status in sorted(HUMAN_PARTICIPATION_STATUSES)}
    items = []
    for approval in approvals:
        counts[approval.status] = counts.get(approval.status, 0) + 1
        if approval.task_id is None:
            continue
        task = repository.get_task(approval.task_id)
        if task is None:
            continue
        items.append(
            HumanParticipationItemResponse(
                task=to_task_summary(task),
                human_gate=to_approval_request_response(approval),
            )
        )
    counts["TOTAL"] = sum(counts.values())
    return HumanParticipationResponse(items=items, counts=counts)


@router.get("/approval-requests/{approval_request_id}", response_model=ApprovalRequestResponse)
def get_approval_request(approval_request_id: str, repository: RepositoryDep) -> ApprovalRequestResponse:
    approval_request = repository.get_approval_request(approval_request_id)
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    return to_approval_request_response(approval_request)


async def _signal_project_agent_for_project(
    *,
    project_id: str,
    repository: TaskRepository,
    temporal_client: object,
    trigger: dict[str, Any],
    project_agent_id: str | None = None,
) -> tuple[str | None, str]:
    if project_agent_id is None:
        agent = repository.get_project_agent_for_project(project_id)
        project_agent_id = agent.id if agent else None
    if project_agent_id is None:
        return None, "SKIPPED"
    try:
        workflow_id = await signal_project_agent_workflow(
            project_agent_id=project_agent_id,
            trigger=trigger,
            temporal_client=temporal_client,
        )
    except ProjectAgentStartTemporalError:
        return None, "FAILED"
    return workflow_id, "SIGNALED"


async def _signal_task_workflow_after_human_gate_decision(
    approval_request,
    temporal_client: object,
) -> tuple[str | None, str]:
    metadata = approval_request.metadata or {}
    if metadata.get("kind") != "HUMAN_GATE":
        return None, "SKIPPED"
    if not approval_request.task_id:
        return None, "SKIPPED"
    workflow_id = approval_request.workflow_id or f"task-{approval_request.task_id}"
    get_handle = getattr(temporal_client, "get_workflow_handle", None)
    if get_handle is None:
        return workflow_id, "FAILED"
    handle = get_handle(workflow_id)
    signal = getattr(handle, "signal", None)
    if signal is None:
        return workflow_id, "FAILED"
    await signal(
        TaskWorkflow.submit_human_gate_decision,
        {
            "type": "human_gate_decision",
            "approval_request_id": approval_request.id,
            "task_id": approval_request.task_id,
            "workflow_run_id": approval_request.workflow_run_id,
            "action": approval_request.status,
            "reason": approval_request.decision_reason,
            "decided_by": approval_request.approved_by,
        },
    )
    return workflow_id, "SIGNALED"


async def _wake_after_approval_decision(
    approval_request,
    repository: TaskRepository,
    temporal_client: object,
) -> tuple[str | None, str]:
    if (approval_request.metadata or {}).get("kind") == "HUMAN_GATE":
        return await _signal_task_workflow_after_human_gate_decision(
            approval_request,
            temporal_client,
        )
    return await _wake_project_agent_after_approval(
        approval_request,
        repository,
        temporal_client,
    )


async def _wake_project_agent_after_approval(
    approval_request,
    repository: TaskRepository,
    temporal_client: object,
) -> tuple[str | None, str]:
    return await _signal_project_agent_for_project(
        project_id=approval_request.project_id,
        repository=repository,
        temporal_client=temporal_client,
        project_agent_id=approval_request.project_agent_id,
        trigger={
            "type": "approval_decision",
            "approval_request_id": approval_request.id,
            "decision": approval_request.status,
        },
    )


@router.post("/approval-requests/{approval_request_id}/approve", response_model=ApprovalDecisionResponse)
async def approve_approval_request(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> ApprovalDecisionResponse:
    existing = repository.get_approval_request(approval_request_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if existing.status != APPROVAL_STATUS_PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval request is already decided")
    approval_request = repository.approve_approval_request(
        approval_request_id,
        approved_by=request.decided_by,
        reason=request.reason,
    )
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    workflow_id, wake_status = await _wake_after_approval_decision(
        approval_request,
        repository,
        temporal_client,
    )
    return ApprovalDecisionResponse(
        approval_request=to_approval_request_response(approval_request),
        project_agent_id=approval_request.project_agent_id,
        workflow_id=workflow_id,
        wake_status=wake_status,
    )


@router.post("/approval-requests/{approval_request_id}/request-changes", response_model=ApprovalDecisionResponse)
async def request_changes_approval_request(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> ApprovalDecisionResponse:
    existing = repository.get_approval_request(approval_request_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if existing.status != APPROVAL_STATUS_PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval request is already decided")
    approval_request = repository.request_changes_approval_request(
        approval_request_id,
        requested_by=request.decided_by,
        reason=request.reason,
    )
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    workflow_id, wake_status = await _wake_after_approval_decision(
        approval_request,
        repository,
        temporal_client,
    )
    return ApprovalDecisionResponse(
        approval_request=to_approval_request_response(approval_request),
        project_agent_id=approval_request.project_agent_id,
        workflow_id=workflow_id,
        wake_status=wake_status,
    )


@router.post("/approval-requests/{approval_request_id}/reject", response_model=ApprovalDecisionResponse)
async def reject_approval_request(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> ApprovalDecisionResponse:
    existing = repository.get_approval_request(approval_request_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if existing.status != APPROVAL_STATUS_PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval request is already decided")
    approval_request = repository.reject_approval_request(
        approval_request_id,
        rejected_by=request.decided_by,
        reason=request.reason,
    )
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    workflow_id, wake_status = await _wake_after_approval_decision(
        approval_request,
        repository,
        temporal_client,
    )
    return ApprovalDecisionResponse(
        approval_request=to_approval_request_response(approval_request),
        project_agent_id=approval_request.project_agent_id,
        workflow_id=workflow_id,
        wake_status=wake_status,
    )


def _require_human_gate_approval(approval_request_id: str, repository: TaskRepository):
    approval_request = repository.get_approval_request(approval_request_id)
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Human gate not found")
    if (approval_request.metadata or {}).get("kind") != "HUMAN_GATE":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Human gate not found")
    return approval_request


@router.post("/human-gates/{approval_request_id}/approve", response_model=ApprovalDecisionResponse)
async def approve_human_gate(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> ApprovalDecisionResponse:
    _require_human_gate_approval(approval_request_id, repository)
    return await approve_approval_request(
        approval_request_id,
        request,
        repository,
        temporal_client,
    )


@router.post("/human-gates/{approval_request_id}/request-changes", response_model=ApprovalDecisionResponse)
async def request_changes_human_gate(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> ApprovalDecisionResponse:
    _require_human_gate_approval(approval_request_id, repository)
    return await request_changes_approval_request(
        approval_request_id,
        request,
        repository,
        temporal_client,
    )


@router.post("/human-gates/{approval_request_id}/reject", response_model=ApprovalDecisionResponse)
async def reject_human_gate(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> ApprovalDecisionResponse:
    _require_human_gate_approval(approval_request_id, repository)
    return await reject_approval_request(
        approval_request_id,
        request,
        repository,
        temporal_client,
    )


@router.post(
    "/projects/{project_id}/backlog-items",
    response_model=BacklogItemResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_backlog_item(
    project_id: str,
    request: CreateBacklogItemRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> BacklogItemResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    try:
        item = repository.create_backlog_item(
            project_id=project_id,
            title=request.title,
            description=request.description,
            source_type=request.source_type,
            source_id=request.source_id,
            priority=request.priority,
            risk_level=request.risk_level,
            idempotency_key=request.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await _signal_project_agent_for_project(
        project_id=project_id,
        repository=repository,
        temporal_client=temporal_client,
        trigger={
            "type": "backlog_created",
            "backlog_item_id": item.id,
            "source_type": item.source_type,
            "source_id": item.source_id,
        },
    )
    return to_backlog_item_response(item)


@router.get("/projects/{project_id}/backlog-items", response_model=list[BacklogItemResponse])
def list_project_backlog_items(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[BacklogItemResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_backlog_item_response(item)
        for item in repository.list_backlog_items(
            project_id=project_id,
            status=status_filter,
            limit=limit,
        )
    ]


@router.get("/backlog-items/{backlog_item_id}", response_model=BacklogItemResponse)
def get_backlog_item(backlog_item_id: str, repository: RepositoryDep) -> BacklogItemResponse:
    item = repository.get_backlog_item(backlog_item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backlog item not found")
    return to_backlog_item_response(item)


@router.post("/projects/{project_id}/scheduler/run", response_model=RunSchedulerResponse)
async def run_project_scheduler_once(
    project_id: str,
    request: RunSchedulerRequest,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> RunSchedulerResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    result = await run_backlog_scheduler_once(
        project_id=project_id,
        repository=repository,
        settings=settings,
        temporal_client=temporal_client,
        limit=request.limit,
    )
    return RunSchedulerResponse(
        project_id=result.project_id,
        claimed=result.claimed,
        started=result.started,
        skipped=result.skipped,
        failed=result.failed,
        items=[to_backlog_item_response(item.backlog_item) for item in result.items],
    )


@router.post(
    "/projects/{project_id}/automation-rules",
    response_model=AutomationRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_automation_rule(
    project_id: str,
    request: CreateAutomationRuleRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> AutomationRuleResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    try:
        rule = repository.create_automation_rule(
            project_id=project_id,
            name=request.name,
            source_type=request.source_type,
            enabled=request.enabled,
            default_priority=request.default_priority,
            default_risk_level=request.default_risk_level,
            payload=request.payload,
            mode=request.mode,
            paused_until=request.paused_until,
            pause_reason=request.pause_reason,
            cooldown_until=request.cooldown_until,
            policy=request.policy,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await _signal_project_agent_for_project(
        project_id=project_id,
        repository=repository,
        temporal_client=temporal_client,
        trigger={"type": "automation_rule_changed", "action": "created", "rule_id": rule.id},
    )
    return to_automation_rule_response(rule)


@router.get("/projects/{project_id}/automation-decisions", response_model=list[AutomationDecisionResponse])
def list_project_automation_decisions(
    project_id: str,
    repository: RepositoryDep,
    project_agent_run_id: Annotated[str | None, Query()] = None,
    backlog_item_id: Annotated[str | None, Query()] = None,
    rule_id: Annotated[str | None, Query()] = None,
    mode: Annotated[str | None, Query()] = None,
    decision: Annotated[str | None, Query()] = None,
    would_run: Annotated[bool | None, Query()] = None,
    execution_status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AutomationDecisionResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_automation_decision_response(record)
        for record in repository.list_automation_decisions(
            project_id=project_id,
            project_agent_run_id=project_agent_run_id,
            backlog_item_id=backlog_item_id,
            rule_id=rule_id,
            mode=mode,
            decision=decision,
            would_run=would_run,
            execution_status=execution_status,
            limit=limit,
        )
    ]


@router.post(
    "/projects/{project_id}/automation-rules/{rule_id}/fire",
    response_model=SchedulerFiringResponse,
)
async def fire_project_automation_rule(
    project_id: str,
    rule_id: str,
    request: FireAutomationRuleRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
) -> SchedulerFiringResponse:
    rule = repository.get_automation_rule(rule_id)
    if rule is None or rule.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation rule not found")
    if not rule.enabled:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Automation rule is disabled")
    firing = repository.create_scheduler_firing(
        project_id=project_id,
        rule_id=rule_id,
        trigger_type=request.trigger_type,
        window_start=request.window_start,
    )
    payload = rule.payload or {}
    title = str(payload.get("title") or rule.name)
    description = str(payload.get("description") or f"Backlog item from automation rule: {rule.name}")
    source_id = str(payload.get("source_id") or rule.id)
    item = repository.create_backlog_item(
        project_id=project_id,
        title=title,
        description=description,
        source_type=rule.source_type,
        source_id=source_id,
        rule_id=rule.id,
        window_start=request.window_start,
        priority=rule.default_priority,
        risk_level=rule.default_risk_level,
    )
    firing = repository.update_scheduler_firing(
        firing.id,
        status=SCHEDULER_FIRING_SUCCEEDED,
        backlog_item_id=item.id,
        completed=True,
    ) or firing
    await _signal_project_agent_for_project(
        project_id=project_id,
        repository=repository,
        temporal_client=temporal_client,
        trigger={
            "type": "automation_rule_fired",
            "rule_id": rule.id,
            "backlog_item_id": item.id,
            "scheduler_firing_id": firing.id,
        },
    )
    return to_scheduler_firing_response(firing, item)


@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_task(
    project_id: str,
    request: CreateTaskRequest,
    http_request: Request,
    repository: RepositoryDep,
    settings: SettingsDep,
) -> TaskResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    try:
        pipeline_steps = (
            [step.model_dump() for step in request.pipeline.steps]
            if request.pipeline is not None
            else None
        )
        task = repository.create_task(
            request.title,
            request.description,
            project_id=project_id,
            workflow_id=request.workflow_id,
            workflow_version=request.workflow_version,
            pipeline_steps=pipeline_steps,
        )
    except WorkflowDefinitionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if request.auto_start:
        temporal_client = await resolve_temporal_client_for_ready(http_request)
        try:
            await start_existing_task_workflow(
                task_id=task.id,
                repository=repository,
                settings=settings,
                temporal_client=temporal_client,
            )
        except TaskStartNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except TaskStartConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except TaskStartTemporalError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        task = repository.get_task(task.id) or task
    return to_task_response(task)


@router.get("/projects/{project_id}/tasks", response_model=list[TaskSummary])
def list_project_tasks(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    work_item_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[TaskSummary]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    if work_item_id is not None:
        ensure_project_work_item(repository, project_id, work_item_id)
    tasks = repository.list_tasks(
        project_id=project_id,
        status=status_filter,
        work_item_id=work_item_id,
        limit=limit,
    )
    parallel_statuses = repository.task_parallel_statuses([task.id for task in tasks])
    return [to_task_summary(task, parallel_statuses.get(task.id)) for task in tasks]


@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(request: CreateTaskRequest, repository: RepositoryDep) -> TaskResponse:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Task creation requires a project. Use /projects/{project_id}/tasks.",
    )


@router.get("/tasks", response_model=list[TaskSummary])
def list_tasks(
    repository: RepositoryDep,
    project_id: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    work_item_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[TaskSummary]:
    if project_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Task listing requires project_id. Use /projects/{project_id}/tasks.",
        )
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    if work_item_id is not None:
        ensure_project_work_item(repository, project_id, work_item_id)
    tasks = repository.list_tasks(
        project_id=project_id,
        status=status_filter,
        work_item_id=work_item_id,
        limit=limit,
    )
    parallel_statuses = repository.task_parallel_statuses([task.id for task in tasks])
    return [to_task_summary(task, parallel_statuses.get(task.id)) for task in tasks]


@router.get("/resource-locks/active", response_model=list[ResourceLockResponse])
def list_global_active_resource_locks(
    repository: RepositoryDep,
    resource_key_prefix: Annotated[str | None, Query(alias="resourceKeyPrefix")] = None,
    holder_type: Annotated[str | None, Query(alias="holderType")] = None,
    task_id: Annotated[str | None, Query(alias="taskId")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ResourceLockResponse]:
    return [
        to_resource_lock_response(lock)
        for lock in repository.list_active_resource_locks(
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
        )
    ]


@router.get("/projects/{project_id}/resource-locks", response_model=list[ResourceLockResponse])
def list_project_resource_locks(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    resource_key_prefix: Annotated[str | None, Query(alias="resourceKeyPrefix")] = None,
    holder_type: Annotated[str | None, Query(alias="holderType")] = None,
    task_id: Annotated[str | None, Query(alias="taskId")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ResourceLockResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_resource_lock_response(lock)
        for lock in repository.list_resource_locks(
            project_id=project_id,
            status=status_filter,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
        )
    ]


@router.get("/projects/{project_id}/resource-locks/active", response_model=list[ResourceLockResponse])
def list_project_active_resource_locks(
    project_id: str,
    repository: RepositoryDep,
    resource_key_prefix: Annotated[str | None, Query(alias="resourceKeyPrefix")] = None,
    holder_type: Annotated[str | None, Query(alias="holderType")] = None,
    task_id: Annotated[str | None, Query(alias="taskId")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ResourceLockResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_resource_lock_response(lock)
        for lock in repository.list_active_resource_locks(
            project_id=project_id,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
        )
    ]


@router.get("/projects/{project_id}/resource-locks/timeline", response_model=list[ResourceLockResponse])
def list_project_resource_lock_timeline(
    project_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    resource_key_prefix: Annotated[str | None, Query(alias="resourceKeyPrefix")] = None,
    holder_type: Annotated[str | None, Query(alias="holderType")] = None,
    task_id: Annotated[str | None, Query(alias="taskId")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ResourceLockResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_resource_lock_response(lock)
        for lock in repository.list_resource_locks(
            project_id=project_id,
            status=status_filter,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
            newest_first=True,
        )
    ]


@router.get("/projects/{project_id}/resource-locks/stale", response_model=list[ResourceLockResponse])
def list_project_stale_resource_locks(
    project_id: str,
    repository: RepositoryDep,
    resource_key_prefix: Annotated[str | None, Query(alias="resourceKeyPrefix")] = None,
    holder_type: Annotated[str | None, Query(alias="holderType")] = None,
    task_id: Annotated[str | None, Query(alias="taskId")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ResourceLockResponse]:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [
        to_resource_lock_response(lock)
        for lock in repository.list_stale_resource_locks(
            project_id=project_id,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
        )
    ]


@router.get("/tasks/{task_id}/blockers", response_model=list[TaskBlockerResponse])
def list_task_blockers(task_id: str, repository: RepositoryDep) -> list[TaskBlockerResponse]:
    detail = repository.get_task_detail(task_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task_blockers_from_detail(repository, detail)


@router.get("/tasks/{task_id}/human-gates", response_model=list[ApprovalRequestResponse])
def list_task_human_gates(
    task_id: str,
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ApprovalRequestResponse]:
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return [
        to_approval_request_response(approval_request)
        for approval_request in repository.list_approval_requests(
            task_id=task_id,
            status=status_filter,
            limit=limit,
        )
        if (approval_request.metadata or {}).get("kind") == "HUMAN_GATE"
    ]


@router.get("/tasks/{task_id}/delivery-report", response_model=ArtifactResponse)
def get_task_delivery_report(task_id: str, repository: RepositoryDep) -> ArtifactResponse:
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    artifact = repository.get_latest_artifact_for_task(task_id, "DELIVERY_REPORT")
    if artifact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delivery report not found")
    return ArtifactResponse(**artifact.__dict__)


@router.get("/tasks/{task_id}/events")
async def stream_task_events(
    task_id: str,
    request: Request,
    repository: RepositoryDep,
    service: TaskEventStreamServiceDep,
    last_event_id: int | None = Query(default=None),
):
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    header_last_event_id = request.headers.get("last-event-id")
    if last_event_id is None and header_last_event_id:
        try:
            last_event_id = int(header_last_event_id)
        except ValueError:
            last_event_id = None
    return StreamingResponse(
        service.stream_events(repository, task_id, last_event_id=last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/tasks/{task_id}", response_model=TaskDetailResponse)
def get_task(
    task_id: str,
    repository: RepositoryDep,
    include_delivery_report_payload: bool = True,
) -> TaskDetailResponse:
    detail = repository.get_task_detail(task_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    artifacts = [
        ArtifactResponse(
            **{
                **artifact.__dict__,
                "payload": {}
                if artifact.type == "DELIVERY_REPORT" and not include_delivery_report_payload
                else artifact.payload,
            }
        )
        for artifact in detail.artifacts
    ]
    work_items = []
    for link in repository.list_materialized_task_links_for_task(task_id):
        work_item = repository.get_work_item(link.work_item_id)
        if work_item is None:
            continue
        work_items.append(to_task_work_item_membership_response(work_item, link))
    return TaskDetailResponse(
        task=to_task_response(detail.task),
        events=[TaskEventResponse(**event.__dict__) for event in detail.events],
        artifacts=artifacts,
        pipeline_steps=[to_task_pipeline_step_response(step) for step in detail.pipeline_steps],
        workflow_runs=[to_workflow_run_response(run) for run in detail.workflow_runs],
        workflow_node_runs=[
            to_workflow_node_run_response(node_run) for node_run in detail.workflow_node_runs
        ],
        work_items=work_items,
        active_locks=[to_resource_lock_response(lock) for lock in repository.list_active_resource_locks_for_task(task_id)],
        resource_lock_blocking=resource_lock_blocking_from_task_detail(detail),
    )


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: str, repository: RepositoryDep) -> Response:
    try:
        repository.delete_task(task_id)
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskDeleteConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/tasks/delete", response_model=BatchDeleteTasksResponse)
def batch_delete_project_tasks(
    project_id: str,
    request: BatchDeleteTasksRequest,
    repository: RepositoryDep,
) -> BatchDeleteTasksResponse:
    project = repository.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    requested_task_ids = list(dict.fromkeys(request.task_ids))
    deleted_task_ids: list[str] = []
    failed: list[BatchDeleteTaskFailureResponse] = []

    for task_id in requested_task_ids:
        task = repository.get_task(task_id)
        if task is None:
            failed.append(
                BatchDeleteTaskFailureResponse(
                    taskId=task_id,
                    code="not_found",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message="Task not found",
                )
            )
            continue
        if task.project_id != project_id:
            failed.append(
                BatchDeleteTaskFailureResponse(
                    taskId=task_id,
                    code="not_in_project",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message="Task not found in project",
                )
            )
            continue
        try:
            repository.delete_task(task_id)
        except TaskNotFoundError as exc:
            failed.append(
                BatchDeleteTaskFailureResponse(
                    taskId=task_id,
                    code="not_found",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message=str(exc),
                )
            )
        except TaskDeleteConflictError as exc:
            failed.append(
                BatchDeleteTaskFailureResponse(
                    taskId=task_id,
                    code="conflict",
                    statusCode=status.HTTP_409_CONFLICT,
                    message=str(exc),
                )
            )
        else:
            deleted_task_ids.append(task_id)

    return BatchDeleteTasksResponse(
        projectId=project_id,
        requestedTaskIds=requested_task_ids,
        deletedTaskIds=deleted_task_ids,
        failed=failed,
        counts=BatchDeleteTasksCountsResponse(
            requested=len(requested_task_ids),
            deleted=len(deleted_task_ids),
            failed=len(failed),
        ),
    )


@router.post("/projects/{project_id}/tasks/start", response_model=BatchStartTasksResponse)
async def batch_start_project_tasks(
    project_id: str,
    request: BatchStartTasksRequest,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> BatchStartTasksResponse:
    project = repository.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    requested_task_ids = list(dict.fromkeys(request.task_ids))
    started: list[StartTaskResponse] = []
    failed: list[BatchStartTaskFailureResponse] = []

    for task_id in requested_task_ids:
        task = repository.get_task(task_id)
        if task is None:
            failed.append(
                BatchStartTaskFailureResponse(
                    taskId=task_id,
                    code="not_found",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message="Task not found",
                )
            )
            continue
        if task.project_id != project_id:
            failed.append(
                BatchStartTaskFailureResponse(
                    taskId=task_id,
                    code="not_in_project",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message="Task not found in project",
                )
            )
            continue
        if request.dry_run:
            if task.status not in STARTABLE_STATUSES or task.workflow_id:
                failed.append(
                    BatchStartTaskFailureResponse(
                        taskId=task_id,
                        code="conflict",
                        statusCode=status.HTTP_409_CONFLICT,
                        message="Task is already started",
                    )
                )
            elif repository.list_unsatisfied_task_dependencies(task_id):
                failed.append(
                    BatchStartTaskFailureResponse(
                        taskId=task_id,
                        code="conflict",
                        statusCode=status.HTTP_409_CONFLICT,
                        message="Task dependencies are not satisfied",
                    )
                )
            elif repository.is_materialized_task_blocked_by_spec_freeze(task_id):
                failed.append(
                    BatchStartTaskFailureResponse(
                        taskId=task_id,
                        code="conflict",
                        statusCode=status.HTTP_409_CONFLICT,
                        message="Spec Freeze is not approved",
                    )
                )
            else:
                started.append(
                    StartTaskResponse(
                        task_id=task.id,
                        workflow_id=f"task-{task.id}",
                        status=task.status,
                    )
                )
            continue
        try:
            result = await start_existing_task_workflow(
                task_id=task_id,
                repository=repository,
                settings=settings,
                temporal_client=temporal_client,
            )
        except TaskStartNotFoundError as exc:
            failed.append(
                BatchStartTaskFailureResponse(
                    taskId=task_id,
                    code="not_found",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message=str(exc),
                )
            )
        except TaskStartConflictError as exc:
            failed.append(
                BatchStartTaskFailureResponse(
                    taskId=task_id,
                    code="conflict",
                    statusCode=status.HTTP_409_CONFLICT,
                    message=str(exc),
                )
            )
        except TaskStartTemporalError as exc:
            failed.append(
                BatchStartTaskFailureResponse(
                    taskId=task_id,
                    code="temporal_error",
                    statusCode=status.HTTP_503_SERVICE_UNAVAILABLE,
                    message=str(exc),
                )
            )
        else:
            started.append(
                StartTaskResponse(
                    task_id=result.task_id,
                    workflow_id=result.workflow_id,
                    status=result.status,
                )
            )

    started_task_ids = [item.task_id for item in started]
    return BatchStartTasksResponse(
        projectId=project_id,
        requestedTaskIds=requested_task_ids,
        startedTaskIds=started_task_ids,
        started=started,
        failed=failed,
        counts=BatchStartTasksCountsResponse(
            requested=len(requested_task_ids),
            started=len(started),
            failed=len(failed),
        ),
        dryRun=request.dry_run,
    )


@router.post("/tasks/{task_id}/start", response_model=StartTaskResponse)
async def start_task(
    task_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> StartTaskResponse:
    try:
        result = await start_existing_task_workflow(
            task_id=task_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
        )
    except TaskStartNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskStartConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TaskStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return StartTaskResponse(
        task_id=result.task_id,
        workflow_id=result.workflow_id,
        status=result.status,
    )


@router.post("/tasks/{task_id}/recover-start", response_model=RecoveryOperationResponse)
async def recover_task_start_endpoint(
    task_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
    request: Annotated[RecoveryOperationRequest | None, Body()] = None,
) -> RecoveryOperationResponse:
    request = request or RecoveryOperationRequest()
    try:
        result = await recover_task_start(
            task_id=task_id,
            reason=request.reason,
            dry_run=request.dry_run,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
        )
    except TaskStartNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TaskStartConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TaskStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return to_recovery_operation_response(result)


@router.post("/tasks/{task_id}/cancel", response_model=CancelTaskResponse)
async def cancel_task(
    task_id: str,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
    request: Annotated[CancelTaskRequest | None, Body()] = None,
) -> CancelTaskResponse:
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    if task.status not in TASK_CANCELLABLE_STATUSES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Task is not cancellable")
    latest_workflow_run = repository.get_latest_workflow_run_for_task(task_id)
    workflow_id = task.workflow_id or (latest_workflow_run.temporal_workflow_id if latest_workflow_run else None)
    if not workflow_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Task has no active workflow to cancel")

    try:
        handle = temporal_client.get_workflow_handle(workflow_id)
        cancel = getattr(handle, "cancel", None)
        if cancel is not None:
            result = cancel()
            if isawaitable(result):
                await result
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to cancel Temporal workflow: {exc}",
        ) from exc

    reason = (request.reason if request else None) or "cancelled by api"
    updated = repository.cancel_task(task_id, reason=reason, source="api") or task
    return CancelTaskResponse(
        task_id=updated.id,
        workflow_id=updated.workflow_id,
        workflow_run_id=updated.workflow_run_id,
        status=updated.status,
    )

import re
from dataclasses import asdict
from datetime import UTC, datetime
from inspect import isawaitable
from pathlib import Path, PurePath
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import ValidationError

from app.api.auth import (
    PROJECT_ROLE_MAINTAINER,
    PROJECT_ROLE_REVIEWER,
    PROJECT_ROLE_VIEWER,
    AuthenticatedUser,
    audit_event,
    authenticate_request,
    require_project_role,
    require_system_admin,
)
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
    BatchDeleteWorkItemFailureResponse,
    BatchDeleteWorkItemsCountsResponse,
    BatchDeleteWorkItemsRequest,
    BatchDeleteWorkItemsResponse,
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
    RecoveryOperationRequest,
    RecoveryOperationResponse,
    RejectWorkItemPlanRequest,
    RepairWorkPackageResponse,
    RepairWorkPackageRetryRequest,
    ReparallelizeWorkItemPlanRequest,
    ReparallelizeWorkItemPlanResponse,
    ResourceLockResponse,
    RunSchedulerRequest,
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
    TaskBlockerResponse,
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
    WorkItemPlanGenerationAttemptResponse,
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
    WorkItemDeleteConflictError,
    WorkItemMaterializationNotImplementedError,
    WorkItemNotFoundError,
    WorkItemPlanConflictError,
    WorkItemPlanNotFoundError,
    derive_work_item_plan_generation_status,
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
    resolve_runtime_limits,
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
from app.services.work_item_plan_execution_starter import (
    WorkItemPlanExecutionStartTemporalError,
    start_work_item_plan_execution_workflow,
)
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
UI_INDEX_PATH = Path(__file__).resolve().parents[1] / "static" / "ui" / "index.html"


_work_item_plan_generation_service = WorkItemPlanGenerationService()
_task_event_stream_service = TaskEventStreamService()


SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_repository(settings: SettingsDep) -> TaskRepository:
    return TaskRepository(settings.sqlite_path, settings=settings)


RepositoryDep = Annotated[TaskRepository, Depends(get_repository)]


def get_current_user(
    request: Request,
    settings: SettingsDep,
    repository: RepositoryDep,
) -> AuthenticatedUser:
    return authenticate_request(request, settings, repository)


CurrentUserDep = Annotated[AuthenticatedUser, Depends(get_current_user)]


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


def to_work_item_plan_generation_attempt_response(attempt) -> WorkItemPlanGenerationAttemptResponse:
    return WorkItemPlanGenerationAttemptResponse(**attempt.__dict__)


def to_planning_approval_record_response(record) -> PlanningApprovalRecordResponse:
    return PlanningApprovalRecordResponse(**record.__dict__)


def to_work_item_plan_detail_response(
    detail,
    *,
    generation_status=None,
) -> WorkItemPlanDetailResponse:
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
        generation_status=asdict(generation_status) if generation_status is not None else None,
    )


def to_work_item_plan_detail_response_with_status(
    repository: TaskRepository,
    detail,
) -> WorkItemPlanDetailResponse:
    traces = repository.list_planning_agent_run_traces(
        work_item_id=detail.work_item.id,
        plan_id=detail.plan.id,
    )
    approval_records = repository.list_planning_approval_records(
        detail.work_item.id,
        detail.plan.id,
    )
    generation_status = derive_work_item_plan_generation_status(
        detail.plan,
        traces,
        approval_records=approval_records,
        human_gate_mode=repository._planning_human_gate_mode(),
    )
    return to_work_item_plan_detail_response(
        detail,
        generation_status=generation_status,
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
    selected_task_ids: list[str] | None = None,
):
    try:
        return await start_work_item_plan_execution_workflow(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            mode=mode,
            failure_policy=failure_policy,
            max_parallel=max_parallel,
            force_restart=force_restart,
            selected_task_ids=selected_task_ids,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except WorkItemPlanExecutionStartTemporalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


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


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "alive"}


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/diagnostics/logs", response_model=list[DiagnosticLogSummary])
def list_diagnostics_logs(
    settings: SettingsDep,
    current_user: CurrentUserDep,
) -> list[DiagnosticLogSummary]:
    require_system_admin(current_user)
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
    current_user: CurrentUserDep,
    tail_chars: Annotated[int | None, Query(ge=1, le=_MAX_LOG_TAIL_CHARS)] = None,
) -> DiagnosticLogReadResponse:
    require_system_admin(current_user)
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
        from app.api import routes as public_routes

        public_routes.check_connection(settings.sqlite_path)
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
    return UI_INDEX_PATH.read_text(encoding="utf-8")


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
    repository: RepositoryDep,
    current_user: CurrentUserDep,
) -> RuntimeLimitsResponse:
    require_system_admin(current_user)
    try:
        _path, _exists, yaml_text = read_runtime_limits_text(settings)
        current, _errors = validate_runtime_limits_yaml(yaml_text)
        merged = (current or default_runtime_limits()).model_dump(mode="json")

        def merge_patch(target: dict, patch: dict) -> None:
            for key, value in patch.items():
                if isinstance(value, dict) and isinstance(target.get(key), dict):
                    merge_patch(target[key], value)
                else:
                    target[key] = value

        merge_patch(merged, request.model_dump(mode="json", exclude_unset=True))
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
    response = runtime_limits_response(settings)
    audit_event(
        repository,
        current_user,
        action="runtime_limits.update",
        target_type="runtime_limits",
        before={"yaml_bytes": len(yaml_text.encode("utf-8"))},
        after={"updated_fields": sorted(request.model_fields_set)},
    )
    return response


@router.get("/human-gate-policy", response_model=HumanGatePolicyConfigResponse)
def get_human_gate_policy(settings: SettingsDep) -> HumanGatePolicyConfigResponse:
    return human_gate_policy_config_response(settings)


@router.put("/human-gate-policy", response_model=HumanGatePolicyConfigResponse)
def update_human_gate_policy(
    request: UpdateHumanGatePolicyConfigRequest,
    settings: SettingsDep,
    repository: RepositoryDep,
    current_user: CurrentUserDep,
) -> HumanGatePolicyConfigResponse:
    require_system_admin(current_user)
    try:
        _path, _exists, before_text = read_human_gate_policy_config_text(settings)
        write_human_gate_policy_config(request.model_dump(mode="json"), settings)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    response = human_gate_policy_config_response(settings)
    audit_event(
        repository,
        current_user,
        action="human_gate_policy.update",
        target_type="human_gate_policy",
        before={"yaml_bytes": len(before_text.encode("utf-8"))},
        after={"updated": True},
    )
    return response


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
    repository: RepositoryDep,
    current_user: CurrentUserDep,
) -> BackendProfilesResponse:
    require_system_admin(current_user)
    try:
        _path, _exists, before_text = read_backend_profiles_text(settings)
        write_backend_profiles_text(request.yaml_text, settings)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    response = backend_profiles_response(settings)
    audit_event(
        repository,
        current_user,
        action="backend_profiles.update",
        target_type="backend_profiles",
        before={"yaml_bytes": len(before_text.encode("utf-8"))},
        after={"yaml_bytes": len(request.yaml_text.encode("utf-8"))},
    )
    return response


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
def create_project(
    request: CreateProjectRequest,
    repository: RepositoryDep,
    current_user: CurrentUserDep,
) -> ProjectResponse:
    project = repository.create_project(
        request.name,
        request.repo_path,
        request.description,
        request.default_branch,
        owner_user_id=current_user.id if current_user.authenticated else None,
    )
    audit_event(
        repository,
        current_user,
        action="project.create",
        target_type="project",
        target_id=project.id,
        project_id=project.id,
        after={"name": project.name, "repo_path": project.repo_path},
    )
    return to_project_response(project)


@router.get("/projects", response_model=list[ProjectResponse])
def list_projects(
    repository: RepositoryDep,
    _current_user: CurrentUserDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[ProjectResponse]:
    return [to_project_response(project) for project in repository.list_projects(limit=limit)]


@router.get("/projects/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: str,
    repository: RepositoryDep,
    current_user: CurrentUserDep,
) -> ProjectResponse:
    require_project_role(repository, current_user, project_id, PROJECT_ROLE_VIEWER)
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
    current_user: CurrentUserDep,
) -> WorkItemResponse:
    require_project_role(repository, current_user, project_id, PROJECT_ROLE_MAINTAINER)
    try:
        work_item = repository.create_work_item(
            project_id=project_id,
            title=request.title,
            description=request.description,
            source=request.source,
            requester=current_user.audit_display if current_user.authenticated else request.requester,
            metadata=request.metadata,
        )
    except WorkItemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    audit_event(
        repository,
        current_user,
        action="work_item.create",
        target_type="work_item",
        target_id=work_item.id,
        project_id=project_id,
        after={"title": work_item.title, "source": work_item.source},
    )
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


@router.post("/projects/{project_id}/work-items/delete", response_model=BatchDeleteWorkItemsResponse)
def batch_delete_project_work_items(
    project_id: str,
    request: BatchDeleteWorkItemsRequest,
    repository: RepositoryDep,
) -> BatchDeleteWorkItemsResponse:
    project = repository.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    requested_work_item_ids = list(dict.fromkeys(request.work_item_ids))
    deleted_work_item_ids: list[str] = []
    failed: list[BatchDeleteWorkItemFailureResponse] = []

    for work_item_id in requested_work_item_ids:
        work_item = repository.get_work_item(work_item_id)
        if work_item is None:
            failed.append(
                BatchDeleteWorkItemFailureResponse(
                    workItemId=work_item_id,
                    code="not_found",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message="Work item not found",
                )
            )
            continue
        if work_item.project_id != project_id:
            failed.append(
                BatchDeleteWorkItemFailureResponse(
                    workItemId=work_item_id,
                    code="not_in_project",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message="Work item not found in project",
                )
            )
            continue
        try:
            repository.delete_work_item(work_item_id)
        except WorkItemNotFoundError as exc:
            failed.append(
                BatchDeleteWorkItemFailureResponse(
                    workItemId=work_item_id,
                    code="not_found",
                    statusCode=status.HTTP_404_NOT_FOUND,
                    message=str(exc),
                )
            )
        except WorkItemDeleteConflictError as exc:
            failed.append(
                BatchDeleteWorkItemFailureResponse(
                    workItemId=work_item_id,
                    code="conflict",
                    statusCode=status.HTTP_409_CONFLICT,
                    message=str(exc),
                )
            )
        else:
            deleted_work_item_ids.append(work_item_id)

    return BatchDeleteWorkItemsResponse(
        projectId=project_id,
        requestedWorkItemIds=requested_work_item_ids,
        deletedWorkItemIds=deleted_work_item_ids,
        failed=failed,
        counts=BatchDeleteWorkItemsCountsResponse(
            requested=len(requested_work_item_ids),
            deleted=len(deleted_work_item_ids),
            failed=len(failed),
        ),
    )


@router.get("/projects/{project_id}/work-items/{work_item_id}", response_model=WorkItemResponse)
def get_project_work_item(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
) -> WorkItemResponse:
    return to_work_item_response(ensure_project_work_item(repository, project_id, work_item_id))


@router.delete("/projects/{project_id}/work-items/{work_item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_work_item(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
) -> Response:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        repository.delete_work_item(work_item_id)
    except WorkItemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemDeleteConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
            args=[project_id, work_item_id, plan_id, options],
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


@router.get("/execution-runs/{execution_run_id}/detail", response_model=ExecutionRunDetailResponse)
def get_execution_run_detail(
    execution_run_id: str,
    repository: RepositoryDep,
) -> ExecutionRunDetailResponse:
    execution = repository.get_work_item_plan_execution_run_by_id(execution_run_id)
    if execution is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution run not found")
    work_item = repository.get_work_item(execution.work_item_id)
    if work_item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution run not found")
    detail = build_execution_run_detail(
        project_id=work_item.project_id,
        work_item_id=execution.work_item_id,
        plan_id=execution.plan_id,
        repository=repository,
    )
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution run not found")
    return detail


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
    current_user: CurrentUserDep,
) -> WorkItemPlanDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    require_project_role(repository, current_user, project_id, PROJECT_ROLE_MAINTAINER)
    try:
        detail = repository.generate_work_item_plan(
            work_item_id,
            created_by=current_user.audit_display if current_user.authenticated else "claude_cli",
        )
    except WorkItemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work item not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    audit_event(
        repository,
        current_user,
        action="work_item_plan.generate",
        target_type="work_item",
        target_id=work_item_id,
        project_id=project_id,
        after={"plan_id": detail.plan.id},
    )
    return to_work_item_plan_detail_response_with_status(repository, detail)


@router.get(
    "/projects/{project_id}/work-items/{work_item_id}/plans/generation-attempts/latest",
    response_model=WorkItemPlanGenerationAttemptResponse | None,
)
def get_latest_project_work_item_plan_generation_attempt(
    project_id: str,
    work_item_id: str,
    repository: RepositoryDep,
) -> WorkItemPlanGenerationAttemptResponse | None:
    ensure_project_work_item(repository, project_id, work_item_id)
    attempt = repository.get_latest_work_item_plan_generation_attempt(work_item_id)
    if attempt is None:
        return None
    return to_work_item_plan_generation_attempt_response(attempt)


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
    current_user: CurrentUserDep,
) -> WorkItemPlanGenerationJobResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    require_project_role(repository, current_user, project_id, PROJECT_ROLE_MAINTAINER)

    def stream_url_factory(job_id: str) -> str:
        return str(
            request.url_for(
                "stream_project_work_item_plan_generation_job_events",
                project_id=project_id,
                work_item_id=work_item_id,
                job_id=job_id,
            )
        )

    planning_limits = resolve_runtime_limits(repository.settings).work_item_planning

    def worker_repository():
        return repository.__class__(
            repository.sqlite_path,
            settings=repository.settings,
            planning_human_gate_mode=repository._planning_human_gate_mode_override,
        )

    def runner(progress_callback, job_context):
        job_repository = worker_repository()
        detail = job_repository.generate_work_item_plan(
            work_item_id,
            created_by=current_user.audit_display if current_user.authenticated else "claude_cli",
            progress_callback=progress_callback,
            generation_job_id=job_context.job_id,
            budget=job_context.budget,
        )
        response = to_work_item_plan_detail_response_with_status(
            job_repository,
            detail,
        ).model_dump(mode="json")
        attempt = job_repository.get_work_item_plan_generation_attempt_by_job_id(
            job_context.job_id
        )
        return {
            "generation_outcome": attempt.outcome if attempt is not None else None,
            "detail": response,
        }

    def durable_finalizer(job_id: str, code: str, stage: str, reason: str) -> bool:
        return worker_repository().abort_work_item_plan_generation(
            job_id,
            code=code,
            stage=stage,
            reason=reason,
        )

    job = service.start_job(
        project_id=project_id,
        work_item_id=work_item_id,
        stream_url_factory=stream_url_factory,
        runner=runner,
        total_timeout_seconds=planning_limits.total_timeout_seconds,
        cleanup_allowance_seconds=(
            planning_limits.terminate_grace_seconds
            + planning_limits.kill_grace_seconds
            + planning_limits.pipe_drain_grace_seconds
        ),
        durable_finalizer=durable_finalizer,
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
    return to_work_item_plan_detail_response_with_status(repository, detail)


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
    current_user: CurrentUserDep,
    request: ApproveWorkItemPlanRequest | None = None,
) -> WorkItemPlanDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    require_project_role(repository, current_user, project_id, PROJECT_ROLE_REVIEWER)
    try:
        detail = repository.approve_work_item_plan(
            work_item_id,
            plan_id,
            approver=current_user.audit_display if current_user.authenticated else (request.decided_by if request else None),
            comment=request.comment if request else None,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    audit_event(
        repository,
        current_user,
        action="work_item_plan.approve",
        target_type="work_item_plan",
        target_id=plan_id,
        project_id=project_id,
        reason=request.comment if request else None,
    )
    return to_work_item_plan_detail_response_with_status(repository, detail)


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
    current_user: CurrentUserDep,
) -> WorkItemPlanDetailResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    require_project_role(repository, current_user, project_id, PROJECT_ROLE_REVIEWER)
    try:
        detail = repository.reject_work_item_plan(
            work_item_id,
            plan_id,
            reason=request.reason,
            approver=current_user.audit_display if current_user.authenticated else request.decided_by,
        )
    except WorkItemPlanNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    audit_event(
        repository,
        current_user,
        action="work_item_plan.reject",
        target_type="work_item_plan",
        target_id=plan_id,
        project_id=project_id,
        reason=request.reason,
    )
    return to_work_item_plan_detail_response_with_status(repository, detail)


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

    execution = None
    auto_start_error = None
    if request.auto_start:
        try:
            execution = await _start_work_item_plan_execution_workflow(
                project_id=project_id,
                work_item_id=work_item_id,
                plan_id=plan_id,
                repository=repository,
                settings=settings,
                temporal_client=temporal_client,
                mode=WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
                max_parallel=request.max_parallel,
                force_restart=False,
            )
        except WorkItemPlanNotFoundError as exc:
            auto_start_error = {"statusCode": status.HTTP_404_NOT_FOUND, "reason": str(exc)}
        except WorkItemPlanConflictError as exc:
            auto_start_error = {"statusCode": status.HTTP_409_CONFLICT, "reason": str(exc)}
        except HTTPException as exc:
            auto_start_error = {"statusCode": exc.status_code, "reason": str(exc.detail)}
        except ValueError as exc:
            auto_start_error = {"statusCode": status.HTTP_400_BAD_REQUEST, "reason": str(exc)}
    return to_materialize_work_item_plan_response(
        result,
        execution=execution,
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
            args=[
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
            ],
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
    request: Annotated[dict[str, Any], Body()],
) -> BulkStartMaterializedPlanExecutionRunResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        parsed_request = BulkStartMaterializedPlanExecutionRunRequest.model_validate(request)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.errors()) from exc
    requested_task_ids = _dedupe_task_ids(parsed_request.task_ids)
    if not requested_task_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="taskIds must contain at least one task id")
    detail = repository.get_work_item_plan_detail(work_item_id, plan_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work item plan not found: {plan_id}")
    if detail.plan.status != WORK_ITEM_PLAN_STATUS_MATERIALIZED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Work item plan is not materialized")

    # Selected-task execution runs are the legacy/service-scheduler path; normal
    # WorkItem starts should use /execution/start so the parent workflow owns
    # batch integration before downstream work is selected.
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
            max_parallel=parsed_request.max_parallel,
            selected_task_ids=includable_task_ids,
            start_mode=parsed_request.start_mode,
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
    if not request.dry_run:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Use /execution/start to run WorkItem plan execution; /execution/start-ready only supports dryRun preflight.",
        )
    try:
        result = await start_ready_materialized_work_item_tasks(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            requested_by="api_dry_run",
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            max_parallel=request.max_parallel,
            dry_run=True,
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
    response_model=WorkItemPlanExecutionRunResponse,
)
async def retry_project_work_item_task(
    project_id: str,
    work_item_id: str,
    task_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> WorkItemPlanExecutionRunResponse:
    ensure_project_work_item(repository, project_id, work_item_id)
    try:
        repository.reset_materialized_work_item_task_for_retry(work_item_id, task_id, actor="api")
        links = [
            link
            for link in repository.list_materialized_task_links_for_task(task_id)
            if link.work_item_id == work_item_id
        ]
        plan_ids = list(dict.fromkeys(link.plan_id for link in links))
        if not plan_ids:
            raise WorkItemPlanConflictError("Task is not linked to this work item")
        if len(plan_ids) > 1:
            raise WorkItemPlanConflictError("Task is linked to multiple work item plans; retry the plan execution instead")
        work_item = repository.get_work_item(work_item_id)
        plan_id = work_item.current_plan_id if work_item and work_item.current_plan_id in plan_ids else plan_ids[0]
        execution = await _start_work_item_plan_execution_workflow(
            project_id=project_id,
            work_item_id=work_item_id,
            plan_id=plan_id,
            repository=repository,
            settings=settings,
            temporal_client=temporal_client,
            mode=WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT,
            force_restart=True,
            selected_task_ids=[task_id],
        )
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkItemPlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_work_item_plan_execution_response(execution)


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
    current_user: CurrentUserDep,
) -> ApprovalDecisionResponse:
    existing = repository.get_approval_request(approval_request_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    require_project_role(repository, current_user, existing.project_id, PROJECT_ROLE_REVIEWER)
    if existing.status != APPROVAL_STATUS_PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval request is already decided")
    approval_request = repository.approve_approval_request(
        approval_request_id,
        approved_by=current_user.audit_display if current_user.authenticated else request.decided_by,
        reason=request.reason,
    )
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    workflow_id, wake_status = await _wake_after_approval_decision(
        approval_request,
        repository,
        temporal_client,
    )
    audit_event(
        repository,
        current_user,
        action="approval.approve",
        target_type="approval_request",
        target_id=approval_request_id,
        project_id=approval_request.project_id,
        reason=request.reason,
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
    current_user: CurrentUserDep,
) -> ApprovalDecisionResponse:
    existing = repository.get_approval_request(approval_request_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    require_project_role(repository, current_user, existing.project_id, PROJECT_ROLE_REVIEWER)
    if existing.status != APPROVAL_STATUS_PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval request is already decided")
    approval_request = repository.request_changes_approval_request(
        approval_request_id,
        requested_by=current_user.audit_display if current_user.authenticated else request.decided_by,
        reason=request.reason,
    )
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    workflow_id, wake_status = await _wake_after_approval_decision(
        approval_request,
        repository,
        temporal_client,
    )
    audit_event(
        repository,
        current_user,
        action="approval.request_changes",
        target_type="approval_request",
        target_id=approval_request_id,
        project_id=approval_request.project_id,
        reason=request.reason,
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
    current_user: CurrentUserDep,
) -> ApprovalDecisionResponse:
    existing = repository.get_approval_request(approval_request_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    require_project_role(repository, current_user, existing.project_id, PROJECT_ROLE_REVIEWER)
    if existing.status != APPROVAL_STATUS_PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval request is already decided")
    approval_request = repository.reject_approval_request(
        approval_request_id,
        rejected_by=current_user.audit_display if current_user.authenticated else request.decided_by,
        reason=request.reason,
    )
    if approval_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    workflow_id, wake_status = await _wake_after_approval_decision(
        approval_request,
        repository,
        temporal_client,
    )
    audit_event(
        repository,
        current_user,
        action="approval.reject",
        target_type="approval_request",
        target_id=approval_request_id,
        project_id=approval_request.project_id,
        reason=request.reason,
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
    current_user: CurrentUserDep,
) -> ApprovalDecisionResponse:
    _require_human_gate_approval(approval_request_id, repository)
    return await approve_approval_request(
        approval_request_id,
        request,
        repository,
        temporal_client,
        current_user,
    )


@router.post("/human-gates/{approval_request_id}/request-changes", response_model=ApprovalDecisionResponse)
async def request_changes_human_gate(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
    current_user: CurrentUserDep,
) -> ApprovalDecisionResponse:
    _require_human_gate_approval(approval_request_id, repository)
    return await request_changes_approval_request(
        approval_request_id,
        request,
        repository,
        temporal_client,
        current_user,
    )


@router.post("/human-gates/{approval_request_id}/reject", response_model=ApprovalDecisionResponse)
async def reject_human_gate(
    approval_request_id: str,
    request: ApprovalDecisionRequest,
    repository: RepositoryDep,
    temporal_client: TemporalClientDep,
    current_user: CurrentUserDep,
) -> ApprovalDecisionResponse:
    _require_human_gate_approval(approval_request_id, repository)
    return await reject_approval_request(
        approval_request_id,
        request,
        repository,
        temporal_client,
        current_user,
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
    current_user: CurrentUserDep,
) -> TaskResponse:
    if repository.get_project(project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    require_project_role(repository, current_user, project_id, PROJECT_ROLE_MAINTAINER)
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
    audit_event(
        repository,
        current_user,
        action="task.create",
        target_type="task",
        target_id=task.id,
        project_id=project_id,
        after={"title": task.title, "auto_start": request.auto_start},
    )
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
            if repository.list_materialized_task_links_for_task(task_id):
                failed.append(
                    BatchStartTaskFailureResponse(
                        taskId=task_id,
                        code="conflict",
                        statusCode=status.HTTP_409_CONFLICT,
                        message="Materialized WorkItem task must be started by WorkItemPlanExecutionWorkflow",
                    )
                )
            elif task.status not in STARTABLE_STATUSES or task.workflow_id:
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
    current_user: CurrentUserDep,
) -> StartTaskResponse:
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    require_project_role(repository, current_user, task.project_id, PROJECT_ROLE_MAINTAINER)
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
    audit_event(
        repository,
        current_user,
        action="task.start",
        target_type="task",
        target_id=result.task_id,
        project_id=task.project_id,
        after={"workflow_id": result.workflow_id, "status": result.status},
    )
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
    current_user: CurrentUserDep,
    request: Annotated[CancelTaskRequest | None, Body()] = None,
) -> CancelTaskResponse:
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    require_project_role(repository, current_user, task.project_id, PROJECT_ROLE_MAINTAINER)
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
    audit_event(
        repository,
        current_user,
        action="task.cancel",
        target_type="task",
        target_id=updated.id,
        project_id=updated.project_id,
        reason=reason,
        after={"status": updated.status},
    )
    return CancelTaskResponse(
        task_id=updated.id,
        workflow_id=updated.workflow_id,
        workflow_run_id=updated.workflow_run_id,
        status=updated.status,
    )

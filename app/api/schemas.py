from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    repo_path: str = Field(min_length=1)
    description: str | None = None
    default_branch: str = Field(default="main", min_length=1, max_length=100)


class ProjectResponse(BaseModel):
    id: str
    name: str
    repo_path: str
    description: str | None
    default_branch: str
    created_at: str
    updated_at: str


class CreateWorkItemRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    source: str = Field(default="manual", min_length=1, max_length=100)
    requester: str | None = Field(default=None, max_length=200)
    metadata: dict[str, Any] | None = None


class WorkItemResponse(BaseModel):
    id: str
    project_id: str
    title: str
    description: str | None
    source: str
    requester: str | None
    status: str
    current_plan_id: str | None
    metadata: dict[str, Any] | None
    created_at: str
    updated_at: str


class WorkItemPlanSummaryResponse(BaseModel):
    id: str
    work_item_id: str
    version: int
    status: str
    requirement_summary: str
    complexity_size: str
    complexity_score: int
    complexity: dict[str, Any]
    decomposition_strategy: str
    open_questions: list[Any]
    risks: list[Any]
    human_gates: list[Any]
    raw_plan: dict[str, Any]
    validation_status: str
    validation_errors: list[Any] | None
    semantic_quality_status: str | None = None
    semantic_quality_errors: list[Any] | None = None
    execution_plan_status: str | None = None
    created_by: str | None
    created_at: str
    updated_at: str
    approved_at: str | None
    rejected_at: str | None
    superseded_at: str | None


class WorkItemPlanStepResponse(BaseModel):
    id: str
    plan_id: str
    step_key: str
    title: str
    description: str
    step_order: int
    delivery_phase_id: str | None
    delivery_phase_name: str | None
    delivery_phase_order: int | None
    process_phase_id: str | None
    process_phase_name: str | None
    process_phase_order: int | None
    expected_output: str
    acceptance_criteria: list[Any]
    dependencies: list[str]
    suggested_task_type: str | None
    affected_areas: list[Any] | None
    verification_strategy: list[Any]
    risk_level: str
    human_gate_required: bool
    metadata: dict[str, Any] | None
    created_at: str
    updated_at: str


class WorkItemPlanStepGroupResponse(BaseModel):
    delivery_phase_id: str | None
    delivery_phase_name: str | None
    delivery_phase_order: int | None
    process_phase_id: str | None
    process_phase_name: str | None
    process_phase_order: int | None
    steps: list[WorkItemPlanStepResponse]


class WorkItemPlanActionEligibilityResponse(BaseModel):
    allowed: bool
    reason: str | None = None


class WorkItemPlanTraceSummaryResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    role: str
    provider: str
    started_at: str = Field(alias="startedAt")
    finished_at: str = Field(alias="finishedAt")
    duration_ms: int = Field(alias="durationMs")
    exit_code: int | None = Field(default=None, alias="exitCode")
    parse_status: str = Field(alias="parseStatus")
    schema_validation_status: str = Field(alias="schemaValidationStatus")
    fallback_used: str | None = Field(default=None, alias="fallbackUsed")
    error_summary: str | None = Field(default=None, alias="errorSummary")
    configured_timeout_seconds: float | None = Field(default=None, alias="configuredTimeoutSeconds")
    attempt_duration_ms: int | None = Field(default=None, alias="attemptDurationMs")
    attempt_outcome: str | None = Field(default=None, alias="attemptOutcome")
    timeout_phase: str | None = Field(default=None, alias="timeoutPhase")
    termination_status: str | None = Field(default=None, alias="terminationStatus")
    observation_limitations: list[str] = Field(default_factory=list, alias="observationLimitations")


class WorkItemPlanGenerationStatusResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source: str
    outcome: str | None = None
    degraded: bool
    agent_status: str = Field(alias="agentStatus")
    failure_stage: str | None = Field(default=None, alias="failureStage")
    failure_code: str | None = Field(default=None, alias="failureCode")
    failure_reason: str | None = Field(default=None, alias="failureReason")
    fallback_used: bool = Field(alias="fallbackUsed")
    fallback_persisted: bool | None = Field(default=None, alias="fallbackPersisted")
    semantic_quality_status: str = Field(alias="semanticQualityStatus")
    execution_plan_status: str = Field(alias="executionPlanStatus")
    execution_plan_compiled: bool | None = Field(default=None, alias="executionPlanCompiled")
    plan_generator_invoked: bool | None = Field(default=None, alias="planGeneratorInvoked")
    configured_timeout_seconds: float | None = Field(default=None, alias="configuredTimeoutSeconds")
    actual_duration_ms: int | None = Field(default=None, alias="actualDurationMs")
    timeout_phase: str | None = Field(default=None, alias="timeoutPhase")
    termination_status: str | None = Field(default=None, alias="terminationStatus")
    regenerate: WorkItemPlanActionEligibilityResponse
    approve: WorkItemPlanActionEligibilityResponse
    materialize: WorkItemPlanActionEligibilityResponse
    traces: list[WorkItemPlanTraceSummaryResponse] = Field(default_factory=list)
    inferred_fields: list[str] = Field(default_factory=list, alias="inferredFields")


class WorkItemPlanDetailResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item: WorkItemResponse
    plan: WorkItemPlanSummaryResponse
    steps: list[WorkItemPlanStepResponse]
    grouped_steps: list[WorkItemPlanStepGroupResponse]
    execution_plan: dict[str, Any] | None = Field(default=None, alias="executionPlan")
    generation_status: WorkItemPlanGenerationStatusResponse | None = Field(
        default=None,
        alias="generationStatus",
    )


class WorkItemExecutionPackageResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    package_id: str = Field(alias="packageId")
    wave_id: str = Field(alias="waveId")
    parallel_group: str | None = Field(default=None, alias="parallelGroup")
    title: str
    description: str
    role: str
    task_type: str = Field(alias="taskType")
    source_plan_step_ids: list[str] = Field(default_factory=list, alias="sourcePlanStepIds")
    affected_paths: list[Any] = Field(default_factory=list, alias="affectedPaths")
    required_capabilities: list[str] = Field(default_factory=list, alias="requiredCapabilities")
    human_gate_required: bool = Field(alias="humanGateRequired")
    isolation_hints: dict[str, Any] = Field(default_factory=dict, alias="isolationHints")
    status: str
    materialized_task_id: str | None = Field(default=None, alias="materializedTaskId")
    created_at: str = Field(alias="createdAt")
    updated_at: str = Field(alias="updatedAt")


class WorkItemExecutionDependencyResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    upstream_package_id: str = Field(alias="upstreamPackageId")
    downstream_package_id: str = Field(alias="downstreamPackageId")
    dependency_type: str = Field(alias="dependencyType")
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(alias="createdAt")


class WorkItemExecutionConflictResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    left_package_id: str = Field(alias="leftPackageId")
    right_package_id: str = Field(alias="rightPackageId")
    severity: str
    reason: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(alias="createdAt")


class WorkItemExecutionPlanResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    source: str
    packages: list[WorkItemExecutionPackageResponse] = Field(default_factory=list)
    dependencies: list[WorkItemExecutionDependencyResponse] = Field(default_factory=list)
    conflicts: list[WorkItemExecutionConflictResponse] = Field(default_factory=list)


class WorkItemSpecFreezeResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    version: int
    status: str
    api_contract: dict[str, Any] = Field(default_factory=dict, alias="apiContract")
    db_contract: dict[str, Any] = Field(default_factory=dict, alias="dbContract")
    state_transitions: dict[str, Any] = Field(default_factory=dict, alias="stateTransitions")
    acceptance_criteria: list[Any] = Field(default_factory=list, alias="acceptanceCriteria")
    shared_types: dict[str, Any] = Field(default_factory=dict, alias="sharedTypes")
    module_ownership: dict[str, Any] = Field(default_factory=dict, alias="moduleOwnership")
    human_gate_required: bool = Field(alias="humanGateRequired")
    approved_at: str | None = Field(default=None, alias="approvedAt")
    approved_by: str | None = Field(default=None, alias="approvedBy")
    rejection_reason: str | None = Field(default=None, alias="rejectionReason")
    created_at: str = Field(alias="createdAt")
    updated_at: str = Field(alias="updatedAt")


class WorkItemSpecFreezeListResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    source: str
    items: list[WorkItemSpecFreezeResponse] = Field(default_factory=list)


class WorkItemPatchSetResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    work_package_id: str = Field(alias="workPackageId")
    producing_task_id: str = Field(alias="producingTaskId")
    base_commit: str = Field(alias="baseCommit")
    status: str
    diff_artifact_path: str | None = Field(default=None, alias="diffArtifactPath")
    affected_paths: list[str] = Field(default_factory=list, alias="affectedPaths")
    added_tests: list[str] = Field(default_factory=list, alias="addedTests")
    verification_commands: list[str] = Field(default_factory=list, alias="verificationCommands")
    verification_result: dict[str, Any] = Field(default_factory=dict, alias="verificationResult")
    assumptions: list[str] = Field(default_factory=list)
    integration_notes: str = Field(alias="integrationNotes")
    risk_level: str = Field(alias="riskLevel")
    spec_freeze_id: str | None = Field(default=None, alias="specFreezeId")
    declared_spec_drift: bool = Field(alias="declaredSpecDrift")
    superseded_by_patch_set_id: str | None = Field(default=None, alias="supersededByPatchSetId")
    created_at: str = Field(alias="createdAt")
    updated_at: str = Field(alias="updatedAt")


class WorkItemPatchApplyAttemptResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    patch_set_id: str = Field(alias="patchSetId")
    integration_task_id: str = Field(alias="integrationTaskId")
    target_commit_before: str = Field(alias="targetCommitBefore")
    target_commit_after: str | None = Field(default=None, alias="targetCommitAfter")
    status: str
    conflict_files: list[str] = Field(default_factory=list, alias="conflictFiles")
    test_commands: list[str] = Field(default_factory=list, alias="testCommands")
    test_result: dict[str, Any] = Field(default_factory=dict, alias="testResult")
    error: dict[str, Any] | None = None
    created_at: str = Field(alias="createdAt")


class PatchSetSupersedeRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    new_patch_set_id: str | None = Field(default=None, alias="newPatchSetId")
    reason: str | None = None


class PatchSetRetryRequest(BaseModel):
    reason: str | None = None


class IntegrationStartRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    plan_id: str | None = Field(default=None, alias="planId")
    force_restart: bool = Field(default=False, alias="forceRestart")
    full_verification_commands: list[str] = Field(default_factory=lambda: ["pytest"], alias="fullVerificationCommands")
    stop_on_first_repair: bool = Field(default=True, alias="stopOnFirstRepair")
    max_repair_attempts: int = Field(default=2, ge=1, le=10, alias="maxRepairAttempts")


class IntegrationRetryRequest(IntegrationStartRequest):
    pass


class IntegrationCancelRequest(BaseModel):
    reason: str | None = None


class IntegrationRunResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    project_id: str = Field(alias="projectId")
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    workflow_id: str | None = Field(default=None, alias="workflowId")
    workflow_run_id: str | None = Field(default=None, alias="workflowRunId")
    attempt: int
    status: str
    integration_task_id: str = Field(alias="integrationTaskId")
    resource_lock_id: str | None = Field(default=None, alias="resourceLockId")
    current_patch_set_id: str | None = Field(default=None, alias="currentPatchSetId")
    applied_patch_set_ids: list[str] = Field(default_factory=list, alias="appliedPatchSetIds")
    blocked_patch_set_ids: list[str] = Field(default_factory=list, alias="blockedPatchSetIds")
    repair_package_ids: list[str] = Field(default_factory=list, alias="repairPackageIds")
    target_base_commit: str | None = Field(default=None, alias="targetBaseCommit")
    target_head_commit: str | None = Field(default=None, alias="targetHeadCommit")
    full_verification_id: str | None = Field(default=None, alias="fullVerificationId")
    delivery_allowed: bool = Field(alias="deliveryAllowed")
    error: dict[str, Any] | None = None
    started_at: str | None = Field(default=None, alias="startedAt")
    completed_at: str | None = Field(default=None, alias="completedAt")
    created_at: str = Field(alias="createdAt")
    updated_at: str = Field(alias="updatedAt")


class FullVerificationResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    integration_run_id: str = Field(alias="integrationRunId")
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    integration_task_id: str = Field(alias="integrationTaskId")
    status: str
    commands: list[str] = Field(default_factory=list)
    result: dict[str, Any] = Field(default_factory=dict)
    final_commit: str | None = Field(default=None, alias="finalCommit")
    delivery_allowed: bool = Field(alias="deliveryAllowed")
    error: dict[str, Any] | None = None
    created_at: str = Field(alias="createdAt")
    completed_at: str | None = Field(default=None, alias="completedAt")


class PatchSetDriftApprovalRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    approved_by: str | None = Field(default=None, alias="approvedBy")
    reason: str | None = None
    scope: dict[str, Any] = Field(default_factory=dict)


class PatchSetDriftApprovalResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    patch_set_id: str = Field(alias="patchSetId")
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    approved_by: str | None = Field(default=None, alias="approvedBy")
    reason: str | None = None
    scope: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(alias="createdAt")


class RepairWorkPackageResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    source_patch_set_ids: list[str] = Field(default_factory=list, alias="sourcePatchSetIds")
    applied_patch_set_ids: list[str] = Field(default_factory=list, alias="appliedPatchSetIds")
    conflict_files: list[str] = Field(default_factory=list, alias="conflictFiles")
    failed_tests: list[str] = Field(default_factory=list, alias="failedTests")
    spec_freeze_id: str | None = Field(default=None, alias="specFreezeId")
    repair_goal: str = Field(alias="repairGoal")
    max_repair_attempts: int = Field(alias="maxRepairAttempts")
    attempt_count: int = Field(alias="attemptCount")
    status: str
    created_task_id: str | None = Field(default=None, alias="createdTaskId")
    produced_patch_set_id: str | None = Field(default=None, alias="producedPatchSetId")
    error: dict[str, Any] | None = None
    created_at: str = Field(alias="createdAt")
    updated_at: str = Field(alias="updatedAt")


class RepairWorkPackageRetryRequest(BaseModel):
    reason: str | None = None


class IntegrationStatusResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    integration_run: IntegrationRunResponse | None = Field(default=None, alias="integrationRun")
    patch_sets: list[WorkItemPatchSetResponse] = Field(default_factory=list, alias="patchSets")
    apply_attempts: list[WorkItemPatchApplyAttemptResponse] = Field(default_factory=list, alias="applyAttempts")
    repair_work_packages: list[RepairWorkPackageResponse] = Field(default_factory=list, alias="repairWorkPackages")
    full_verification: FullVerificationResponse | None = Field(default=None, alias="fullVerification")
    delivery_allowed: bool = Field(default=False, alias="deliveryAllowed")
    delivery_blocker: dict[str, Any] | None = Field(default=None, alias="deliveryBlocker")
    active_locks: list[ResourceLockResponse] = Field(default_factory=list, alias="activeLocks")


class WorkItemPlanGenerationAttemptResponse(BaseModel):
    id: str
    project_id: str
    work_item_id: str
    job_id: str | None
    status: str
    outcome: str | None = None
    created_by: str | None
    started_at: str
    completed_at: str | None
    plan_id: str | None
    error: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    created_at: str
    updated_at: str


class WorkItemPlanGenerationJobResponse(BaseModel):
    job_id: str
    status: str
    stream_url: str
    outcome: str | None = None


class WorkItemPlanGenerationJobStatusResponse(BaseModel):
    job_id: str
    status: str
    stream_url: str
    outcome: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None


class WorkItemPlanClarificationAnswer(BaseModel):
    question_index: int = Field(ge=0)
    answer: str = Field(min_length=1, max_length=4000)

    @field_validator("answer")
    @classmethod
    def strip_answer(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("answer must not be empty")
        return stripped


class ClarifyWorkItemPlanRequest(BaseModel):
    answers: list[WorkItemPlanClarificationAnswer] = Field(min_length=1)
    answered_by: str | None = Field(default=None, max_length=200)


class RejectWorkItemPlanRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)
    decided_by: str | None = Field(default=None, max_length=200)


class ApproveWorkItemPlanRequest(BaseModel):
    decided_by: str | None = Field(default=None, max_length=200)
    comment: str | None = Field(default=None, max_length=1000)


class PlanningApprovalRecordResponse(BaseModel):
    id: str
    approval_request_id: str | None
    work_item_id: str
    plan_id: str
    gate_stage: str
    required_reason: str
    related_step_ids: list[Any]
    approval_status: str
    approver: str | None
    comment: str | None
    requested_at: str
    decided_at: str | None
    created_at: str
    updated_at: str


class WorkItemTaskLinkResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str
    plan_id: str
    plan_step_id: str | None
    task_id: str
    pipeline_step_id: str | None
    link_type: str
    source_plan_step_ids: list[str] | None = None
    materialization_key: str | None = None
    work_package_id: str | None = Field(default=None, alias="workPackageId")
    role: str | None = None
    created_at: str


class MaterializeWorkItemPlanRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: Literal["single_pipeline_task", "multi_task", "execution_plan"] = "multi_task"
    parallelization_mode: Literal["conservative", "balanced", "maximize_safe"] = Field(
        default="balanced",
        alias="parallelizationMode",
    )
    require_preview_accepted: bool = Field(default=False, alias="requirePreviewAccepted")
    auto_start: bool = False
    max_parallel: int | None = Field(default=None, alias="maxParallel", ge=1)

    @model_validator(mode="before")
    @classmethod
    def normalize_auto_start_alias(cls, data: object) -> object:
        if isinstance(data, dict) and "autoStart" in data and "auto_start" not in data:
            return {**data, "auto_start": data["autoStart"]}
        return data

    @model_validator(mode="after")
    def ensure_parallel_requires_auto_start(self) -> MaterializeWorkItemPlanRequest:
        if self.max_parallel is not None and not self.auto_start:
            raise ValueError("maxParallel requires autoStart")
        return self


class ReparallelizeWorkItemPlanRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    parallelization_mode: Literal["conservative", "balanced", "maximize_safe"] = Field(
        default="maximize_safe",
        alias="parallelizationMode",
    )
    manifest_normalization: bool = Field(default=True, alias="manifestNormalization")
    contract_transform: bool = Field(default=True, alias="contractTransform")
    persist: bool = False


class ReparallelizeWorkItemPlanResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    source_plan_id: str = Field(alias="sourcePlanId")
    plan_id: str = Field(alias="planId")
    version: int | None = None
    persisted: bool
    execution_plan: dict[str, Any] = Field(alias="executionPlan")
    spec_freeze: dict[str, Any] | None = Field(default=None, alias="specFreeze")
    acceptance_test_skeleton: dict[str, Any] | None = Field(default=None, alias="acceptanceTestSkeleton")
    before_optimization: dict[str, Any] | None = Field(default=None, alias="beforeOptimization")
    after_optimization: dict[str, Any] | None = Field(default=None, alias="afterOptimization")
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    changes: list[dict[str, Any]] = Field(default_factory=list)


class MaterializedTaskResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    work_package_id: str | None = Field(default=None, alias="workPackageId")
    source_plan_step_ids: list[str] | None = Field(default=None, alias="sourcePlanStepIds")
    role: str | None = None
    link_type: str = Field(alias="linkType")


class MaterializedDependencyResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    upstream_task_id: str = Field(alias="upstreamTaskId")
    downstream_task_id: str = Field(alias="downstreamTaskId")
    type: str
    metadata: dict[str, Any] | None = None


class PreviewWorkItemPlanMaterializationResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_specs: list[dict[str, Any]]
    dependencies: list[dict[str, Any]]
    warnings: list[str]
    execution_plan: dict[str, Any] | None = Field(default=None, alias="executionPlan")
    spec_freeze: dict[str, Any] | None = Field(default=None, alias="specFreeze")
    acceptance_test_skeleton: dict[str, Any] | None = Field(default=None, alias="acceptanceTestSkeleton")
    strategy: str
    fallback_strategy: str
    parallelization_eligible: bool
    downgrade_reasons: list[str] = Field(default_factory=list)
    max_recommended_parallelism: int | None = None
    requires_human_gate: bool
    requires_execution_plan: bool
    requires_spec_freeze: bool
    requires_patch_queue: bool
    materialization_only: bool
    auto_execution: bool
    parallelization_policy: dict[str, Any]
    parallelization_mode: Literal["conservative", "balanced", "maximize_safe"] = Field(
        default="balanced",
        alias="parallelizationMode",
    )
    before_optimization: dict[str, Any] | None = Field(default=None, alias="beforeOptimization")
    after_optimization: dict[str, Any] | None = Field(default=None, alias="afterOptimization")
    parallelization_diagnostics: dict[str, Any] | None = Field(default=None, alias="parallelizationDiagnostics")


class MaterializeWorkItemPlanResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    status: str
    message: str
    work_item_id: str
    plan_id: str
    task_ids: list[str]
    pipeline_step_ids: list[str]
    created: bool
    links: list[WorkItemTaskLinkResponse]
    created_tasks: list[MaterializedTaskResponse] = Field(default_factory=list, alias="createdTasks")
    dependencies: list[MaterializedDependencyResponse] = Field(default_factory=list)
    parallelization_mode: Literal["conservative", "balanced", "maximize_safe"] | None = Field(
        default=None,
        alias="parallelizationMode",
    )
    before_optimization: dict[str, Any] | None = Field(default=None, alias="beforeOptimization")
    after_optimization: dict[str, Any] | None = Field(default=None, alias="afterOptimization")
    parallelization_diagnostics: dict[str, Any] | None = Field(default=None, alias="parallelizationDiagnostics")
    execution: WorkItemPlanExecutionRunResponse | None = None
    auto_start_result: dict[str, Any] | None = Field(default=None, alias="autoStartResult")
    auto_start_error: dict[str, Any] | None = Field(default=None, alias="autoStartError")


class StartReadyMaterializedPlanRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    max_parallel: int | None = Field(default=None, alias="maxParallel", ge=1)
    dry_run: bool = Field(default=False, alias="dryRun")


class BulkStartMaterializedPlanExecutionRunRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_ids: list[str] = Field(alias="taskIds", min_length=1)
    max_parallel: int | None = Field(default=None, alias="maxParallel", ge=1)
    start_mode: Literal["direct", "enqueue"] = Field(default="enqueue", alias="startMode")


class WorkItemPlanExecutionStartRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: Literal["temporal_parent_workflow"] = "temporal_parent_workflow"
    max_parallel: int | None = Field(default=None, alias="maxParallel", ge=1)
    failure_policy: Literal["fail_fast"] = Field(default="fail_fast", alias="failurePolicy")
    force_restart: bool = Field(default=False, alias="forceRestart")


class WorkItemPlanExecutionRetryRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    failed_only: bool = Field(default=True, alias="failedOnly")
    max_parallel: int | None = Field(default=None, alias="maxParallel", ge=1)
    failure_policy: Literal["fail_fast"] = Field(default="fail_fast", alias="failurePolicy")


class CancelExecutionRunRequest(BaseModel):
    reason: str | None = None


class RecoveryOperationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    action: str | None = None
    target_id: str | None = Field(default=None, alias="targetId")
    reason: str | None = None
    dry_run: bool = Field(default=False, alias="dryRun")


class RecoveryOperationResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    target_type: str = Field(alias="targetType")
    target_id: str = Field(alias="targetId")
    action: str
    status: Literal["performed", "noop"]
    reason: str | None = None
    affected_task_ids: list[str] = Field(default_factory=list, alias="affectedTaskIds")
    details: dict[str, Any] = Field(default_factory=dict)


class WorkItemPlanExecutionRunResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    execution_run_id: str | None = Field(default=None, alias="executionRunId")
    mode: str
    workflow_id: str | None = Field(default=None, alias="workflowId")
    workflow_run_id: str | None = Field(default=None, alias="workflowRunId")
    status: str
    failure_policy: str = Field(alias="failurePolicy")
    max_parallel: int | None = Field(default=None, alias="maxParallel")
    started_at: str | None = Field(default=None, alias="startedAt")
    completed_at: str | None = Field(default=None, alias="completedAt")
    running_task_ids: list[str] = Field(default_factory=list, alias="runningTaskIds")
    succeeded_task_ids: list[str] = Field(default_factory=list, alias="succeededTaskIds")
    failed_task_ids: list[str] = Field(default_factory=list, alias="failedTaskIds")
    blocked_task_ids: list[str] = Field(default_factory=list, alias="blockedTaskIds")
    blocked_task_details: list[BlockedMaterializedTaskResponse] = Field(default_factory=list, alias="blockedTaskDetails")
    skipped_task_ids: list[str] = Field(default_factory=list, alias="skippedTaskIds")
    last_batch_task_ids: list[str] = Field(default_factory=list, alias="lastBatchTaskIds")
    selected_task_ids: list[str] = Field(default_factory=list, alias="selectedTaskIds")
    start_mode: str | None = Field(default=None, alias="startMode")
    counts: dict[str, int] = Field(default_factory=dict)
    last_error: dict[str, Any] | None = Field(default=None, alias="lastError")
    attempt: int = 1


class StartedMaterializedTaskResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    workflow_id: str = Field(alias="workflowId")
    workflow_run_id: str | None = Field(default=None, alias="workflowRunId")
    status: str


class BlockedMaterializedTaskResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    reason: str
    upstream_task_ids: list[str] | None = Field(default=None, alias="upstreamTaskIds")
    gate_stages: list[str] | None = Field(default=None, alias="gateStages")
    resource_key: str | None = Field(default=None, alias="resourceKey")
    conflicting_task_id: str | None = Field(default=None, alias="conflictingTaskId")
    conflict_reason: str | None = Field(default=None, alias="conflictReason")
    parallelization_hint: str | None = Field(default=None, alias="parallelizationHint")


class SkippedMaterializedTaskResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    reason: str


class PredictedMaterializedTaskConflictResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    conflicting_task_id: str | None = Field(default=None, alias="conflictingTaskId")
    resource_key: str = Field(alias="resourceKey")
    reason: str


class StartReadyMaterializedPlanLimitsResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    requested_max_parallel: int | None = Field(default=None, alias="requestedMaxParallel")
    plan_max_parallelism: int | None = Field(default=None, alias="planMaxParallelism")
    max_running_tasks_per_project: int | None = Field(default=None, alias="maxRunningTasksPerProject")
    max_running_tasks_per_work_item: int | None = Field(default=None, alias="maxRunningTasksPerWorkItem")
    max_code_tasks_per_project: int | None = Field(default=None, alias="maxCodeTasksPerProject")
    max_doc_test_tasks_per_project: int | None = Field(default=None, alias="maxDocTestTasksPerProject")
    effective_capacity: int | None = Field(default=None, alias="effectiveCapacity")


class StartReadyMaterializedPlanActiveCountsResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    project: int = 0
    work_item: int = Field(default=0, alias="workItem")
    code: int = 0
    docs_tests: int = Field(default=0, alias="docsTests")


class StartReadyMaterializedPlanResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    started_task_ids: list[str] = Field(alias="startedTaskIds")
    selected_task_ids: list[str] = Field(default_factory=list, alias="selectedTaskIds")
    started: list[StartedMaterializedTaskResponse] = Field(default_factory=list)
    blocked: list[BlockedMaterializedTaskResponse] = Field(default_factory=list)
    skipped: list[SkippedMaterializedTaskResponse] = Field(default_factory=list)
    remaining_ready_count: int = Field(alias="remainingReadyCount")
    max_parallel: int | None = Field(default=None, alias="maxParallel")
    effective_max_parallel: int | None = Field(default=None, alias="effectiveMaxParallel")
    active_count: int = Field(default=0, alias="activeCount")
    capacity: int | None = None
    limits: StartReadyMaterializedPlanLimitsResponse = Field(
        default_factory=StartReadyMaterializedPlanLimitsResponse
    )
    active_counts: StartReadyMaterializedPlanActiveCountsResponse = Field(
        default_factory=StartReadyMaterializedPlanActiveCountsResponse,
        alias="activeCounts",
    )
    predicted_conflicts: list[PredictedMaterializedTaskConflictResponse] = Field(
        default_factory=list,
        alias="predictedConflicts",
    )
    parallelization_diagnostics: dict[str, Any] | None = Field(default=None, alias="parallelizationDiagnostics")
    dry_run: bool = Field(default=False, alias="dryRun")


class BulkStartMaterializedPlanExecutionRunResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    execution: WorkItemPlanExecutionRunResponse
    start_result: StartReadyMaterializedPlanResponse = Field(alias="startResult")


class ResourceLockResponse(BaseModel):
    id: str
    project_id: str
    resource_key: str
    mode: str
    holder_type: str
    holder_id: str
    task_id: str | None
    workflow_run_id: str | None
    acquired_at: str
    released_at: str | None
    expires_at: str | None
    heartbeat_at: str | None
    status: str
    metadata: dict[str, Any] | None


TaskBlockerKind = Literal[
    "dependency",
    "resource_lock",
    "capacity",
    "human_gate",
    "spec_freeze",
    "workflow_state",
]


class TaskBlockerResponse(BaseModel):
    kind: TaskBlockerKind
    reason: str
    message: str
    upstream_task_ids: list[str] = Field(default_factory=list)
    resource_key: str | None = None
    requested_mode: str | None = None
    blocking_resource_key: str | None = None
    blocking_mode: str | None = None
    blocking_holder_id: str | None = None
    blocking_task_id: str | None = None
    blocking_lock_heartbeat_at: str | None = None
    blocking_lock_expires_at: str | None = None
    next_action: str | None = None


class WorkItemProgressSummaryResponse(BaseModel):
    total_steps: int
    completed_steps: int
    running_steps: int
    failed_steps: int
    blocked_steps: int
    pending_steps: int
    cancelled_steps: int
    progress_percent: int
    current_delivery_phase: str | None = None
    current_process_phase: str | None = None
    current_step: str | None = None
    blocking_reasons: list[str] = Field(default_factory=list)


class PlanningSchedulingSignalResponse(BaseModel):
    work_item_id: str
    plan_id: str
    ready_step_ids: list[str]
    blocked_step_ids: list[str]
    required_capabilities: list[str]
    human_gate_blocked: bool
    risk_level: Literal["low", "medium", "high"]
    recommended_concurrency: int
    blocking_reasons: list[str] = Field(default_factory=list)


class WorkItemRecoveryActionResponse(BaseModel):
    action: str
    label: str
    enabled: bool
    reason: str | None = None
    target_type: str
    target_id: str | None = None
    requires_human_approval: bool = False


class WorkItemOverviewResponse(BaseModel):
    work_item: WorkItemResponse
    current_plan: WorkItemPlanSummaryResponse | None = None
    progress: WorkItemProgressSummaryResponse
    open_risks: list[dict[str, Any]] = Field(default_factory=list)
    blocking_approvals: list[PlanningApprovalRecordResponse] = Field(default_factory=list)
    failed_tasks: list[TaskSummary] = Field(default_factory=list)
    active_locks: list[ResourceLockResponse] = Field(default_factory=list)
    next_action: str
    scheduling_signal: PlanningSchedulingSignalResponse | None = None
    recovery_actions: list[WorkItemRecoveryActionResponse] = Field(default_factory=list)
    parallelization: dict[str, Any] | None = None


class WorkItemListSummaryResponse(BaseModel):
    work_item: WorkItemResponse
    current_plan: WorkItemPlanSummaryResponse | None = None
    progress: WorkItemProgressSummaryResponse | None = None
    next_action: str | None = None
    open_risk_count: int = 0
    blocking_approval_count: int = 0
    failed_task_count: int = 0
    active_lock_count: int = 0


class WorkItemPlanStepStatusResponse(BaseModel):
    step: WorkItemPlanStepResponse
    status: str
    task_ids: list[str] = Field(default_factory=list)
    blocking_reasons: list[str] = Field(default_factory=list)


class WorkItemProcessPhaseResponse(BaseModel):
    phase_id: str | None = None
    phase_key: str
    name: str | None = None
    order: int | None = None
    status: str
    source: Literal["derived", "table"] = "derived"
    steps: list[WorkItemPlanStepStatusResponse] = Field(default_factory=list)


class WorkItemDeliveryPhaseResponse(BaseModel):
    phase_id: str | None = None
    phase_key: str
    name: str | None = None
    order: int | None = None
    status: str
    source: Literal["derived", "table"] = "derived"
    process_phases: list[WorkItemProcessPhaseResponse] = Field(default_factory=list)


class WorkItemPlanStructureResponse(BaseModel):
    work_item: WorkItemResponse
    plan: WorkItemPlanSummaryResponse
    delivery_phases: list[WorkItemDeliveryPhaseResponse] = Field(default_factory=list)


class WorkItemExecutionDependencyEdgeResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    work_item_id: str
    plan_id: str
    upstream_task_id: str = Field(alias="upstreamTaskId")
    downstream_task_id: str = Field(alias="downstreamTaskId")
    dependency_type: str = Field(alias="dependencyType")
    source_upstream_plan_step_id: str | None = Field(default=None, alias="sourceUpstreamPlanStepId")
    source_downstream_plan_step_id: str | None = Field(default=None, alias="sourceDownstreamPlanStepId")
    source_plan_step_dependency: str | None = Field(default=None, alias="sourcePlanStepDependency")
    metadata: dict[str, Any] | None = None
    created_at: str
    related_task: TaskSummary | None = Field(default=None, alias="relatedTask")


class WorkItemExecutionDependencySummaryResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    upstream_total: int = Field(default=0, alias="upstreamTotal")
    upstream_satisfied: int = Field(default=0, alias="upstreamSatisfied")
    upstream_unsatisfied: int = Field(default=0, alias="upstreamUnsatisfied")
    upstream_task_ids: list[str] = Field(default_factory=list, alias="upstreamTaskIds")
    satisfied_upstream_task_ids: list[str] = Field(default_factory=list, alias="satisfiedUpstreamTaskIds")
    unsatisfied_upstream_task_ids: list[str] = Field(default_factory=list, alias="unsatisfiedUpstreamTaskIds")
    downstream_total: int = Field(default=0, alias="downstreamTotal")
    downstream_task_ids: list[str] = Field(default_factory=list, alias="downstreamTaskIds")


class WorkItemExecutionMapEntryResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    plan_step: WorkItemPlanStepResponse
    step_status: str
    task: TaskSummary | None = None
    link: WorkItemTaskLinkResponse | None = None
    pipeline_steps: list[TaskPipelineStepResponse] = Field(default_factory=list)
    workflow_runs: list[WorkflowRunResponse] = Field(default_factory=list)
    node_runs: list[WorkflowNodeRunResponse] = Field(default_factory=list)
    artifacts: list[ArtifactResponse] = Field(default_factory=list)
    locks: list[ResourceLockResponse] = Field(default_factory=list)
    blocking_reasons: list[str] = Field(default_factory=list)
    upstream_dependencies: list[WorkItemExecutionDependencyEdgeResponse] = Field(default_factory=list, alias="upstreamDependencies")
    downstream_dependencies: list[WorkItemExecutionDependencyEdgeResponse] = Field(default_factory=list, alias="downstreamDependencies")
    dependency_summary: WorkItemExecutionDependencySummaryResponse = Field(default_factory=WorkItemExecutionDependencySummaryResponse, alias="dependencySummary")


class WorkItemExecutionMapResponse(BaseModel):
    work_item: WorkItemResponse
    plan: WorkItemPlanSummaryResponse | None = None
    entries: list[WorkItemExecutionMapEntryResponse] = Field(default_factory=list)
    unmapped_tasks: list[TaskSummary] = Field(default_factory=list)


class WorkItemRecoveryActionsResponse(BaseModel):
    work_item: WorkItemResponse
    plan: WorkItemPlanSummaryResponse | None = None
    actions: list[WorkItemRecoveryActionResponse] = Field(default_factory=list)


class WorkItemDeliveryReportResponse(BaseModel):
    work_item: WorkItemResponse
    plan: WorkItemPlanSummaryResponse | None = None
    progress: WorkItemProgressSummaryResponse
    task_summaries: list[TaskSummary] = Field(default_factory=list)
    completed_steps: list[WorkItemPlanStepResponse] = Field(default_factory=list)
    skipped_steps: list[WorkItemPlanStepResponse] = Field(default_factory=list)
    failed_steps: list[WorkItemPlanStepResponse] = Field(default_factory=list)
    blocked_steps: list[WorkItemPlanStepResponse] = Field(default_factory=list)
    verification_results: list[ArtifactResponse] = Field(default_factory=list)
    approvals: list[PlanningApprovalRecordResponse] = Field(default_factory=list)
    fallback_records: list[dict[str, Any]] = Field(default_factory=list)
    delivery_artifacts: list[ArtifactResponse] = Field(default_factory=list)
    follow_up_recommendations: list[str] = Field(default_factory=list)
    integration: dict[str, Any] | None = None


class CreateTaskPipelineStepRequest(BaseModel):
    workflow_id: str = Field(min_length=1, max_length=200)
    workflow_version: str | int | None = None
    step_key: str | None = Field(default=None, min_length=1, max_length=100)
    step_name: str | None = Field(default=None, min_length=1, max_length=200)


class CreateTaskPipelineRequest(BaseModel):
    steps: list[CreateTaskPipelineStepRequest] = Field(min_length=1, max_length=8)


class CreateTaskRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1)
    workflow_id: str | None = Field(default=None, min_length=1, max_length=200)
    workflow_version: str | int | None = None
    pipeline: CreateTaskPipelineRequest | None = None
    auto_start: bool = False

    @model_validator(mode="before")
    @classmethod
    def normalize_auto_start_alias(cls, data: object) -> object:
        if isinstance(data, dict) and "autoStart" in data and "auto_start" not in data:
            return {**data, "auto_start": data["autoStart"]}
        return data

    @model_validator(mode="after")
    def ensure_workflow_or_pipeline(self) -> CreateTaskRequest:
        if self.pipeline is not None and (self.workflow_id is not None or self.workflow_version is not None):
            raise ValueError("workflow_id/workflow_version cannot be used with pipeline")
        return self


class CreateTaskTemplateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    enabled: bool = True
    workflow_id: str | None = Field(default=None, min_length=1, max_length=200)
    workflow_version: str | int | None = None
    pipeline: CreateTaskPipelineRequest | None = None
    title_template: str | None = Field(default=None, max_length=500)
    metadata: dict[str, Any] | None = None

    @model_validator(mode="after")
    def ensure_workflow_or_pipeline(self) -> CreateTaskTemplateRequest:
        if self.pipeline is not None and (self.workflow_id is not None or self.workflow_version is not None):
            raise ValueError("workflow_id/workflow_version cannot be used with pipeline")
        if self.pipeline is None and self.workflow_id is None:
            raise ValueError("Task template requires workflow_id or pipeline")
        return self


class UpdateTaskTemplateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    enabled: bool | None = None
    workflow_id: str | None = Field(default=None, min_length=1, max_length=200)
    workflow_version: str | int | None = None
    pipeline: CreateTaskPipelineRequest | None = None
    title_template: str | None = Field(default=None, max_length=500)
    metadata: dict[str, Any] | None = None

    @model_validator(mode="after")
    def ensure_workflow_or_pipeline(self) -> UpdateTaskTemplateRequest:
        if self.pipeline is not None and (self.workflow_id is not None or self.workflow_version is not None):
            raise ValueError("workflow_id/workflow_version cannot be used with pipeline")
        return self


class CreateTaskFromTemplateRequest(BaseModel):
    description: str = Field(min_length=1)


class TaskResponse(BaseModel):
    id: str
    project_id: str | None
    title: str
    description: str
    status: str
    workflow_id: str | None
    workflow_run_id: str | None
    workflow_definition_id: str | None
    workflow_definition_version: str | None
    workflow_definition_sha256: str | None
    created_at: str
    updated_at: str


class TaskParallelStatusResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    plan_id: str = Field(alias="planId")
    work_package_id: str | None = Field(default=None, alias="workPackageId")
    package_title: str | None = Field(default=None, alias="packageTitle")
    wave_id: str | None = Field(default=None, alias="waveId")
    parallel_group: str | None = Field(default=None, alias="parallelGroup")
    role: str | None = None
    lane_size: int | None = Field(default=None, alias="laneSize")
    is_parallel_candidate: bool = Field(default=False, alias="isParallelCandidate")
    included_in_execution: bool = Field(default=False, alias="includedInExecution")
    execution_run_id: str | None = Field(default=None, alias="executionRunId")
    execution_status: str | None = Field(default=None, alias="executionStatus")
    execution_attempt: int | None = Field(default=None, alias="executionAttempt")
    ready: bool | None = None
    blocked_reason: str | None = Field(default=None, alias="blockedReason")
    waiting_for_task_ids: list[str] | None = Field(default=None, alias="waitingForTaskIds")
    gate_stages: list[str] | None = Field(default=None, alias="gateStages")
    resource_key: str | None = Field(default=None, alias="resourceKey")
    conflicting_task_id: str | None = Field(default=None, alias="conflictingTaskId")
    conflict_reason: str | None = Field(default=None, alias="conflictReason")
    parallelization_hint: str | None = Field(default=None, alias="parallelizationHint")


class TaskSummary(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    project_id: str | None
    title: str
    status: str
    workflow_id: str | None
    workflow_run_id: str | None
    workflow_definition_id: str | None
    workflow_definition_version: str | None
    workflow_definition_sha256: str | None
    created_at: str
    updated_at: str
    parallel_status: TaskParallelStatusResponse | None = Field(default=None, alias="parallelStatus")


class TaskTemplatePipelineStepResponse(BaseModel):
    id: str
    template_id: str
    step_order: int
    step_key: str
    step_name: str
    workflow_id: str
    workflow_version: str | None
    created_at: str
    updated_at: str


class TaskTemplateResponse(BaseModel):
    id: str
    project_id: str
    name: str
    description: str | None
    enabled: bool
    execution_mode: str
    workflow_id: str | None
    workflow_version: str | None
    title_template: str
    metadata: dict[str, Any] | None
    pipeline_steps: list[TaskTemplatePipelineStepResponse] = Field(default_factory=list)
    created_at: str
    updated_at: str


class TaskEventResponse(BaseModel):
    id: int
    type: str
    message: str
    payload: dict[str, Any] | None
    created_at: str


class ArtifactResponse(BaseModel):
    id: int
    type: str
    name: str
    payload: dict[str, Any]
    workflow_run_id: str | None = None
    node_run_id: str | None = None
    idempotency_key: str | None = None
    created_at: str


class TaskPipelineStepResponse(BaseModel):
    id: str
    task_id: str
    step_order: int
    step_key: str
    step_name: str
    workflow_id: str
    workflow_version: str
    workflow_sha256: str
    plan_step_id: str | None
    instructions: str | None
    expected_output: str | None
    needs: list[str]
    metadata: dict[str, Any] | None
    created_at: str
    updated_at: str


class DiagnosticLogSummary(BaseModel):
    name: str
    size_bytes: int
    modified_at: str
    rotated: bool = False


class DiagnosticLogReadResponse(BaseModel):
    name: str
    size_bytes: int
    modified_at: str
    content: str
    tail_chars: int
    truncated: bool


class WorkflowRunResponse(BaseModel):
    id: str
    task_id: str
    workflow_id: str
    workflow_version: str
    workflow_sha256: str
    temporal_workflow_id: str | None
    temporal_run_id: str | None
    status: str
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    pipeline_step_order: int | None = None
    pipeline_step_key: str | None = None
    pipeline_step_name: str | None = None
    started_at: str | None
    completed_at: str | None
    created_at: str
    updated_at: str


class WorkflowNodeRunResponse(BaseModel):
    id: str
    workflow_run_id: str
    node_id: str
    node_type: str
    status: str
    attempt: int
    config: dict[str, Any] | None
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    started_at: str | None
    completed_at: str | None
    created_at: str
    updated_at: str


class TaskWorkItemMembershipResponse(BaseModel):
    work_item: WorkItemResponse
    link: WorkItemTaskLinkResponse


class TaskDetailResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task: TaskResponse
    events: list[TaskEventResponse]
    artifacts: list[ArtifactResponse]
    pipeline_steps: list[TaskPipelineStepResponse] = Field(default_factory=list)
    workflow_runs: list[WorkflowRunResponse] = Field(default_factory=list)
    workflow_node_runs: list[WorkflowNodeRunResponse] = Field(default_factory=list)
    work_items: list[TaskWorkItemMembershipResponse] = Field(default_factory=list)
    active_locks: list[ResourceLockResponse] = Field(default_factory=list, alias="activeLocks")
    resource_lock_blocking: dict[str, Any] | None = Field(default=None, alias="resourceLockBlocking")


class PatchQueueResponse(BaseModel):
    patchSets: list[dict[str, Any]] = Field(default_factory=list)
    pending: list[dict[str, Any]] = Field(default_factory=list)
    readyToApply: list[dict[str, Any]] = Field(default_factory=list)
    needsRepair: list[dict[str, Any]] = Field(default_factory=list)
    rejected: list[dict[str, Any]] = Field(default_factory=list)
    latestArbiterReport: dict[str, Any] | None = None
    validationIssues: list[dict[str, Any]] = Field(default_factory=list)
    source: str | None = None


class StartTaskResponse(BaseModel):
    task_id: str
    workflow_id: str
    status: str


class CancelTaskRequest(BaseModel):
    reason: str | None = None


class CancelTaskResponse(BaseModel):
    task_id: str
    workflow_id: str | None
    workflow_run_id: str | None
    status: str


class BatchStartTasksRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_ids: list[str] = Field(min_length=1, max_length=100)
    dry_run: bool = False

    @model_validator(mode="before")
    @classmethod
    def normalize_aliases(cls, data: object) -> object:
        if isinstance(data, dict):
            normalized = dict(data)
            if "taskIds" in normalized and "task_ids" not in normalized:
                normalized["task_ids"] = normalized["taskIds"]
            if "dryRun" in normalized and "dry_run" not in normalized:
                normalized["dry_run"] = normalized["dryRun"]
            return normalized
        return data


class BatchStartTaskFailureResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    code: str
    status_code: int = Field(alias="statusCode")
    message: str


class BatchStartTasksCountsResponse(BaseModel):
    requested: int
    started: int
    failed: int


class BatchStartTasksResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    project_id: str = Field(alias="projectId")
    requested_task_ids: list[str] = Field(alias="requestedTaskIds")
    started_task_ids: list[str] = Field(alias="startedTaskIds")
    started: list[StartTaskResponse] = Field(default_factory=list)
    failed: list[BatchStartTaskFailureResponse] = Field(default_factory=list)
    counts: BatchStartTasksCountsResponse
    dry_run: bool = Field(default=False, alias="dryRun")


class BatchDeleteTasksRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_ids: list[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def normalize_aliases(cls, data: object) -> object:
        if isinstance(data, dict):
            normalized = dict(data)
            if "taskIds" in normalized and "task_ids" not in normalized:
                normalized["task_ids"] = normalized["taskIds"]
            return normalized
        return data


class BatchDeleteTaskFailureResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    code: str
    status_code: int = Field(alias="statusCode")
    message: str


class BatchDeleteTasksCountsResponse(BaseModel):
    requested: int
    deleted: int
    failed: int


class BatchDeleteTasksResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    project_id: str = Field(alias="projectId")
    requested_task_ids: list[str] = Field(alias="requestedTaskIds")
    deleted_task_ids: list[str] = Field(alias="deletedTaskIds")
    failed: list[BatchDeleteTaskFailureResponse] = Field(default_factory=list)
    counts: BatchDeleteTasksCountsResponse


class BatchDeleteWorkItemsRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_ids: list[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def normalize_aliases(cls, data: object) -> object:
        if isinstance(data, dict):
            normalized = dict(data)
            if "workItemIds" in normalized and "work_item_ids" not in normalized:
                normalized["work_item_ids"] = normalized["workItemIds"]
            return normalized
        return data


class BatchDeleteWorkItemFailureResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    work_item_id: str = Field(alias="workItemId")
    code: str
    status_code: int = Field(alias="statusCode")
    message: str


class BatchDeleteWorkItemsCountsResponse(BaseModel):
    requested: int
    deleted: int
    failed: int


class BatchDeleteWorkItemsResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    project_id: str = Field(alias="projectId")
    requested_work_item_ids: list[str] = Field(alias="requestedWorkItemIds")
    deleted_work_item_ids: list[str] = Field(alias="deletedWorkItemIds")
    failed: list[BatchDeleteWorkItemFailureResponse] = Field(default_factory=list)
    counts: BatchDeleteWorkItemsCountsResponse


class TemplateTaskStartResponse(BaseModel):
    task_id: str
    workflow_id: str | None
    workflow_run_id: str | None = None
    status: str
    error: str | None = None


class CreateTaskFromTemplateResponse(BaseModel):
    template_id: str
    task: TaskResponse
    start: TemplateTaskStartResponse


class CreateBacklogItemRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1)
    source_type: str = Field(default="manual", min_length=1, max_length=100)
    source_id: str | None = Field(default=None, min_length=1, max_length=200)
    priority: int = 0
    risk_level: str = Field(default="LOW", min_length=1, max_length=50)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=500)


class BacklogItemResponse(BaseModel):
    id: str
    project_id: str
    title: str
    description: str
    source_type: str
    source_id: str
    rule_id: str | None
    window_start: str | None
    idempotency_key: str
    status: str
    priority: int
    risk_level: str
    claimed_at: str | None
    claimed_by: str | None
    claim_expires_at: str | None = None
    claim_attempts: int = 0
    task_id: str | None
    workflow_id: str | None
    workflow_run_id: str | None
    result_summary: str | None
    error: dict[str, Any] | None
    created_at: str
    updated_at: str


class RunSchedulerRequest(BaseModel):
    limit: int = Field(default=1, ge=1, le=20)


class RunSchedulerResponse(BaseModel):
    project_id: str
    claimed: int
    started: int
    skipped: int
    failed: int
    items: list[BacklogItemResponse]


AutomationRuleMode = Literal["propose-only", "approval-required", "shadow-auto-run", "auto-run-to-pr", "disabled"]


class CreateAutomationRuleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_type: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any] = Field(default_factory=dict)
    default_priority: int = 0
    default_risk_level: str = Field(default="LOW", min_length=1, max_length=50)
    enabled: bool = True
    mode: AutomationRuleMode = "propose-only"
    paused_until: str | None = Field(default=None, min_length=1, max_length=100)
    pause_reason: str | None = Field(default=None, min_length=1, max_length=1000)
    cooldown_until: str | None = Field(default=None, min_length=1, max_length=100)
    policy: dict[str, Any] = Field(default_factory=dict)


class AutomationRuleResponse(BaseModel):
    id: str
    project_id: str
    name: str
    source_type: str
    enabled: bool
    default_priority: int
    default_risk_level: str
    payload: dict[str, Any] | None
    mode: str
    paused_at: str | None
    paused_until: str | None
    pause_reason: str | None
    cooldown_until: str | None
    policy: dict[str, Any] | None
    created_at: str
    updated_at: str


class AutomationDecisionResponse(BaseModel):
    id: str
    project_id: str
    project_agent_id: str | None
    project_agent_run_id: str | None
    rule_id: str | None
    backlog_item_id: str | None
    candidate_id: str
    mode: str
    decision: str
    would_run: bool
    risk_level: str
    risk_reasons: list[Any] | None
    matched_allowlist: list[Any] | dict[str, Any] | None
    matched_denylist: list[Any] | dict[str, Any] | None
    budget_snapshot: dict[str, Any] | None
    concurrency_snapshot: dict[str, Any] | None
    storm_snapshot: dict[str, Any] | None
    cooldown_snapshot: dict[str, Any] | None
    trace: dict[str, Any] | None
    execution_status: str | None = None
    task_id: str | None = None
    workflow_id: str | None = None
    workflow_run_id: str | None = None
    branch_name: str | None = None
    pull_request_url: str | None = None
    pull_request_number: str | None = None
    verification_summary: dict[str, Any] | None = None
    artifacts_summary: dict[str, Any] | None = None
    usage_snapshot: dict[str, Any] | None = None
    execution_error: dict[str, Any] | None = None
    completed_at: str | None = None
    idempotency_key: str
    created_at: str


class FireAutomationRuleRequest(BaseModel):
    window_start: str = Field(min_length=1, max_length=100)
    trigger_type: str = Field(default="manual", min_length=1, max_length=50)


class SchedulerFiringResponse(BaseModel):
    id: str
    project_id: str
    rule_id: str | None
    trigger_type: str
    window_start: str
    idempotency_key: str
    status: str
    backlog_item_id: str | None
    task_id: str | None
    workflow_id: str | None
    workflow_run_id: str | None
    error: dict[str, Any] | None
    created_at: str
    updated_at: str
    completed_at: str | None
    backlog_item: BacklogItemResponse | None = None


class CreateProjectAgentRequest(BaseModel):
    mode: str = Field(default="ASSISTED", min_length=1, max_length=50)
    enabled: bool = True
    max_concurrent_tasks: int = Field(default=1, ge=1, le=20)
    daily_budget: float | None = Field(default=None, ge=0)
    next_wakeup_at: str | None = Field(default=None, min_length=1, max_length=100)
    settings: dict[str, Any] = Field(default_factory=dict)


class UpdateProjectAgentRequest(BaseModel):
    mode: str | None = Field(default=None, min_length=1, max_length=50)
    enabled: bool | None = None
    max_concurrent_tasks: int | None = Field(default=None, ge=1, le=20)
    daily_budget: float | None = Field(default=None, ge=0)
    next_wakeup_at: str | None = Field(default=None, min_length=1, max_length=100)
    state: str | None = Field(default=None, min_length=1, max_length=100)
    settings: dict[str, Any] | None = None


class ProjectAgentResponse(BaseModel):
    id: str
    project_id: str
    mode: str
    enabled: bool
    max_concurrent_tasks: int
    daily_budget: float | None
    next_wakeup_at: str | None
    last_observed_at: str | None
    state: str
    settings: dict[str, Any] | None
    created_at: str
    updated_at: str


class ProjectAgentRunResponse(BaseModel):
    id: str
    project_agent_id: str
    project_id: str
    trigger_type: str
    trigger_payload: dict[str, Any] | None
    idempotency_key: str
    status: str
    observation: dict[str, Any] | None
    decision: dict[str, Any] | None
    proposals_created: int
    tasks_started: int
    error: dict[str, Any] | None
    started_at: str | None
    completed_at: str | None
    created_at: str
    updated_at: str


class ProjectStateResponse(BaseModel):
    id: str
    project_id: str
    key: str
    value: dict[str, Any] | None
    source_run_id: str | None
    created_at: str
    updated_at: str


class StartProjectAgentResponse(BaseModel):
    project_agent_id: str
    workflow_id: str
    workflow_run_id: str | None
    status: str


class SignalProjectAgentRequest(BaseModel):
    trigger: dict[str, Any] = Field(default_factory=lambda: {"type": "manual"})


class SignalProjectAgentResponse(BaseModel):
    project_agent_id: str
    workflow_id: str
    status: str


class ApprovalRequestResponse(BaseModel):
    id: str
    project_id: str
    project_agent_id: str | None
    project_agent_run_id: str | None
    backlog_item_id: str | None
    task_id: str | None
    workflow_id: str | None
    workflow_run_id: str | None
    status: str
    risk_level: str
    risk_reason: str
    diff_summary: dict[str, Any] | None
    commands_to_run: dict[str, Any] | None
    files_to_modify: dict[str, Any] | None
    requested_by: str | None
    approved_by: str | None
    decision: str | None
    decision_reason: str | None
    requested_at: str
    decided_at: str | None
    expires_at: str | None
    metadata: dict[str, Any] | None
    created_at: str
    updated_at: str


ExecutionRunBlockedCategory = Literal["dependency", "resource", "capacity", "human", "hard_failed", "unknown"]
ExecutionRunNextAction = Literal[
    "wait_running_tasks",
    "continue_ready_tasks",
    "resolve_human_gate",
    "release_or_wait_resource_lock",
    "retry_failed_tasks",
    "cancel_available",
    "completed",
    "failed_terminal",
    "no_action_available",
]


class ExecutionRunBlockedDetailResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(alias="taskId")
    reason: str
    category: ExecutionRunBlockedCategory = "unknown"
    upstream_task_ids: list[str] | None = Field(default=None, alias="upstreamTaskIds")
    gate_stages: list[str] | None = Field(default=None, alias="gateStages")
    resource_key: str | None = Field(default=None, alias="resourceKey")
    conflicting_task_id: str | None = Field(default=None, alias="conflictingTaskId")
    conflict_reason: str | None = Field(default=None, alias="conflictReason")
    parallelization_hint: str | None = Field(default=None, alias="parallelizationHint")


class ExecutionRunNextActionResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    action: ExecutionRunNextAction
    label: str
    reason: str | None = None
    enabled: bool = False
    target_type: str | None = Field(default=None, alias="targetType")
    target_ids: list[str] = Field(default_factory=list, alias="targetIds")
    requires_human_approval: bool = Field(default=False, alias="requiresHumanApproval")


class ExecutionRunDetailResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    execution: WorkItemPlanExecutionRunResponse
    work_item: WorkItemResponse = Field(alias="workItem")
    plan: WorkItemPlanSummaryResponse | None = None
    tasks: list[TaskSummary] = Field(default_factory=list)
    running: list[TaskSummary] = Field(default_factory=list)
    succeeded: list[TaskSummary] = Field(default_factory=list)
    failed: list[TaskSummary] = Field(default_factory=list)
    blocked: list[TaskSummary] = Field(default_factory=list)
    skipped: list[TaskSummary] = Field(default_factory=list)
    blocked_details: list[ExecutionRunBlockedDetailResponse] = Field(default_factory=list, alias="blockedDetails")
    human_gates: list[ApprovalRequestResponse] = Field(default_factory=list, alias="humanGates")
    resource_locks: list[ResourceLockResponse] = Field(default_factory=list, alias="resourceLocks")
    retryable_task_ids: list[str] = Field(default_factory=list, alias="retryableTaskIds")
    cancellable: bool = False
    continuable: bool = False
    next_action: ExecutionRunNextActionResponse = Field(alias="nextAction")


class ApprovalDecisionRequest(BaseModel):
    decided_by: str = Field(min_length=1, max_length=200)
    reason: str | None = Field(default=None, min_length=1, max_length=1000)


class ApprovalDecisionResponse(BaseModel):
    approval_request: ApprovalRequestResponse
    project_agent_id: str | None = None
    workflow_id: str | None = None
    wake_status: str = "SKIPPED"


class HumanParticipationItemResponse(BaseModel):
    task: TaskSummary
    human_gate: ApprovalRequestResponse


class HumanParticipationResponse(BaseModel):
    items: list[HumanParticipationItemResponse]
    counts: dict[str, int]


class FailureReasonSummary(BaseModel):
    reason: str
    count: int
    source: str


class ApprovalWaitSummary(BaseModel):
    pending_count: int
    expired_count: int = 0
    max_wait_seconds: float | None = None
    average_wait_seconds: float | None = None
    next_expires_at: str | None = None


class ProjectAgentObservabilityResponse(BaseModel):
    project_id: str | None = None
    generated_at: str
    active_project_agents: int
    next_wakeup_at: str | None = None
    active_child_workflows: int
    backlog_counts: dict[str, int]
    active_backlog_breakdown: dict[str, int] = Field(default_factory=dict)
    concurrency: dict[str, int] = Field(default_factory=dict)
    schedule_lag_seconds: float | None = None
    oldest_backlog_age_seconds: float | None = None
    approval_wait: ApprovalWaitSummary
    worker: dict[str, Any]
    budget_usage: dict[str, float | int]
    policy_decisions: dict[str, Any] = Field(default_factory=dict)
    autonomous_prs: dict[str, Any] = Field(default_factory=dict)
    dead_letter_count: int
    top_failure_reasons: list[FailureReasonSummary]


class WorkflowDefinitionSummary(BaseModel):
    id: str
    version: str
    name: str
    description: str | None
    sha256: str
    is_active: bool
    is_builtin: bool
    can_delete: bool
    category: str = "default"
    pinned: bool = False
    created_at: str
    updated_at: str


class WorkflowDefinitionResponse(WorkflowDefinitionSummary):
    yaml_text: str
    normalized_json: dict[str, Any]


class CreateWorkflowRequest(BaseModel):
    yaml_text: str = Field(min_length=1)
    is_active: bool = False


class UpdateWorkflowDraftRequest(BaseModel):
    yaml_text: str = Field(min_length=1)


class UpdateWorkflowDisplayRequest(BaseModel):
    category: str | None = Field(default=None, max_length=100)
    pinned: bool | None = None

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, value: object) -> str | None:
        if value is None:
            return None
        category = str(value).strip()
        return category or "default"


class WorkflowDraftResponse(BaseModel):
    workflow_id: str
    yaml_text: str
    updated_at: str | None = None


class WorkflowEditableResponse(BaseModel):
    id: str
    active_version: str | None
    active: WorkflowDefinitionResponse | None
    draft: WorkflowDraftResponse | None
    versions: list[WorkflowDefinitionSummary]


class ValidateWorkflowRequest(BaseModel):
    yaml_text: str | None = Field(default=None, min_length=1)


class ValidateWorkflowResponse(BaseModel):
    valid: bool
    workflow_id: str | None = None
    workflow_version: str | None = None
    name: str | None = None
    sha256: str | None = None
    errors: list[str] = Field(default_factory=list)


class UpdateBackendProfilesRequest(BaseModel):
    yaml_text: str = Field(min_length=1)


class BackendProfilesResponse(BaseModel):
    path: str
    exists: bool
    yaml_text: str
    profiles: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


RuntimeLimitCapabilityName = Literal[
    "dependencies",
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
]


class RuntimeLimitsIsolationConcurrency(BaseModel):
    max_code_tasks_per_project: int = Field(default=1, ge=1, le=20)
    max_doc_test_tasks_per_project: int = Field(default=2, ge=1, le=50)


class RuntimeLimitsTaskExecutionConcurrency(BaseModel):
    max_running_tasks_per_project: int = Field(default=3, ge=1, le=100)
    max_running_tasks_per_work_item: int = Field(default=2, ge=1, le=100)
    max_code_tasks_per_project: int = Field(default=1, ge=1, le=20)
    max_doc_test_tasks_per_project: int = Field(default=2, ge=1, le=50)


class RuntimeLimitsTaskExecutionAutoExecution(BaseModel):
    enabled: bool = True
    scope: Literal["materialized_work_items"] = "materialized_work_items"


class RuntimeLimitsTaskExecution(BaseModel):
    concurrency: RuntimeLimitsTaskExecutionConcurrency = Field(
        default_factory=RuntimeLimitsTaskExecutionConcurrency
    )
    auto_execution: RuntimeLimitsTaskExecutionAutoExecution = Field(
        default_factory=RuntimeLimitsTaskExecutionAutoExecution
    )


class RuntimeLimitsIsolationLocks(BaseModel):
    exclusive_capabilities: list[RuntimeLimitCapabilityName] = Field(
        default_factory=lambda: [
            "dependencies",
            "database_schema",
            "auth",
            "ci_config",
            "release",
            "deployment",
        ]
    )
    path_module_locks_enabled: bool = True
    path_case_sensitive: bool = False
    max_predicted_paths: int = Field(default=20, ge=0, le=100)
    module_lock_roots: list[str] = Field(default_factory=lambda: ["app"])
    exact_path_locks: list[str] = Field(
        default_factory=lambda: [
            "pyproject.toml",
            "poetry.lock",
            "requirements.txt",
            "requirements-dev.txt",
            "package.json",
            "package-lock.json",
            "pnpm-lock.yaml",
            "yarn.lock",
            "uv.lock",
            "alembic.ini",
            ".github/workflows/**",
            ".gitlab-ci.yml",
            "Dockerfile",
            "docker-compose.yml",
            "docker-compose.yaml",
        ]
    )
    resource_lock_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    resource_lock_heartbeat_interval_seconds: int = Field(default=60, ge=10, le=3600)
    resource_lock_reclaim_batch_size: int = Field(default=200, ge=1, le=1000)
    human_gate_lock_strategy: Literal["hold"] = "hold"


class RuntimeLimitsIsolation(BaseModel):
    concurrency: RuntimeLimitsIsolationConcurrency = Field(
        default_factory=RuntimeLimitsIsolationConcurrency
    )
    locks: RuntimeLimitsIsolationLocks = Field(default_factory=RuntimeLimitsIsolationLocks)


class RuntimeLimitsWorkItemPlanning(BaseModel):
    total_timeout_seconds: float = Field(default=240, gt=0, le=3600)
    complexity_judge_timeout_seconds: float = Field(default=45, gt=0, le=3600)
    plan_generator_timeout_seconds: float = Field(default=150, gt=0, le=3600)
    invalid_output_repair_timeout_seconds: float = Field(default=45, gt=0, le=3600)
    terminate_grace_seconds: float = Field(default=5, ge=0, le=300)
    kill_grace_seconds: float = Field(default=5, ge=0, le=300)
    pipe_drain_grace_seconds: float = Field(default=3, ge=0, le=300)
    max_invalid_output_repairs: int = Field(default=1, ge=0, le=10)

    @model_validator(mode="after")
    def validate_role_timeouts(self) -> RuntimeLimitsWorkItemPlanning:
        for name in (
            "complexity_judge_timeout_seconds",
            "plan_generator_timeout_seconds",
            "invalid_output_repair_timeout_seconds",
        ):
            if getattr(self, name) > self.total_timeout_seconds:
                raise ValueError(f"{name} must not exceed total_timeout_seconds")
        return self


class RuntimeLimitsWorkItemPlanningPatch(BaseModel):
    total_timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    complexity_judge_timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    plan_generator_timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    invalid_output_repair_timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    terminate_grace_seconds: float | None = Field(default=None, ge=0, le=300)
    kill_grace_seconds: float | None = Field(default=None, ge=0, le=300)
    pipe_drain_grace_seconds: float | None = Field(default=None, ge=0, le=300)
    max_invalid_output_repairs: int | None = Field(default=None, ge=0, le=10)


class RuntimeLimitsValues(BaseModel):
    agent_backend_timeout_seconds: int = Field(ge=1, le=3600)
    task_graph_activity_timeout_seconds: int = Field(ge=1, le=3600)
    task_execution: RuntimeLimitsTaskExecution = Field(default_factory=RuntimeLimitsTaskExecution)
    work_item_planning: RuntimeLimitsWorkItemPlanning = Field(
        default_factory=RuntimeLimitsWorkItemPlanning
    )
    code_task_isolation: RuntimeLimitsIsolation = Field(default_factory=RuntimeLimitsIsolation)


class UpdateRuntimeLimitsRequest(BaseModel):
    agent_backend_timeout_seconds: int | None = Field(default=None, ge=1, le=3600)
    task_graph_activity_timeout_seconds: int | None = Field(default=None, ge=1, le=3600)
    task_execution: RuntimeLimitsTaskExecution | None = None
    work_item_planning: RuntimeLimitsWorkItemPlanningPatch | None = None
    code_task_isolation: RuntimeLimitsIsolation | None = None


class RuntimeLimitsResponse(BaseModel):
    path: str
    exists: bool
    limits: RuntimeLimitsValues
    yaml_text: str
    errors: list[str] = Field(default_factory=list)


HumanGateModeValue = Literal["always_skip", "policy_based", "always_require"]


class WorkItemPlanningHumanGateConfigValues(BaseModel):
    human_gate_mode: HumanGateModeValue = "policy_based"


class TaskWorkflowHumanGateConfigValues(BaseModel):
    human_gate_mode: HumanGateModeValue = "policy_based"
    auto_decided_by: str = Field(default="human_gate_policy", min_length=1)
    auto_decision_reason: str = Field(default="Skipped by Human Gate policy.", min_length=1)
    gate_types: dict[str, HumanGateModeValue] = Field(
        default_factory=lambda: {
            "requirement_confirmation": "always_skip",
            "requirement_analysis_review": "always_skip",
            "diff_review": "always_require",
            "patch_review": "always_require",
        }
    )


class HumanGatePolicyConfigValues(BaseModel):
    work_item_planning: WorkItemPlanningHumanGateConfigValues = Field(
        default_factory=WorkItemPlanningHumanGateConfigValues
    )
    task_workflow: TaskWorkflowHumanGateConfigValues = Field(
        default_factory=TaskWorkflowHumanGateConfigValues
    )


class UpdateHumanGatePolicyConfigRequest(HumanGatePolicyConfigValues):
    pass


class HumanGatePolicyConfigResponse(BaseModel):
    path: str
    exists: bool
    config: HumanGatePolicyConfigValues
    yaml_text: str
    errors: list[str] = Field(default_factory=list)


class ValidateBackendProfilesResponse(BaseModel):
    valid: bool
    profiles: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


class BuiltinNodeResponse(BaseModel):
    key: str
    title: str | None
    description: str | None
    category: str | None
    stage: str
    artifact_type: str
    capabilities: list[str]
    side_effect_level: str
    output_artifacts: list[str]
    config_schema: dict[str, Any]


class AgentBackendResponse(BaseModel):
    type: str
    title: str
    description: str
    capabilities: list[str]
    builtin_node_key: str
    config_schema: dict[str, Any]
    example_config: dict[str, Any]
    workflow_example: str

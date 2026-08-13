from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.config import Settings, get_settings, resolve_app_path
from app.db.connection import is_sqlite_busy_error, open_connection, retry_sqlite_busy
from app.db.schema import (
    DEFAULT_PROJECT_BRANCH,
    DEFAULT_PROJECT_DESCRIPTION,
    DEFAULT_PROJECT_ID,
    DEFAULT_PROJECT_NAME,
)
from app.integrations.requirement_planning import ProjectContextProvider
from app.platform_nodes.builtins import generic as patch_generic
from app.platform_nodes.builtins.current_graph import build_default_registry
from app.platform_nodes.runtime_limits import resolve_runtime_limits
from app.work_item_human_gate_config import resolve_human_gate_policy_config
from app.work_item_plan_integration_state import (
    legacy_work_item_plan_integration_state_key,
    work_item_plan_integration_state_key,
)
from app.workflows.execution_scope import build_workflow_materialized_execution_scope
from app.workflows.isolation import (
    ExecutionScopeError,
    materialized_hints_to_isolation_plan,
    normalize_declared_paths,
    normalize_materialized_execution_hints,
    resource_lock_specs_conflict,
    resource_locks_for_isolation_plan,
    task_execution_bucket_for_materialized_hints,
)
from app.workflows.loader import (
    BUILTIN_WORKFLOW_PATHS,
    load_workflow_yaml_text,
    workflow_normalized_json,
    workflow_sha256,
)
from app.workflows.validator import validate_workflow
from requirement_planning.adapters.claude_cli import ClaudeCliAgentConfig, ClaudeCliAgentRuntime
from requirement_planning.agents import (
    AgentPlanningResult,
    AgentRunTrace,
    PlanningAgentRuntime,
    PlanningExecutionBudget,
    plan_work_item_with_runtime,
)
from requirement_planning.agents.conversion import to_json_safe
from requirement_planning.core import (
    ACCEPTANCE_TEST_SKELETON_ARTIFACT,
    SPEC_FREEZE_ARTIFACT,
    SPEC_FREEZE_GATE_STAGE_MARKER,
    ExecutionPlanCompilerError,
    ExecutionPlanSchemaError,
    FinalPlan,
    PlanningHumanGateMode,
    PlanStepDraft,
    RequirementInput,
    SemanticQualityResult,
    acceptance_test_skeleton_to_wire,
    apply_human_gate_policy,
    compile_execution_plan,
    default_planning_policy,
    execution_plan_to_wire,
    plan_requirement_rule_only,
    resolve_planning_language,
    should_compile_execution_plan,
    spec_freeze_policy_for_plan,
    spec_freeze_to_wire,
    validate_execution_plan_wire,
    validate_fallback_plan_quality,
    validate_plan,
)

TASK_STATUS_CREATED = "CREATED"
TASK_STATUS_QUEUED = "QUEUED"
TASK_STATUS_RUNNING = "RUNNING"
TASK_STATUS_SUCCEEDED = "SUCCEEDED"
TASK_STATUS_FAILED = "FAILED"
TASK_STATUS_RETRY_LATER = "RETRY_LATER"
TASK_STATUS_NEEDS_HUMAN = "NEEDS_HUMAN"
TASK_STATUS_WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK = "BLOCKED_BY_RESOURCE_LOCK"
TASK_STATUS_DEAD_LETTER = "DEAD_LETTER"
TASK_STATUS_CANCELLED = "CANCELLED"

STARTABLE_STATUSES = {TASK_STATUS_CREATED, TASK_STATUS_FAILED, TASK_STATUS_RETRY_LATER}
TASK_CANCELLABLE_STATUSES = {
    TASK_STATUS_QUEUED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_WAITING_FOR_APPROVAL,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
}
TASK_TERMINAL_STATUSES = {
    TASK_STATUS_SUCCEEDED,
    TASK_STATUS_FAILED,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DEAD_LETTER,
}
TASK_BLOCKED_STATUSES = {
    TASK_STATUS_NEEDS_HUMAN,
    TASK_STATUS_WAITING_FOR_APPROVAL,
    TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
}

WORKFLOW_RUN_CREATED = "CREATED"
WORKFLOW_RUN_QUEUED = "QUEUED"
WORKFLOW_RUN_RUNNING = "RUNNING"
WORKFLOW_RUN_SUCCEEDED = "SUCCEEDED"
WORKFLOW_RUN_FAILED = "FAILED"
WORKFLOW_RUN_RETRY_LATER = "RETRY_LATER"
WORKFLOW_RUN_NEEDS_HUMAN = "NEEDS_HUMAN"
WORKFLOW_RUN_WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
WORKFLOW_RUN_BLOCKED_BY_RESOURCE_LOCK = "BLOCKED_BY_RESOURCE_LOCK"
WORKFLOW_RUN_DEAD_LETTER = "DEAD_LETTER"
WORKFLOW_RUN_CANCELLED = "CANCELLED"
WORKFLOW_RUN_TERMINAL_STATUSES = {
    WORKFLOW_RUN_SUCCEEDED,
    WORKFLOW_RUN_FAILED,
    WORKFLOW_RUN_CANCELLED,
    WORKFLOW_RUN_DEAD_LETTER,
}

NODE_RUN_PENDING = "PENDING"
NODE_RUN_RUNNING = "RUNNING"
NODE_RUN_SUCCEEDED = "SUCCEEDED"
NODE_RUN_FAILED = "FAILED"
NODE_RUN_SKIPPED = "SKIPPED"

BACKLOG_STATUS_PENDING = "PENDING"
BACKLOG_STATUS_CLAIMED = "CLAIMED"
BACKLOG_STATUS_QUEUED = "QUEUED"
BACKLOG_STATUS_RUNNING = "RUNNING"
BACKLOG_STATUS_SUCCEEDED = "SUCCEEDED"
BACKLOG_STATUS_FAILED = "FAILED"
BACKLOG_STATUS_RETRY_LATER = "RETRY_LATER"
BACKLOG_STATUS_NEEDS_HUMAN = "NEEDS_HUMAN"
BACKLOG_STATUS_WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK = "BLOCKED_BY_RESOURCE_LOCK"
BACKLOG_STATUS_DEAD_LETTER = "DEAD_LETTER"
BACKLOG_STATUS_CANCELLED = "CANCELLED"
BACKLOG_TERMINAL_STATUSES = {
    BACKLOG_STATUS_SUCCEEDED,
    BACKLOG_STATUS_FAILED,
    BACKLOG_STATUS_CANCELLED,
    BACKLOG_STATUS_DEAD_LETTER,
}
BACKLOG_BLOCKED_STATUSES = {
    BACKLOG_STATUS_NEEDS_HUMAN,
    BACKLOG_STATUS_WAITING_FOR_APPROVAL,
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
}

WORKFLOW_START_OUTBOX_PENDING = "PENDING"
WORKFLOW_START_OUTBOX_STARTING = "STARTING"
WORKFLOW_START_OUTBOX_ACKED = "ACKED"
WORKFLOW_START_OUTBOX_FAILED = "FAILED"

SIDE_EFFECT_RUNNING = "RUNNING"
SIDE_EFFECT_COMPLETED = "COMPLETED"
SIDE_EFFECT_FAILED = "FAILED"

DEFAULT_BACKLOG_CLAIM_LEASE_SECONDS = 300
DEFAULT_WORKFLOW_START_OUTBOX_LOCK_SECONDS = 60
DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS = 5
MAX_PERSISTED_TEXT_BYTES = 16_384
MAX_PERSISTED_JSON_BYTES = 65_536
MAX_PERSISTED_LIST_ITEMS = 200
MAX_PERSISTED_DICT_ITEMS = 200

SCHEDULER_FIRING_RUNNING = "RUNNING"
SCHEDULER_FIRING_SUCCEEDED = "SUCCEEDED"
SCHEDULER_FIRING_SKIPPED = "SKIPPED"
SCHEDULER_FIRING_FAILED = "FAILED"

PROJECT_AGENT_MODE_ASSISTED = "ASSISTED"
AUTOMATION_MODE_PROPOSE_ONLY = "propose-only"
AUTOMATION_MODE_APPROVAL_REQUIRED = "approval-required"
AUTOMATION_MODE_SHADOW_AUTO_RUN = "shadow-auto-run"
AUTOMATION_MODE_AUTO_RUN_TO_PR = "auto-run-to-pr"
AUTOMATION_MODE_DISABLED = "disabled"
AUTOMATION_RULE_MODES = {
    AUTOMATION_MODE_PROPOSE_ONLY,
    AUTOMATION_MODE_APPROVAL_REQUIRED,
    AUTOMATION_MODE_SHADOW_AUTO_RUN,
    AUTOMATION_MODE_AUTO_RUN_TO_PR,
    AUTOMATION_MODE_DISABLED,
}
AUTOMATION_DECISION_WOULD_RUN = "would_run"
AUTOMATION_DECISION_PROPOSAL_ONLY = "proposal_only"
AUTOMATION_DECISION_APPROVAL_REQUIRED = "approval_required"
AUTOMATION_DECISION_BLOCKED = "blocked"
AUTOMATION_DECISION_DELAYED = "delayed"
AUTOMATION_DECISION_DISABLED = "disabled"
AUTOMATION_EXECUTION_STARTED = "STARTED"
AUTOMATION_EXECUTION_SUCCEEDED = "SUCCEEDED"
AUTOMATION_EXECUTION_FAILED = "FAILED"
AUTOMATION_EXECUTION_STATUSES = {
    AUTOMATION_EXECUTION_STARTED,
    AUTOMATION_EXECUTION_SUCCEEDED,
    AUTOMATION_EXECUTION_FAILED,
}
PROJECT_AGENT_STATE_IDLE = "IDLE"
PROJECT_AGENT_STATE_RUNNING = "RUNNING"
PROJECT_AGENT_STATE_DISABLED = "DISABLED"
PROJECT_AGENT_RUN_RUNNING = "RUNNING"
PROJECT_AGENT_RUN_SUCCEEDED = "SUCCEEDED"
PROJECT_AGENT_RUN_FAILED = "FAILED"

APPROVAL_STATUS_PENDING = "PENDING"
APPROVAL_STATUS_APPROVED = "APPROVED"
APPROVAL_STATUS_REJECTED = "REJECTED"
APPROVAL_STATUS_CHANGES_REQUESTED = "CHANGES_REQUESTED"
APPROVAL_STATUS_EXPIRED = "EXPIRED"
APPROVAL_TERMINAL_STATUSES = {
    APPROVAL_STATUS_APPROVED,
    APPROVAL_STATUS_REJECTED,
    APPROVAL_STATUS_CHANGES_REQUESTED,
    APPROVAL_STATUS_EXPIRED,
}
SPEC_FREEZE_GATE_STAGE = "before_execution"
SPEC_FREEZE_GATE_REASON = "Spec Freeze approval required before implementation."
SPEC_FREEZE_GATE_MARKER = SPEC_FREEZE_GATE_STAGE_MARKER

WORK_ITEM_STATUS_DRAFT = "draft"
WORK_ITEM_STATUS_PLANNING = "planning"
WORK_ITEM_STATUS_AWAITING_APPROVAL = "awaiting_approval"
WORK_ITEM_STATUS_PLAN_DEGRADED = "plan_degraded"
WORK_ITEM_STATUS_APPROVED = "approved"
WORK_ITEM_STATUS_MATERIALIZING = "materializing"
WORK_ITEM_STATUS_RUNNING = "running"
WORK_ITEM_STATUS_WAITING = "waiting"
WORK_ITEM_STATUS_COMPLETED = "completed"
WORK_ITEM_STATUS_FAILED = "failed"
WORK_ITEM_STATUS_PARTIALLY_FAILED = "partially_failed"
WORK_ITEM_STATUS_CANCELLED = "cancelled"
WorkItemPlanProgressCallback = Callable[[str, dict[str, Any]], None]


WORK_ITEM_STATUSES = {
    WORK_ITEM_STATUS_DRAFT,
    WORK_ITEM_STATUS_PLANNING,
    WORK_ITEM_STATUS_AWAITING_APPROVAL,
    WORK_ITEM_STATUS_PLAN_DEGRADED,
    WORK_ITEM_STATUS_APPROVED,
    WORK_ITEM_STATUS_MATERIALIZING,
    WORK_ITEM_STATUS_RUNNING,
    WORK_ITEM_STATUS_WAITING,
    WORK_ITEM_STATUS_COMPLETED,
    WORK_ITEM_STATUS_FAILED,
    WORK_ITEM_STATUS_PARTIALLY_FAILED,
    WORK_ITEM_STATUS_CANCELLED,
}

WORK_ITEM_PLAN_STATUS_PROPOSED = "proposed"
WORK_ITEM_PLAN_STATUS_DEGRADED = "degraded"
WORK_ITEM_PLAN_STATUS_APPROVED = "approved"
WORK_ITEM_PLAN_STATUS_REJECTED = "rejected"
WORK_ITEM_PLAN_STATUS_SUPERSEDED = "superseded"
WORK_ITEM_PLAN_STATUS_MATERIALIZED = "materialized"
WORK_ITEM_PLAN_STATUSES = {
    WORK_ITEM_PLAN_STATUS_PROPOSED,
    WORK_ITEM_PLAN_STATUS_DEGRADED,
    WORK_ITEM_PLAN_STATUS_APPROVED,
    WORK_ITEM_PLAN_STATUS_REJECTED,
    WORK_ITEM_PLAN_STATUS_SUPERSEDED,
    WORK_ITEM_PLAN_STATUS_MATERIALIZED,
}

WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING = "running"
WORK_ITEM_PLAN_GENERATION_ATTEMPT_SUCCEEDED = "succeeded"
WORK_ITEM_PLAN_GENERATION_ATTEMPT_FAILED = "failed"

WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT = "temporal_parent_workflow"
WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER = "service_scheduler"
WORK_ITEM_PLAN_EXECUTION_FAILURE_POLICY_FAIL_FAST = "fail_fast"
WORK_ITEM_PLAN_EXECUTION_STATUS_RUNNING = "running"
WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED = "completed"
WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED = "failed"
WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED = "partial_failed"
WORK_ITEM_PLAN_EXECUTION_STATUS_BLOCKED = "blocked"
WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING = "cancelling"
WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED = "cancelled"
WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES = {
    WORK_ITEM_PLAN_EXECUTION_STATUS_RUNNING,
    WORK_ITEM_PLAN_EXECUTION_STATUS_BLOCKED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING,
}
WORK_ITEM_PLAN_EXECUTION_TERMINAL_STATUSES = {
    WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED,
    WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED,
}

EXECUTION_PACKAGE_STATUS_PLANNED = "planned"
EXECUTION_PACKAGE_STATUS_READY = "ready"
EXECUTION_PACKAGE_STATUS_BLOCKED = "blocked"
EXECUTION_PACKAGE_STATUS_MATERIALIZING = "materializing"
EXECUTION_PACKAGE_STATUS_MATERIALIZED = "materialized"
EXECUTION_PACKAGE_STATUS_RUNNING = "running"
EXECUTION_PACKAGE_STATUS_SUCCEEDED = "succeeded"
EXECUTION_PACKAGE_STATUS_FAILED = "failed"
EXECUTION_PACKAGE_STATUS_CANCELLED = "cancelled"
EXECUTION_PACKAGE_STATUSES = {
    EXECUTION_PACKAGE_STATUS_PLANNED,
    EXECUTION_PACKAGE_STATUS_READY,
    EXECUTION_PACKAGE_STATUS_BLOCKED,
    EXECUTION_PACKAGE_STATUS_MATERIALIZING,
    EXECUTION_PACKAGE_STATUS_MATERIALIZED,
    EXECUTION_PACKAGE_STATUS_RUNNING,
    EXECUTION_PACKAGE_STATUS_SUCCEEDED,
    EXECUTION_PACKAGE_STATUS_FAILED,
    EXECUTION_PACKAGE_STATUS_CANCELLED,
}

SPEC_FREEZE_STATUS_DRAFT = "draft"
SPEC_FREEZE_STATUS_APPROVED = "approved"
SPEC_FREEZE_STATUS_REJECTED = "rejected"
SPEC_FREEZE_STATUS_SUPERSEDED = "superseded"
SPEC_FREEZE_STATUSES = {
    SPEC_FREEZE_STATUS_DRAFT,
    SPEC_FREEZE_STATUS_APPROVED,
    SPEC_FREEZE_STATUS_REJECTED,
    SPEC_FREEZE_STATUS_SUPERSEDED,
}

PATCH_SET_STATUS_PENDING = "pending"
PATCH_SET_STATUS_APPLYING = "applying"
PATCH_SET_STATUS_APPLIED = "applied"
PATCH_SET_STATUS_REJECTED = "rejected"
PATCH_SET_STATUS_NEEDS_REPAIR = "needs_repair"
PATCH_SET_STATUS_SUPERSEDED = "superseded"
PATCH_SET_STATUSES = {
    PATCH_SET_STATUS_PENDING,
    PATCH_SET_STATUS_APPLYING,
    PATCH_SET_STATUS_APPLIED,
    PATCH_SET_STATUS_REJECTED,
    PATCH_SET_STATUS_NEEDS_REPAIR,
    PATCH_SET_STATUS_SUPERSEDED,
}
PATCH_SET_RETRYABLE_STATUSES = {PATCH_SET_STATUS_REJECTED, PATCH_SET_STATUS_NEEDS_REPAIR}
PATCH_SET_SUPERSEDABLE_STATUSES = {
    PATCH_SET_STATUS_PENDING,
    PATCH_SET_STATUS_REJECTED,
    PATCH_SET_STATUS_NEEDS_REPAIR,
}

PATCH_APPLY_ATTEMPT_STATUS_STARTED = "started"
PATCH_APPLY_ATTEMPT_STATUS_APPLIED = "applied"
PATCH_APPLY_ATTEMPT_STATUS_CONFLICT = "conflict"
PATCH_APPLY_ATTEMPT_STATUS_TEST_FAILED = "test_failed"
PATCH_APPLY_ATTEMPT_STATUS_SPEC_DRIFT = "spec_drift"
PATCH_APPLY_ATTEMPT_STATUS_STALE_BASE = "stale_base"
PATCH_APPLY_ATTEMPT_STATUS_REJECTED = "rejected"
PATCH_APPLY_ATTEMPT_STATUS_ROLLED_BACK = "rolled_back"
PATCH_APPLY_ATTEMPT_STATUSES = {
    PATCH_APPLY_ATTEMPT_STATUS_STARTED,
    PATCH_APPLY_ATTEMPT_STATUS_APPLIED,
    PATCH_APPLY_ATTEMPT_STATUS_CONFLICT,
    PATCH_APPLY_ATTEMPT_STATUS_TEST_FAILED,
    PATCH_APPLY_ATTEMPT_STATUS_SPEC_DRIFT,
    PATCH_APPLY_ATTEMPT_STATUS_STALE_BASE,
    PATCH_APPLY_ATTEMPT_STATUS_REJECTED,
    PATCH_APPLY_ATTEMPT_STATUS_ROLLED_BACK,
}

INTEGRATION_RUN_STATUS_PENDING = "pending"
INTEGRATION_RUN_STATUS_RUNNING = "running"
INTEGRATION_RUN_STATUS_PAUSED_FOR_DRIFT = "paused_for_drift"
INTEGRATION_RUN_STATUS_NEEDS_REPAIR = "needs_repair"
INTEGRATION_RUN_STATUS_VERIFYING = "verifying"
INTEGRATION_RUN_STATUS_PASSED = "passed"
INTEGRATION_RUN_STATUS_FAILED = "failed"
INTEGRATION_RUN_STATUS_CANCELLED = "cancelled"
INTEGRATION_RUN_ACTIVE_STATUSES = {
    INTEGRATION_RUN_STATUS_PENDING,
    INTEGRATION_RUN_STATUS_RUNNING,
    INTEGRATION_RUN_STATUS_PAUSED_FOR_DRIFT,
    INTEGRATION_RUN_STATUS_VERIFYING,
}
INTEGRATION_RUN_STATUSES = {
    *INTEGRATION_RUN_ACTIVE_STATUSES,
    INTEGRATION_RUN_STATUS_NEEDS_REPAIR,
    INTEGRATION_RUN_STATUS_PASSED,
    INTEGRATION_RUN_STATUS_FAILED,
    INTEGRATION_RUN_STATUS_CANCELLED,
}

FULL_VERIFICATION_STATUS_STARTED = "started"
FULL_VERIFICATION_STATUS_PASSED = "passed"
FULL_VERIFICATION_STATUS_FAILED = "failed"
FULL_VERIFICATION_STATUS_CANCELLED = "cancelled"
FULL_VERIFICATION_STATUSES = {
    FULL_VERIFICATION_STATUS_STARTED,
    FULL_VERIFICATION_STATUS_PASSED,
    FULL_VERIFICATION_STATUS_FAILED,
    FULL_VERIFICATION_STATUS_CANCELLED,
}

REPAIR_PACKAGE_STATUS_PENDING = "pending"
REPAIR_PACKAGE_STATUS_MATERIALIZED = "materialized"
REPAIR_PACKAGE_STATUS_RUNNING = "running"
REPAIR_PACKAGE_STATUS_RESOLVED = "resolved"
REPAIR_PACKAGE_STATUS_EXHAUSTED = "exhausted"
REPAIR_PACKAGE_STATUS_CANCELLED = "cancelled"
REPAIR_PACKAGE_STATUSES = {
    REPAIR_PACKAGE_STATUS_PENDING,
    REPAIR_PACKAGE_STATUS_MATERIALIZED,
    REPAIR_PACKAGE_STATUS_RUNNING,
    REPAIR_PACKAGE_STATUS_RESOLVED,
    REPAIR_PACKAGE_STATUS_EXHAUSTED,
    REPAIR_PACKAGE_STATUS_CANCELLED,
}

RESOURCE_LOCK_ACTIVE = "ACTIVE"
RESOURCE_LOCK_RELEASED = "RELEASED"
RESOURCE_LOCK_EXPIRED = "EXPIRED"
RESOURCE_LOCK_EXCLUSIVE = "exclusive"
RESOURCE_LOCK_SHARED = "shared"
RESOURCE_LOCK_MODES = {RESOURCE_LOCK_EXCLUSIVE, RESOURCE_LOCK_SHARED}

DEFAULT_WORKFLOW_DEFINITION_ID = "default_builtin"

RUNTIME_COMPONENT_OK = "ok"
RUNTIME_COMPONENT_STOPPED = "stopped"
RUNTIME_COMPONENT_FAILED = "failed"
RUNTIME_COMPONENT_STALE = "stale"
RUNTIME_COMPONENT_UNAVAILABLE = "unavailable"

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class ProjectRecord:
    id: str
    name: str
    repo_path: str
    description: str | None
    default_branch: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class UserRecord:
    id: str
    display_name: str
    email: str | None
    external_id: str | None
    role: str
    active: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ProjectMembershipRecord:
    id: str
    project_id: str
    user_id: str
    role: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class AuditEventRecord:
    id: str
    actor_user_id: str | None
    actor_display: str | None
    action: str
    target_type: str
    target_id: str | None
    project_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    reason: str | None
    request_id: str | None
    status: str
    created_at: str


@dataclass(frozen=True)
class ProjectAgentRecord:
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


@dataclass(frozen=True)
class TaskRecord:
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


@dataclass(frozen=True)
class EventRecord:
    id: int
    task_id: str
    type: str
    message: str
    payload: dict[str, Any] | None
    created_at: str


@dataclass(frozen=True)
class ArtifactRecord:
    id: int
    task_id: str
    type: str
    name: str
    payload: dict[str, Any]
    workflow_run_id: str | None
    node_run_id: str | None
    idempotency_key: str | None
    created_at: str


@dataclass(frozen=True)
class TaskPipelineStepRecord:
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


@dataclass(frozen=True)
class TaskTemplateRecord:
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
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class TaskTemplatePipelineStepRecord:
    id: str
    template_id: str
    step_order: int
    step_key: str
    step_name: str
    workflow_id: str
    workflow_version: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class TaskDetail:
    task: TaskRecord
    events: list[EventRecord]
    artifacts: list[ArtifactRecord]
    pipeline_steps: list[TaskPipelineStepRecord]
    workflow_runs: list[WorkflowRunRecord]
    workflow_node_runs: list[WorkflowNodeRunRecord]


@dataclass(frozen=True)
class WorkItemExecutionContext:
    work_item: WorkItemRecord
    current_plan: WorkItemPlanRecord | None
    steps: list[WorkItemPlanStepRecord]
    task_links: list[WorkItemTaskLinkRecord]
    tasks: list[TaskRecord]
    task_dependencies: list[TaskDependencyRecord]
    pipeline_steps: list[TaskPipelineStepRecord]
    workflow_runs: list[WorkflowRunRecord]
    workflow_node_runs: list[WorkflowNodeRunRecord]
    artifacts: list[ArtifactRecord]
    planning_approvals: list[PlanningApprovalRecord]
    active_resource_locks: list[ResourceLockRecord]
    planning_traces: list[PlanningAgentRunTraceRecord]


@dataclass(frozen=True)
class MaterializedPlanTaskReadinessRecord:
    link: WorkItemTaskLinkRecord
    task: TaskRecord
    unsatisfied_dependencies: list[TaskDependencyRecord]
    unintegrated_dependencies: list[TaskDependencyRecord] = field(default_factory=list)


@dataclass(frozen=True)
class MaterializedPlanReadyCandidate:
    project_id: str
    work_item_id: str
    plan_id: str


@dataclass(frozen=True)
class WorkItemPlanExecutionRunRecord:
    work_item_id: str
    plan_id: str
    schema_version: int
    mode: str
    workflow_id: str | None
    workflow_run_id: str | None
    status: str
    failure_policy: str
    max_parallel: int | None
    started_at: str | None
    completed_at: str | None
    running_task_ids: list[str]
    succeeded_task_ids: list[str]
    failed_task_ids: list[str]
    blocked_task_ids: list[str]
    blocked_task_details: list[dict[str, Any]]
    skipped_task_ids: list[str]
    last_batch_task_ids: list[str]
    selected_task_ids: list[str]
    start_mode: str | None
    last_error: dict[str, Any] | None
    attempt: int
    counts: dict[str, int]


@dataclass(frozen=True)
class WorkItemRecord:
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


@dataclass(frozen=True)
class WorkItemPlanRecord:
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
    semantic_quality_status: str | None
    semantic_quality_errors: list[Any] | None
    execution_plan_status: str | None
    created_by: str | None
    created_at: str
    updated_at: str
    approved_at: str | None
    rejected_at: str | None
    superseded_at: str | None


@dataclass(frozen=True)
class WorkItemPlanStepRecord:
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


@dataclass(frozen=True)
class WorkItemPlanDetail:
    work_item: WorkItemRecord
    plan: WorkItemPlanRecord
    steps: list[WorkItemPlanStepRecord]


@dataclass(frozen=True)
class WorkItemPlanActionEligibility:
    allowed: bool
    reason: str | None = None


@dataclass(frozen=True)
class WorkItemPlanTraceSummary:
    role: str
    provider: str
    started_at: str
    finished_at: str
    duration_ms: int
    exit_code: int | None
    parse_status: str
    schema_validation_status: str
    fallback_used: str | None
    error_summary: str | None
    configured_timeout_seconds: float | None
    attempt_duration_ms: int | None
    attempt_outcome: str | None
    timeout_phase: str | None
    termination_status: str | None
    observation_limitations: list[str]


@dataclass(frozen=True)
class WorkItemPlanGenerationStatus:
    source: str
    outcome: str | None
    degraded: bool
    agent_status: str
    failure_stage: str | None
    failure_code: str | None
    failure_reason: str | None
    fallback_used: bool
    fallback_persisted: bool | None
    semantic_quality_status: str
    execution_plan_status: str
    execution_plan_compiled: bool | None
    plan_generator_invoked: bool | None
    configured_timeout_seconds: float | None
    actual_duration_ms: int | None
    timeout_phase: str | None
    termination_status: str | None
    regenerate: WorkItemPlanActionEligibility
    approve: WorkItemPlanActionEligibility
    materialize: WorkItemPlanActionEligibility
    traces: list[WorkItemPlanTraceSummary]
    inferred_fields: list[str]


@dataclass(frozen=True)
class WorkItemPlanGenerationAttemptRecord:
    id: str
    project_id: str
    work_item_id: str
    job_id: str | None
    status: str
    outcome: str | None
    created_by: str | None
    started_at: str
    completed_at: str | None
    plan_id: str | None
    error: dict[str, Any] | None
    metadata: dict[str, Any] | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkItemPlanGenerationPreparation:
    work_item: WorkItemRecord
    attempt_id: str
    previous_status: str
    previous_plan_id: str | None


@dataclass(frozen=True)
class ReparallelizeWorkItemPlanResult:
    work_item_id: str
    source_plan: WorkItemPlanRecord
    plan: WorkItemPlanRecord
    execution_plan: dict[str, Any]
    spec_freeze: dict[str, Any] | None
    acceptance_test_skeleton: dict[str, Any] | None
    before_optimization: dict[str, Any] | None
    after_optimization: dict[str, Any] | None
    diagnostics: dict[str, Any]
    changes: list[dict[str, Any]]
    persisted: bool


@dataclass(frozen=True)
class WorkItemTaskLinkRecord:
    id: str
    work_item_id: str
    plan_id: str
    plan_step_id: str | None
    task_id: str
    pipeline_step_id: str | None
    link_type: str
    source_plan_step_ids: list[str] | None
    materialization_key: str | None
    metadata: dict[str, Any] | None
    created_at: str


@dataclass(frozen=True)
class TaskDependencyRecord:
    id: str
    work_item_id: str
    plan_id: str
    upstream_task_id: str
    downstream_task_id: str
    dependency_type: str
    source_upstream_plan_step_id: str | None
    source_downstream_plan_step_id: str | None
    source_plan_step_dependency: str | None
    metadata: dict[str, Any] | None
    created_at: str


@dataclass(frozen=True)
class TaskParallelStatusRecord:
    work_item_id: str
    plan_id: str
    work_package_id: str | None
    package_title: str | None
    wave_id: str | None
    parallel_group: str | None
    role: str | None
    lane_size: int | None
    is_parallel_candidate: bool
    included_in_execution: bool = False
    execution_run_id: str | None = None
    execution_status: str | None = None
    execution_attempt: int | None = None
    ready: bool | None = None
    blocked_reason: str | None = None
    waiting_for_task_ids: list[str] | None = None
    gate_stages: list[str] | None = None
    resource_key: str | None = None
    conflicting_task_id: str | None = None
    conflict_reason: str | None = None
    parallelization_hint: str | None = None


@dataclass(frozen=True)
class WorkItemExecutionPackageRecord:
    id: str
    work_item_id: str
    plan_id: str
    package_id: str
    wave_id: str
    title: str
    description: str
    role: str
    task_type: str
    source_plan_step_ids: list[str]
    affected_paths: list[Any]
    required_capabilities: list[str]
    human_gate_required: bool
    isolation_hints: dict[str, Any]
    status: str
    materialized_task_id: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkItemExecutionDependencyRecord:
    id: str
    work_item_id: str
    plan_id: str
    upstream_package_id: str
    downstream_package_id: str
    dependency_type: str
    metadata: dict[str, Any]
    created_at: str


@dataclass(frozen=True)
class WorkItemExecutionConflictRecord:
    id: str
    work_item_id: str
    plan_id: str
    left_package_id: str
    right_package_id: str
    severity: str
    reason: str
    metadata: dict[str, Any]
    created_at: str


@dataclass(frozen=True)
class WorkItemSpecFreezeRecord:
    id: str
    work_item_id: str
    plan_id: str
    version: int
    status: str
    api_contract: dict[str, Any]
    db_contract: dict[str, Any]
    state_transitions: dict[str, Any]
    acceptance_criteria: list[Any]
    shared_types: dict[str, Any]
    module_ownership: dict[str, Any]
    human_gate_required: bool
    approved_at: str | None
    approved_by: str | None
    rejection_reason: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkItemPatchSetRecord:
    id: str
    work_item_id: str
    plan_id: str
    work_package_id: str
    producing_task_id: str
    base_commit: str
    status: str
    diff_artifact_path: str | None
    diff_text: str | None
    affected_paths: list[str]
    added_tests: list[str]
    verification_commands: list[str]
    verification_result: dict[str, Any]
    assumptions: list[str]
    integration_notes: str
    risk_level: str
    spec_freeze_id: str | None
    declared_spec_drift: bool
    superseded_by_patch_set_id: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkItemPatchApplyAttemptRecord:
    id: str
    patch_set_id: str
    integration_task_id: str
    target_commit_before: str
    target_commit_after: str | None
    status: str
    conflict_files: list[str]
    test_commands: list[str]
    test_result: dict[str, Any]
    error: dict[str, Any] | None
    created_at: str


@dataclass(frozen=True)
class WorkItemIntegrationRunRecord:
    id: str
    project_id: str
    work_item_id: str
    plan_id: str
    workflow_id: str | None
    workflow_run_id: str | None
    attempt: int
    status: str
    integration_task_id: str
    resource_lock_id: str | None
    current_patch_set_id: str | None
    applied_patch_set_ids: list[str]
    blocked_patch_set_ids: list[str]
    repair_package_ids: list[str]
    target_base_commit: str | None
    target_head_commit: str | None
    full_verification_id: str | None
    delivery_allowed: bool
    error: dict[str, Any] | None
    started_at: str | None
    completed_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkItemIntegrationVerificationRecord:
    id: str
    integration_run_id: str
    work_item_id: str
    plan_id: str
    integration_task_id: str
    status: str
    commands: list[str]
    result: dict[str, Any]
    final_commit: str | None
    delivery_allowed: bool
    error: dict[str, Any] | None
    created_at: str
    completed_at: str | None


@dataclass(frozen=True)
class WorkItemPatchDriftApprovalRecord:
    id: str
    patch_set_id: str
    work_item_id: str
    plan_id: str
    approved_by: str | None
    reason: str | None
    scope: dict[str, Any]
    created_at: str


@dataclass(frozen=True)
class WorkItemRepairPackageRecord:
    id: str
    work_item_id: str
    plan_id: str
    source_patch_set_ids: list[str]
    applied_patch_set_ids: list[str]
    conflict_files: list[str]
    failed_tests: list[str]
    spec_freeze_id: str | None
    repair_goal: str
    max_repair_attempts: int
    attempt_count: int
    status: str
    created_task_id: str | None
    produced_patch_set_id: str | None
    error: dict[str, Any] | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkItemExecutionPlanRead:
    work_item_id: str
    plan_id: str
    source: str
    packages: list[WorkItemExecutionPackageRecord]
    dependencies: list[WorkItemExecutionDependencyRecord]
    conflicts: list[WorkItemExecutionConflictRecord]


@dataclass(frozen=True)
class WorkItemSpecFreezeListRead:
    work_item_id: str
    plan_id: str
    source: str
    items: list[WorkItemSpecFreezeRecord]


@dataclass(frozen=True)
class TaskMaterializationSpec:
    materialization_key: str
    source_plan_step_ids: list[str]
    title: str
    description: str
    pipeline_steps: list[dict[str, Any]]
    plan_step_id: str | None
    link_type: str
    affected_paths: list[Any] | None = None
    required_capabilities: list[str] | None = None
    resource_lock_hints: list[Any] | None = None
    owned_paths: list[Any] | None = None
    read_only_paths: list[Any] | None = None
    integration_only_paths: list[Any] | None = None
    must_not_modify: list[Any] | None = None
    isolation_hints: dict[str, Any] | None = None
    human_gate_required: bool = False
    verification_strategy: list[Any] | None = None
    work_package_id: str | None = None
    execution_wave_id: str | None = None
    work_package_role: str | None = None
    parallel_group: str | None = None
    integration_required: bool = False


@dataclass(frozen=True)
class TaskDependencySpec:
    upstream_task_key: str
    downstream_task_key: str
    dependency_type: str
    source_upstream_plan_step_id: str | None
    source_downstream_plan_step_id: str | None
    source_plan_step_dependency: str | None
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class ParallelizationPolicySnapshot:
    schema_version: int
    strategy: str
    fallback_strategy: str
    eligible: bool
    downgrade_reasons: list[str]
    max_recommended_parallelism: int | None
    requires_execution_plan: bool
    requires_human_gate: bool
    requires_spec_freeze: bool
    requires_patch_queue: bool
    materialization_only: bool
    auto_execution: bool
    parallelization_mode: str = "balanced"


@dataclass(frozen=True)
class TaskMaterializationPlan:
    work_item_id: str
    plan_id: str
    task_specs: list[TaskMaterializationSpec]
    task_dependencies: list[TaskDependencySpec]
    warnings: list[str]
    parallelization_policy: ParallelizationPolicySnapshot
    execution_plan: dict[str, Any] | None = None
    spec_freeze: dict[str, Any] | None = None
    acceptance_test_skeleton: dict[str, Any] | None = None



def _execution_plan_edge_materializes_as_task_dependency(edge: dict[str, Any]) -> bool:
    return str(edge.get("hardness") or "hard") == "hard" and str(edge.get("type") or "finish_to_start") != "soft_order"


def _task_materialization_spec_order(spec: TaskMaterializationSpec) -> tuple[int, str]:
    order = None
    if isinstance(spec.isolation_hints, dict):
        execution_plan = spec.isolation_hints.get("executionPlan")
        metadata = execution_plan.get("metadata") if isinstance(execution_plan, dict) else None
        if isinstance(metadata, dict):
            order = metadata.get("sourceStepOrder")
    return (int(order) if isinstance(order, int) else 10_000, spec.work_package_id or spec.materialization_key)


def _copy_package_ownership_metadata(metadata: dict[str, Any], target: dict[str, Any]) -> None:
    for key in ("ownedPaths", "readOnlyPaths", "integrationOnlyPaths", "mustNotModify"):
        value = metadata.get(key)
        if isinstance(value, list):
            target[key] = list(value)


def _first_resource_lock_conflict(
    left_locks: list[dict[str, Any]],
    right_locks: list[dict[str, Any]],
    *,
    case_sensitive: bool,
) -> tuple[str, str] | None:
    for left in left_locks:
        for right in right_locks:
            if resource_lock_specs_conflict(left, right, case_sensitive=case_sensitive):
                resource_key = str(left.get("resource_key") or right.get("resource_key") or "")
                reason = "exact_key_exclusive_conflict" if left.get("resource_key") == right.get("resource_key") else "overlapping_path_exclusive_conflict"
                return resource_key, reason
    return None


@dataclass(frozen=True)
class MaterializedWorkItemPlanResult:
    work_item_id: str
    plan_id: str
    task_id: str
    task_ids: list[str]
    pipeline_step_ids: list[str]
    links: list[WorkItemTaskLinkRecord]
    task_dependencies: list[TaskDependencyRecord]
    created: bool
    parallelization_mode: str | None = None
    before_optimization: dict[str, Any] | None = None
    after_optimization: dict[str, Any] | None = None
    parallelization_diagnostics: dict[str, Any] | None = None


@dataclass(frozen=True)
class PlanningApprovalRecord:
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


@dataclass(frozen=True)
class PlanningAgentRunTraceRecord:
    id: str
    work_item_id: str | None
    plan_id: str | None
    run_id: str
    agent_provider: str
    agent_role: str
    prompt_template_version: str | None
    input_hash: str
    input_summary: str | None
    context_hash: str | None
    context_summary: str | None
    output_hash: str | None
    output_summary: str | None
    command: str | None
    working_directory: str | None
    permission_mode: str | None
    started_at: str
    finished_at: str
    duration_ms: int
    exit_code: int | None
    parse_status: str
    schema_validation_status: str
    rule_score: dict[str, Any] | None
    agent_score: dict[str, Any] | None
    final_score: dict[str, Any] | None
    fallback_used: str | None
    error_summary: str | None
    cli_attempt: dict[str, Any] | None
    created_at: str


@dataclass(frozen=True)
class TaskExecutionContext:
    task: TaskRecord
    project: ProjectRecord


@dataclass(frozen=True)
class WorkflowDefinitionRecord:
    id: str
    version: str
    name: str
    description: str | None
    yaml_text: str
    normalized_json: dict[str, Any]
    sha256: str
    is_active: bool
    is_builtin: bool
    category: str
    pinned: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkflowDraftRecord:
    workflow_id: str
    yaml_text: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ResourceLockRecord:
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


@dataclass(frozen=True)
class WorkflowRunRecord:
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
    pipeline_step_order: int | None
    pipeline_step_key: str | None
    pipeline_step_name: str | None
    started_at: str | None
    completed_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkflowNodeRunRecord:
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


@dataclass(frozen=True)
class RuntimeComponentRecord:
    name: str
    status: str
    last_seen_at: str
    detail: dict[str, Any] | None
    updated_at: str


@dataclass(frozen=True)
class RuntimeComponentHealth:
    name: str
    status: str
    detail: str
    last_seen_at: str | None = None
    age_seconds: float | None = None
    reported_status: str | None = None
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class BacklogItemRecord:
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
    claim_expires_at: str | None
    claim_attempts: int
    task_id: str | None
    workflow_id: str | None
    workflow_run_id: str | None
    result_summary: str | None
    error: dict[str, Any] | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ProjectAutomationRuleRecord:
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


@dataclass(frozen=True)
class AutomationDecisionRecord:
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
    execution_status: str | None
    task_id: str | None
    workflow_id: str | None
    workflow_run_id: str | None
    branch_name: str | None
    pull_request_url: str | None
    pull_request_number: str | None
    verification_summary: dict[str, Any] | None
    artifacts_summary: dict[str, Any] | None
    usage_snapshot: dict[str, Any] | None
    execution_error: dict[str, Any] | None
    completed_at: str | None
    idempotency_key: str
    created_at: str


@dataclass(frozen=True)
class SchedulerFiringRecord:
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


@dataclass(frozen=True)
class WorkflowStartOutboxRecord:
    id: str
    task_id: str
    workflow_id: str
    task_queue: str
    status: str
    temporal_run_id: str | None
    attempt_count: int
    locked_at: str | None
    locked_by: str | None
    last_error: dict[str, Any] | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class SideEffectRecord:
    id: str
    workflow_run_id: str
    node_id: str
    node_run_id: str | None
    attempt: int
    side_effect_type: str
    idempotency_key: str
    status: str
    input_sha256: str | None
    result: dict[str, Any] | None
    error: dict[str, Any] | None
    external_ref: str | None
    started_at: str | None
    completed_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ProjectAgentRunRecord:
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


@dataclass(frozen=True)
class ProjectStateRecord:
    id: str
    project_id: str
    key: str
    value: dict[str, Any] | None
    source_run_id: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class BudgetUsageRecord:
    id: str
    project_id: str
    usage_date: str
    backend: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_creation_tokens: int
    cache_read_tokens: int
    total_tokens: int
    cost: float
    runtime_seconds: float
    task_count: int
    metadata: dict[str, Any] | None
    idempotency_key: str | None
    created_at: str


@dataclass(frozen=True)
class ApprovalRequestRecord:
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


class WorkflowDefinitionConflictError(ValueError):
    pass


class WorkflowDefinitionDeleteForbiddenError(ValueError):
    pass


class WorkflowDefinitionNotFoundError(ValueError):
    pass


class TaskNotFoundError(ValueError):
    pass


class TaskDeleteConflictError(ValueError):
    pass


class TaskTemplateConflictError(ValueError):
    pass


class TaskTemplateDisabledError(ValueError):
    pass


class TaskTemplateNotFoundError(ValueError):
    pass


class WorkItemNotFoundError(ValueError):
    pass


class WorkItemDeleteConflictError(ValueError):
    pass


class WorkItemPlanNotFoundError(ValueError):
    pass


class WorkItemPlanConflictError(ValueError):
    pass


class WorkItemMaterializationNotImplementedError(RuntimeError):
    pass


def current_timestamp() -> str:
    return datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds")


def _parse_timestamp(value: str) -> datetime:
    if "T" in value:
        return datetime.fromisoformat(value)
    for timestamp_format in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, timestamp_format).replace(tzinfo=SHANGHAI_TZ)
        except ValueError:
            continue
    return datetime.fromisoformat(value)


def _format_timestamp(value: str) -> str:
    timestamp = _parse_timestamp(value).astimezone(SHANGHAI_TZ)
    return f"{timestamp.year}/{timestamp.month}/{timestamp.day} {timestamp:%H:%M:%S}"


def _format_optional_timestamp(value: str | None) -> str | None:
    return _format_timestamp(value) if value else None


def _parse_version_sort_key(version: str) -> tuple[tuple[int, int | str], ...]:
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in str(version).replace("-", ".").split(".")
    )


def _next_workflow_version(version: str | int, existing_versions: list[str]) -> str | int:
    version_text = str(version)
    if version_text.isdigit():
        numeric_versions = [int(existing) for existing in existing_versions if existing.isdigit()]
        return max([int(version_text), *numeric_versions]) + 1

    existing = set(existing_versions)
    suffix = 2
    candidate = f"{version_text}-{suffix}"
    while candidate in existing:
        suffix += 1
        candidate = f"{version_text}-{suffix}"
    return candidate


def _decode_json(value: str | None) -> dict[str, Any] | None:
    if value is None:
        return None
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ValueError("stored JSON payload must be an object")
    return decoded


def _decode_json_any(value: str | None) -> Any:
    return json.loads(value) if value is not None else None


def _truncate_text(value: str, *, max_bytes: int = MAX_PERSISTED_TEXT_BYTES) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return (
        f"{truncated}\n...[truncated {len(encoded) - max_bytes} bytes; "
        f"original_bytes={len(encoded)}]"
    )


def _bound_json(value: Any) -> Any:
    if isinstance(value, str):
        return _truncate_text(value)
    if isinstance(value, list):
        bounded = [_bound_json(item) for item in value[:MAX_PERSISTED_LIST_ITEMS]]
        if len(value) > MAX_PERSISTED_LIST_ITEMS:
            bounded.append(
                {
                    "truncated": True,
                    "omitted_items": len(value) - MAX_PERSISTED_LIST_ITEMS,
                }
            )
        return bounded
    if isinstance(value, dict):
        items = list(value.items())
        bounded = {
            str(key): _bound_json(item_value)
            for key, item_value in items[:MAX_PERSISTED_DICT_ITEMS]
        }
        if len(items) > MAX_PERSISTED_DICT_ITEMS:
            bounded["__truncated__"] = {
                "omitted_keys": len(items) - MAX_PERSISTED_DICT_ITEMS,
            }
        encoded = json.dumps(bounded, ensure_ascii=False, sort_keys=True)
        if len(encoded.encode("utf-8")) <= MAX_PERSISTED_JSON_BYTES:
            return bounded
        return {
            "truncated": True,
            "original_bytes": len(encoded.encode("utf-8")),
            "preview": _truncate_text(encoded, max_bytes=MAX_PERSISTED_JSON_BYTES),
        }
    return value


def _json_dumps(value: dict[str, Any] | None) -> str | None:
    return json.dumps(value, ensure_ascii=False) if value is not None else None


def _json_dumps_any(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _positive_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def _execution_run_id(record: WorkItemPlanExecutionRunRecord) -> str:
    return record.workflow_id or f"{record.work_item_id}:{record.plan_id}:attempt-{record.attempt}"


def _bounded_json_dumps(value: dict[str, Any] | None) -> str | None:
    return json.dumps(_bound_json(value), ensure_ascii=False) if value is not None else None


def _stable_json_sha256(value: dict[str, Any] | None) -> str | None:
    if value is None:
        return None
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _add_seconds(timestamp: str, seconds: int) -> str:
    return (_parse_timestamp(timestamp) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _render_task_template_title(title_template: str, description: str) -> str:
    first_line = next((line.strip() for line in description.splitlines() if line.strip()), "")
    summary = " ".join(description.split()).strip()[:120]
    rendered = title_template.replace("{description}", description.strip())
    rendered = rendered.replace("{description_first_line}", first_line)
    rendered = rendered.replace("{description_summary}", summary)
    title = " ".join(rendered.split()).strip() or summary or first_line or "Untitled task"
    return title[:200]


def _default_backlog_idempotency_key(
    *,
    project_id: str,
    source_type: str,
    source_id: str,
    rule_id: str | None = None,
    window_start: str | None = None,
) -> str:
    return ":".join(
        (
            "backlog",
            project_id,
            source_type,
            source_id,
            rule_id or "-",
            window_start or "-",
        )
    )


def _default_scheduler_firing_idempotency_key(
    *,
    project_id: str,
    rule_id: str | None,
    trigger_type: str,
    window_start: str,
) -> str:
    return ":".join(
        (
            "scheduler",
            project_id,
            rule_id or "-",
            trigger_type,
            window_start,
        )
    )


def _default_project_agent_run_idempotency_key(
    *,
    project_agent_id: str,
    trigger_type: str,
    trigger_id: str,
) -> str:
    return ":".join(("project-agent-run", project_agent_id, trigger_type, trigger_id))


def _normalize_workflow_category(value: object) -> str:
    if value is None:
        return "default"
    category = str(value).strip()
    return category or "default"


def _row_has_column(row: Any, column_name: str) -> bool:
    return column_name in row.keys()


def _project_from_row(row: Any) -> ProjectRecord:
    return ProjectRecord(
        id=row["id"],
        name=row["name"],
        repo_path=row["repo_path"],
        description=row["description"],
        default_branch=row["default_branch"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _user_from_row(row: Any) -> UserRecord:
    return UserRecord(
        id=row["id"],
        display_name=row["display_name"],
        email=row["email"],
        external_id=row["external_id"],
        role=row["role"],
        active=bool(row["active"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _project_membership_from_row(row: Any) -> ProjectMembershipRecord:
    return ProjectMembershipRecord(
        id=row["id"],
        project_id=row["project_id"],
        user_id=row["user_id"],
        role=row["role"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _audit_event_from_row(row: Any) -> AuditEventRecord:
    return AuditEventRecord(
        id=row["id"],
        actor_user_id=row["actor_user_id"],
        actor_display=row["actor_display"],
        action=row["action"],
        target_type=row["target_type"],
        target_id=row["target_id"],
        project_id=row["project_id"],
        before=_decode_json(row["before_json"]),
        after=_decode_json(row["after_json"]),
        reason=row["reason"],
        request_id=row["request_id"],
        status=row["status"],
        created_at=_format_timestamp(row["created_at"]),
    )


def _project_agent_from_row(row: Any) -> ProjectAgentRecord:
    return ProjectAgentRecord(
        id=row["id"],
        project_id=row["project_id"],
        mode=row["mode"],
        enabled=bool(row["enabled"]),
        max_concurrent_tasks=int(row["max_concurrent_tasks"]),
        daily_budget=float(row["daily_budget"]) if row["daily_budget"] is not None else None,
        next_wakeup_at=_format_optional_timestamp(row["next_wakeup_at"]),
        last_observed_at=_format_optional_timestamp(row["last_observed_at"]),
        state=row["state"],
        settings=_decode_json(row["settings_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _task_from_row(row: Any) -> TaskRecord:
    return TaskRecord(
        id=row["id"],
        project_id=row["project_id"],
        title=row["title"],
        description=row["description"],
        status=row["status"],
        workflow_id=row["workflow_id"],
        workflow_run_id=row["workflow_run_id"],
        workflow_definition_id=row["workflow_definition_id"],
        workflow_definition_version=row["workflow_definition_version"],
        workflow_definition_sha256=row["workflow_definition_sha256"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _event_from_row(row: Any) -> EventRecord:
    return EventRecord(
        id=row["id"],
        task_id=row["task_id"],
        type=row["type"],
        message=row["message"],
        payload=_decode_json(row["payload_json"]),
        created_at=_format_timestamp(row["created_at"]),
    )


def _artifact_from_row(row: Any) -> ArtifactRecord:
    payload = _decode_json(row["payload_json"])
    return ArtifactRecord(
        id=row["id"],
        task_id=row["task_id"],
        type=row["type"],
        name=row["name"],
        payload=payload or {},
        workflow_run_id=row["workflow_run_id"],
        node_run_id=row["node_run_id"],
        idempotency_key=row["idempotency_key"] if _row_has_column(row, "idempotency_key") else None,
        created_at=_format_timestamp(row["created_at"]),
    )


def _workflow_definition_from_row(row: Any) -> WorkflowDefinitionRecord:
    normalized_json = _decode_json(row["normalized_json"])
    return WorkflowDefinitionRecord(
        id=row["id"],
        version=row["version"],
        name=row["name"],
        description=row["description"],
        yaml_text=row["yaml_text"],
        normalized_json=normalized_json or {},
        sha256=row["sha256"],
        is_active=bool(row["is_active"]),
        is_builtin=bool(row["is_builtin"]),
        category=_normalize_workflow_category(
            row["category"] if _row_has_column(row, "category") else None
        ),
        pinned=bool(row["pinned"]) if _row_has_column(row, "pinned") else False,
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _workflow_draft_from_row(row: Any) -> WorkflowDraftRecord:
    return WorkflowDraftRecord(
        workflow_id=row["workflow_id"],
        yaml_text=row["yaml_text"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _resource_lock_from_row(row: Any) -> ResourceLockRecord:
    return ResourceLockRecord(
        id=row["id"],
        project_id=row["project_id"],
        resource_key=row["resource_key"],
        mode=row["mode"],
        holder_type=row["holder_type"],
        holder_id=row["holder_id"],
        task_id=row["task_id"],
        workflow_run_id=row["workflow_run_id"],
        acquired_at=_format_timestamp(row["acquired_at"]),
        released_at=_format_optional_timestamp(row["released_at"]),
        expires_at=_format_optional_timestamp(row["expires_at"]),
        heartbeat_at=_format_optional_timestamp(row["heartbeat_at"]),
        status=row["status"],
        metadata=_decode_json(row["metadata_json"]),
    )


def _timestamp_after_seconds(value: str, seconds: int | None) -> str | None:
    if seconds is None:
        return None
    return (_parse_timestamp(value) + timedelta(seconds=max(1, int(seconds)))).isoformat(timespec="seconds")


def _normalize_resource_lock_mode(mode: str | None) -> str:
    normalized = str(mode or RESOURCE_LOCK_EXCLUSIVE).strip().lower() or RESOURCE_LOCK_EXCLUSIVE
    if normalized not in RESOURCE_LOCK_MODES:
        raise ValueError(f"Unsupported resource lock mode: {normalized}")
    return normalized


def _resource_lock_modes_conflict(requested_mode: str, active_mode: str) -> bool:
    return requested_mode == RESOURCE_LOCK_EXCLUSIVE or active_mode == RESOURCE_LOCK_EXCLUSIVE


def _resource_lock_conflict_reason(requested_mode: str, active_mode: str, *, path_overlap: bool) -> str:
    prefix = "path_overlap" if path_overlap else "exact_key"
    if requested_mode == RESOURCE_LOCK_EXCLUSIVE and active_mode == RESOURCE_LOCK_EXCLUSIVE:
        return f"{prefix}_exclusive_conflict"
    return f"{prefix}_shared_exclusive_conflict"


class ResourceLockConflictError(RuntimeError):
    def __init__(
        self,
        resource_key: str,
        active_lock: ResourceLockRecord,
        *,
        requested_resource_key: str | None = None,
        blocking_resource_key: str | None = None,
        requested_mode: str = RESOURCE_LOCK_EXCLUSIVE,
        conflict_reason: str = "active_resource_lock",
    ) -> None:
        self.resource_key = resource_key
        self.requested_resource_key = requested_resource_key or resource_key
        self.blocking_resource_key = blocking_resource_key or active_lock.resource_key
        self.requested_mode = requested_mode
        self.blocking_mode = active_lock.mode
        self.conflict_reason = conflict_reason
        self.active_lock = active_lock
        super().__init__(
            "Resource lock conflict for "
            f"{self.requested_resource_key} ({self.requested_mode}): blocked by "
            f"{self.blocking_resource_key} ({self.blocking_mode}) held by "
            f"{active_lock.holder_type}:{active_lock.holder_id}"
        )


def _workflow_run_from_row(row: Any) -> WorkflowRunRecord:
    return WorkflowRunRecord(
        id=row["id"],
        task_id=row["task_id"],
        workflow_id=row["workflow_id"],
        workflow_version=row["workflow_version"],
        workflow_sha256=row["workflow_sha256"],
        temporal_workflow_id=row["temporal_workflow_id"],
        temporal_run_id=row["temporal_run_id"],
        status=row["status"],
        input=_decode_json(row["input_json"]),
        output=_decode_json(row["output_json"]),
        error=_decode_json(row["error_json"]),
        pipeline_step_order=row["pipeline_step_order"] if _row_has_column(row, "pipeline_step_order") else None,
        pipeline_step_key=row["pipeline_step_key"] if _row_has_column(row, "pipeline_step_key") else None,
        pipeline_step_name=row["pipeline_step_name"] if _row_has_column(row, "pipeline_step_name") else None,
        started_at=_format_optional_timestamp(row["started_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _task_pipeline_step_from_row(row: Any) -> TaskPipelineStepRecord:
    return TaskPipelineStepRecord(
        id=row["id"],
        task_id=row["task_id"],
        step_order=row["step_order"],
        step_key=row["step_key"],
        step_name=row["step_name"],
        workflow_id=row["workflow_id"],
        workflow_version=row["workflow_version"],
        workflow_sha256=row["workflow_sha256"],
        plan_step_id=row["plan_step_id"] if _row_has_column(row, "plan_step_id") else None,
        instructions=row["instructions"] if _row_has_column(row, "instructions") else None,
        expected_output=row["expected_output"] if _row_has_column(row, "expected_output") else None,
        needs=_decode_json_any(row["needs_json"]) if _row_has_column(row, "needs_json") else [],
        metadata=(
            _decode_json(row["metadata_json"])
            if _row_has_column(row, "metadata_json")
            else None
        ),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _work_item_from_row(row: Any) -> WorkItemRecord:
    return WorkItemRecord(
        id=row["id"],
        project_id=row["project_id"],
        title=row["title"],
        description=row["description"],
        source=row["source"],
        requester=row["requester"],
        status=row["status"],
        current_plan_id=row["current_plan_id"],
        metadata=_decode_json(row["metadata_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _work_item_plan_execution_run_from_payload(
    work_item_id: str,
    plan_id: str,
    payload: dict[str, Any] | None,
) -> WorkItemPlanExecutionRunRecord | None:
    if not isinstance(payload, dict):
        return None
    return WorkItemPlanExecutionRunRecord(
        work_item_id=work_item_id,
        plan_id=plan_id,
        schema_version=int(payload.get("schemaVersion") or 1),
        mode=str(payload.get("mode") or WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT),
        workflow_id=payload.get("workflowId") if isinstance(payload.get("workflowId"), str) else None,
        workflow_run_id=payload.get("workflowRunId") if isinstance(payload.get("workflowRunId"), str) else None,
        status=str(payload.get("status") or WORK_ITEM_PLAN_EXECUTION_STATUS_RUNNING),
        failure_policy=str(payload.get("failurePolicy") or WORK_ITEM_PLAN_EXECUTION_FAILURE_POLICY_FAIL_FAST),
        max_parallel=_positive_int(payload.get("maxParallel")),
        started_at=payload.get("startedAt") if isinstance(payload.get("startedAt"), str) else None,
        completed_at=payload.get("completedAt") if isinstance(payload.get("completedAt"), str) else None,
        running_task_ids=_string_list(payload.get("runningTaskIds")),
        succeeded_task_ids=_string_list(payload.get("succeededTaskIds")),
        failed_task_ids=_string_list(payload.get("failedTaskIds")),
        blocked_task_ids=_string_list(payload.get("blockedTaskIds")),
        blocked_task_details=_dict_list(payload.get("blockedTaskDetails")),
        skipped_task_ids=_string_list(payload.get("skippedTaskIds")),
        last_batch_task_ids=_string_list(payload.get("lastBatchTaskIds")),
        selected_task_ids=_string_list(payload.get("selectedTaskIds")),
        start_mode=payload.get("startMode") if isinstance(payload.get("startMode"), str) else None,
        last_error=payload.get("lastError") if isinstance(payload.get("lastError"), dict) else None,
        attempt=int(payload.get("attempt") or 1),
        counts=payload.get("counts") if isinstance(payload.get("counts"), dict) else {},
    )


def _work_item_plan_execution_run_to_payload(record: WorkItemPlanExecutionRunRecord) -> dict[str, Any]:
    return {
        "schemaVersion": record.schema_version,
        "mode": record.mode,
        "workflowId": record.workflow_id,
        "workflowRunId": record.workflow_run_id,
        "status": record.status,
        "failurePolicy": record.failure_policy,
        "maxParallel": record.max_parallel,
        "startedAt": record.started_at,
        "completedAt": record.completed_at,
        "runningTaskIds": record.running_task_ids,
        "succeededTaskIds": record.succeeded_task_ids,
        "failedTaskIds": record.failed_task_ids,
        "blockedTaskIds": record.blocked_task_ids,
        "blockedTaskDetails": record.blocked_task_details,
        "skippedTaskIds": record.skipped_task_ids,
        "lastBatchTaskIds": record.last_batch_task_ids,
        "selectedTaskIds": record.selected_task_ids,
        "startMode": record.start_mode,
        "lastError": record.last_error,
        "attempt": record.attempt,
        "counts": record.counts,
    }


def _work_item_plan_generation_attempt_from_row(row: Any) -> WorkItemPlanGenerationAttemptRecord:
    return WorkItemPlanGenerationAttemptRecord(
        id=row["id"],
        project_id=row["project_id"],
        work_item_id=row["work_item_id"],
        job_id=row["job_id"],
        status=row["status"],
        outcome=row["outcome"] if _row_has_column(row, "outcome") else None,
        created_by=row["created_by"],
        started_at=_format_timestamp(row["started_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
        plan_id=row["plan_id"],
        error=_decode_json(row["error_json"]),
        metadata=_decode_json(row["metadata_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _work_item_plan_agent_metadata(plan: WorkItemPlanRecord) -> tuple[dict[str, Any], dict[str, Any]]:
    agent = plan.raw_plan.get("agent") if isinstance(plan.raw_plan, dict) else None
    if not isinstance(agent, dict):
        return {}, {}
    metadata = agent.get("metadata")
    return agent, metadata if isinstance(metadata, dict) else {}


def _work_item_plan_degraded_from_metadata(
    plan: WorkItemPlanRecord,
    agent_metadata: dict[str, Any],
) -> bool:
    if plan.status == WORK_ITEM_PLAN_STATUS_DEGRADED:
        return True
    if plan.semantic_quality_status == "failed":
        return True
    if plan.semantic_quality_status == "passed":
        return False
    outcome = agent_metadata.get("generation_outcome")
    if outcome in {"degraded_fallback", "degraded_rule_only"}:
        return True
    return bool(
        agent_metadata.get("original_agent_status") == "failed"
        or (
            agent_metadata.get("plan_source") == "rule_only"
            and agent_metadata.get("fallback_reason_code")
        )
    )


def _work_item_plan_is_degraded(plan: WorkItemPlanRecord) -> bool:
    _agent, agent_metadata = _work_item_plan_agent_metadata(plan)
    return _work_item_plan_degraded_from_metadata(plan, agent_metadata)


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _work_item_plan_trace_summary(trace: PlanningAgentRunTraceRecord) -> WorkItemPlanTraceSummary:
    attempt = trace.cli_attempt if isinstance(trace.cli_attempt, dict) else {}
    limitations = attempt.get("observation_limitations")
    if not isinstance(limitations, (list, tuple)):
        limitations = []
    return WorkItemPlanTraceSummary(
        role=trace.agent_role,
        provider=trace.agent_provider,
        started_at=trace.started_at,
        finished_at=trace.finished_at,
        duration_ms=trace.duration_ms,
        exit_code=trace.exit_code,
        parse_status=trace.parse_status,
        schema_validation_status=trace.schema_validation_status,
        fallback_used=trace.fallback_used,
        error_summary=trace.error_summary,
        configured_timeout_seconds=_optional_float(attempt.get("configured_timeout_seconds")),
        attempt_duration_ms=_optional_int(attempt.get("duration_ms")),
        attempt_outcome=str(attempt["outcome"]) if attempt.get("outcome") is not None else None,
        timeout_phase=str(attempt["timeout_phase"]) if attempt.get("timeout_phase") is not None else None,
        termination_status=(
            str(attempt["termination_status"])
            if attempt.get("termination_status") is not None
            else None
        ),
        observation_limitations=[str(item) for item in limitations],
    )


def _work_item_plan_action_eligibility(
    plan: WorkItemPlanRecord,
    *,
    degraded: bool,
    approval_records: list[PlanningApprovalRecord] | None = None,
    human_gate_mode: PlanningHumanGateMode | None = None,
) -> tuple[WorkItemPlanActionEligibility, WorkItemPlanActionEligibility, WorkItemPlanActionEligibility]:
    regenerate = WorkItemPlanActionEligibility(allowed=True)
    if degraded:
        reason = "This Plan is a degraded fallback and must be regenerated before approval or materialization."
        return (
            regenerate,
            WorkItemPlanActionEligibility(allowed=False, reason=reason),
            WorkItemPlanActionEligibility(allowed=False, reason=reason),
        )
    approve = WorkItemPlanActionEligibility(
        allowed=plan.status == WORK_ITEM_PLAN_STATUS_PROPOSED,
        reason=(
            None
            if plan.status == WORK_ITEM_PLAN_STATUS_PROPOSED
            else "Only proposed WorkItem Plans can be approved."
        ),
    )
    materialize_reason = None
    if plan.status not in {
        WORK_ITEM_PLAN_STATUS_APPROVED,
        WORK_ITEM_PLAN_STATUS_MATERIALIZED,
    }:
        materialize_reason = "Approve this WorkItem Plan before previewing or materializing it."
    elif plan.validation_status not in {"ok", "success"} or plan.validation_errors:
        materialize_reason = "Resolve blocking Plan validation errors before materialization."
    elif plan.open_questions:
        materialize_reason = "Resolve the Plan's open questions before materialization."
    elif plan.status == WORK_ITEM_PLAN_STATUS_APPROVED and human_gate_mode != "always_skip":
        required_stages = {
            str(gate.get("stage") or "")
            for gate in plan.human_gates
            if isinstance(gate, dict) and gate.get("required")
        }
        approved_stages = {
            record.gate_stage
            for record in approval_records or []
            if record.approval_status == APPROVAL_STATUS_APPROVED
            and record.required_reason != SPEC_FREEZE_GATE_REASON
        }
        missing_stages = sorted(required_stages - approved_stages)
        if missing_stages:
            materialize_reason = (
                "Approve required human gates before materialization: "
                + ", ".join(missing_stages)
                + "."
            )
    materialize = WorkItemPlanActionEligibility(
        allowed=materialize_reason is None,
        reason=materialize_reason,
    )
    return regenerate, approve, materialize


def derive_work_item_plan_generation_status(
    plan: WorkItemPlanRecord,
    traces: list[PlanningAgentRunTraceRecord] | None = None,
    *,
    approval_records: list[PlanningApprovalRecord] | None = None,
    human_gate_mode: PlanningHumanGateMode | None = None,
) -> WorkItemPlanGenerationStatus:
    traces = list(traces or [])
    agent, metadata = _work_item_plan_agent_metadata(plan)
    inferred_fields: list[str] = []
    outcome = str(metadata["generation_outcome"]) if metadata.get("generation_outcome") else None
    source = str(metadata.get("plan_source") or agent.get("provider") or "unknown")
    degraded = _work_item_plan_degraded_from_metadata(plan, metadata)
    if outcome is None and degraded:
        outcome = "degraded_fallback"
        inferred_fields.append("outcome")

    failure_code = str(metadata["fallback_reason_code"]) if metadata.get("fallback_reason_code") else None
    agent_status_value = metadata.get("agent_generation_status")
    if agent_status_value:
        agent_status = str(agent_status_value)
    elif failure_code == "agent_timeout":
        agent_status = "timed_out"
        inferred_fields.append("agent_status")
    elif metadata.get("original_agent_status"):
        agent_status = str(metadata["original_agent_status"])
        inferred_fields.append("agent_status")
    elif source == "rule_only":
        agent_status = "not_applicable"
        inferred_fields.append("agent_status")
    else:
        agent_status = "unknown"

    semantic_quality_status = plan.semantic_quality_status or "unknown"
    if plan.semantic_quality_status is None:
        inferred_fields.append("semantic_quality_status")
    execution_plan = plan.raw_plan.get("executionPlan") if isinstance(plan.raw_plan, dict) else None
    execution_plan_status = plan.execution_plan_status
    if execution_plan_status is None:
        execution_plan_status = "compiled" if isinstance(execution_plan, dict) else "unknown"
        inferred_fields.append("execution_plan_status")
    execution_plan_compiled = (
        True
        if execution_plan_status == "compiled"
        else False
        if execution_plan_status in {"not_eligible", "failed"}
        else None
    )

    failure_stage = str(metadata["fallback_stage"]) if metadata.get("fallback_stage") else None
    selected_trace = next(
        (trace for trace in traces if failure_stage and trace.agent_role == failure_stage),
        None,
    )
    if selected_trace is None:
        selected_trace = next(
            (
                trace
                for trace in traces
                if trace.error_summary
                or (trace.cli_attempt or {}).get("outcome") in {"timed_out", "failed"}
            ),
            traces[0] if traces else None,
        )
    selected_attempt = (
        selected_trace.cli_attempt
        if selected_trace is not None and isinstance(selected_trace.cli_attempt, dict)
        else {}
    )

    explicit_invoked = metadata.get("plan_generator_invoked")
    if isinstance(explicit_invoked, bool):
        plan_generator_invoked = explicit_invoked
    elif any(trace.agent_role == "plan_generator" for trace in traces):
        plan_generator_invoked = True
        inferred_fields.append("plan_generator_invoked")
    elif traces and failure_stage == "complexity_judge":
        plan_generator_invoked = False
        inferred_fields.append("plan_generator_invoked")
    elif source == "rule_only" and not metadata.get("fallback_used"):
        plan_generator_invoked = False
        inferred_fields.append("plan_generator_invoked")
    else:
        plan_generator_invoked = None

    configured_timeout = _optional_float(metadata.get("configured_timeout_seconds"))
    if configured_timeout is None:
        configured_timeout = _optional_float(selected_attempt.get("configured_timeout_seconds"))
        if configured_timeout is not None:
            inferred_fields.append("configured_timeout_seconds")
    actual_duration = _optional_int(metadata.get("actual_duration_ms"))
    if actual_duration is None and selected_trace is not None:
        actual_duration = _optional_int(selected_attempt.get("duration_ms")) or selected_trace.duration_ms
        inferred_fields.append("actual_duration_ms")
    timeout_phase = metadata.get("timeout_phase") or selected_attempt.get("timeout_phase")
    termination_status = metadata.get("termination_status") or selected_attempt.get("termination_status")
    fallback_used = bool(metadata.get("fallback_used") or any(trace.fallback_used for trace in traces))
    fallback_persisted_value = metadata.get("fallback_persisted")
    fallback_persisted = fallback_persisted_value if isinstance(fallback_persisted_value, bool) else None
    regenerate, approve, materialize = _work_item_plan_action_eligibility(
        plan,
        degraded=degraded,
        approval_records=approval_records,
        human_gate_mode=human_gate_mode,
    )

    return WorkItemPlanGenerationStatus(
        source=source,
        outcome=outcome,
        degraded=degraded,
        agent_status=agent_status,
        failure_stage=failure_stage,
        failure_code=failure_code,
        failure_reason=(
            str(metadata["fallback_reason_summary"])
            if metadata.get("fallback_reason_summary")
            else selected_trace.error_summary
            if selected_trace is not None
            else None
        ),
        fallback_used=fallback_used,
        fallback_persisted=fallback_persisted,
        semantic_quality_status=semantic_quality_status,
        execution_plan_status=str(execution_plan_status),
        execution_plan_compiled=execution_plan_compiled,
        plan_generator_invoked=plan_generator_invoked,
        configured_timeout_seconds=configured_timeout,
        actual_duration_ms=actual_duration,
        timeout_phase=str(timeout_phase) if timeout_phase is not None else None,
        termination_status=(
            str(termination_status) if termination_status is not None else None
        ),
        regenerate=regenerate,
        approve=approve,
        materialize=materialize,
        traces=[_work_item_plan_trace_summary(trace) for trace in traces[:10]],
        inferred_fields=list(dict.fromkeys(inferred_fields)),
    )


def _work_item_plan_from_row(row: Any) -> WorkItemPlanRecord:
    return WorkItemPlanRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        version=int(row["version"]),
        status=row["status"],
        requirement_summary=row["requirement_summary"],
        complexity_size=row["complexity_size"],
        complexity_score=int(row["complexity_score"]),
        complexity=_decode_json(row["complexity_json"]) or {},
        decomposition_strategy=row["decomposition_strategy"],
        open_questions=_decode_json_any(row["open_questions_json"]) or [],
        risks=_decode_json_any(row["risks_json"]) or [],
        human_gates=_decode_json_any(row["human_gates_json"]) or [],
        raw_plan=_decode_json(row["raw_plan_json"]) or {},
        validation_status=row["validation_status"],
        validation_errors=_decode_json_any(row["validation_errors_json"]),
        semantic_quality_status=(
            row["semantic_quality_status"]
            if _row_has_column(row, "semantic_quality_status")
            else None
        ),
        semantic_quality_errors=(
            _decode_json_any(row["semantic_quality_errors_json"])
            if _row_has_column(row, "semantic_quality_errors_json")
            else None
        ),
        execution_plan_status=(
            row["execution_plan_status"]
            if _row_has_column(row, "execution_plan_status")
            else None
        ),
        created_by=row["created_by"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
        approved_at=_format_optional_timestamp(row["approved_at"]),
        rejected_at=_format_optional_timestamp(row["rejected_at"]),
        superseded_at=_format_optional_timestamp(row["superseded_at"]),
    )


def _work_item_task_link_from_row(row: Any) -> WorkItemTaskLinkRecord:
    source_plan_step_ids = None
    if _row_has_column(row, "source_plan_step_ids_json"):
        decoded = _decode_json_any(row["source_plan_step_ids_json"])
        if isinstance(decoded, list):
            source_plan_step_ids = [str(item) for item in decoded]
    return WorkItemTaskLinkRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        plan_step_id=row["plan_step_id"],
        task_id=row["task_id"],
        pipeline_step_id=row["pipeline_step_id"] if _row_has_column(row, "pipeline_step_id") else None,
        link_type=row["link_type"],
        source_plan_step_ids=source_plan_step_ids,
        materialization_key=(
            row["materialization_key"] if _row_has_column(row, "materialization_key") else None
        ),
        metadata=(
            _decode_json(row["metadata_json"])
            if _row_has_column(row, "metadata_json")
            else None
        ),
        created_at=_format_timestamp(row["created_at"]),
    )


def _task_dependency_from_row(row: Any) -> TaskDependencyRecord:
    return TaskDependencyRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        upstream_task_id=row["upstream_task_id"],
        downstream_task_id=row["downstream_task_id"],
        dependency_type=row["dependency_type"],
        source_upstream_plan_step_id=row["source_upstream_plan_step_id"],
        source_downstream_plan_step_id=row["source_downstream_plan_step_id"],
        source_plan_step_dependency=row["source_plan_step_dependency"],
        metadata=_decode_json(row["metadata_json"]),
        created_at=_format_timestamp(row["created_at"]),
    )


def _work_item_execution_package_from_row(row: Any) -> WorkItemExecutionPackageRecord:
    return WorkItemExecutionPackageRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        package_id=row["package_id"],
        wave_id=row["wave_id"],
        title=row["title"],
        description=row["description"],
        role=row["role"],
        task_type=row["task_type"],
        source_plan_step_ids=[str(item) for item in (_decode_json_any(row["source_plan_step_ids_json"]) or [])],
        affected_paths=_decode_json_any(row["affected_paths_json"]) or [],
        required_capabilities=[str(item) for item in (_decode_json_any(row["required_capabilities_json"]) or [])],
        human_gate_required=bool(row["human_gate_required"]),
        isolation_hints=_decode_json(row["isolation_hints_json"]) or {},
        status=row["status"],
        materialized_task_id=row["materialized_task_id"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _work_item_execution_dependency_from_row(row: Any) -> WorkItemExecutionDependencyRecord:
    return WorkItemExecutionDependencyRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        upstream_package_id=row["upstream_package_id"],
        downstream_package_id=row["downstream_package_id"],
        dependency_type=row["dependency_type"],
        metadata=_decode_json(row["metadata_json"]) or {},
        created_at=_format_timestamp(row["created_at"]),
    )


def _work_item_execution_conflict_from_row(row: Any) -> WorkItemExecutionConflictRecord:
    return WorkItemExecutionConflictRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        left_package_id=row["left_package_id"],
        right_package_id=row["right_package_id"],
        severity=row["severity"],
        reason=row["reason"],
        metadata=_decode_json(row["metadata_json"]) or {},
        created_at=_format_timestamp(row["created_at"]),
    )


def _work_item_spec_freeze_from_row(row: Any) -> WorkItemSpecFreezeRecord:
    return WorkItemSpecFreezeRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        version=int(row["version"]),
        status=row["status"],
        api_contract=_decode_json(row["api_contract_json"]) or {},
        db_contract=_decode_json(row["db_contract_json"]) or {},
        state_transitions=_decode_json(row["state_transitions_json"]) or {},
        acceptance_criteria=_decode_json_any(row["acceptance_criteria_json"]) or [],
        shared_types=_decode_json(row["shared_types_json"]) or {},
        module_ownership=_decode_json(row["module_ownership_json"]) or {},
        human_gate_required=bool(row["human_gate_required"]),
        approved_at=_format_optional_timestamp(row["approved_at"]),
        approved_by=row["approved_by"] if _row_has_column(row, "approved_by") else None,
        rejection_reason=row["rejection_reason"] if _row_has_column(row, "rejection_reason") else None,
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _work_item_patch_set_from_row(row: Any) -> WorkItemPatchSetRecord:
    return WorkItemPatchSetRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        work_package_id=row["work_package_id"],
        producing_task_id=row["producing_task_id"],
        base_commit=row["base_commit"],
        status=row["status"],
        diff_artifact_path=row["diff_artifact_path"],
        diff_text=row["diff_text"] if _row_has_column(row, "diff_text") else None,
        affected_paths=[str(item) for item in (_decode_json_any(row["affected_paths_json"]) or [])],
        added_tests=[str(item) for item in (_decode_json_any(row["added_tests_json"]) or [])],
        verification_commands=[str(item) for item in (_decode_json_any(row["verification_commands_json"]) or [])],
        verification_result=_decode_json(row["verification_result_json"]) or {},
        assumptions=[str(item) for item in (_decode_json_any(row["assumptions_json"]) or [])],
        integration_notes=row["integration_notes"],
        risk_level=row["risk_level"],
        spec_freeze_id=row["spec_freeze_id"],
        declared_spec_drift=bool(row["declared_spec_drift"]),
        superseded_by_patch_set_id=(
            row["superseded_by_patch_set_id"] if _row_has_column(row, "superseded_by_patch_set_id") else None
        ),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _work_item_patch_apply_attempt_from_row(row: Any) -> WorkItemPatchApplyAttemptRecord:
    return WorkItemPatchApplyAttemptRecord(
        id=row["id"],
        patch_set_id=row["patch_set_id"],
        integration_task_id=row["integration_task_id"],
        target_commit_before=row["target_commit_before"],
        target_commit_after=row["target_commit_after"],
        status=row["status"],
        conflict_files=[str(item) for item in (_decode_json_any(row["conflict_files_json"]) or [])],
        test_commands=[str(item) for item in (_decode_json_any(row["test_commands_json"]) or [])],
        test_result=_decode_json(row["test_result_json"]) or {},
        error=_decode_json(row["error_json"]),
        created_at=_format_timestamp(row["created_at"]),
    )


def _work_item_integration_run_from_row(row: Any) -> WorkItemIntegrationRunRecord:
    return WorkItemIntegrationRunRecord(
        id=row["id"],
        project_id=row["project_id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        workflow_id=row["workflow_id"],
        workflow_run_id=row["workflow_run_id"],
        attempt=int(row["attempt"]),
        status=row["status"],
        integration_task_id=row["integration_task_id"],
        resource_lock_id=row["resource_lock_id"],
        current_patch_set_id=row["current_patch_set_id"],
        applied_patch_set_ids=[str(item) for item in (_decode_json_any(row["applied_patch_set_ids_json"]) or [])],
        blocked_patch_set_ids=[str(item) for item in (_decode_json_any(row["blocked_patch_set_ids_json"]) or [])],
        repair_package_ids=[str(item) for item in (_decode_json_any(row["repair_package_ids_json"]) or [])],
        target_base_commit=row["target_base_commit"],
        target_head_commit=row["target_head_commit"],
        full_verification_id=row["full_verification_id"],
        delivery_allowed=bool(row["delivery_allowed"]),
        error=_decode_json(row["error_json"]),
        started_at=_format_optional_timestamp(row["started_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _work_item_integration_verification_from_row(row: Any) -> WorkItemIntegrationVerificationRecord:
    return WorkItemIntegrationVerificationRecord(
        id=row["id"],
        integration_run_id=row["integration_run_id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        integration_task_id=row["integration_task_id"],
        status=row["status"],
        commands=[str(item) for item in (_decode_json_any(row["commands_json"]) or [])],
        result=_decode_json(row["result_json"]) or {},
        final_commit=row["final_commit"],
        delivery_allowed=bool(row["delivery_allowed"]),
        error=_decode_json(row["error_json"]),
        created_at=_format_timestamp(row["created_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
    )


def _work_item_patch_drift_approval_from_row(row: Any) -> WorkItemPatchDriftApprovalRecord:
    return WorkItemPatchDriftApprovalRecord(
        id=row["id"],
        patch_set_id=row["patch_set_id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        approved_by=row["approved_by"],
        reason=row["reason"],
        scope=_decode_json(row["scope_json"]) or {},
        created_at=_format_timestamp(row["created_at"]),
    )


def _work_item_repair_package_from_row(row: Any) -> WorkItemRepairPackageRecord:
    return WorkItemRepairPackageRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        source_patch_set_ids=[str(item) for item in (_decode_json_any(row["source_patch_set_ids_json"]) or [])],
        applied_patch_set_ids=[str(item) for item in (_decode_json_any(row["applied_patch_set_ids_json"]) or [])],
        conflict_files=[str(item) for item in (_decode_json_any(row["conflict_files_json"]) or [])],
        failed_tests=[str(item) for item in (_decode_json_any(row["failed_tests_json"]) or [])],
        spec_freeze_id=row["spec_freeze_id"],
        repair_goal=row["repair_goal"],
        max_repair_attempts=int(row["max_repair_attempts"]),
        attempt_count=int(row["attempt_count"]),
        status=row["status"],
        created_task_id=row["created_task_id"],
        produced_patch_set_id=row["produced_patch_set_id"],
        error=_decode_json(row["error_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _planning_approval_record_from_row(row: Any) -> PlanningApprovalRecord:
    return PlanningApprovalRecord(
        id=row["id"],
        approval_request_id=row["approval_request_id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        gate_stage=row["gate_stage"],
        required_reason=row["required_reason"],
        related_step_ids=_decode_json_any(row["related_step_ids_json"]) or [],
        approval_status=row["approval_status"],
        approver=row["approver"],
        comment=row["comment"],
        requested_at=_format_timestamp(row["requested_at"]),
        decided_at=_format_optional_timestamp(row["decided_at"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _planning_agent_run_trace_from_row(row: Any) -> PlanningAgentRunTraceRecord:
    return PlanningAgentRunTraceRecord(
        id=row["id"],
        work_item_id=row["work_item_id"],
        plan_id=row["plan_id"],
        run_id=row["run_id"],
        agent_provider=row["agent_provider"],
        agent_role=row["agent_role"],
        prompt_template_version=row["prompt_template_version"],
        input_hash=row["input_hash"],
        input_summary=row["input_summary"],
        context_hash=row["context_hash"],
        context_summary=row["context_summary"],
        output_hash=row["output_hash"],
        output_summary=row["output_summary"],
        command=row["command"],
        working_directory=row["working_directory"],
        permission_mode=row["permission_mode"],
        started_at=_format_timestamp(row["started_at"]),
        finished_at=_format_timestamp(row["finished_at"]),
        duration_ms=int(row["duration_ms"]),
        exit_code=row["exit_code"],
        parse_status=row["parse_status"],
        schema_validation_status=row["schema_validation_status"],
        rule_score=_decode_json(row["rule_score_json"]),
        agent_score=_decode_json(row["agent_score_json"]),
        final_score=_decode_json(row["final_score_json"]),
        fallback_used=row["fallback_used"],
        error_summary=row["error_summary"],
        cli_attempt=(
            _decode_json(row["cli_attempt_json"])
            if _row_has_column(row, "cli_attempt_json")
            else None
        ),
        created_at=_format_timestamp(row["created_at"]),
    )


def _work_item_plan_step_from_row(row: Any) -> WorkItemPlanStepRecord:
    return WorkItemPlanStepRecord(
        id=row["id"],
        plan_id=row["plan_id"],
        step_key=row["step_key"],
        title=row["title"],
        description=row["description"],
        step_order=int(row["step_order"]),
        delivery_phase_id=row["delivery_phase_id"],
        delivery_phase_name=row["delivery_phase_name"],
        delivery_phase_order=row["delivery_phase_order"],
        process_phase_id=row["process_phase_id"],
        process_phase_name=row["process_phase_name"],
        process_phase_order=row["process_phase_order"],
        expected_output=row["expected_output"],
        acceptance_criteria=_decode_json_any(row["acceptance_criteria_json"]) or [],
        dependencies=_decode_json_any(row["dependencies_json"]) or [],
        suggested_task_type=row["suggested_task_type"],
        affected_areas=_decode_json_any(row["affected_areas_json"]),
        verification_strategy=_decode_json_any(row["verification_strategy_json"]) or [],
        risk_level=row["risk_level"],
        human_gate_required=bool(row["human_gate_required"]),
        metadata=_decode_json(row["metadata_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _normalize_pipeline_step_key(value: str) -> str:
    normalized = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip()).strip("_").lower()
    return normalized or "step"


def _validate_persisted_work_item_plan_steps(steps: list[WorkItemPlanStepRecord]) -> None:
    if not steps:
        raise ValueError("Plan must define at least one step")
    step_keys: set[str] = set()
    for step in steps:
        step_key = step.step_key.strip()
        if not step_key:
            raise ValueError("Plan step key is required")
        if step_key in step_keys:
            raise ValueError(f"Duplicate plan step key: {step_key}")
        step_keys.add(step_key)

    visiting: set[str] = set()
    visited: set[str] = set()
    dependencies_by_key = {step.step_key: step.dependencies for step in steps}

    def visit(step_key: str) -> None:
        if step_key in visited:
            return
        if step_key in visiting:
            raise ValueError("Plan step dependencies contain a cycle")
        visiting.add(step_key)
        for dependency in dependencies_by_key[step_key]:
            if dependency not in dependencies_by_key:
                raise ValueError(f"Plan step {step_key} depends on missing step {dependency}")
            if dependency == step_key:
                raise ValueError(f"Plan step {step_key} cannot depend on itself")
            visit(dependency)
        visiting.remove(step_key)
        visited.add(step_key)

    for step_key in dependencies_by_key:
        visit(step_key)


def _topologically_order_plan_steps(
    steps: list[WorkItemPlanStepRecord],
) -> list[WorkItemPlanStepRecord]:
    steps_by_key = {step.step_key: step for step in steps}
    emitted: set[str] = set()
    ordered: list[WorkItemPlanStepRecord] = []

    def emit(step: WorkItemPlanStepRecord) -> None:
        if step.step_key in emitted:
            return
        for dependency in sorted(
            step.dependencies,
            key=lambda key: steps_by_key[key].step_order,
        ):
            emit(steps_by_key[dependency])
        emitted.add(step.step_key)
        ordered.append(step)

    for step in sorted(steps, key=lambda item: item.step_order):
        emit(step)
    return ordered


def _automation_impact_hints_from_step(step: WorkItemPlanStepRecord) -> dict[str, Any]:
    metadata = step.metadata or {}
    hints = metadata.get("automationImpactHints") if isinstance(metadata, dict) else None
    return hints if isinstance(hints, dict) else {}


def _validate_work_item_plan_steps(steps: list[PlanStepDraft]) -> None:
    if not steps:
        raise ValueError("Plan must define at least one step")
    step_ids: set[str] = set()
    for step in steps:
        step_key = step.id.strip()
        if not step_key:
            raise ValueError("Plan step id is required")
        if step_key in step_ids:
            raise ValueError(f"Duplicate plan step id: {step_key}")
        step_ids.add(step_key)

    visiting: set[str] = set()
    visited: set[str] = set()
    dependencies_by_step = {step.id: list(step.dependencies) for step in steps}
    for step_id, dependencies in dependencies_by_step.items():
        for dependency in dependencies:
            if dependency == step_id:
                raise ValueError(f"Plan step cannot depend on itself: {step_id}")
            if dependency not in step_ids:
                raise ValueError(f"Plan step {step_id} depends on missing step: {dependency}")

    def visit(step_id: str) -> None:
        if step_id in visited:
            return
        if step_id in visiting:
            raise ValueError(f"Plan step dependencies contain a cycle at: {step_id}")
        visiting.add(step_id)
        for dependency in dependencies_by_step[step_id]:
            visit(dependency)
        visiting.remove(step_id)
        visited.add(step_id)

    for step_id in step_ids:
        visit(step_id)


def _task_template_from_row(row: Any) -> TaskTemplateRecord:
    return TaskTemplateRecord(
        id=row["id"],
        project_id=row["project_id"],
        name=row["name"],
        description=row["description"],
        enabled=bool(row["enabled"]),
        execution_mode=row["execution_mode"],
        workflow_id=row["workflow_id"],
        workflow_version=row["workflow_version"],
        title_template=row["title_template"],
        metadata=_decode_json(row["metadata_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _task_template_pipeline_step_from_row(row: Any) -> TaskTemplatePipelineStepRecord:
    return TaskTemplatePipelineStepRecord(
        id=row["id"],
        template_id=row["template_id"],
        step_order=row["step_order"],
        step_key=row["step_key"],
        step_name=row["step_name"],
        workflow_id=row["workflow_id"],
        workflow_version=row["workflow_version"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _workflow_node_run_from_row(row: Any) -> WorkflowNodeRunRecord:
    return WorkflowNodeRunRecord(
        id=row["id"],
        workflow_run_id=row["workflow_run_id"],
        node_id=row["node_id"],
        node_type=row["node_type"],
        status=row["status"],
        attempt=row["attempt"],
        config=_decode_json(row["config_json"]),
        input=_decode_json(row["input_json"]),
        output=_decode_json(row["output_json"]),
        error=_decode_json(row["error_json"]),
        started_at=_format_optional_timestamp(row["started_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _runtime_component_from_row(row: Any) -> RuntimeComponentRecord:
    return RuntimeComponentRecord(
        name=row["name"],
        status=row["status"],
        last_seen_at=_format_timestamp(row["last_seen_at"]),
        detail=_decode_json(row["detail_json"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _backlog_item_from_row(row: Any) -> BacklogItemRecord:
    return BacklogItemRecord(
        id=row["id"],
        project_id=row["project_id"],
        title=row["title"],
        description=row["description"],
        source_type=row["source_type"],
        source_id=row["source_id"],
        rule_id=row["rule_id"],
        window_start=row["window_start"],
        idempotency_key=row["idempotency_key"],
        status=row["status"],
        priority=int(row["priority"]),
        risk_level=row["risk_level"],
        claimed_at=_format_optional_timestamp(row["claimed_at"]),
        claimed_by=row["claimed_by"],
        claim_expires_at=_format_optional_timestamp(
            row["claim_expires_at"] if _row_has_column(row, "claim_expires_at") else None
        ),
        claim_attempts=int(row["claim_attempts"]) if _row_has_column(row, "claim_attempts") else 0,
        task_id=row["task_id"],
        workflow_id=row["workflow_id"],
        workflow_run_id=row["workflow_run_id"],
        result_summary=row["result_summary"],
        error=_decode_json(row["error_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _automation_rule_from_row(row: Any) -> ProjectAutomationRuleRecord:
    return ProjectAutomationRuleRecord(
        id=row["id"],
        project_id=row["project_id"],
        name=row["name"],
        source_type=row["source_type"],
        enabled=bool(row["enabled"]),
        default_priority=int(row["default_priority"]),
        default_risk_level=row["default_risk_level"],
        payload=_decode_json(row["payload_json"]),
        mode=(row["mode"] if _row_has_column(row, "mode") else AUTOMATION_MODE_PROPOSE_ONLY),
        paused_at=_format_optional_timestamp(row["paused_at"] if _row_has_column(row, "paused_at") else None),
        paused_until=_format_optional_timestamp(row["paused_until"] if _row_has_column(row, "paused_until") else None),
        pause_reason=row["pause_reason"] if _row_has_column(row, "pause_reason") else None,
        cooldown_until=_format_optional_timestamp(row["cooldown_until"] if _row_has_column(row, "cooldown_until") else None),
        policy=_decode_json(row["policy_json"] if _row_has_column(row, "policy_json") else None),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _automation_decision_from_row(row: Any) -> AutomationDecisionRecord:
    return AutomationDecisionRecord(
        id=row["id"],
        project_id=row["project_id"],
        project_agent_id=row["project_agent_id"],
        project_agent_run_id=row["project_agent_run_id"],
        rule_id=row["rule_id"],
        backlog_item_id=row["backlog_item_id"],
        candidate_id=row["candidate_id"],
        mode=row["mode"],
        decision=row["decision"],
        would_run=bool(row["would_run"]),
        risk_level=row["risk_level"],
        risk_reasons=_decode_json_any(row["risk_reasons_json"]),
        matched_allowlist=_decode_json_any(row["matched_allowlist_json"]),
        matched_denylist=_decode_json_any(row["matched_denylist_json"]),
        budget_snapshot=_decode_json(row["budget_snapshot_json"]),
        concurrency_snapshot=_decode_json(row["concurrency_snapshot_json"]),
        storm_snapshot=_decode_json(row["storm_snapshot_json"]),
        cooldown_snapshot=_decode_json(row["cooldown_snapshot_json"]),
        trace=_decode_json(row["trace_json"]),
        execution_status=row["execution_status"] if _row_has_column(row, "execution_status") else None,
        task_id=row["task_id"] if _row_has_column(row, "task_id") else None,
        workflow_id=row["workflow_id"] if _row_has_column(row, "workflow_id") else None,
        workflow_run_id=row["workflow_run_id"] if _row_has_column(row, "workflow_run_id") else None,
        branch_name=row["branch_name"] if _row_has_column(row, "branch_name") else None,
        pull_request_url=row["pull_request_url"] if _row_has_column(row, "pull_request_url") else None,
        pull_request_number=row["pull_request_number"] if _row_has_column(row, "pull_request_number") else None,
        verification_summary=_decode_json(row["verification_summary_json"] if _row_has_column(row, "verification_summary_json") else None),
        artifacts_summary=_decode_json(row["artifacts_summary_json"] if _row_has_column(row, "artifacts_summary_json") else None),
        usage_snapshot=_decode_json(row["usage_snapshot_json"] if _row_has_column(row, "usage_snapshot_json") else None),
        execution_error=_decode_json(row["execution_error_json"] if _row_has_column(row, "execution_error_json") else None),
        completed_at=_format_optional_timestamp(row["completed_at"] if _row_has_column(row, "completed_at") else None),
        idempotency_key=row["idempotency_key"],
        created_at=_format_timestamp(row["created_at"]),
    )


def _scheduler_firing_from_row(row: Any) -> SchedulerFiringRecord:
    return SchedulerFiringRecord(
        id=row["id"],
        project_id=row["project_id"],
        rule_id=row["rule_id"],
        trigger_type=row["trigger_type"],
        window_start=row["window_start"],
        idempotency_key=row["idempotency_key"],
        status=row["status"],
        backlog_item_id=row["backlog_item_id"],
        task_id=row["task_id"],
        workflow_id=row["workflow_id"],
        workflow_run_id=row["workflow_run_id"],
        error=_decode_json(row["error_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
    )


def _workflow_start_outbox_from_row(row: Any) -> WorkflowStartOutboxRecord:
    return WorkflowStartOutboxRecord(
        id=row["id"],
        task_id=row["task_id"],
        workflow_id=row["workflow_id"],
        task_queue=row["task_queue"],
        status=row["status"],
        temporal_run_id=row["temporal_run_id"],
        attempt_count=int(row["attempt_count"]),
        locked_at=_format_optional_timestamp(row["locked_at"]),
        locked_by=row["locked_by"],
        last_error=_decode_json(row["last_error_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _side_effect_from_row(row: Any) -> SideEffectRecord:
    return SideEffectRecord(
        id=row["id"],
        workflow_run_id=row["workflow_run_id"],
        node_id=row["node_id"],
        node_run_id=row["node_run_id"],
        attempt=int(row["attempt"]),
        side_effect_type=row["side_effect_type"],
        idempotency_key=row["idempotency_key"],
        status=row["status"],
        input_sha256=row["input_sha256"],
        result=_decode_json(row["result_json"]),
        error=_decode_json(row["error_json"]),
        external_ref=row["external_ref"],
        started_at=_format_optional_timestamp(row["started_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _project_agent_run_from_row(row: Any) -> ProjectAgentRunRecord:
    return ProjectAgentRunRecord(
        id=row["id"],
        project_agent_id=row["project_agent_id"],
        project_id=row["project_id"],
        trigger_type=row["trigger_type"],
        trigger_payload=_decode_json(row["trigger_payload_json"]),
        idempotency_key=row["idempotency_key"],
        status=row["status"],
        observation=_decode_json(row["observation_json"]),
        decision=_decode_json(row["decision_json"]),
        proposals_created=int(row["proposals_created"]),
        tasks_started=int(row["tasks_started"]),
        error=_decode_json(row["error_json"]),
        started_at=_format_optional_timestamp(row["started_at"]),
        completed_at=_format_optional_timestamp(row["completed_at"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _project_state_from_row(row: Any) -> ProjectStateRecord:
    return ProjectStateRecord(
        id=row["id"],
        project_id=row["project_id"],
        key=row["key"],
        value=_decode_json(row["value_json"]),
        source_run_id=row["source_run_id"],
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


def _budget_usage_from_row(row: Any) -> BudgetUsageRecord:
    return BudgetUsageRecord(
        id=row["id"],
        project_id=row["project_id"],
        usage_date=row["usage_date"],
        backend=row["backend"],
        model=row["model"],
        input_tokens=int(row["input_tokens"]),
        output_tokens=int(row["output_tokens"]),
        cache_creation_tokens=int(row["cache_creation_tokens"]),
        cache_read_tokens=int(row["cache_read_tokens"]),
        total_tokens=int(row["total_tokens"]),
        cost=float(row["cost"]),
        runtime_seconds=float(row["runtime_seconds"]),
        task_count=int(row["task_count"]),
        metadata=_decode_json(row["metadata_json"]),
        idempotency_key=row["idempotency_key"],
        created_at=_format_timestamp(row["created_at"]),
    )


def _approval_request_from_row(row: Any) -> ApprovalRequestRecord:
    return ApprovalRequestRecord(
        id=row["id"],
        project_id=row["project_id"],
        project_agent_id=row["project_agent_id"],
        project_agent_run_id=row["project_agent_run_id"],
        backlog_item_id=row["backlog_item_id"],
        task_id=row["task_id"],
        workflow_id=row["workflow_id"],
        workflow_run_id=row["workflow_run_id"],
        status=row["status"],
        risk_level=row["risk_level"],
        risk_reason=row["risk_reason"],
        diff_summary=_decode_json(row["diff_summary_json"]),
        commands_to_run=_decode_json(row["commands_to_run_json"]),
        files_to_modify=_decode_json(row["files_to_modify_json"]),
        requested_by=row["requested_by"],
        approved_by=row["approved_by"],
        decision=row["decision"],
        decision_reason=row["decision_reason"],
        requested_at=_format_timestamp(row["requested_at"]),
        decided_at=_format_optional_timestamp(row["decided_at"]),
        expires_at=_format_optional_timestamp(row["expires_at"]),
        metadata=_decode_json(row["metadata_json"]),
        created_at=_format_timestamp(row["created_at"]),
        updated_at=_format_timestamp(row["updated_at"]),
    )


class TaskRepository:
    def __init__(
        self,
        sqlite_path: str | None = None,
        *,
        settings: Settings | None = None,
        planning_human_gate_mode: PlanningHumanGateMode | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.sqlite_path = resolve_app_path(sqlite_path or self.settings.sqlite_path)
        from app.db.repositories.resource_locks import ResourceLockRepository

        self._resource_locks = ResourceLockRepository(self.sqlite_path)
        self._planning_human_gate_mode_override = planning_human_gate_mode

    def _planning_human_gate_mode(self) -> PlanningHumanGateMode:
        if self._planning_human_gate_mode_override is not None:
            return self._planning_human_gate_mode_override
        return resolve_human_gate_policy_config(self.settings).work_item_planning.human_gate_mode

    def _default_work_item_planning_runtime(self, project_root: str | None = None) -> PlanningAgentRuntime:
        planning = resolve_runtime_limits(self.settings).work_item_planning
        project_path = resolve_app_path(project_root) if project_root else None
        project_aware = bool(project_path and Path(project_path).is_dir())
        return ClaudeCliAgentRuntime(
            ClaudeCliAgentConfig(
                working_directory_mode="project_aware" if project_aware else "temporary",
                project_root=project_path if project_aware else None,
                timeout_seconds=int(planning.total_timeout_seconds),
                complexity_timeout_seconds=planning.complexity_judge_timeout_seconds,
                plan_generator_timeout_seconds=planning.plan_generator_timeout_seconds,
                invalid_output_repair_timeout_seconds=(
                    planning.invalid_output_repair_timeout_seconds
                ),
                max_invalid_output_repairs=planning.max_invalid_output_repairs,
                terminate_grace_seconds=planning.terminate_grace_seconds,
                kill_grace_seconds=planning.kill_grace_seconds,
                pipe_drain_grace_seconds=planning.pipe_drain_grace_seconds,
            )
        )

    def ensure_default_project(self) -> ProjectRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO projects (
                  id,
                  name,
                  repo_path,
                  description,
                  default_branch,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO NOTHING
                """,
                (
                    DEFAULT_PROJECT_ID,
                    DEFAULT_PROJECT_NAME,
                    ".",
                    DEFAULT_PROJECT_DESCRIPTION,
                    DEFAULT_PROJECT_BRANCH,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?",
                (DEFAULT_PROJECT_ID,),
            ).fetchone()
        return _project_from_row(row)

    def create_project(
        self,
        name: str,
        repo_path: str,
        description: str | None = None,
        default_branch: str = DEFAULT_PROJECT_BRANCH,
        *,
        owner_user_id: str | None = None,
    ) -> ProjectRecord:
        project_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO projects (
                  id,
                  name,
                  repo_path,
                  description,
                  default_branch,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, name, repo_path, description, default_branch, now, now),
            )
            if owner_user_id is not None:
                connection.execute(
                    """
                    INSERT INTO project_memberships (
                      id,
                      project_id,
                      user_id,
                      role,
                      created_at,
                      updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id, user_id) DO UPDATE SET
                      role = excluded.role,
                      updated_at = excluded.updated_at
                    """,
                    (str(uuid4()), project_id, owner_user_id, "owner", now, now),
                )
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
        return _project_from_row(row)

    def get_project(self, project_id: str) -> ProjectRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
        return _project_from_row(row) if row else None

    def list_projects(self, *, limit: int = 100) -> list[ProjectRecord]:
        limit = max(1, min(limit, 200))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM projects
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [_project_from_row(row) for row in rows]

    def upsert_user(
        self,
        *,
        user_id: str,
        display_name: str,
        email: str | None = None,
        external_id: str | None = None,
        role: str = "user",
        active: bool = True,
    ) -> UserRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO users (
                  id,
                  display_name,
                  email,
                  external_id,
                  role,
                  active,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  display_name = excluded.display_name,
                  email = excluded.email,
                  external_id = excluded.external_id,
                  role = excluded.role,
                  active = excluded.active,
                  updated_at = excluded.updated_at
                """,
                (user_id, display_name, email, external_id, role, int(active), now, now),
            )
            row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _user_from_row(row)

    def get_user(self, user_id: str) -> UserRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _user_from_row(row) if row else None

    def get_user_by_email(self, email: str) -> UserRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        return _user_from_row(row) if row else None

    def get_user_by_external_id(self, external_id: str) -> UserRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE external_id = ?",
                (external_id,),
            ).fetchone()
        return _user_from_row(row) if row else None

    def add_project_membership(
        self,
        *,
        project_id: str,
        user_id: str,
        role: str,
    ) -> ProjectMembershipRecord:
        membership_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO project_memberships (
                  id,
                  project_id,
                  user_id,
                  role,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, user_id) DO UPDATE SET
                  role = excluded.role,
                  updated_at = excluded.updated_at
                """,
                (membership_id, project_id, user_id, role, now, now),
            )
            row = connection.execute(
                "SELECT * FROM project_memberships WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            ).fetchone()
        return _project_membership_from_row(row)

    def get_project_membership(
        self,
        project_id: str,
        user_id: str,
    ) -> ProjectMembershipRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_memberships WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            ).fetchone()
        return _project_membership_from_row(row) if row else None

    def list_project_memberships(
        self,
        *,
        project_id: str | None = None,
        user_id: str | None = None,
        limit: int = 200,
    ) -> list[ProjectMembershipRecord]:
        limit = max(1, min(limit, 500))
        clauses = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM project_memberships
                {where_sql}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*params, limit),
            ).fetchall()
        return [_project_membership_from_row(row) for row in rows]

    def record_audit_event(
        self,
        *,
        action: str,
        target_type: str,
        actor_user_id: str | None = None,
        actor_display: str | None = None,
        target_id: str | None = None,
        project_id: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        reason: str | None = None,
        request_id: str | None = None,
        status: str = "succeeded",
    ) -> AuditEventRecord:
        event_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO audit_events (
                  id,
                  actor_user_id,
                  actor_display,
                  action,
                  target_type,
                  target_id,
                  project_id,
                  before_json,
                  after_json,
                  reason,
                  request_id,
                  status,
                  created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    actor_user_id,
                    actor_display,
                    action,
                    target_type,
                    target_id,
                    project_id,
                    _json_dumps(before),
                    _json_dumps(after),
                    reason,
                    request_id,
                    status,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM audit_events WHERE id = ?",
                (event_id,),
            ).fetchone()
        return _audit_event_from_row(row)

    def list_audit_events(
        self,
        *,
        project_id: str | None = None,
        actor_user_id: str | None = None,
        action: str | None = None,
        limit: int = 200,
    ) -> list[AuditEventRecord]:
        limit = max(1, min(limit, 500))
        clauses = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if actor_user_id is not None:
            clauses.append("actor_user_id = ?")
            params.append(actor_user_id)
        if action is not None:
            clauses.append("action = ?")
            params.append(action)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM audit_events
                {where_sql}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*params, limit),
            ).fetchall()
        return [_audit_event_from_row(row) for row in rows]

    def create_work_item(
        self,
        *,
        project_id: str,
        title: str,
        description: str | None = None,
        source: str = "manual",
        requester: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WorkItemRecord:
        work_item_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            project = connection.execute(
                "SELECT * FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            if project is None:
                raise WorkItemNotFoundError(f"Project not found: {project_id}")
            connection.execute(
                """
                INSERT INTO work_items (
                  id,
                  project_id,
                  title,
                  description,
                  source,
                  requester,
                  status,
                  current_plan_id,
                  metadata_json,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
                """,
                (
                    work_item_id,
                    project_id,
                    title,
                    description,
                    source,
                    requester,
                    WORK_ITEM_STATUS_DRAFT,
                    _json_dumps(metadata),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
        return _work_item_from_row(row)

    def get_work_item(self, work_item_id: str) -> WorkItemRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
        return _work_item_from_row(row) if row else None

    def list_work_items(
        self,
        project_id: str,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[WorkItemRecord]:
        limit = max(1, min(limit, 200))
        with open_connection(self.sqlite_path) as connection:
            if status is None:
                rows = connection.execute(
                    """
                    SELECT * FROM work_items
                    WHERE project_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (project_id, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM work_items
                    WHERE project_id = ? AND status = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (project_id, status, limit),
                ).fetchall()
        return [_work_item_from_row(row) for row in rows]

    def delete_work_item(self, work_item_id: str) -> None:
        active_statuses = {
            WORK_ITEM_STATUS_MATERIALIZING,
            WORK_ITEM_STATUS_RUNNING,
            WORK_ITEM_STATUS_WAITING,
        }
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
            if row is None:
                raise WorkItemNotFoundError("Work item not found")
            work_item = _work_item_from_row(row)
            if work_item.status in active_statuses:
                raise WorkItemDeleteConflictError(
                    "Active work items cannot be deleted"
                )
            linked_task = connection.execute(
                "SELECT 1 FROM work_item_task_links WHERE work_item_id = ? LIMIT 1",
                (work_item_id,),
            ).fetchone()
            if linked_task is not None:
                raise WorkItemDeleteConflictError(
                    "Work items with materialized tasks cannot be deleted"
                )
            connection.execute("DELETE FROM work_items WHERE id = ?", (work_item_id,))

    def update_work_item_status(self, work_item_id: str, status: str) -> WorkItemRecord:
        if status not in WORK_ITEM_STATUSES:
            raise ValueError(f"Unsupported work item status: {status}")
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                """
                UPDATE work_items
                SET status = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, now, work_item_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemNotFoundError(f"Work item not found: {work_item_id}")
            row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
        return _work_item_from_row(row)

    def set_current_work_item_plan(self, work_item_id: str, plan_id: str | None) -> WorkItemRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            if plan_id is not None:
                plan = connection.execute(
                    "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                    (plan_id, work_item_id),
                ).fetchone()
                if plan is None:
                    raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            cursor = connection.execute(
                """
                UPDATE work_items
                SET current_plan_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (plan_id, now, work_item_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemNotFoundError(f"Work item not found: {work_item_id}")
            row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
        return _work_item_from_row(row)

    def generate_work_item_plan(
        self,
        work_item_id: str,
        *,
        created_by: str | None = "claude_cli",
        runtime: PlanningAgentRuntime | None = None,
        progress_callback: WorkItemPlanProgressCallback | None = None,
        generation_job_id: str | None = None,
        budget: PlanningExecutionBudget | None = None,
    ) -> WorkItemPlanDetail:
        resolved_budget = budget or PlanningExecutionBudget(
            resolve_runtime_limits(self.settings).work_item_planning.total_timeout_seconds
        )
        resolved_runtime = runtime
        if resolved_runtime is None:
            work_item = self.get_work_item(work_item_id)
            project = self.get_project(work_item.project_id) if work_item is not None else None
            resolved_runtime = self._default_work_item_planning_runtime(
                project.repo_path if project is not None else None
            )
        return self._generate_work_item_plan(
            work_item_id,
            created_by=created_by,
            runtime=resolved_runtime,
            progress_callback=progress_callback,
            generation_job_id=generation_job_id,
            budget=resolved_budget,
        )

    def generate_rule_only_work_item_plan(
        self,
        work_item_id: str,
        *,
        created_by: str | None = "rule_only",
        progress_callback: WorkItemPlanProgressCallback | None = None,
        generation_job_id: str | None = None,
    ) -> WorkItemPlanDetail:
        return self._generate_work_item_plan(
            work_item_id,
            created_by=created_by,
            runtime=None,
            progress_callback=progress_callback,
            generation_job_id=generation_job_id,
        )

    def save_work_item_plan_clarifications(
        self,
        work_item_id: str,
        plan_id: str,
        answers: list[dict[str, Any]],
        *,
        answered_by: str | None = None,
    ) -> WorkItemRecord:
        if not answers:
            raise ValueError("At least one clarification answer is required")
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            work_item_row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
            if work_item_row is None:
                raise WorkItemNotFoundError(f"Work item not found: {work_item_id}")
            work_item = _work_item_from_row(work_item_row)
            if work_item.status == WORK_ITEM_STATUS_PLANNING:
                raise WorkItemPlanConflictError("Work item plan generation is already in progress")
            plan_row = connection.execute(
                "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                (plan_id, work_item_id),
            ).fetchone()
            if plan_row is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            if work_item.current_plan_id != plan_id:
                raise WorkItemPlanConflictError("Clarifications can only be submitted for the current work item plan")
            plan = _work_item_plan_from_row(plan_row)
            open_questions = plan.open_questions or []
            if not open_questions:
                raise WorkItemPlanConflictError("Work item plan has no open questions to clarify")

            answers_by_index: dict[int, str] = {}
            for answer in answers:
                try:
                    question_index = int(answer.get("question_index"))
                except (TypeError, ValueError) as exc:
                    raise ValueError("Clarification answer question_index must be an integer") from exc
                if question_index < 0 or question_index >= len(open_questions):
                    raise ValueError(f"Clarification answer question_index out of range: {question_index}")
                if question_index in answers_by_index:
                    raise ValueError(f"Duplicate clarification answer for question_index: {question_index}")
                answer_text = str(answer.get("answer") or "").strip()
                if not answer_text:
                    raise ValueError("Clarification answer must not be empty")
                answers_by_index[question_index] = answer_text
            missing_indexes = sorted(set(range(len(open_questions))) - set(answers_by_index))
            if missing_indexes:
                missing = ", ".join(str(index) for index in missing_indexes)
                raise ValueError(f"Clarification answers are required for every open question; missing: {missing}")

            metadata = dict(work_item.metadata or {})
            planning_metadata = metadata.get("planning")
            if not isinstance(planning_metadata, dict):
                planning_metadata = {}
            clarifications = planning_metadata.get("clarifications")
            if not isinstance(clarifications, dict):
                clarifications = {}
            existing_answers = clarifications.get("answers")
            if not isinstance(existing_answers, list):
                existing_answers = []
            new_answers = [
                {
                    "source_plan_id": plan.id,
                    "source_plan_version": plan.version,
                    "question_index": question_index,
                    "question": to_json_safe(open_questions[question_index]),
                    "answer": answers_by_index[question_index],
                    "answered_by": answered_by,
                    "answered_at": now,
                }
                for question_index in sorted(answers_by_index)
            ]
            planning_metadata["clarifications"] = {
                **clarifications,
                "schema_version": 1,
                "latest_source_plan_id": plan.id,
                "answers": [*existing_answers, *new_answers],
            }
            metadata["planning"] = planning_metadata
            connection.execute(
                """
                UPDATE work_items
                SET metadata_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (_json_dumps(to_json_safe(metadata)), now, work_item_id),
            )
            updated_row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
        return _work_item_from_row(updated_row)

    def get_latest_work_item_plan_generation_attempt(
        self,
        work_item_id: str,
    ) -> WorkItemPlanGenerationAttemptRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM work_item_plan_generation_attempts
                WHERE work_item_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (work_item_id,),
            ).fetchone()
        return _work_item_plan_generation_attempt_from_row(row) if row is not None else None

    def get_work_item_plan_generation_attempt_by_job_id(
        self,
        generation_job_id: str,
    ) -> WorkItemPlanGenerationAttemptRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM work_item_plan_generation_attempts
                WHERE job_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (generation_job_id,),
            ).fetchone()
        return _work_item_plan_generation_attempt_from_row(row) if row is not None else None

    def _create_work_item_plan_generation_attempt_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        attempt_id: str,
        work_item: WorkItemRecord,
        job_id: str | None,
        created_by: str | None,
        now: str,
        budget: PlanningExecutionBudget | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO work_item_plan_generation_attempts (
              id, project_id, work_item_id, job_id, status, created_by,
              started_at, completed_at, plan_id, error_json, metadata_json,
              created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?, ?)
            """,
            (
                attempt_id,
                work_item.project_id,
                work_item.id,
                job_id,
                WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING,
                created_by,
                now,
                _json_dumps_any(
                    {
                        "previous_status": work_item.status,
                        "previous_plan_id": work_item.current_plan_id,
                        "generation_job_id": job_id,
                        "total_timeout_seconds": (
                            budget.total_timeout_seconds if budget is not None else None
                        ),
                        "deadline_at": budget.deadline_at_iso if budget is not None else None,
                    }
                ),
                now,
                now,
            ),
        )

    def _mark_work_item_plan_generation_attempt_succeeded_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        attempt_id: str,
        plan_id: str,
        outcome: str,
        now: str,
    ) -> bool:
        cursor = connection.execute(
            """
            UPDATE work_item_plan_generation_attempts
            SET status = ?, outcome = ?, completed_at = ?, plan_id = ?, error_json = NULL, updated_at = ?
            WHERE id = ? AND status = ?
            """,
            (
                WORK_ITEM_PLAN_GENERATION_ATTEMPT_SUCCEEDED,
                outcome,
                now,
                plan_id,
                now,
                attempt_id,
                WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING,
            ),
        )
        return cursor.rowcount == 1

    def _mark_work_item_plan_generation_attempt_failed_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        attempt_id: str,
        error: dict[str, Any],
        now: str,
    ) -> bool:
        code = str(error.get("code") or "")
        exception_type = str(error.get("exception_type") or "")
        if code == "total_deadline_exceeded" or exception_type in {
            "PlanningAgentDeadlineExceededError",
            "PlanningAgentTimeoutError",
        }:
            outcome = "timed_out"
        elif code == "service_cancelled" or exception_type == "PlanningAgentCancelledError":
            outcome = "cancelled"
        else:
            outcome = "failed"
        cursor = connection.execute(
            """
            UPDATE work_item_plan_generation_attempts
            SET status = ?, outcome = ?, completed_at = ?, error_json = ?, updated_at = ?
            WHERE id = ? AND status = ?
            """,
            (
                WORK_ITEM_PLAN_GENERATION_ATTEMPT_FAILED,
                outcome,
                now,
                _json_dumps_any(_bound_json(error)),
                now,
                attempt_id,
                WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING,
            ),
        )
        return cursor.rowcount == 1

    def _prepare_work_item_plan_generation(
        self,
        work_item_id: str,
        *,
        created_by: str | None,
        generation_job_id: str | None,
        emit_progress: Callable[..., None],
        budget: PlanningExecutionBudget | None = None,
    ) -> WorkItemPlanGenerationPreparation:
        def operation() -> WorkItemPlanGenerationPreparation:
            now = current_timestamp()
            attempt_id = str(uuid4())
            with open_connection(self.sqlite_path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                work_item_row = connection.execute(
                    "SELECT * FROM work_items WHERE id = ?",
                    (work_item_id,),
                ).fetchone()
                if work_item_row is None:
                    raise WorkItemNotFoundError(f"Work item not found: {work_item_id}")
                work_item = _work_item_from_row(work_item_row)
                running_attempt = connection.execute(
                    """
                    SELECT id FROM work_item_plan_generation_attempts
                    WHERE work_item_id = ? AND status = ?
                    LIMIT 1
                    """,
                    (work_item_id, WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING),
                ).fetchone()
                if running_attempt is not None or work_item.status == WORK_ITEM_STATUS_PLANNING:
                    raise WorkItemPlanConflictError("Work item plan generation is already in progress")
                self._create_work_item_plan_generation_attempt_in_connection(
                    connection,
                    attempt_id=attempt_id,
                    work_item=work_item,
                    job_id=generation_job_id,
                    created_by=created_by,
                    now=now,
                    budget=budget,
                )
                connection.execute(
                    "UPDATE work_items SET status = ?, updated_at = ? WHERE id = ?",
                    (WORK_ITEM_STATUS_PLANNING, now, work_item_id),
                )
            emit_progress(
                "status_updated",
                work_item_id=work_item_id,
                work_item_status=WORK_ITEM_STATUS_PLANNING,
                attempt_id=attempt_id,
            )
            return WorkItemPlanGenerationPreparation(
                work_item=work_item,
                attempt_id=attempt_id,
                previous_status=work_item.status,
                previous_plan_id=work_item.current_plan_id,
            )

        return retry_sqlite_busy(operation)

    def _plan_generation_error_payload(self, exc: BaseException, *, stage: str) -> dict[str, Any]:
        return {
            "message": str(exc) or type(exc).__name__,
            "exception_type": type(exc).__name__,
            "stage": stage,
            "retryable": is_sqlite_busy_error(exc),
            "sqlite_busy": is_sqlite_busy_error(exc),
        }

    def _record_work_item_plan_generation_failure(
        self,
        preparation: WorkItemPlanGenerationPreparation,
        exc: BaseException,
        *,
        stage: str,
    ) -> None:
        error = self._plan_generation_error_payload(exc, stage=stage)

        def operation() -> None:
            now = current_timestamp()
            with open_connection(self.sqlite_path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                finalized = self._mark_work_item_plan_generation_attempt_failed_in_connection(
                    connection,
                    attempt_id=preparation.attempt_id,
                    error=error,
                    now=now,
                )
                if not finalized:
                    return
                self._restore_work_item_after_generation_failure_in_connection(
                    connection,
                    work_item_id=preparation.work_item.id,
                    metadata={
                        "previous_status": preparation.previous_status,
                        "previous_plan_id": preparation.previous_plan_id,
                    },
                    now=now,
                )

        try:
            retry_sqlite_busy(operation)
        except Exception:
            return

    def abort_work_item_plan_generation(
        self,
        generation_job_id: str,
        *,
        code: str,
        stage: str,
        reason: str,
    ) -> bool:
        """Idempotently fail the running attempt owned by a service job."""

        def operation() -> bool:
            now = current_timestamp()
            with open_connection(self.sqlite_path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    """
                    SELECT * FROM work_item_plan_generation_attempts
                    WHERE job_id = ? AND status = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                    """,
                    (generation_job_id, WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING),
                ).fetchone()
                if row is None:
                    return False
                metadata = _decode_json(row["metadata_json"])
                finalized = self._mark_work_item_plan_generation_attempt_failed_in_connection(
                    connection,
                    attempt_id=str(row["id"]),
                    error={
                        "code": code,
                        "stage": stage,
                        "reason": reason,
                        "message": reason,
                        "exception_type": "PlanGenerationAborted",
                        "retryable": code in {"total_deadline_exceeded", "service_cancelled"},
                    },
                    now=now,
                )
                if not finalized:
                    return False
                self._restore_work_item_after_generation_failure_in_connection(
                    connection,
                    work_item_id=str(row["work_item_id"]),
                    metadata=metadata,
                    now=now,
                )
                return True

        return retry_sqlite_busy(operation)

    def recover_stale_work_item_plan_generation_attempts(self) -> dict[str, int]:
        """Fail attempts left running by an earlier API process."""

        def operation() -> dict[str, int]:
            recovered = 0
            restored = 0
            skipped_restore = 0
            now = current_timestamp()
            with open_connection(self.sqlite_path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                rows = connection.execute(
                    """
                    SELECT * FROM work_item_plan_generation_attempts
                    WHERE status = ?
                    ORDER BY created_at, id
                    """,
                    (WORK_ITEM_PLAN_GENERATION_ATTEMPT_RUNNING,),
                ).fetchall()
                for row in rows:
                    finalized = self._mark_work_item_plan_generation_attempt_failed_in_connection(
                        connection,
                        attempt_id=str(row["id"]),
                        error={
                            "code": "startup_recovery",
                            "stage": "startup",
                            "reason": "Plan generation was interrupted by process restart",
                            "message": "Plan generation was interrupted by process restart",
                            "exception_type": "PlanGenerationInterrupted",
                            "retryable": True,
                        },
                        now=now,
                    )
                    if not finalized:
                        continue
                    recovered += 1
                    metadata = _decode_json(row["metadata_json"])
                    if self._restore_work_item_after_generation_failure_in_connection(
                        connection,
                        work_item_id=str(row["work_item_id"]),
                        metadata=metadata,
                        now=now,
                    ):
                        restored += 1
                    else:
                        skipped_restore += 1
            return {
                "recovered": recovered,
                "restored": restored,
                "skipped_restore": skipped_restore,
            }

        return retry_sqlite_busy(operation)

    def _restore_work_item_after_generation_failure_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        metadata: dict[str, Any] | None,
        now: str,
    ) -> bool:
        if not isinstance(metadata, dict):
            return False
        previous_status = metadata.get("previous_status")
        previous_plan_id = metadata.get("previous_plan_id")
        if not isinstance(previous_status, str) or not (
            previous_plan_id is None or isinstance(previous_plan_id, str)
        ):
            return False
        cursor = connection.execute(
            """
            UPDATE work_items
            SET status = ?, current_plan_id = ?, updated_at = ?
            WHERE id = ? AND status = ? AND current_plan_id IS ?
            """,
            (
                previous_status,
                previous_plan_id,
                now,
                work_item_id,
                WORK_ITEM_STATUS_PLANNING,
                previous_plan_id,
            ),
        )
        return cursor.rowcount == 1

    def _persist_generated_work_item_plan(
        self,
        preparation: WorkItemPlanGenerationPreparation,
        *,
        final_plan: FinalPlan,
        traces: list[AgentRunTrace],
        created_by: str | None,
        outcome: str = "succeeded_rule_only",
        semantic_quality: SemanticQualityResult | None = None,
    ) -> tuple[WorkItemPlanDetail, int]:
        def operation() -> tuple[WorkItemPlanDetail, int]:
            now = current_timestamp()
            plan_id = str(uuid4())
            with open_connection(self.sqlite_path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                version_row = connection.execute(
                    "SELECT COALESCE(MAX(version), 0) + 1 AS next_version FROM work_item_plans WHERE work_item_id = ?",
                    (preparation.work_item.id,),
                ).fetchone()
                version = int(version_row["next_version"])
                quality = semantic_quality or SemanticQualityResult(status="passed")
                approval_ready = quality.passed and outcome not in {
                    "degraded_fallback",
                    "degraded_rule_only",
                }
                plan_status = (
                    WORK_ITEM_PLAN_STATUS_PROPOSED
                    if approval_ready
                    else WORK_ITEM_PLAN_STATUS_DEGRADED
                )
                work_item_status = (
                    WORK_ITEM_STATUS_AWAITING_APPROVAL
                    if approval_ready
                    else WORK_ITEM_STATUS_PLAN_DEGRADED
                )
                self._insert_work_item_plan_in_connection(
                    connection,
                    plan_id=plan_id,
                    work_item_id=preparation.work_item.id,
                    version=version,
                    final_plan=final_plan,
                    status=plan_status,
                    outcome=outcome,
                    semantic_quality=quality,
                    created_by=created_by,
                    now=now,
                )
                self._insert_work_item_plan_steps_in_connection(
                    connection,
                    plan_id=plan_id,
                    final_plan=final_plan,
                    now=now,
                )
                for trace in traces:
                    self._insert_planning_agent_run_trace_in_connection(
                        connection,
                        trace,
                        work_item_id=preparation.work_item.id,
                        plan_id=plan_id,
                        now=now,
                    )
                if approval_ready:
                    self._create_planning_approval_records_for_plan_in_connection(
                        connection,
                        work_item_id=preparation.work_item.id,
                        plan_id=plan_id,
                        final_plan=final_plan,
                        now=now,
                    )
                    self._create_spec_freeze_approval_record_for_plan_in_connection(
                        connection,
                        work_item_id=preparation.work_item.id,
                        plan_id=plan_id,
                        now=now,
                    )
                work_item_cursor = connection.execute(
                    """
                    UPDATE work_items
                    SET current_plan_id = ?, status = ?, updated_at = ?
                    WHERE id = ? AND status = ?
                    """,
                    (
                        plan_id,
                        work_item_status,
                        now,
                        preparation.work_item.id,
                        WORK_ITEM_STATUS_PLANNING,
                    ),
                )
                if work_item_cursor.rowcount != 1:
                    raise WorkItemPlanConflictError(
                        "Work item planning state changed before Plan persistence"
                    )
                finalized = self._mark_work_item_plan_generation_attempt_succeeded_in_connection(
                    connection,
                    attempt_id=preparation.attempt_id,
                    plan_id=plan_id,
                    outcome=outcome,
                    now=now,
                )
                if not finalized:
                    raise WorkItemPlanConflictError(
                        "Plan generation attempt was already finalized"
                    )
                fallback_metadata = (
                    final_plan.agent.metadata if final_plan.agent is not None else {}
                )
                if fallback_metadata.get("fallback_used") == "rule_only":
                    plan_row = connection.execute(
                        "SELECT raw_plan_json FROM work_item_plans WHERE id = ?",
                        (plan_id,),
                    ).fetchone()
                    raw_plan = (
                        _decode_json(plan_row["raw_plan_json"])
                        if plan_row is not None
                        else None
                    )
                    if isinstance(raw_plan, dict):
                        agent = raw_plan.get("agent")
                        if isinstance(agent, dict):
                            metadata = agent.get("metadata")
                            if not isinstance(metadata, dict):
                                metadata = {}
                                agent["metadata"] = metadata
                            metadata["fallback_persisted"] = True
                            connection.execute(
                                "UPDATE work_item_plans SET raw_plan_json = ? WHERE id = ?",
                                (_json_dumps_any(raw_plan), plan_id),
                            )
                detail = self._get_work_item_plan_detail_in_connection(
                    connection,
                    preparation.work_item.id,
                    plan_id,
                )
                if detail is None:
                    raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
                return detail, version

        return retry_sqlite_busy(operation)

    def _generate_work_item_plan(
        self,
        work_item_id: str,
        *,
        created_by: str | None,
        runtime: PlanningAgentRuntime | None,
        progress_callback: WorkItemPlanProgressCallback | None,
        generation_job_id: str | None = None,
        budget: PlanningExecutionBudget | None = None,
    ) -> WorkItemPlanDetail:
        def emit_progress(event_type: str, **data: Any) -> None:
            if progress_callback is None:
                return
            try:
                progress_callback(event_type, data)
            except Exception:
                return

        stage = "prepare"
        preparation: WorkItemPlanGenerationPreparation | None = None
        try:
            preparation = self._prepare_work_item_plan_generation(
                work_item_id,
                created_by=created_by,
                generation_job_id=generation_job_id,
                emit_progress=emit_progress,
                budget=budget,
            )
            work_item = preparation.work_item
            emit_progress("work_item_loaded", work_item_id=work_item.id, status=work_item.status)
            requirement_metadata = dict(work_item.metadata or {})
            project = self.get_project(work_item.project_id)
            if project is not None:
                project_metadata = dict(requirement_metadata.get("project") or {})
                project_metadata["repo_path"] = project.repo_path
                requirement_metadata["project"] = project_metadata
            requirement = RequirementInput(
                id=work_item.id,
                title=work_item.title,
                description=work_item.description or "",
                requester=work_item.requester,
                source=work_item.source,
                metadata=requirement_metadata,
            )
            stage = "context"
            emit_progress("context_started")
            planning_context = ProjectContextProvider().build_planning_context(requirement)
            emit_progress("context_completed")
            stage = "planning"
            if runtime is None:
                emit_progress("rule_analysis_started")
                final_plan = plan_requirement_rule_only(requirement, planning_context)
                emit_progress(
                    "rule_analysis_completed",
                    rule_complexity_size=final_plan.complexity.size,
                    rule_complexity_score=final_plan.complexity.score,
                )
                quality = validate_fallback_plan_quality(
                    requirement, final_plan, agent_failure=False
                )
                result = AgentPlanningResult(
                    final_plan=final_plan,
                    used_agent=False,
                    traces=[],
                    outcome=(
                        "succeeded_rule_only" if quality.passed else "degraded_rule_only"
                    ),
                    agent_generation_status="not_requested",
                    semantic_quality=quality,
                )
            else:
                planning_attempt = getattr(runtime, "planning_attempt", None)
                if callable(planning_attempt):
                    with planning_attempt():
                        result = plan_work_item_with_runtime(
                            requirement,
                            planning_context,
                            runtime=runtime,
                            progress_callback=progress_callback,
                            budget=budget,
                        )
                else:
                    result = plan_work_item_with_runtime(
                        requirement,
                        planning_context,
                        runtime=runtime,
                        progress_callback=progress_callback,
                        budget=budget,
                    )
            final_plan = result.final_plan
            traces = result.traces or []
            outcome = result.outcome or (
                "succeeded_agent" if result.used_agent else "succeeded_rule_only"
            )
            semantic_quality = result.semantic_quality or validate_fallback_plan_quality(
                requirement,
                final_plan,
                agent_failure=result.fallback_reason is not None,
            )
            allow_deadline_degraded_persistence = (
                outcome in {"degraded_fallback", "degraded_rule_only"}
                and result.agent_generation_status == "timed_out"
                and budget is not None
                and budget.cancellation_reason is None
            )
            stage = "validation"
            if budget is not None and not allow_deadline_degraded_persistence:
                budget.raise_if_stopped()
            planning_language = resolve_planning_language(requirement.metadata, planning_context.metadata)
            human_gate_mode = self._planning_human_gate_mode()
            draft_for_gates = replace(final_plan, validation=None)
            draft_for_gates = apply_human_gate_policy(
                draft_for_gates,
                human_gate_mode=human_gate_mode,
                materialization_requested=human_gate_mode == "always_require",
                language=planning_language,
            )
            validation_target = final_plan if human_gate_mode == "always_skip" else draft_for_gates
            final_plan = replace(final_plan, human_gates=draft_for_gates.human_gates)
            emit_progress("validation_started")
            validation = validate_plan(validation_target)
            if not validation.ok:
                errors = "; ".join(issue.message for issue in validation.errors)
                raise ValueError(errors or "Generated plan failed validation")
            _validate_work_item_plan_steps(final_plan.decomposition.steps)
            emit_progress("validation_completed", validation_status="ok")
            stage = "persistence"
            if budget is not None and not allow_deadline_degraded_persistence:
                budget.raise_if_stopped()
            emit_progress("persistence_started")
            detail, version = self._persist_generated_work_item_plan(
                preparation,
                final_plan=final_plan,
                traces=traces,
                outcome=outcome,
                semantic_quality=semantic_quality,
                created_by=created_by,
            )
            emit_progress(
                "persistence_completed",
                plan_id=detail.plan.id,
                version=version,
                work_item_status=detail.work_item.status,
                outcome=outcome,
            )
            return detail
        except Exception as exc:
            if preparation is not None:
                self._record_work_item_plan_generation_failure(preparation, exc, stage=stage)
            raise

    def _insert_work_item_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        plan_id: str,
        work_item_id: str,
        version: int,
        final_plan: FinalPlan,
        status: str,
        outcome: str,
        semantic_quality: SemanticQualityResult,
        created_by: str | None,
        now: str,
    ) -> None:
        raw_plan = to_json_safe(final_plan)
        raw_plan.pop("execution_plan", None)
        agent_payload = raw_plan.get("agent")
        if not isinstance(agent_payload, dict):
            agent_payload = {"provider": "rule_only" if outcome.endswith("rule_only") else "unknown"}
            raw_plan["agent"] = agent_payload
        agent_metadata = agent_payload.get("metadata")
        if not isinstance(agent_metadata, dict):
            agent_metadata = {}
            agent_payload["metadata"] = agent_metadata
        agent_metadata.setdefault("plan_source", agent_payload.get("provider") or "unknown")
        agent_metadata.setdefault("generation_outcome", outcome)
        if outcome == "succeeded_rule_only":
            agent_metadata.setdefault("agent_generation_status", "not_applicable")
        execution_plan_status = "not_eligible"
        if should_compile_execution_plan(final_plan):
            try:
                execution_plan = compile_execution_plan(final_plan, plan_id=plan_id)
            except Exception as exc:  # noqa: BLE001 - compiler diagnostics must not discard the Plan.
                execution_plan_status = "failed"
                if isinstance(exc, ExecutionPlanCompilerError):
                    diagnostic = exc.to_diagnostic()
                    diagnostic["message"] = diagnostic["message"][:1000]
                    raw_plan["executionPlanCompilationError"] = diagnostic
                else:
                    raw_plan["executionPlanCompilationError"] = {
                        "code": "execution_plan_compilation_failed",
                        "type": exc.__class__.__name__,
                        "stage": "execution_plan_compilation",
                        "message": str(exc)[:1000],
                    }
            else:
                execution_plan_status = "compiled"
                raw_plan["executionPlan"] = execution_plan_to_wire(execution_plan)
                if execution_plan.spec_freeze is not None:
                    raw_plan["specFreeze"] = spec_freeze_to_wire(execution_plan.spec_freeze)
                if execution_plan.acceptance_test_skeleton is not None:
                    raw_plan["acceptanceTestSkeleton"] = acceptance_test_skeleton_to_wire(
                        execution_plan.acceptance_test_skeleton
                    )
        validation = final_plan.validation or validate_plan(final_plan)
        validation_errors = to_json_safe(validation.errors) if validation.errors else None
        connection.execute(
            """
            INSERT INTO work_item_plans (
              id,
              work_item_id,
              version,
              status,
              requirement_summary,
              complexity_size,
              complexity_score,
              complexity_json,
              decomposition_strategy,
              open_questions_json,
              risks_json,
              human_gates_json,
              raw_plan_json,
              validation_status,
              validation_errors_json,
              semantic_quality_status,
              semantic_quality_errors_json,
              execution_plan_status,
              created_by,
              created_at,
              updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                plan_id,
                work_item_id,
                version,
                status,
                final_plan.requirement_summary,
                final_plan.complexity.size,
                int(final_plan.complexity.score),
                _json_dumps_any(to_json_safe(final_plan.complexity)),
                final_plan.decomposition.strategy,
                _json_dumps_any(to_json_safe(final_plan.open_questions)),
                _json_dumps_any(to_json_safe(final_plan.risks)),
                _json_dumps_any(to_json_safe(final_plan.human_gates)),
                _json_dumps_any(raw_plan),
                "ok" if validation.ok else "failed",
                _json_dumps_any(validation_errors) if validation_errors is not None else None,
                semantic_quality.status,
                _json_dumps_any(to_json_safe(semantic_quality.issues))
                if semantic_quality.issues
                else None,
                execution_plan_status,
                created_by,
                now,
                now,
            ),
        )
        execution_plan_payload = raw_plan.get("executionPlan") if isinstance(raw_plan, dict) else None
        if isinstance(execution_plan_payload, dict):
            self._create_execution_plan_records_in_connection(
                connection,
                work_item_id=work_item_id,
                plan_id=plan_id,
                execution_plan=execution_plan_payload,
                now=now,
            )
        spec_freeze_payload = raw_plan.get("specFreeze") if isinstance(raw_plan, dict) else None
        if isinstance(spec_freeze_payload, dict):
            self._upsert_spec_freeze_in_connection(
                connection,
                work_item_id=work_item_id,
                plan_id=plan_id,
                payload=spec_freeze_payload,
                now=now,
            )

    def _phase08_stable_id(self, *parts: object) -> str:
        raw = ":".join(str(part) for part in parts)
        if len(raw) <= 180:
            return raw
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
        return f"{raw[:150]}:{digest}"

    def _create_execution_plan_records_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
        execution_plan: dict[str, Any],
        now: str,
    ) -> None:
        validate_execution_plan_wire(execution_plan)
        wave_by_package_id = self._execution_plan_wave_by_package_id(execution_plan)
        packages = [package for package in execution_plan.get("packages") or [] if isinstance(package, dict)]
        package_ids = [str(package.get("id") or "").strip() for package in packages if str(package.get("id") or "").strip()]
        if package_ids:
            placeholders = ", ".join("?" for _ in package_ids)
            connection.execute(
                f"""
                DELETE FROM work_item_execution_packages
                WHERE plan_id = ?
                  AND materialized_task_id IS NULL
                  AND package_id NOT IN ({placeholders})
                """,
                (plan_id, *package_ids),
            )
        else:
            connection.execute(
                "DELETE FROM work_item_execution_packages WHERE plan_id = ? AND materialized_task_id IS NULL",
                (plan_id,),
            )
        for package in packages:
            package_id = str(package.get("id") or "").strip()
            if not package_id:
                continue
            package_metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
            isolation_hints = {
                "executionPlan": {
                    "schemaVersion": execution_plan.get("schemaVersion"),
                    "planId": execution_plan.get("planId") or plan_id,
                    "workPackageId": package_id,
                    "waveId": wave_by_package_id.get(package_id),
                    "role": package.get("role"),
                    "sourceStepIds": list(package.get("sourceStepIds") or []),
                    "parallelGroup": package.get("parallelGroup"),
                    "isolationMode": package.get("isolationMode"),
                }
            }
            if package_metadata:
                isolation_hints["executionPlan"]["metadata"] = package_metadata
            connection.execute(
                """
                INSERT INTO work_item_execution_packages (
                  id, work_item_id, plan_id, package_id, wave_id, title, description,
                  role, task_type, source_plan_step_ids_json, affected_paths_json,
                  required_capabilities_json, human_gate_required, isolation_hints_json,
                  status, materialized_task_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                ON CONFLICT(plan_id, package_id) DO UPDATE SET
                  wave_id = excluded.wave_id,
                  title = excluded.title,
                  description = excluded.description,
                  role = excluded.role,
                  task_type = excluded.task_type,
                  source_plan_step_ids_json = excluded.source_plan_step_ids_json,
                  affected_paths_json = excluded.affected_paths_json,
                  required_capabilities_json = excluded.required_capabilities_json,
                  human_gate_required = excluded.human_gate_required,
                  isolation_hints_json = excluded.isolation_hints_json,
                  updated_at = excluded.updated_at
                """,
                (
                    self._phase08_stable_id(plan_id, "package", package_id),
                    work_item_id,
                    plan_id,
                    package_id,
                    str(wave_by_package_id.get(package_id) or ""),
                    str(package.get("title") or package_id),
                    str(package.get("description") or ""),
                    str(package.get("role") or "implementation"),
                    str(package.get("taskType") or package.get("role") or "implementation"),
                    _json_dumps_any(list(package.get("sourceStepIds") or [])),
                    _json_dumps_any(list(package.get("affectedPaths") or [])),
                    _json_dumps_any(list(package.get("requiredCapabilities") or [])),
                    1 if package.get("humanGateRequired") else 0,
                    _json_dumps(isolation_hints),
                    EXECUTION_PACKAGE_STATUS_PLANNED,
                    now,
                    now,
                ),
            )
        connection.execute("DELETE FROM work_item_execution_dependencies WHERE plan_id = ?", (plan_id,))
        for edge in execution_plan.get("dependencyEdges") or []:
            if not isinstance(edge, dict):
                continue
            upstream = str(edge.get("upstreamPackageId") or "")
            downstream = str(edge.get("downstreamPackageId") or "")
            dependency_type = str(edge.get("type") or "finish_to_start")
            edge_metadata = edge.get("metadata") if isinstance(edge.get("metadata"), dict) else {}
            metadata = {
                **edge_metadata,
                "sourceStepDependency": edge.get("sourceStepDependency"),
                "reason": edge.get("reason"),
                "hardness": edge.get("hardness") or "hard",
            }
            connection.execute(
                """
                INSERT INTO work_item_execution_dependencies (
                  id, work_item_id, plan_id, upstream_package_id, downstream_package_id,
                  dependency_type, metadata_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._phase08_stable_id(plan_id, "dependency", upstream, downstream, dependency_type),
                    work_item_id,
                    plan_id,
                    upstream,
                    downstream,
                    dependency_type,
                    _json_dumps(metadata),
                    now,
                ),
            )
        connection.execute("DELETE FROM work_item_execution_conflicts WHERE plan_id = ?", (plan_id,))
        for edge in execution_plan.get("conflictEdges") or []:
            if not isinstance(edge, dict):
                continue
            left = str(edge.get("leftPackageId") or "")
            right = str(edge.get("rightPackageId") or "")
            severity = str(edge.get("severity") or "warning")
            reason = str(edge.get("reason") or "")
            conflict_hash = hashlib.sha256(
                _json_dumps_any([left, right, severity, reason]).encode("utf-8")
            ).hexdigest()[:16]
            connection.execute(
                """
                INSERT INTO work_item_execution_conflicts (
                  id, work_item_id, plan_id, left_package_id, right_package_id,
                  severity, reason, metadata_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._phase08_stable_id(plan_id, "conflict", conflict_hash),
                    work_item_id,
                    plan_id,
                    left,
                    right,
                    severity,
                    reason,
                    _json_dumps({}),
                    now,
                ),
            )

    def create_execution_plan_records(self, plan_id: str, execution_plan: dict[str, Any]) -> list[WorkItemExecutionPackageRecord]:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT work_item_id FROM work_item_plans WHERE id = ?",
                (plan_id,),
            ).fetchone()
            if row is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            connection.execute("BEGIN IMMEDIATE")
            self._create_execution_plan_records_in_connection(
                connection,
                work_item_id=row["work_item_id"],
                plan_id=plan_id,
                execution_plan=execution_plan,
                now=now,
            )
            rows = connection.execute(
                """
                SELECT * FROM work_item_execution_packages
                WHERE plan_id = ?
                ORDER BY wave_id ASC, package_id ASC
                """,
                (plan_id,),
            ).fetchall()
        return [_work_item_execution_package_from_row(row) for row in rows]

    def _upsert_spec_freeze_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
        payload: dict[str, Any],
        now: str,
    ) -> WorkItemSpecFreezeRecord:
        version = int(payload.get("version") or 1)
        spec_freeze_id = str(payload.get("id") or self._phase08_stable_id(plan_id, "spec-freeze", version))
        status = str(payload.get("status") or SPEC_FREEZE_STATUS_DRAFT)
        if status not in SPEC_FREEZE_STATUSES:
            raise ValueError(f"Unsupported Spec Freeze status: {status}")
        connection.execute(
            """
            INSERT INTO work_item_spec_freezes (
              id, work_item_id, plan_id, version, status, api_contract_json, db_contract_json,
              state_transitions_json, acceptance_criteria_json, shared_types_json,
              module_ownership_json, human_gate_required, approved_at, approved_by,
              rejection_reason, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
            ON CONFLICT(plan_id, version) DO UPDATE SET
              id = excluded.id,
              status = excluded.status,
              api_contract_json = excluded.api_contract_json,
              db_contract_json = excluded.db_contract_json,
              state_transitions_json = excluded.state_transitions_json,
              acceptance_criteria_json = excluded.acceptance_criteria_json,
              shared_types_json = excluded.shared_types_json,
              module_ownership_json = excluded.module_ownership_json,
              human_gate_required = excluded.human_gate_required,
              approved_at = excluded.approved_at,
              updated_at = excluded.updated_at
            """,
            (
                spec_freeze_id,
                work_item_id,
                plan_id,
                version,
                status,
                _json_dumps(payload.get("apiContract") if isinstance(payload.get("apiContract"), dict) else {}),
                _json_dumps(payload.get("dbContract") if isinstance(payload.get("dbContract"), dict) else {}),
                _json_dumps(payload.get("stateTransitions") if isinstance(payload.get("stateTransitions"), dict) else {}),
                _json_dumps_any(payload.get("acceptanceCriteria") or []),
                _json_dumps(payload.get("sharedTypes") if isinstance(payload.get("sharedTypes"), dict) else {}),
                _json_dumps(payload.get("moduleOwnership") if isinstance(payload.get("moduleOwnership"), dict) else {}),
                1 if payload.get("humanGateRequired") else 0,
                payload.get("approvedAt") if isinstance(payload.get("approvedAt"), str) else None,
                now,
                now,
            ),
        )
        row = connection.execute("SELECT * FROM work_item_spec_freezes WHERE id = ?", (spec_freeze_id,)).fetchone()
        return _work_item_spec_freeze_from_row(row)

    def create_spec_freeze(
        self,
        work_item_id: str,
        plan_id: str,
        payload: dict[str, Any],
    ) -> WorkItemSpecFreezeRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            if self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id) is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            connection.execute("BEGIN IMMEDIATE")
            return self._upsert_spec_freeze_in_connection(
                connection,
                work_item_id=work_item_id,
                plan_id=plan_id,
                payload=payload,
                now=now,
            )

    def list_execution_packages(self, work_item_id: str, plan_id: str) -> list[WorkItemExecutionPackageRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_execution_packages
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY wave_id ASC, package_id ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_execution_package_from_row(row) for row in rows]

    def list_execution_dependencies(self, work_item_id: str, plan_id: str) -> list[WorkItemExecutionDependencyRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_execution_dependencies
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_execution_dependency_from_row(row) for row in rows]

    def list_execution_conflicts(self, work_item_id: str, plan_id: str) -> list[WorkItemExecutionConflictRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_execution_conflicts
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_execution_conflict_from_row(row) for row in rows]

    def update_execution_package_status(
        self,
        package_id: str,
        status: str,
        *,
        materialized_task_id: str | None = None,
    ) -> WorkItemExecutionPackageRecord:
        if status not in EXECUTION_PACKAGE_STATUSES:
            raise ValueError(f"Unsupported execution package status: {status}")
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                """
                UPDATE work_item_execution_packages
                SET status = ?,
                    materialized_task_id = COALESCE(?, materialized_task_id),
                    updated_at = ?
                WHERE id = ? OR package_id = ?
                """,
                (status, materialized_task_id, now, package_id, package_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemPlanNotFoundError(f"Execution package not found: {package_id}")
            row = connection.execute(
                "SELECT * FROM work_item_execution_packages WHERE id = ? OR package_id = ? LIMIT 1",
                (package_id, package_id),
            ).fetchone()
        return _work_item_execution_package_from_row(row)

    def list_spec_freezes(self, work_item_id: str, plan_id: str) -> list[WorkItemSpecFreezeRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_spec_freezes
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY version ASC, created_at ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_spec_freeze_from_row(row) for row in rows]

    def _update_spec_freeze_status(
        self,
        spec_freeze_id: str,
        status: str,
        *,
        approved_by: str | None = None,
        rejection_reason: str | None = None,
    ) -> WorkItemSpecFreezeRecord:
        if status not in SPEC_FREEZE_STATUSES:
            raise ValueError(f"Unsupported Spec Freeze status: {status}")
        now = current_timestamp()
        approved_at = now if status == SPEC_FREEZE_STATUS_APPROVED else None
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                """
                UPDATE work_item_spec_freezes
                SET status = ?, approved_at = ?, approved_by = ?, rejection_reason = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, approved_at, approved_by, rejection_reason, now, spec_freeze_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemPlanNotFoundError(f"Spec Freeze not found: {spec_freeze_id}")
            row = connection.execute("SELECT * FROM work_item_spec_freezes WHERE id = ?", (spec_freeze_id,)).fetchone()
        return _work_item_spec_freeze_from_row(row)

    def approve_spec_freeze(self, spec_freeze_id: str, approved_by: str | None = None) -> WorkItemSpecFreezeRecord:
        return self._update_spec_freeze_status(
            spec_freeze_id,
            SPEC_FREEZE_STATUS_APPROVED,
            approved_by=approved_by,
        )

    def reject_spec_freeze(
        self,
        spec_freeze_id: str,
        reason: str | None = None,
    ) -> WorkItemSpecFreezeRecord:
        return self._update_spec_freeze_status(
            spec_freeze_id,
            SPEC_FREEZE_STATUS_REJECTED,
            rejection_reason=reason,
        )

    def _patch_set_body_from_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        patch_set = payload.get("patchSet") if isinstance(payload.get("patchSet"), dict) else payload
        if not isinstance(patch_set, dict):
            raise ValueError("PatchSet payload must be an object")
        return patch_set

    def create_patch_set(self, payload: dict[str, Any]) -> WorkItemPatchSetRecord:
        patch_set = self._patch_set_body_from_payload(payload)
        patch_set_id = str(patch_set.get("id") or "").strip()
        work_item_id = str(patch_set.get("workItemId") or "").strip()
        plan_id = str(patch_set.get("planId") or "").strip()
        work_package_id = str(patch_set.get("workPackageId") or "").strip()
        producing_task_id = str(patch_set.get("producingTaskId") or "").strip()
        base_commit = str(patch_set.get("baseCommit") or "").strip()
        if not all((patch_set_id, work_item_id, plan_id, work_package_id, producing_task_id, base_commit)):
            raise ValueError("PatchSet id, workItemId, planId, workPackageId, producingTaskId, and baseCommit are required")
        status = str(patch_set.get("status") or PATCH_SET_STATUS_PENDING)
        if status == "ready_to_apply":
            status = PATCH_SET_STATUS_PENDING
        if status not in PATCH_SET_STATUSES:
            raise ValueError(f"Unsupported PatchSet status: {status}")
        diff_text = patch_set.get("diff") if isinstance(patch_set.get("diff"), str) and patch_set.get("diff") else None
        affected_paths = patch_set.get("affectedPaths") or []
        if diff_text:
            canonical_patch = patch_generic.canonicalize_unified_patch(diff_text)
            diff_text = canonical_patch.diff
            affected_paths = list(dict.fromkeys([*canonical_patch.affected_paths, *affected_paths]))
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id) is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            connection.execute(
                """
                INSERT INTO work_item_patch_sets (
                  id, work_item_id, plan_id, work_package_id, producing_task_id, base_commit,
                  status, diff_artifact_path, diff_text, affected_paths_json, added_tests_json,
                  verification_commands_json, verification_result_json, assumptions_json,
                  integration_notes, risk_level, spec_freeze_id, declared_spec_drift,
                  superseded_by_patch_set_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  work_item_id = excluded.work_item_id,
                  plan_id = excluded.plan_id,
                  work_package_id = excluded.work_package_id,
                  producing_task_id = excluded.producing_task_id,
                  base_commit = excluded.base_commit,
                  status = excluded.status,
                  diff_artifact_path = excluded.diff_artifact_path,
                  diff_text = excluded.diff_text,
                  affected_paths_json = excluded.affected_paths_json,
                  added_tests_json = excluded.added_tests_json,
                  verification_commands_json = excluded.verification_commands_json,
                  verification_result_json = excluded.verification_result_json,
                  assumptions_json = excluded.assumptions_json,
                  integration_notes = excluded.integration_notes,
                  risk_level = excluded.risk_level,
                  spec_freeze_id = excluded.spec_freeze_id,
                  declared_spec_drift = excluded.declared_spec_drift,
                  updated_at = excluded.updated_at
                """,
                (
                    patch_set_id,
                    work_item_id,
                    plan_id,
                    work_package_id,
                    producing_task_id,
                    base_commit,
                    status,
                    patch_set.get("diffArtifactPath"),
                    diff_text,
                    _json_dumps_any(affected_paths),
                    _json_dumps_any(patch_set.get("addedTests") or []),
                    _json_dumps_any(patch_set.get("verificationCommands") or []),
                    _json_dumps(patch_set.get("verificationResult") if isinstance(patch_set.get("verificationResult"), dict) else {}),
                    _json_dumps_any(patch_set.get("assumptions") or []),
                    str(patch_set.get("integrationNotes") or ""),
                    str(patch_set.get("riskLevel") or "medium"),
                    patch_set.get("specFreezeId") if isinstance(patch_set.get("specFreezeId"), str) else None,
                    1 if patch_set.get("declaredSpecDrift") else 0,
                    now,
                    now,
                ),
            )
            supersedes_patch_set_id = patch_set.get("supersedesPatchSetId") or patch_set.get("supersedes_patch_set_id")
            if isinstance(supersedes_patch_set_id, str) and supersedes_patch_set_id.strip():
                old = connection.execute(
                    "SELECT * FROM work_item_patch_sets WHERE id = ?",
                    (supersedes_patch_set_id.strip(),),
                ).fetchone()
                if old is None:
                    raise WorkItemPlanNotFoundError(f"PatchSet not found: {supersedes_patch_set_id}")
                old_record = _work_item_patch_set_from_row(old)
                if old_record.work_item_id != work_item_id or old_record.plan_id != plan_id:
                    raise WorkItemPlanConflictError("Superseded PatchSet must belong to the same work item plan")
                if old_record.status not in PATCH_SET_SUPERSEDABLE_STATUSES:
                    raise WorkItemPlanConflictError(f"PatchSet cannot be superseded from status: {old_record.status}")
                connection.execute(
                    """
                    UPDATE work_item_patch_sets
                    SET status = ?, superseded_by_patch_set_id = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (PATCH_SET_STATUS_SUPERSEDED, patch_set_id, now, old_record.id),
                )
            row = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (patch_set_id,)).fetchone()
        return _work_item_patch_set_from_row(row)

    def list_patch_sets(self, work_item_id: str, plan_id: str) -> list[WorkItemPatchSetRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_patch_sets
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_patch_set_from_row(row) for row in rows]

    def has_unresolved_patch_sets(self, work_item_id: str, plan_id: str) -> bool:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT 1 FROM work_item_patch_sets
                WHERE work_item_id = ?
                  AND plan_id = ?
                  AND status NOT IN (?, ?)
                LIMIT 1
                """,
                (work_item_id, plan_id, PATCH_SET_STATUS_APPLIED, PATCH_SET_STATUS_SUPERSEDED),
            ).fetchone()
        return row is not None

    def list_required_patch_sets_for_tasks(
        self,
        work_item_id: str,
        plan_id: str,
        task_ids: list[str],
    ) -> list[WorkItemPatchSetRecord]:
        task_ids = list(dict.fromkeys(task_ids))
        if not task_ids:
            return []
        placeholders = ", ".join("?" for _ in task_ids)
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM work_item_patch_sets
                WHERE work_item_id = ?
                  AND plan_id = ?
                  AND producing_task_id IN ({placeholders})
                  AND status != ?
                ORDER BY created_at ASC, id ASC
                """,
                (work_item_id, plan_id, *task_ids, PATCH_SET_STATUS_SUPERSEDED),
            ).fetchall()
        return [_work_item_patch_set_from_row(row) for row in rows]

    def _materialized_task_requires_patch_set(self, work_item_id: str, plan_id: str, task_id: str) -> bool:
        links = self.list_materialized_task_links_for_task(task_id)
        for link in links:
            if link.work_item_id != work_item_id or link.plan_id != plan_id:
                continue
            if link.link_type != "work_package_task":
                return False
            metadata = link.metadata if isinstance(link.metadata, dict) else {}
            execution_plan = metadata.get("executionPlan") if isinstance(metadata.get("executionPlan"), dict) else None
            if execution_plan is None:
                return False
            role = str(metadata.get("workPackageRole") or execution_plan.get("role") or "").lower()
            if role in {"contract", "implementation"}:
                return True
        return False

    def are_task_patch_sets_integrated(
        self,
        work_item_id: str,
        plan_id: str,
        task_ids: list[str],
    ) -> bool:
        task_ids = list(dict.fromkeys(task_ids))
        patch_sets = self.list_required_patch_sets_for_tasks(work_item_id, plan_id, task_ids)
        if not patch_sets:
            return not any(self._materialized_task_requires_patch_set(work_item_id, plan_id, task_id) for task_id in task_ids)
        work_item = self.get_work_item(work_item_id)
        if work_item is None:
            return False
        state = self.get_project_state(
            work_item.project_id,
            work_item_plan_integration_state_key(work_item_id, plan_id),
        )
        if state is None:
            state = self.get_project_state(
                work_item.project_id,
                legacy_work_item_plan_integration_state_key(work_item_id, plan_id),
            )
        value = state.value if state is not None and isinstance(state.value, dict) else {}
        if not str(value.get("headCommit") or "").strip():
            return False
        applied = value.get("appliedPatchSetIds") or value.get("applied_patch_set_ids") or []
        if not isinstance(applied, list):
            return False
        applied_ids = {str(item) for item in applied}
        return all(patch_set.id in applied_ids for patch_set in patch_sets)

    def update_patch_set_status(self, patch_set_id: str, status: str) -> WorkItemPatchSetRecord:
        if status == "ready_to_apply":
            status = PATCH_SET_STATUS_PENDING
        if status not in PATCH_SET_STATUSES:
            raise ValueError(f"Unsupported PatchSet status: {status}")
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                "UPDATE work_item_patch_sets SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, patch_set_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemPlanNotFoundError(f"PatchSet not found: {patch_set_id}")
            row = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (patch_set_id,)).fetchone()
        return _work_item_patch_set_from_row(row)

    def supersede_patch_set(
        self,
        old_patch_set_id: str,
        new_patch_set_id: str | None = None,
    ) -> WorkItemPatchSetRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            old = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (old_patch_set_id,)).fetchone()
            if old is None:
                raise WorkItemPlanNotFoundError(f"PatchSet not found: {old_patch_set_id}")
            old_record = _work_item_patch_set_from_row(old)
            if old_record.status not in PATCH_SET_SUPERSEDABLE_STATUSES:
                raise WorkItemPlanConflictError(f"PatchSet cannot be superseded from status: {old_record.status}")
            if new_patch_set_id:
                new = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (new_patch_set_id,)).fetchone()
                if new is None:
                    raise WorkItemPlanNotFoundError(f"PatchSet not found: {new_patch_set_id}")
                new_record = _work_item_patch_set_from_row(new)
                if new_record.work_item_id != old_record.work_item_id or new_record.plan_id != old_record.plan_id:
                    raise WorkItemPlanConflictError("Superseding PatchSet must belong to the same work item plan")
            connection.execute(
                """
                UPDATE work_item_patch_sets
                SET status = ?, superseded_by_patch_set_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (PATCH_SET_STATUS_SUPERSEDED, new_patch_set_id, now, old_patch_set_id),
            )
            row = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (old_patch_set_id,)).fetchone()
        return _work_item_patch_set_from_row(row)

    def retry_patch_set(self, patch_set_id: str) -> WorkItemPatchSetRecord:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (patch_set_id,)).fetchone()
            if row is None:
                raise WorkItemPlanNotFoundError(f"PatchSet not found: {patch_set_id}")
            record = _work_item_patch_set_from_row(row)
            if record.status not in PATCH_SET_RETRYABLE_STATUSES:
                raise WorkItemPlanConflictError(f"PatchSet cannot be retried from status: {record.status}")
        return self.update_patch_set_status(patch_set_id, PATCH_SET_STATUS_PENDING)

    def record_patch_apply_attempt(self, payload: dict[str, Any]) -> WorkItemPatchApplyAttemptRecord:
        patch_set_id = str(payload.get("patch_set_id") or payload.get("patchSetId") or "").strip()
        integration_task_id = str(payload.get("integration_task_id") or payload.get("integrationTaskId") or "").strip()
        target_commit_before = str(payload.get("target_commit_before") or payload.get("targetCommitBefore") or "").strip()
        if not all((patch_set_id, integration_task_id, target_commit_before)):
            raise ValueError("patchSetId, integrationTaskId, and targetCommitBefore are required")
        status = str(payload.get("status") or PATCH_APPLY_ATTEMPT_STATUS_STARTED)
        if status not in PATCH_APPLY_ATTEMPT_STATUSES:
            raise ValueError(f"Unsupported PatchApplyAttempt status: {status}")
        attempt_id = str(payload.get("id") or uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            patch = connection.execute("SELECT id FROM work_item_patch_sets WHERE id = ?", (patch_set_id,)).fetchone()
            if patch is None:
                raise WorkItemPlanNotFoundError(f"PatchSet not found: {patch_set_id}")
            connection.execute(
                """
                INSERT INTO work_item_patch_apply_attempts (
                  id, patch_set_id, integration_task_id, target_commit_before, target_commit_after,
                  status, conflict_files_json, test_commands_json, test_result_json, error_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt_id,
                    patch_set_id,
                    integration_task_id,
                    target_commit_before,
                    payload.get("target_commit_after") or payload.get("targetCommitAfter"),
                    status,
                    _json_dumps_any(payload.get("conflict_files") or payload.get("conflictFiles") or []),
                    _json_dumps_any(payload.get("test_commands") or payload.get("testCommands") or []),
                    _json_dumps(payload.get("test_result") if isinstance(payload.get("test_result"), dict) else payload.get("testResult") if isinstance(payload.get("testResult"), dict) else {}),
                    _json_dumps(payload.get("error") if isinstance(payload.get("error"), dict) else None),
                    now,
                ),
            )
            row = connection.execute("SELECT * FROM work_item_patch_apply_attempts WHERE id = ?", (attempt_id,)).fetchone()
        return _work_item_patch_apply_attempt_from_row(row)

    def list_patch_apply_attempts(self, patch_set_id: str) -> list[WorkItemPatchApplyAttemptRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_patch_apply_attempts
                WHERE patch_set_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (patch_set_id,),
            ).fetchall()
        return [_work_item_patch_apply_attempt_from_row(row) for row in rows]

    def get_patch_set(self, patch_set_id: str) -> WorkItemPatchSetRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (patch_set_id,)).fetchone()
        return _work_item_patch_set_from_row(row) if row is not None else None

    def start_integration_run(
        self,
        *,
        project_id: str,
        work_item_id: str,
        plan_id: str,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        integration_task_id: str | None = None,
        status: str = INTEGRATION_RUN_STATUS_PENDING,
        force_new_attempt: bool = False,
    ) -> WorkItemIntegrationRunRecord:
        if status not in INTEGRATION_RUN_STATUSES:
            raise ValueError(f"Unsupported integration run status: {status}")
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            work_item = connection.execute(
                "SELECT * FROM work_items WHERE id = ? AND project_id = ?",
                (work_item_id, project_id),
            ).fetchone()
            if work_item is None:
                raise WorkItemNotFoundError(f"Work item not found: {work_item_id}")
            if self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id) is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            active = connection.execute(
                """
                SELECT * FROM work_item_integration_runs
                WHERE work_item_id = ? AND plan_id = ? AND status IN (?, ?, ?, ?)
                ORDER BY attempt DESC, created_at DESC
                LIMIT 1
                """,
                (
                    work_item_id,
                    plan_id,
                    INTEGRATION_RUN_STATUS_PENDING,
                    INTEGRATION_RUN_STATUS_RUNNING,
                    INTEGRATION_RUN_STATUS_PAUSED_FOR_DRIFT,
                    INTEGRATION_RUN_STATUS_VERIFYING,
                ),
            ).fetchone()
            if active is not None and not force_new_attempt:
                raise WorkItemPlanConflictError("Integration run is already active")
            latest_attempt = connection.execute(
                "SELECT MAX(attempt) AS attempt FROM work_item_integration_runs WHERE work_item_id = ? AND plan_id = ?",
                (work_item_id, plan_id),
            ).fetchone()
            attempt = int(latest_attempt["attempt"] or 0) + 1
            run_id = f"integration-{work_item_id}-{plan_id}-{attempt}"
            resolved_integration_task_id = integration_task_id or run_id
            connection.execute(
                """
                INSERT INTO work_item_integration_runs (
                  id, project_id, work_item_id, plan_id, workflow_id, workflow_run_id,
                  attempt, status, integration_task_id, applied_patch_set_ids_json,
                  blocked_patch_set_ids_json, repair_package_ids_json, delivery_allowed,
                  started_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '[]', '[]', 0, ?, ?, ?)
                """,
                (
                    run_id,
                    project_id,
                    work_item_id,
                    plan_id,
                    workflow_id,
                    workflow_run_id,
                    attempt,
                    status,
                    resolved_integration_task_id,
                    now if status != INTEGRATION_RUN_STATUS_PENDING else None,
                    now,
                    now,
                ),
            )
            row = connection.execute("SELECT * FROM work_item_integration_runs WHERE id = ?", (run_id,)).fetchone()
        return _work_item_integration_run_from_row(row)

    def update_integration_run(self, run_id: str, **updates: Any) -> WorkItemIntegrationRunRecord:
        allowed = {
            "workflow_id",
            "workflow_run_id",
            "status",
            "resource_lock_id",
            "current_patch_set_id",
            "applied_patch_set_ids",
            "blocked_patch_set_ids",
            "repair_package_ids",
            "target_base_commit",
            "target_head_commit",
            "full_verification_id",
            "delivery_allowed",
            "error",
            "started_at",
            "completed_at",
        }
        invalid = set(updates) - allowed
        if invalid:
            raise ValueError("Unsupported integration run update fields: " + ", ".join(sorted(invalid)))
        if "status" in updates and updates["status"] not in INTEGRATION_RUN_STATUSES:
            raise ValueError(f"Unsupported integration run status: {updates['status']}")
        column_map = {
            "applied_patch_set_ids": "applied_patch_set_ids_json",
            "blocked_patch_set_ids": "blocked_patch_set_ids_json",
            "repair_package_ids": "repair_package_ids_json",
            "delivery_allowed": "delivery_allowed",
            "error": "error_json",
        }
        values: list[Any] = []
        assignments: list[str] = []
        for key, value in updates.items():
            column = column_map.get(key, key)
            if key in {"applied_patch_set_ids", "blocked_patch_set_ids", "repair_package_ids"}:
                value = _json_dumps_any(value or [])
            elif key == "delivery_allowed":
                value = 1 if value else 0
            elif key == "error":
                value = _json_dumps(value if isinstance(value, dict) else None)
            assignments.append(f"{column} = ?")
            values.append(value)
        now = current_timestamp()
        assignments.append("updated_at = ?")
        values.append(now)
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                f"UPDATE work_item_integration_runs SET {', '.join(assignments)} WHERE id = ?",
                (*values, run_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemPlanNotFoundError(f"Integration run not found: {run_id}")
            row = connection.execute("SELECT * FROM work_item_integration_runs WHERE id = ?", (run_id,)).fetchone()
        return _work_item_integration_run_from_row(row)

    def get_integration_run(self, run_id: str) -> WorkItemIntegrationRunRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM work_item_integration_runs WHERE id = ?", (run_id,)).fetchone()
        return _work_item_integration_run_from_row(row) if row is not None else None

    def get_latest_integration_run(self, work_item_id: str, plan_id: str) -> WorkItemIntegrationRunRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM work_item_integration_runs
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY attempt DESC, created_at DESC
                LIMIT 1
                """,
                (work_item_id, plan_id),
            ).fetchone()
        return _work_item_integration_run_from_row(row) if row is not None else None

    def list_integration_runs(self, work_item_id: str, plan_id: str) -> list[WorkItemIntegrationRunRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_integration_runs
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY attempt ASC, created_at ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_integration_run_from_row(row) for row in rows]

    def record_integration_full_verification(self, payload: dict[str, Any]) -> WorkItemIntegrationVerificationRecord:
        integration_run_id = str(payload.get("integration_run_id") or payload.get("integrationRunId") or "").strip()
        work_item_id = str(payload.get("work_item_id") or payload.get("workItemId") or "").strip()
        plan_id = str(payload.get("plan_id") or payload.get("planId") or "").strip()
        integration_task_id = str(payload.get("integration_task_id") or payload.get("integrationTaskId") or "").strip()
        if not all((integration_run_id, work_item_id, plan_id, integration_task_id)):
            raise ValueError("integrationRunId, workItemId, planId, and integrationTaskId are required")
        verification_id = str(payload.get("id") or uuid4())
        status = str(payload.get("status") or FULL_VERIFICATION_STATUS_STARTED)
        if status not in FULL_VERIFICATION_STATUSES:
            raise ValueError(f"Unsupported full verification status: {status}")
        delivery_allowed = bool(payload.get("delivery_allowed") or payload.get("deliveryAllowed"))
        now = current_timestamp()
        completed_at = now if status in {FULL_VERIFICATION_STATUS_PASSED, FULL_VERIFICATION_STATUS_FAILED, FULL_VERIFICATION_STATUS_CANCELLED} else None
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            run = connection.execute("SELECT * FROM work_item_integration_runs WHERE id = ?", (integration_run_id,)).fetchone()
            if run is None:
                raise WorkItemPlanNotFoundError(f"Integration run not found: {integration_run_id}")
            connection.execute(
                """
                INSERT INTO work_item_integration_verifications (
                  id, integration_run_id, work_item_id, plan_id, integration_task_id, status,
                  commands_json, result_json, final_commit, delivery_allowed, error_json, created_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    verification_id,
                    integration_run_id,
                    work_item_id,
                    plan_id,
                    integration_task_id,
                    status,
                    _json_dumps_any(payload.get("commands") or []),
                    _json_dumps(payload.get("result") if isinstance(payload.get("result"), dict) else {}),
                    payload.get("final_commit") or payload.get("finalCommit"),
                    1 if delivery_allowed else 0,
                    _json_dumps(payload.get("error") if isinstance(payload.get("error"), dict) else None),
                    now,
                    completed_at,
                ),
            )
            connection.execute(
                """
                UPDATE work_item_integration_runs
                SET full_verification_id = ?, delivery_allowed = ?, target_head_commit = COALESCE(?, target_head_commit),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    verification_id,
                    1 if delivery_allowed else 0,
                    payload.get("final_commit") or payload.get("finalCommit"),
                    now,
                    integration_run_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM work_item_integration_verifications WHERE id = ?",
                (verification_id,),
            ).fetchone()
        return _work_item_integration_verification_from_row(row)

    def get_latest_integration_full_verification(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> WorkItemIntegrationVerificationRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM work_item_integration_verifications
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (work_item_id, plan_id),
            ).fetchone()
        return _work_item_integration_verification_from_row(row) if row is not None else None

    def get_work_item_integration_delivery_blocker(self, work_item_id: str, plan_id: str) -> dict[str, Any] | None:
        patch_sets = [
            patch_set
            for patch_set in self.list_patch_sets(work_item_id, plan_id)
            if patch_set.status != PATCH_SET_STATUS_SUPERSEDED
        ]
        latest_run = self.get_latest_integration_run(work_item_id, plan_id)
        latest_verification = self.get_latest_integration_full_verification(work_item_id, plan_id)
        active_patch_set_ids = [patch_set.id for patch_set in patch_sets]

        def blocker(
            code: str,
            label: str,
            message: str,
            **extra: Any,
        ) -> dict[str, Any]:
            return {
                "code": code,
                "label": label,
                "message": message,
                "activePatchSetIds": active_patch_set_ids,
                "latestRunId": latest_run.id if latest_run is not None else None,
                "latestRunStatus": latest_run.status if latest_run is not None else None,
                "latestVerificationId": latest_verification.id if latest_verification is not None else None,
                "latestVerificationStatus": latest_verification.status if latest_verification is not None else None,
                **extra,
            }

        if latest_run is not None and latest_run.status in INTEGRATION_RUN_ACTIVE_STATUSES:
            return blocker(
                "integration_running",
                "集成中",
                "Integration Arbiter is currently applying or verifying PatchSets.",
            )

        needs_repair_ids = [patch_set.id for patch_set in patch_sets if patch_set.status == PATCH_SET_STATUS_NEEDS_REPAIR]
        if needs_repair_ids or (latest_run is not None and latest_run.status == INTEGRATION_RUN_STATUS_NEEDS_REPAIR):
            return blocker(
                "integration_repair_required",
                "需修复",
                "Integration requires repair before delivery can continue.",
                needsRepairPatchSetIds=needs_repair_ids,
            )

        rejected_ids = [patch_set.id for patch_set in patch_sets if patch_set.status == PATCH_SET_STATUS_REJECTED]
        if rejected_ids:
            return blocker(
                "integration_rejected",
                "集成被拒绝",
                "One or more PatchSets were rejected and must be retried or superseded.",
                rejectedPatchSetIds=rejected_ids,
            )

        applying_ids = [patch_set.id for patch_set in patch_sets if patch_set.status == PATCH_SET_STATUS_APPLYING]
        if applying_ids:
            return blocker(
                "integration_running",
                "集成中",
                "One or more PatchSets are currently being applied.",
                applyingPatchSetIds=applying_ids,
            )

        pending_ids = [patch_set.id for patch_set in patch_sets if patch_set.status == PATCH_SET_STATUS_PENDING]
        if pending_ids:
            return blocker(
                "pending_integration",
                "待集成",
                "WorkItem has PatchSets that have not been applied by Integration Arbiter.",
                pendingPatchSetIds=pending_ids,
            )

        if latest_run is not None and latest_run.status == INTEGRATION_RUN_STATUS_FAILED:
            return blocker(
                "integration_failed",
                "集成失败",
                "The latest Integration Arbiter run failed.",
                error=latest_run.error,
            )

        if latest_verification is None:
            return blocker(
                "full_verification_required",
                "待全量验证",
                "Full integration verification has not passed yet.",
            )
        if latest_verification.status == FULL_VERIFICATION_STATUS_FAILED:
            return blocker(
                "full_verification_failed",
                "全量验证失败",
                "Full integration verification failed.",
                error=latest_verification.error,
            )
        if latest_verification.status != FULL_VERIFICATION_STATUS_PASSED or not latest_verification.delivery_allowed:
            return blocker(
                "full_verification_required",
                "待全量验证",
                "Full integration verification has not passed yet.",
            )
        return None

    def is_work_item_delivery_allowed(self, work_item_id: str, plan_id: str) -> bool:
        verification = self.get_latest_integration_full_verification(work_item_id, plan_id)
        return bool(
            self.get_work_item_integration_delivery_blocker(work_item_id, plan_id) is None
            and verification
            and verification.status == FULL_VERIFICATION_STATUS_PASSED
            and verification.delivery_allowed
        )

    def approve_patch_set_drift(
        self,
        patch_set_id: str,
        *,
        approved_by: str | None = None,
        reason: str | None = None,
        scope: dict[str, Any] | None = None,
    ) -> WorkItemPatchDriftApprovalRecord:
        approval_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            patch = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (patch_set_id,)).fetchone()
            if patch is None:
                raise WorkItemPlanNotFoundError(f"PatchSet not found: {patch_set_id}")
            patch_record = _work_item_patch_set_from_row(patch)
            connection.execute(
                """
                INSERT INTO work_item_patch_drift_approvals (
                  id, patch_set_id, work_item_id, plan_id, approved_by, reason, scope_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval_id,
                    patch_set_id,
                    patch_record.work_item_id,
                    patch_record.plan_id,
                    approved_by,
                    reason,
                    _json_dumps(scope or {}),
                    now,
                ),
            )
            row = connection.execute("SELECT * FROM work_item_patch_drift_approvals WHERE id = ?", (approval_id,)).fetchone()
        return _work_item_patch_drift_approval_from_row(row)

    def get_patch_set_drift_approval(self, patch_set_id: str) -> WorkItemPatchDriftApprovalRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM work_item_patch_drift_approvals
                WHERE patch_set_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (patch_set_id,),
            ).fetchone()
        return _work_item_patch_drift_approval_from_row(row) if row is not None else None

    def list_patch_set_drift_approvals(self, work_item_id: str, plan_id: str) -> list[WorkItemPatchDriftApprovalRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_patch_drift_approvals
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_patch_drift_approval_from_row(row) for row in rows]

    def create_repair_work_package(self, payload: dict[str, Any]) -> WorkItemRepairPackageRecord:
        work_item_id = str(payload.get("work_item_id") or payload.get("workItemId") or "").strip()
        plan_id = str(payload.get("plan_id") or payload.get("planId") or "").strip()
        repair_goal = str(payload.get("repair_goal") or payload.get("repairGoal") or "").strip()
        if not all((work_item_id, plan_id, repair_goal)):
            raise ValueError("workItemId, planId, and repairGoal are required")
        status = str(payload.get("status") or REPAIR_PACKAGE_STATUS_PENDING)
        if status not in REPAIR_PACKAGE_STATUSES:
            raise ValueError(f"Unsupported repair package status: {status}")
        package_id = str(payload.get("id") or uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id) is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            connection.execute(
                """
                INSERT INTO work_item_repair_packages (
                  id, work_item_id, plan_id, source_patch_set_ids_json, applied_patch_set_ids_json,
                  conflict_files_json, failed_tests_json, spec_freeze_id, repair_goal,
                  max_repair_attempts, attempt_count, status, created_task_id, produced_patch_set_id,
                  error_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    package_id,
                    work_item_id,
                    plan_id,
                    _json_dumps_any(payload.get("source_patch_set_ids") or payload.get("sourcePatchSetIds") or []),
                    _json_dumps_any(payload.get("applied_patch_set_ids") or payload.get("appliedPatchSetIds") or []),
                    _json_dumps_any(payload.get("conflict_files") or payload.get("conflictFiles") or []),
                    _json_dumps_any(payload.get("failed_tests") or payload.get("failedTests") or []),
                    payload.get("spec_freeze_id") or payload.get("specFreezeId"),
                    repair_goal,
                    int(payload.get("max_repair_attempts") or payload.get("maxRepairAttempts") or 2),
                    int(payload.get("attempt_count") or payload.get("attemptCount") or 0),
                    status,
                    payload.get("created_task_id") or payload.get("createdTaskId"),
                    payload.get("produced_patch_set_id") or payload.get("producedPatchSetId"),
                    _json_dumps(payload.get("error") if isinstance(payload.get("error"), dict) else None),
                    now,
                    now,
                ),
            )
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
        return _work_item_repair_package_from_row(row)

    def get_repair_work_package(self, package_id: str) -> WorkItemRepairPackageRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
        return _work_item_repair_package_from_row(row) if row is not None else None

    def list_repair_work_packages(self, work_item_id: str, plan_id: str) -> list[WorkItemRepairPackageRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_repair_packages
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_work_item_repair_package_from_row(row) for row in rows]

    def has_active_repair_work_packages(self, work_item_id: str, plan_id: str) -> bool:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT 1 FROM work_item_repair_packages
                WHERE work_item_id = ?
                  AND plan_id = ?
                  AND status IN (?, ?, ?)
                LIMIT 1
                """,
                (
                    work_item_id,
                    plan_id,
                    REPAIR_PACKAGE_STATUS_PENDING,
                    REPAIR_PACKAGE_STATUS_MATERIALIZED,
                    REPAIR_PACKAGE_STATUS_RUNNING,
                ),
            ).fetchone()
        return row is not None

    def _repair_task_description(
        self,
        package: WorkItemRepairPackageRecord,
        source_patches: list[WorkItemPatchSetRecord],
        *,
        target: dict[str, Any] | None = None,
        failure: dict[str, Any] | None = None,
        attempt: int,
    ) -> str:
        repair_context = {
            "type": "REPAIR_CONTEXT",
            "repairPackageId": package.id,
            "workItemId": package.work_item_id,
            "planId": package.plan_id,
            "sourcePatchSetIds": package.source_patch_set_ids,
            "appliedPatchSetIds": package.applied_patch_set_ids,
            "targetHeadCommit": (target or {}).get("headCommit"),
            "targetBaseCommit": (target or {}).get("baseCommit"),
            "conflictFiles": package.conflict_files,
            "failedTests": package.failed_tests,
            "failure": failure if isinstance(failure, dict) else package.error,
            "repairGoal": package.repair_goal,
            "attempt": attempt,
            "maxRepairAttempts": package.max_repair_attempts,
            "sourcePatchSets": [
                {
                    "id": patch.id,
                    "workPackageId": patch.work_package_id,
                    "producingTaskId": patch.producing_task_id,
                    "baseCommit": patch.base_commit,
                    "status": patch.status,
                    "affectedPaths": patch.affected_paths,
                    "verificationCommands": patch.verification_commands,
                    "diff": patch.diff_text,
                    "diffArtifactPath": patch.diff_artifact_path,
                }
                for patch in source_patches
            ],
            "instructions": [
                "Repair the source PatchSet against the current integration target.",
                "Produce a new PATCH_SET artifact with a canonical git diff.",
                "The replacement PatchSet should supersede one of sourcePatchSetIds when possible.",
            ],
        }
        return "\n\n".join(
            part
            for part in (
                package.repair_goal,
                "REPAIR_CONTEXT:\n" + json.dumps(repair_context, ensure_ascii=False, indent=2),
            )
            if part
        )

    def materialize_repair_work_package_task(
        self,
        package_id: str,
        *,
        target: dict[str, Any] | None = None,
        failure: dict[str, Any] | None = None,
        source: str = "integration_arbiter",
        actor: str | None = None,
        workflow_id: str | None = None,
        workflow_version: str | int | None = None,
    ) -> WorkItemRepairPackageRecord:
        self.ensure_builtin_workflow_definitions()
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
            if row is None:
                raise WorkItemPlanNotFoundError(f"Repair WorkPackage not found: {package_id}")
            package = _work_item_repair_package_from_row(row)
            if package.status in {REPAIR_PACKAGE_STATUS_RESOLVED, REPAIR_PACKAGE_STATUS_EXHAUSTED, REPAIR_PACKAGE_STATUS_CANCELLED}:
                return package
            if package.created_task_id:
                task_row = connection.execute("SELECT * FROM tasks WHERE id = ?", (package.created_task_id,)).fetchone()
                if task_row is not None:
                    if package.status == REPAIR_PACKAGE_STATUS_PENDING:
                        connection.execute(
                            "UPDATE work_item_repair_packages SET status = ?, updated_at = ? WHERE id = ?",
                            (REPAIR_PACKAGE_STATUS_MATERIALIZED, now, package.id),
                        )
                        row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package.id,)).fetchone()
                        return _work_item_repair_package_from_row(row)
                    return package
            if package.attempt_count >= package.max_repair_attempts:
                connection.execute(
                    "UPDATE work_item_repair_packages SET status = ?, error_json = ?, updated_at = ? WHERE id = ?",
                    (
                        REPAIR_PACKAGE_STATUS_EXHAUSTED,
                        _json_dumps({"reason": "max repair attempts exhausted", "source": source}),
                        now,
                        package.id,
                    ),
                )
                row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package.id,)).fetchone()
                return _work_item_repair_package_from_row(row)
            detail = self._get_work_item_plan_detail_in_connection(connection, package.work_item_id, package.plan_id)
            if detail is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {package.plan_id}")
            source_rows = []
            if package.source_patch_set_ids:
                placeholders = ", ".join("?" for _ in package.source_patch_set_ids)
                source_rows = connection.execute(
                    f"SELECT * FROM work_item_patch_sets WHERE id IN ({placeholders}) ORDER BY created_at ASC, id ASC",
                    tuple(package.source_patch_set_ids),
                ).fetchall()
            source_patches = [_work_item_patch_set_from_row(source_row) for source_row in source_rows]
            attempt = package.attempt_count + 1
            task = self._create_task_in_connection(
                connection,
                title=f"Repair PatchSet for {detail.work_item.title}",
                description=self._repair_task_description(package, source_patches, target=target, failure=failure, attempt=attempt),
                project_id=detail.work_item.project_id,
                workflow_id=workflow_id,
                workflow_version=workflow_version,
            )
            self._insert_work_item_task_link_in_connection(
                connection,
                work_item_id=package.work_item_id,
                plan_id=package.plan_id,
                plan_step_id=None,
                task_id=task.id,
                pipeline_step_id=None,
                link_type="repair_task",
                now=now,
                materialization_key=f"repair:{package.id}:attempt:{attempt}",
                metadata={
                    "repairPackageId": package.id,
                    "repairGoal": package.repair_goal,
                    "sourcePatchSetIds": package.source_patch_set_ids,
                    "appliedPatchSetIds": package.applied_patch_set_ids,
                    "source": source,
                    "actor": actor,
                    "attempt": attempt,
                },
            )
            connection.execute(
                """
                UPDATE work_item_repair_packages
                SET created_task_id = ?, status = ?, attempt_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (task.id, REPAIR_PACKAGE_STATUS_MATERIALIZED, attempt, now, package.id),
            )
            self._append_event_in_connection(
                connection,
                task.id,
                "REPAIR_TASK_MATERIALIZED",
                "Repair task materialized from repair package",
                {"repair_package_id": package.id, "work_item_id": package.work_item_id, "plan_id": package.plan_id},
            )
            self._recalculate_work_item_status_for_plan_in_connection(
                connection,
                package.work_item_id,
                package.plan_id,
                now=now,
            )
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package.id,)).fetchone()
        return _work_item_repair_package_from_row(row)

    def mark_repair_work_package_running(self, package_id: str) -> WorkItemRepairPackageRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                """
                UPDATE work_item_repair_packages
                SET status = ?, updated_at = ?
                WHERE id = ? AND status IN (?, ?)
                """,
                (
                    REPAIR_PACKAGE_STATUS_RUNNING,
                    now,
                    package_id,
                    REPAIR_PACKAGE_STATUS_PENDING,
                    REPAIR_PACKAGE_STATUS_MATERIALIZED,
                ),
            )
            if cursor.rowcount == 0:
                row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
                if row is None:
                    raise WorkItemPlanNotFoundError(f"Repair WorkPackage not found: {package_id}")
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
        return _work_item_repair_package_from_row(row)

    def find_patch_set_produced_by_task(
        self,
        work_item_id: str,
        plan_id: str,
        task_id: str,
        *,
        source_patch_set_ids: list[str] | None = None,
    ) -> WorkItemPatchSetRecord | None:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_patch_sets
                WHERE work_item_id = ?
                  AND plan_id = ?
                  AND producing_task_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (work_item_id, plan_id, task_id),
            ).fetchall()
            if not rows:
                return None
            candidates = [_work_item_patch_set_from_row(row) for row in rows]
            source_ids = [str(item) for item in (source_patch_set_ids or []) if item]
            if source_ids:
                placeholders = ", ".join("?" for _ in source_ids)
                source_rows = connection.execute(
                    f"SELECT * FROM work_item_patch_sets WHERE id IN ({placeholders})",
                    tuple(source_ids),
                ).fetchall()
                superseding_ids = {
                    str(row["superseded_by_patch_set_id"])
                    for row in source_rows
                    if row["superseded_by_patch_set_id"]
                }
                for candidate in candidates:
                    if candidate.id in superseding_ids:
                        return candidate
            return candidates[0]

    def retry_repair_work_package(self, package_id: str) -> WorkItemRepairPackageRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
            if row is None:
                raise WorkItemPlanNotFoundError(f"Repair WorkPackage not found: {package_id}")
            record = _work_item_repair_package_from_row(row)
            if record.attempt_count >= record.max_repair_attempts:
                connection.execute(
                    "UPDATE work_item_repair_packages SET status = ?, updated_at = ? WHERE id = ?",
                    (REPAIR_PACKAGE_STATUS_EXHAUSTED, now, package_id),
                )
                raise WorkItemPlanConflictError("Repair WorkPackage exceeded max repair attempts")
            connection.execute(
                """
                UPDATE work_item_repair_packages
                SET attempt_count = attempt_count + 1, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (REPAIR_PACKAGE_STATUS_PENDING, now, package_id),
            )
            updated = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
        return _work_item_repair_package_from_row(updated)

    def mark_repair_work_package_resolved(
        self,
        package_id: str,
        produced_patch_set_id: str | None = None,
    ) -> WorkItemRepairPackageRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            package_row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
            if package_row is None:
                raise WorkItemPlanNotFoundError(f"Repair WorkPackage not found: {package_id}")
            package = _work_item_repair_package_from_row(package_row)
            resolved_patch_set_id = produced_patch_set_id or package.produced_patch_set_id
            if resolved_patch_set_id:
                patch_row = connection.execute("SELECT * FROM work_item_patch_sets WHERE id = ?", (resolved_patch_set_id,)).fetchone()
                if patch_row is None:
                    raise WorkItemPlanNotFoundError(f"PatchSet not found: {resolved_patch_set_id}")
                patch = _work_item_patch_set_from_row(patch_row)
                if patch.work_item_id != package.work_item_id or patch.plan_id != package.plan_id:
                    raise WorkItemPlanConflictError("Produced PatchSet must belong to the repair package work item plan")
                if package.created_task_id and patch.producing_task_id != package.created_task_id:
                    raise WorkItemPlanConflictError("Produced PatchSet must be produced by the repair task")
                if package.source_patch_set_ids:
                    placeholders = ", ".join("?" for _ in package.source_patch_set_ids)
                    source_rows = connection.execute(
                        f"SELECT * FROM work_item_patch_sets WHERE id IN ({placeholders})",
                        tuple(package.source_patch_set_ids),
                    ).fetchall()
                    superseded_by_produced = any(
                        row["superseded_by_patch_set_id"] == resolved_patch_set_id for row in source_rows
                    )
                    if not superseded_by_produced and patch.producing_task_id != package.created_task_id:
                        raise WorkItemPlanConflictError("Produced PatchSet must supersede a source PatchSet or be produced by the repair task")
            connection.execute(
                """
                UPDATE work_item_repair_packages
                SET status = ?, produced_patch_set_id = COALESCE(?, produced_patch_set_id), updated_at = ?
                WHERE id = ?
                """,
                (REPAIR_PACKAGE_STATUS_RESOLVED, produced_patch_set_id, now, package_id),
            )
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
        return _work_item_repair_package_from_row(row)

    def mark_repair_work_package_exhausted(
        self,
        package_id: str,
        error: dict[str, Any] | None = None,
    ) -> WorkItemRepairPackageRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                """
                UPDATE work_item_repair_packages
                SET status = ?, error_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (REPAIR_PACKAGE_STATUS_EXHAUSTED, _json_dumps(error), now, package_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemPlanNotFoundError(f"Repair WorkPackage not found: {package_id}")
            row = connection.execute("SELECT * FROM work_item_repair_packages WHERE id = ?", (package_id,)).fetchone()
        return _work_item_repair_package_from_row(row)

    def _execution_plan_read_from_raw_plan(
        self,
        detail: WorkItemPlanDetail,
        execution_plan: dict[str, Any],
        *,
        source: str,
    ) -> WorkItemExecutionPlanRead:
        validate_execution_plan_wire(execution_plan)
        wave_by_package_id = self._execution_plan_wave_by_package_id(execution_plan)
        created_at = detail.plan.created_at
        updated_at = detail.plan.updated_at
        packages: list[WorkItemExecutionPackageRecord] = []
        for package in execution_plan.get("packages") or []:
            if not isinstance(package, dict):
                continue
            package_id = str(package.get("id") or "").strip()
            if not package_id:
                continue
            metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
            isolation_hints = {
                "executionPlan": {
                    "schemaVersion": execution_plan.get("schemaVersion"),
                    "planId": execution_plan.get("planId") or detail.plan.id,
                    "workPackageId": package_id,
                    "waveId": wave_by_package_id.get(package_id),
                    "role": package.get("role"),
                    "sourceStepIds": list(package.get("sourceStepIds") or []),
                    "parallelGroup": package.get("parallelGroup"),
                    "isolationMode": package.get("isolationMode"),
                    "metadata": metadata,
                }
            }
            packages.append(
                WorkItemExecutionPackageRecord(
                    id=self._phase08_stable_id(detail.plan.id, source, "package", package_id),
                    work_item_id=detail.work_item.id,
                    plan_id=detail.plan.id,
                    package_id=package_id,
                    wave_id=str(wave_by_package_id.get(package_id) or ""),
                    title=str(package.get("title") or package_id),
                    description=str(package.get("description") or ""),
                    role=str(package.get("role") or "implementation"),
                    task_type=str(package.get("taskType") or package.get("role") or "implementation"),
                    source_plan_step_ids=[str(item) for item in (package.get("sourceStepIds") or [])],
                    affected_paths=list(package.get("affectedPaths") or []),
                    required_capabilities=[str(item) for item in (package.get("requiredCapabilities") or [])],
                    human_gate_required=bool(package.get("humanGateRequired")),
                    isolation_hints=isolation_hints,
                    status=EXECUTION_PACKAGE_STATUS_PLANNED,
                    materialized_task_id=None,
                    created_at=created_at,
                    updated_at=updated_at,
                )
            )
        dependencies = [
            WorkItemExecutionDependencyRecord(
                id=self._phase08_stable_id(
                    detail.plan.id,
                    source,
                    "dependency",
                    edge.get("upstreamPackageId"),
                    edge.get("downstreamPackageId"),
                    edge.get("type") or "finish_to_start",
                ),
                work_item_id=detail.work_item.id,
                plan_id=detail.plan.id,
                upstream_package_id=str(edge.get("upstreamPackageId") or ""),
                downstream_package_id=str(edge.get("downstreamPackageId") or ""),
                dependency_type=str(edge.get("type") or "finish_to_start"),
                metadata={
                    **(edge.get("metadata") if isinstance(edge.get("metadata"), dict) else {}),
                    "sourceStepDependency": edge.get("sourceStepDependency"),
                    "reason": edge.get("reason"),
                    "hardness": edge.get("hardness") or "hard",
                },
                created_at=created_at,
            )
            for edge in execution_plan.get("dependencyEdges") or []
            if isinstance(edge, dict)
        ]
        conflicts = [
            WorkItemExecutionConflictRecord(
                id=self._phase08_stable_id(
                    detail.plan.id,
                    source,
                    "conflict",
                    edge.get("leftPackageId"),
                    edge.get("rightPackageId"),
                    edge.get("severity") or "warning",
                ),
                work_item_id=detail.work_item.id,
                plan_id=detail.plan.id,
                left_package_id=str(edge.get("leftPackageId") or ""),
                right_package_id=str(edge.get("rightPackageId") or ""),
                severity=str(edge.get("severity") or "warning"),
                reason=str(edge.get("reason") or ""),
                metadata={},
                created_at=created_at,
            )
            for edge in execution_plan.get("conflictEdges") or []
            if isinstance(edge, dict)
        ]
        return WorkItemExecutionPlanRead(
            work_item_id=detail.work_item.id,
            plan_id=detail.plan.id,
            source=source,
            packages=packages,
            dependencies=dependencies,
            conflicts=conflicts,
        )

    def _execution_plan_read_from_legacy_plan(self, detail: WorkItemPlanDetail) -> WorkItemExecutionPlanRead:
        packages = [
            WorkItemExecutionPackageRecord(
                id=self._phase08_stable_id(detail.plan.id, "legacy", "package", step.step_key),
                work_item_id=detail.work_item.id,
                plan_id=detail.plan.id,
                package_id=step.step_key,
                wave_id="legacy",
                title=step.title,
                description=step.description,
                role="implementation",
                task_type=step.suggested_task_type or "implementation",
                source_plan_step_ids=[step.step_key],
                affected_paths=step.affected_areas or [],
                required_capabilities=[],
                human_gate_required=step.human_gate_required,
                isolation_hints={"legacyPlanStepId": step.id, "stepKey": step.step_key},
                status=EXECUTION_PACKAGE_STATUS_PLANNED,
                materialized_task_id=None,
                created_at=step.created_at,
                updated_at=step.updated_at,
            )
            for step in detail.steps
        ]
        dependencies: list[WorkItemExecutionDependencyRecord] = []
        for step in detail.steps:
            for upstream in step.dependencies:
                dependencies.append(
                    WorkItemExecutionDependencyRecord(
                        id=self._phase08_stable_id(detail.plan.id, "legacy", "dependency", upstream, step.step_key),
                        work_item_id=detail.work_item.id,
                        plan_id=detail.plan.id,
                        upstream_package_id=str(upstream),
                        downstream_package_id=step.step_key,
                        dependency_type="finish_to_start",
                        metadata={"source": "legacy_plan_step"},
                        created_at=step.created_at,
                    )
                )
        return WorkItemExecutionPlanRead(
            work_item_id=detail.work_item.id,
            plan_id=detail.plan.id,
            source="legacy",
            packages=packages,
            dependencies=dependencies,
            conflicts=[],
        )

    def get_work_item_execution_plan(
        self,
        work_item_id: str,
        plan_id: str | None = None,
    ) -> WorkItemExecutionPlanRead | None:
        with open_connection(self.sqlite_path) as connection:
            resolved_plan_id = plan_id
            if resolved_plan_id is None:
                work_item = connection.execute("SELECT current_plan_id FROM work_items WHERE id = ?", (work_item_id,)).fetchone()
                if work_item is None or work_item["current_plan_id"] is None:
                    return None
                resolved_plan_id = work_item["current_plan_id"]
            detail = self._get_work_item_plan_detail_in_connection(connection, work_item_id, resolved_plan_id)
            if detail is None:
                return None
            package_rows = connection.execute(
                """
                SELECT * FROM work_item_execution_packages
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY wave_id ASC, package_id ASC
                """,
                (work_item_id, resolved_plan_id),
            ).fetchall()
            if package_rows:
                dependencies = self.list_execution_dependencies(work_item_id, resolved_plan_id)
                conflicts = self.list_execution_conflicts(work_item_id, resolved_plan_id)
                return WorkItemExecutionPlanRead(
                    work_item_id=work_item_id,
                    plan_id=resolved_plan_id,
                    source="db",
                    packages=[_work_item_execution_package_from_row(row) for row in package_rows],
                    dependencies=dependencies,
                    conflicts=conflicts,
                )
            execution_plan = self._execution_plan_from_raw_plan(detail.plan.raw_plan)
            if execution_plan is not None:
                return self._execution_plan_read_from_raw_plan(detail, execution_plan, source="raw_plan")
            return self._execution_plan_read_from_legacy_plan(detail)

    def get_work_item_spec_freezes(
        self,
        work_item_id: str,
        plan_id: str | None = None,
    ) -> WorkItemSpecFreezeListRead | None:
        with open_connection(self.sqlite_path) as connection:
            resolved_plan_id = plan_id
            if resolved_plan_id is None:
                work_item = connection.execute("SELECT current_plan_id FROM work_items WHERE id = ?", (work_item_id,)).fetchone()
                if work_item is None or work_item["current_plan_id"] is None:
                    return None
                resolved_plan_id = work_item["current_plan_id"]
            detail = self._get_work_item_plan_detail_in_connection(connection, work_item_id, resolved_plan_id)
            if detail is None:
                return None
            rows = connection.execute(
                """
                SELECT * FROM work_item_spec_freezes
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY version ASC, created_at ASC
                """,
                (work_item_id, resolved_plan_id),
            ).fetchall()
            if rows:
                return WorkItemSpecFreezeListRead(
                    work_item_id=work_item_id,
                    plan_id=resolved_plan_id,
                    source="db",
                    items=[_work_item_spec_freeze_from_row(row) for row in rows],
                )
            raw_spec = self._spec_freeze_from_raw_plan(detail.plan.raw_plan)
            if raw_spec is None:
                return WorkItemSpecFreezeListRead(
                    work_item_id=work_item_id,
                    plan_id=resolved_plan_id,
                    source="none",
                    items=[],
                )
            item = WorkItemSpecFreezeRecord(
                id=str(raw_spec.get("id") or self._phase08_stable_id(resolved_plan_id, "raw", "spec-freeze")),
                work_item_id=work_item_id,
                plan_id=resolved_plan_id,
                version=int(raw_spec.get("version") or 1),
                status=str(raw_spec.get("status") or SPEC_FREEZE_STATUS_DRAFT),
                api_contract=raw_spec.get("apiContract") if isinstance(raw_spec.get("apiContract"), dict) else {},
                db_contract=raw_spec.get("dbContract") if isinstance(raw_spec.get("dbContract"), dict) else {},
                state_transitions=raw_spec.get("stateTransitions") if isinstance(raw_spec.get("stateTransitions"), dict) else {},
                acceptance_criteria=list(raw_spec.get("acceptanceCriteria") or []),
                shared_types=raw_spec.get("sharedTypes") if isinstance(raw_spec.get("sharedTypes"), dict) else {},
                module_ownership=raw_spec.get("moduleOwnership") if isinstance(raw_spec.get("moduleOwnership"), dict) else {},
                human_gate_required=bool(raw_spec.get("humanGateRequired")),
                approved_at=raw_spec.get("approvedAt") if isinstance(raw_spec.get("approvedAt"), str) else None,
                approved_by=None,
                rejection_reason=None,
                created_at=detail.plan.created_at,
                updated_at=detail.plan.updated_at,
            )
            return WorkItemSpecFreezeListRead(
                work_item_id=work_item_id,
                plan_id=resolved_plan_id,
                source="raw_plan",
                items=[item],
            )

    def _insert_work_item_plan_steps_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        plan_id: str,
        final_plan: FinalPlan,
        now: str,
    ) -> None:
        delivery_by_id = {phase.id: phase for phase in final_plan.decomposition.delivery_phases}
        process_by_id = {phase.id: phase for phase in final_plan.decomposition.process_phases}
        for step in final_plan.decomposition.steps:
            delivery_phase = delivery_by_id.get(step.delivery_phase_id or "")
            process_phase = process_by_id.get(step.process_phase_id or "")
            connection.execute(
                """
                INSERT INTO work_item_plan_steps (
                  id,
                  plan_id,
                  step_key,
                  title,
                  description,
                  step_order,
                  delivery_phase_id,
                  delivery_phase_name,
                  delivery_phase_order,
                  process_phase_id,
                  process_phase_name,
                  process_phase_order,
                  expected_output,
                  acceptance_criteria_json,
                  dependencies_json,
                  suggested_task_type,
                  affected_areas_json,
                  verification_strategy_json,
                  risk_level,
                  human_gate_required,
                  metadata_json,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    plan_id,
                    step.id,
                    step.title,
                    step.description,
                    int(step.order),
                    delivery_phase.id if delivery_phase else None,
                    delivery_phase.name if delivery_phase else None,
                    delivery_phase.order if delivery_phase else None,
                    process_phase.id if process_phase else None,
                    process_phase.name if process_phase else None,
                    process_phase.order if process_phase else None,
                    step.expected_output,
                    _json_dumps_any(to_json_safe(step.acceptance_criteria)),
                    _json_dumps_any(to_json_safe(step.dependencies)),
                    step.suggested_task_type,
                    _json_dumps_any(to_json_safe(step.affected_areas)),
                    _json_dumps_any(to_json_safe(step.verification_strategy)),
                    step.risk_level,
                    1 if step.human_gate_required else 0,
                    _json_dumps(to_json_safe(step.metadata)) if step.metadata else None,
                    now,
                    now,
                ),
            )

    def _create_planning_approval_records_for_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
        final_plan: FinalPlan,
        now: str,
    ) -> None:
        for gate in final_plan.human_gates:
            if not gate.required:
                continue
            connection.execute(
                """
                INSERT INTO planning_approval_records (
                  id,
                  approval_request_id,
                  work_item_id,
                  plan_id,
                  gate_stage,
                  required_reason,
                  related_step_ids_json,
                  approval_status,
                  approver,
                  comment,
                  requested_at,
                  decided_at,
                  created_at,
                  updated_at
                )
                VALUES (?, NULL, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, NULL, ?, ?)
                """,
                (
                    str(uuid4()),
                    work_item_id,
                    plan_id,
                    gate.stage,
                    gate.reason,
                    _json_dumps_any(to_json_safe(gate.related_step_ids)),
                    APPROVAL_STATUS_PENDING,
                    now,
                    now,
                    now,
                ),
            )

    def _create_spec_freeze_approval_record_for_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
        now: str,
    ) -> None:
        if self._planning_human_gate_mode() == "always_skip":
            return
        row = connection.execute(
            "SELECT raw_plan_json FROM work_item_plans WHERE id = ? AND work_item_id = ?",
            (plan_id, work_item_id),
        ).fetchone()
        if row is None:
            return
        try:
            raw_plan = json.loads(row["raw_plan_json"] or "{}")
        except json.JSONDecodeError:
            raw_plan = {}
        spec_freeze = raw_plan.get("specFreeze") if isinstance(raw_plan, dict) else None
        if not isinstance(spec_freeze, dict) or not spec_freeze.get("humanGateRequired"):
            return
        existing = connection.execute(
            """
            SELECT id FROM planning_approval_records
            WHERE work_item_id = ? AND plan_id = ? AND gate_stage = ? AND required_reason = ?
            LIMIT 1
            """,
            (work_item_id, plan_id, SPEC_FREEZE_GATE_STAGE, SPEC_FREEZE_GATE_REASON),
        ).fetchone()
        if existing is not None:
            return
        connection.execute(
            """
            INSERT INTO planning_approval_records (
              id,
              approval_request_id,
              work_item_id,
              plan_id,
              gate_stage,
              required_reason,
              related_step_ids_json,
              approval_status,
              approver,
              comment,
              requested_at,
              decided_at,
              created_at,
              updated_at
            )
            VALUES (?, NULL, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, NULL, ?, ?)
            """,
            (
                str(uuid4()),
                work_item_id,
                plan_id,
                SPEC_FREEZE_GATE_STAGE,
                SPEC_FREEZE_GATE_REASON,
                _json_dumps_any([SPEC_FREEZE_GATE_MARKER]),
                APPROVAL_STATUS_PENDING,
                now,
                now,
                now,
            ),
        )

    def list_planning_approval_records(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> list[PlanningApprovalRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM planning_approval_records
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY requested_at ASC, id ASC
                """,
                (work_item_id, plan_id),
            ).fetchall()
        return [_planning_approval_record_from_row(row) for row in rows]

    def decide_planning_approval_record(
        self,
        work_item_id: str,
        plan_id: str,
        approval_record_id: str,
        *,
        approval_status: str,
        approver: str | None = None,
        comment: str | None = None,
    ) -> PlanningApprovalRecord:
        if approval_status not in APPROVAL_TERMINAL_STATUSES:
            raise ValueError(f"Unsupported approval status: {approval_status}")
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute(
                """
                UPDATE planning_approval_records
                SET approval_status = ?, approver = ?, comment = ?, decided_at = ?, updated_at = ?
                WHERE id = ? AND work_item_id = ? AND plan_id = ?
                """,
                (approval_status, approver, comment, now, now, approval_record_id, work_item_id, plan_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemPlanNotFoundError(f"Planning approval record not found: {approval_record_id}")
            row = connection.execute(
                "SELECT * FROM planning_approval_records WHERE id = ?",
                (approval_record_id,),
            ).fetchone()
        return _planning_approval_record_from_row(row)

    def _find_spec_freeze_approval_record_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
    ) -> Any:
        row = connection.execute(
            """
            SELECT * FROM planning_approval_records
            WHERE work_item_id = ? AND plan_id = ? AND gate_stage = ? AND required_reason = ?
            ORDER BY requested_at ASC, id ASC
            LIMIT 1
            """,
            (work_item_id, plan_id, SPEC_FREEZE_GATE_STAGE, SPEC_FREEZE_GATE_REASON),
        ).fetchone()
        if row is None:
            raise WorkItemPlanNotFoundError("Spec Freeze approval gate not found")
        return row

    def decide_work_item_plan_spec_freeze(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        approval_status: str,
        approver: str | None = None,
        comment: str | None = None,
    ) -> PlanningApprovalRecord:
        if approval_status not in {APPROVAL_STATUS_APPROVED, APPROVAL_STATUS_REJECTED}:
            raise ValueError(f"Unsupported Spec Freeze approval status: {approval_status}")
        now = current_timestamp()
        spec_status = "approved" if approval_status == APPROVAL_STATUS_APPROVED else "rejected"
        with open_connection(self.sqlite_path) as connection:
            row = self._find_spec_freeze_approval_record_in_connection(
                connection,
                work_item_id=work_item_id,
                plan_id=plan_id,
            )
            connection.execute(
                """
                UPDATE planning_approval_records
                SET approval_status = ?, approver = ?, comment = ?, decided_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (approval_status, approver, comment, now, now, row["id"]),
            )
            plan_row = connection.execute(
                "SELECT raw_plan_json, status FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                (plan_id, work_item_id),
            ).fetchone()
            if plan_row is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            if plan_row["status"] == WORK_ITEM_PLAN_STATUS_PROPOSED:
                connection.execute(
                    """
                    UPDATE work_item_plans
                    SET status = ?, approved_at = ?, updated_at = ?
                    WHERE id = ? AND work_item_id = ?
                    """,
                    (WORK_ITEM_PLAN_STATUS_APPROVED, now, now, plan_id, work_item_id),
                )
            try:
                raw_plan = json.loads(plan_row["raw_plan_json"] or "{}")
            except json.JSONDecodeError:
                raw_plan = {}
            spec_freeze = raw_plan.get("specFreeze") if isinstance(raw_plan, dict) else None
            if not isinstance(spec_freeze, dict):
                raise WorkItemPlanNotFoundError("Spec Freeze artifact not found")
            spec_freeze["status"] = spec_status
            spec_freeze["approvedAt"] = now if approval_status == APPROVAL_STATUS_APPROVED else None
            raw_plan["specFreeze"] = spec_freeze
            spec_freeze_row = connection.execute(
                """
                SELECT id FROM work_item_spec_freezes
                WHERE work_item_id = ? AND plan_id = ?
                ORDER BY version DESC, created_at DESC
                LIMIT 1
                """,
                (work_item_id, plan_id),
            ).fetchone()
            if spec_freeze_row is not None:
                connection.execute(
                    """
                    UPDATE work_item_spec_freezes
                    SET status = ?, approved_at = ?, approved_by = ?, rejection_reason = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        spec_status,
                        now if approval_status == APPROVAL_STATUS_APPROVED else None,
                        approver if approval_status == APPROVAL_STATUS_APPROVED else None,
                        comment if approval_status == APPROVAL_STATUS_REJECTED else None,
                        now,
                        spec_freeze_row["id"],
                    ),
                )
            connection.execute(
                """
                UPDATE work_item_plans
                SET raw_plan_json = ?, updated_at = ?
                WHERE id = ? AND work_item_id = ?
                """,
                (_json_dumps_any(raw_plan), now, plan_id, work_item_id),
            )
            updated = connection.execute(
                "SELECT * FROM planning_approval_records WHERE id = ?",
                (row["id"],),
            ).fetchone()
        return _planning_approval_record_from_row(updated)

    def get_work_item_plan_spec_freeze_status(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> str | None:
        detail = self.get_work_item_plan_detail(work_item_id, plan_id)
        if detail is None:
            return None
        spec_freeze = detail.plan.raw_plan.get("specFreeze") if isinstance(detail.plan.raw_plan, dict) else None
        if not isinstance(spec_freeze, dict):
            return None
        return str(spec_freeze.get("status") or "draft")

    def approve_work_item_plan_gate(
        self,
        work_item_id: str,
        plan_id: str,
        gate_stage: str,
        *,
        approver: str | None = None,
        comment: str | None = None,
    ) -> PlanningApprovalRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM planning_approval_records
                WHERE work_item_id = ? AND plan_id = ? AND gate_stage = ?
                ORDER BY
                  CASE WHEN required_reason = ? THEN 1 ELSE 0 END,
                  requested_at ASC,
                  id ASC
                LIMIT 1
                """,
                (work_item_id, plan_id, gate_stage, SPEC_FREEZE_GATE_REASON),
            ).fetchone()
            if row is None:
                raise WorkItemPlanNotFoundError(f"Planning approval gate not found: {gate_stage}")
            connection.execute(
                """
                UPDATE planning_approval_records
                SET approval_status = ?, approver = ?, comment = ?, decided_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (APPROVAL_STATUS_APPROVED, approver, comment, now, now, row["id"]),
            )
            updated = connection.execute(
                "SELECT * FROM planning_approval_records WHERE id = ?",
                (row["id"],),
            ).fetchone()
        return _planning_approval_record_from_row(updated)

    def _insert_planning_agent_run_trace_in_connection(
        self,
        connection: sqlite3.Connection,
        trace: AgentRunTrace,
        *,
        work_item_id: str | None,
        plan_id: str | None,
        now: str,
    ) -> PlanningAgentRunTraceRecord:
        trace_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO planning_agent_run_traces (
              id, work_item_id, plan_id, run_id, agent_provider, agent_role,
              prompt_template_version, input_hash, input_summary, context_hash,
              context_summary, output_hash, output_summary, command, working_directory,
              permission_mode, started_at, finished_at, duration_ms, exit_code,
              parse_status, schema_validation_status, rule_score_json, agent_score_json,
              final_score_json, fallback_used, error_summary, cli_attempt_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trace_id,
                work_item_id,
                plan_id,
                trace.run_id,
                trace.agent_provider,
                trace.agent_role,
                trace.prompt_template_version,
                trace.input_hash,
                trace.input_summary,
                trace.context_hash,
                trace.context_summary,
                trace.output_hash,
                trace.output_summary,
                trace.command,
                trace.working_directory,
                trace.permission_mode,
                trace.started_at,
                trace.finished_at,
                trace.duration_ms,
                trace.exit_code,
                trace.parse_status,
                trace.schema_validation_status,
                _json_dumps_any(to_json_safe(trace.rule_score)) if trace.rule_score is not None else None,
                _json_dumps_any(to_json_safe(trace.agent_score)) if trace.agent_score is not None else None,
                _json_dumps_any(to_json_safe(trace.final_score)) if trace.final_score is not None else None,
                trace.fallback_used,
                trace.error_summary,
                (
                    _json_dumps_any(asdict(trace.attempt_evidence))
                    if trace.attempt_evidence is not None
                    else None
                ),
                now,
            ),
        )
        row = connection.execute(
            "SELECT * FROM planning_agent_run_traces WHERE id = ?",
            (trace_id,),
        ).fetchone()
        return _planning_agent_run_trace_from_row(row)

    def insert_planning_agent_run_trace(
        self,
        trace: AgentRunTrace,
        *,
        work_item_id: str | None = None,
        plan_id: str | None = None,
    ) -> PlanningAgentRunTraceRecord:
        with open_connection(self.sqlite_path) as connection:
            return self._insert_planning_agent_run_trace_in_connection(
                connection,
                trace,
                work_item_id=work_item_id,
                plan_id=plan_id,
                now=current_timestamp(),
            )

    def list_planning_agent_run_traces(
        self,
        *,
        work_item_id: str | None = None,
        plan_id: str | None = None,
    ) -> list[PlanningAgentRunTraceRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if work_item_id is not None:
            clauses.append("work_item_id = ?")
            params.append(work_item_id)
        if plan_id is not None:
            clauses.append("plan_id = ?")
            params.append(plan_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                "SELECT * FROM planning_agent_run_traces" + where + " ORDER BY created_at DESC",
                params,
            ).fetchall()
        return [_planning_agent_run_trace_from_row(row) for row in rows]

    def get_work_item_plan(self, plan_id: str) -> WorkItemPlanRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM work_item_plans WHERE id = ?",
                (plan_id,),
            ).fetchone()
        return _work_item_plan_from_row(row) if row else None

    def list_work_item_plans(self, work_item_id: str) -> list[WorkItemPlanRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_plans
                WHERE work_item_id = ?
                ORDER BY version DESC
                """,
                (work_item_id,),
            ).fetchall()
        return [_work_item_plan_from_row(row) for row in rows]

    def get_work_item_plan_execution_run(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> WorkItemPlanExecutionRunRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                (plan_id, work_item_id),
            ).fetchone()
        if row is None:
            return None
        raw_plan = _decode_json(row["raw_plan_json"]) or {}
        return _work_item_plan_execution_run_from_payload(work_item_id, plan_id, raw_plan.get("executionRun"))

    def get_work_item_plan_execution_run_by_id(self, execution_run_id: str) -> WorkItemPlanExecutionRunRecord | None:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                "SELECT id, work_item_id, raw_plan_json FROM work_item_plans WHERE raw_plan_json IS NOT NULL"
            ).fetchall()
        for row in rows:
            work_item_id = str(row["work_item_id"])
            plan_id = str(row["id"])
            raw_plan = _decode_json(row["raw_plan_json"]) or {}
            execution = _work_item_plan_execution_run_from_payload(work_item_id, plan_id, raw_plan.get("executionRun"))
            if execution is None:
                continue
            synthetic_id = execution.workflow_id or f"{execution.work_item_id}:{execution.plan_id}:attempt-{execution.attempt}"
            if execution_run_id in {synthetic_id, execution.workflow_id}:
                return execution
        return None

    def is_work_item_plan_parent_execution_active(self, work_item_id: str, plan_id: str) -> bool:
        execution = self.get_work_item_plan_execution_run(work_item_id, plan_id)
        return bool(
            execution
            and execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT
            and execution.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES
        )

    def is_work_item_plan_service_scheduler_execution_run_present(self, work_item_id: str, plan_id: str) -> bool:
        execution = self.get_work_item_plan_execution_run(work_item_id, plan_id)
        return bool(
            execution
            and execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER
            and execution.selected_task_ids
        )

    def is_materialized_task_start_allowed_for_service_scheduler(
        self,
        task_id: str,
        *,
        work_item_id: str,
        plan_id: str,
    ) -> bool:
        links = self.list_materialized_task_links_for_task(task_id)
        if not any(link.work_item_id == work_item_id and link.plan_id == plan_id for link in links):
            return False
        execution = self.get_work_item_plan_execution_run(work_item_id, plan_id)
        return bool(
            execution
            and execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER
            and execution.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES
            and task_id in execution.selected_task_ids
        )

    def start_work_item_plan_execution_run(
        self,
        *,
        work_item_id: str,
        plan_id: str,
        mode: str,
        workflow_id: str,
        workflow_run_id: str | None = None,
        failure_policy: str = WORK_ITEM_PLAN_EXECUTION_FAILURE_POLICY_FAIL_FAST,
        max_parallel: int | None = None,
        force_new_attempt: bool = False,
        selected_task_ids: list[str] | None = None,
        start_mode: str | None = None,
    ) -> WorkItemPlanExecutionRunRecord:
        if mode not in {WORK_ITEM_PLAN_EXECUTION_MODE_TEMPORAL_PARENT, WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER}:
            raise WorkItemPlanConflictError(f"Unsupported plan execution mode: {mode}")
        if start_mode is not None and start_mode not in {"direct", "enqueue"}:
            raise WorkItemPlanConflictError(f"Unsupported plan execution start mode: {start_mode}")
        if failure_policy != WORK_ITEM_PLAN_EXECUTION_FAILURE_POLICY_FAIL_FAST:
            raise WorkItemPlanConflictError(f"Unsupported plan execution failure policy: {failure_policy}")
        requested_selected_task_ids = list(dict.fromkeys(_string_list(selected_task_ids)))
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                (plan_id, work_item_id),
            ).fetchone()
            if row is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            if row["status"] != WORK_ITEM_PLAN_STATUS_MATERIALIZED:
                raise WorkItemPlanConflictError("Work item plan is not materialized")
            raw_plan = _decode_json(row["raw_plan_json"]) or {}
            existing = _work_item_plan_execution_run_from_payload(work_item_id, plan_id, raw_plan.get("executionRun"))
            if existing and existing.status in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES:
                if existing.mode == WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER and mode == existing.mode and not force_new_attempt:
                    merged_selected_task_ids = list(
                        dict.fromkeys([*existing.selected_task_ids, *requested_selected_task_ids])
                    )
                    record = replace(
                        existing,
                        max_parallel=_positive_int(max_parallel) or existing.max_parallel,
                        selected_task_ids=merged_selected_task_ids,
                        start_mode=start_mode or existing.start_mode,
                    )
                    raw_plan["executionRun"] = _work_item_plan_execution_run_to_payload(record)
                    connection.execute(
                        "UPDATE work_item_plans SET raw_plan_json = ?, updated_at = ? WHERE id = ? AND work_item_id = ?",
                        (_json_dumps_any(raw_plan), now, plan_id, work_item_id),
                    )
                    return record
                if existing.mode == mode and existing.workflow_id == workflow_id and not force_new_attempt:
                    return existing
                raise WorkItemPlanConflictError("Work item plan execution is already active")
            attempt = (existing.attempt + 1) if existing and force_new_attempt else (existing.attempt if existing else 1)
            record = WorkItemPlanExecutionRunRecord(
                work_item_id=work_item_id,
                plan_id=plan_id,
                schema_version=1,
                mode=mode,
                workflow_id=workflow_id,
                workflow_run_id=workflow_run_id,
                status=WORK_ITEM_PLAN_EXECUTION_STATUS_RUNNING,
                failure_policy=failure_policy,
                max_parallel=_positive_int(max_parallel),
                started_at=now,
                completed_at=None,
                running_task_ids=[],
                succeeded_task_ids=[],
                failed_task_ids=[],
                blocked_task_ids=[],
                blocked_task_details=[],
                skipped_task_ids=[],
                last_batch_task_ids=[],
                selected_task_ids=requested_selected_task_ids,
                start_mode=start_mode,
                last_error=None,
                attempt=attempt,
                counts={},
            )
            raw_plan["executionRun"] = _work_item_plan_execution_run_to_payload(record)
            connection.execute(
                "UPDATE work_item_plans SET raw_plan_json = ?, updated_at = ? WHERE id = ? AND work_item_id = ?",
                (_json_dumps_any(raw_plan), now, plan_id, work_item_id),
            )
        return record

    def mark_work_item_plan_execution_running(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
    ) -> WorkItemPlanExecutionRunRecord | None:
        return self._update_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            status=WORK_ITEM_PLAN_EXECUTION_STATUS_RUNNING,
            workflow_id=workflow_id,
            workflow_run_id=workflow_run_id,
            completed_at=None,
        )

    def update_work_item_plan_execution_snapshot(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        running_task_ids: list[str] | None = None,
        succeeded_task_ids: list[str] | None = None,
        failed_task_ids: list[str] | None = None,
        blocked_task_ids: list[str] | None = None,
        blocked_task_details: list[dict[str, Any]] | None = None,
        skipped_task_ids: list[str] | None = None,
        last_batch_task_ids: list[str] | None = None,
        selected_task_ids: list[str] | None = None,
        start_mode: str | None = None,
        last_error: dict[str, Any] | None = None,
    ) -> WorkItemPlanExecutionRunRecord | None:
        return self._update_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            running_task_ids=running_task_ids,
            succeeded_task_ids=succeeded_task_ids,
            failed_task_ids=failed_task_ids,
            blocked_task_ids=blocked_task_ids,
            blocked_task_details=blocked_task_details,
            skipped_task_ids=skipped_task_ids,
            last_batch_task_ids=last_batch_task_ids,
            selected_task_ids=selected_task_ids,
            start_mode=start_mode,
            last_error=last_error,
            refresh_counts=True,
        )

    def complete_work_item_plan_execution_run(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> WorkItemPlanExecutionRunRecord | None:
        return self._update_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            status=WORK_ITEM_PLAN_EXECUTION_STATUS_COMPLETED,
            completed_at=current_timestamp(),
            refresh_counts=True,
        )

    def fail_work_item_plan_execution_run(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        error: dict[str, Any] | None = None,
    ) -> WorkItemPlanExecutionRunRecord | None:
        return self._update_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            status=WORK_ITEM_PLAN_EXECUTION_STATUS_FAILED,
            completed_at=current_timestamp(),
            last_error=error,
            refresh_counts=True,
        )

    def partial_fail_work_item_plan_execution_run(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        error: dict[str, Any] | None = None,
    ) -> WorkItemPlanExecutionRunRecord | None:
        return self._update_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            status=WORK_ITEM_PLAN_EXECUTION_STATUS_PARTIAL_FAILED,
            completed_at=current_timestamp(),
            last_error=error,
            refresh_counts=True,
        )

    def block_work_item_plan_execution_run(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        error: dict[str, Any] | None = None,
    ) -> WorkItemPlanExecutionRunRecord | None:
        return self._update_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            status=WORK_ITEM_PLAN_EXECUTION_STATUS_BLOCKED,
            completed_at=current_timestamp(),
            last_error=error,
            refresh_counts=True,
        )

    def cancel_work_item_plan_execution_run(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        cancelling: bool = False,
        error: dict[str, Any] | None = None,
    ) -> WorkItemPlanExecutionRunRecord | None:
        return self._update_work_item_plan_execution_run(
            work_item_id,
            plan_id,
            status=WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLING if cancelling else WORK_ITEM_PLAN_EXECUTION_STATUS_CANCELLED,
            completed_at=None if cancelling else current_timestamp(),
            last_error=error,
            refresh_counts=True,
        )

    def _update_work_item_plan_execution_run(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        status: str | None = None,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        completed_at: str | None = None,
        running_task_ids: list[str] | None = None,
        succeeded_task_ids: list[str] | None = None,
        failed_task_ids: list[str] | None = None,
        blocked_task_ids: list[str] | None = None,
        blocked_task_details: list[dict[str, Any]] | None = None,
        skipped_task_ids: list[str] | None = None,
        last_batch_task_ids: list[str] | None = None,
        selected_task_ids: list[str] | None = None,
        start_mode: str | None = None,
        last_error: dict[str, Any] | None = None,
        refresh_counts: bool = False,
    ) -> WorkItemPlanExecutionRunRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                (plan_id, work_item_id),
            ).fetchone()
            if row is None:
                return None
            raw_plan = _decode_json(row["raw_plan_json"]) or {}
            existing = _work_item_plan_execution_run_from_payload(work_item_id, plan_id, raw_plan.get("executionRun"))
            if existing is None:
                return None
            record = replace(
                existing,
                status=status or existing.status,
                workflow_id=workflow_id or existing.workflow_id,
                workflow_run_id=workflow_run_id or existing.workflow_run_id,
                completed_at=completed_at if completed_at is not None else existing.completed_at,
                running_task_ids=_string_list(running_task_ids) if running_task_ids is not None else existing.running_task_ids,
                succeeded_task_ids=_string_list(succeeded_task_ids) if succeeded_task_ids is not None else existing.succeeded_task_ids,
                failed_task_ids=_string_list(failed_task_ids) if failed_task_ids is not None else existing.failed_task_ids,
                blocked_task_ids=_string_list(blocked_task_ids) if blocked_task_ids is not None else existing.blocked_task_ids,
                blocked_task_details=_dict_list(blocked_task_details) if blocked_task_details is not None else existing.blocked_task_details,
                skipped_task_ids=_string_list(skipped_task_ids) if skipped_task_ids is not None else existing.skipped_task_ids,
                last_batch_task_ids=_string_list(last_batch_task_ids) if last_batch_task_ids is not None else existing.last_batch_task_ids,
                selected_task_ids=_string_list(selected_task_ids) if selected_task_ids is not None else existing.selected_task_ids,
                start_mode=start_mode if start_mode is not None else existing.start_mode,
                last_error=last_error if last_error is not None else existing.last_error,
            )
            if refresh_counts:
                counts = (
                    self._work_item_plan_execution_counts_for_task_ids_in_connection(
                        connection,
                        record.selected_task_ids,
                    )
                    if record.selected_task_ids
                    else self._work_item_plan_execution_counts_in_connection(connection, work_item_id, plan_id)
                )
                record = replace(record, counts=counts)
            raw_plan["executionRun"] = _work_item_plan_execution_run_to_payload(record)
            connection.execute(
                "UPDATE work_item_plans SET raw_plan_json = ?, updated_at = ? WHERE id = ? AND work_item_id = ?",
                (_json_dumps_any(raw_plan), now, plan_id, work_item_id),
            )
        return record

    def _empty_work_item_plan_execution_counts(self) -> dict[str, int]:
        return {
            "total": 0,
            "running": 0,
            "succeeded": 0,
            "failed": 0,
            "blocked": 0,
            "pending": 0,
        }

    def _accumulate_work_item_plan_execution_count(self, counts: dict[str, int], status: str) -> None:
        counts["total"] += 1
        if status in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING}:
            counts["running"] += 1
        elif status == TASK_STATUS_SUCCEEDED:
            counts["succeeded"] += 1
        elif status in {TASK_STATUS_FAILED, TASK_STATUS_RETRY_LATER, TASK_STATUS_DEAD_LETTER, TASK_STATUS_CANCELLED}:
            counts["failed"] += 1
        elif status in TASK_BLOCKED_STATUSES:
            counts["blocked"] += 1
        else:
            counts["pending"] += 1

    def _work_item_plan_execution_counts_for_task_ids_in_connection(
        self,
        connection: sqlite3.Connection,
        task_ids: list[str],
    ) -> dict[str, int]:
        counts = self._empty_work_item_plan_execution_counts()
        selected_task_ids = list(dict.fromkeys(_string_list(task_ids)))
        if not selected_task_ids:
            return counts
        placeholders = ", ".join("?" for _ in selected_task_ids)
        rows = connection.execute(
            f"""
            SELECT id, status
            FROM tasks
            WHERE id IN ({placeholders})
            """,
            tuple(selected_task_ids),
        ).fetchall()
        status_by_id = {str(row["id"]): str(row["status"]) for row in rows}
        for task_id in selected_task_ids:
            self._accumulate_work_item_plan_execution_count(
                counts,
                status_by_id.get(task_id, TASK_STATUS_FAILED),
            )
        return counts

    def _work_item_plan_execution_counts_in_connection(
        self,
        connection: sqlite3.Connection,
        work_item_id: str,
        plan_id: str,
    ) -> dict[str, int]:
        rows = connection.execute(
            """
            SELECT tasks.status, COUNT(DISTINCT tasks.id) AS task_count
            FROM work_item_task_links AS link
            JOIN tasks ON tasks.id = link.task_id
            WHERE link.work_item_id = ? AND link.plan_id = ?
            GROUP BY tasks.status
            """,
            (work_item_id, plan_id),
        ).fetchall()
        counts = self._empty_work_item_plan_execution_counts()
        for row in rows:
            count = int(row["task_count"] or 0)
            status = row["status"]
            for _ in range(count):
                self._accumulate_work_item_plan_execution_count(counts, status)
        return counts

    def get_work_item_plan_detail(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> WorkItemPlanDetail | None:
        with open_connection(self.sqlite_path) as connection:
            return self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id)

    def get_work_item_execution_context(
        self,
        work_item_id: str,
        plan_id: str | None = None,
    ) -> WorkItemExecutionContext | None:
        with open_connection(self.sqlite_path) as connection:
            work_item_row = connection.execute(
                "SELECT * FROM work_items WHERE id = ?",
                (work_item_id,),
            ).fetchone()
            if work_item_row is None:
                return None
            work_item = _work_item_from_row(work_item_row)
            selected_plan_id = plan_id or work_item.current_plan_id
            plan: WorkItemPlanRecord | None = None
            steps: list[WorkItemPlanStepRecord] = []
            task_links: list[WorkItemTaskLinkRecord] = []
            task_dependencies: list[TaskDependencyRecord] = []
            planning_approvals: list[PlanningApprovalRecord] = []
            planning_traces: list[PlanningAgentRunTraceRecord] = []
            if selected_plan_id is not None:
                plan_row = connection.execute(
                    "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                    (selected_plan_id, work_item_id),
                ).fetchone()
                if plan_row is None:
                    return None
                plan = _work_item_plan_from_row(plan_row)
                step_rows = connection.execute(
                    """
                    SELECT * FROM work_item_plan_steps
                    WHERE plan_id = ?
                    ORDER BY
                      delivery_phase_order IS NOT NULL,
                      delivery_phase_order,
                      process_phase_order IS NOT NULL,
                      process_phase_order,
                      step_order
                    """,
                    (selected_plan_id,),
                ).fetchall()
                steps = [_work_item_plan_step_from_row(row) for row in step_rows]
                task_links = self._work_item_task_links_for_plan_in_connection(
                    connection,
                    selected_plan_id,
                )
                task_dependencies = self._task_dependencies_for_plan_in_connection(
                    connection,
                    selected_plan_id,
                )
                approval_rows = connection.execute(
                    """
                    SELECT * FROM planning_approval_records
                    WHERE work_item_id = ? AND plan_id = ?
                    ORDER BY requested_at ASC, id ASC
                    """,
                    (work_item_id, selected_plan_id),
                ).fetchall()
                planning_approvals = [_planning_approval_record_from_row(row) for row in approval_rows]
                trace_rows = connection.execute(
                    """
                    SELECT * FROM planning_agent_run_traces
                    WHERE work_item_id = ? OR plan_id = ?
                    ORDER BY created_at DESC
                    """,
                    (work_item_id, selected_plan_id),
                ).fetchall()
                planning_traces = [_planning_agent_run_trace_from_row(row) for row in trace_rows]

            task_ids = list(dict.fromkeys(link.task_id for link in task_links))
            tasks: list[TaskRecord] = []
            pipeline_steps: list[TaskPipelineStepRecord] = []
            workflow_runs: list[WorkflowRunRecord] = []
            workflow_node_runs: list[WorkflowNodeRunRecord] = []
            artifacts: list[ArtifactRecord] = []
            active_resource_locks: list[ResourceLockRecord] = []
            if task_ids:
                placeholders = ", ".join("?" for _ in task_ids)
                task_rows = connection.execute(
                    f"SELECT * FROM tasks WHERE id IN ({placeholders}) ORDER BY created_at ASC, id ASC",
                    tuple(task_ids),
                ).fetchall()
                tasks = [_task_from_row(row) for row in task_rows]
                pipeline_step_rows = connection.execute(
                    f"""
                    SELECT * FROM task_pipeline_steps
                    WHERE task_id IN ({placeholders})
                    ORDER BY task_id ASC, step_order ASC
                    """,
                    tuple(task_ids),
                ).fetchall()
                pipeline_steps = [_task_pipeline_step_from_row(row) for row in pipeline_step_rows]
                workflow_run_rows = connection.execute(
                    f"""
                    SELECT * FROM workflow_runs
                    WHERE task_id IN ({placeholders})
                    ORDER BY
                      task_id ASC,
                      CASE WHEN pipeline_step_order IS NULL THEN 1 ELSE 0 END,
                      pipeline_step_order ASC,
                      created_at ASC
                    """,
                    tuple(task_ids),
                ).fetchall()
                workflow_runs = [_workflow_run_from_row(row) for row in workflow_run_rows]
                workflow_run_ids = [run.id for run in workflow_runs]
                if workflow_run_ids:
                    workflow_placeholders = ", ".join("?" for _ in workflow_run_ids)
                    node_rows = connection.execute(
                        f"""
                        SELECT * FROM workflow_node_runs
                        WHERE workflow_run_id IN ({workflow_placeholders})
                        ORDER BY workflow_run_id ASC, created_at ASC, attempt ASC
                        """,
                        tuple(workflow_run_ids),
                    ).fetchall()
                    workflow_node_runs = [_workflow_node_run_from_row(row) for row in node_rows]
                artifact_rows = connection.execute(
                    f"""
                    SELECT * FROM artifacts
                    WHERE task_id IN ({placeholders})
                    ORDER BY task_id ASC, id ASC
                    """,
                    tuple(task_ids),
                ).fetchall()
                artifacts = [_artifact_from_row(row) for row in artifact_rows]
                lock_rows = connection.execute(
                    f"""
                    SELECT * FROM resource_locks
                    WHERE task_id IN ({placeholders}) AND status = ?
                    ORDER BY acquired_at ASC
                    """,
                    (*task_ids, RESOURCE_LOCK_ACTIVE),
                ).fetchall()
                active_resource_locks = [_resource_lock_from_row(row) for row in lock_rows]

        return WorkItemExecutionContext(
            work_item=work_item,
            current_plan=plan,
            steps=steps,
            task_links=task_links,
            tasks=tasks,
            task_dependencies=task_dependencies,
            pipeline_steps=pipeline_steps,
            workflow_runs=workflow_runs,
            workflow_node_runs=workflow_node_runs,
            artifacts=artifacts,
            planning_approvals=planning_approvals,
            active_resource_locks=active_resource_locks,
            planning_traces=planning_traces,
        )

    def list_materialized_plan_task_readiness(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> list[MaterializedPlanTaskReadinessRecord]:
        context = self.get_work_item_execution_context(work_item_id, plan_id)
        if context is None:
            return []
        tasks_by_id = {task.id: task for task in context.tasks}
        dependencies_by_downstream: dict[str, list[TaskDependencyRecord]] = {}
        unintegrated_by_downstream: dict[str, list[TaskDependencyRecord]] = {}
        upstream_status_by_dependency = {
            dependency.id: tasks_by_id.get(dependency.upstream_task_id).status
            for dependency in context.task_dependencies
            if tasks_by_id.get(dependency.upstream_task_id) is not None
        }
        integrated_by_task: dict[str, bool] = {}
        for dependency in context.task_dependencies:
            if upstream_status_by_dependency.get(dependency.id) != TASK_STATUS_SUCCEEDED:
                dependencies_by_downstream.setdefault(dependency.downstream_task_id, []).append(dependency)
                continue
            if dependency.upstream_task_id not in integrated_by_task:
                integrated_by_task[dependency.upstream_task_id] = self.are_task_patch_sets_integrated(
                    work_item_id,
                    plan_id,
                    [dependency.upstream_task_id],
                )
            if not integrated_by_task[dependency.upstream_task_id]:
                unintegrated_by_downstream.setdefault(dependency.downstream_task_id, []).append(dependency)

        records: list[MaterializedPlanTaskReadinessRecord] = []
        seen_task_ids: set[str] = set()
        for link in context.task_links:
            if link.work_item_id != work_item_id or link.plan_id != plan_id:
                continue
            if link.task_id in seen_task_ids:
                continue
            task = tasks_by_id.get(link.task_id)
            if task is None:
                continue
            seen_task_ids.add(link.task_id)
            records.append(
                MaterializedPlanTaskReadinessRecord(
                    link=link,
                    task=task,
                    unsatisfied_dependencies=dependencies_by_downstream.get(link.task_id, []),
                    unintegrated_dependencies=unintegrated_by_downstream.get(link.task_id, []),
                )
            )
        return records

    def list_materialized_task_links_for_task(self, task_id: str) -> list[WorkItemTaskLinkRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM work_item_task_links
                WHERE task_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (task_id,),
            ).fetchall()
        return [_work_item_task_link_from_row(row) for row in rows]

    def is_materialized_task_blocked_by_spec_freeze(self, task_id: str) -> bool:
        links = self.list_materialized_task_links_for_task(task_id)
        for link in links:
            status = self.get_work_item_plan_spec_freeze_status(link.work_item_id, link.plan_id)
            if status not in {"draft", "rejected"}:
                continue
            metadata = link.metadata or {}
            work_package_metadata = metadata.get("workPackageMetadata") if isinstance(metadata, dict) else None
            if not isinstance(work_package_metadata, dict):
                hints = self.get_materialized_task_execution_hints(task_id) or {}
                execution_plan = hints.get("executionPlan") if isinstance(hints, dict) else None
                work_package_metadata = execution_plan.get("metadata") if isinstance(execution_plan, dict) else None
            if not isinstance(work_package_metadata, dict):
                continue
            artifact = str(work_package_metadata.get("phase06Artifact") or "")
            if artifact in {SPEC_FREEZE_ARTIFACT, ACCEPTANCE_TEST_SKELETON_ARTIFACT}:
                continue
            role = str(metadata.get("workPackageRole") or "").lower()
            if role in {"implementation", "integration", "verification"} or work_package_metadata.get("specFreezeId"):
                return True
        return False

    def get_materialized_task_execution_hints(self, task_id: str) -> dict[str, Any] | None:
        with open_connection(self.sqlite_path) as connection:
            link_rows = connection.execute(
                """
                SELECT * FROM work_item_task_links
                WHERE task_id = ? AND metadata_json IS NOT NULL
                ORDER BY created_at ASC, id ASC
                """,
                (task_id,),
            ).fetchall()
            for row in link_rows:
                metadata = _work_item_task_link_from_row(row).metadata
                if metadata:
                    return metadata
            step_rows = connection.execute(
                """
                SELECT * FROM task_pipeline_steps
                WHERE task_id = ? AND metadata_json IS NOT NULL
                ORDER BY step_order ASC, id ASC
                """,
                (task_id,),
            ).fetchall()
        for row in step_rows:
            metadata = _task_pipeline_step_from_row(row).metadata or {}
            materialized = metadata.get("materializedExecutionHints")
            if isinstance(materialized, dict):
                return materialized
        return None

    def resolve_materialized_plan_max_parallel(
        self,
        work_item_id: str,
        plan_id: str,
        requested_max_parallel: int | None = None,
    ) -> int | None:
        values: list[int] = []
        requested = _positive_int(requested_max_parallel)
        if requested is not None:
            values.append(requested)
        context = self.get_work_item_execution_context(work_item_id, plan_id)
        execution_plan = None
        if context is not None and context.current_plan is not None:
            raw_plan = context.current_plan.raw_plan or {}
            if isinstance(raw_plan.get("executionPlan"), dict):
                execution_plan = raw_plan["executionPlan"]
        if execution_plan is not None:
            plan_max = _positive_int(execution_plan.get("maxParallelism"))
            if plan_max is not None:
                values.append(plan_max)
        return min(values) if values else None

    def count_active_materialized_plan_tasks(self, work_item_id: str, plan_id: str) -> int:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT COUNT(DISTINCT tasks.id) AS active_count
                FROM work_item_task_links AS link
                JOIN tasks ON tasks.id = link.task_id
                LEFT JOIN workflow_start_outbox AS outbox ON outbox.task_id = tasks.id
                WHERE link.work_item_id = ?
                  AND link.plan_id = ?
                  AND (
                    tasks.status IN (?, ?)
                    OR (
                      outbox.status IN (?, ?, ?)
                      AND tasks.status NOT IN (?, ?, ?, ?)
                    )
                  )
                """,
                (
                    work_item_id,
                    plan_id,
                    TASK_STATUS_QUEUED,
                    TASK_STATUS_RUNNING,
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_STARTING,
                    WORKFLOW_START_OUTBOX_ACKED,
                    TASK_STATUS_SUCCEEDED,
                    TASK_STATUS_CANCELLED,
                    TASK_STATUS_DEAD_LETTER,
                    TASK_STATUS_FAILED,
                ),
            ).fetchone()
        return int(row["active_count"] or 0) if row else 0

    def count_active_tasks_for_project(self, project_id: str) -> int:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT COUNT(DISTINCT tasks.id) AS active_count
                FROM tasks
                LEFT JOIN workflow_start_outbox AS outbox ON outbox.task_id = tasks.id
                WHERE tasks.project_id = ?
                  AND (
                    tasks.status IN (?, ?)
                    OR (
                      outbox.status IN (?, ?, ?)
                      AND tasks.status NOT IN (?, ?, ?, ?)
                    )
                  )
                """,
                (
                    project_id,
                    TASK_STATUS_QUEUED,
                    TASK_STATUS_RUNNING,
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_STARTING,
                    WORKFLOW_START_OUTBOX_ACKED,
                    TASK_STATUS_SUCCEEDED,
                    TASK_STATUS_CANCELLED,
                    TASK_STATUS_DEAD_LETTER,
                    TASK_STATUS_FAILED,
                ),
            ).fetchone()
        return int(row["active_count"] or 0) if row else 0

    def count_active_tasks_for_work_item(self, work_item_id: str, plan_id: str | None = None) -> int:
        plan_clause = "AND link.plan_id = ?" if plan_id is not None else ""
        params: list[Any] = [work_item_id]
        if plan_id is not None:
            params.append(plan_id)
        params.extend(
            [
                TASK_STATUS_QUEUED,
                TASK_STATUS_RUNNING,
                WORKFLOW_START_OUTBOX_PENDING,
                WORKFLOW_START_OUTBOX_STARTING,
                WORKFLOW_START_OUTBOX_ACKED,
                TASK_STATUS_SUCCEEDED,
                TASK_STATUS_CANCELLED,
                TASK_STATUS_DEAD_LETTER,
                TASK_STATUS_FAILED,
            ]
        )
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                f"""
                SELECT COUNT(DISTINCT tasks.id) AS active_count
                FROM work_item_task_links AS link
                JOIN tasks ON tasks.id = link.task_id
                LEFT JOIN workflow_start_outbox AS outbox ON outbox.task_id = tasks.id
                WHERE link.work_item_id = ?
                  {plan_clause}
                  AND (
                    tasks.status IN (?, ?)
                    OR (
                      outbox.status IN (?, ?, ?)
                      AND tasks.status NOT IN (?, ?, ?, ?)
                    )
                  )
                """,
                tuple(params),
            ).fetchone()
        return int(row["active_count"] or 0) if row else 0

    def count_active_task_buckets_for_project(self, project_id: str) -> dict[str, int]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT tasks.id
                FROM tasks
                LEFT JOIN workflow_start_outbox AS outbox ON outbox.task_id = tasks.id
                WHERE tasks.project_id = ?
                  AND (
                    tasks.status IN (?, ?)
                    OR (
                      outbox.status IN (?, ?, ?)
                      AND tasks.status NOT IN (?, ?, ?, ?)
                    )
                  )
                ORDER BY tasks.created_at ASC, tasks.id ASC
                """,
                (
                    project_id,
                    TASK_STATUS_QUEUED,
                    TASK_STATUS_RUNNING,
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_STARTING,
                    WORKFLOW_START_OUTBOX_ACKED,
                    TASK_STATUS_SUCCEEDED,
                    TASK_STATUS_CANCELLED,
                    TASK_STATUS_DEAD_LETTER,
                    TASK_STATUS_FAILED,
                ),
            ).fetchall()
        counts = {"code": 0, "docs_tests": 0, "other": 0}
        for row in rows:
            bucket = task_execution_bucket_for_materialized_hints(
                self.get_materialized_task_execution_hints(str(row["id"]))
            )
            counts[bucket if bucket in counts else "other"] += 1
        return counts

    def list_pending_workflow_start_outbox_task_ids_for_plan(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> list[str]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT tasks.id
                FROM work_item_task_links AS link
                JOIN tasks ON tasks.id = link.task_id
                JOIN workflow_start_outbox AS outbox ON outbox.task_id = tasks.id
                WHERE link.work_item_id = ?
                  AND link.plan_id = ?
                  AND outbox.status IN (?, ?)
                ORDER BY tasks.created_at ASC, tasks.id ASC
                """,
                (
                    work_item_id,
                    plan_id,
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_STARTING,
                ),
            ).fetchall()
        return [str(row["id"]) for row in rows]

    def list_active_service_scheduler_execution_runs(
        self,
        *,
        limit: int = 50,
    ) -> list[MaterializedPlanReadyCandidate]:
        limit = max(1, min(int(limit), 200))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT work_items.project_id, plans.work_item_id, plans.id AS plan_id, plans.raw_plan_json
                FROM work_item_plans AS plans
                JOIN work_items ON work_items.id = plans.work_item_id
                WHERE plans.status = ?
                ORDER BY plans.updated_at ASC, plans.id ASC
                """,
                (WORK_ITEM_PLAN_STATUS_MATERIALIZED,),
            ).fetchall()
        candidates: list[MaterializedPlanReadyCandidate] = []
        for row in rows:
            work_item_id = str(row["work_item_id"])
            plan_id = str(row["plan_id"])
            raw_plan = _decode_json(row["raw_plan_json"]) or {}
            execution = _work_item_plan_execution_run_from_payload(work_item_id, plan_id, raw_plan.get("executionRun"))
            if execution is None:
                continue
            if execution.mode != WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER:
                continue
            if execution.status not in WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES:
                continue
            if not execution.selected_task_ids:
                continue
            candidates.append(
                MaterializedPlanReadyCandidate(
                    project_id=str(row["project_id"]),
                    work_item_id=work_item_id,
                    plan_id=plan_id,
                )
            )
            if len(candidates) >= limit:
                break
        return candidates

    def list_materialized_plans_with_ready_continuations(
        self,
        *,
        limit: int = 50,
    ) -> list[MaterializedPlanReadyCandidate]:
        limit = max(1, min(int(limit), 200))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT work_items.project_id, link.work_item_id, link.plan_id
                FROM work_item_task_links AS link
                JOIN work_item_plans AS plans ON plans.id = link.plan_id
                JOIN work_items ON work_items.id = link.work_item_id
                JOIN tasks ON tasks.id = link.task_id
                WHERE plans.status = ?
                  AND tasks.status IN (?, ?, ?)
                ORDER BY plans.updated_at ASC, link.created_at ASC
                LIMIT ?
                """,
                (
                    WORK_ITEM_PLAN_STATUS_MATERIALIZED,
                    TASK_STATUS_CREATED,
                    TASK_STATUS_FAILED,
                    TASK_STATUS_RETRY_LATER,
                    limit,
                ),
            ).fetchall()
        candidates: list[MaterializedPlanReadyCandidate] = []
        for row in rows:
            work_item_id = str(row["work_item_id"])
            plan_id = str(row["plan_id"])
            if self.list_pending_workflow_start_outbox_task_ids_for_plan(work_item_id, plan_id):
                continue
            if self.list_pending_required_work_item_plan_human_gates(work_item_id, plan_id):
                continue
            readiness = self.list_materialized_plan_task_readiness(work_item_id, plan_id)
            if any(
                not record.unsatisfied_dependencies
                and record.task.status in STARTABLE_STATUSES
                and not record.task.workflow_id
                for record in readiness
            ):
                candidates.append(
                    MaterializedPlanReadyCandidate(
                        project_id=str(row["project_id"]),
                        work_item_id=work_item_id,
                        plan_id=plan_id,
                    )
                )
        return candidates

    def list_pending_required_work_item_plan_human_gates(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        stages: set[str] | None = None,
        include_spec_freeze: bool = False,
    ) -> list[str]:
        if self._planning_human_gate_mode() == "always_skip":
            return []
        context = self.get_work_item_execution_context(work_item_id, plan_id)
        if context is None or context.current_plan is None:
            return []
        approved_stages = {
            record.gate_stage
            for record in context.planning_approvals
            if record.approval_status == APPROVAL_STATUS_APPROVED
        }
        pending: list[str] = []
        for gate in context.current_plan.human_gates:
            if not isinstance(gate, dict) or not gate.get("required"):
                continue
            stage = str(gate.get("stage") or "")
            if not stage:
                continue
            if stages is not None and stage not in stages:
                continue
            if stage not in approved_stages:
                pending.append(stage)
        if include_spec_freeze:
            spec_status = self.get_work_item_plan_spec_freeze_status(work_item_id, plan_id)
            if spec_status in {"draft", "rejected"}:
                pending.append(SPEC_FREEZE_GATE_MARKER)
        return pending

    def _get_work_item_plan_detail_in_connection(
        self,
        connection: sqlite3.Connection,
        work_item_id: str,
        plan_id: str,
    ) -> WorkItemPlanDetail | None:
        work_item_row = connection.execute(
            "SELECT * FROM work_items WHERE id = ?",
            (work_item_id,),
        ).fetchone()
        plan_row = connection.execute(
            "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
            (plan_id, work_item_id),
        ).fetchone()
        if work_item_row is None or plan_row is None:
            return None
        step_rows = connection.execute(
            """
            SELECT * FROM work_item_plan_steps
            WHERE plan_id = ?
            ORDER BY
              delivery_phase_order IS NOT NULL,
              delivery_phase_order,
              process_phase_order IS NOT NULL,
              process_phase_order,
              step_order
            """,
            (plan_id,),
        ).fetchall()
        return WorkItemPlanDetail(
            work_item=_work_item_from_row(work_item_row),
            plan=_work_item_plan_from_row(plan_row),
            steps=[_work_item_plan_step_from_row(row) for row in step_rows],
        )

    def approve_work_item_plan(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        approver: str | None = None,
        comment: str | None = None,
    ) -> WorkItemPlanDetail:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            plan_row = connection.execute(
                "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                (plan_id, work_item_id),
            ).fetchone()
            if plan_row is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            plan = _work_item_plan_from_row(plan_row)
            if _work_item_plan_is_degraded(plan):
                raise WorkItemPlanConflictError(
                    "Degraded work item plans must be regenerated before approval"
                )
            if plan.status != WORK_ITEM_PLAN_STATUS_PROPOSED:
                raise WorkItemPlanConflictError("Only proposed work item plans can be approved")
            has_acceptance_gate = any(
                isinstance(gate, dict) and gate.get("required") and gate.get("stage") == "before_plan_acceptance"
                for gate in plan.human_gates
            )
            approval_cursor = connection.execute(
                """
                UPDATE planning_approval_records
                SET approval_status = ?, approver = COALESCE(?, approver), comment = COALESCE(?, comment), decided_at = ?, updated_at = ?
                WHERE work_item_id = ? AND plan_id = ? AND gate_stage = ? AND approval_status = ?
                """,
                (
                    APPROVAL_STATUS_APPROVED,
                    approver,
                    comment,
                    now,
                    now,
                    work_item_id,
                    plan_id,
                    "before_plan_acceptance",
                    APPROVAL_STATUS_PENDING,
                ),
            )
            if approval_cursor.rowcount == 0 and has_acceptance_gate:
                connection.execute(
                    """
                    INSERT INTO planning_approval_records (
                      id, approval_request_id, work_item_id, plan_id, gate_stage,
                      required_reason, related_step_ids_json, approval_status, approver,
                      comment, requested_at, decided_at, created_at, updated_at
                    )
                    VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        work_item_id,
                        plan_id,
                        "before_plan_acceptance",
                        "Plan approval decision.",
                        "[]",
                        APPROVAL_STATUS_APPROVED,
                        approver,
                        comment,
                        now,
                        now,
                        now,
                        now,
                    ),
                )
            connection.execute(
                """
                UPDATE work_item_plans
                SET status = ?, superseded_at = ?, updated_at = ?
                WHERE work_item_id = ? AND id != ? AND status IN (?, ?)
                """,
                (
                    WORK_ITEM_PLAN_STATUS_SUPERSEDED,
                    now,
                    now,
                    work_item_id,
                    plan_id,
                    WORK_ITEM_PLAN_STATUS_PROPOSED,
                    WORK_ITEM_PLAN_STATUS_APPROVED,
                ),
            )
            connection.execute(
                """
                UPDATE work_item_plans
                SET status = ?, approved_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (WORK_ITEM_PLAN_STATUS_APPROVED, now, now, plan_id),
            )
            cursor = connection.execute(
                """
                UPDATE work_items
                SET status = ?, current_plan_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (WORK_ITEM_STATUS_APPROVED, plan_id, now, work_item_id),
            )
            if cursor.rowcount == 0:
                raise WorkItemNotFoundError(f"Work item not found: {work_item_id}")
            detail = self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id)
            if detail is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            return detail

    def reject_work_item_plan(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        reason: str | None = None,
        approver: str | None = None,
    ) -> WorkItemPlanDetail:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            plan_row = connection.execute(
                "SELECT * FROM work_item_plans WHERE id = ? AND work_item_id = ?",
                (plan_id, work_item_id),
            ).fetchone()
            if plan_row is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            plan = _work_item_plan_from_row(plan_row)
            if plan.status != WORK_ITEM_PLAN_STATUS_PROPOSED:
                raise WorkItemPlanConflictError("Only proposed work item plans can be rejected")
            approval_cursor = connection.execute(
                """
                UPDATE planning_approval_records
                SET approval_status = ?, approver = COALESCE(?, approver), comment = COALESCE(?, comment), decided_at = ?, updated_at = ?
                WHERE work_item_id = ? AND plan_id = ? AND gate_stage = ? AND approval_status = ?
                """,
                (
                    APPROVAL_STATUS_REJECTED,
                    approver,
                    reason,
                    now,
                    now,
                    work_item_id,
                    plan_id,
                    "before_plan_acceptance",
                    APPROVAL_STATUS_PENDING,
                ),
            )
            if approval_cursor.rowcount == 0:
                connection.execute(
                    """
                    INSERT INTO planning_approval_records (
                      id, approval_request_id, work_item_id, plan_id, gate_stage,
                      required_reason, related_step_ids_json, approval_status, approver,
                      comment, requested_at, decided_at, created_at, updated_at
                    )
                    VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        work_item_id,
                        plan_id,
                        "before_plan_acceptance",
                        "Plan rejection decision.",
                        "[]",
                        APPROVAL_STATUS_REJECTED,
                        approver,
                        reason,
                        now,
                        now,
                        now,
                        now,
                    ),
                )
            connection.execute(
                """
                UPDATE work_item_plans
                SET status = ?, rejected_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (WORK_ITEM_PLAN_STATUS_REJECTED, now, now, plan_id),
            )
            connection.execute(
                """
                UPDATE work_items
                SET status = ?,
                    current_plan_id = CASE WHEN current_plan_id = ? THEN NULL ELSE current_plan_id END,
                    updated_at = ?
                WHERE id = ?
                """,
                (WORK_ITEM_STATUS_DRAFT, plan_id, now, work_item_id),
            )
            detail = self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id)
            if detail is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            return detail

    def _workflow_id_for_materialized_step(self, step: WorkItemPlanStepRecord) -> str:
        suggested = (step.suggested_task_type or "").strip()
        if suggested and self.get_active_workflow_definition(suggested) is not None:
            return suggested
        phase = f"{step.process_phase_id or ''} {step.process_phase_name or ''}".lower()
        if "verification" in phase or "verify" in phase or "test" in phase:
            return "verification_autofix"
        if "delivery" in phase or "deliver" in phase or "report" in phase:
            return "delivery_report"
        if "planning" in phase or "plan" in phase or "design" in phase:
            return "implementation_planning"
        return "development_implementation"

    def _materialized_step_metadata(
        self,
        detail: WorkItemPlanDetail,
        step: WorkItemPlanStepRecord,
        *,
        node_type: str,
        source: str,
        actor: str | None,
        created_at: str,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "workItemId": detail.work_item.id,
            "planId": detail.plan.id,
            "planVersion": detail.plan.version,
            "planStepId": step.id,
            "planStepKey": step.step_key,
            "acceptanceCriteria": step.acceptance_criteria,
            "dependencies": step.dependencies,
            "suggestedTaskType": step.suggested_task_type,
            "affectedAreas": step.affected_areas,
            "verificationStrategy": step.verification_strategy,
            "riskLevel": step.risk_level,
            "humanGateRequired": step.human_gate_required,
            "deliveryPhase": {
                "id": step.delivery_phase_id,
                "name": step.delivery_phase_name,
                "order": step.delivery_phase_order,
            },
            "processPhase": {
                "id": step.process_phase_id,
                "name": step.process_phase_name,
                "order": step.process_phase_order,
            },
            "nodeType": node_type,
            "materialization": {
                "source": source,
                "actor": actor,
                "createdAt": created_at,
            },
        }
        if step.metadata is not None:
            metadata["planStepMetadata"] = step.metadata
        if extra:
            metadata.update(extra)
        return metadata

    def _build_materialized_pipeline_steps(
        self,
        detail: WorkItemPlanDetail,
        *,
        source: str,
        actor: str | None,
        created_at: str,
    ) -> list[dict[str, Any]]:
        _validate_persisted_work_item_plan_steps(detail.steps)
        normalized_by_key = {
            step.step_key: _normalize_pipeline_step_key(step.step_key) for step in detail.steps
        }
        ordered_steps = _topologically_order_plan_steps(detail.steps)
        pipeline_steps: list[dict[str, Any]] = []
        for step in ordered_steps:
            dependency_needs = [normalized_by_key[dependency] for dependency in step.dependencies]
            workflow_id = self._workflow_id_for_materialized_step(step)
            phase_text = f"{step.process_phase_id or ''} {step.process_phase_name or ''}".lower()
            if "verification" in phase_text or "verify" in phase_text or "test" in phase_text:
                node_type = "verification_step"
            elif "delivery" in phase_text or "deliver" in phase_text or "report" in phase_text:
                node_type = "deliver"
            else:
                node_type = "agent_step"
            step_key = normalized_by_key[step.step_key]
            if step.human_gate_required:
                gate_key = f"gate_before_{step_key}"
                pipeline_steps.append(
                    {
                        "step_key": gate_key,
                        "step_name": f"Human gate: {step.title}",
                        "workflow_id": "diff_review_with_human_gate",
                        "plan_step_id": None,
                        "instructions": f"Review and approve before continuing: {step.title}",
                        "expected_output": "Human approval to continue.",
                        "needs": dependency_needs,
                        "metadata": self._materialized_step_metadata(
                            detail,
                            step,
                            node_type="human_gate",
                            source=source,
                            actor=actor,
                            created_at=created_at,
                            extra={
                                "gatedPlanStepId": step.id,
                                "gatedPlanStepKey": step.step_key,
                            },
                        ),
                    }
                )
                dependency_needs = [gate_key]
            pipeline_steps.append(
                {
                    "step_key": step_key,
                    "step_name": step.title,
                    "workflow_id": workflow_id,
                    "plan_step_id": step.id,
                    "instructions": step.description,
                    "expected_output": step.expected_output,
                    "needs": dependency_needs,
                    "metadata": self._materialized_step_metadata(
                        detail,
                        step,
                        node_type=node_type,
                        source=source,
                        actor=actor,
                        created_at=created_at,
                    ),
                }
            )
        return pipeline_steps

    def _work_item_task_links_for_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        plan_id: str,
    ) -> list[WorkItemTaskLinkRecord]:
        rows = connection.execute(
            """
            SELECT * FROM work_item_task_links
            WHERE plan_id = ?
            ORDER BY created_at ASC, id ASC
            """,
            (plan_id,),
        ).fetchall()
        return [_work_item_task_link_from_row(row) for row in rows]

    def _insert_work_item_task_link_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
        plan_step_id: str | None,
        task_id: str,
        pipeline_step_id: str | None,
        link_type: str,
        now: str,
        source_plan_step_ids: list[str] | None = None,
        materialization_key: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WorkItemTaskLinkRecord:
        link_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO work_item_task_links (
              id,
              work_item_id,
              plan_id,
              plan_step_id,
              task_id,
              pipeline_step_id,
              link_type,
              source_plan_step_ids_json,
              materialization_key,
              metadata_json,
              created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                link_id,
                work_item_id,
                plan_id,
                plan_step_id,
                task_id,
                pipeline_step_id,
                link_type,
                _json_dumps_any(source_plan_step_ids) if source_plan_step_ids is not None else None,
                materialization_key,
                _json_dumps(metadata),
                now,
            ),
        )
        row = connection.execute(
            "SELECT * FROM work_item_task_links WHERE id = ?",
            (link_id,),
        ).fetchone()
        return _work_item_task_link_from_row(row)

    def _update_execution_package_materialized_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        plan_id: str,
        package_id: str,
        task_id: str,
        now: str,
    ) -> None:
        connection.execute(
            """
            UPDATE work_item_execution_packages
            SET status = ?, materialized_task_id = ?, updated_at = ?
            WHERE plan_id = ? AND package_id = ?
            """,
            (EXECUTION_PACKAGE_STATUS_MATERIALIZED, task_id, now, plan_id, package_id),
        )

    def _precheck_work_item_plan_materialization(
        self,
        connection: sqlite3.Connection,
        detail: WorkItemPlanDetail,
    ) -> None:
        if detail.plan.status != WORK_ITEM_PLAN_STATUS_APPROVED:
            raise WorkItemPlanConflictError("Only approved work item plans can be materialized")
        if _work_item_plan_is_degraded(detail.plan):
            raise WorkItemPlanConflictError(
                "Degraded work item plans must be regenerated before materialization"
            )
        if detail.plan.validation_status not in {"ok", "success"}:
            raise WorkItemPlanConflictError("Only valid work item plans can be materialized")
        if detail.plan.validation_errors:
            raise WorkItemPlanConflictError("Work item plan has blocking validation errors")
        if detail.plan.open_questions:
            raise WorkItemPlanConflictError("Work item plan has unresolved open questions")
        _validate_persisted_work_item_plan_steps(detail.steps)
        if self._planning_human_gate_mode() == "always_skip":
            return
        required_gates = [gate for gate in detail.plan.human_gates if isinstance(gate, dict) and gate.get("required")]
        approval_rows = connection.execute(
            """
            SELECT * FROM planning_approval_records
            WHERE work_item_id = ? AND plan_id = ?
            """,
            (detail.work_item.id, detail.plan.id),
        ).fetchall()
        approval_records = [_planning_approval_record_from_row(row) for row in approval_rows]
        for gate in required_gates:
            stage = str(gate.get("stage") or "")
            approved = any(
                record.approval_status == APPROVAL_STATUS_APPROVED
                for record in approval_records
                if record.gate_stage == stage and record.required_reason != SPEC_FREEZE_GATE_REASON
            )
            if not approved:
                raise WorkItemPlanConflictError(f"Required human gate is not approved: {stage}")

    def _materialized_parallelization_mode_in_connection(
        self,
        connection: sqlite3.Connection,
        plan_id: str,
    ) -> str | None:
        rows = connection.execute(
            """
            SELECT metadata_json FROM work_item_task_links
            WHERE plan_id = ? AND metadata_json IS NOT NULL
            ORDER BY created_at ASC, id ASC
            """,
            (plan_id,),
        ).fetchall()
        for row in rows:
            metadata = _decode_json(row["metadata_json"])
            if not isinstance(metadata, dict):
                continue
            mode = metadata.get("parallelizationMode")
            if isinstance(mode, str) and mode:
                return mode
            execution_plan = metadata.get("executionPlan")
            if isinstance(execution_plan, dict):
                plan_mode = execution_plan.get("parallelizationMode")
                if isinstance(plan_mode, str) and plan_mode:
                    return plan_mode
        return None

    def _materialization_result_for_plan(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
        created: bool,
        execution_plan: dict[str, Any] | None = None,
    ) -> MaterializedWorkItemPlanResult:
        links = self._work_item_task_links_for_plan_in_connection(connection, plan_id)
        task_ids = list(dict.fromkeys(link.task_id for link in links))
        pipeline_step_ids: list[str] = []
        if task_ids:
            placeholders = ", ".join("?" for _ in task_ids)
            rows = connection.execute(
                f"""
                SELECT id FROM task_pipeline_steps
                WHERE task_id IN ({placeholders})
                ORDER BY task_id ASC, step_order ASC
                """,
                tuple(task_ids),
            ).fetchall()
            pipeline_step_ids = [row["id"] for row in rows]
        task_dependencies = self._task_dependencies_for_plan_in_connection(connection, plan_id)
        return MaterializedWorkItemPlanResult(
            work_item_id=work_item_id,
            plan_id=plan_id,
            task_id=task_ids[0] if task_ids else "",
            task_ids=task_ids,
            pipeline_step_ids=pipeline_step_ids,
            links=links,
            task_dependencies=task_dependencies,
            created=created,
            parallelization_mode=self._parallelization_mode_from_execution_plan(execution_plan),
            before_optimization=self._execution_plan_artifact_from_plan(execution_plan, "beforeOptimization"),
            after_optimization=self._execution_plan_artifact_from_plan(execution_plan, "afterOptimization"),
            parallelization_diagnostics=self._execution_plan_artifact_from_plan(execution_plan, "parallelizationDiagnostics"),
        )

    def _materialization_result_from_existing_link(
        self,
        connection: sqlite3.Connection,
        link: WorkItemTaskLinkRecord,
        *,
        execution_plan: dict[str, Any] | None = None,
    ) -> MaterializedWorkItemPlanResult:
        return self._materialization_result_for_plan(
            connection,
            work_item_id=link.work_item_id,
            plan_id=link.plan_id,
            created=False,
            execution_plan=execution_plan,
        )

    def _materialized_plan_task_description(self, detail: WorkItemPlanDetail) -> str:
        return "\n\n".join(
            part
            for part in (
                detail.work_item.description,
                f"Approved plan {detail.plan.id} v{detail.plan.version}: {detail.plan.requirement_summary}",
                "\n".join(
                    f"{step.step_order}. {step.title}: {step.description}"
                    for step in detail.steps
                ),
            )
            if part
        )

    def _materialized_step_task_description(
        self,
        detail: WorkItemPlanDetail,
        step: WorkItemPlanStepRecord,
    ) -> str:
        parts = [
            detail.work_item.description,
            f"Approved plan {detail.plan.id} v{detail.plan.version}: {detail.plan.requirement_summary}",
            f"Plan step {step.step_key}: {step.title}",
            step.description,
            f"Expected output: {step.expected_output}" if step.expected_output else None,
        ]
        if step.acceptance_criteria:
            parts.append("Acceptance criteria:\n" + "\n".join(f"- {item}" for item in step.acceptance_criteria))
        if step.affected_areas:
            parts.append("Affected areas: " + ", ".join(str(item) for item in step.affected_areas))
        if step.verification_strategy:
            parts.append("Verification strategy:\n" + "\n".join(f"- {item}" for item in step.verification_strategy))
        if step.dependencies:
            parts.append("Depends on plan steps: " + ", ".join(step.dependencies))
        parts.append(f"Risk level: {step.risk_level}")
        return "\n\n".join(part for part in parts if part)

    def _build_materialized_single_step_pipeline_steps(
        self,
        detail: WorkItemPlanDetail,
        step: WorkItemPlanStepRecord,
        *,
        source: str,
        actor: str | None,
        created_at: str,
    ) -> list[dict[str, Any]]:
        step_key = _normalize_pipeline_step_key(step.step_key)
        workflow_id = self._workflow_id_for_materialized_step(step)
        phase_text = f"{step.process_phase_id or ''} {step.process_phase_name or ''}".lower()
        if "verification" in phase_text or "verify" in phase_text or "test" in phase_text:
            node_type = "verification_step"
        elif "delivery" in phase_text or "deliver" in phase_text or "report" in phase_text:
            node_type = "deliver"
        else:
            node_type = "agent_step"
        pipeline_steps: list[dict[str, Any]] = []
        needs: list[str] = []
        if step.human_gate_required:
            gate_key = f"gate_before_{step_key}"
            pipeline_steps.append(
                {
                    "step_key": gate_key,
                    "step_name": f"Human gate: {step.title}",
                    "workflow_id": "diff_review_with_human_gate",
                    "plan_step_id": None,
                    "instructions": f"Review and approve before continuing: {step.title}",
                    "expected_output": "Human approval to continue.",
                    "needs": [],
                    "metadata": self._materialized_step_metadata(
                        detail,
                        step,
                        node_type="human_gate",
                        source=source,
                        actor=actor,
                        created_at=created_at,
                        extra={"gatedPlanStepId": step.id, "gatedPlanStepKey": step.step_key},
                    ),
                }
            )
            needs = [gate_key]
        pipeline_steps.append(
            {
                "step_key": step_key,
                "step_name": step.title,
                "workflow_id": workflow_id,
                "plan_step_id": step.id,
                "instructions": step.description,
                "expected_output": step.expected_output,
                "needs": needs,
                "metadata": self._materialized_step_metadata(
                    detail,
                    step,
                    node_type=node_type,
                    source=source,
                    actor=actor,
                    created_at=created_at,
                    extra={"multiTaskMaterialization": True},
                ),
            }
        )
        return pipeline_steps

    def _build_parallelization_policy_snapshot(
        self,
        detail: WorkItemPlanDetail,
        *,
        mode: str,
        execution_plan: dict[str, Any] | None = None,
        parallelization_mode: str = "balanced",
    ) -> ParallelizationPolicySnapshot:
        complexity_size = (detail.plan.complexity_size or "").upper()
        impact_hints_by_step = [_automation_impact_hints_from_step(step) for step in detail.steps]
        task_split_hints = [
            hints.get("taskSplit")
            for hints in impact_hints_by_step
            if isinstance(hints.get("taskSplit"), dict)
        ]
        max_parallel_values = [
            int(hint["max_parallel_tasks"])
            for hint in task_split_hints
            if hint.get("max_parallel_tasks") is not None
        ]
        if execution_plan is not None and execution_plan.get("maxParallelism") is not None:
            max_recommended_parallelism = int(execution_plan["maxParallelism"])
        else:
            max_recommended_parallelism = max(max_parallel_values) if max_parallel_values else None
        if max_recommended_parallelism is None:
            if complexity_size == "XL":
                max_recommended_parallelism = 4
            elif complexity_size == "L":
                max_recommended_parallelism = 2
        split_recommended = any(bool(hint.get("recommended")) for hint in task_split_hints)
        required_capabilities: set[str] = set()
        affected_areas: set[str] = set()
        for hints in impact_hints_by_step:
            for capability in hints.get("requiredCapabilities") or []:
                if capability:
                    required_capabilities.add(str(capability))
            for lock_hint in hints.get("resourceLockHints") or []:
                if isinstance(lock_hint, dict):
                    capability = lock_hint.get("capability") or lock_hint.get("name") or lock_hint.get("value")
                    if capability:
                        required_capabilities.add(str(capability))
            for area_hint in hints.get("affectedAreas") or []:
                if isinstance(area_hint, dict):
                    area = area_hint.get("area") or area_hint.get("name") or area_hint.get("value")
                    if area:
                        affected_areas.add(str(area))
        requires_human_gate = any(
            isinstance(gate, dict) and bool(gate.get("required"))
            for gate in detail.plan.human_gates
        ) or any(step.human_gate_required for step in detail.steps)
        requires_execution_plan = complexity_size in {"L", "XL"}
        policy_decision = spec_freeze_policy_for_plan(
            self._final_plan_for_policy_snapshot(detail),
            self._work_packages_for_policy_snapshot(execution_plan),
            max_parallelism=max_recommended_parallelism,
        )
        requires_spec_freeze = policy_decision.requires_spec_freeze
        requires_patch_queue = policy_decision.requires_patch_queue
        eligible = complexity_size in {"M", "L", "XL"} or split_recommended or len(detail.steps) > 1
        downgrade_reasons: list[str] = []
        if requires_execution_plan and execution_plan is None:
            downgrade_reasons.append("execution_plan_missing_legacy_plan")
        if requires_patch_queue:
            downgrade_reasons.append("patch_queue_artifact_mode_phase_07")
        downgrade_reasons.append("materialization_only_phase_00")
        return ParallelizationPolicySnapshot(
            schema_version=1,
            strategy="execution_plan" if execution_plan is not None else mode,
            fallback_strategy="multi_task",
            eligible=eligible,
            downgrade_reasons=downgrade_reasons,
            max_recommended_parallelism=max_recommended_parallelism,
            requires_execution_plan=requires_execution_plan,
            requires_human_gate=requires_human_gate,
            requires_spec_freeze=requires_spec_freeze,
            requires_patch_queue=requires_patch_queue,
            materialization_only=True,
            auto_execution=False,
            parallelization_mode=parallelization_mode,
        )

    def _final_plan_for_policy_snapshot(self, detail: WorkItemPlanDetail) -> FinalPlan:
        steps = [
            PlanStepDraft(
                id=step.step_key,
                title=step.title,
                description=step.description,
                order=step.step_order,
                expected_output=step.expected_output,
                acceptance_criteria=[str(item) for item in step.acceptance_criteria or []],
                dependencies=list(step.dependencies or []),
                delivery_phase_id=step.delivery_phase_id,
                process_phase_id=step.process_phase_id,
                suggested_task_type=step.suggested_task_type,
                affected_areas=[str(item) for item in step.affected_areas or []],
                verification_strategy=[str(item) for item in step.verification_strategy or []],
                risk_level="high" if step.risk_level == "high" else "medium" if step.risk_level == "medium" else "low",
                human_gate_required=step.human_gate_required,
                metadata=dict(step.metadata or {}),
            )
            for step in detail.steps
        ]
        from requirement_planning.core import ComplexityAssessment, PlanDecomposition

        return FinalPlan(
            requirement_summary=detail.plan.requirement_summary,
            complexity=ComplexityAssessment(
                size=detail.plan.complexity_size if detail.plan.complexity_size in {"XS", "S", "M", "L", "XL"} else "M",
                score=detail.plan.complexity_score,
                dimension_scores={},
            ),
            decomposition=PlanDecomposition(strategy="steps_only", steps=steps),
            open_questions=[str(item) for item in detail.plan.open_questions or []],
            risks=[str(item) for item in detail.plan.risks or []],
            human_gates=[],
        )

    def _work_packages_for_policy_snapshot(self, execution_plan: dict[str, Any] | None) -> list[Any]:
        if not execution_plan:
            return []
        packages = []
        from requirement_planning.core import WorkPackageDraft

        for package in execution_plan.get("packages") or []:
            if not isinstance(package, dict):
                continue
            packages.append(
                WorkPackageDraft(
                    id=str(package.get("id") or "package"),
                    title=str(package.get("title") or ""),
                    description=str(package.get("description") or ""),
                    source_step_ids=[str(item) for item in package.get("sourceStepIds") or []],
                    role=str(package.get("role") or "implementation"),
                    task_type=str(package.get("taskType") or "code"),
                    affected_paths=[str(item) for item in package.get("affectedPaths") or []],
                    required_capabilities=[str(item) for item in package.get("requiredCapabilities") or []],
                    human_gate_required=bool(package.get("humanGateRequired")),
                    metadata=dict(package.get("metadata") or {}),
                )
            )
        return packages

    def _spec_freeze_from_raw_plan(self, raw_plan: dict[str, Any]) -> dict[str, Any] | None:
        spec_freeze = raw_plan.get("specFreeze") if isinstance(raw_plan, dict) else None
        return dict(spec_freeze) if isinstance(spec_freeze, dict) else None

    def _acceptance_test_skeleton_from_raw_plan(self, raw_plan: dict[str, Any]) -> dict[str, Any] | None:
        skeleton = raw_plan.get("acceptanceTestSkeleton") if isinstance(raw_plan, dict) else None
        return dict(skeleton) if isinstance(skeleton, dict) else None

    def _execution_plan_from_raw_plan(self, raw_plan: dict[str, Any]) -> dict[str, Any] | None:
        execution_plan = raw_plan.get("executionPlan")
        if execution_plan is None:
            return None
        if not isinstance(execution_plan, dict):
            raise ValueError("Stored executionPlan must be an object")
        validate_execution_plan_wire(execution_plan)
        return execution_plan

    def _parallelization_mode_from_execution_plan(self, execution_plan: dict[str, Any] | None) -> str | None:
        if not isinstance(execution_plan, dict):
            return None
        mode = execution_plan.get("parallelizationMode")
        if isinstance(mode, str) and mode:
            return mode
        metadata = execution_plan.get("metadata")
        if isinstance(metadata, dict):
            metadata_mode = metadata.get("parallelizationMode")
            if isinstance(metadata_mode, str) and metadata_mode:
                return metadata_mode
        return None

    def _execution_plan_artifact_from_plan(self, execution_plan: dict[str, Any] | None, key: str) -> dict[str, Any] | None:
        if not isinstance(execution_plan, dict):
            return None
        value = execution_plan.get(key)
        if isinstance(value, dict):
            return dict(value)
        metadata = execution_plan.get("metadata")
        if isinstance(metadata, dict):
            metadata_value = metadata.get(key)
            if isinstance(metadata_value, dict):
                return dict(metadata_value)
        return None

    def _execution_plan_with_artifacts(self, execution_plan: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
        if execution_plan is None:
            return None, None, None
        spec_freeze = self._execution_plan_artifact_from_plan(execution_plan, "specFreeze")
        acceptance_test_skeleton = self._execution_plan_artifact_from_plan(execution_plan, "acceptanceTestSkeleton")
        return execution_plan, spec_freeze, acceptance_test_skeleton

    def _execution_plan_for_parallelization_mode(
        self,
        detail: WorkItemPlanDetail,
        *,
        materialization_mode: str,
        parallelization_mode: str,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
        if parallelization_mode not in {"conservative", "balanced", "maximize_safe"}:
            raise ValueError(f"Unsupported parallelization mode: {parallelization_mode}")
        try:
            stored = self._execution_plan_from_raw_plan(detail.plan.raw_plan)
        except (ExecutionPlanSchemaError, ValueError) as exc:
            raise WorkItemPlanConflictError(
                f"stored_execution_plan_invalid: {exc}. Regenerate the WorkItem plan before materialization."
            ) from exc
        stored_mode = self._parallelization_mode_from_execution_plan(stored)
        if stored is not None and (stored_mode == parallelization_mode or (stored_mode is None and parallelization_mode == "balanced")):
            return self._execution_plan_with_artifacts(stored)
        if materialization_mode not in {"multi_task", "execution_plan"}:
            return self._execution_plan_with_artifacts(stored)
        if stored is None:
            return None, None, None
        final_plan = self._final_plan_for_policy_snapshot(detail)
        policy = replace(default_planning_policy(), parallelization_mode=parallelization_mode)
        try:
            compiled = compile_execution_plan(final_plan, plan_id=detail.plan.id, policy=policy)
        except ExecutionPlanCompilerError as exc:
            raise WorkItemPlanConflictError(
                f"execution_plan_recompilation_failed: {exc}. "
                "Regenerate the WorkItem plan before materialization."
            ) from exc
        execution_plan = execution_plan_to_wire(compiled)
        stored_spec_freeze = self._spec_freeze_from_raw_plan(detail.plan.raw_plan)
        stored_acceptance_test_skeleton = self._acceptance_test_skeleton_from_raw_plan(detail.plan.raw_plan)
        return (
            execution_plan,
            stored_spec_freeze
            or (spec_freeze_to_wire(compiled.spec_freeze) if compiled.spec_freeze is not None else None),
            stored_acceptance_test_skeleton
            or (
                acceptance_test_skeleton_to_wire(compiled.acceptance_test_skeleton)
                if compiled.acceptance_test_skeleton is not None
                else None
            ),
        )

    def _compile_reparallelized_execution_plan(
        self,
        detail: WorkItemPlanDetail,
        *,
        plan_id: str,
        parallelization_mode: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
        final_plan = self._final_plan_for_policy_snapshot(detail)
        policy = replace(default_planning_policy(), parallelization_mode=parallelization_mode)
        compiled = compile_execution_plan(final_plan, plan_id=plan_id, policy=policy)
        return (
            execution_plan_to_wire(compiled),
            spec_freeze_to_wire(compiled.spec_freeze) if compiled.spec_freeze is not None else None,
            acceptance_test_skeleton_to_wire(compiled.acceptance_test_skeleton)
            if compiled.acceptance_test_skeleton is not None
            else None,
        )

    def _baseline_execution_plan_for_reparallelization(
        self,
        detail: WorkItemPlanDetail,
    ) -> dict[str, Any] | None:
        stored = self._execution_plan_from_raw_plan(detail.plan.raw_plan)
        if stored is not None:
            return stored
        return self._compile_reparallelized_execution_plan(
            detail,
            plan_id=detail.plan.id,
            parallelization_mode="balanced",
        )[0]

    @staticmethod
    def _optimization_snapshot(execution_plan: dict[str, Any], key: str) -> dict[str, Any] | None:
        value = execution_plan.get(key)
        if isinstance(value, dict):
            return value
        metadata = execution_plan.get("metadata") if isinstance(execution_plan.get("metadata"), dict) else {}
        value = metadata.get(key)
        return value if isinstance(value, dict) else None

    @staticmethod
    def _parallelization_diagnostics_from_plan(execution_plan: dict[str, Any]) -> dict[str, Any]:
        value = execution_plan.get("parallelizationDiagnostics")
        if isinstance(value, dict):
            return value
        metadata = execution_plan.get("metadata") if isinstance(execution_plan.get("metadata"), dict) else {}
        value = metadata.get("parallelizationDiagnostics")
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _wave_sizes_from_execution_plan(execution_plan: dict[str, Any] | None) -> list[int]:
        if not isinstance(execution_plan, dict):
            return []
        sizes: list[int] = []
        for wave in execution_plan.get("waves") or []:
            if not isinstance(wave, dict):
                continue
            package_ids = wave.get("packageIds")
            sizes.append(len(package_ids) if isinstance(package_ids, list) else 0)
        return sizes

    @staticmethod
    def _package_map_from_execution_plan(execution_plan: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        if not isinstance(execution_plan, dict):
            return {}
        result: dict[str, dict[str, Any]] = {}
        for package in execution_plan.get("packages") or []:
            if not isinstance(package, dict):
                continue
            package_id = str(package.get("id") or "").strip()
            if package_id:
                result[package_id] = package
        return result

    @staticmethod
    def _edge_map_from_execution_plan(execution_plan: dict[str, Any] | None) -> dict[tuple[str, str], dict[str, Any]]:
        if not isinstance(execution_plan, dict):
            return {}
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for edge in execution_plan.get("dependencyEdges") or []:
            if not isinstance(edge, dict):
                continue
            upstream = str(edge.get("upstreamPackageId") or "").strip()
            downstream = str(edge.get("downstreamPackageId") or "").strip()
            if upstream and downstream:
                result[(upstream, downstream)] = edge
        return result

    @staticmethod
    def _conflict_map_from_execution_plan(execution_plan: dict[str, Any] | None) -> dict[frozenset[str], dict[str, Any]]:
        if not isinstance(execution_plan, dict):
            return {}
        result: dict[frozenset[str], dict[str, Any]] = {}
        for edge in execution_plan.get("conflictEdges") or []:
            if not isinstance(edge, dict):
                continue
            left = str(edge.get("leftPackageId") or "").strip()
            right = str(edge.get("rightPackageId") or "").strip()
            if left and right:
                result[frozenset((left, right))] = edge
        return result

    @staticmethod
    def _metadata_paths(package: dict[str, Any], key: str) -> set[str]:
        metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
        value = metadata.get(key)
        return {str(item) for item in value or [] if str(item).strip()} if isinstance(value, list) else set()

    @staticmethod
    def _is_manifest_like_path(path: str) -> bool:
        normalized = path.replace("\\", "/").lower().rsplit("/", 1)[-1]
        return normalized in {
            "package.json",
            "package-lock.json",
            "pnpm-lock.yaml",
            "yarn.lock",
            "requirements.txt",
            "poetry.lock",
            "pyproject.toml",
            "pipfile.lock",
            "cargo.toml",
            "cargo.lock",
            "go.mod",
            "go.sum",
        }

    def _diff_execution_plans_for_reparallelization(
        self,
        before: dict[str, Any] | None,
        after: dict[str, Any],
    ) -> list[dict[str, Any]]:
        changes: list[dict[str, Any]] = []
        before_wave_sizes = self._wave_sizes_from_execution_plan(before)
        after_wave_sizes = self._wave_sizes_from_execution_plan(after)
        if before_wave_sizes != after_wave_sizes:
            changes.append(
                {
                    "type": "wave_parallelism_changed",
                    "beforeMaxWaveSize": max(before_wave_sizes) if before_wave_sizes else 0,
                    "afterMaxWaveSize": max(after_wave_sizes) if after_wave_sizes else 0,
                    "beforeWaveSizes": before_wave_sizes,
                    "afterWaveSizes": after_wave_sizes,
                }
            )

        before_packages = self._package_map_from_execution_plan(before)
        after_packages = self._package_map_from_execution_plan(after)
        for package_id, package in after_packages.items():
            if package_id not in before_packages:
                changes.append(
                    {
                        "type": "package_added",
                        "packageId": package_id,
                        "role": package.get("role"),
                        "taskType": package.get("taskType"),
                    }
                )
        for package_id, before_package in before_packages.items():
            after_package = after_packages.get(package_id)
            if after_package is None:
                continue
            before_owned = self._metadata_paths(before_package, "ownedPaths")
            after_owned = self._metadata_paths(after_package, "ownedPaths")
            after_read_only = self._metadata_paths(after_package, "readOnlyPaths")
            after_must_not_modify = self._metadata_paths(after_package, "mustNotModify")
            for path in sorted(before_owned - after_owned):
                if not self._is_manifest_like_path(path):
                    continue
                target = "readOnlyPaths" if path in after_read_only else "mustNotModify" if path in after_must_not_modify else "notOwned"
                changes.append(
                    {
                        "type": "manifest_ownership_moved_to_read_only",
                        "path": path,
                        "packageIds": [package_id],
                        "target": target,
                    }
                )

        before_edges = self._edge_map_from_execution_plan(before)
        after_edges = self._edge_map_from_execution_plan(after)
        for pair, before_edge in before_edges.items():
            before_hardness = str(before_edge.get("hardness") or "hard")
            before_type = str(before_edge.get("type") or "finish_to_start")
            if before_hardness != "hard" or before_type == "soft_order":
                continue
            after_edge = after_edges.get(pair)
            if after_edge is None:
                changes.append(
                    {
                        "type": "hard_dependency_removed",
                        "upstreamPackageId": pair[0],
                        "downstreamPackageId": pair[1],
                        "fromType": before_type,
                    }
                )
                continue
            after_hardness = str(after_edge.get("hardness") or "hard")
            after_type = str(after_edge.get("type") or "finish_to_start")
            if after_hardness == "soft" or after_type == "soft_order":
                changes.append(
                    {
                        "type": "dependency_softened",
                        "upstreamPackageId": pair[0],
                        "downstreamPackageId": pair[1],
                        "fromType": before_type,
                        "toType": after_type,
                        "fromHardness": before_hardness,
                        "toHardness": after_hardness,
                    }
                )
        for pair, after_edge in after_edges.items():
            if pair in before_edges:
                continue
            if str(after_edge.get("type") or "") == "contract" and str(after_edge.get("hardness") or "hard") == "hard":
                changes.append(
                    {
                        "type": "contract_dependency_added",
                        "upstreamPackageId": pair[0],
                        "downstreamPackageId": pair[1],
                    }
                )

        before_conflicts = self._conflict_map_from_execution_plan(before)
        after_conflicts = self._conflict_map_from_execution_plan(after)
        for pair, before_conflict in before_conflicts.items():
            if str(before_conflict.get("severity") or "warning") != "blocking":
                continue
            ids = sorted(pair)
            after_conflict = after_conflicts.get(pair)
            if after_conflict is None:
                changes.append(
                    {
                        "type": "blocking_conflict_removed",
                        "leftPackageId": ids[0],
                        "rightPackageId": ids[1],
                        "reason": before_conflict.get("reason"),
                    }
                )
                continue
            if str(after_conflict.get("severity") or "warning") == "warning":
                changes.append(
                    {
                        "type": "blocking_conflict_downgraded",
                        "leftPackageId": ids[0],
                        "rightPackageId": ids[1],
                        "fromSeverity": "blocking",
                        "toSeverity": "warning",
                        "reason": before_conflict.get("reason"),
                    }
                )

        unique: dict[str, dict[str, Any]] = {}
        for change in changes:
            unique[_json_dumps_any(change)] = change
        return sorted(
            unique.values(),
            key=lambda change: (
                str(change.get("type") or ""),
                str(change.get("path") or ""),
                str(change.get("packageId") or ""),
                ",".join(str(item) for item in change.get("packageIds") or []),
                str(change.get("upstreamPackageId") or change.get("leftPackageId") or ""),
                str(change.get("downstreamPackageId") or change.get("rightPackageId") or ""),
            ),
        )

    def _clone_work_item_plan_steps_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        source_steps: list[WorkItemPlanStepRecord],
        plan_id: str,
        now: str,
    ) -> None:
        for step in source_steps:
            connection.execute(
                """
                INSERT INTO work_item_plan_steps (
                  id, plan_id, step_key, title, description, step_order,
                  delivery_phase_id, delivery_phase_name, delivery_phase_order,
                  process_phase_id, process_phase_name, process_phase_order,
                  expected_output, acceptance_criteria_json, dependencies_json,
                  suggested_task_type, affected_areas_json, verification_strategy_json,
                  risk_level, human_gate_required, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    plan_id,
                    step.step_key,
                    step.title,
                    step.description,
                    step.step_order,
                    step.delivery_phase_id,
                    step.delivery_phase_name,
                    step.delivery_phase_order,
                    step.process_phase_id,
                    step.process_phase_name,
                    step.process_phase_order,
                    step.expected_output,
                    _json_dumps_any(step.acceptance_criteria or []),
                    _json_dumps_any(step.dependencies or []),
                    step.suggested_task_type,
                    _json_dumps_any(step.affected_areas or []),
                    _json_dumps_any(step.verification_strategy or []),
                    step.risk_level,
                    1 if step.human_gate_required else 0,
                    _json_dumps(step.metadata) if step.metadata else None,
                    now,
                    now,
                ),
            )

    def _insert_reparallelized_work_item_plan_version_in_connection(
        self,
        connection: sqlite3.Connection,
        detail: WorkItemPlanDetail,
        *,
        plan_id: str,
        raw_plan: dict[str, Any],
        now: str,
        created_by: str | None,
    ) -> WorkItemPlanRecord:
        row = connection.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 AS next_version FROM work_item_plans WHERE work_item_id = ?",
            (detail.work_item.id,),
        ).fetchone()
        version = int(row["next_version"] if row is not None else detail.plan.version + 1)
        connection.execute(
            """
            INSERT INTO work_item_plans (
              id, work_item_id, version, status, requirement_summary, complexity_size,
              complexity_score, complexity_json, decomposition_strategy, open_questions_json,
              risks_json, human_gates_json, raw_plan_json, validation_status,
              validation_errors_json, created_by, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                plan_id,
                detail.work_item.id,
                version,
                WORK_ITEM_PLAN_STATUS_PROPOSED,
                detail.plan.requirement_summary,
                detail.plan.complexity_size,
                detail.plan.complexity_score,
                _json_dumps_any(detail.plan.complexity),
                detail.plan.decomposition_strategy,
                _json_dumps_any(detail.plan.open_questions),
                _json_dumps_any(detail.plan.risks),
                _json_dumps_any(detail.plan.human_gates),
                _json_dumps_any(raw_plan),
                detail.plan.validation_status,
                _json_dumps_any(detail.plan.validation_errors) if detail.plan.validation_errors is not None else None,
                created_by,
                now,
                now,
            ),
        )
        self._clone_work_item_plan_steps_in_connection(
            connection,
            source_steps=detail.steps,
            plan_id=plan_id,
            now=now,
        )
        row = connection.execute("SELECT * FROM work_item_plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
        return _work_item_plan_from_row(row)

    def reparallelize_work_item_plan(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        parallelization_mode: str = "maximize_safe",
        manifest_normalization: bool = True,
        contract_transform: bool = True,
        persist: bool = False,
        source: str = "api",
        actor: str | None = None,
    ) -> ReparallelizeWorkItemPlanResult:
        if parallelization_mode not in {"conservative", "balanced", "maximize_safe"}:
            raise ValueError(f"Unsupported parallelization mode: {parallelization_mode}")
        if not manifest_normalization:
            raise ValueError("manifestNormalization=false is not supported yet")
        if not contract_transform:
            raise ValueError("contractTransform=false is not supported yet")

        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            if persist:
                connection.execute("BEGIN IMMEDIATE")
            detail = self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id)
            if detail is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            _validate_persisted_work_item_plan_steps(detail.steps)
            before = self._baseline_execution_plan_for_reparallelization(detail)
            target_plan_id = str(uuid4()) if persist else detail.plan.id
            execution_plan, spec_freeze, acceptance_test_skeleton = self._compile_reparallelized_execution_plan(
                detail,
                plan_id=target_plan_id,
                parallelization_mode=parallelization_mode,
            )
            changes = self._diff_execution_plans_for_reparallelization(before, execution_plan)
            persisted_plan = detail.plan
            if persist:
                raw_plan = deepcopy(detail.plan.raw_plan)
                raw_plan["executionPlan"] = execution_plan
                if spec_freeze is not None:
                    raw_plan["specFreeze"] = spec_freeze
                if acceptance_test_skeleton is not None:
                    raw_plan["acceptanceTestSkeleton"] = acceptance_test_skeleton
                raw_plan["reparallelizationAudit"] = {
                    "sourcePlanId": detail.plan.id,
                    "sourcePlanVersion": detail.plan.version,
                    "createdAt": now,
                    "createdBy": actor,
                    "source": source,
                    "parallelizationMode": parallelization_mode,
                    "manifestNormalization": manifest_normalization,
                    "contractTransform": contract_transform,
                    "changes": changes,
                }
                persisted_plan = self._insert_reparallelized_work_item_plan_version_in_connection(
                    connection,
                    detail,
                    plan_id=target_plan_id,
                    raw_plan=raw_plan,
                    now=now,
                    created_by=actor,
                )
                self._create_execution_plan_records_in_connection(
                    connection,
                    work_item_id=work_item_id,
                    plan_id=target_plan_id,
                    execution_plan=execution_plan,
                    now=now,
                )
                if spec_freeze is not None:
                    self._upsert_spec_freeze_in_connection(
                        connection,
                        work_item_id=work_item_id,
                        plan_id=target_plan_id,
                        payload=spec_freeze,
                        now=now,
                    )
            return ReparallelizeWorkItemPlanResult(
                work_item_id=work_item_id,
                source_plan=detail.plan,
                plan=persisted_plan,
                execution_plan=execution_plan,
                spec_freeze=spec_freeze,
                acceptance_test_skeleton=acceptance_test_skeleton,
                before_optimization=self._optimization_snapshot(execution_plan, "beforeOptimization"),
                after_optimization=self._optimization_snapshot(execution_plan, "afterOptimization"),
                diagnostics=self._parallelization_diagnostics_from_plan(execution_plan),
                changes=changes,
                persisted=persist,
            )

    def _execution_plan_wave_by_package_id(self, execution_plan: dict[str, Any]) -> dict[str, str]:
        wave_by_package_id: dict[str, str] = {}
        for wave in execution_plan.get("waves") or []:
            if not isinstance(wave, dict):
                continue
            wave_id = str(wave.get("id") or "")
            for package_id in wave.get("packageIds") or []:
                if wave_id:
                    wave_by_package_id[str(package_id)] = wave_id
        return wave_by_package_id

    def _materialized_task_metadata(
        self,
        detail: WorkItemPlanDetail,
        spec: TaskMaterializationSpec,
        *,
        execution_plan: dict[str, Any] | None,
        mode: str,
    ) -> dict[str, Any]:
        execution_hints = dict(spec.isolation_hints or {})
        execution_plan_hints = dict(execution_hints.get("executionPlan") or {})
        if spec.work_package_id and not execution_plan_hints.get("workPackageId"):
            execution_plan_hints["workPackageId"] = spec.work_package_id
        if spec.execution_wave_id and not execution_plan_hints.get("waveId"):
            execution_plan_hints["waveId"] = spec.execution_wave_id
        if spec.parallel_group and not execution_plan_hints.get("parallelGroup"):
            execution_plan_hints["parallelGroup"] = spec.parallel_group
        if spec.work_package_role and not execution_plan_hints.get("role"):
            execution_plan_hints["role"] = spec.work_package_role
        if spec.source_plan_step_ids and not execution_plan_hints.get("sourceStepIds"):
            execution_plan_hints["sourceStepIds"] = list(spec.source_plan_step_ids)
        raw_plan = detail.plan.raw_plan if isinstance(detail.plan.raw_plan, dict) else {}
        spec_freeze = raw_plan.get("specFreeze") if isinstance(raw_plan.get("specFreeze"), dict) else None
        if isinstance(spec_freeze, dict):
            if not execution_plan_hints.get("specFreezeId"):
                execution_plan_hints["specFreezeId"] = spec_freeze.get("id")
            if not execution_plan_hints.get("specVersion"):
                execution_plan_hints["specVersion"] = spec_freeze.get("version")
            execution_hints["specFreezeId"] = spec_freeze.get("id")
            execution_hints["specVersion"] = spec_freeze.get("version")
        policy = self._build_parallelization_policy_snapshot(detail, mode=mode, execution_plan=execution_plan)
        execution_hints["requiresPatchQueue"] = bool(policy.requires_patch_queue)
        parallelization_mode = self._parallelization_mode_from_execution_plan(execution_plan)
        if parallelization_mode:
            execution_hints["parallelizationMode"] = parallelization_mode
            execution_plan_hints["parallelizationMode"] = parallelization_mode
        if execution_plan is not None:
            if not execution_plan_hints.get("schemaVersion"):
                execution_plan_hints["schemaVersion"] = execution_plan.get("schemaVersion")
            if not execution_plan_hints.get("planId"):
                execution_plan_hints["planId"] = execution_plan.get("planId") or detail.plan.id
            max_parallel = _positive_int(execution_plan.get("maxParallelism"))
            if max_parallel is not None and not execution_plan_hints.get("maxParallelism"):
                execution_plan_hints["maxParallelism"] = max_parallel
        elif not execution_plan_hints.get("planId"):
            execution_plan_hints["planId"] = detail.plan.id
        if execution_plan_hints:
            execution_hints["executionPlan"] = execution_plan_hints
        isolation_hints = dict(execution_hints.get("isolationHints") or {})
        if spec.affected_paths is not None:
            isolation_hints["affectedPaths"] = list(spec.affected_paths)
        if spec.required_capabilities is not None:
            isolation_hints["requiredCapabilities"] = list(spec.required_capabilities)
        if spec.resource_lock_hints is not None:
            isolation_hints["resourceLockHints"] = list(spec.resource_lock_hints)
        if spec.owned_paths is not None:
            isolation_hints["ownedPaths"] = list(spec.owned_paths)
        if spec.read_only_paths is not None:
            isolation_hints["readOnlyPaths"] = list(spec.read_only_paths)
        if spec.integration_only_paths is not None:
            isolation_hints["integrationOnlyPaths"] = list(spec.integration_only_paths)
        if spec.must_not_modify is not None:
            isolation_hints["mustNotModify"] = list(spec.must_not_modify)
        execution_hints["isolationHints"] = isolation_hints
        execution_hints["humanGateRequired"] = bool(spec.human_gate_required)
        execution_hints["workPackageId"] = spec.work_package_id
        execution_hints["executionWaveId"] = spec.execution_wave_id
        execution_hints["workPackageRole"] = spec.work_package_role
        execution_hints["parallelGroup"] = spec.parallel_group
        execution_hints["integrationRequired"] = bool(spec.integration_required)
        execution_hints["verificationStrategy"] = spec.verification_strategy or []
        execution_hints["materialization"] = {"mode": mode, "source": "work_item_plan"}
        return execution_hints

    def _execution_plan_package_hint_payload(
        self,
        detail: WorkItemPlanDetail,
        package: dict[str, Any],
    ) -> dict[str, Any]:
        package_id = str(package.get("id") or "").strip() or None
        execution_plan = self._execution_plan_from_raw_plan(detail.plan.raw_plan) or {}
        wave_by_package_id = self._execution_plan_wave_by_package_id(execution_plan)
        metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
        raw_plan = detail.plan.raw_plan if isinstance(detail.plan.raw_plan, dict) else {}
        spec_freeze = raw_plan.get("specFreeze") if isinstance(raw_plan.get("specFreeze"), dict) else None
        policy = self._build_parallelization_policy_snapshot(detail, mode="execution_plan", execution_plan=execution_plan)
        max_parallel = _positive_int(execution_plan.get("maxParallelism"))
        execution_plan_payload = {
            "schemaVersion": execution_plan.get("schemaVersion"),
            "planId": execution_plan.get("planId") or detail.plan.id,
            "workPackageId": package_id,
            "waveId": wave_by_package_id.get(package_id or ""),
            "role": package.get("role"),
            "sourceStepIds": list(package.get("sourceStepIds") or []),
            "parallelGroup": package.get("parallelGroup"),
            "isolationMode": package.get("isolationMode"),
        }
        if max_parallel is not None:
            execution_plan_payload["maxParallelism"] = max_parallel
        if isinstance(spec_freeze, dict):
            execution_plan_payload["specFreezeId"] = spec_freeze.get("id")
            execution_plan_payload["specVersion"] = spec_freeze.get("version")
        if metadata:
            execution_plan_payload["metadata"] = metadata
        isolation_hints = {
            "affectedPaths": list(package.get("affectedPaths") or []),
            "requiredCapabilities": [str(item) for item in package.get("requiredCapabilities") or []],
            "resourceLockHints": list(package.get("resourceLockHints") or []),
            "worktreeRequired": bool(package.get("worktreeRequired", False)),
            "branchRecommended": bool(package.get("branchRecommended", False)),
        }
        _copy_package_ownership_metadata(metadata, isolation_hints)
        return {
            "executionPlan": execution_plan_payload,
            "isolationHints": isolation_hints,
            "humanGateRequired": bool(package.get("humanGateRequired", False)),
            "workPackageId": package_id,
            "workPackageRole": package.get("role"),
            "parallelGroup": package.get("parallelGroup"),
            "requiresPatchQueue": bool(policy.requires_patch_queue),
            "specFreezeId": spec_freeze.get("id") if isinstance(spec_freeze, dict) else None,
            "specVersion": spec_freeze.get("version") if isinstance(spec_freeze, dict) else None,
        }

    def _execution_plan_package_link_type(self, package: dict[str, Any]) -> str:
        metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
        artifact = str(metadata.get("phase06Artifact") or "")
        if artifact == SPEC_FREEZE_ARTIFACT:
            return "spec_freeze_task"
        if artifact == ACCEPTANCE_TEST_SKELETON_ARTIFACT:
            return "acceptance_test_skeleton_task"
        role = str(package.get("role") or "").strip().lower()
        if role == "integration":
            return "integration_task"
        if role == "verification":
            return "verification_task"
        if role == "repair":
            return "repair_task"
        return "work_package_task"

    def _execution_plan_package_workflow_id(self, package: dict[str, Any]) -> str:
        workflow_id = str(package.get("workflowId") or "").strip()
        if workflow_id and self.get_active_workflow_definition(workflow_id) is not None:
            return workflow_id
        role = str(package.get("role") or "").strip().lower()
        task_type = str(package.get("taskType") or "").strip()
        if task_type and self.get_active_workflow_definition(task_type) is not None:
            return task_type
        if role == "verification":
            return "verification_autofix"
        if role == "integration":
            return "integration_merge"
        if role in {"spec", "planning"}:
            return "implementation_planning"
        return "development_implementation"

    def _execution_plan_package_description(
        self,
        detail: WorkItemPlanDetail,
        package: dict[str, Any],
        source_steps: list[WorkItemPlanStepRecord],
    ) -> str:
        parts = [
            detail.work_item.description,
            f"Approved plan {detail.plan.id} v{detail.plan.version}: {detail.plan.requirement_summary}",
            f"Work package {package.get('id')}: {package.get('title') or 'Untitled package'}",
            str(package.get("description") or "").strip() or None,
        ]
        if source_steps:
            parts.append(
                "Source plan steps:\n"
                + "\n".join(f"- {step.step_key}: {step.title}" for step in source_steps)
            )
        if package.get("affectedPaths"):
            parts.append("Affected paths: " + ", ".join(str(path) for path in package.get("affectedPaths") or []))
        metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
        if metadata.get("ownedPaths"):
            parts.append("Owned paths: " + ", ".join(str(path) for path in metadata.get("ownedPaths") or []))
        if package.get("requiredCapabilities"):
            parts.append(
                "Required capabilities: "
                + ", ".join(str(capability) for capability in package.get("requiredCapabilities") or [])
            )
        return "\n\n".join(part for part in parts if part)

    def _execution_plan_package_metadata(
        self,
        detail: WorkItemPlanDetail,
        package: dict[str, Any],
        *,
        node_type: str,
        source: str,
        actor: str | None,
        created_at: str,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "workItemId": detail.work_item.id,
            "planId": detail.plan.id,
            "planVersion": detail.plan.version,
            "workPackageId": package.get("id"),
            "workPackageRole": package.get("role"),
            "sourceStepIds": list(package.get("sourceStepIds") or []),
            "parallelGroup": package.get("parallelGroup"),
            "isolationMode": package.get("isolationMode"),
            "nodeType": node_type,
            "materialization": {
                "source": source,
                "actor": actor,
                "createdAt": created_at,
                "mode": "execution_plan",
            },
            "materializedExecutionHints": self._execution_plan_package_hint_payload(detail, package),
        }
        package_metadata = package.get("metadata")
        if isinstance(package_metadata, dict):
            metadata["workPackageMetadata"] = package_metadata
        if extra:
            metadata.update(extra)
        return metadata

    def _build_execution_plan_package_pipeline_steps(
        self,
        detail: WorkItemPlanDetail,
        package: dict[str, Any],
        source_steps: list[WorkItemPlanStepRecord],
        *,
        source: str,
        actor: str | None,
        created_at: str,
    ) -> list[dict[str, Any]]:
        package_id = str(package.get("id") or "package")
        package_step_key = _normalize_pipeline_step_key(package_id)
        if not source_steps:
            role = str(package.get("role") or "").strip().lower()
            node_type = "verification_step" if role == "verification" else "agent_step"
            return [
                {
                    "step_key": package_step_key,
                    "step_name": str(package.get("title") or package_id),
                    "workflow_id": self._execution_plan_package_workflow_id(package),
                    "plan_step_id": None,
                    "instructions": str(package.get("description") or package.get("title") or package_id),
                    "expected_output": "Complete the work package.",
                    "needs": [],
                    "metadata": self._execution_plan_package_metadata(
                        detail,
                        package,
                        node_type=node_type,
                        source=source,
                        actor=actor,
                        created_at=created_at,
                    ),
                }
            ]
        source_step_keys = {step.step_key for step in source_steps}
        normalized_by_key = {
            step.step_key: _normalize_pipeline_step_key(f"{package_id}_{step.step_key}")
            for step in source_steps
        }
        pipeline_steps: list[dict[str, Any]] = []
        package_role = str(package.get("role") or "").strip().lower()
        package_workflow_id = self._execution_plan_package_workflow_id(package)
        for step in sorted(source_steps, key=lambda item: item.step_order):
            dependency_needs = [
                normalized_by_key[dependency]
                for dependency in step.dependencies
                if dependency in source_step_keys
            ]
            workflow_id = (
                self._workflow_id_for_materialized_step(step)
                if package_role == "implementation"
                else package_workflow_id
            )
            phase_text = f"{step.process_phase_id or ''} {step.process_phase_name or ''}".lower()
            if "verification" in phase_text or "verify" in phase_text or "test" in phase_text:
                node_type = "verification_step"
            elif "delivery" in phase_text or "deliver" in phase_text or "report" in phase_text:
                node_type = "deliver"
            else:
                node_type = "agent_step"
            step_key = normalized_by_key[step.step_key]
            package_extra = {
                "workPackageId": package.get("id"),
                "workPackageRole": package.get("role"),
                "parallelGroup": package.get("parallelGroup"),
                "executionPlanMaterialization": True,
            }
            if step.human_gate_required:
                gate_key = f"gate_before_{step_key}"
                pipeline_steps.append(
                    {
                        "step_key": gate_key,
                        "step_name": f"Human gate: {step.title}",
                        "workflow_id": "diff_review_with_human_gate",
                        "plan_step_id": None,
                        "instructions": f"Review and approve before continuing: {step.title}",
                        "expected_output": "Human approval to continue.",
                        "needs": dependency_needs,
                        "metadata": self._materialized_step_metadata(
                            detail,
                            step,
                            node_type="human_gate",
                            source=source,
                            actor=actor,
                            created_at=created_at,
                            extra={
                                **package_extra,
                                "gatedPlanStepId": step.id,
                                "gatedPlanStepKey": step.step_key,
                            },
                        ),
                    }
                )
                dependency_needs = [gate_key]
            pipeline_steps.append(
                {
                    "step_key": step_key,
                    "step_name": step.title,
                    "workflow_id": workflow_id,
                    "plan_step_id": step.id,
                    "instructions": step.description,
                    "expected_output": step.expected_output,
                    "needs": dependency_needs,
                    "metadata": self._materialized_step_metadata(
                        detail,
                        step,
                        node_type=node_type,
                        source=source,
                        actor=actor,
                        created_at=created_at,
                        extra=package_extra,
                    ),
                }
            )
        return pipeline_steps

    def _build_legacy_task_materialization_plan(
        self,
        detail: WorkItemPlanDetail,
        *,
        mode: str,
        execution_plan: dict[str, Any] | None,
        source: str,
        actor: str | None,
        created_at: str,
    ) -> TaskMaterializationPlan:
        ordered_steps = _topologically_order_plan_steps(detail.steps)
        task_specs: list[TaskMaterializationSpec] = []
        for step in ordered_steps:
            impact_hints = _automation_impact_hints_from_step(step)
            task_specs.append(
                TaskMaterializationSpec(
                    materialization_key=f"{detail.plan.id}:step:{step.step_key}:v1",
                    source_plan_step_ids=[step.id],
                    title=f"{detail.work_item.title}: {step.title}",
                    description=self._materialized_step_task_description(detail, step),
                    pipeline_steps=self._build_materialized_single_step_pipeline_steps(
                        detail,
                        step,
                        source=source,
                        actor=actor,
                        created_at=created_at,
                    ),
                    plan_step_id=step.id,
                    link_type="step_task",
                    affected_paths=impact_hints.get("affectedPaths"),
                    required_capabilities=impact_hints.get("requiredCapabilities"),
                    resource_lock_hints=impact_hints.get("resourceLockHints"),
                    isolation_hints=impact_hints.get("isolationHints"),
                    human_gate_required=step.human_gate_required,
                    verification_strategy=step.verification_strategy,
                )
            )
        step_by_key = {step.step_key: step for step in detail.steps}
        task_dependencies: list[TaskDependencySpec] = []
        for step in ordered_steps:
            for dependency in step.dependencies:
                upstream = step_by_key[dependency]
                task_dependencies.append(
                    TaskDependencySpec(
                        upstream_task_key=f"{detail.plan.id}:step:{upstream.step_key}:v1",
                        downstream_task_key=f"{detail.plan.id}:step:{step.step_key}:v1",
                        dependency_type="finish_to_start",
                        source_upstream_plan_step_id=upstream.id,
                        source_downstream_plan_step_id=step.id,
                        source_plan_step_dependency=dependency,
                    )
                )
        return TaskMaterializationPlan(
            work_item_id=detail.work_item.id,
            plan_id=detail.plan.id,
            task_specs=task_specs,
            task_dependencies=task_dependencies,
            warnings=[],
            parallelization_policy=self._build_parallelization_policy_snapshot(
                detail,
                mode=mode,
                execution_plan=execution_plan,
                parallelization_mode=self._parallelization_mode_from_execution_plan(execution_plan) or "balanced",
            ),
            execution_plan=execution_plan,
            spec_freeze=self._spec_freeze_from_raw_plan(detail.plan.raw_plan),
            acceptance_test_skeleton=self._acceptance_test_skeleton_from_raw_plan(detail.plan.raw_plan),
        )

    def _build_execution_plan_task_materialization_plan(
        self,
        detail: WorkItemPlanDetail,
        *,
        mode: str,
        execution_plan: dict[str, Any],
        spec_freeze: dict[str, Any] | None = None,
        acceptance_test_skeleton: dict[str, Any] | None = None,
        source: str,
        actor: str | None,
        created_at: str,
    ) -> TaskMaterializationPlan:
        packages = [package for package in execution_plan.get("packages") or [] if isinstance(package, dict)]
        if not packages:
            raise WorkItemPlanConflictError("executionPlan must define at least one work package")
        step_by_key = {step.step_key: step for step in detail.steps}
        wave_by_package_id = self._execution_plan_wave_by_package_id(execution_plan)
        integration = execution_plan.get("integration") if isinstance(execution_plan.get("integration"), dict) else {}
        integration_package_id = integration.get("integrationPackageId")
        verification_package_id = integration.get("verificationPackageId")
        package_specs_by_id: dict[str, TaskMaterializationSpec] = {}
        for package in packages:
            package_id = str(package.get("id") or "").strip()
            if not package_id:
                continue
            source_step_keys = [str(step_key) for step_key in package.get("sourceStepIds") or []]
            source_steps = [step_by_key[step_key] for step_key in source_step_keys if step_key in step_by_key]
            source_plan_step_ids = [step.id for step in source_steps]
            role = str(package.get("role") or "").strip() or None
            package_metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
            try:
                owned_paths = normalize_declared_paths(package_metadata.get("ownedPaths") or [])
            except ValueError as exc:
                raise WorkItemPlanConflictError(
                    "stored_execution_plan_invalid: "
                    f"work package {package_id} metadata.ownedPaths: {exc}. "
                    "Regenerate the WorkItem plan before materialization."
                ) from exc
            if role == "implementation" and not owned_paths:
                raise WorkItemPlanConflictError(
                    "implementation_owned_paths_empty: "
                    f"work package {package_id} must declare metadata.ownedPaths"
                )
            isolation_hints = {
                "executionPlan": {
                    "schemaVersion": execution_plan.get("schemaVersion"),
                    "planId": execution_plan.get("planId"),
                    "workPackageId": package_id,
                    "waveId": wave_by_package_id.get(package_id),
                    "role": role,
                    "sourceStepIds": source_step_keys,
                    "parallelGroup": package.get("parallelGroup"),
                    "isolationMode": package.get("isolationMode"),
                }
            }
            if package_metadata:
                isolation_hints["executionPlan"]["metadata"] = package_metadata
            verification_strategy = package_metadata.get("verificationStrategy")
            if not isinstance(verification_strategy, list):
                verification_strategy = [
                    item
                    for step in source_steps
                    for item in (step.verification_strategy or [])
                ]
            spec = TaskMaterializationSpec(
                materialization_key=f"{detail.plan.id}:package:{package_id}:v1",
                source_plan_step_ids=source_plan_step_ids,
                title=f"{detail.work_item.title}: {package.get('title') or package_id}",
                description=self._execution_plan_package_description(detail, package, source_steps),
                pipeline_steps=self._build_execution_plan_package_pipeline_steps(
                    detail,
                    package,
                    source_steps,
                    source=source,
                    actor=actor,
                    created_at=created_at,
                ),
                plan_step_id=source_steps[0].id if len(source_steps) == 1 else None,
                link_type=self._execution_plan_package_link_type(package),
                affected_paths=list(package.get("affectedPaths") or []),
                required_capabilities=[str(item) for item in package.get("requiredCapabilities") or []],
                resource_lock_hints=list(package.get("resourceLockHints") or []),
                owned_paths=owned_paths,
                read_only_paths=list(package_metadata.get("readOnlyPaths") or []),
                integration_only_paths=list(package_metadata.get("integrationOnlyPaths") or []),
                must_not_modify=list(package_metadata.get("mustNotModify") or []),
                isolation_hints=isolation_hints,
                human_gate_required=bool(package.get("humanGateRequired", False)),
                verification_strategy=verification_strategy,
                work_package_id=package_id,
                execution_wave_id=wave_by_package_id.get(package_id),
                work_package_role=role,
                parallel_group=package.get("parallelGroup"),
                integration_required=package_id in {integration_package_id, verification_package_id},
            )
            package_specs_by_id[package_id] = spec
        wave_conflict_dependencies, wave_conflict_warnings = self._same_wave_resource_conflict_dependencies(
            detail,
            list(package_specs_by_id.values()),
        )
        task_dependencies: list[TaskDependencySpec] = []
        for edge in execution_plan.get("dependencyEdges") or []:
            if not isinstance(edge, dict) or not _execution_plan_edge_materializes_as_task_dependency(edge):
                continue
            upstream_package_id = str(edge.get("upstreamPackageId") or "")
            downstream_package_id = str(edge.get("downstreamPackageId") or "")
            upstream_spec = package_specs_by_id.get(upstream_package_id)
            downstream_spec = package_specs_by_id.get(downstream_package_id)
            if upstream_spec is None or downstream_spec is None:
                continue
            source_dependency = edge.get("sourceStepDependency")
            source_dependency_key = str(source_dependency) if source_dependency is not None else None
            upstream_source_step_id = None
            downstream_source_step_id = None
            if source_dependency_key and source_dependency_key in step_by_key:
                upstream_source_step_id = step_by_key[source_dependency_key].id
            if downstream_spec.source_plan_step_ids:
                downstream_source_step_id = downstream_spec.source_plan_step_ids[0]
            edge_metadata = edge.get("metadata") if isinstance(edge.get("metadata"), dict) else {}
            task_dependencies.append(
                TaskDependencySpec(
                    upstream_task_key=upstream_spec.materialization_key,
                    downstream_task_key=downstream_spec.materialization_key,
                    dependency_type=str(edge.get("type") or "finish_to_start"),
                    source_upstream_plan_step_id=upstream_source_step_id,
                    source_downstream_plan_step_id=downstream_source_step_id,
                    source_plan_step_dependency=source_dependency_key,
                    metadata={
                        **edge_metadata,
                        "materializationMode": "execution_plan",
                        "upstreamPackageId": upstream_package_id,
                        "downstreamPackageId": downstream_package_id,
                        "reason": edge.get("reason"),
                        "sourceStepDependency": source_dependency_key,
                        "hardness": edge.get("hardness") or "hard",
                    },
                )
            )
        task_dependencies = [*task_dependencies, *wave_conflict_dependencies]
        return TaskMaterializationPlan(
            work_item_id=detail.work_item.id,
            plan_id=detail.plan.id,
            task_specs=list(package_specs_by_id.values()),
            task_dependencies=task_dependencies,
            warnings=wave_conflict_warnings,
            parallelization_policy=self._build_parallelization_policy_snapshot(
                detail,
                mode=mode,
                execution_plan=execution_plan,
                parallelization_mode=self._parallelization_mode_from_execution_plan(execution_plan) or "balanced",
            ),
            execution_plan=execution_plan,
            spec_freeze=spec_freeze if spec_freeze is not None else self._spec_freeze_from_raw_plan(detail.plan.raw_plan),
            acceptance_test_skeleton=(
                acceptance_test_skeleton
                if acceptance_test_skeleton is not None
                else self._acceptance_test_skeleton_from_raw_plan(detail.plan.raw_plan)
            ),
        )

    def _preflight_task_materialization_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        plan: TaskMaterializationPlan,
    ) -> None:
        lock_config = getattr(resolve_runtime_limits(self.settings).code_task_isolation, "locks", None)
        case_sensitive = bool(getattr(lock_config, "path_case_sensitive", False))
        for spec in plan.task_specs:
            if spec.work_package_id is None:
                continue
            hints = normalize_materialized_execution_hints(
                {
                    "executionPlan": {
                        "planId": plan.plan_id,
                        "workPackageId": spec.work_package_id,
                        "waveId": spec.execution_wave_id,
                        "role": spec.work_package_role,
                        "parallelGroup": spec.parallel_group,
                    },
                    "isolationHints": {
                        "affectedPaths": list(spec.affected_paths or []),
                        "requiredCapabilities": list(spec.required_capabilities or []),
                        "resourceLockHints": list(spec.resource_lock_hints or []),
                        "ownedPaths": list(spec.owned_paths or []),
                        "readOnlyPaths": list(spec.read_only_paths or []),
                        "integrationOnlyPaths": list(spec.integration_only_paths or []),
                        "mustNotModify": list(spec.must_not_modify or []),
                    },
                    "humanGateRequired": bool(spec.human_gate_required),
                    "workPackageId": spec.work_package_id,
                    "workPackageRole": spec.work_package_role,
                    "parallelGroup": spec.parallel_group,
                }
            )
            isolation = materialized_hints_to_isolation_plan(hints, fallback={})
            for step in spec.pipeline_steps:
                workflow_id = str(step.get("workflow_id") or "").strip()
                definition = step.get("workflow_definition")
                if definition is None:
                    definition = self._resolve_workflow_definition_in_connection(
                        connection,
                        workflow_id,
                        step.get("workflow_version"),
                    )
                    step["workflow_definition"] = definition
                workflow = load_workflow_yaml_text(definition.yaml_text)
                try:
                    build_workflow_materialized_execution_scope(
                        workflow,
                        isolation,
                        materialized=True,
                        case_sensitive=case_sensitive,
                    )
                except ExecutionScopeError as exc:
                    package_id = spec.work_package_id or spec.materialization_key
                    raise WorkItemPlanConflictError(
                        f"materialized_execution_scope_invalid: work package {package_id}: {exc}"
                    ) from exc

    def _same_wave_resource_conflict_dependencies(
        self,
        detail: WorkItemPlanDetail,
        specs: list[TaskMaterializationSpec],
    ) -> tuple[list[TaskDependencySpec], list[str]]:
        lock_config = getattr(resolve_runtime_limits(self.settings).code_task_isolation, "locks", None)
        case_sensitive = bool(getattr(lock_config, "path_case_sensitive", False))
        grouped: dict[str, list[TaskMaterializationSpec]] = {}
        for spec in specs:
            wave_id = spec.execution_wave_id or spec.parallel_group
            if not wave_id:
                continue
            grouped.setdefault(wave_id, []).append(spec)
        dependencies: list[TaskDependencySpec] = []
        warnings: list[str] = []
        existing_pairs: set[tuple[str, str]] = set()
        for wave_id, wave_specs in grouped.items():
            if len(wave_specs) < 2:
                continue
            lock_sets = [
                (
                    spec,
                    self._predicted_locks_for_materialization_spec(
                        detail,
                        spec,
                        lock_config=lock_config,
                    ),
                )
                for spec in sorted(wave_specs, key=_task_materialization_spec_order)
            ]
            for index, (left_spec, left_locks) in enumerate(lock_sets):
                for right_spec, right_locks in lock_sets[index + 1 :]:
                    conflict = _first_resource_lock_conflict(left_locks, right_locks, case_sensitive=case_sensitive)
                    if conflict is None:
                        continue
                    resource_key, conflict_reason = conflict
                    pair = (left_spec.materialization_key, right_spec.materialization_key)
                    if pair in existing_pairs:
                        continue
                    existing_pairs.add(pair)
                    warnings.append(
                        "same_wave_resource_lock_conflict: "
                        f"{left_spec.work_package_id or left_spec.materialization_key} -> "
                        f"{right_spec.work_package_id or right_spec.materialization_key} "
                        f"in {wave_id} on {resource_key} ({conflict_reason})"
                    )
                    dependencies.append(
                        TaskDependencySpec(
                            upstream_task_key=left_spec.materialization_key,
                            downstream_task_key=right_spec.materialization_key,
                            dependency_type="conflict_serialization",
                            source_upstream_plan_step_id=(left_spec.source_plan_step_ids or [None])[0],
                            source_downstream_plan_step_id=(right_spec.source_plan_step_ids or [None])[0],
                            source_plan_step_dependency=None,
                            metadata={
                                "materializationMode": "execution_plan",
                                "reason": "same_wave_resource_lock_conflict",
                                "resourceKey": resource_key,
                                "conflictReason": conflict_reason,
                                "waveId": wave_id,
                                "upstreamPackageId": left_spec.work_package_id,
                                "downstreamPackageId": right_spec.work_package_id,
                            },
                        )
                    )
        return dependencies, warnings

    def _predicted_locks_for_materialization_spec(
        self,
        detail: WorkItemPlanDetail,
        spec: TaskMaterializationSpec,
        *,
        lock_config: Any,
    ) -> list[dict[str, Any]]:
        hints = normalize_materialized_execution_hints(
            {
                "executionPlan": {
                    "planId": detail.plan.id,
                    "workPackageId": spec.work_package_id,
                    "waveId": spec.execution_wave_id,
                    "role": spec.work_package_role,
                    "sourceStepIds": list(spec.source_plan_step_ids or []),
                    "parallelGroup": spec.parallel_group,
                },
                "isolationHints": {
                    "affectedPaths": list(spec.affected_paths or []),
                    "requiredCapabilities": list(spec.required_capabilities or []),
                    "resourceLockHints": list(spec.resource_lock_hints or []),
                    "ownedPaths": list(spec.owned_paths or []),
                    "readOnlyPaths": list(spec.read_only_paths or []),
                    "integrationOnlyPaths": list(spec.integration_only_paths or []),
                    "mustNotModify": list(spec.must_not_modify or []),
                },
                "humanGateRequired": bool(spec.human_gate_required),
                "workPackageId": spec.work_package_id,
                "workPackageRole": spec.work_package_role,
                "parallelGroup": spec.parallel_group,
            }
        )
        isolation = materialized_hints_to_isolation_plan(hints, fallback={})
        return resource_locks_for_isolation_plan(
            detail.work_item.project_id,
            isolation,
            module_lock_roots=getattr(lock_config, "module_lock_roots", ["app"]),
            exact_path_locks=getattr(lock_config, "exact_path_locks", []),
            case_sensitive=bool(getattr(lock_config, "path_case_sensitive", False)),
            exclusive_capabilities=getattr(lock_config, "exclusive_capabilities", []),
            path_module_locks_enabled=bool(getattr(lock_config, "path_module_locks_enabled", True)),
        )

    def _build_task_materialization_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        detail: WorkItemPlanDetail,
        *,
        mode: str,
        parallelization_mode: str,
        source: str,
        actor: str | None,
        created_at: str,
    ) -> TaskMaterializationPlan:
        if mode == "single_pipeline_task":
            _validate_persisted_work_item_plan_steps(detail.steps)
            return self._build_legacy_task_materialization_plan(
                detail,
                mode=mode,
                execution_plan=None,
                source=source,
                actor=actor,
                created_at=created_at,
            )
        if mode not in {"multi_task", "execution_plan"}:
            raise WorkItemMaterializationNotImplementedError(f"Unsupported materialization mode: {mode}")
        if mode == "execution_plan":
            legacy_execution_plan = detail.plan.raw_plan.get("executionPlan")
            execution_plan_compiled = detail.plan.execution_plan_status == "compiled" or (
                detail.plan.execution_plan_status is None
                and isinstance(legacy_execution_plan, dict)
            )
            if not execution_plan_compiled:
                raise WorkItemPlanConflictError(
                    "A compiled executionPlan is required for execution_plan materialization"
                )
        _validate_persisted_work_item_plan_steps(detail.steps)
        execution_plan, spec_freeze, acceptance_test_skeleton = self._execution_plan_for_parallelization_mode(
            detail,
            materialization_mode=mode,
            parallelization_mode=parallelization_mode,
        )
        if execution_plan is None:
            if mode == "execution_plan":
                raise WorkItemPlanConflictError("executionPlan is required for execution_plan materialization")
            return self._build_legacy_task_materialization_plan(
                detail,
                mode=mode,
                execution_plan=None,
                source=source,
                actor=actor,
                created_at=created_at,
            )
        return self._build_execution_plan_task_materialization_plan(
            detail,
            mode=mode,
            execution_plan=execution_plan,
            spec_freeze=spec_freeze,
            acceptance_test_skeleton=acceptance_test_skeleton,
            source=source,
            actor=actor,
            created_at=created_at,
        )

    def _insert_task_dependency_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        work_item_id: str,
        plan_id: str,
        upstream_task_id: str,
        downstream_task_id: str,
        dependency_type: str,
        source_upstream_plan_step_id: str | None,
        source_downstream_plan_step_id: str | None,
        source_plan_step_dependency: str | None,
        metadata: dict[str, Any] | None,
        now: str,
    ) -> None:
        connection.execute(
            """
            INSERT OR IGNORE INTO task_dependencies (
              id,
              work_item_id,
              plan_id,
              upstream_task_id,
              downstream_task_id,
              dependency_type,
              source_upstream_plan_step_id,
              source_downstream_plan_step_id,
              source_plan_step_dependency,
              metadata_json,
              created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid4()),
                work_item_id,
                plan_id,
                upstream_task_id,
                downstream_task_id,
                dependency_type,
                source_upstream_plan_step_id,
                source_downstream_plan_step_id,
                source_plan_step_dependency,
                _json_dumps(metadata),
                now,
            ),
        )

    def _task_dependencies_for_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        plan_id: str,
    ) -> list[TaskDependencyRecord]:
        rows = connection.execute(
            """
            SELECT * FROM task_dependencies
            WHERE plan_id = ?
            ORDER BY created_at ASC, id ASC
            """,
            (plan_id,),
        ).fetchall()
        return [_task_dependency_from_row(row) for row in rows]

    def _unsatisfied_task_dependencies_in_connection(
        self,
        connection: sqlite3.Connection,
        task_id: str,
    ) -> list[TaskDependencyRecord]:
        rows = connection.execute(
            """
            SELECT dependency.*
            FROM task_dependencies AS dependency
            JOIN tasks AS upstream ON upstream.id = dependency.upstream_task_id
            WHERE dependency.downstream_task_id = ?
            ORDER BY dependency.created_at ASC, dependency.id ASC
            """,
            (task_id,),
        ).fetchall()
        dependencies = [_task_dependency_from_row(row) for row in rows]
        unsatisfied: list[TaskDependencyRecord] = []
        for dependency in dependencies:
            upstream = connection.execute(
                "SELECT status FROM tasks WHERE id = ?",
                (dependency.upstream_task_id,),
            ).fetchone()
            if upstream is None or upstream["status"] != TASK_STATUS_SUCCEEDED:
                unsatisfied.append(dependency)
                continue
            downstream_link = connection.execute(
                """
                SELECT 1 FROM work_item_task_links
                WHERE work_item_id = ? AND plan_id = ? AND task_id = ?
                LIMIT 1
                """,
                (dependency.work_item_id, dependency.plan_id, dependency.downstream_task_id),
            ).fetchone()
            upstream_link = connection.execute(
                """
                SELECT 1 FROM work_item_task_links
                WHERE work_item_id = ? AND plan_id = ? AND task_id = ?
                LIMIT 1
                """,
                (dependency.work_item_id, dependency.plan_id, dependency.upstream_task_id),
            ).fetchone()
            if upstream_link is None or downstream_link is None:
                continue
            if not self.are_task_patch_sets_integrated(
                dependency.work_item_id,
                dependency.plan_id,
                [dependency.upstream_task_id],
            ):
                unsatisfied.append(dependency)
        return unsatisfied

    def _recalculate_work_item_status_for_plan_in_connection(
        self,
        connection: sqlite3.Connection,
        work_item_id: str,
        plan_id: str,
        *,
        now: str,
    ) -> str | None:
        rows = connection.execute(
            """
            SELECT DISTINCT tasks.status
            FROM work_item_task_links AS link
            JOIN tasks ON tasks.id = link.task_id
            WHERE link.work_item_id = ? AND link.plan_id = ?
            """,
            (work_item_id, plan_id),
        ).fetchall()
        statuses = [row["status"] for row in rows]
        if not statuses:
            return None
        status_set = set(statuses)
        if status_set & {TASK_STATUS_NEEDS_HUMAN, TASK_STATUS_WAITING_FOR_APPROVAL}:
            next_status = WORK_ITEM_STATUS_AWAITING_APPROVAL
        elif status_set == {TASK_STATUS_SUCCEEDED}:
            unresolved_patch = connection.execute(
                """
                SELECT 1 FROM work_item_patch_sets
                WHERE work_item_id = ?
                  AND plan_id = ?
                  AND status NOT IN (?, ?)
                LIMIT 1
                """,
                (work_item_id, plan_id, PATCH_SET_STATUS_APPLIED, PATCH_SET_STATUS_SUPERSEDED),
            ).fetchone()
            active_repair = connection.execute(
                """
                SELECT 1 FROM work_item_repair_packages
                WHERE work_item_id = ?
                  AND plan_id = ?
                  AND status IN (?, ?, ?)
                LIMIT 1
                """,
                (
                    work_item_id,
                    plan_id,
                    REPAIR_PACKAGE_STATUS_PENDING,
                    REPAIR_PACKAGE_STATUS_MATERIALIZED,
                    REPAIR_PACKAGE_STATUS_RUNNING,
                ),
            ).fetchone()
            next_status = WORK_ITEM_STATUS_WAITING if unresolved_patch is not None or active_repair is not None else WORK_ITEM_STATUS_COMPLETED
        elif status_set == {TASK_STATUS_CANCELLED}:
            next_status = WORK_ITEM_STATUS_CANCELLED
        elif status_set & {TASK_STATUS_FAILED, TASK_STATUS_DEAD_LETTER}:
            if status_set & {TASK_STATUS_SUCCEEDED, TASK_STATUS_CREATED, TASK_STATUS_QUEUED, TASK_STATUS_RUNNING, TASK_STATUS_RETRY_LATER, TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK}:
                next_status = WORK_ITEM_STATUS_PARTIALLY_FAILED
            else:
                next_status = WORK_ITEM_STATUS_FAILED
        else:
            active_statuses = {
                TASK_STATUS_CREATED,
                TASK_STATUS_QUEUED,
                TASK_STATUS_RUNNING,
                TASK_STATUS_RETRY_LATER,
                TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
            }
            has_running = bool(status_set & {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING})
            dependency_rows = connection.execute(
                """
                SELECT dependency.id
                FROM task_dependencies AS dependency
                JOIN tasks AS upstream ON upstream.id = dependency.upstream_task_id
                WHERE dependency.work_item_id = ?
                  AND dependency.plan_id = ?
                  AND upstream.status != ?
                LIMIT 1
                """,
                (work_item_id, plan_id, TASK_STATUS_SUCCEEDED),
            ).fetchall()
            if dependency_rows and not has_running:
                next_status = WORK_ITEM_STATUS_WAITING
            elif status_set & active_statuses:
                next_status = WORK_ITEM_STATUS_RUNNING
            else:
                next_status = WORK_ITEM_STATUS_RUNNING
        connection.execute(
            """
            UPDATE work_items
            SET status = ?, current_plan_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (next_status, plan_id, now, work_item_id),
        )
        return next_status

    def _recalculate_work_item_statuses_for_task_in_connection(
        self,
        connection: sqlite3.Connection,
        task_id: str,
        *,
        now: str,
    ) -> None:
        rows = connection.execute(
            """
            SELECT DISTINCT work_item_id, plan_id
            FROM work_item_task_links
            WHERE task_id = ?
            """,
            (task_id,),
        ).fetchall()
        for row in rows:
            self._recalculate_work_item_status_for_plan_in_connection(
                connection,
                row["work_item_id"],
                row["plan_id"],
                now=now,
            )

    def _materialize_work_item_plan_as_single_pipeline_task(
        self,
        connection: sqlite3.Connection,
        detail: WorkItemPlanDetail,
        *,
        source: str,
        actor: str | None,
        now: str,
    ) -> MaterializedWorkItemPlanResult:
        pipeline_step_specs = self._build_materialized_pipeline_steps(
            detail,
            source=source,
            actor=actor,
            created_at=now,
        )
        connection.execute(
            """
            UPDATE work_items
            SET status = ?, updated_at = ?
            WHERE id = ?
            """,
            (WORK_ITEM_STATUS_MATERIALIZING, now, detail.work_item.id),
        )
        task = self._create_task_in_connection(
            connection,
            title=detail.work_item.title,
            description=self._materialized_plan_task_description(detail),
            project_id=detail.work_item.project_id,
            pipeline_steps=pipeline_step_specs,
            max_pipeline_steps=32,
        )
        created_steps = connection.execute(
            """
            SELECT * FROM task_pipeline_steps
            WHERE task_id = ?
            ORDER BY step_order ASC
            """,
            (task.id,),
        ).fetchall()
        steps_by_plan_step_id = {
            row["plan_step_id"]: row["id"] for row in created_steps if row["plan_step_id"] is not None
        }
        self._insert_work_item_task_link_in_connection(
            connection,
            work_item_id=detail.work_item.id,
            plan_id=detail.plan.id,
            plan_step_id=None,
            task_id=task.id,
            pipeline_step_id=None,
            link_type="single_pipeline_task",
            now=now,
        )
        for step in detail.steps:
            self._insert_work_item_task_link_in_connection(
                connection,
                work_item_id=detail.work_item.id,
                plan_id=detail.plan.id,
                plan_step_id=step.id,
                task_id=task.id,
                pipeline_step_id=steps_by_plan_step_id.get(step.id),
                link_type="plan_step_pipeline_step",
                now=now,
                source_plan_step_ids=[step.id],
            )
        connection.execute(
            """
            UPDATE work_item_plans
            SET status = ?, updated_at = ?
            WHERE id = ?
            """,
            (WORK_ITEM_PLAN_STATUS_MATERIALIZED, now, detail.plan.id),
        )
        connection.execute(
            """
            UPDATE work_items
            SET status = ?, current_plan_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (WORK_ITEM_STATUS_RUNNING, detail.plan.id, now, detail.work_item.id),
        )
        return self._materialization_result_for_plan(
            connection,
            work_item_id=detail.work_item.id,
            plan_id=detail.plan.id,
            created=True,
        )

    def _materialize_work_item_plan_as_multi_task(
        self,
        connection: sqlite3.Connection,
        detail: WorkItemPlanDetail,
        *,
        mode: str,
        parallelization_mode: str,
        source: str,
        actor: str | None,
        now: str,
    ) -> MaterializedWorkItemPlanResult:
        plan = self._build_task_materialization_plan_in_connection(
            connection,
            detail,
            mode=mode,
            parallelization_mode=parallelization_mode,
            source=source,
            actor=actor,
            created_at=now,
        )
        self._preflight_task_materialization_plan_in_connection(connection, plan)
        if plan.execution_plan is not None:
            self._create_execution_plan_records_in_connection(
                connection,
                work_item_id=detail.work_item.id,
                plan_id=detail.plan.id,
                execution_plan=plan.execution_plan,
                now=now,
            )
            if isinstance(plan.spec_freeze, dict):
                self._upsert_spec_freeze_in_connection(
                    connection,
                    work_item_id=detail.work_item.id,
                    plan_id=detail.plan.id,
                    payload=plan.spec_freeze,
                    now=now,
                )
        connection.execute(
            """
            UPDATE work_items
            SET status = ?, updated_at = ?
            WHERE id = ?
            """,
            (WORK_ITEM_STATUS_MATERIALIZING, now, detail.work_item.id),
        )
        task_ids_by_key: dict[str, str] = {}
        created_any = False
        for spec in plan.task_specs:
            if spec.materialization_key:
                existing_row = connection.execute(
                    """
                    SELECT * FROM work_item_task_links
                    WHERE materialization_key = ?
                    ORDER BY created_at ASC
                    LIMIT 1
                    """,
                    (spec.materialization_key,),
                ).fetchone()
            else:
                existing_row = connection.execute(
                    """
                    SELECT * FROM work_item_task_links
                    WHERE plan_id = ? AND plan_step_id = ? AND link_type = ?
                    ORDER BY created_at ASC
                    LIMIT 1
                    """,
                    (detail.plan.id, spec.plan_step_id, spec.link_type),
                ).fetchone()
            if existing_row is not None:
                existing = _work_item_task_link_from_row(existing_row)
                if existing.work_item_id != detail.work_item.id:
                    raise WorkItemPlanNotFoundError(f"Work item plan not found: {detail.plan.id}")
                task_ids_by_key[spec.materialization_key] = existing.task_id
                if spec.work_package_id:
                    self._update_execution_package_materialized_in_connection(
                        connection,
                        plan_id=detail.plan.id,
                        package_id=spec.work_package_id,
                        task_id=existing.task_id,
                        now=now,
                    )
                continue
            task_metadata = self._materialized_task_metadata(
                detail,
                spec,
                execution_plan=plan.execution_plan,
                mode=mode,
            )
            task = self._create_task_in_connection(
                connection,
                title=spec.title,
                description=spec.description,
                project_id=detail.work_item.project_id,
                pipeline_steps=spec.pipeline_steps,
                max_pipeline_steps=max(4, len(spec.pipeline_steps)),
            )
            created_any = True
            created_step = connection.execute(
                """
                SELECT id FROM task_pipeline_steps
                WHERE task_id = ? AND plan_step_id = ?
                ORDER BY step_order ASC
                LIMIT 1
                """,
                (task.id, spec.plan_step_id),
            ).fetchone()
            self._insert_work_item_task_link_in_connection(
                connection,
                work_item_id=detail.work_item.id,
                plan_id=detail.plan.id,
                plan_step_id=spec.plan_step_id,
                task_id=task.id,
                pipeline_step_id=created_step["id"] if created_step is not None else None,
                link_type=spec.link_type,
                now=now,
                source_plan_step_ids=spec.source_plan_step_ids,
                materialization_key=spec.materialization_key,
                metadata=task_metadata,
            )
            if spec.work_package_id:
                self._update_execution_package_materialized_in_connection(
                    connection,
                    plan_id=detail.plan.id,
                    package_id=spec.work_package_id,
                    task_id=task.id,
                    now=now,
                )
            task_ids_by_key[spec.materialization_key] = task.id
        for dependency in plan.task_dependencies:
            upstream_task_id = task_ids_by_key.get(dependency.upstream_task_key)
            downstream_task_id = task_ids_by_key.get(dependency.downstream_task_key)
            if not upstream_task_id or not downstream_task_id or upstream_task_id == downstream_task_id:
                continue
            self._insert_task_dependency_in_connection(
                connection,
                work_item_id=detail.work_item.id,
                plan_id=detail.plan.id,
                upstream_task_id=upstream_task_id,
                downstream_task_id=downstream_task_id,
                dependency_type=dependency.dependency_type,
                source_upstream_plan_step_id=dependency.source_upstream_plan_step_id,
                source_downstream_plan_step_id=dependency.source_downstream_plan_step_id,
                source_plan_step_dependency=dependency.source_plan_step_dependency,
                metadata=dependency.metadata or {"materializationMode": mode},
                now=now,
            )
        connection.execute(
            """
            UPDATE work_item_plans
            SET status = ?, updated_at = ?
            WHERE id = ?
            """,
            (WORK_ITEM_PLAN_STATUS_MATERIALIZED, now, detail.plan.id),
        )
        self._recalculate_work_item_status_for_plan_in_connection(
            connection,
            detail.work_item.id,
            detail.plan.id,
            now=now,
        )
        return self._materialization_result_for_plan(
            connection,
            work_item_id=detail.work_item.id,
            plan_id=detail.plan.id,
            created=created_any,
            execution_plan=plan.execution_plan,
        )

    def materialize_work_item_plan(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        source: str = "api",
        actor: str | None = None,
        mode: str = "multi_task",
        parallelization_mode: str = "balanced",
    ) -> MaterializedWorkItemPlanResult:
        self.ensure_builtin_workflow_definitions()
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            detail = self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id)
            if detail is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            if mode == "single_pipeline_task":
                existing_row = connection.execute(
                    """
                    SELECT * FROM work_item_task_links
                    WHERE plan_id = ?
                      AND link_type = 'single_pipeline_task'
                      AND plan_step_id IS NULL
                    LIMIT 1
                    """,
                    (plan_id,),
                ).fetchone()
                if existing_row is not None:
                    existing = _work_item_task_link_from_row(existing_row)
                    if existing.work_item_id != work_item_id:
                        raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
                    return self._materialization_result_from_existing_link(connection, existing)
            elif mode in {"multi_task", "execution_plan"}:
                materialized_mode = None
                if detail.plan.status == WORK_ITEM_PLAN_STATUS_MATERIALIZED:
                    materialized_mode = self._materialized_parallelization_mode_in_connection(connection, plan_id)
                if materialized_mode and materialized_mode != parallelization_mode:
                    raise WorkItemPlanConflictError(
                        f"Work item plan already materialized with parallelizationMode={materialized_mode}"
                    )
            else:
                raise WorkItemMaterializationNotImplementedError(f"Unsupported materialization mode: {mode}")
            if not (mode in {"multi_task", "execution_plan"} and detail.plan.status == WORK_ITEM_PLAN_STATUS_MATERIALIZED):
                self._precheck_work_item_plan_materialization(connection, detail)
            elif detail.plan.validation_status not in {"ok", "success"} or detail.plan.validation_errors:
                raise WorkItemPlanConflictError("Only valid work item plans can be materialized")
            if mode == "single_pipeline_task":
                return self._materialize_work_item_plan_as_single_pipeline_task(
                    connection,
                    detail,
                    source=source,
                    actor=actor,
                    now=now,
                )
            return self._materialize_work_item_plan_as_multi_task(
                connection,
                detail,
                mode=mode,
                parallelization_mode=parallelization_mode,
                source=source,
                actor=actor,
                now=now,
            )

    def materialize_work_item_plan_placeholder(
        self,
        work_item_id: str,
        plan_id: str,
    ) -> MaterializedWorkItemPlanResult:
        return self.materialize_work_item_plan(work_item_id, plan_id)

    def preview_work_item_plan_materialization(
        self,
        work_item_id: str,
        plan_id: str,
        *,
        mode: str = "multi_task",
        parallelization_mode: str = "balanced",
        source: str = "api",
        actor: str | None = None,
    ) -> TaskMaterializationPlan:
        self.ensure_builtin_workflow_definitions()
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            detail = self._get_work_item_plan_detail_in_connection(connection, work_item_id, plan_id)
            if detail is None:
                raise WorkItemPlanNotFoundError(f"Work item plan not found: {plan_id}")
            if detail.plan.status != WORK_ITEM_PLAN_STATUS_MATERIALIZED:
                self._precheck_work_item_plan_materialization(connection, detail)
            plan = self._build_task_materialization_plan_in_connection(
                connection,
                detail,
                mode=mode,
                parallelization_mode=parallelization_mode,
                source=source,
                actor=actor,
                created_at=now,
            )
            self._preflight_task_materialization_plan_in_connection(connection, plan)
            return plan

    def list_task_dependencies_for_plan(self, plan_id: str) -> list[TaskDependencyRecord]:
        with open_connection(self.sqlite_path) as connection:
            return self._task_dependencies_for_plan_in_connection(connection, plan_id)

    def list_unsatisfied_task_dependencies(self, task_id: str) -> list[TaskDependencyRecord]:
        with open_connection(self.sqlite_path) as connection:
            return self._unsatisfied_task_dependencies_in_connection(connection, task_id)

    def recalculate_work_item_status(self, work_item_id: str, plan_id: str) -> str | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._recalculate_work_item_status_for_plan_in_connection(
                connection,
                work_item_id,
                plan_id,
                now=now,
            )

    def reset_materialized_work_item_task_for_retry(
        self,
        work_item_id: str,
        task_id: str,
        *,
        actor: str | None = None,
    ) -> TaskRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            task_row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if task_row is None:
                raise TaskNotFoundError(f"Task not found: {task_id}")
            task = _task_from_row(task_row)
            link_rows = connection.execute(
                """
                SELECT * FROM work_item_task_links
                WHERE work_item_id = ? AND task_id = ?
                ORDER BY created_at ASC
                """,
                (work_item_id, task_id),
            ).fetchall()
            if not link_rows:
                raise WorkItemPlanConflictError("Task is not linked to this work item")
            if task.status not in {
                TASK_STATUS_FAILED,
                TASK_STATUS_RETRY_LATER,
                TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK,
            }:
                raise WorkItemPlanConflictError("Only failed or blocked materialized tasks can be retried")
            unsatisfied = self._unsatisfied_task_dependencies_in_connection(connection, task_id)
            if unsatisfied:
                raise WorkItemPlanConflictError("Task dependencies are not satisfied")
            connection.execute(
                """
                UPDATE tasks
                SET status = ?, workflow_id = NULL, workflow_run_id = NULL, updated_at = ?
                WHERE id = ?
                """,
                (TASK_STATUS_CREATED, now, task_id),
            )
            connection.execute("DELETE FROM workflow_start_outbox WHERE task_id = ?", (task_id,))
            refreshed_pipeline_steps: list[dict[str, str]] = []
            pipeline_rows = connection.execute(
                """
                SELECT id, workflow_id, workflow_version, workflow_sha256
                FROM task_pipeline_steps
                WHERE task_id = ?
                ORDER BY step_order ASC
                """,
                (task_id,),
            ).fetchall()
            for pipeline_row in pipeline_rows:
                definition_row = connection.execute(
                    """
                    SELECT sha256, is_builtin
                    FROM workflow_definitions
                    WHERE id = ? AND version = ?
                    """,
                    (pipeline_row["workflow_id"], pipeline_row["workflow_version"]),
                ).fetchone()
                if definition_row is None or not bool(definition_row["is_builtin"]):
                    continue
                current_sha = str(definition_row["sha256"])
                previous_sha = str(pipeline_row["workflow_sha256"])
                if current_sha == previous_sha:
                    continue
                connection.execute(
                    "UPDATE task_pipeline_steps SET workflow_sha256 = ? WHERE id = ?",
                    (current_sha, pipeline_row["id"]),
                )
                refreshed_pipeline_steps.append(
                    {
                        "step_id": str(pipeline_row["id"]),
                        "workflow_id": str(pipeline_row["workflow_id"]),
                        "workflow_version": str(pipeline_row["workflow_version"]),
                        "previous_sha256": previous_sha,
                        "workflow_sha256": current_sha,
                    }
                )
            self._append_event_in_connection(
                connection,
                task_id,
                "TASK_RETRY_REQUESTED",
                "Materialized work item task retry requested",
                {
                    "work_item_id": work_item_id,
                    "actor": actor,
                    "refreshed_builtin_pipeline_steps": refreshed_pipeline_steps,
                },
            )
            for link in [_work_item_task_link_from_row(row) for row in link_rows]:
                self._recalculate_work_item_status_for_plan_in_connection(
                    connection,
                    link.work_item_id,
                    link.plan_id,
                    now=now,
                )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row)

    def acquire_resource_lock(
        self,
        *,
        project_id: str,
        resource_key: str,
        holder_type: str,
        holder_id: str,
        task_id: str | None = None,
        workflow_run_id: str | None = None,
        mode: str = RESOURCE_LOCK_EXCLUSIVE,
        ttl_seconds: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ResourceLockRecord:
        return self._resource_locks.acquire_resource_lock(
            project_id=project_id,
            resource_key=resource_key,
            holder_type=holder_type,
            holder_id=holder_id,
            task_id=task_id,
            workflow_run_id=workflow_run_id,
            mode=mode,
            ttl_seconds=ttl_seconds,
            metadata=metadata,
        )

    def release_resource_locks_for_holder(
        self,
        *,
        holder_type: str,
        holder_id: str,
        status: str = RESOURCE_LOCK_RELEASED,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        return self._resource_locks.release_resource_locks_for_holder(
            holder_type=holder_type,
            holder_id=holder_id,
            status=status,
            metadata=metadata,
        )

    def heartbeat_resource_locks_for_holder(
        self,
        *,
        holder_type: str,
        holder_id: str,
        ttl_seconds: int | None,
        metadata: dict[str, Any] | None = None,
    ) -> list[ResourceLockRecord]:
        return self._resource_locks.heartbeat_resource_locks_for_holder(
            holder_type=holder_type,
            holder_id=holder_id,
            ttl_seconds=ttl_seconds,
            metadata=metadata,
        )

    def expire_stale_resource_locks(
        self,
        *,
        limit: int = 200,
        now: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> list[ResourceLockRecord]:
        return self._resource_locks.expire_stale_resource_locks(
            limit=limit,
            now=now,
            metadata=metadata,
        )

    def release_resource_locks_for_terminal_task_holders(
        self,
        *,
        limit: int = 200,
        now: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> list[ResourceLockRecord]:
        return self._resource_locks.release_resource_locks_for_terminal_task_holders(
            limit=limit,
            now=now,
            metadata=metadata,
        )

    def list_active_resource_locks_for_task(self, task_id: str) -> list[ResourceLockRecord]:
        return self._resource_locks.list_active_resource_locks_for_task(task_id)

    def list_resource_locks(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        resource_key_prefix: str | None = None,
        holder_type: str | None = None,
        task_id: str | None = None,
        limit: int = 200,
        newest_first: bool = False,
    ) -> list[ResourceLockRecord]:
        return self._resource_locks.list_resource_locks(
            project_id=project_id,
            status=status,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
            newest_first=newest_first,
        )

    def list_active_resource_locks(
        self,
        *,
        project_id: str | None = None,
        resource_key_prefix: str | None = None,
        holder_type: str | None = None,
        task_id: str | None = None,
        limit: int = 200,
    ) -> list[ResourceLockRecord]:
        return self._resource_locks.list_active_resource_locks(
            project_id=project_id,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
        )

    def list_stale_resource_locks(
        self,
        *,
        project_id: str | None = None,
        resource_key_prefix: str | None = None,
        holder_type: str | None = None,
        task_id: str | None = None,
        limit: int = 200,
        now: str | None = None,
    ) -> list[ResourceLockRecord]:
        return self._resource_locks.list_stale_resource_locks(
            project_id=project_id,
            resource_key_prefix=resource_key_prefix,
            holder_type=holder_type,
            task_id=task_id,
            limit=limit,
            now=now,
        )

    def _active_resource_conflict_exists(
        self,
        connection,
        *,
        project_id: str,
        requested_resource_key: str,
        requested_mode: str = RESOURCE_LOCK_EXCLUSIVE,
    ) -> bool:
        return self._resource_locks._active_resource_conflict_exists(
            connection,
            project_id=project_id,
            requested_resource_key=requested_resource_key,
            requested_mode=requested_mode,
        )

    def requeue_unblocked_resource_lock_backlog_items(
        self,
        project_id: str,
        *,
        limit: int = 200,
    ) -> int:
        limit = max(1, min(limit, 500))
        now = current_timestamp()
        requeued = 0
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM backlog_items
                WHERE project_id = ? AND status = ?
                ORDER BY priority DESC, created_at ASC
                LIMIT ?
                """,
                (project_id, BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK, limit),
            ).fetchall()
            for row in rows:
                error = _decode_json(row["error_json"]) or {}
                requested = str(error.get("requested_resource_key") or "").strip()
                if not requested:
                    requested = str(error.get("blocking_resource_key") or "").strip()
                requested_mode = str(error.get("requested_mode") or RESOURCE_LOCK_EXCLUSIVE).strip().lower()
                if requested and self._resource_locks._active_resource_conflict_exists(
                    connection,
                    project_id=project_id,
                    requested_resource_key=requested,
                    requested_mode=requested_mode,
                ):
                    continue
                task_id = row["task_id"]
                if task_id:
                    connection.execute(
                        """
                        UPDATE tasks
                        SET status = ?, workflow_id = NULL, workflow_run_id = NULL, updated_at = ?
                        WHERE id = ? AND status = ?
                        """,
                        (TASK_STATUS_CREATED, now, task_id, TASK_STATUS_BLOCKED_BY_RESOURCE_LOCK),
                    )
                    connection.execute("DELETE FROM workflow_start_outbox WHERE task_id = ?", (task_id,))
                    self._append_event_in_connection(
                        connection,
                        task_id,
                        "TASK_RETRY_REQUESTED",
                        "Resource lock cleared; task retry requested",
                        {"source": "resource_lock_reconciler", "backlog_item_id": row["id"]},
                        idempotency_key=f"resource-lock-retry:{row['id']}:{task_id}",
                    )
                cursor = connection.execute(
                    """
                    UPDATE backlog_items
                    SET status = ?,
                        claimed_at = NULL,
                        claimed_by = NULL,
                        claim_expires_at = NULL,
                        task_id = CASE WHEN task_id IS NULL THEN NULL ELSE task_id END,
                        workflow_id = NULL,
                        workflow_run_id = NULL,
                        error_json = NULL,
                        updated_at = ?
                    WHERE id = ? AND status = ?
                    """,
                    (BACKLOG_STATUS_PENDING, now, row["id"], BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK),
                )
                requeued += max(0, cursor.rowcount)
        return requeued

    def create_task_template(
        self,
        *,
        project_id: str,
        name: str,
        description: str | None = None,
        workflow_id: str | None = None,
        workflow_version: str | int | None = None,
        pipeline_steps: list[dict[str, Any]] | None = None,
        title_template: str | None = None,
        enabled: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> TaskTemplateRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        resolved_steps = self._validate_task_template_workflow_selection(
            workflow_id=workflow_id,
            workflow_version=workflow_version,
            pipeline_steps=pipeline_steps,
        )
        execution_mode = "pipeline" if resolved_steps else "workflow"
        template_id = str(uuid4())
        now = current_timestamp()
        title_template = (title_template or "{description_first_line}").strip()
        if not title_template:
            raise ValueError("title_template cannot be empty")
        with open_connection(self.sqlite_path) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    INSERT INTO task_templates (
                      id,
                      project_id,
                      name,
                      description,
                      enabled,
                      execution_mode,
                      workflow_id,
                      workflow_version,
                      title_template,
                      metadata_json,
                      created_at,
                      updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        template_id,
                        project_id,
                        name,
                        description,
                        1 if enabled else 0,
                        execution_mode,
                        workflow_id if execution_mode == "workflow" else None,
                        str(workflow_version) if workflow_version is not None and execution_mode == "workflow" else None,
                        title_template,
                        _json_dumps(metadata),
                        now,
                        now,
                    ),
                )
                for step_order, step_key, step_name, step_workflow_id, step_workflow_version in resolved_steps:
                    connection.execute(
                        """
                        INSERT INTO task_template_pipeline_steps (
                          id,
                          template_id,
                          step_order,
                          step_key,
                          step_name,
                          workflow_id,
                          workflow_version,
                          created_at,
                          updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid4()),
                            template_id,
                            step_order,
                            step_key,
                            step_name,
                            step_workflow_id,
                            str(step_workflow_version) if step_workflow_version is not None else None,
                            now,
                            now,
                        ),
                    )
            except Exception as exc:
                if "idx_task_templates_project_name" in str(exc) or "UNIQUE constraint failed: task_templates.project_id, task_templates.name" in str(exc):
                    raise TaskTemplateConflictError(
                        f"Task template already exists: {project_id}/{name}"
                    ) from exc
                raise
            row = connection.execute(
                "SELECT * FROM task_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
        return _task_template_from_row(row)

    def get_task_template(self, template_id: str) -> TaskTemplateRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM task_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
        return _task_template_from_row(row) if row else None

    def list_task_templates(
        self,
        *,
        project_id: str | None = None,
        enabled: bool | None = None,
        limit: int = 100,
    ) -> list[TaskTemplateRecord]:
        limit = max(1, min(limit, 200))
        clauses: list[str] = []
        parameters: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if enabled is not None:
            clauses.append("enabled = ?")
            parameters.append(1 if enabled else 0)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM task_templates
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_task_template_from_row(row) for row in rows]

    def list_task_template_pipeline_steps(
        self,
        template_id: str,
    ) -> list[TaskTemplatePipelineStepRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM task_template_pipeline_steps
                WHERE template_id = ?
                ORDER BY step_order ASC
                """,
                (template_id,),
            ).fetchall()
        return [_task_template_pipeline_step_from_row(row) for row in rows]

    def update_task_template(
        self,
        template_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        enabled: bool | None = None,
        workflow_id: str | None = None,
        workflow_version: str | int | None = None,
        pipeline_steps: list[dict[str, Any]] | None = None,
        title_template: str | None = None,
        metadata: dict[str, Any] | None = None,
        replace_workflow: bool = False,
        replace_pipeline: bool = False,
        replace_description: bool = False,
        replace_metadata: bool = False,
    ) -> TaskTemplateRecord | None:
        current = self.get_task_template(template_id)
        if current is None:
            return None
        if replace_workflow and replace_pipeline:
            raise ValueError("workflow_id/workflow_version cannot be used with pipeline")
        resolved_steps: list[tuple[int, str, str, str, str | int | None]] = []
        execution_mode = current.execution_mode
        next_workflow_id = current.workflow_id
        next_workflow_version: str | int | None = current.workflow_version
        if replace_pipeline:
            resolved_steps = self._validate_task_template_workflow_selection(
                workflow_id=None,
                workflow_version=None,
                pipeline_steps=pipeline_steps,
            )
            execution_mode = "pipeline"
            next_workflow_id = None
            next_workflow_version = None
        elif replace_workflow:
            self._validate_task_template_workflow_selection(
                workflow_id=workflow_id,
                workflow_version=workflow_version,
                pipeline_steps=None,
            )
            execution_mode = "workflow"
            next_workflow_id = workflow_id
            next_workflow_version = workflow_version

        updates: list[str] = []
        parameters: list[Any] = []
        if name is not None:
            updates.append("name = ?")
            parameters.append(name)
        if replace_description:
            updates.append("description = ?")
            parameters.append(description)
        if enabled is not None:
            updates.append("enabled = ?")
            parameters.append(1 if enabled else 0)
        if title_template is not None:
            next_title_template = title_template.strip()
            if not next_title_template:
                raise ValueError("title_template cannot be empty")
            updates.append("title_template = ?")
            parameters.append(next_title_template)
        if replace_metadata:
            updates.append("metadata_json = ?")
            parameters.append(_json_dumps(metadata))
        if replace_workflow or replace_pipeline:
            updates.extend(["execution_mode = ?", "workflow_id = ?", "workflow_version = ?"])
            parameters.extend(
                [
                    execution_mode,
                    next_workflow_id,
                    str(next_workflow_version) if next_workflow_version is not None else None,
                ]
            )
        if not updates and not replace_pipeline:
            return current
        now = current_timestamp()
        updates.append("updated_at = ?")
        parameters.append(now)
        parameters.append(template_id)
        with open_connection(self.sqlite_path) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    f"""
                    UPDATE task_templates
                    SET {', '.join(updates)}
                    WHERE id = ?
                    """,
                    parameters,
                )
                if replace_workflow or replace_pipeline:
                    connection.execute(
                        "DELETE FROM task_template_pipeline_steps WHERE template_id = ?",
                        (template_id,),
                    )
                if replace_pipeline:
                    for step_order, step_key, step_name, step_workflow_id, step_workflow_version in resolved_steps:
                        connection.execute(
                            """
                            INSERT INTO task_template_pipeline_steps (
                              id,
                              template_id,
                              step_order,
                              step_key,
                              step_name,
                              workflow_id,
                              workflow_version,
                              created_at,
                              updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(uuid4()),
                                template_id,
                                step_order,
                                step_key,
                                step_name,
                                step_workflow_id,
                                str(step_workflow_version) if step_workflow_version is not None else None,
                                now,
                                now,
                            ),
                        )
            except Exception as exc:
                if "idx_task_templates_project_name" in str(exc) or "UNIQUE constraint failed: task_templates.project_id, task_templates.name" in str(exc):
                    raise TaskTemplateConflictError(
                        f"Task template already exists: {current.project_id}/{name}"
                    ) from exc
                raise
            row = connection.execute(
                "SELECT * FROM task_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
        return _task_template_from_row(row) if row else None

    def delete_task_template(self, template_id: str) -> bool:
        with open_connection(self.sqlite_path) as connection:
            cursor = connection.execute("DELETE FROM task_templates WHERE id = ?", (template_id,))
        return cursor.rowcount > 0

    def create_task_from_template(
        self,
        *,
        template_id: str,
        description: str,
    ) -> tuple[TaskRecord, TaskTemplateRecord]:
        template = self.get_task_template(template_id)
        if template is None:
            raise TaskTemplateNotFoundError("Task template not found")
        if not template.enabled:
            raise TaskTemplateDisabledError("Task template is disabled")
        title = _render_task_template_title(template.title_template, description)
        if template.execution_mode == "pipeline":
            pipeline_steps = [
                {
                    "step_key": step.step_key,
                    "step_name": step.step_name,
                    "workflow_id": step.workflow_id,
                    "workflow_version": step.workflow_version,
                }
                for step in self.list_task_template_pipeline_steps(template.id)
            ]
            task = self.create_task(
                title,
                description,
                project_id=template.project_id,
                pipeline_steps=pipeline_steps,
            )
        else:
            task = self.create_task(
                title,
                description,
                project_id=template.project_id,
                workflow_id=template.workflow_id,
                workflow_version=template.workflow_version,
            )
        return task, template

    def _validate_task_template_workflow_selection(
        self,
        *,
        workflow_id: str | None,
        workflow_version: str | int | None,
        pipeline_steps: list[dict[str, Any]] | None,
    ) -> list[tuple[int, str, str, str, str | int | None]]:
        if pipeline_steps is not None and (workflow_id is not None or workflow_version is not None):
            raise ValueError("workflow_id/workflow_version cannot be used with pipeline")
        if pipeline_steps is None:
            if not workflow_id:
                raise ValueError("Task template requires workflow_id or pipeline")
            self._resolve_workflow_definition(workflow_id, workflow_version)
            return []
        if not 1 <= len(pipeline_steps) <= 8:
            raise ValueError("Pipeline templates require between 1 and 8 workflow steps")
        resolved_steps: list[tuple[int, str, str, str, str | int | None]] = []
        for index, step in enumerate(pipeline_steps, start=1):
            step_workflow_id = str(step.get("workflow_id") or "").strip()
            if not step_workflow_id:
                raise ValueError(f"Pipeline step {index} requires workflow_id")
            step_key = str(step.get("step_key") or f"workflow_{index}").strip()
            step_name = str(step.get("step_name") or f"Workflow {index}").strip()
            step_workflow_version = step.get("workflow_version")
            self._resolve_workflow_definition(step_workflow_id, step_workflow_version)
            resolved_steps.append((index, step_key, step_name, step_workflow_id, step_workflow_version))
        return resolved_steps

    def create_project_agent(
        self,
        *,
        project_id: str,
        mode: str = PROJECT_AGENT_MODE_ASSISTED,
        enabled: bool = True,
        max_concurrent_tasks: int = 1,
        daily_budget: float | None = None,
        next_wakeup_at: str | None = None,
        state: str = PROJECT_AGENT_STATE_IDLE,
        settings: dict[str, Any] | None = None,
    ) -> ProjectAgentRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        agent_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO project_agents (
                  id,
                  project_id,
                  mode,
                  enabled,
                  max_concurrent_tasks,
                  daily_budget,
                  next_wakeup_at,
                  state,
                  settings_json,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                  updated_at = project_agents.updated_at
                """,
                (
                    agent_id,
                    project_id,
                    mode,
                    1 if enabled else 0,
                    max(1, max_concurrent_tasks),
                    daily_budget,
                    next_wakeup_at,
                    state,
                    _json_dumps(settings),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_agents WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return _project_agent_from_row(row)

    def get_project_agent(self, project_agent_id: str) -> ProjectAgentRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_agents WHERE id = ?",
                (project_agent_id,),
            ).fetchone()
        return _project_agent_from_row(row) if row else None

    def get_project_agent_for_project(self, project_id: str) -> ProjectAgentRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_agents WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return _project_agent_from_row(row) if row else None

    def list_project_agents(
        self,
        *,
        project_id: str | None = None,
        enabled: bool | None = None,
        limit: int = 100,
    ) -> list[ProjectAgentRecord]:
        limit = max(1, min(limit, 200))
        clauses: list[str] = []
        parameters: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if enabled is not None:
            clauses.append("enabled = ?")
            parameters.append(1 if enabled else 0)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM project_agents
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_project_agent_from_row(row) for row in rows]

    def update_project_agent(
        self,
        project_agent_id: str,
        *,
        mode: str | None = None,
        enabled: bool | None = None,
        max_concurrent_tasks: int | None = None,
        daily_budget: float | None = None,
        next_wakeup_at: str | None = None,
        last_observed_at: str | None = None,
        state: str | None = None,
        settings: dict[str, Any] | None = None,
    ) -> ProjectAgentRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE project_agents
                SET mode = COALESCE(?, mode),
                    enabled = COALESCE(?, enabled),
                    max_concurrent_tasks = COALESCE(?, max_concurrent_tasks),
                    daily_budget = COALESCE(?, daily_budget),
                    next_wakeup_at = COALESCE(?, next_wakeup_at),
                    last_observed_at = COALESCE(?, last_observed_at),
                    state = COALESCE(?, state),
                    settings_json = COALESCE(?, settings_json),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    mode,
                    1 if enabled is True else 0 if enabled is False else None,
                    max(1, max_concurrent_tasks) if max_concurrent_tasks is not None else None,
                    daily_budget,
                    next_wakeup_at,
                    last_observed_at,
                    state,
                    _json_dumps(settings) if settings is not None else None,
                    now,
                    project_agent_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_agents WHERE id = ?",
                (project_agent_id,),
            ).fetchone()
        return _project_agent_from_row(row) if row else None

    def set_project_agent_state(
        self,
        project_agent_id: str,
        state: str,
        *,
        next_wakeup_at: str | None = None,
        last_observed_at: str | None = None,
    ) -> ProjectAgentRecord | None:
        return self.update_project_agent(
            project_agent_id,
            state=state,
            next_wakeup_at=next_wakeup_at,
            last_observed_at=last_observed_at,
        )

    def create_project_agent_run(
        self,
        *,
        project_agent_id: str,
        trigger_type: str,
        trigger_payload: dict[str, Any] | None = None,
        trigger_id: str | None = None,
        idempotency_key: str | None = None,
        status: str = PROJECT_AGENT_RUN_RUNNING,
    ) -> ProjectAgentRunRecord:
        agent = self.get_project_agent(project_agent_id)
        if agent is None:
            raise ValueError(f"Project agent not found: {project_agent_id}")
        key = idempotency_key or _default_project_agent_run_idempotency_key(
            project_agent_id=project_agent_id,
            trigger_type=trigger_type,
            trigger_id=trigger_id or _stable_json_sha256(trigger_payload) or "default",
        )
        run_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO project_agent_runs (
                  id,
                  project_agent_id,
                  project_id,
                  trigger_type,
                  trigger_payload_json,
                  idempotency_key,
                  status,
                  started_at,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                  updated_at = project_agent_runs.updated_at
                """,
                (
                    run_id,
                    project_agent_id,
                    agent.project_id,
                    trigger_type,
                    _json_dumps(trigger_payload),
                    key,
                    status,
                    now if status == PROJECT_AGENT_RUN_RUNNING else None,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_agent_runs WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
        return _project_agent_run_from_row(row)

    def get_project_agent_run(self, run_id: str) -> ProjectAgentRunRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_agent_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        return _project_agent_run_from_row(row) if row else None

    def complete_project_agent_run(
        self,
        run_id: str,
        *,
        observation: dict[str, Any] | None = None,
        decision: dict[str, Any] | None = None,
        proposals_created: int = 0,
        tasks_started: int = 0,
    ) -> ProjectAgentRunRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE project_agent_runs
                SET status = ?,
                    observation_json = COALESCE(?, observation_json),
                    decision_json = COALESCE(?, decision_json),
                    proposals_created = ?,
                    tasks_started = ?,
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE id = ? AND status != ?
                """,
                (
                    PROJECT_AGENT_RUN_SUCCEEDED,
                    _bounded_json_dumps(observation),
                    _bounded_json_dumps(decision),
                    proposals_created,
                    tasks_started,
                    now,
                    now,
                    run_id,
                    PROJECT_AGENT_RUN_SUCCEEDED,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_agent_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        return _project_agent_run_from_row(row) if row else None

    def fail_project_agent_run(
        self,
        run_id: str,
        *,
        reason: str,
        error: dict[str, Any] | None = None,
    ) -> ProjectAgentRunRecord | None:
        now = current_timestamp()
        error_payload = error or {"reason": reason}
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE project_agent_runs
                SET status = ?,
                    error_json = ?,
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE id = ? AND status != ?
                """,
                (
                    PROJECT_AGENT_RUN_FAILED,
                    _bounded_json_dumps(error_payload),
                    now,
                    now,
                    run_id,
                    PROJECT_AGENT_RUN_SUCCEEDED,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_agent_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        return _project_agent_run_from_row(row) if row else None

    def list_project_agent_runs(
        self,
        *,
        project_agent_id: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[ProjectAgentRunRecord]:
        limit = max(1, min(limit, 200))
        clauses: list[str] = []
        parameters: list[Any] = []
        if project_agent_id is not None:
            clauses.append("project_agent_id = ?")
            parameters.append(project_agent_id)
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM project_agent_runs
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_project_agent_run_from_row(row) for row in rows]

    def upsert_project_state(
        self,
        *,
        project_id: str,
        key: str,
        value: dict[str, Any] | None,
        source_run_id: str | None = None,
    ) -> ProjectStateRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        state_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO project_state (
                  id,
                  project_id,
                  key,
                  value_json,
                  source_run_id,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, key) DO UPDATE SET
                  value_json = excluded.value_json,
                  source_run_id = excluded.source_run_id,
                  updated_at = excluded.updated_at
                """,
                (state_id, project_id, key, _bounded_json_dumps(value), source_run_id, now, now),
            )
            row = connection.execute(
                "SELECT * FROM project_state WHERE project_id = ? AND key = ?",
                (project_id, key),
            ).fetchone()
        return _project_state_from_row(row)

    def get_project_state(self, project_id: str, key: str) -> ProjectStateRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_state WHERE project_id = ? AND key = ?",
                (project_id, key),
            ).fetchone()
        return _project_state_from_row(row) if row else None

    def list_project_state(self, *, project_id: str, limit: int = 100) -> list[ProjectStateRecord]:
        limit = max(1, min(limit, 200))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM project_state
                WHERE project_id = ?
                ORDER BY key ASC
                LIMIT ?
                """,
                (project_id, limit),
            ).fetchall()
        return [_project_state_from_row(row) for row in rows]

    def record_budget_usage(
        self,
        *,
        project_id: str,
        usage_date: str,
        backend: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_creation_tokens: int = 0,
        cache_read_tokens: int = 0,
        cost: float = 0,
        runtime_seconds: float = 0,
        task_count: int = 0,
        metadata: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> BudgetUsageRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        usage_id = str(uuid4())
        now = current_timestamp()
        normalized_input_tokens = max(0, input_tokens)
        normalized_output_tokens = max(0, output_tokens)
        total_tokens = normalized_input_tokens + normalized_output_tokens
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO budget_usage (
                  id,
                  project_id,
                  usage_date,
                  backend,
                  model,
                  input_tokens,
                  output_tokens,
                  cache_creation_tokens,
                  cache_read_tokens,
                  total_tokens,
                  cost,
                  runtime_seconds,
                  task_count,
                  metadata_json,
                  idempotency_key,
                  created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
                """,
                (
                    usage_id,
                    project_id,
                    usage_date,
                    backend,
                    model,
                    normalized_input_tokens,
                    normalized_output_tokens,
                    max(0, cache_creation_tokens),
                    max(0, cache_read_tokens),
                    total_tokens,
                    max(0, cost),
                    max(0, runtime_seconds),
                    max(0, task_count),
                    _bounded_json_dumps(metadata),
                    idempotency_key,
                    now,
                ),
            )
            if idempotency_key is not None:
                row = connection.execute(
                    "SELECT * FROM budget_usage WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM budget_usage WHERE id = ?",
                    (usage_id,),
                ).fetchone()
        return _budget_usage_from_row(row)

    def get_project_budget_usage(
        self,
        *,
        project_id: str,
        usage_date: str | None = None,
    ) -> dict[str, float | int]:
        clauses = ["project_id = ?"]
        parameters: list[Any] = [project_id]
        if usage_date is not None:
            clauses.append("usage_date = ?")
            parameters.append(usage_date)
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                f"""
                SELECT
                  COALESCE(SUM(input_tokens), 0) AS input_tokens,
                  COALESCE(SUM(output_tokens), 0) AS output_tokens,
                  COALESCE(SUM(cache_creation_tokens), 0) AS cache_creation_tokens,
                  COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                  COALESCE(SUM(total_tokens), 0) AS total_tokens,
                  COALESCE(SUM(cost), 0) AS cost,
                  COALESCE(SUM(runtime_seconds), 0) AS runtime_seconds,
                  COALESCE(SUM(task_count), 0) AS task_count
                FROM budget_usage
                WHERE {' AND '.join(clauses)}
                """,
                tuple(parameters),
            ).fetchone()
        return {
            "input_tokens": int(row["input_tokens"]),
            "output_tokens": int(row["output_tokens"]),
            "cache_creation_tokens": int(row["cache_creation_tokens"]),
            "cache_read_tokens": int(row["cache_read_tokens"]),
            "total_tokens": int(row["total_tokens"]),
            "cost": float(row["cost"]),
            "runtime_seconds": float(row["runtime_seconds"]),
            "task_count": int(row["task_count"]),
        }

    def get_project_agent_observability(
        self,
        *,
        project_id: str | None = None,
        usage_date: str | None = None,
        now: str | None = None,
    ) -> dict[str, Any]:
        timestamp = now or current_timestamp()
        current_time = _parse_timestamp(timestamp)

        def age_seconds(value: str | None) -> float | None:
            if value is None:
                return None
            return max(0.0, (current_time - _parse_timestamp(value)).total_seconds())

        project_clause = "WHERE project_id = ?" if project_id is not None else ""
        project_parameters: tuple[Any, ...] = (project_id,) if project_id is not None else ()
        budget_usage = (
            self.get_project_budget_usage(project_id=project_id, usage_date=usage_date)
            if project_id is not None
            else self._get_budget_usage(usage_date=usage_date)
        )
        with open_connection(self.sqlite_path) as connection:
            active_agents_row = connection.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM project_agents
                {project_clause + (' AND' if project_clause else 'WHERE')} enabled = 1 AND state = ?
                """,
                (*project_parameters, PROJECT_AGENT_STATE_RUNNING),
            ).fetchone()
            next_wakeup_row = connection.execute(
                f"""
                SELECT MIN(next_wakeup_at) AS next_wakeup_at
                FROM project_agents
                {project_clause + (' AND' if project_clause else 'WHERE')} enabled = 1 AND next_wakeup_at IS NOT NULL
                """,
                project_parameters,
            ).fetchone()
            backlog_rows = connection.execute(
                f"""
                SELECT status, COUNT(*) AS count
                FROM backlog_items
                {project_clause}
                GROUP BY status
                """,
                project_parameters,
            ).fetchall()
            active_children_row = connection.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM backlog_items
                {project_clause + (' AND' if project_clause else 'WHERE')} status IN (?, ?, ?)
                """,
                (*project_parameters, BACKLOG_STATUS_CLAIMED, BACKLOG_STATUS_QUEUED, BACKLOG_STATUS_RUNNING),
            ).fetchone()
            oldest_backlog_row = connection.execute(
                f"""
                SELECT MIN(created_at) AS created_at
                FROM backlog_items
                {project_clause + (' AND' if project_clause else 'WHERE')} status NOT IN (?, ?, ?, ?)
                """,
                (
                    *project_parameters,
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_FAILED,
                    BACKLOG_STATUS_CANCELLED,
                    BACKLOG_STATUS_DEAD_LETTER,
                ),
            ).fetchone()
            oldest_firing_row = connection.execute(
                f"""
                SELECT MIN(created_at) AS created_at
                FROM scheduler_firings
                {project_clause + (' AND' if project_clause else 'WHERE')} status = ?
                """,
                (*project_parameters, SCHEDULER_FIRING_RUNNING),
            ).fetchone()
            approval_rows = connection.execute(
                f"""
                SELECT requested_at, expires_at
                FROM approval_requests
                {project_clause + (' AND' if project_clause else 'WHERE')} status = ?
                """,
                (*project_parameters, APPROVAL_STATUS_PENDING),
            ).fetchall()
            expired_approval_row = connection.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM approval_requests
                {project_clause + (' AND' if project_clause else 'WHERE')} status = ?
                """,
                (*project_parameters, APPROVAL_STATUS_EXPIRED),
            ).fetchone()
            next_approval_expiration_row = connection.execute(
                f"""
                SELECT MIN(expires_at) AS expires_at
                FROM approval_requests
                {project_clause + (' AND' if project_clause else 'WHERE')} status = ? AND expires_at IS NOT NULL
                """,
                (*project_parameters, APPROVAL_STATUS_PENDING),
            ).fetchone()
            concurrency_capacity_row = connection.execute(
                f"""
                SELECT COALESCE(SUM(max_concurrent_tasks), 0) AS max_concurrent_tasks
                FROM project_agents
                {project_clause + (' AND' if project_clause else 'WHERE')} enabled = 1
                """,
                project_parameters,
            ).fetchone()
            policy_rows = connection.execute(
                f"""
                SELECT key, value_json
                FROM project_state
                {project_clause + (' AND' if project_clause else 'WHERE')} key IN (?, ?, ?, ?, ?, ?, ?)
                ORDER BY updated_at DESC
                """,
                (
                    *project_parameters,
                    "last_agent_decision",
                    "last_shadow_autonomy_summary",
                    "last_approval_request",
                    "last_approval_expiration",
                    "last_budget_block",
                    "last_child_workflow_started",
                    "last_auto_run_to_pr_started",
                ),
            ).fetchall()
            backlog_dead_row = connection.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM backlog_items
                {project_clause + (' AND' if project_clause else 'WHERE')} status = ?
                """,
                (*project_parameters, BACKLOG_STATUS_DEAD_LETTER),
            ).fetchone()
            task_dead_row = connection.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM tasks
                {project_clause + (' AND' if project_clause else 'WHERE')} status = ?
                """,
                (*project_parameters, TASK_STATUS_DEAD_LETTER),
            ).fetchone()
            failure_rows = connection.execute(
                f"""
                SELECT 'backlog' AS source, result_summary, error_json
                FROM backlog_items
                {project_clause + (' AND' if project_clause else 'WHERE')} status IN (?, ?, ?)
                ORDER BY updated_at DESC
                LIMIT 100
                """,
                (
                    *project_parameters,
                    BACKLOG_STATUS_FAILED,
                    BACKLOG_STATUS_DEAD_LETTER,
                    BACKLOG_STATUS_NEEDS_HUMAN,
                ),
            ).fetchall()
            run_failure_rows = connection.execute(
                f"""
                SELECT 'project_agent_run' AS source, NULL AS result_summary, error_json
                FROM project_agent_runs
                {project_clause + (' AND' if project_clause else 'WHERE')} status = ?
                ORDER BY updated_at DESC
                LIMIT 100
                """,
                (*project_parameters, PROJECT_AGENT_RUN_FAILED),
            ).fetchall()
            auto_pr_rows = connection.execute(
                f"""
                SELECT execution_status, COUNT(*) AS count
                FROM automation_decisions
                {project_clause + (' AND' if project_clause else 'WHERE')} mode = ?
                GROUP BY execution_status
                """,
                (*project_parameters, AUTOMATION_MODE_AUTO_RUN_TO_PR),
            ).fetchall()

        approval_ages = [age_seconds(row["requested_at"]) or 0.0 for row in approval_rows]
        active_child_workflows = int(active_children_row["count"])
        max_concurrent_tasks = int(concurrency_capacity_row["max_concurrent_tasks"])
        policy_decisions = {
            row["key"]: _decode_json(row["value_json"])
            for row in policy_rows
            if row["value_json"] is not None
        }
        failure_counts: dict[tuple[str, str], int] = {}
        for row in [*failure_rows, *run_failure_rows]:
            error_payload = _decode_json(row["error_json"])
            reason = None
            if error_payload is not None:
                reason = error_payload.get("reason") or error_payload.get("error") or error_payload.get("message")
            reason = str(reason or row["result_summary"] or "Unknown failure")[:200]
            key = (row["source"], reason)
            failure_counts[key] = failure_counts.get(key, 0) + 1
        top_failure_reasons = [
            {"source": source, "reason": reason, "count": count}
            for (source, reason), count in sorted(
                failure_counts.items(),
                key=lambda item: (-item[1], item[0][0], item[0][1]),
            )[:10]
        ]
        return {
            "project_id": project_id,
            "generated_at": _format_timestamp(timestamp),
            "active_project_agents": int(active_agents_row["count"]),
            "next_wakeup_at": _format_optional_timestamp(next_wakeup_row["next_wakeup_at"]),
            "active_child_workflows": active_child_workflows,
            "backlog_counts": {row["status"]: int(row["count"]) for row in backlog_rows},
            "active_backlog_breakdown": {
                status: int(row["count"])
                for row in backlog_rows
                if (status := row["status"]) in {BACKLOG_STATUS_CLAIMED, BACKLOG_STATUS_QUEUED, BACKLOG_STATUS_RUNNING}
            },
            "concurrency": {
                "max_concurrent_tasks": max_concurrent_tasks,
                "active_child_workflows": active_child_workflows,
                "available_capacity": max(0, max_concurrent_tasks - active_child_workflows),
            },
            "schedule_lag_seconds": age_seconds(oldest_firing_row["created_at"]),
            "oldest_backlog_age_seconds": age_seconds(oldest_backlog_row["created_at"]),
            "approval_wait": {
                "pending_count": len(approval_ages),
                "expired_count": int(expired_approval_row["count"]),
                "max_wait_seconds": max(approval_ages) if approval_ages else None,
                "average_wait_seconds": (sum(approval_ages) / len(approval_ages)) if approval_ages else None,
                "next_expires_at": _format_optional_timestamp(next_approval_expiration_row["expires_at"]),
            },
            "budget_usage": budget_usage,
            "policy_decisions": policy_decisions,
            "autonomous_prs": {
                str(row["execution_status"] or "NONE"): int(row["count"])
                for row in auto_pr_rows
            },
            "dead_letter_count": int(backlog_dead_row["count"]) + int(task_dead_row["count"]),
            "top_failure_reasons": top_failure_reasons,
        }

    def _get_budget_usage(self, *, usage_date: str | None = None) -> dict[str, float | int]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if usage_date is not None:
            clauses.append("usage_date = ?")
            parameters.append(usage_date)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                f"""
                SELECT
                  COALESCE(SUM(input_tokens), 0) AS input_tokens,
                  COALESCE(SUM(output_tokens), 0) AS output_tokens,
                  COALESCE(SUM(cache_creation_tokens), 0) AS cache_creation_tokens,
                  COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                  COALESCE(SUM(total_tokens), 0) AS total_tokens,
                  COALESCE(SUM(cost), 0) AS cost,
                  COALESCE(SUM(runtime_seconds), 0) AS runtime_seconds,
                  COALESCE(SUM(task_count), 0) AS task_count
                FROM budget_usage
                {where_clause}
                """,
                tuple(parameters),
            ).fetchone()
        return {
            "input_tokens": int(row["input_tokens"]),
            "output_tokens": int(row["output_tokens"]),
            "cache_creation_tokens": int(row["cache_creation_tokens"]),
            "cache_read_tokens": int(row["cache_read_tokens"]),
            "total_tokens": int(row["total_tokens"]),
            "cost": float(row["cost"]),
            "runtime_seconds": float(row["runtime_seconds"]),
            "task_count": int(row["task_count"]),
        }

    def create_approval_request(
        self,
        *,
        project_id: str,
        risk_level: str,
        risk_reason: str,
        project_agent_id: str | None = None,
        project_agent_run_id: str | None = None,
        backlog_item_id: str | None = None,
        task_id: str | None = None,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        diff_summary: dict[str, Any] | None = None,
        commands_to_run: dict[str, Any] | None = None,
        files_to_modify: dict[str, Any] | None = None,
        requested_by: str | None = None,
        expires_at: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ApprovalRequestRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        if backlog_item_id is not None:
            item = self.get_backlog_item(backlog_item_id)
            if item is None:
                raise ValueError(f"Backlog item not found: {backlog_item_id}")
            if item.project_id != project_id:
                raise ValueError(f"Backlog item does not belong to project: {backlog_item_id}")
        approval_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if backlog_item_id is not None:
                existing = connection.execute(
                    """
                    SELECT * FROM approval_requests
                    WHERE backlog_item_id = ? AND status = ?
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (backlog_item_id, APPROVAL_STATUS_PENDING),
                ).fetchone()
                if existing is not None:
                    return _approval_request_from_row(existing)
            connection.execute(
                """
                INSERT INTO approval_requests (
                  id,
                  project_id,
                  project_agent_id,
                  project_agent_run_id,
                  backlog_item_id,
                  task_id,
                  workflow_id,
                  workflow_run_id,
                  status,
                  risk_level,
                  risk_reason,
                  diff_summary_json,
                  commands_to_run_json,
                  files_to_modify_json,
                  requested_by,
                  requested_at,
                  expires_at,
                  metadata_json,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval_id,
                    project_id,
                    project_agent_id,
                    project_agent_run_id,
                    backlog_item_id,
                    task_id,
                    workflow_id,
                    workflow_run_id,
                    APPROVAL_STATUS_PENDING,
                    risk_level,
                    risk_reason,
                    _bounded_json_dumps(diff_summary),
                    _bounded_json_dumps(commands_to_run),
                    _bounded_json_dumps(files_to_modify),
                    requested_by,
                    now,
                    expires_at,
                    _bounded_json_dumps(metadata),
                    now,
                    now,
                ),
            )
            if backlog_item_id is not None:
                connection.execute(
                    """
                    UPDATE backlog_items
                    SET status = ?,
                        result_summary = COALESCE(?, result_summary),
                        error_json = COALESCE(?, error_json),
                        claim_expires_at = NULL,
                        updated_at = ?
                    WHERE id = ? AND status NOT IN (?, ?)
                    """,
                    (
                        BACKLOG_STATUS_WAITING_FOR_APPROVAL,
                        risk_reason,
                        _json_dumps({"approval_request_id": approval_id, "reason": risk_reason}),
                        now,
                        backlog_item_id,
                        BACKLOG_STATUS_SUCCEEDED,
                        BACKLOG_STATUS_DEAD_LETTER,
                    ),
                )
            row = connection.execute(
                "SELECT * FROM approval_requests WHERE id = ?",
                (approval_id,),
            ).fetchone()
        return _approval_request_from_row(row)

    def get_approval_request(self, approval_request_id: str) -> ApprovalRequestRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM approval_requests WHERE id = ?",
                (approval_request_id,),
            ).fetchone()
        return _approval_request_from_row(row) if row else None

    def get_approved_approval_for_backlog_item(self, backlog_item_id: str) -> ApprovalRequestRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM approval_requests
                WHERE backlog_item_id = ? AND status = ?
                ORDER BY decided_at DESC, created_at DESC
                LIMIT 1
                """,
                (backlog_item_id, APPROVAL_STATUS_APPROVED),
            ).fetchone()
        return _approval_request_from_row(row) if row else None

    def list_approval_requests(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        backlog_item_id: str | None = None,
        task_id: str | None = None,
        limit: int = 50,
    ) -> list[ApprovalRequestRecord]:
        limit = max(1, min(limit, 200))
        clauses: list[str] = []
        parameters: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        if backlog_item_id is not None:
            clauses.append("backlog_item_id = ?")
            parameters.append(backlog_item_id)
        if task_id is not None:
            clauses.append("task_id = ?")
            parameters.append(task_id)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM approval_requests
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_approval_request_from_row(row) for row in rows]

    def list_human_gate_approval_requests(
        self,
        *,
        project_id: str,
        status: str | None = None,
        limit: int = 200,
    ) -> list[ApprovalRequestRecord]:
        limit = max(1, min(limit, 200))
        clauses = ["project_id = ?", "task_id IS NOT NULL"]
        parameters: list[Any] = [project_id]
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM approval_requests
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*parameters, limit * 5),
            ).fetchall()
        approvals = [_approval_request_from_row(row) for row in rows]
        human_gates = [
            approval
            for approval in approvals
            if (approval.metadata or {}).get("kind") == "HUMAN_GATE"
        ]
        return human_gates[:limit]

    def find_human_gate_approval(
        self,
        *,
        task_id: str,
        workflow_run_id: str,
        artifact_id: int,
        gate_type: str,
        status: str | None = None,
    ) -> ApprovalRequestRecord | None:
        approvals = self.list_approval_requests(
            task_id=task_id,
            status=status,
            limit=200,
        )
        for approval in approvals:
            metadata = approval.metadata or {}
            if (
                metadata.get("kind") == "HUMAN_GATE"
                and metadata.get("workflow_run_id") == workflow_run_id
                and metadata.get("artifact_id") == artifact_id
                and metadata.get("gate_type") == gate_type
            ):
                return approval
        return None

    def find_pending_human_gate_approval(
        self,
        *,
        task_id: str,
        workflow_run_id: str,
        artifact_id: int,
        gate_type: str,
    ) -> ApprovalRequestRecord | None:
        return self.find_human_gate_approval(
            task_id=task_id,
            workflow_run_id=workflow_run_id,
            artifact_id=artifact_id,
            gate_type=gate_type,
            status=APPROVAL_STATUS_PENDING,
        )

    def approve_approval_request(
        self,
        approval_request_id: str,
        *,
        approved_by: str,
        reason: str | None = None,
    ) -> ApprovalRequestRecord | None:
        return self._decide_approval_request(
            approval_request_id,
            status=APPROVAL_STATUS_APPROVED,
            decided_by=approved_by,
            reason=reason,
        )

    def auto_approve_human_gate_approval_request(
        self,
        approval_request_id: str,
        *,
        approved_by: str,
        reason: str,
        metadata: dict[str, Any],
    ) -> ApprovalRequestRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM approval_requests WHERE id = ?",
                (approval_request_id,),
            ).fetchone()
            if existing is None:
                return None
            if existing["status"] != APPROVAL_STATUS_PENDING:
                return _approval_request_from_row(existing)
            current_metadata = _decode_json(existing["metadata_json"]) or {}
            merged_metadata = {**current_metadata, **metadata}
            connection.execute(
                """
                UPDATE approval_requests
                SET status = ?,
                    approved_by = ?,
                    decision = ?,
                    decision_reason = ?,
                    decided_at = ?,
                    metadata_json = ?,
                    updated_at = ?
                WHERE id = ? AND status = ?
                """,
                (
                    APPROVAL_STATUS_APPROVED,
                    approved_by,
                    APPROVAL_STATUS_APPROVED,
                    reason,
                    now,
                    _bounded_json_dumps(merged_metadata),
                    now,
                    approval_request_id,
                    APPROVAL_STATUS_PENDING,
                ),
            )
            row = connection.execute(
                "SELECT * FROM approval_requests WHERE id = ?",
                (approval_request_id,),
            ).fetchone()
        return _approval_request_from_row(row) if row else None

    def reject_approval_request(
        self,
        approval_request_id: str,
        *,
        rejected_by: str,
        reason: str | None = None,
    ) -> ApprovalRequestRecord | None:
        return self._decide_approval_request(
            approval_request_id,
            status=APPROVAL_STATUS_REJECTED,
            decided_by=rejected_by,
            reason=reason,
        )

    def request_changes_approval_request(
        self,
        approval_request_id: str,
        *,
        requested_by: str,
        reason: str | None = None,
    ) -> ApprovalRequestRecord | None:
        return self._decide_approval_request(
            approval_request_id,
            status=APPROVAL_STATUS_CHANGES_REQUESTED,
            decided_by=requested_by,
            reason=reason,
        )

    def expire_approval_request(
        self,
        approval_request_id: str,
        *,
        reason: str | None = None,
    ) -> ApprovalRequestRecord | None:
        return self._decide_approval_request(
            approval_request_id,
            status=APPROVAL_STATUS_EXPIRED,
            decided_by=None,
            reason=reason or "Approval request expired.",
        )

    def expire_due_approval_requests(self, *, now: str | None = None, limit: int = 100) -> int:
        timestamp = now or current_timestamp()
        limit = max(1, min(limit, 500))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT id FROM approval_requests
                WHERE status = ? AND expires_at IS NOT NULL AND expires_at <= ?
                ORDER BY expires_at ASC
                LIMIT ?
                """,
                (APPROVAL_STATUS_PENDING, timestamp, limit),
            ).fetchall()
        count = 0
        for row in rows:
            if self.expire_approval_request(row["id"]) is not None:
                count += 1
        return count

    def _decide_approval_request(
        self,
        approval_request_id: str,
        *,
        status: str,
        decided_by: str | None,
        reason: str | None,
    ) -> ApprovalRequestRecord | None:
        if status not in APPROVAL_TERMINAL_STATUSES:
            raise ValueError(f"Unsupported approval decision status: {status}")
        now = current_timestamp()
        backlog_status = None
        backlog_reason = reason
        if status == APPROVAL_STATUS_APPROVED:
            backlog_status = BACKLOG_STATUS_PENDING
            backlog_reason = reason or "Approval granted."
        elif status == APPROVAL_STATUS_REJECTED:
            backlog_status = BACKLOG_STATUS_CANCELLED
            backlog_reason = reason or "Approval rejected."
        elif status == APPROVAL_STATUS_CHANGES_REQUESTED:
            backlog_status = BACKLOG_STATUS_NEEDS_HUMAN
            backlog_reason = reason or "Changes requested."
        elif status == APPROVAL_STATUS_EXPIRED:
            backlog_status = BACKLOG_STATUS_NEEDS_HUMAN
            backlog_reason = reason or "Approval request expired."
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM approval_requests WHERE id = ?",
                (approval_request_id,),
            ).fetchone()
            if existing is None:
                return None
            if existing["status"] != APPROVAL_STATUS_PENDING:
                return _approval_request_from_row(existing)
            connection.execute(
                """
                UPDATE approval_requests
                SET status = ?,
                    approved_by = COALESCE(?, approved_by),
                    decision = ?,
                    decision_reason = COALESCE(?, decision_reason),
                    decided_at = ?,
                    updated_at = ?
                WHERE id = ? AND status = ?
                """,
                (
                    status,
                    decided_by,
                    status,
                    reason,
                    now,
                    now,
                    approval_request_id,
                    APPROVAL_STATUS_PENDING,
                ),
            )
            backlog_item_id = existing["backlog_item_id"]
            if backlog_item_id is not None and backlog_status is not None:
                connection.execute(
                    """
                    UPDATE backlog_items
                    SET status = ?,
                        result_summary = COALESCE(?, result_summary),
                        error_json = COALESCE(?, error_json),
                        claimed_at = NULL,
                        claimed_by = NULL,
                        claim_expires_at = NULL,
                        updated_at = ?
                    WHERE id = ? AND status = ?
                    """,
                    (
                        backlog_status,
                        backlog_reason,
                        _json_dumps({"approval_request_id": approval_request_id, "decision": status, "reason": backlog_reason}),
                        now,
                        backlog_item_id,
                        BACKLOG_STATUS_WAITING_FOR_APPROVAL,
                    ),
                )
            row = connection.execute(
                "SELECT * FROM approval_requests WHERE id = ?",
                (approval_request_id,),
            ).fetchone()
        return _approval_request_from_row(row) if row else None

    def create_workflow_definition(
        self,
        yaml_text: str,
        *,
        is_active: bool = False,
        is_builtin: bool = False,
    ) -> WorkflowDefinitionRecord:
        workflow = load_workflow_yaml_text(yaml_text)
        validate_workflow(workflow, build_default_registry())
        workflow_id = workflow.metadata.id
        version = str(workflow.metadata.version)
        normalized_json = workflow_normalized_json(workflow)
        sha256 = workflow_sha256(workflow)
        category = _normalize_workflow_category(workflow.metadata.category)
        pinned = bool(workflow.metadata.pinned)
        now = current_timestamp()

        with open_connection(self.sqlite_path) as connection:
            existing = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, version),
            ).fetchone()
            if existing:
                existing_record = _workflow_definition_from_row(existing)
                if existing_record.sha256 != sha256:
                    raise WorkflowDefinitionConflictError(
                        f"Workflow definition already exists with different content: "
                        f"{workflow_id}@{version}"
                    )
                should_mark_builtin = is_builtin and not existing_record.is_builtin
                if is_active and not existing_record.is_active:
                    self._activate_workflow_definition_in_connection(
                        connection,
                        workflow_id,
                        version,
                        now,
                    )
                if should_mark_builtin:
                    connection.execute(
                        """
                        UPDATE workflow_definitions
                        SET is_builtin = 1, updated_at = ?
                        WHERE id = ? AND version = ?
                        """,
                        (now, workflow_id, version),
                    )
                if (is_active and not existing_record.is_active) or should_mark_builtin:
                    existing = connection.execute(
                        "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                        (workflow_id, version),
                    ).fetchone()
                return _workflow_definition_from_row(existing)

            if is_active:
                connection.execute(
                    "UPDATE workflow_definitions SET is_active = 0, updated_at = ? WHERE id = ?",
                    (now, workflow_id),
                )
            connection.execute(
                """
                INSERT INTO workflow_definitions (
                  id,
                  version,
                  name,
                  description,
                  yaml_text,
                  normalized_json,
                  sha256,
                  is_active,
                  is_builtin,
                  category,
                  pinned,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workflow_id,
                    version,
                    workflow.metadata.name,
                    workflow.metadata.description,
                    yaml_text,
                    normalized_json,
                    sha256,
                    1 if is_active else 0,
                    1 if is_builtin else 0,
                    category,
                    1 if pinned else 0,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, version),
            ).fetchone()
        return _workflow_definition_from_row(row)

    def _update_builtin_workflow_definition(
        self,
        yaml_text: str,
        *,
        is_active: bool = False,
    ) -> WorkflowDefinitionRecord:
        workflow = load_workflow_yaml_text(yaml_text)
        validate_workflow(workflow, build_default_registry())
        workflow_id = workflow.metadata.id
        version = str(workflow.metadata.version)
        normalized_json = workflow_normalized_json(workflow)
        sha256 = workflow_sha256(workflow)
        category = _normalize_workflow_category(workflow.metadata.category)
        pinned = bool(workflow.metadata.pinned)
        now = current_timestamp()

        with open_connection(self.sqlite_path) as connection:
            existing = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, version),
            ).fetchone()
            if existing is None:
                raise WorkflowDefinitionNotFoundError(
                    f"Workflow definition not found: {workflow_id}@{version}"
                )
            existing_record = _workflow_definition_from_row(existing)
            if not existing_record.is_builtin:
                raise WorkflowDefinitionConflictError(
                    f"Workflow definition already exists with different content: "
                    f"{workflow_id}@{version}"
                )
            if is_active:
                connection.execute(
                    "UPDATE workflow_definitions SET is_active = 0, updated_at = ? WHERE id = ?",
                    (now, workflow_id),
                )
            connection.execute(
                """
                UPDATE workflow_definitions
                SET name = ?,
                    description = ?,
                    yaml_text = ?,
                    normalized_json = ?,
                    sha256 = ?,
                    is_active = CASE WHEN ? THEN 1 ELSE is_active END,
                    is_builtin = 1,
                    category = ?,
                    pinned = ?,
                    updated_at = ?
                WHERE id = ? AND version = ?
                """,
                (
                    workflow.metadata.name,
                    workflow.metadata.description,
                    yaml_text,
                    normalized_json,
                    sha256,
                    1 if is_active else 0,
                    category,
                    1 if pinned else 0,
                    now,
                    workflow_id,
                    version,
                ),
            )
            row = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, version),
            ).fetchone()
        return _workflow_definition_from_row(row)

    def ensure_builtin_workflow_definitions(self) -> list[WorkflowDefinitionRecord]:
        records: list[WorkflowDefinitionRecord] = []
        for path in BUILTIN_WORKFLOW_PATHS:
            workflow_path = Path(path)
            if workflow_path.exists():
                yaml_text = workflow_path.read_text(encoding="utf-8")
                workflow = load_workflow_yaml_text(yaml_text)
                should_activate = self.get_active_workflow_definition(workflow.metadata.id) is None
                try:
                    records.append(
                        self.create_workflow_definition(
                            yaml_text,
                            is_active=should_activate,
                            is_builtin=True,
                        )
                    )
                except WorkflowDefinitionConflictError:
                    existing = self.get_workflow_definition(
                        workflow.metadata.id,
                        workflow.metadata.version,
                    )
                    if existing is None or not existing.is_builtin:
                        raise
                    records.append(
                        self._update_builtin_workflow_definition(
                            yaml_text,
                            is_active=should_activate,
                        )
                    )
        return records

    def get_workflow_definition(
        self,
        workflow_id: str,
        version: str | int,
    ) -> WorkflowDefinitionRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, str(version)),
            ).fetchone()
        return _workflow_definition_from_row(row) if row else None

    def update_workflow_display_metadata(
        self,
        workflow_id: str,
        version: str | int,
        *,
        category: str | None = None,
        pinned: bool | None = None,
    ) -> WorkflowDefinitionRecord:
        definition = self.get_workflow_definition(workflow_id, version)
        if definition is None:
            raise WorkflowDefinitionNotFoundError(f"Workflow not found: {workflow_id}@{version}")

        updates: list[str] = []
        parameters: list[Any] = []
        if category is not None:
            updates.append("category = ?")
            parameters.append(_normalize_workflow_category(category))
        if pinned is not None:
            updates.append("pinned = ?")
            parameters.append(1 if pinned else 0)
        if not updates:
            return definition

        now = current_timestamp()
        updates.append("updated_at = ?")
        parameters.append(now)
        parameters.extend([workflow_id, str(version)])
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                f"""
                UPDATE workflow_definitions
                SET {', '.join(updates)}
                WHERE id = ? AND version = ?
                """,
                parameters,
            )
            row = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, str(version)),
            ).fetchone()
        return _workflow_definition_from_row(row)

    def get_workflow_draft(self, workflow_id: str) -> WorkflowDraftRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM workflow_drafts WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
        return _workflow_draft_from_row(row) if row else None

    def save_workflow_draft(self, workflow_id: str, yaml_text: str) -> WorkflowDraftRecord:
        try:
            workflow = load_workflow_yaml_text(yaml_text)
        except Exception:
            workflow = None
        if workflow is not None and workflow.metadata.id != workflow_id:
            raise ValueError(
                f"Draft workflow id mismatch: expected {workflow_id}, got {workflow.metadata.id}"
            )
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO workflow_drafts (workflow_id, yaml_text, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(workflow_id) DO UPDATE SET
                  yaml_text = excluded.yaml_text,
                  updated_at = excluded.updated_at
                """,
                (workflow_id, yaml_text, now, now),
            )
            row = connection.execute(
                "SELECT * FROM workflow_drafts WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
        return _workflow_draft_from_row(row)

    def get_latest_workflow_definition(
        self,
        workflow_id: str,
    ) -> WorkflowDefinitionRecord | None:
        definitions = self.list_workflow_definitions(workflow_id=workflow_id, limit=200)
        if not definitions:
            return None
        return max(definitions, key=lambda definition: _parse_version_sort_key(definition.version))

    def get_active_workflow_definition(self, workflow_id: str) -> WorkflowDefinitionRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM workflow_definitions
                WHERE id = ? AND is_active = 1
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (workflow_id,),
            ).fetchone()
        return _workflow_definition_from_row(row) if row else None

    def list_workflow_definitions(
        self,
        *,
        workflow_id: str | None = None,
        active_only: bool = False,
        limit: int = 100,
    ) -> list[WorkflowDefinitionRecord]:
        limit = max(1, min(limit, 200))
        clauses: list[str] = []
        parameters: list[Any] = []
        if workflow_id:
            clauses.append("id = ?")
            parameters.append(workflow_id)
        if active_only:
            clauses.append("is_active = 1")
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM workflow_definitions
                {where_clause}
                ORDER BY pinned DESC, category ASC, id ASC, version ASC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_workflow_definition_from_row(row) for row in rows]

    def delete_workflow_definition_family(self, workflow_id: str) -> None:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ?",
                (workflow_id,),
            ).fetchall()
            draft = connection.execute(
                "SELECT workflow_id FROM workflow_drafts WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
            if not rows and draft is None:
                raise WorkflowDefinitionNotFoundError(f"Workflow not found: {workflow_id}")
            definitions = [_workflow_definition_from_row(row) for row in rows]
            if any(definition.is_builtin for definition in definitions):
                raise WorkflowDefinitionDeleteForbiddenError(
                    f"Built-in workflow cannot be deleted: {workflow_id}"
                )
            connection.execute("DELETE FROM workflow_drafts WHERE workflow_id = ?", (workflow_id,))
            connection.execute("DELETE FROM workflow_definitions WHERE id = ?", (workflow_id,))

    def publish_workflow_draft(self, workflow_id: str) -> WorkflowDefinitionRecord:
        draft = self.get_workflow_draft(workflow_id)
        if draft is None:
            raise WorkflowDefinitionNotFoundError(f"Workflow draft not found: {workflow_id}")
        try:
            workflow = load_workflow_yaml_text(draft.yaml_text)
        except Exception as exc:
            raise ValueError(f"Invalid workflow draft: {exc}") from exc
        if workflow.metadata.id != workflow_id:
            raise ValueError(
                f"Draft workflow id mismatch: expected {workflow_id}, got {workflow.metadata.id}"
            )
        existing_definitions = self.list_workflow_definitions(workflow_id=workflow_id, limit=200)
        is_builtin = any(definition.is_builtin for definition in existing_definitions)
        try:
            definition = self.create_workflow_definition(
                draft.yaml_text,
                is_active=True,
                is_builtin=is_builtin,
            )
        except WorkflowDefinitionConflictError:
            existing_versions = [definition.version for definition in existing_definitions]
            bumped_workflow = workflow.model_copy(
                update={
                    "metadata": workflow.metadata.model_copy(
                        update={
                            "version": _next_workflow_version(
                                workflow.metadata.version,
                                existing_versions,
                            )
                        }
                    )
                }
            )
            definition = self.create_workflow_definition(
                workflow_normalized_json(bumped_workflow),
                is_active=True,
                is_builtin=is_builtin,
            )
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                "DELETE FROM workflow_drafts WHERE workflow_id = ? AND yaml_text = ?",
                (workflow_id, draft.yaml_text),
            )
        return definition

    def activate_workflow_definition(
        self,
        workflow_id: str,
        version: str | int,
    ) -> WorkflowDefinitionRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            existing = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, str(version)),
            ).fetchone()
            if not existing:
                return None
            self._activate_workflow_definition_in_connection(
                connection,
                workflow_id,
                str(version),
                now,
            )
            row = connection.execute(
                "SELECT * FROM workflow_definitions WHERE id = ? AND version = ?",
                (workflow_id, str(version)),
            ).fetchone()
        return _workflow_definition_from_row(row)

    def _resolve_workflow_definition_in_connection(
        self,
        connection: sqlite3.Connection,
        workflow_id: str | None,
        workflow_version: str | int | None,
    ) -> WorkflowDefinitionRecord:
        resolved_workflow_id = workflow_id or DEFAULT_WORKFLOW_DEFINITION_ID
        if workflow_version is None:
            row = connection.execute(
                """
                SELECT * FROM workflow_definitions
                WHERE id = ? AND is_active = 1
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (resolved_workflow_id,),
            ).fetchone()
        else:
            row = connection.execute(
                """
                SELECT * FROM workflow_definitions
                WHERE id = ? AND version = ?
                """,
                (resolved_workflow_id, str(workflow_version)),
            ).fetchone()
        if row is None:
            if workflow_version is None:
                raise WorkflowDefinitionNotFoundError(
                    f"Active workflow definition not found: {resolved_workflow_id}"
                )
            raise WorkflowDefinitionNotFoundError(
                f"Workflow definition not found: {resolved_workflow_id}@{workflow_version}"
            )
        return _workflow_definition_from_row(row)

    def _create_task_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        title: str,
        description: str,
        project_id: str,
        workflow_id: str | None = None,
        workflow_version: str | int | None = None,
        pipeline_steps: list[dict[str, Any]] | None = None,
        max_pipeline_steps: int = 8,
    ) -> TaskRecord:
        if pipeline_steps is not None and (workflow_id is not None or workflow_version is not None):
            raise ValueError("Task cannot specify both workflow and pipeline")

        resolved_pipeline_steps: list[tuple[int, str, str, WorkflowDefinitionRecord, dict[str, Any]]] = []
        workflow_definition: WorkflowDefinitionRecord | None = None
        if pipeline_steps is not None:
            if not 1 <= len(pipeline_steps) <= max_pipeline_steps:
                raise ValueError(
                    f"Pipeline tasks require between 1 and {max_pipeline_steps} workflow steps"
                )
            for index, step in enumerate(pipeline_steps, start=1):
                step_workflow_id = str(step.get("workflow_id") or "").strip()
                if not step_workflow_id and step.get("workflow_definition") is None:
                    raise ValueError(f"Pipeline step {index} requires workflow_id")
                step_key = str(step.get("step_key") or f"workflow_{index}").strip()
                step_name = str(step.get("step_name") or f"Workflow {index}").strip()
                definition = step.get("workflow_definition")
                if definition is None:
                    definition = self._resolve_workflow_definition_in_connection(
                        connection,
                        step_workflow_id,
                        step.get("workflow_version"),
                    )
                resolved_pipeline_steps.append((index, step_key, step_name, definition, step))
        else:
            workflow_definition = self._resolve_workflow_definition_in_connection(
                connection,
                workflow_id,
                workflow_version,
            )

        task_id = str(uuid4())
        now = current_timestamp()
        event_payload: dict[str, Any] = {"title": title, "project_id": project_id}
        if resolved_pipeline_steps:
            connection.execute(
                """
                INSERT INTO tasks (
                  id,
                  project_id,
                  title,
                  description,
                  status,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    project_id,
                    title,
                    description,
                    TASK_STATUS_CREATED,
                    now,
                    now,
                ),
            )
            event_payload["execution_mode"] = "pipeline"
            event_payload["pipeline_steps"] = [
                {
                    "step_order": step_order,
                    "step_key": step_key,
                    "step_name": step_name,
                    "workflow_id": definition.id,
                    "workflow_version": definition.version,
                    "workflow_sha256": definition.sha256,
                    "plan_step_id": step.get("plan_step_id"),
                    "needs": step.get("needs") or [],
                }
                for step_order, step_key, step_name, definition, step in resolved_pipeline_steps
            ]
            for step_order, step_key, step_name, definition, step in resolved_pipeline_steps:
                connection.execute(
                    """
                    INSERT INTO task_pipeline_steps (
                      id,
                      task_id,
                      step_order,
                      step_key,
                      step_name,
                      workflow_id,
                      workflow_version,
                      workflow_sha256,
                      plan_step_id,
                      instructions,
                      expected_output,
                      needs_json,
                      metadata_json,
                      created_at,
                      updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        task_id,
                        step_order,
                        step_key,
                        step_name,
                        definition.id,
                        definition.version,
                        definition.sha256,
                        step.get("plan_step_id"),
                        step.get("instructions"),
                        step.get("expected_output"),
                        _json_dumps_any(step.get("needs") or []),
                        _json_dumps(step.get("metadata")),
                        now,
                        now,
                    ),
                )
        else:
            assert workflow_definition is not None
            connection.execute(
                """
                INSERT INTO tasks (
                  id,
                  project_id,
                  title,
                  description,
                  status,
                  workflow_definition_id,
                  workflow_definition_version,
                  workflow_definition_sha256,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    project_id,
                    title,
                    description,
                    TASK_STATUS_CREATED,
                    workflow_definition.id,
                    workflow_definition.version,
                    workflow_definition.sha256,
                    now,
                    now,
                ),
            )
        self._append_event_in_connection(
            connection,
            task_id,
            "TASK_CREATED",
            "Task created",
            event_payload,
        )
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row)

    def create_task(
        self,
        title: str,
        description: str,
        project_id: str | None = None,
        workflow_id: str | None = None,
        workflow_version: str | int | None = None,
        pipeline_steps: list[dict[str, Any]] | None = None,
    ) -> TaskRecord:
        if project_id is None:
            project_id = self.ensure_default_project().id
        elif self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        self.ensure_builtin_workflow_definitions()
        with open_connection(self.sqlite_path) as connection:
            return self._create_task_in_connection(
                connection,
                title=title,
                description=description,
                project_id=project_id,
                workflow_id=workflow_id,
                workflow_version=workflow_version,
                pipeline_steps=pipeline_steps,
                max_pipeline_steps=8,
            )

    def get_task(self, task_id: str) -> TaskRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def delete_task(self, task_id: str) -> None:
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                raise TaskNotFoundError("Task not found")
            task = _task_from_row(row)
            if (
                task.status != TASK_STATUS_CREATED
                or task.workflow_id is not None
                or task.workflow_run_id is not None
            ):
                raise TaskDeleteConflictError(
                    "Only CREATED tasks with no workflow execution can be deleted"
                )
            workflow_run = connection.execute(
                "SELECT 1 FROM workflow_runs WHERE task_id = ? LIMIT 1",
                (task_id,),
            ).fetchone()
            if workflow_run is not None:
                raise TaskDeleteConflictError(
                    "Only CREATED tasks with no workflow execution can be deleted"
                )
            connection.execute(
                "UPDATE automation_decisions SET task_id = NULL WHERE task_id = ?",
                (task_id,),
            )
            connection.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    def list_task_pipeline_steps(self, task_id: str) -> list[TaskPipelineStepRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM task_pipeline_steps
                WHERE task_id = ?
                ORDER BY step_order ASC
                """,
                (task_id,),
            ).fetchall()
        return [_task_pipeline_step_from_row(row) for row in rows]

    def get_task_pipeline_step(
        self,
        task_id: str,
        step_order: int,
    ) -> TaskPipelineStepRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM task_pipeline_steps
                WHERE task_id = ? AND step_order = ?
                """,
                (task_id, step_order),
            ).fetchone()
        return _task_pipeline_step_from_row(row) if row else None

    def is_pipeline_task(self, task_id: str) -> bool:
        return bool(self.list_task_pipeline_steps(task_id))

    def get_task_execution_context(self, task_id: str) -> TaskExecutionContext | None:
        task = self.get_task(task_id)
        if task is None:
            return None
        if task.project_id is None:
            raise ValueError(f"Task has no project_id: {task_id}")
        project = self.get_project(task.project_id)
        if project is None:
            raise ValueError(f"Project not found: {task.project_id}")
        return TaskExecutionContext(task=task, project=project)

    def list_tasks(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        work_item_id: str | None = None,
        limit: int = 50,
    ) -> list[TaskRecord]:
        limit = max(1, min(limit, 200))
        clauses: list[str] = []
        parameters: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if status:
            clauses.append("status = ?")
            parameters.append(status)
        if work_item_id:
            clauses.append(
                """
                EXISTS (
                  SELECT 1 FROM work_item_task_links AS link
                  WHERE link.task_id = tasks.id AND link.work_item_id = ?
                )
                """
            )
            parameters.append(work_item_id)

        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM tasks
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_task_from_row(row) for row in rows]

    @staticmethod
    def _work_package_id_from_materialization_key(materialization_key: str | None) -> str | None:
        if not materialization_key or ":package:" not in materialization_key:
            return None
        return materialization_key.split(":package:", 1)[1].rsplit(":", 1)[0]

    @staticmethod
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

    def task_parallel_statuses(self, task_ids: list[str]) -> dict[str, TaskParallelStatusRecord]:
        task_ids = list(dict.fromkeys(task_id for task_id in task_ids if task_id))
        if not task_ids:
            return {}
        package_link_types = {"work_package_task", "integration_task", "verification_task", "repair_task"}
        placeholders = ", ".join("?" for _ in task_ids)
        with open_connection(self.sqlite_path) as connection:
            link_rows = connection.execute(
                f"""
                SELECT * FROM work_item_task_links
                WHERE task_id IN ({placeholders})
                ORDER BY created_at ASC, id ASC
                """,
                tuple(task_ids),
            ).fetchall()
            links = [_work_item_task_link_from_row(row) for row in link_rows]
            if not links:
                return {}
            plan_ids = list(dict.fromkeys(link.plan_id for link in links))
            plan_placeholders = ", ".join("?" for _ in plan_ids)
            package_rows = connection.execute(
                f"""
                SELECT * FROM work_item_execution_packages
                WHERE plan_id IN ({plan_placeholders})
                ORDER BY wave_id ASC, package_id ASC
                """,
                tuple(plan_ids),
            ).fetchall()
            task_rows = connection.execute(
                f"""
                SELECT id, status FROM tasks
                WHERE id IN ({placeholders})
                """,
                tuple(task_ids),
            ).fetchall()
            plan_rows = connection.execute(
                f"""
                SELECT id, work_item_id, raw_plan_json FROM work_item_plans
                WHERE id IN ({plan_placeholders})
                """,
                tuple(plan_ids),
            ).fetchall()
        packages = [_work_item_execution_package_from_row(row) for row in package_rows]
        task_status_by_id = {row["id"]: row["status"] for row in task_rows}
        visible_executions: dict[tuple[str, str], WorkItemPlanExecutionRunRecord] = {}
        for row in plan_rows:
            raw_plan = _decode_json(row["raw_plan_json"]) or {}
            execution = _work_item_plan_execution_run_from_payload(row["work_item_id"], row["id"], raw_plan.get("executionRun"))
            if (
                execution is not None
                and execution.mode == WORK_ITEM_PLAN_EXECUTION_MODE_SERVICE_SCHEDULER
                and execution.selected_task_ids
                and execution.status in (WORK_ITEM_PLAN_EXECUTION_ACTIVE_STATUSES | WORK_ITEM_PLAN_EXECUTION_TERMINAL_STATUSES)
            ):
                visible_executions[(execution.work_item_id, execution.plan_id)] = execution
        packages_by_key = {
            (package.work_item_id, package.plan_id, package.package_id): package
            for package in packages
        }
        packages_by_task = {
            package.materialized_task_id: package
            for package in packages
            if package.materialized_task_id
        }
        lane_sizes: dict[tuple[str, str | None, str | None], int] = {}
        for package in packages:
            execution_hints = package.isolation_hints.get("executionPlan") if isinstance(package.isolation_hints, dict) else None
            parallel_group = execution_hints.get("parallelGroup") if isinstance(execution_hints, dict) else None
            key = (package.plan_id, package.wave_id, parallel_group)
            lane_sizes[key] = lane_sizes.get(key, 0) + 1

        selected_links: dict[str, WorkItemTaskLinkRecord] = {}
        for link in links:
            current = selected_links.get(link.task_id)
            if current is None:
                selected_links[link.task_id] = link
                continue
            current_is_package = current.link_type in package_link_types
            link_is_package = link.link_type in package_link_types
            if link_is_package and not current_is_package:
                selected_links[link.task_id] = link

        statuses: dict[str, TaskParallelStatusRecord] = {}
        for task_id, link in selected_links.items():
            package_id = self._work_package_id_from_materialization_key(link.materialization_key)
            package = None
            if package_id:
                package = packages_by_key.get((link.work_item_id, link.plan_id, package_id))
            if package is None:
                package = packages_by_task.get(task_id)
                if package is not None:
                    package_id = package.package_id
            if package is None:
                continue
            execution_hints = package.isolation_hints.get("executionPlan") if isinstance(package.isolation_hints, dict) else None
            parallel_group = execution_hints.get("parallelGroup") if isinstance(execution_hints, dict) else None
            lane_size = lane_sizes.get((package.plan_id, package.wave_id, parallel_group), 1)
            normalized_group = str(parallel_group or "").lower()
            execution = visible_executions.get((link.work_item_id, link.plan_id))
            blocked_detail: dict[str, Any] | None = None
            included_in_execution = False
            execution_run_identifier: str | None = None
            execution_status: str | None = None
            execution_attempt: int | None = None
            ready: bool | None = None
            if execution is not None and task_id in set(execution.selected_task_ids):
                included_in_execution = True
                execution_run_identifier = _execution_run_id(execution)
                execution_status = execution.status
                execution_attempt = execution.attempt
                blocked_detail_by_task_id = {
                    str(detail.get("taskId")): detail
                    for detail in execution.blocked_task_details
                    if isinstance(detail.get("taskId"), str)
                }
                blocked_detail = blocked_detail_by_task_id.get(task_id)
                if blocked_detail is not None:
                    ready = False
                elif task_status_by_id.get(task_id) == TASK_STATUS_CREATED:
                    ready = True
            statuses[task_id] = TaskParallelStatusRecord(
                work_item_id=link.work_item_id,
                plan_id=link.plan_id,
                work_package_id=package_id,
                package_title=package.title,
                wave_id=package.wave_id,
                parallel_group=parallel_group,
                role=package.role or self._role_from_link_type(link.link_type),
                lane_size=lane_size,
                is_parallel_candidate=lane_size > 1 and normalized_group not in {"", "ungrouped", "unassigned"},
                included_in_execution=included_in_execution,
                execution_run_id=execution_run_identifier,
                execution_status=execution_status,
                execution_attempt=execution_attempt,
                ready=ready,
                blocked_reason=(str(blocked_detail.get("reason")) if blocked_detail and blocked_detail.get("reason") else None),
                waiting_for_task_ids=_string_list(blocked_detail.get("upstreamTaskIds")) if blocked_detail else None,
                gate_stages=_string_list(blocked_detail.get("gateStages")) if blocked_detail else None,
                resource_key=(str(blocked_detail.get("resourceKey")) if blocked_detail and blocked_detail.get("resourceKey") else None),
                conflicting_task_id=(
                    str(blocked_detail.get("conflictingTaskId"))
                    if blocked_detail and blocked_detail.get("conflictingTaskId")
                    else None
                ),
                conflict_reason=(
                    str(blocked_detail.get("conflictReason"))
                    if blocked_detail and blocked_detail.get("conflictReason")
                    else None
                ),
                parallelization_hint=(
                    str(blocked_detail.get("parallelizationHint"))
                    if blocked_detail and blocked_detail.get("parallelizationHint")
                    else None
                ),
            )
        return statuses

    def create_backlog_item(
        self,
        *,
        project_id: str,
        title: str,
        description: str,
        source_type: str,
        source_id: str | None = None,
        rule_id: str | None = None,
        window_start: str | None = None,
        priority: int = 0,
        risk_level: str = "LOW",
        idempotency_key: str | None = None,
    ) -> BacklogItemRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        backlog_id = str(uuid4())
        normalized_source_id = source_id or backlog_id
        key = idempotency_key or _default_backlog_idempotency_key(
            project_id=project_id,
            source_type=source_type,
            source_id=normalized_source_id,
            rule_id=rule_id,
            window_start=window_start,
        )
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO backlog_items (
                  id,
                  project_id,
                  title,
                  description,
                  source_type,
                  source_id,
                  rule_id,
                  window_start,
                  idempotency_key,
                  status,
                  priority,
                  risk_level,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                  updated_at = backlog_items.updated_at
                """,
                (
                    backlog_id,
                    project_id,
                    title,
                    description,
                    source_type,
                    normalized_source_id,
                    rule_id,
                    window_start,
                    key,
                    BACKLOG_STATUS_PENDING,
                    priority,
                    risk_level,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM backlog_items WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
        return _backlog_item_from_row(row)

    def get_backlog_item(self, backlog_item_id: str) -> BacklogItemRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM backlog_items WHERE id = ?",
                (backlog_item_id,),
            ).fetchone()
        return _backlog_item_from_row(row) if row else None

    def list_backlog_items(
        self,
        *,
        project_id: str,
        status: str | None = None,
        limit: int = 50,
    ) -> list[BacklogItemRecord]:
        limit = max(1, min(limit, 200))
        clauses = ["project_id = ?"]
        parameters: list[Any] = [project_id]
        if status:
            clauses.append("status = ?")
            parameters.append(status)
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM backlog_items
                WHERE {' AND '.join(clauses)}
                ORDER BY priority DESC, created_at ASC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_backlog_item_from_row(row) for row in rows]

    def claim_next_backlog_item(
        self,
        *,
        project_id: str,
        claimed_by: str,
        lease_seconds: int = DEFAULT_BACKLOG_CLAIM_LEASE_SECONDS,
    ) -> BacklogItemRecord | None:
        now = current_timestamp()
        claim_expires_at = _add_seconds(now, max(1, lease_seconds))
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM backlog_items
                WHERE project_id = ?
                  AND (
                    status = ?
                    OR (status = ? AND (claim_expires_at IS NULL OR claim_expires_at <= ?))
                  )
                ORDER BY priority DESC, created_at ASC
                LIMIT 1
                """,
                (project_id, BACKLOG_STATUS_PENDING, BACKLOG_STATUS_CLAIMED, now),
            ).fetchone()
            if row is None:
                return None
            cursor = connection.execute(
                """
                UPDATE backlog_items
                SET status = ?,
                    claimed_at = ?,
                    claimed_by = ?,
                    claim_expires_at = ?,
                    claim_attempts = claim_attempts + 1,
                    updated_at = ?
                WHERE id = ?
                  AND (
                    status = ?
                    OR (status = ? AND (claim_expires_at IS NULL OR claim_expires_at <= ?))
                  )
                """,
                (
                    BACKLOG_STATUS_CLAIMED,
                    now,
                    claimed_by,
                    claim_expires_at,
                    now,
                    row["id"],
                    BACKLOG_STATUS_PENDING,
                    BACKLOG_STATUS_CLAIMED,
                    now,
                ),
            )
            if cursor.rowcount != 1:
                return None
            updated = connection.execute(
                "SELECT * FROM backlog_items WHERE id = ?",
                (row["id"],),
            ).fetchone()
        return _backlog_item_from_row(updated) if updated else None

    def reclaim_stale_backlog_claims(
        self,
        *,
        project_id: str | None = None,
        now: str | None = None,
        limit: int = 100,
    ) -> int:
        timestamp = now or current_timestamp()
        limit = max(1, min(limit, 500))
        clauses = [
            "status = ?",
            "task_id IS NULL",
            "claim_expires_at IS NOT NULL",
            "claim_expires_at <= ?",
        ]
        parameters: list[Any] = [BACKLOG_STATUS_CLAIMED, timestamp]
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                f"""
                SELECT id FROM backlog_items
                WHERE {' AND '.join(clauses)}
                ORDER BY claim_expires_at ASC, created_at ASC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
            if not rows:
                return 0
            ids = [row["id"] for row in rows]
            placeholders = ", ".join("?" for _ in ids)
            cursor = connection.execute(
                f"""
                UPDATE backlog_items
                SET status = ?,
                    claimed_at = NULL,
                    claimed_by = NULL,
                    claim_expires_at = NULL,
                    updated_at = ?
                WHERE id IN ({placeholders})
                """,
                (BACKLOG_STATUS_PENDING, timestamp, *ids),
            )
        return int(cursor.rowcount)

    def mark_backlog_item_queued(
        self,
        backlog_item_id: str,
        *,
        task_id: str,
        workflow_id: str | None,
        workflow_run_id: str | None = None,
    ) -> BacklogItemRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE backlog_items
                SET status = ?,
                    task_id = ?,
                    workflow_id = ?,
                    workflow_run_id = ?,
                    claim_expires_at = NULL,
                    updated_at = ?
                WHERE id = ? AND status NOT IN (?, ?, ?, ?, ?)
                """,
                (
                    BACKLOG_STATUS_QUEUED,
                    task_id,
                    workflow_id,
                    workflow_run_id,
                    now,
                    backlog_item_id,
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_FAILED,
                    BACKLOG_STATUS_CANCELLED,
                    BACKLOG_STATUS_DEAD_LETTER,
                    BACKLOG_STATUS_WAITING_FOR_APPROVAL,
                ),
            )
            row = connection.execute(
                "SELECT * FROM backlog_items WHERE id = ?",
                (backlog_item_id,),
            ).fetchone()
        return _backlog_item_from_row(row) if row else None

    def mark_backlog_item_running_for_task(self, task_id: str) -> BacklogItemRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE backlog_items
                SET status = ?, updated_at = ?
                WHERE task_id = ? AND status NOT IN (?, ?, ?, ?)
                """,
                (
                    BACKLOG_STATUS_RUNNING,
                    now,
                    task_id,
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_FAILED,
                    BACKLOG_STATUS_CANCELLED,
                    BACKLOG_STATUS_DEAD_LETTER,
                ),
            )
            row = connection.execute(
                "SELECT * FROM backlog_items WHERE task_id = ? ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        return _backlog_item_from_row(row) if row else None

    def complete_backlog_item_for_task(
        self,
        task_id: str,
        *,
        result_summary: str | None = None,
        workflow_run_id: str | None = None,
    ) -> BacklogItemRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE backlog_items
                SET status = ?,
                    result_summary = COALESCE(?, result_summary),
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    updated_at = ?
                WHERE task_id = ? AND status NOT IN (?, ?, ?, ?)
                """,
                (
                    BACKLOG_STATUS_SUCCEEDED,
                    result_summary,
                    workflow_run_id,
                    now,
                    task_id,
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_FAILED,
                    BACKLOG_STATUS_CANCELLED,
                    BACKLOG_STATUS_DEAD_LETTER,
                ),
            )
            row = connection.execute(
                "SELECT * FROM backlog_items WHERE task_id = ? ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        return _backlog_item_from_row(row) if row else None

    def fail_backlog_item_for_task(
        self,
        task_id: str,
        *,
        reason: str,
        error: dict[str, Any] | None = None,
        workflow_run_id: str | None = None,
        status: str = BACKLOG_STATUS_FAILED,
    ) -> BacklogItemRecord | None:
        now = current_timestamp()
        error_payload = error or {"reason": reason}
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE backlog_items
                SET status = ?,
                    result_summary = COALESCE(result_summary, ?),
                    error_json = COALESCE(?, error_json),
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    claim_expires_at = NULL,
                    updated_at = ?
                WHERE task_id = ? AND status NOT IN (?, ?, ?)
                """,
                (
                    status,
                    reason,
                    _json_dumps(error_payload),
                    workflow_run_id,
                    now,
                    task_id,
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_CANCELLED,
                    BACKLOG_STATUS_DEAD_LETTER,
                ),
            )
            row = connection.execute(
                "SELECT * FROM backlog_items WHERE task_id = ? ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        return _backlog_item_from_row(row) if row else None

    def fail_backlog_item(
        self,
        backlog_item_id: str,
        *,
        reason: str,
        error: dict[str, Any] | None = None,
    ) -> BacklogItemRecord | None:
        return self.mark_backlog_item_status(
            backlog_item_id,
            status=BACKLOG_STATUS_FAILED,
            reason=reason,
            error=error,
        )

    def mark_backlog_item_status(
        self,
        backlog_item_id: str,
        *,
        status: str,
        reason: str | None = None,
        error: dict[str, Any] | None = None,
    ) -> BacklogItemRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE backlog_items
                SET status = ?,
                    result_summary = COALESCE(?, result_summary),
                    error_json = COALESCE(?, error_json),
                    claim_expires_at = CASE WHEN ? != ? THEN NULL ELSE claim_expires_at END,
                    updated_at = ?
                WHERE id = ? AND status NOT IN (?, ?)
                """,
                (
                    status,
                    reason,
                    _json_dumps(error or ({"reason": reason} if reason else None)),
                    status,
                    BACKLOG_STATUS_CLAIMED,
                    now,
                    backlog_item_id,
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_DEAD_LETTER,
                ),
            )
            row = connection.execute(
                "SELECT * FROM backlog_items WHERE id = ?",
                (backlog_item_id,),
            ).fetchone()
        return _backlog_item_from_row(row) if row else None

    def create_automation_rule(
        self,
        *,
        project_id: str,
        name: str,
        source_type: str,
        enabled: bool = True,
        default_priority: int = 0,
        default_risk_level: str = "LOW",
        payload: dict[str, Any] | None = None,
        mode: str = AUTOMATION_MODE_PROPOSE_ONLY,
        paused_until: str | None = None,
        pause_reason: str | None = None,
        cooldown_until: str | None = None,
        policy: dict[str, Any] | None = None,
    ) -> ProjectAutomationRuleRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        if mode not in AUTOMATION_RULE_MODES:
            raise ValueError(f"Unsupported automation rule mode: {mode}")
        rule_id = str(uuid4())
        now = current_timestamp()
        paused_at = now if paused_until or pause_reason else None
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO project_automation_rules (
                  id,
                  project_id,
                  name,
                  source_type,
                  enabled,
                  default_priority,
                  default_risk_level,
                  payload_json,
                  mode,
                  paused_at,
                  paused_until,
                  pause_reason,
                  cooldown_until,
                  policy_json,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule_id,
                    project_id,
                    name,
                    source_type,
                    1 if enabled else 0,
                    default_priority,
                    default_risk_level,
                    _json_dumps(payload),
                    mode,
                    paused_at,
                    paused_until,
                    pause_reason,
                    cooldown_until,
                    _bounded_json_dumps(policy),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_automation_rules WHERE id = ?",
                (rule_id,),
            ).fetchone()
        return _automation_rule_from_row(row)

    def get_automation_rule(self, rule_id: str) -> ProjectAutomationRuleRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_automation_rules WHERE id = ?",
                (rule_id,),
            ).fetchone()
        return _automation_rule_from_row(row) if row else None

    def update_automation_rule(
        self,
        rule_id: str,
        *,
        enabled: bool | None = None,
        mode: str | None = None,
        paused_until: str | None = None,
        pause_reason: str | None = None,
        cooldown_until: str | None = None,
        policy: dict[str, Any] | None = None,
        clear_pause: bool = False,
        clear_cooldown: bool = False,
    ) -> ProjectAutomationRuleRecord | None:
        if mode is not None and mode not in AUTOMATION_RULE_MODES:
            raise ValueError(f"Unsupported automation rule mode: {mode}")
        now = current_timestamp()
        paused_at = now if (paused_until is not None or pause_reason is not None) and not clear_pause else None
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE project_automation_rules
                SET enabled = COALESCE(?, enabled),
                    mode = COALESCE(?, mode),
                    paused_at = CASE WHEN ? THEN NULL ELSE COALESCE(?, paused_at) END,
                    paused_until = CASE WHEN ? THEN NULL ELSE COALESCE(?, paused_until) END,
                    pause_reason = CASE WHEN ? THEN NULL ELSE COALESCE(?, pause_reason) END,
                    cooldown_until = CASE WHEN ? THEN NULL ELSE COALESCE(?, cooldown_until) END,
                    policy_json = COALESCE(?, policy_json),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    1 if enabled is True else 0 if enabled is False else None,
                    mode,
                    1 if clear_pause else 0,
                    paused_at,
                    1 if clear_pause else 0,
                    paused_until,
                    1 if clear_pause else 0,
                    pause_reason,
                    1 if clear_cooldown else 0,
                    cooldown_until,
                    _bounded_json_dumps(policy) if policy is not None else None,
                    now,
                    rule_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_automation_rules WHERE id = ?",
                (rule_id,),
            ).fetchone()
        return _automation_rule_from_row(row) if row else None

    def list_backlog_items_for_policy(
        self,
        *,
        project_id: str,
        backlog_item_ids: list[str] | None = None,
        rule_id: str | None = None,
        limit: int = 50,
    ) -> list[BacklogItemRecord]:
        limit = max(1, min(limit, 200))
        clauses = ["project_id = ?", "status = ?"]
        parameters: list[Any] = [project_id, BACKLOG_STATUS_PENDING]
        if rule_id is not None:
            clauses.append("rule_id = ?")
            parameters.append(rule_id)
        if backlog_item_ids:
            placeholders = ", ".join("?" for _ in backlog_item_ids)
            clauses.append(f"id IN ({placeholders})")
            parameters.extend(backlog_item_ids)
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM backlog_items
                WHERE {' AND '.join(clauses)}
                ORDER BY priority DESC, created_at ASC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_backlog_item_from_row(row) for row in rows]

    def record_automation_decision(
        self,
        *,
        project_id: str,
        candidate_id: str,
        mode: str,
        decision: str,
        would_run: bool,
        risk_level: str,
        idempotency_key: str,
        project_agent_id: str | None = None,
        project_agent_run_id: str | None = None,
        rule_id: str | None = None,
        backlog_item_id: str | None = None,
        risk_reasons: list[Any] | None = None,
        matched_allowlist: list[Any] | dict[str, Any] | None = None,
        matched_denylist: list[Any] | dict[str, Any] | None = None,
        budget_snapshot: dict[str, Any] | None = None,
        concurrency_snapshot: dict[str, Any] | None = None,
        storm_snapshot: dict[str, Any] | None = None,
        cooldown_snapshot: dict[str, Any] | None = None,
        trace: dict[str, Any] | None = None,
    ) -> AutomationDecisionRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        decision_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO automation_decisions (
                  id,
                  project_id,
                  project_agent_id,
                  project_agent_run_id,
                  rule_id,
                  backlog_item_id,
                  candidate_id,
                  mode,
                  decision,
                  would_run,
                  risk_level,
                  risk_reasons_json,
                  matched_allowlist_json,
                  matched_denylist_json,
                  budget_snapshot_json,
                  concurrency_snapshot_json,
                  storm_snapshot_json,
                  cooldown_snapshot_json,
                  trace_json,
                  idempotency_key,
                  created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO NOTHING
                """,
                (
                    decision_id,
                    project_id,
                    project_agent_id,
                    project_agent_run_id,
                    rule_id,
                    backlog_item_id,
                    candidate_id,
                    mode,
                    decision,
                    1 if would_run else 0,
                    risk_level,
                    _bounded_json_dumps(risk_reasons),
                    _bounded_json_dumps(matched_allowlist),
                    _bounded_json_dumps(matched_denylist),
                    _bounded_json_dumps(budget_snapshot),
                    _bounded_json_dumps(concurrency_snapshot),
                    _bounded_json_dumps(storm_snapshot),
                    _bounded_json_dumps(cooldown_snapshot),
                    _bounded_json_dumps(trace),
                    idempotency_key,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM automation_decisions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return _automation_decision_from_row(row)

    def mark_automation_decision_execution_started(
        self,
        automation_decision_id: str,
        *,
        task_id: str,
        workflow_id: str,
        branch_name: str | None = None,
        artifacts_summary: dict[str, Any] | None = None,
        usage_snapshot: dict[str, Any] | None = None,
    ) -> AutomationDecisionRecord | None:
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE automation_decisions
                SET execution_status = COALESCE(execution_status, ?),
                    task_id = COALESCE(task_id, ?),
                    workflow_id = COALESCE(workflow_id, ?),
                    branch_name = COALESCE(branch_name, ?),
                    artifacts_summary_json = COALESCE(?, artifacts_summary_json),
                    usage_snapshot_json = COALESCE(?, usage_snapshot_json)
                WHERE id = ?
                """,
                (
                    AUTOMATION_EXECUTION_STARTED,
                    task_id,
                    workflow_id,
                    branch_name,
                    _bounded_json_dumps(artifacts_summary),
                    _bounded_json_dumps(usage_snapshot),
                    automation_decision_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM automation_decisions WHERE id = ?",
                (automation_decision_id,),
            ).fetchone()
        return _automation_decision_from_row(row) if row else None

    def complete_automation_decision_execution(
        self,
        automation_decision_id: str,
        *,
        execution_status: str,
        workflow_run_id: str | None = None,
        pull_request_url: str | None = None,
        pull_request_number: str | None = None,
        verification_summary: dict[str, Any] | None = None,
        artifacts_summary: dict[str, Any] | None = None,
        usage_snapshot: dict[str, Any] | None = None,
        execution_error: dict[str, Any] | None = None,
    ) -> AutomationDecisionRecord | None:
        if execution_status not in AUTOMATION_EXECUTION_STATUSES:
            raise ValueError(f"Unsupported automation execution status: {execution_status}")
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE automation_decisions
                SET execution_status = ?,
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    pull_request_url = COALESCE(?, pull_request_url),
                    pull_request_number = COALESCE(?, pull_request_number),
                    verification_summary_json = COALESCE(?, verification_summary_json),
                    artifacts_summary_json = COALESCE(?, artifacts_summary_json),
                    usage_snapshot_json = COALESCE(?, usage_snapshot_json),
                    execution_error_json = COALESCE(?, execution_error_json),
                    completed_at = COALESCE(completed_at, ?)
                WHERE id = ?
                """,
                (
                    execution_status,
                    workflow_run_id,
                    pull_request_url,
                    pull_request_number,
                    _bounded_json_dumps(verification_summary),
                    _bounded_json_dumps(artifacts_summary),
                    _bounded_json_dumps(usage_snapshot),
                    _bounded_json_dumps(execution_error),
                    now,
                    automation_decision_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM automation_decisions WHERE id = ?",
                (automation_decision_id,),
            ).fetchone()
        return _automation_decision_from_row(row) if row else None

    def list_automation_decisions(
        self,
        *,
        project_id: str | None = None,
        project_agent_run_id: str | None = None,
        backlog_item_id: str | None = None,
        rule_id: str | None = None,
        mode: str | None = None,
        decision: str | None = None,
        would_run: bool | None = None,
        execution_status: str | None = None,
        limit: int = 50,
    ) -> list[AutomationDecisionRecord]:
        limit = max(1, min(limit, 200))
        clauses: list[str] = []
        parameters: list[Any] = []
        for column, value in (
            ("project_id", project_id),
            ("project_agent_run_id", project_agent_run_id),
            ("backlog_item_id", backlog_item_id),
            ("rule_id", rule_id),
            ("mode", mode),
            ("decision", decision),
            ("execution_status", execution_status),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(value)
        if would_run is not None:
            clauses.append("would_run = ?")
            parameters.append(1 if would_run else 0)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM automation_decisions
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (*parameters, limit),
            ).fetchall()
        return [_automation_decision_from_row(row) for row in rows]

    def count_automation_decisions(
        self,
        *,
        project_id: str,
        mode: str | None = None,
        decision: str | None = None,
        would_run: bool | None = None,
        since: str | None = None,
        rule_id: str | None = None,
        execution_status: str | None = None,
    ) -> int:
        clauses = ["project_id = ?"]
        parameters: list[Any] = [project_id]
        for column, value in (("mode", mode), ("decision", decision), ("rule_id", rule_id), ("execution_status", execution_status)):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(value)
        if would_run is not None:
            clauses.append("would_run = ?")
            parameters.append(1 if would_run else 0)
        if since is not None:
            clauses.append("created_at >= ?")
            parameters.append(since)
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM automation_decisions WHERE {' AND '.join(clauses)}",
                tuple(parameters),
            ).fetchone()
        return int(row["count"])

    def create_scheduler_firing(
        self,
        *,
        project_id: str,
        rule_id: str | None,
        trigger_type: str,
        window_start: str,
        idempotency_key: str | None = None,
    ) -> SchedulerFiringRecord:
        if self.get_project(project_id) is None:
            raise ValueError(f"Project not found: {project_id}")
        key = idempotency_key or _default_scheduler_firing_idempotency_key(
            project_id=project_id,
            rule_id=rule_id,
            trigger_type=trigger_type,
            window_start=window_start,
        )
        firing_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO scheduler_firings (
                  id,
                  project_id,
                  rule_id,
                  trigger_type,
                  window_start,
                  idempotency_key,
                  status,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                  updated_at = scheduler_firings.updated_at
                """,
                (
                    firing_id,
                    project_id,
                    rule_id,
                    trigger_type,
                    window_start,
                    key,
                    SCHEDULER_FIRING_RUNNING,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM scheduler_firings WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
        return _scheduler_firing_from_row(row)

    def get_scheduler_firing(self, firing_id: str) -> SchedulerFiringRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM scheduler_firings WHERE id = ?",
                (firing_id,),
            ).fetchone()
        return _scheduler_firing_from_row(row) if row else None

    def update_scheduler_firing(
        self,
        firing_id: str,
        *,
        status: str,
        backlog_item_id: str | None = None,
        task_id: str | None = None,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        error: dict[str, Any] | None = None,
        completed: bool = False,
    ) -> SchedulerFiringRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE scheduler_firings
                SET status = ?,
                    backlog_item_id = COALESCE(?, backlog_item_id),
                    task_id = COALESCE(?, task_id),
                    workflow_id = COALESCE(?, workflow_id),
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    error_json = COALESCE(?, error_json),
                    completed_at = COALESCE(?, completed_at),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    backlog_item_id,
                    task_id,
                    workflow_id,
                    workflow_run_id,
                    _json_dumps(error),
                    now if completed else None,
                    now,
                    firing_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM scheduler_firings WHERE id = ?",
                (firing_id,),
            ).fetchone()
        return _scheduler_firing_from_row(row) if row else None

    def update_scheduler_firing_for_backlog_item(
        self,
        backlog_item_id: str,
        *,
        task_id: str | None = None,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        error: dict[str, Any] | None = None,
    ) -> SchedulerFiringRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE scheduler_firings
                SET task_id = COALESCE(?, task_id),
                    workflow_id = COALESCE(?, workflow_id),
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    error_json = COALESCE(?, error_json),
                    updated_at = ?
                WHERE backlog_item_id = ?
                """,
                (
                    task_id,
                    workflow_id,
                    workflow_run_id,
                    _json_dumps(error),
                    now,
                    backlog_item_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM scheduler_firings WHERE backlog_item_id = ? ORDER BY created_at DESC LIMIT 1",
                (backlog_item_id,),
            ).fetchone()
        return _scheduler_firing_from_row(row) if row else None

    def update_task_status(self, task_id: str, status: str) -> TaskRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE tasks
                SET status = ?, updated_at = ?
                WHERE id = ?
                  AND (
                    status = ?
                    OR status NOT IN (?, ?, ?)
                  )
                """,
                (
                    status,
                    now,
                    task_id,
                    status,
                    TASK_STATUS_SUCCEEDED,
                    TASK_STATUS_CANCELLED,
                    TASK_STATUS_DEAD_LETTER,
                ),
            )
            self._recalculate_work_item_statuses_for_task_in_connection(
                connection,
                task_id,
                now=now,
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def set_workflow_metadata(
        self,
        task_id: str,
        *,
        workflow_id: str,
        workflow_run_id: str | None = None,
        status: str = TASK_STATUS_QUEUED,
    ) -> TaskRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE tasks
                SET workflow_id = ?, workflow_run_id = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (workflow_id, workflow_run_id, status, now, task_id),
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def get_workflow_start_outbox(self, task_id: str) -> WorkflowStartOutboxRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM workflow_start_outbox WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return _workflow_start_outbox_from_row(row) if row else None

    def claim_workflow_start_outbox(
        self,
        *,
        claimed_by: str,
        stale_before: str | None = None,
        lock_seconds: int = DEFAULT_WORKFLOW_START_OUTBOX_LOCK_SECONDS,
    ) -> WorkflowStartOutboxRecord | None:
        now = current_timestamp()
        stale_cutoff = stale_before or _add_seconds(now, -max(1, lock_seconds))
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM workflow_start_outbox
                WHERE status = ?
                  OR (status = ? AND attempt_count < ?)
                  OR (status = ? AND (locked_at IS NULL OR locked_at <= ?))
                ORDER BY updated_at ASC
                LIMIT 1
                """,
                (
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_FAILED,
                    DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS,
                    WORKFLOW_START_OUTBOX_STARTING,
                    stale_cutoff,
                ),
            ).fetchone()
            if row is None:
                return None
            cursor = connection.execute(
                """
                UPDATE workflow_start_outbox
                SET status = ?,
                    locked_at = ?,
                    locked_by = ?,
                    attempt_count = attempt_count + 1,
                    updated_at = ?
                WHERE id = ?
                  AND (
                    status = ?
                    OR (status = ? AND attempt_count < ?)
                    OR (status = ? AND (locked_at IS NULL OR locked_at <= ?))
                  )
                """,
                (
                    WORKFLOW_START_OUTBOX_STARTING,
                    now,
                    claimed_by,
                    now,
                    row["id"],
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_FAILED,
                    DEFAULT_WORKFLOW_START_OUTBOX_MAX_ATTEMPTS,
                    WORKFLOW_START_OUTBOX_STARTING,
                    stale_cutoff,
                ),
            )
            if cursor.rowcount != 1:
                return None
            updated = connection.execute(
                "SELECT * FROM workflow_start_outbox WHERE id = ?",
                (row["id"],),
            ).fetchone()
        return _workflow_start_outbox_from_row(updated) if updated else None

    def list_reconcilable_workflow_starts(self, *, limit: int = 100) -> list[WorkflowStartOutboxRecord]:
        limit = max(1, min(limit, 500))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM workflow_start_outbox
                WHERE status IN (?, ?, ?)
                ORDER BY updated_at ASC
                LIMIT ?
                """,
                (
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_STARTING,
                    WORKFLOW_START_OUTBOX_FAILED,
                    limit,
                ),
            ).fetchall()
        return [_workflow_start_outbox_from_row(row) for row in rows]

    def ack_workflow_start_outbox(
        self,
        *,
        task_id: str,
        workflow_id: str,
        workflow_run_id: str | None,
    ) -> TaskRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE tasks
                SET workflow_id = ?,
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    status = CASE
                      WHEN status IN (?, ?, ?, ?) THEN status
                      ELSE ?
                    END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    workflow_id,
                    workflow_run_id,
                    TASK_STATUS_SUCCEEDED,
                    TASK_STATUS_RUNNING,
                    TASK_STATUS_CANCELLED,
                    TASK_STATUS_DEAD_LETTER,
                    TASK_STATUS_QUEUED,
                    now,
                    task_id,
                ),
            )
            connection.execute(
                """
                UPDATE workflow_runs
                SET temporal_workflow_id = ?,
                    temporal_run_id = COALESCE(?, temporal_run_id),
                    status = CASE WHEN status IN (?, ?) THEN status ELSE ? END,
                    updated_at = ?
                WHERE task_id = ?
                  AND status NOT IN (?, ?, ?, ?)
                """,
                (
                    workflow_id,
                    workflow_run_id,
                    WORKFLOW_RUN_SUCCEEDED,
                    WORKFLOW_RUN_FAILED,
                    WORKFLOW_RUN_QUEUED,
                    now,
                    task_id,
                    WORKFLOW_RUN_SUCCEEDED,
                    WORKFLOW_RUN_FAILED,
                    WORKFLOW_RUN_CANCELLED,
                    WORKFLOW_RUN_DEAD_LETTER,
                ),
            )
            connection.execute(
                """
                UPDATE workflow_start_outbox
                SET status = ?,
                    temporal_run_id = COALESCE(?, temporal_run_id),
                    locked_at = NULL,
                    locked_by = NULL,
                    last_error_json = NULL,
                    updated_at = ?
                WHERE task_id = ?
                """,
                (WORKFLOW_START_OUTBOX_ACKED, workflow_run_id, now, task_id),
            )
            connection.execute(
                """
                UPDATE backlog_items
                SET status = CASE
                      WHEN status IN (?, ?, ?, ?) THEN status
                      ELSE ?
                    END,
                    workflow_id = COALESCE(?, workflow_id),
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    result_summary = CASE
                      WHEN status IN (?, ?) THEN NULL
                      ELSE result_summary
                    END,
                    error_json = CASE
                      WHEN status IN (?, ?) THEN NULL
                      ELSE error_json
                    END,
                    claim_expires_at = NULL,
                    updated_at = ?
                WHERE task_id = ?
                """,
                (
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_RUNNING,
                    BACKLOG_STATUS_CANCELLED,
                    BACKLOG_STATUS_DEAD_LETTER,
                    BACKLOG_STATUS_QUEUED,
                    workflow_id,
                    workflow_run_id,
                    BACKLOG_STATUS_RETRY_LATER,
                    BACKLOG_STATUS_FAILED,
                    BACKLOG_STATUS_RETRY_LATER,
                    BACKLOG_STATUS_FAILED,
                    now,
                    task_id,
                ),
            )
            self._append_event_in_connection(
                connection,
                task_id,
                "WORKFLOW_STARTED",
                "Temporal workflow started",
                {"workflow_id": workflow_id, "workflow_run_id": workflow_run_id},
                idempotency_key=f"workflow-started:{task_id}:{workflow_id}",
            )
            self._recalculate_work_item_statuses_for_task_in_connection(
                connection,
                task_id,
                now=now,
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def cancel_task(
        self,
        task_id: str,
        *,
        reason: str = "cancelled by api",
        temporal_status: str | None = None,
        source: str = "api",
    ) -> TaskRecord | None:
        now = current_timestamp()
        error_payload: dict[str, Any] = {"reason": reason, "source": source}
        if temporal_status:
            error_payload["temporal_status"] = temporal_status
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            task_row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if task_row is None:
                return None
            task = _task_from_row(task_row)
            if task.status == TASK_STATUS_CANCELLED:
                return task
            if task.status not in TASK_CANCELLABLE_STATUSES:
                return task

            latest_workflow_run = connection.execute(
                """
                SELECT * FROM workflow_runs
                WHERE task_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (task_id,),
            ).fetchone()
            latest_workflow_run_id = latest_workflow_run["id"] if latest_workflow_run else None
            workflow_id = task.workflow_id or (latest_workflow_run["temporal_workflow_id"] if latest_workflow_run else None)
            workflow_run_id = task.workflow_run_id or (latest_workflow_run["temporal_run_id"] if latest_workflow_run else None)

            connection.execute(
                """
                UPDATE tasks
                SET status = ?,
                    workflow_id = COALESCE(?, workflow_id),
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    updated_at = ?
                WHERE id = ?
                  AND status NOT IN (?, ?, ?)
                """,
                (
                    TASK_STATUS_CANCELLED,
                    workflow_id,
                    workflow_run_id,
                    now,
                    task_id,
                    TASK_STATUS_SUCCEEDED,
                    TASK_STATUS_CANCELLED,
                    TASK_STATUS_DEAD_LETTER,
                ),
            )
            if latest_workflow_run_id is not None:
                connection.execute(
                    """
                    UPDATE workflow_runs
                    SET status = ?,
                        error_json = COALESCE(?, error_json),
                        completed_at = COALESCE(completed_at, ?),
                        updated_at = ?
                    WHERE id = ?
                      AND status NOT IN (?, ?, ?, ?)
                    """,
                    (
                        WORKFLOW_RUN_CANCELLED,
                        _json_dumps(error_payload),
                        now,
                        now,
                        latest_workflow_run_id,
                        WORKFLOW_RUN_SUCCEEDED,
                        WORKFLOW_RUN_FAILED,
                        WORKFLOW_RUN_CANCELLED,
                        WORKFLOW_RUN_DEAD_LETTER,
                    ),
                )
            connection.execute(
                """
                UPDATE workflow_start_outbox
                SET status = ?,
                    locked_at = NULL,
                    locked_by = NULL,
                    last_error_json = ?,
                    updated_at = ?
                WHERE task_id = ?
                  AND status IN (?, ?, ?)
                """,
                (
                    WORKFLOW_START_OUTBOX_ACKED,
                    _json_dumps(error_payload),
                    now,
                    task_id,
                    WORKFLOW_START_OUTBOX_PENDING,
                    WORKFLOW_START_OUTBOX_STARTING,
                    WORKFLOW_START_OUTBOX_FAILED,
                ),
            )
            connection.execute(
                """
                UPDATE backlog_items
                SET status = ?,
                    result_summary = COALESCE(result_summary, ?),
                    error_json = COALESCE(?, error_json),
                    workflow_id = COALESCE(?, workflow_id),
                    workflow_run_id = COALESCE(?, workflow_run_id),
                    claim_expires_at = NULL,
                    updated_at = ?
                WHERE task_id = ?
                  AND status NOT IN (?, ?, ?)
                """,
                (
                    BACKLOG_STATUS_CANCELLED,
                    reason,
                    _json_dumps(error_payload),
                    workflow_id,
                    workflow_run_id or latest_workflow_run_id,
                    now,
                    task_id,
                    BACKLOG_STATUS_SUCCEEDED,
                    BACKLOG_STATUS_CANCELLED,
                    BACKLOG_STATUS_DEAD_LETTER,
                ),
            )
            resource_lock_metadata = _bounded_json_dumps({"release_reason": reason, "source": source})
            connection.execute(
                """
                UPDATE resource_locks
                SET status = ?,
                    released_at = ?,
                    metadata_json = ?
                WHERE task_id = ?
                  AND status = ?
                """,
                (RESOURCE_LOCK_RELEASED, now, resource_lock_metadata, task_id, RESOURCE_LOCK_ACTIVE),
            )
            self._append_event_in_connection(
                connection,
                task_id,
                "TASK_CANCELLED",
                "Task workflow cancelled",
                {"reason": reason, "source": source, "workflow_id": workflow_id, "workflow_run_id": workflow_run_id},
                idempotency_key=f"task-cancelled:{task_id}",
            )
            self._recalculate_work_item_statuses_for_task_in_connection(
                connection,
                task_id,
                now=now,
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def cancel_workflow_run(
        self,
        workflow_run_id: str,
        error: dict[str, Any] | None = None,
    ) -> WorkflowRunRecord | None:
        return self._update_workflow_run(
            workflow_run_id,
            status=WORKFLOW_RUN_CANCELLED,
            error=error,
            completed_at=current_timestamp(),
        )

    def fail_workflow_start_outbox(
        self,
        *,
        task_id: str,
        reason: str,
        error: dict[str, Any] | None = None,
        retry_later: bool = True,
    ) -> TaskRecord | None:
        now = current_timestamp()
        task_status = TASK_STATUS_RETRY_LATER if retry_later else TASK_STATUS_FAILED
        workflow_status = WORKFLOW_RUN_RETRY_LATER if retry_later else WORKFLOW_RUN_FAILED
        error_payload = error or {"reason": reason}
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (task_status, now, task_id),
            )
            connection.execute(
                """
                UPDATE workflow_runs
                SET status = ?, error_json = ?, updated_at = ?
                WHERE task_id = ? AND status NOT IN (?, ?, ?, ?)
                """,
                (
                    workflow_status,
                    _json_dumps(error_payload),
                    now,
                    task_id,
                    WORKFLOW_RUN_SUCCEEDED,
                    WORKFLOW_RUN_FAILED,
                    WORKFLOW_RUN_CANCELLED,
                    WORKFLOW_RUN_DEAD_LETTER,
                ),
            )
            connection.execute(
                """
                UPDATE workflow_start_outbox
                SET status = ?,
                    locked_at = NULL,
                    locked_by = NULL,
                    last_error_json = ?,
                    updated_at = ?
                WHERE task_id = ?
                """,
                (WORKFLOW_START_OUTBOX_FAILED, _json_dumps(error_payload), now, task_id),
            )
            self._append_event_in_connection(
                connection,
                task_id,
                "WORKFLOW_START_FAILED",
                "Temporal workflow start failed",
                {"reason": reason, "retry_later": retry_later},
                idempotency_key=f"workflow-start-failed:{task_id}:{'retry' if retry_later else 'final'}",
            )
            self._recalculate_work_item_statuses_for_task_in_connection(
                connection,
                task_id,
                now=now,
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def prepare_work_item_plan_child_task_start(
        self,
        *,
        work_item_id: str,
        plan_id: str,
        task_id: str,
        workflow_id: str,
    ) -> TaskRecord | None:
        task = self.get_task(task_id)
        if task is None:
            return None
        if not self.is_pipeline_task(task_id):
            task = self.ensure_task_workflow_definition(task_id)
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            link = connection.execute(
                """
                SELECT id FROM work_item_task_links
                WHERE work_item_id = ? AND plan_id = ? AND task_id = ?
                LIMIT 1
                """,
                (work_item_id, plan_id, task_id),
            ).fetchone()
            if link is None:
                return None
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            current = _task_from_row(row)
            if current.workflow_id is not None and current.workflow_id != workflow_id:
                return None
            if current.status in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING, TASK_STATUS_SUCCEEDED} and current.workflow_id == workflow_id:
                return current
            if current.status not in STARTABLE_STATUSES:
                return None
            if self._unsatisfied_task_dependencies_in_connection(connection, task_id):
                return None
            connection.execute(
                """
                UPDATE tasks
                SET workflow_id = ?, workflow_run_id = NULL, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (workflow_id, TASK_STATUS_QUEUED, now, task_id),
            )
            pipeline_step = connection.execute(
                "SELECT id FROM task_pipeline_steps WHERE task_id = ? LIMIT 1",
                (task_id,),
            ).fetchone()
            if pipeline_step is None:
                latest_run = connection.execute(
                    """
                    SELECT * FROM workflow_runs
                    WHERE task_id = ?
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (task_id,),
                ).fetchone()
                if latest_run and latest_run["status"] not in {WORKFLOW_RUN_SUCCEEDED, WORKFLOW_RUN_FAILED}:
                    connection.execute(
                        """
                        UPDATE workflow_runs
                        SET temporal_workflow_id = ?, status = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (workflow_id, WORKFLOW_RUN_QUEUED, now, latest_run["id"]),
                    )
                else:
                    prepared_task = connection.execute(
                        "SELECT * FROM tasks WHERE id = ?",
                        (task_id,),
                    ).fetchone()
                    connection.execute(
                        """
                        INSERT INTO workflow_runs (
                          id,
                          task_id,
                          workflow_id,
                          workflow_version,
                          workflow_sha256,
                          temporal_workflow_id,
                          status,
                          input_json,
                          created_at,
                          updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid4()),
                            task_id,
                            prepared_task["workflow_definition_id"],
                            prepared_task["workflow_definition_version"],
                            prepared_task["workflow_definition_sha256"],
                            workflow_id,
                            WORKFLOW_RUN_QUEUED,
                            _json_dumps(
                                {
                                    "title": prepared_task["title"],
                                    "description": prepared_task["description"],
                                    "project_id": prepared_task["project_id"],
                                    "work_item_id": work_item_id,
                                    "plan_id": plan_id,
                                }
                            ),
                            now,
                            now,
                        ),
                    )
            self._append_event_in_connection(
                connection,
                task_id,
                "WORK_ITEM_PLAN_CHILD_START_PREPARED",
                "Work item plan child workflow start prepared",
                {"work_item_id": work_item_id, "plan_id": plan_id, "workflow_id": workflow_id},
                idempotency_key=f"work-item-plan-child-prepared:{plan_id}:{task_id}:{workflow_id}",
            )
            self._recalculate_work_item_status_for_plan_in_connection(
                connection,
                work_item_id,
                plan_id,
                now=now,
            )
            updated = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(updated) if updated else None

    def prepare_task_start(
        self,
        task_id: str,
        *,
        workflow_id: str,
        task_queue: str = "default",
    ) -> TaskRecord | None:
        task = self.get_task(task_id)
        if task is None:
            return None
        if not self.is_pipeline_task(task_id):
            task = self.ensure_task_workflow_definition(task_id)
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            current = _task_from_row(row)
            if current.status not in STARTABLE_STATUSES:
                return None
            if current.workflow_id is not None and current.workflow_id != workflow_id:
                return None
            connection.execute(
                """
                UPDATE tasks
                SET workflow_id = ?, workflow_run_id = NULL, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (workflow_id, TASK_STATUS_QUEUED, now, task_id),
            )
            pipeline_step = connection.execute(
                "SELECT id FROM task_pipeline_steps WHERE task_id = ? LIMIT 1",
                (task_id,),
            ).fetchone()
            if pipeline_step is None:
                latest_run = connection.execute(
                    """
                    SELECT * FROM workflow_runs
                    WHERE task_id = ?
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (task_id,),
                ).fetchone()
                if latest_run and latest_run["status"] not in {WORKFLOW_RUN_SUCCEEDED, WORKFLOW_RUN_FAILED}:
                    connection.execute(
                        """
                        UPDATE workflow_runs
                        SET temporal_workflow_id = ?, status = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (workflow_id, WORKFLOW_RUN_QUEUED, now, latest_run["id"]),
                    )
                else:
                    prepared_task = connection.execute(
                        "SELECT * FROM tasks WHERE id = ?",
                        (task_id,),
                    ).fetchone()
                    connection.execute(
                        """
                        INSERT INTO workflow_runs (
                          id,
                          task_id,
                          workflow_id,
                          workflow_version,
                          workflow_sha256,
                          temporal_workflow_id,
                          status,
                          input_json,
                          created_at,
                          updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid4()),
                            task_id,
                            prepared_task["workflow_definition_id"],
                            prepared_task["workflow_definition_version"],
                            prepared_task["workflow_definition_sha256"],
                            workflow_id,
                            WORKFLOW_RUN_QUEUED,
                            _json_dumps(
                                {
                                    "title": prepared_task["title"],
                                    "description": prepared_task["description"],
                                    "project_id": prepared_task["project_id"],
                                }
                            ),
                            now,
                            now,
                        ),
                    )
            connection.execute(
                """
                INSERT INTO workflow_start_outbox (
                  id,
                  task_id,
                  workflow_id,
                  task_queue,
                  status,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                  workflow_id = excluded.workflow_id,
                  task_queue = excluded.task_queue,
                  status = CASE
                    WHEN workflow_start_outbox.status = ? THEN workflow_start_outbox.status
                    ELSE excluded.status
                  END,
                  updated_at = excluded.updated_at
                """,
                (
                    str(uuid4()),
                    task_id,
                    workflow_id,
                    task_queue,
                    WORKFLOW_START_OUTBOX_PENDING,
                    now,
                    now,
                    WORKFLOW_START_OUTBOX_ACKED,
                ),
            )
            self._append_event_in_connection(
                connection,
                task_id,
                "WORKFLOW_START_REQUESTED",
                "Temporal workflow start requested",
                {"workflow_id": workflow_id},
                idempotency_key=f"workflow-start-requested:{task_id}:{workflow_id}",
            )
            updated = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(updated) if updated else None

    def mark_task_start_failed(
        self,
        task_id: str,
        *,
        reason: str,
        status: str = TASK_STATUS_FAILED,
    ) -> TaskRecord | None:
        now = current_timestamp()
        workflow_status = WORKFLOW_RUN_RETRY_LATER if status == TASK_STATUS_RETRY_LATER else WORKFLOW_RUN_FAILED
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, task_id),
            )
            workflow_run = connection.execute(
                """
                SELECT * FROM workflow_runs
                WHERE task_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (task_id,),
            ).fetchone()
            if workflow_run and workflow_run["status"] != WORKFLOW_RUN_FAILED:
                connection.execute(
                    """
                    UPDATE workflow_runs
                    SET status = ?, error_json = ?, completed_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        workflow_status,
                        _json_dumps({"reason": reason}),
                        now,
                        now,
                        workflow_run["id"],
                    ),
                )
            connection.execute(
                """
                UPDATE workflow_start_outbox
                SET status = ?, last_error_json = ?, locked_at = NULL, locked_by = NULL, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    WORKFLOW_START_OUTBOX_FAILED,
                    _json_dumps({"reason": reason}),
                    now,
                    task_id,
                ),
            )
            self._append_event_in_connection(
                connection,
                task_id,
                "WORKFLOW_START_FAILED",
                "Temporal workflow start failed",
                {"reason": reason},
                idempotency_key=f"workflow-start-failed:{task_id}:{status}",
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row) if row else None

    def ensure_task_workflow_definition(self, task_id: str) -> TaskRecord:
        task = self.get_task(task_id)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")
        if (
            task.workflow_definition_id
            and task.workflow_definition_version
            and task.workflow_definition_sha256
        ):
            return task
        workflow_definition = self._resolve_workflow_definition(None, None)
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE tasks
                SET workflow_definition_id = ?,
                    workflow_definition_version = ?,
                    workflow_definition_sha256 = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    workflow_definition.id,
                    workflow_definition.version,
                    workflow_definition.sha256,
                    now,
                    task_id,
                ),
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task_from_row(row)

    def create_workflow_run(
        self,
        *,
        task_id: str,
        temporal_workflow_id: str | None = None,
        temporal_run_id: str | None = None,
        input: dict[str, Any] | None = None,
        status: str = WORKFLOW_RUN_QUEUED,
    ) -> WorkflowRunRecord:
        task = self.ensure_task_workflow_definition(task_id)
        if not (
            task.workflow_definition_id
            and task.workflow_definition_version
            and task.workflow_definition_sha256
        ):
            raise ValueError(f"Task has no workflow definition: {task_id}")
        run_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO workflow_runs (
                  id,
                  task_id,
                  workflow_id,
                  workflow_version,
                  workflow_sha256,
                  temporal_workflow_id,
                  temporal_run_id,
                  status,
                  input_json,
                  started_at,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    task_id,
                    task.workflow_definition_id,
                    task.workflow_definition_version,
                    task.workflow_definition_sha256,
                    temporal_workflow_id,
                    temporal_run_id,
                    status,
                    _json_dumps(input),
                    now if status == WORKFLOW_RUN_RUNNING else None,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        return _workflow_run_from_row(row)

    def get_workflow_run(self, workflow_run_id: str) -> WorkflowRunRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE id = ?",
                (workflow_run_id,),
            ).fetchone()
        return _workflow_run_from_row(row) if row else None

    def get_latest_workflow_run_for_task(self, task_id: str) -> WorkflowRunRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM workflow_runs
                WHERE task_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (task_id,),
            ).fetchone()
        return _workflow_run_from_row(row) if row else None

    def list_active_temporal_workflow_runs(self, *, limit: int = 100) -> list[WorkflowRunRecord]:
        limit = max(1, min(limit, 200))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM workflow_runs
                WHERE temporal_workflow_id IS NOT NULL
                  AND status IN (?, ?)
                ORDER BY updated_at ASC
                LIMIT ?
                """,
                (WORKFLOW_RUN_QUEUED, WORKFLOW_RUN_RUNNING, limit),
            ).fetchall()
        return [_workflow_run_from_row(row) for row in rows]

    def list_workflow_runs_for_task(self, task_id: str) -> list[WorkflowRunRecord]:
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM workflow_runs
                WHERE task_id = ?
                ORDER BY
                  CASE WHEN pipeline_step_order IS NULL THEN 1 ELSE 0 END,
                  pipeline_step_order ASC,
                  created_at ASC,
                  rowid ASC
                """,
                (task_id,),
            ).fetchall()
        return [_workflow_run_from_row(row) for row in rows]

    def get_workflow_run_for_task_step(
        self,
        task_id: str,
        step_order: int,
        *,
        temporal_workflow_id: str | None = None,
        temporal_run_id: str | None = None,
    ) -> WorkflowRunRecord | None:
        clauses = ["task_id = ?", "pipeline_step_order = ?"]
        params: list[Any] = [task_id, step_order]
        if temporal_workflow_id is not None:
            clauses.append("temporal_workflow_id = ?")
            params.append(temporal_workflow_id)
        if temporal_run_id is not None:
            clauses.append("temporal_run_id = ?")
            params.append(temporal_run_id)
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                f"""
                SELECT * FROM workflow_runs
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        return _workflow_run_from_row(row) if row else None

    def create_workflow_run_for_task_step(
        self,
        *,
        task_id: str,
        step_order: int,
        temporal_workflow_id: str | None = None,
        temporal_run_id: str | None = None,
        input: dict[str, Any] | None = None,
        status: str = WORKFLOW_RUN_QUEUED,
    ) -> WorkflowRunRecord:
        step = self.get_task_pipeline_step(task_id, step_order)
        if step is None:
            raise ValueError(f"Pipeline step not found: {task_id}#{step_order}")
        existing = None
        if temporal_workflow_id or temporal_run_id:
            existing = self.get_workflow_run_for_task_step(
                task_id,
                step_order,
                temporal_workflow_id=temporal_workflow_id,
                temporal_run_id=temporal_run_id,
            )
        else:
            existing = self.get_workflow_run_for_task_step(task_id, step_order)
        if existing and existing.status not in WORKFLOW_RUN_TERMINAL_STATUSES:
            if temporal_workflow_id or temporal_run_id:
                return self.set_workflow_run_temporal_metadata(
                    existing.id,
                    temporal_workflow_id=temporal_workflow_id,
                    temporal_run_id=temporal_run_id,
                )
            return existing
        run_id = str(uuid4())
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO workflow_runs (
                  id,
                  task_id,
                  workflow_id,
                  workflow_version,
                  workflow_sha256,
                  temporal_workflow_id,
                  temporal_run_id,
                  status,
                  input_json,
                  pipeline_step_order,
                  pipeline_step_key,
                  pipeline_step_name,
                  started_at,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    task_id,
                    step.workflow_id,
                    step.workflow_version,
                    step.workflow_sha256,
                    temporal_workflow_id,
                    temporal_run_id,
                    status,
                    _json_dumps(input),
                    step.step_order,
                    step.step_key,
                    step.step_name,
                    now if status == WORKFLOW_RUN_RUNNING else None,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        return _workflow_run_from_row(row)

    def get_or_create_workflow_run_for_task(
        self,
        *,
        task_id: str,
        temporal_workflow_id: str | None = None,
        temporal_run_id: str | None = None,
        input: dict[str, Any] | None = None,
        status: str = WORKFLOW_RUN_QUEUED,
    ) -> WorkflowRunRecord:
        existing = self.get_latest_workflow_run_for_task(task_id)
        if existing and existing.status not in {WORKFLOW_RUN_SUCCEEDED, WORKFLOW_RUN_FAILED}:
            if temporal_workflow_id or temporal_run_id:
                return self.set_workflow_run_temporal_metadata(
                    existing.id,
                    temporal_workflow_id=temporal_workflow_id,
                    temporal_run_id=temporal_run_id,
                )
            return existing
        return self.create_workflow_run(
            task_id=task_id,
            temporal_workflow_id=temporal_workflow_id,
            temporal_run_id=temporal_run_id,
            input=input,
            status=status,
        )

    def set_workflow_run_temporal_metadata(
        self,
        workflow_run_id: str,
        *,
        temporal_workflow_id: str | None,
        temporal_run_id: str | None,
    ) -> WorkflowRunRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE workflow_runs
                SET temporal_workflow_id = COALESCE(?, temporal_workflow_id),
                    temporal_run_id = COALESCE(?, temporal_run_id),
                    updated_at = ?
                WHERE id = ?
                """,
                (temporal_workflow_id, temporal_run_id, now, workflow_run_id),
            )
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE id = ?",
                (workflow_run_id,),
            ).fetchone()
        return _workflow_run_from_row(row)

    def mark_workflow_run_running(self, workflow_run_id: str) -> WorkflowRunRecord | None:
        return self._update_workflow_run(
            workflow_run_id,
            status=WORKFLOW_RUN_RUNNING,
            started_at=current_timestamp(),
        )

    def complete_workflow_run(
        self,
        workflow_run_id: str,
        output: dict[str, Any] | None = None,
    ) -> WorkflowRunRecord | None:
        return self._update_workflow_run(
            workflow_run_id,
            status=WORKFLOW_RUN_SUCCEEDED,
            output=output,
            completed_at=current_timestamp(),
        )

    def mark_workflow_run_waiting_for_approval(
        self,
        workflow_run_id: str,
        output: dict[str, Any] | None = None,
    ) -> WorkflowRunRecord | None:
        return self._update_workflow_run(
            workflow_run_id,
            status=WORKFLOW_RUN_WAITING_FOR_APPROVAL,
            output=output,
        )

    def mark_workflow_run_needs_human(
        self,
        workflow_run_id: str,
        error: dict[str, Any] | None = None,
    ) -> WorkflowRunRecord | None:
        return self._update_workflow_run(
            workflow_run_id,
            status=WORKFLOW_RUN_NEEDS_HUMAN,
            error=error,
            completed_at=current_timestamp(),
        )

    def mark_workflow_run_blocked_by_resource_lock(
        self,
        workflow_run_id: str,
        error: dict[str, Any] | None = None,
    ) -> WorkflowRunRecord | None:
        return self._update_workflow_run(
            workflow_run_id,
            status=WORKFLOW_RUN_BLOCKED_BY_RESOURCE_LOCK,
            error=error,
            completed_at=current_timestamp(),
        )

    def fail_workflow_run(
        self,
        workflow_run_id: str,
        error: dict[str, Any] | None = None,
    ) -> WorkflowRunRecord | None:
        return self._update_workflow_run(
            workflow_run_id,
            status=WORKFLOW_RUN_FAILED,
            error=error,
            completed_at=current_timestamp(),
        )

    def start_workflow_node_run(
        self,
        *,
        workflow_run_id: str,
        node_id: str,
        node_type: str,
        config: dict[str, Any] | None = None,
        input: dict[str, Any] | None = None,
    ) -> WorkflowNodeRunRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            existing = connection.execute(
                """
                SELECT * FROM workflow_node_runs
                WHERE workflow_run_id = ? AND node_id = ? AND attempt = 1
                """,
                (workflow_run_id, node_id),
            ).fetchone()
            if existing:
                connection.execute(
                    """
                    UPDATE workflow_node_runs
                    SET status = CASE
                          WHEN status IN (?, ?) THEN status
                          ELSE ?
                        END,
                        started_at = COALESCE(started_at, ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        NODE_RUN_SUCCEEDED,
                        NODE_RUN_FAILED,
                        NODE_RUN_RUNNING,
                        now,
                        now,
                        existing["id"],
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM workflow_node_runs WHERE id = ?",
                    (existing["id"],),
                ).fetchone()
                return _workflow_node_run_from_row(row)

            node_run_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO workflow_node_runs (
                  id,
                  workflow_run_id,
                  node_id,
                  node_type,
                  status,
                  attempt,
                  config_json,
                  input_json,
                  started_at,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    node_run_id,
                    workflow_run_id,
                    node_id,
                    node_type,
                    NODE_RUN_RUNNING,
                    _json_dumps(config),
                    _json_dumps(input),
                    now,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM workflow_node_runs WHERE id = ?",
                (node_run_id,),
            ).fetchone()
        return _workflow_node_run_from_row(row)

    def complete_workflow_node_run(
        self,
        workflow_run_id: str,
        node_id: str,
        *,
        output: dict[str, Any] | None = None,
    ) -> WorkflowNodeRunRecord | None:
        return self._update_workflow_node_run(
            workflow_run_id,
            node_id,
            status=NODE_RUN_SUCCEEDED,
            output=output,
            completed_at=current_timestamp(),
        )

    def fail_workflow_node_run(
        self,
        workflow_run_id: str,
        node_id: str,
        *,
        error: dict[str, Any] | None = None,
    ) -> WorkflowNodeRunRecord | None:
        return self._update_workflow_node_run(
            workflow_run_id,
            node_id,
            status=NODE_RUN_FAILED,
            error=error,
            completed_at=current_timestamp(),
        )

    def fail_running_workflow_node_runs(
        self,
        workflow_run_id: str,
        *,
        error: dict[str, Any] | None = None,
    ) -> list[WorkflowNodeRunRecord]:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM workflow_node_runs
                WHERE workflow_run_id = ? AND status = ?
                ORDER BY created_at ASC, attempt ASC, rowid ASC
                """,
                (workflow_run_id, NODE_RUN_RUNNING),
            ).fetchall()
            if not rows:
                return []
            node_run_ids = [row["id"] for row in rows]
            placeholders = ", ".join("?" for _ in node_run_ids)
            connection.execute(
                f"""
                UPDATE workflow_node_runs
                SET status = ?,
                    error_json = COALESCE(error_json, ?),
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE id IN ({placeholders}) AND status = ?
                """,
                (
                    NODE_RUN_FAILED,
                    _json_dumps(error),
                    now,
                    now,
                    *node_run_ids,
                    NODE_RUN_RUNNING,
                ),
            )
            updated_rows = connection.execute(
                f"""
                SELECT * FROM workflow_node_runs
                WHERE id IN ({placeholders})
                ORDER BY created_at ASC, attempt ASC, rowid ASC
                """,
                tuple(node_run_ids),
            ).fetchall()
        return [_workflow_node_run_from_row(row) for row in updated_rows]

    def append_event(
        self,
        task_id: str,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> EventRecord:
        with open_connection(self.sqlite_path) as connection:
            event_id = self._append_event_in_connection(
                connection,
                task_id,
                event_type,
                message,
                payload,
                idempotency_key=idempotency_key,
            )
            row = connection.execute(
                "SELECT * FROM task_events WHERE id = ?",
                (event_id,),
            ).fetchone()
        return _event_from_row(row)

    def list_task_events_after(
        self,
        task_id: str,
        after_id: int,
        *,
        limit: int = 100,
    ) -> list[EventRecord]:
        bounded_limit = max(1, min(int(limit), 500))
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                """
                SELECT * FROM task_events
                WHERE task_id = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (task_id, after_id, bounded_limit),
            ).fetchall()
        return [_event_from_row(row) for row in rows]

    def list_artifacts_for_workflow_runs(self, workflow_run_ids: list[str]) -> list[ArtifactRecord]:
        if not workflow_run_ids:
            return []
        placeholders = ", ".join("?" for _ in workflow_run_ids)
        order_expression = "CASE workflow_run_id " + " ".join(
            f"WHEN ? THEN {index}" for index, _workflow_run_id in enumerate(workflow_run_ids)
        ) + " END"
        with open_connection(self.sqlite_path) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM artifacts
                WHERE workflow_run_id IN ({placeholders})
                ORDER BY {order_expression}, id ASC
                """,
                (*workflow_run_ids, *workflow_run_ids),
            ).fetchall()
        return [_artifact_from_row(row) for row in rows]

    def get_latest_artifact_for_task(
        self,
        task_id: str,
        artifact_type: str,
    ) -> ArtifactRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM artifacts
                WHERE task_id = ? AND type = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (task_id, artifact_type),
            ).fetchone()
        return _artifact_from_row(row) if row else None

    def create_artifact(
        self,
        task_id: str,
        artifact_type: str,
        name: str,
        payload: dict[str, Any],
        *,
        workflow_run_id: str | None = None,
        node_run_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> ArtifactRecord:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            if idempotency_key:
                existing = connection.execute(
                    "SELECT * FROM artifacts WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing:
                    return _artifact_from_row(existing)
            cursor = connection.execute(
                """
                INSERT INTO artifacts (
                  task_id,
                  type,
                  name,
                  payload_json,
                  workflow_run_id,
                  node_run_id,
                  idempotency_key,
                  created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    artifact_type,
                    name,
                    _bounded_json_dumps(payload) or "{}",
                    workflow_run_id,
                    node_run_id,
                    idempotency_key,
                    now,
                ),
            )
            artifact_id = int(cursor.lastrowid)
            event_payload: dict[str, Any] = {
                "artifact_id": artifact_id,
                "type": artifact_type,
                "name": name,
            }
            if workflow_run_id:
                event_payload["workflow_run_id"] = workflow_run_id
            if node_run_id:
                event_payload["node_run_id"] = node_run_id
            for key in ("schema_version", "stage", "stage_status", "node_id", "node_type"):
                if key in payload:
                    event_payload[key] = payload[key]
            self._append_event_in_connection(
                connection,
                task_id,
                "ARTIFACT_CREATED",
                f"Artifact created: {artifact_type}",
                event_payload,
                idempotency_key=f"artifact-created:{idempotency_key}" if idempotency_key else None,
            )
            row = connection.execute(
                "SELECT * FROM artifacts WHERE id = ?",
                (artifact_id,),
            ).fetchone()
        return _artifact_from_row(row)

    def get_task_detail(self, task_id: str) -> TaskDetail | None:
        with open_connection(self.sqlite_path) as connection:
            task_row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task_row:
                return None
            event_rows = connection.execute(
                "SELECT * FROM task_events WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            artifact_rows = connection.execute(
                "SELECT * FROM artifacts WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            pipeline_step_rows = connection.execute(
                """
                SELECT * FROM task_pipeline_steps
                WHERE task_id = ?
                ORDER BY step_order ASC
                """,
                (task_id,),
            ).fetchall()
            workflow_run_rows = connection.execute(
                """
                SELECT * FROM workflow_runs
                WHERE task_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (task_id,),
            ).fetchall()
            workflow_node_run_rows = connection.execute(
                """
                SELECT workflow_node_runs.*
                FROM workflow_node_runs
                JOIN workflow_runs ON workflow_runs.id = workflow_node_runs.workflow_run_id
                WHERE workflow_runs.task_id = ?
                ORDER BY
                  workflow_runs.created_at ASC,
                  workflow_runs.rowid ASC,
                  workflow_node_runs.created_at ASC,
                  workflow_node_runs.attempt ASC,
                  workflow_node_runs.rowid ASC
                """,
                (task_id,),
            ).fetchall()
        return TaskDetail(
            task=_task_from_row(task_row),
            events=[_event_from_row(row) for row in event_rows],
            artifacts=[_artifact_from_row(row) for row in artifact_rows],
            pipeline_steps=[_task_pipeline_step_from_row(row) for row in pipeline_step_rows],
            workflow_runs=[_workflow_run_from_row(row) for row in workflow_run_rows],
            workflow_node_runs=[
                _workflow_node_run_from_row(row) for row in workflow_node_run_rows
            ],
        )

    def record_runtime_component_heartbeat(
        self,
        name: str,
        *,
        status: str = RUNTIME_COMPONENT_OK,
        detail: dict[str, Any] | None = None,
        now: str | None = None,
    ) -> RuntimeComponentRecord:
        timestamp = now or current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                INSERT INTO runtime_components (
                  name,
                  status,
                  last_seen_at,
                  detail_json,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                  status = excluded.status,
                  last_seen_at = excluded.last_seen_at,
                  detail_json = excluded.detail_json,
                  updated_at = excluded.updated_at
                """,
                (
                    name,
                    status,
                    timestamp,
                    json.dumps(detail, ensure_ascii=False) if detail is not None else None,
                    timestamp,
                ),
            )
            row = connection.execute(
                "SELECT * FROM runtime_components WHERE name = ?",
                (name,),
            ).fetchone()
        return _runtime_component_from_row(row)

    def get_runtime_component(self, name: str) -> RuntimeComponentRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM runtime_components WHERE name = ?",
                (name,),
            ).fetchone()
        return _runtime_component_from_row(row) if row else None

    def get_runtime_component_health(
        self,
        name: str,
        *,
        stale_after_seconds: float,
        now: str | None = None,
    ) -> RuntimeComponentHealth:
        record = self.get_runtime_component(name)
        if record is None:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_UNAVAILABLE,
                detail="No worker heartbeat has been recorded",
            )

        current_time = _parse_timestamp(now or current_timestamp())
        last_seen_at = _parse_timestamp(record.last_seen_at)
        age_seconds = max(0.0, (current_time - last_seen_at).total_seconds())
        if record.status == RUNTIME_COMPONENT_FAILED:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_FAILED,
                detail="Worker reported a failure",
                last_seen_at=record.last_seen_at,
                age_seconds=age_seconds,
                reported_status=record.status,
                metadata=record.detail,
            )
        if record.status != RUNTIME_COMPONENT_OK:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_UNAVAILABLE,
                detail=f"Worker last reported {record.status}",
                last_seen_at=record.last_seen_at,
                age_seconds=age_seconds,
                reported_status=record.status,
                metadata=record.detail,
            )
        if age_seconds > stale_after_seconds:
            return RuntimeComponentHealth(
                name=name,
                status=RUNTIME_COMPONENT_STALE,
                detail="Worker heartbeat is stale",
                last_seen_at=record.last_seen_at,
                age_seconds=age_seconds,
                reported_status=record.status,
                metadata=record.detail,
            )
        return RuntimeComponentHealth(
            name=name,
            status=RUNTIME_COMPONENT_OK,
            detail="Worker heartbeat is fresh",
            last_seen_at=record.last_seen_at,
            age_seconds=age_seconds,
            reported_status=record.status,
            metadata=record.detail,
        )

    def _resolve_workflow_definition(
        self,
        workflow_id: str | None,
        workflow_version: str | int | None,
    ) -> WorkflowDefinitionRecord:
        self.ensure_builtin_workflow_definitions()
        resolved_workflow_id = workflow_id or DEFAULT_WORKFLOW_DEFINITION_ID
        if workflow_version is None:
            self.ensure_builtin_workflow_definitions()
            workflow_definition = self.get_active_workflow_definition(resolved_workflow_id)
        else:
            workflow_definition = self.get_workflow_definition(
                resolved_workflow_id,
                workflow_version,
            )
        if workflow_definition is None:
            if workflow_version is None:
                raise WorkflowDefinitionNotFoundError(
                    f"Active workflow definition not found: {resolved_workflow_id}"
                )
            raise WorkflowDefinitionNotFoundError(
                f"Workflow definition not found: {resolved_workflow_id}@{workflow_version}"
            )
        return workflow_definition

    def _activate_workflow_definition_in_connection(
        self,
        connection: Any,
        workflow_id: str,
        version: str,
        now: str,
    ) -> None:
        connection.execute(
            "UPDATE workflow_definitions SET is_active = 0, updated_at = ? WHERE id = ?",
            (now, workflow_id),
        )
        connection.execute(
            """
            UPDATE workflow_definitions
            SET is_active = 1, updated_at = ?
            WHERE id = ? AND version = ?
            """,
            (now, workflow_id, version),
        )

    def start_side_effect(
        self,
        *,
        workflow_run_id: str,
        node_id: str,
        side_effect_type: str,
        node_run_id: str | None = None,
        attempt: int = 1,
        input: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> SideEffectRecord:
        key = idempotency_key or ":".join(
            (workflow_run_id, node_id, str(attempt), side_effect_type)
        )
        input_sha256 = _stable_json_sha256(input)
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            existing = connection.execute(
                "SELECT * FROM side_effects WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
            if existing:
                existing_input_sha256 = existing["input_sha256"]
                if (
                    existing_input_sha256 is not None
                    and input_sha256 is not None
                    and existing_input_sha256 != input_sha256
                ):
                    raise ValueError(
                        "Side effect idempotency key reused with different input: "
                        f"{key}"
                    )
                if existing["status"] != SIDE_EFFECT_COMPLETED:
                    connection.execute(
                        """
                        UPDATE side_effects
                        SET status = ?,
                            node_run_id = COALESCE(?, node_run_id),
                            input_sha256 = COALESCE(input_sha256, ?),
                            error_json = NULL,
                            started_at = COALESCE(started_at, ?),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            SIDE_EFFECT_RUNNING,
                            node_run_id,
                            input_sha256,
                            now,
                            now,
                            existing["id"],
                        ),
                    )
                    existing = connection.execute(
                        "SELECT * FROM side_effects WHERE id = ?",
                        (existing["id"],),
                    ).fetchone()
                return _side_effect_from_row(existing)
            side_effect_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO side_effects (
                  id,
                  workflow_run_id,
                  node_id,
                  node_run_id,
                  attempt,
                  side_effect_type,
                  idempotency_key,
                  status,
                  input_sha256,
                  started_at,
                  created_at,
                  updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    side_effect_id,
                    workflow_run_id,
                    node_id,
                    node_run_id,
                    attempt,
                    side_effect_type,
                    key,
                    SIDE_EFFECT_RUNNING,
                    input_sha256,
                    now,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM side_effects WHERE id = ?",
                (side_effect_id,),
            ).fetchone()
        return _side_effect_from_row(row)

    def complete_side_effect(
        self,
        idempotency_key: str,
        *,
        result: dict[str, Any] | None = None,
        external_ref: str | None = None,
    ) -> SideEffectRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE side_effects
                SET status = ?,
                    result_json = COALESCE(?, result_json),
                    external_ref = COALESCE(?, external_ref),
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE idempotency_key = ?
                """,
                (SIDE_EFFECT_COMPLETED, _bounded_json_dumps(result), external_ref, now, now, idempotency_key),
            )
            row = connection.execute(
                "SELECT * FROM side_effects WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return _side_effect_from_row(row) if row else None

    def fail_side_effect(
        self,
        idempotency_key: str,
        *,
        error: dict[str, Any] | None = None,
    ) -> SideEffectRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE side_effects
                SET status = ?, error_json = ?, updated_at = ?
                WHERE idempotency_key = ? AND status != ?
                """,
                (SIDE_EFFECT_FAILED, _json_dumps(error), now, idempotency_key, SIDE_EFFECT_COMPLETED),
            )
            row = connection.execute(
                "SELECT * FROM side_effects WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return _side_effect_from_row(row) if row else None

    def get_completed_side_effect(self, idempotency_key: str) -> SideEffectRecord | None:
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                "SELECT * FROM side_effects WHERE idempotency_key = ? AND status = ?",
                (idempotency_key, SIDE_EFFECT_COMPLETED),
            ).fetchone()
        return _side_effect_from_row(row) if row else None

    def _update_workflow_run(
        self,
        workflow_run_id: str,
        *,
        status: str,
        output: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        started_at: str | None = None,
        completed_at: str | None = None,
    ) -> WorkflowRunRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            connection.execute(
                """
                UPDATE workflow_runs
                SET status = ?,
                    output_json = COALESCE(?, output_json),
                    error_json = COALESCE(?, error_json),
                    started_at = COALESCE(started_at, ?),
                    completed_at = COALESCE(?, completed_at),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    _bounded_json_dumps(output),
                    _json_dumps(error),
                    started_at,
                    completed_at,
                    now,
                    workflow_run_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE id = ?",
                (workflow_run_id,),
            ).fetchone()
        return _workflow_run_from_row(row) if row else None

    def _update_workflow_node_run(
        self,
        workflow_run_id: str,
        node_id: str,
        *,
        status: str,
        output: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        completed_at: str | None = None,
    ) -> WorkflowNodeRunRecord | None:
        now = current_timestamp()
        with open_connection(self.sqlite_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM workflow_node_runs
                WHERE workflow_run_id = ? AND node_id = ? AND attempt = 1
                """,
                (workflow_run_id, node_id),
            ).fetchone()
            if not row:
                return None
            if row["status"] in {NODE_RUN_SUCCEEDED, NODE_RUN_FAILED}:
                return _workflow_node_run_from_row(row)
            connection.execute(
                """
                UPDATE workflow_node_runs
                SET status = ?,
                    output_json = COALESCE(?, output_json),
                    error_json = COALESCE(?, error_json),
                    completed_at = COALESCE(?, completed_at),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    _bounded_json_dumps(output),
                    _json_dumps(error),
                    completed_at,
                    now,
                    row["id"],
                ),
            )
            updated = connection.execute(
                "SELECT * FROM workflow_node_runs WHERE id = ?",
                (row["id"],),
            ).fetchone()
        return _workflow_node_run_from_row(updated) if updated else None

    def _append_event_in_connection(
        self,
        connection: Any,
        task_id: str,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None,
        *,
        idempotency_key: str | None = None,
    ) -> int:
        if idempotency_key:
            existing = connection.execute(
                "SELECT id FROM task_events WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                return int(existing["id"])
        now = current_timestamp()
        cursor = connection.execute(
            """
            INSERT INTO task_events (
              task_id,
              type,
              message,
              payload_json,
              created_at,
              idempotency_key
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                event_type,
                message,
                _bounded_json_dumps(payload),
                now,
                idempotency_key,
            ),
        )
        return int(cursor.lastrowid)

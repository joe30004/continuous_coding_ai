from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from .predictions import AutomationPredictionBundle

RequirementSource = Literal["manual", "scheduler", "api", "agent"]
RequirementSize = Literal["XS", "S", "M", "L", "XL"]
PlanGenerationOutcome = Literal[
    "succeeded_agent",
    "succeeded_rule_only",
    "degraded_fallback",
    "degraded_rule_only",
]
AgentGenerationStatus = Literal[
    "succeeded",
    "not_requested",
    "timed_out",
    "unavailable",
    "invalid_output",
    "failed",
]
SemanticQualityStatus = Literal["passed", "failed", "unknown"]
ComplexityDimension = Literal[
    "clarity",
    "moduleImpact",
    "scopeSize",
    "stateRisk",
    "dependency",
    "verification",
    "deliverySpan",
]
DecompositionStrategy = Literal[
    "direct_task",
    "steps_only",
    "process_phase",
    "delivery_then_process_phase",
    "multi_delivery_phase",
    "clarification_first",
]
RiskLevel = Literal["low", "medium", "high"]
HumanGateStage = Literal[
    "before_plan_acceptance",
    "before_materialization",
    "before_execution",
    "before_external_side_effect",
]
ExecutionPlanStrategy = Literal["execution_plan"]
WorkPackageRole = Literal["spec", "contract", "implementation", "integration", "verification"]
WorkPackageIsolationMode = Literal["none", "branch_recommended", "worktree_recommended", "worktree_required"]
ParallelizationMode = Literal["conservative", "balanced", "maximize_safe"]
DependencyHardness = Literal["hard", "soft"]
ExecutionDependencyType = Literal[
    "finish_to_start",
    "conflict_serialization",
    "contract",
    "soft_order",
    "integration",
    "verification",
    "resource_serialization",
]
ConflictSeverity = Literal["info", "warning", "blocking"]

HUMAN_GATE_STAGES: tuple[HumanGateStage, ...] = (
    "before_plan_acceptance",
    "before_materialization",
    "before_execution",
    "before_external_side_effect",
)
REQUIREMENT_SIZES: tuple[RequirementSize, ...] = ("XS", "S", "M", "L", "XL")
COMPLEXITY_DIMENSIONS: tuple[ComplexityDimension, ...] = (
    "clarity",
    "moduleImpact",
    "scopeSize",
    "stateRisk",
    "dependency",
    "verification",
    "deliverySpan",
)
DECOMPOSITION_STRATEGIES: tuple[DecompositionStrategy, ...] = (
    "direct_task",
    "steps_only",
    "process_phase",
    "delivery_then_process_phase",
    "multi_delivery_phase",
    "clarification_first",
)
PROCESS_PHASE_NAMES = ("Analysis", "Design", "Implementation", "Verification")


@dataclass(frozen=True)
class RequirementInput:
    title: str
    id: str | None = None
    description: str = ""
    requester: str | None = None
    source: RequirementSource = "manual"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PlanningContext:
    available_context: list[str] = field(default_factory=list)
    affected_areas: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ComplexityPolicy:
    prefer_conservative_sizing: bool = True
    small_difference_threshold: int = 2
    large_difference_threshold: int = 3
    rule_weight: float = 0.5
    agent_weight: float = 0.5


@dataclass(frozen=True)
class PlanningPolicy:
    score_size_ranges: tuple[tuple[int, int | None, RequirementSize], ...]
    size_strategy_map: dict[RequirementSize, DecompositionStrategy]
    default_verification_strategy: tuple[str, ...] = ("Run targeted tests or manual verification.",)
    allow_normalizer_auto_fix: bool = True
    compress_small_task_threshold: int = 3
    requires_agent_sizes: tuple[RequirementSize, ...] = ("M", "L", "XL")
    human_review_sizes: tuple[RequirementSize, ...] = ("L", "XL")
    execution_plan_sizes: tuple[RequirementSize, ...] = ("S", "M", "L", "XL")
    enable_execution_plan_compiler: bool = True
    parallelization_mode: ParallelizationMode = "balanced"
    default_execution_plan_parallelism: tuple[tuple[RequirementSize, int], ...] = (("S", 2), ("M", 2), ("L", 4), ("XL", 6))
    complexity_policy: ComplexityPolicy = field(default_factory=ComplexityPolicy)


@dataclass(frozen=True)
class RequirementAnalysis:
    normalized_goal: str
    in_scope: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    unclear_points: list[str] = field(default_factory=list)
    acceptance_criteria: list[str] = field(default_factory=list)
    risk_signals: list[str] = field(default_factory=list)
    suggested_context_needs: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ComplexityAssessment:
    size: RequirementSize
    score: int
    dimension_scores: dict[ComplexityDimension, int]
    reasons: list[str] = field(default_factory=list)
    requires_agent: bool = False
    requires_human_review: bool = False
    confidence: float = 1.0


@dataclass(frozen=True)
class DeliveryPhaseDraft:
    id: str
    name: str
    order: int
    goal: str
    acceptance_criteria: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ProcessPhaseDraft:
    id: str
    name: str
    order: int
    goal: str
    delivery_phase_id: str | None = None


@dataclass(frozen=True)
class PlanStepDraft:
    id: str
    title: str
    description: str
    order: int
    expected_output: str
    acceptance_criteria: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    delivery_phase_id: str | None = None
    process_phase_id: str | None = None
    suggested_task_type: str | None = None
    affected_areas: list[str] = field(default_factory=list)
    verification_strategy: list[str] = field(default_factory=list)
    risk_level: RiskLevel = "low"
    human_gate_required: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HumanGateDraft:
    required: bool
    reason: str
    stage: HumanGateStage
    related_step_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AgentPlanMetadata:
    provider: str
    model: str | None = None
    raw_output_reference: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionPlanDependencyEdge:
    upstream_package_id: str
    downstream_package_id: str
    type: ExecutionDependencyType = "finish_to_start"
    source_step_dependency: str | None = None
    reason: str = ""
    hardness: DependencyHardness = "hard"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionPlanConflictEdge:
    left_package_id: str
    right_package_id: str
    reason: str
    severity: ConflictSeverity = "warning"


@dataclass(frozen=True)
class WorkPackageDraft:
    id: str
    title: str
    description: str
    source_step_ids: list[str]
    role: WorkPackageRole
    task_type: str | None
    workflow_id: str | None = None
    affected_paths: list[str] = field(default_factory=list)
    required_capabilities: list[str] = field(default_factory=list)
    resource_lock_hints: list[dict[str, Any]] = field(default_factory=list)
    human_gate_required: bool = False
    dependencies: list[str] = field(default_factory=list)
    parallel_group: str | None = None
    isolation_mode: WorkPackageIsolationMode = "none"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionWaveDraft:
    id: str
    index: int
    package_ids: list[str]
    max_parallelism: int


@dataclass(frozen=True)
class ExecutionPlanIntegrationDraft:
    required: bool
    integration_package_id: str | None = None
    verification_package_id: str | None = None


@dataclass(frozen=True)
class SpecFreezePolicyDecision:
    requires_spec_freeze: bool
    requires_patch_queue: bool
    human_gate_required: bool
    reasons: list[str] = field(default_factory=list)
    high_risk_capabilities: list[str] = field(default_factory=list)
    shared_contract_areas: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SpecFreezeDraft:
    schema_version: int
    id: str
    version: int
    status: str
    api_contract: dict[str, Any] = field(default_factory=dict)
    db_contract: dict[str, Any] = field(default_factory=dict)
    state_transitions: dict[str, Any] = field(default_factory=dict)
    acceptance_criteria: list[str] = field(default_factory=list)
    shared_types: dict[str, Any] = field(default_factory=dict)
    module_ownership: dict[str, Any] = field(default_factory=dict)
    human_gate_required: bool = False
    approved_at: str | None = None
    summary: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AcceptanceTestSkeletonDraft:
    schema_version: int
    id: str
    test_files: list[str] = field(default_factory=list)
    expected_behaviors: list[str] = field(default_factory=list)
    verification_commands: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ExecutionPlanDraft:
    schema_version: int
    strategy: ExecutionPlanStrategy
    plan_id: str | None
    max_parallelism: int
    waves: list[ExecutionWaveDraft]
    packages: list[WorkPackageDraft]
    dependency_edges: list[ExecutionPlanDependencyEdge]
    conflict_edges: list[ExecutionPlanConflictEdge]
    integration: ExecutionPlanIntegrationDraft
    downgrade_reasons: list[str] = field(default_factory=list)
    spec_freeze: SpecFreezeDraft | None = None
    acceptance_test_skeleton: AcceptanceTestSkeletonDraft | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PlanDecomposition:
    strategy: DecompositionStrategy
    delivery_phases: list[DeliveryPhaseDraft] = field(default_factory=list)
    process_phases: list[ProcessPhaseDraft] = field(default_factory=list)
    steps: list[PlanStepDraft] = field(default_factory=list)


@dataclass(frozen=True)
class PlanDraft:
    requirement_summary: str
    complexity: ComplexityAssessment
    decomposition: PlanDecomposition
    open_questions: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    human_gates: list[HumanGateDraft] = field(default_factory=list)
    agent: AgentPlanMetadata | None = None
    prediction_hints: AutomationPredictionBundle | None = None


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    path: str = ""
    severity: Literal["error", "warning"] = "error"


@dataclass(frozen=True)
class SemanticQualityIssue:
    code: str
    message: str
    path: str | None = None


@dataclass(frozen=True)
class SemanticQualityResult:
    status: SemanticQualityStatus
    issues: list[SemanticQualityIssue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.status == "passed"


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)


@dataclass(frozen=True)
class FinalPlan:
    requirement_summary: str
    complexity: ComplexityAssessment
    decomposition: PlanDecomposition
    open_questions: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    human_gates: list[HumanGateDraft] = field(default_factory=list)
    agent: AgentPlanMetadata | None = None
    prediction_hints: AutomationPredictionBundle | None = None
    validation: ValidationResult | None = None

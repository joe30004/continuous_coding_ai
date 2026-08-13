from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from typing import Any, cast

from .human_gate_policy import merge_human_gates
from .planning_policy import default_planning_policy
from .rule_semantics import classify_requirement_semantics
from .types import (
    ComplexityAssessment,
    HumanGateDraft,
    HumanGateStage,
    PlanDecomposition,
    PlanDraft,
    PlanningContext,
    PlanningPolicy,
    PlanStepDraft,
    RequirementAnalysis,
    RequirementInput,
    RiskLevel,
)

LOCKABLE_CAPABILITY_HINTS: tuple[str, ...] = (
    "dependencies",
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
)
AUTOMATION_IMPACT_HINTS_KEY = "automationImpactHints"
AUTOMATION_IMPACT_HINTS_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class AffectedAreaHint:
    area: str
    source: str = "rule"
    confidence: float = 0.7
    reason: str = ""


@dataclass(frozen=True)
class AffectedPathHint:
    path: str
    area: str | None = None
    source: str = "rule"
    confidence: float = 0.65
    reason: str = ""


@dataclass(frozen=True)
class CapabilityLockHint:
    capability: str
    source: str = "rule"
    confidence: float = 0.65
    reason: str = ""


@dataclass(frozen=True)
class IsolationHint:
    worktree_required: bool = False
    branch_recommended: bool = False
    source: str = "rule"
    confidence: float = 0.0
    reason: str = ""


@dataclass(frozen=True)
class HumanGateHint:
    stage: HumanGateStage
    reason: str
    required: bool = True
    related_step_ids: list[str] = field(default_factory=list)
    source: str = "rule"
    confidence: float = 0.7


@dataclass(frozen=True)
class VerificationHint:
    strategy: str
    source: str = "rule"
    confidence: float = 0.7
    reason: str = ""


@dataclass(frozen=True)
class TaskSplitHint:
    recommended: bool = False
    reason: str = ""
    max_parallel_tasks: int | None = None
    suggested_task_type: str | None = None
    source: str = "rule"
    confidence: float = 0.0


@dataclass(frozen=True)
class PredictionConflict:
    kind: str
    rule_value: str
    agent_value: str
    resolution: str
    reason: str = ""


@dataclass(frozen=True)
class AutomationPredictionBundle:
    affected_areas: list[AffectedAreaHint] = field(default_factory=list)
    affected_paths: list[AffectedPathHint] = field(default_factory=list)
    capability_lock_hints: list[CapabilityLockHint] = field(default_factory=list)
    isolation: IsolationHint = field(default_factory=IsolationHint)
    human_gate_hints: list[HumanGateHint] = field(default_factory=list)
    verification: list[VerificationHint] = field(default_factory=list)
    task_split: TaskSplitHint = field(default_factory=TaskSplitHint)
    conflicts: list[PredictionConflict] = field(default_factory=list)
    requires_human_review: bool = False
    sources: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Rule:
    keywords: tuple[str, ...]
    areas: tuple[str, ...] = ()
    paths: tuple[tuple[str, str | None], ...] = ()
    verification: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    gates: tuple[tuple[HumanGateStage, str], ...] = ()
    worktree_required: bool = False
    branch_recommended: bool = False
    reason: str = ""


_RULES: tuple[_Rule, ...] = (
    _Rule(
        keywords=("workflow", "pipeline", "temporal"),
        areas=("workflow", "temporal"),
        paths=(("app/workflows/**", "workflow"), ("app/temporal_app/**", "temporal")),
        verification=("api", "recovery"),
        reason="Requirement mentions workflow, pipeline, or Temporal behavior.",
    ),
    _Rule(
        keywords=("task status", "task lifecycle", "lifecycle", "状态", "生命周期"),
        areas=("task_lifecycle", "db", "api"),
        paths=(("app/db/**", "db"), ("app/api/**", "api")),
        verification=("api", "unit"),
        reason="Requirement mentions task status or lifecycle behavior.",
    ),
    _Rule(
        keywords=("scheduler", "scheduling", "observability", "调度", "可观测"),
        areas=("scheduler", "observability"),
        paths=(("app/services/**", "scheduler"),),
        verification=("unit", "api"),
        reason="Requirement mentions scheduler, scheduling, or observability behavior.",
    ),
    _Rule(
        keywords=("lock", "resource", "concurrency", "并发", "锁"),
        areas=("resource_locks", "scheduler"),
        verification=("concurrency",),
        gates=(("before_execution", "Resource lock or concurrency changes require human approval before execution."),),
        reason="Requirement mentions lock, resource, or concurrency behavior.",
    ),
    _Rule(
        keywords=("worktree", "branch", "isolation", "隔离", "分支"),
        areas=("isolation",),
        verification=("isolation",),
        worktree_required=True,
        branch_recommended=True,
        reason="Requirement mentions worktree, branch, or isolation concerns.",
    ),
    _Rule(
        keywords=("approval", "human gate", "manual review", "人工", "审批"),
        areas=("human_gate", "approval"),
        verification=("manual_review",),
        gates=(("before_plan_acceptance", "Approval or human-gate requirements need human review before plan acceptance."),),
        reason="Requirement mentions approval or human-gate behavior.",
    ),
    _Rule(
        keywords=("ui", "frontend", "page", "button", "页面", "按钮", "前端"),
        areas=("frontend",),
        paths=(("frontend/src/**", "frontend"),),
        verification=("ui",),
        reason="Requirement mentions UI, page, or button behavior.",
    ),
    _Rule(
        keywords=("api", "endpoint", "route", "request", "response", "contract", "接口", "端点", "路由"),
        areas=("api",),
        paths=(("app/api/**", "api"),),
        verification=("api",),
        reason="Requirement mentions API, route, endpoint, request, response, or contract behavior.",
    ),
    _Rule(
        keywords=("migration", "schema", "database", "db", "数据", "数据库"),
        areas=("db",),
        paths=(("app/db/**", "db"),),
        verification=("migration", "unit"),
        capabilities=("database_schema",),
        gates=(("before_execution", "Database or migration changes require human approval before execution."),),
        reason="Requirement mentions database, schema, or migration behavior.",
    ),
    _Rule(
        keywords=("auth", "permission", "access", "权限", "认证"),
        areas=("auth",),
        verification=("security", "api"),
        capabilities=("auth",),
        gates=(("before_execution", "Auth or permission changes require human approval before execution."),),
        reason="Requirement mentions auth, permission, or access behavior.",
    ),
    _Rule(
        keywords=(
            "dependency update",
            "dependency upgrade",
            "update dependency",
            "upgrade dependency",
            "bump dependency",
            "add dependency",
            "requirements",
            "pyproject",
            "package.json",
            "lockfile",
            "pip install",
            "npm install",
            "pnpm add",
            "yarn add",
            "安装依赖",
            "新增依赖",
            "更新依赖",
        ),
        areas=("dependencies",),
        paths=(
            ("pyproject.toml", "dependencies"),
            ("requirements*.txt", "dependencies"),
            ("package.json", "dependencies"),
            ("package-lock.json", "dependencies"),
            ("pnpm-lock.yaml", "dependencies"),
            ("yarn.lock", "dependencies"),
        ),
        verification=("dependency_check",),
        capabilities=("dependencies",),
        gates=(("before_execution", "Dependency changes require human approval before execution."),),
        reason="Requirement mentions dependency manifests or package-manager configuration.",
    ),
    _Rule(
        keywords=("ci", "github actions", "release", "deploy", "deployment", "发布", "部署"),
        areas=("ci_config", "release", "deployment"),
        paths=((".github/workflows/**", "ci_config"), ("Dockerfile", "deployment")),
        verification=("ci", "release_smoke"),
        capabilities=("ci_config", "release", "deployment"),
        gates=(("before_external_side_effect", "CI, release, or deployment changes may cause external side effects."),),
        reason="Requirement mentions CI, release, or deployment behavior.",
    ),
)


def _dedupe_strings(values: Iterable[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        cleaned = str(value).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _clamp_confidence(value: float) -> float:
    return max(0.0, min(1.0, round(float(value), 2)))


def _text_for_prediction(requirement: RequirementInput, context: PlanningContext | None, analysis: RequirementAnalysis) -> str:
    parts: list[str] = [requirement.title, requirement.description]
    parts.extend(analysis.in_scope)
    parts.extend(analysis.risk_signals)
    parts.extend(analysis.suggested_context_needs)
    if context is not None:
        parts.extend(context.affected_areas)
    return "\n".join(str(part) for part in parts if part).lower()


def _keyword_matches(text: str, keywords: tuple[str, ...]) -> bool:
    for keyword in keywords:
        normalized = keyword.lower()
        if re.search(r"[a-z0-9_]", normalized):
            if re.search(rf"(?<![a-z0-9_]){re.escape(normalized)}(?![a-z0-9_])", text):
                return True
        elif normalized in text:
            return True
    return False


def _context_catalog_values(context: PlanningContext | None, key: str) -> list[Any]:
    if context is None:
        return []
    project = context.metadata.get("project") if isinstance(context.metadata, dict) else None
    if not isinstance(project, dict):
        return []
    value = project.get(key)
    return value if isinstance(value, list) else []


def build_rule_prediction_bundle(
    requirement: RequirementInput,
    context: PlanningContext | None,
    analysis: RequirementAnalysis,
    complexity: ComplexityAssessment,
    policy: PlanningPolicy | None = None,
) -> AutomationPredictionBundle:
    resolved_policy = policy or default_planning_policy()
    text = _text_for_prediction(requirement, context, analysis)
    semantics = classify_requirement_semantics(requirement.title, requirement.description)
    area_hints: list[AffectedAreaHint] = []
    path_hints: list[AffectedPathHint] = []
    capability_hints: list[CapabilityLockHint] = []
    gate_hints: list[HumanGateHint] = []
    verification_hints: list[VerificationHint] = []
    worktree_required = False
    branch_recommended = False
    isolation_reasons: list[str] = []

    for area in (context.affected_areas if context is not None else []):
        area_hints.append(AffectedAreaHint(area=area, source="context", confidence=0.65, reason="Planning context lists this affected area."))

    if semantics.three_d_game:
        reason = "Requirement describes a 3D game with rendering, gameplay, input, and runtime validation concerns."
        for area in ("rendering_scene", "gameplay_state", "input", "hud_ui", "assets", "runtime_verification"):
            area_hints.append(AffectedAreaHint(area=area, confidence=0.75, reason=reason))
        for strategy in ("unit", "runtime_smoke", "rendering_manual"):
            verification_hints.append(VerificationHint(strategy=strategy, confidence=0.75, reason=reason))

    for rule in _RULES:
        if not _keyword_matches(text, rule.keywords):
            continue
        for area in rule.areas:
            area_hints.append(AffectedAreaHint(area=area, reason=rule.reason))
        for path, area in rule.paths:
            path_hints.append(AffectedPathHint(path=path, area=area, reason=rule.reason))
        for capability in rule.capabilities:
            if capability in LOCKABLE_CAPABILITY_HINTS:
                capability_hints.append(CapabilityLockHint(capability=capability, reason=rule.reason))
        for strategy in rule.verification:
            verification_hints.append(VerificationHint(strategy=strategy, reason=rule.reason))
        for stage, reason in rule.gates:
            gate_hints.append(HumanGateHint(stage=stage, reason=reason))
        if rule.worktree_required:
            worktree_required = True
            isolation_reasons.append(rule.reason)
        if rule.branch_recommended:
            branch_recommended = True
            isolation_reasons.append(rule.reason)

    for item in _context_catalog_values(context, "pathOwnershipCatalog"):
        if not isinstance(item, dict):
            continue
        path = item.get("path") or item.get("glob")
        area = item.get("area") or item.get("owner")
        if path and area and str(area).lower() in text:
            path_hints.append(
                AffectedPathHint(
                    path=str(path),
                    area=str(area),
                    source="context",
                    confidence=0.55,
                    reason="Project path ownership catalog matched an affected area.",
                )
            )

    if complexity.size in resolved_policy.human_review_sizes or complexity.requires_human_review:
        gate_hints.append(
            HumanGateHint(
                stage="before_plan_acceptance",
                reason=f"{complexity.size} complexity or rule scoring requires human review before plan acceptance.",
                confidence=0.8,
            )
        )

    task_split = TaskSplitHint()
    frontend_like = _keyword_matches(text, _STEP_MATCH_TERMS["frontend"])
    if semantics.three_d_game and complexity.size in ("M", "L", "XL"):
        task_split = TaskSplitHint(
            recommended=True,
            reason="3D game work should be split into contract-first rendering, gameplay, UI, and verification packages.",
            max_parallel_tasks=3,
            suggested_task_type="multi_task",
            confidence=0.8,
        )
    elif complexity.size == "M" and frontend_like:
        task_split = TaskSplitHint(
            recommended=True,
            reason="Medium frontend work should be split into contract-first parallel implementation packages.",
            max_parallel_tasks=4,
            suggested_task_type="multi_task",
            confidence=0.75,
        )
    elif complexity.size in ("L", "XL") or complexity.dimension_scores.get("deliverySpan", 0) >= 3:
        task_split = TaskSplitHint(
            recommended=True,
            reason=f"{complexity.size} plan size or delivery-span score suggests multi-task materialization.",
            max_parallel_tasks=2 if complexity.size == "L" else 4,
            suggested_task_type="multi_task",
            confidence=0.75,
        )
        gate_hints.append(
            HumanGateHint(
                stage="before_materialization",
                reason="Large or multi-delivery plans should be reviewed before multi-task materialization.",
                confidence=0.8,
            )
        )

    if not verification_hints:
        verification_hints = [
            VerificationHint(
                strategy=strategy,
                source="policy",
                confidence=0.5,
                reason="Default planning policy verification strategy.",
            )
            for strategy in resolved_policy.default_verification_strategy
        ]

    requires_human_review = bool(gate_hints) or complexity.requires_human_review
    return AutomationPredictionBundle(
        affected_areas=_dedupe_area_hints(area_hints),
        affected_paths=_dedupe_path_hints(path_hints),
        capability_lock_hints=_dedupe_capability_hints(capability_hints),
        isolation=IsolationHint(
            worktree_required=worktree_required,
            branch_recommended=branch_recommended,
            confidence=0.7 if worktree_required or branch_recommended else 0.0,
            reason="; ".join(_dedupe_strings(isolation_reasons)),
        ),
        human_gate_hints=_dedupe_human_gate_hints(gate_hints),
        verification=_dedupe_verification_hints(verification_hints),
        task_split=task_split,
        requires_human_review=requires_human_review,
        sources=_dedupe_strings(["rule", "context" if context is not None else ""]),
    )


def _dedupe_area_hints(hints: Iterable[AffectedAreaHint]) -> list[AffectedAreaHint]:
    merged: dict[str, AffectedAreaHint] = {}
    for hint in hints:
        key = hint.area.strip()
        if not key:
            continue
        current = merged.get(key)
        if current is None or hint.confidence > current.confidence:
            merged[key] = replace(hint, area=key, confidence=_clamp_confidence(hint.confidence))
    return list(merged.values())


def _dedupe_path_hints(hints: Iterable[AffectedPathHint]) -> list[AffectedPathHint]:
    merged: dict[str, AffectedPathHint] = {}
    for hint in hints:
        key = hint.path.strip()
        if not key:
            continue
        current = merged.get(key)
        if current is None or hint.confidence > current.confidence:
            merged[key] = replace(hint, path=key, confidence=_clamp_confidence(hint.confidence))
    return list(merged.values())


def _dedupe_capability_hints(hints: Iterable[CapabilityLockHint]) -> list[CapabilityLockHint]:
    merged: dict[str, CapabilityLockHint] = {}
    for hint in hints:
        capability = hint.capability.strip()
        if capability not in LOCKABLE_CAPABILITY_HINTS:
            continue
        current = merged.get(capability)
        if current is None or hint.confidence > current.confidence:
            merged[capability] = replace(hint, capability=capability, confidence=_clamp_confidence(hint.confidence))
    return list(merged.values())


def _dedupe_human_gate_hints(hints: Iterable[HumanGateHint]) -> list[HumanGateHint]:
    gates = [
        HumanGateDraft(
            required=hint.required,
            reason=hint.reason,
            stage=hint.stage,
            related_step_ids=hint.related_step_ids,
        )
        for hint in hints
        if hint.reason.strip()
    ]
    merged = merge_human_gates(gates)
    return [
        HumanGateHint(
            stage=gate.stage,
            reason=gate.reason,
            required=gate.required,
            related_step_ids=gate.related_step_ids,
        )
        for gate in merged
    ]


def _dedupe_verification_hints(hints: Iterable[VerificationHint]) -> list[VerificationHint]:
    merged: dict[str, VerificationHint] = {}
    for hint in hints:
        strategy = hint.strategy.strip()
        if not strategy:
            continue
        current = merged.get(strategy)
        if current is None or hint.confidence > current.confidence:
            merged[strategy] = replace(hint, strategy=strategy, confidence=_clamp_confidence(hint.confidence))
    return list(merged.values())


def merge_prediction_bundles(
    rule: AutomationPredictionBundle | None,
    agent: AutomationPredictionBundle | None,
    policy: PlanningPolicy | None = None,
) -> AutomationPredictionBundle | None:
    if rule is None:
        return agent
    if agent is None:
        return rule

    conflicts = list(rule.conflicts) + list(agent.conflicts)
    worktree_required = rule.isolation.worktree_required or agent.isolation.worktree_required
    branch_recommended = rule.isolation.branch_recommended or agent.isolation.branch_recommended
    if rule.isolation.worktree_required != agent.isolation.worktree_required:
        conflicts.append(
            PredictionConflict(
                kind="isolation.worktree_required",
                rule_value=str(rule.isolation.worktree_required),
                agent_value=str(agent.isolation.worktree_required),
                resolution=str(worktree_required),
                reason="Chose the more conservative worktree requirement.",
            )
        )
    if rule.isolation.branch_recommended != agent.isolation.branch_recommended:
        conflicts.append(
            PredictionConflict(
                kind="isolation.branch_recommended",
                rule_value=str(rule.isolation.branch_recommended),
                agent_value=str(agent.isolation.branch_recommended),
                resolution=str(branch_recommended),
                reason="Chose the more conservative branch recommendation.",
            )
        )

    requires_human_review = rule.requires_human_review or agent.requires_human_review or bool(conflicts)
    gates = list(rule.human_gate_hints) + list(agent.human_gate_hints)
    if conflicts:
        gates.append(
            HumanGateHint(
                stage="before_plan_acceptance",
                reason="Rule and agent prediction hints conflicted; human review is required before plan acceptance.",
                confidence=0.85,
            )
        )
    if rule.capability_lock_hints or agent.capability_lock_hints:
        gates.append(
            HumanGateHint(
                stage="before_execution",
                reason="Capability lock hints are advisory and require human review before execution.",
                confidence=0.75,
            )
        )

    task_split = rule.task_split
    if agent.task_split.recommended and not rule.task_split.recommended:
        task_split = agent.task_split
    elif agent.task_split.recommended and rule.task_split.recommended:
        task_split = replace(
            rule.task_split,
            confidence=_clamp_confidence(max(rule.task_split.confidence, agent.task_split.confidence) + 0.1),
            max_parallel_tasks=min(
                value for value in (rule.task_split.max_parallel_tasks, agent.task_split.max_parallel_tasks) if value is not None
            ) if rule.task_split.max_parallel_tasks is not None and agent.task_split.max_parallel_tasks is not None else rule.task_split.max_parallel_tasks or agent.task_split.max_parallel_tasks,
        )

    return AutomationPredictionBundle(
        affected_areas=_dedupe_area_hints(list(rule.affected_areas) + list(agent.affected_areas)),
        affected_paths=_dedupe_path_hints(list(rule.affected_paths) + list(agent.affected_paths)),
        capability_lock_hints=_dedupe_capability_hints(list(rule.capability_lock_hints) + list(agent.capability_lock_hints)),
        isolation=IsolationHint(
            worktree_required=worktree_required,
            branch_recommended=branch_recommended,
            source="merged",
            confidence=_clamp_confidence(max(rule.isolation.confidence, agent.isolation.confidence)),
            reason="; ".join(_dedupe_strings([rule.isolation.reason, agent.isolation.reason])),
        ),
        human_gate_hints=_dedupe_human_gate_hints(gates),
        verification=_dedupe_verification_hints(list(rule.verification) + list(agent.verification)),
        task_split=task_split,
        conflicts=conflicts,
        requires_human_review=requires_human_review,
        sources=_dedupe_strings(list(rule.sources) + list(agent.sources) + ["merged"]),
    )


def prediction_bundle_to_automation_impact_hints(bundle: AutomationPredictionBundle) -> dict[str, Any]:
    return {
        "schemaVersion": AUTOMATION_IMPACT_HINTS_SCHEMA_VERSION,
        "affectedAreas": [asdict(item) for item in bundle.affected_areas],
        "affectedPaths": [asdict(item) for item in bundle.affected_paths],
        "ownedPaths": [],
        "readOnlyPaths": [],
        "integrationOnlyPaths": [],
        "mustNotModify": [],
        "requiredCapabilities": [item.capability for item in bundle.capability_lock_hints],
        "resourceLockHints": [asdict(item) for item in bundle.capability_lock_hints],
        "isolationHints": asdict(bundle.isolation),
        "humanGateHints": [asdict(item) for item in bundle.human_gate_hints],
        "verificationStrategy": [item.strategy for item in bundle.verification],
        "verificationHints": [asdict(item) for item in bundle.verification],
        "taskSplit": asdict(bundle.task_split),
        "conflicts": [asdict(item) for item in bundle.conflicts],
        "requiresHumanReview": bundle.requires_human_review,
        "sources": list(bundle.sources),
    }


_LIST_MERGE_KEYS = {
    "affectedAreas",
    "affectedPaths",
    "ownedPaths",
    "readOnlyPaths",
    "integrationOnlyPaths",
    "mustNotModify",
    "requiredCapabilities",
    "resourceLockHints",
    "humanGateHints",
    "verificationStrategy",
    "verificationHints",
    "conflicts",
    "sources",
}
_OVERRIDE_KEYS = {
    "ownedPaths",
    "readOnlyPaths",
    "integrationOnlyPaths",
    "mustNotModify",
    "resourceLockHints",
    "taskSplit",
    "parallelizable",
    "parallelizationRationale",
}


def _dedupe_json_like(values: Iterable[Any]) -> list[Any]:
    seen: set[str] = set()
    result: list[Any] = []
    for value in values:
        key = str(sorted(value.items())) if isinstance(value, dict) else str(value)
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def _merge_automation_impact_hints(existing: Any, predicted: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(existing, dict):
        return predicted
    merged = dict(predicted)
    for key, value in existing.items():
        if key == "schemaVersion":
            continue
        if key in _LIST_MERGE_KEYS and isinstance(value, list):
            predicted_value = merged.get(key)
            if key in _OVERRIDE_KEYS:
                merged[key] = _dedupe_json_like(value)
            elif isinstance(predicted_value, list):
                merged[key] = _dedupe_json_like([*predicted_value, *value])
            else:
                merged[key] = _dedupe_json_like(value)
        elif key in _OVERRIDE_KEYS or key not in merged:
            merged[key] = value
    merged["schemaVersion"] = AUTOMATION_IMPACT_HINTS_SCHEMA_VERSION
    return merged


def _risk_rank(risk: RiskLevel) -> int:
    return {"low": 0, "medium": 1, "high": 2}[risk]


def _risk_for_predictions(current: RiskLevel, predictions: AutomationPredictionBundle) -> RiskLevel:
    predicted: RiskLevel = "low"
    if predictions.requires_human_review or predictions.capability_lock_hints or predictions.conflicts:
        predicted = "high"
    elif predictions.affected_paths or predictions.isolation.worktree_required or predictions.task_split.recommended:
        predicted = "medium"
    return current if _risk_rank(current) >= _risk_rank(predicted) else predicted


_STEP_MATCH_TERMS: dict[str, tuple[str, ...]] = {
    "frontend": ("frontend", "ui", "page", "button", "component", "browser", "前端", "页面", "按钮", "组件"),
    "api": ("api", "endpoint", "route", "request", "response", "contract", "接口", "端点", "路由"),
    "db": ("db", "database", "schema", "migration", "model", "数据", "数据库", "迁移"),
    "database": ("db", "database", "schema", "migration", "model", "数据", "数据库", "迁移"),
    "auth": ("auth", "permission", "access", "security", "权限", "认证", "安全"),
    "dependencies": (
        "dependency update",
        "dependency upgrade",
        "update dependency",
        "upgrade dependency",
        "bump dependency",
        "add dependency",
        "requirements",
        "pyproject",
        "package.json",
        "lockfile",
        "pip install",
        "npm install",
        "pnpm add",
        "yarn add",
        "安装依赖",
        "新增依赖",
        "更新依赖",
    ),
    "ci_config": ("ci", "github actions", "workflow", "流水线"),
    "release": ("release", "deploy", "deployment", "发布", "部署"),
    "deployment": ("release", "deploy", "deployment", "发布", "部署"),
    "workflow": ("workflow", "pipeline", "temporal", "工作流"),
    "temporal": ("workflow", "pipeline", "temporal", "工作流"),
    "scheduler": ("scheduler", "scheduling", "调度"),
    "observability": ("observability", "overview", "progress", "可观测", "概览", "进度"),
}

_CAPABILITY_MATCH_TERMS: dict[str, tuple[str, ...]] = {
    "dependencies": _STEP_MATCH_TERMS["dependencies"],
    "database_schema": _STEP_MATCH_TERMS["db"],
    "auth": _STEP_MATCH_TERMS["auth"],
    "ci_config": _STEP_MATCH_TERMS["ci_config"],
    "release": _STEP_MATCH_TERMS["release"],
    "deployment": _STEP_MATCH_TERMS["deployment"],
}


def _step_text(step: PlanStepDraft) -> str:
    metadata = step.metadata or {}
    parts: list[Any] = [
        step.id,
        step.title,
        step.description,
        step.expected_output,
        step.suggested_task_type,
        step.process_phase_id,
        step.delivery_phase_id,
        metadata.get("workPackageRole"),
        metadata.get("role"),
    ]
    return "\n".join(str(part) for part in parts if part).lower()


def _matches_any(text: str, terms: Iterable[str]) -> bool:
    return any(term.lower() in text for term in terms)


def _step_matches_area(step: PlanStepDraft, area: str | None) -> bool:
    if not area:
        return False
    normalized = area.strip().lower()
    if not normalized:
        return False
    metadata = step.metadata or {}
    if metadata.get("workPackageRole") in {"contract", "spec", "integration"} or metadata.get("role") in {"contract", "spec", "integration"}:
        return True
    text = _step_text(step)
    return normalized in text or _matches_any(text, _STEP_MATCH_TERMS.get(normalized, (normalized,)))


def _path_area(path: str) -> str | None:
    normalized = path.replace("\\", "/").lower()
    if "frontend" in normalized or "/ui" in normalized or "/components" in normalized:
        return "frontend"
    if "app/api" in normalized or "/api" in normalized or "endpoint" in normalized or "route" in normalized:
        return "api"
    if "app/db" in normalized or "migration" in normalized or "schema" in normalized or "database" in normalized:
        return "db"
    if "app/services" in normalized:
        return "scheduler"
    if "pyproject" in normalized or "requirements" in normalized or "package.json" in normalized or "lock" in normalized:
        return "dependencies"
    if ".github/workflows" in normalized:
        return "ci_config"
    if "dockerfile" in normalized or "deploy" in normalized:
        return "deployment"
    return None


def _step_matches_path_hint(step: PlanStepDraft, hint: AffectedPathHint) -> bool:
    return _step_matches_area(step, hint.area) or _step_matches_area(step, _path_area(hint.path))


def _step_matches_capability(step: PlanStepDraft, hint: CapabilityLockHint) -> bool:
    metadata = step.metadata or {}
    if hint.capability != "dependencies" and (
        metadata.get("workPackageRole") in {"contract", "spec"} or metadata.get("role") in {"contract", "spec"}
    ):
        return True
    text = _step_text(step)
    return _matches_any(text, _CAPABILITY_MATCH_TERMS.get(hint.capability, (hint.capability,)))


def _work_package_role(step: PlanStepDraft) -> str:
    metadata = step.metadata or {}
    return str(metadata.get("workPackageRole") or metadata.get("role") or "").strip().lower()


def _prediction_hints_for_step(step: PlanStepDraft, predictions: AutomationPredictionBundle) -> AutomationPredictionBundle:
    affected_areas = [hint for hint in predictions.affected_areas if _step_matches_area(step, hint.area)]
    affected_paths = [hint for hint in predictions.affected_paths if _step_matches_path_hint(step, hint)]
    if _work_package_role(step) == "implementation" and not affected_paths:
        affected_paths = list(predictions.affected_paths)
    capabilities = [hint for hint in predictions.capability_lock_hints if _step_matches_capability(step, hint)]
    related_gates = [
        hint
        for hint in predictions.human_gate_hints
        if step.id in hint.related_step_ids
        or (
            hint.stage == "before_execution"
            and (capabilities or affected_paths)
        )
    ]
    return AutomationPredictionBundle(
        affected_areas=_dedupe_area_hints(affected_areas),
        affected_paths=_dedupe_path_hints(affected_paths),
        capability_lock_hints=_dedupe_capability_hints(capabilities),
        isolation=predictions.isolation if affected_paths or capabilities else IsolationHint(),
        human_gate_hints=_dedupe_human_gate_hints(related_gates),
        verification=list(predictions.verification),
        task_split=predictions.task_split,
        conflicts=list(predictions.conflicts) if affected_paths or capabilities else [],
        requires_human_review=bool(related_gates or capabilities),
        sources=list(predictions.sources),
    )


def apply_prediction_hints_to_plan(draft: PlanDraft, predictions: AutomationPredictionBundle | None) -> PlanDraft:
    if predictions is None:
        return draft

    steps: list[PlanStepDraft] = []
    for step in draft.decomposition.steps:
        step_predictions = _prediction_hints_for_step(step, predictions)
        step_areas = _dedupe_strings([hint.area for hint in step_predictions.affected_areas])
        verification_strategy = _dedupe_strings([hint.strategy for hint in step_predictions.verification])
        metadata = dict(step.metadata or {})
        predicted_hints = prediction_bundle_to_automation_impact_hints(step_predictions)
        if _work_package_role(step) == "implementation":
            predicted_hints["ownedPaths"] = [
                hint.path for hint in step_predictions.affected_paths
            ]
        metadata[AUTOMATION_IMPACT_HINTS_KEY] = _merge_automation_impact_hints(
            metadata.get(AUTOMATION_IMPACT_HINTS_KEY),
            predicted_hints,
        )
        steps.append(
            replace(
                step,
                affected_areas=_dedupe_strings(list(step.affected_areas) + step_areas),
                verification_strategy=_dedupe_strings(list(step.verification_strategy) + verification_strategy),
                risk_level=_risk_for_predictions(cast(RiskLevel, step.risk_level), step_predictions),
                human_gate_required=step.human_gate_required or any(
                    hint.required and hint.stage == "before_execution" for hint in step_predictions.human_gate_hints
                ),
                metadata=metadata,
            )
        )

    human_gates = list(draft.human_gates) + [
        HumanGateDraft(
            required=hint.required,
            reason=hint.reason,
            stage=hint.stage,
            related_step_ids=hint.related_step_ids,
        )
        for hint in predictions.human_gate_hints
    ]
    risks = list(draft.risks)
    for capability in predictions.capability_lock_hints:
        risks.append(f"Capability lock hint: {capability.capability} ({capability.reason})")
    for conflict in predictions.conflicts:
        risks.append(f"Prediction conflict: {conflict.kind} resolved as {conflict.resolution}")

    return replace(
        draft,
        risks=_dedupe_strings(risks),
        human_gates=merge_human_gates(human_gates),
        decomposition=PlanDecomposition(
            strategy=draft.decomposition.strategy,
            delivery_phases=draft.decomposition.delivery_phases,
            process_phases=draft.decomposition.process_phases,
            steps=steps,
        ),
        prediction_hints=predictions,
    )

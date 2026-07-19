from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import replace
from typing import Any, Iterable, cast

from .predictions import AUTOMATION_IMPACT_HINTS_KEY
from .planning_policy import default_planning_policy
from .types import (
    ConflictSeverity,
    ExecutionDependencyType,
    ExecutionPlanConflictEdge,
    ExecutionPlanDependencyEdge,
    ExecutionPlanDraft,
    ExecutionPlanIntegrationDraft,
    ExecutionWaveDraft,
    FinalPlan,
    PlanningPolicy,
    PlanStepDraft,
    RequirementSize,
    WorkPackageDraft,
    WorkPackageIsolationMode,
    WorkPackageRole,
)

EXECUTION_PLAN_SCHEMA_VERSION = 1
_HIGH_RISK_CAPABILITIES = {"database_schema", "auth", "release", "deployment"}
_SHARED_CONTRACT_TERMS = ("api", "contract", "schema", "migration", "migrations", "models", "database", "db")
_VERIFICATION_TERMS = ("verify", "verification", "test", "tests", "validation", "验收", "验证", "测试")
_SPEC_TERMS = ("analysis", "analyze", "design", "spec", "contract", "plan", "确认", "分析", "设计", "规格", "契约")


class ExecutionPlanCompilerError(ValueError):
    pass


class ExecutionPlanSchemaError(ValueError):
    pass


def should_compile_execution_plan(plan: FinalPlan, policy: PlanningPolicy | None = None) -> bool:
    resolved_policy = policy or default_planning_policy()
    return (
        resolved_policy.enable_execution_plan_compiler
        and plan.complexity.size in resolved_policy.execution_plan_sizes
        and bool(plan.decomposition.steps)
        and (plan.validation is None or plan.validation.ok)
    )


def compile_execution_plan(
    plan: FinalPlan,
    *,
    plan_id: str | None = None,
    policy: PlanningPolicy | None = None,
) -> ExecutionPlanDraft:
    resolved_policy = policy or default_planning_policy()
    ordered_steps = _topologically_order_steps(plan.decomposition.steps)
    packages = [_package_from_step(step) for step in ordered_steps]
    dependency_edges = _dependency_edges_for_packages(ordered_steps, packages)
    conflict_edges, serialization_edges = _conflict_edges_for_packages(packages)
    dependency_edges = _dedupe_dependency_edges([*dependency_edges, *serialization_edges])
    packages = _apply_package_dependencies(packages, dependency_edges)
    max_parallelism = _compute_max_parallelism(plan, packages, resolved_policy)
    waves, packages = _compute_waves(packages, dependency_edges, max_parallelism)
    packages, dependency_edges, integration = _inject_integration_packages(packages, dependency_edges, waves)
    if integration.required:
        dependency_edges = _dedupe_dependency_edges(dependency_edges)
        waves, packages = _compute_waves(packages, dependency_edges, max_parallelism)
    return ExecutionPlanDraft(
        schema_version=EXECUTION_PLAN_SCHEMA_VERSION,
        strategy="execution_plan",
        plan_id=plan_id,
        max_parallelism=max_parallelism,
        waves=waves,
        packages=packages,
        dependency_edges=dependency_edges,
        conflict_edges=conflict_edges,
        integration=integration,
        downgrade_reasons=[],
    )


def execution_plan_to_wire(plan: ExecutionPlanDraft) -> dict[str, Any]:
    return {
        "schemaVersion": plan.schema_version,
        "strategy": plan.strategy,
        "planId": plan.plan_id,
        "maxParallelism": plan.max_parallelism,
        "waves": [
            {
                "id": wave.id,
                "index": wave.index,
                "packageIds": list(wave.package_ids),
                "maxParallelism": wave.max_parallelism,
            }
            for wave in plan.waves
        ],
        "packages": [
            {
                "id": package.id,
                "title": package.title,
                "description": package.description,
                "sourceStepIds": list(package.source_step_ids),
                "role": package.role,
                "taskType": package.task_type,
                "workflowId": package.workflow_id,
                "affectedPaths": list(package.affected_paths),
                "requiredCapabilities": list(package.required_capabilities),
                "humanGateRequired": package.human_gate_required,
                "dependencies": list(package.dependencies),
                "parallelGroup": package.parallel_group,
                "isolationMode": package.isolation_mode,
                "metadata": dict(package.metadata),
            }
            for package in plan.packages
        ],
        "dependencyEdges": [
            {
                "upstreamPackageId": edge.upstream_package_id,
                "downstreamPackageId": edge.downstream_package_id,
                "type": edge.type,
                "sourceStepDependency": edge.source_step_dependency,
                "reason": edge.reason,
            }
            for edge in plan.dependency_edges
        ],
        "conflictEdges": [
            {
                "leftPackageId": edge.left_package_id,
                "rightPackageId": edge.right_package_id,
                "reason": edge.reason,
                "severity": edge.severity,
            }
            for edge in plan.conflict_edges
        ],
        "integration": {
            "required": plan.integration.required,
            "integrationPackageId": plan.integration.integration_package_id,
            "verificationPackageId": plan.integration.verification_package_id,
        },
        "downgradeReasons": list(plan.downgrade_reasons),
    }


def execution_plan_from_wire(payload: dict[str, Any]) -> ExecutionPlanDraft:
    validate_execution_plan_wire(payload)
    return ExecutionPlanDraft(
        schema_version=int(payload["schemaVersion"]),
        strategy="execution_plan",
        plan_id=_optional_str(payload.get("planId")),
        max_parallelism=int(payload["maxParallelism"]),
        waves=[
            ExecutionWaveDraft(
                id=str(wave["id"]),
                index=int(wave["index"]),
                package_ids=[str(package_id) for package_id in wave["packageIds"]],
                max_parallelism=int(wave["maxParallelism"]),
            )
            for wave in payload["waves"]
        ],
        packages=[
            WorkPackageDraft(
                id=str(package["id"]),
                title=str(package["title"]),
                description=str(package["description"]),
                source_step_ids=[str(step_id) for step_id in package.get("sourceStepIds") or []],
                role=cast(WorkPackageRole, str(package["role"])),
                task_type=_optional_str(package.get("taskType")),
                workflow_id=_optional_str(package.get("workflowId")),
                affected_paths=[str(path) for path in package.get("affectedPaths") or []],
                required_capabilities=[str(capability) for capability in package.get("requiredCapabilities") or []],
                human_gate_required=bool(package.get("humanGateRequired", False)),
                dependencies=[str(dependency) for dependency in package.get("dependencies") or []],
                parallel_group=_optional_str(package.get("parallelGroup")),
                isolation_mode=cast(WorkPackageIsolationMode, str(package.get("isolationMode") or "none")),
                metadata=dict(package.get("metadata") or {}),
            )
            for package in payload["packages"]
        ],
        dependency_edges=[
            ExecutionPlanDependencyEdge(
                upstream_package_id=str(edge["upstreamPackageId"]),
                downstream_package_id=str(edge["downstreamPackageId"]),
                type=cast(ExecutionDependencyType, str(edge.get("type") or "finish_to_start")),
                source_step_dependency=_optional_str(edge.get("sourceStepDependency")),
                reason=str(edge.get("reason") or ""),
            )
            for edge in payload["dependencyEdges"]
        ],
        conflict_edges=[
            ExecutionPlanConflictEdge(
                left_package_id=str(edge["leftPackageId"]),
                right_package_id=str(edge["rightPackageId"]),
                reason=str(edge["reason"]),
                severity=cast(ConflictSeverity, str(edge.get("severity") or "warning")),
            )
            for edge in payload["conflictEdges"]
        ],
        integration=ExecutionPlanIntegrationDraft(
            required=bool(payload.get("integration", {}).get("required", False)),
            integration_package_id=_optional_str(payload.get("integration", {}).get("integrationPackageId")),
            verification_package_id=_optional_str(payload.get("integration", {}).get("verificationPackageId")),
        ),
        downgrade_reasons=[str(reason) for reason in payload.get("downgradeReasons") or []],
    )


def validate_execution_plan_wire(payload: dict[str, Any]) -> None:
    if not isinstance(payload, dict):
        raise ExecutionPlanSchemaError("executionPlan must be an object")
    if payload.get("schemaVersion") != EXECUTION_PLAN_SCHEMA_VERSION:
        raise ExecutionPlanSchemaError("executionPlan schemaVersion must be 1")
    if payload.get("strategy") != "execution_plan":
        raise ExecutionPlanSchemaError("executionPlan strategy must be execution_plan")
    for key in ("waves", "packages", "dependencyEdges", "conflictEdges"):
        if not isinstance(payload.get(key), list):
            raise ExecutionPlanSchemaError(f"executionPlan.{key} must be a list")
    if not isinstance(payload.get("maxParallelism"), int) or payload["maxParallelism"] < 1:
        raise ExecutionPlanSchemaError("executionPlan.maxParallelism must be a positive integer")
    package_ids: set[str] = set()
    for package in payload["packages"]:
        if not isinstance(package, dict):
            raise ExecutionPlanSchemaError("executionPlan packages must be objects")
        package_id = package.get("id")
        if not isinstance(package_id, str) or not package_id:
            raise ExecutionPlanSchemaError("executionPlan package id is required")
        if package_id in package_ids:
            raise ExecutionPlanSchemaError(f"duplicate executionPlan package id: {package_id}")
        package_ids.add(package_id)
    for wave in payload["waves"]:
        if not isinstance(wave, dict):
            raise ExecutionPlanSchemaError("executionPlan waves must be objects")
        package_ids_in_wave = wave.get("packageIds")
        if not isinstance(package_ids_in_wave, list):
            raise ExecutionPlanSchemaError("executionPlan wave packageIds must be a list")
        for package_id in package_ids_in_wave:
            if package_id not in package_ids:
                raise ExecutionPlanSchemaError(f"executionPlan wave references unknown package: {package_id}")
    for edge in payload["dependencyEdges"]:
        if not isinstance(edge, dict):
            raise ExecutionPlanSchemaError("executionPlan dependencyEdges must be objects")
        upstream = edge.get("upstreamPackageId")
        downstream = edge.get("downstreamPackageId")
        if upstream not in package_ids or downstream not in package_ids:
            raise ExecutionPlanSchemaError("executionPlan dependency edge references unknown package")
    for edge in payload["conflictEdges"]:
        if not isinstance(edge, dict):
            raise ExecutionPlanSchemaError("executionPlan conflictEdges must be objects")
        left = edge.get("leftPackageId")
        right = edge.get("rightPackageId")
        if left not in package_ids or right not in package_ids:
            raise ExecutionPlanSchemaError("executionPlan conflict edge references unknown package")


def _topologically_order_steps(steps: list[PlanStepDraft]) -> list[PlanStepDraft]:
    step_by_id: dict[str, PlanStepDraft] = {}
    for step in steps:
        if step.id in step_by_id:
            raise ExecutionPlanCompilerError(f"Duplicate plan step id: {step.id}")
        step_by_id[step.id] = step
    indegree = {step.id: 0 for step in steps}
    downstream: dict[str, list[str]] = defaultdict(list)
    for step in steps:
        for dependency in step.dependencies:
            if dependency == step.id:
                raise ExecutionPlanCompilerError(f"Plan step cannot depend on itself: {step.id}")
            if dependency not in step_by_id:
                raise ExecutionPlanCompilerError(f"Plan step {step.id} depends on missing step: {dependency}")
            downstream[dependency].append(step.id)
            indegree[step.id] += 1
    order_key = {step.id: (step.order, step.id) for step in steps}
    ready = deque(sorted((step_id for step_id, value in indegree.items() if value == 0), key=lambda step_id: order_key[step_id]))
    ordered_ids: list[str] = []
    while ready:
        step_id = ready.popleft()
        ordered_ids.append(step_id)
        for child_id in sorted(downstream[step_id], key=lambda item: order_key[item]):
            indegree[child_id] -= 1
            if indegree[child_id] == 0:
                ready.append(child_id)
        ready = deque(sorted(ready, key=lambda item: order_key[item]))
    if len(ordered_ids) != len(steps):
        raise ExecutionPlanCompilerError("Plan step dependencies contain a cycle")
    return [step_by_id[step_id] for step_id in ordered_ids]


def _package_from_step(step: PlanStepDraft) -> WorkPackageDraft:
    hints = _automation_hints(step)
    affected_paths = _dedupe(_paths_from_hints(step, hints))
    capabilities = _dedupe(_capabilities_from_hints(hints))
    role = _role_for_step(step)
    return WorkPackageDraft(
        id=f"pkg-{_slug(step.id)}",
        title=step.title,
        description=step.description,
        source_step_ids=[step.id],
        role=role,
        task_type=step.suggested_task_type or "code",
        workflow_id=None,
        affected_paths=affected_paths,
        required_capabilities=capabilities,
        human_gate_required=step.human_gate_required,
        dependencies=[],
        parallel_group=None,
        isolation_mode=_isolation_mode_from_hints(hints),
        metadata={
            "sourceStepOrder": step.order,
            "riskLevel": step.risk_level,
            "verificationStrategy": list(step.verification_strategy),
            "affectedAreas": list(step.affected_areas),
        },
    )


def _role_for_step(step: PlanStepDraft) -> WorkPackageRole:
    text = " ".join([step.title, step.description, step.process_phase_id or ""]).lower()
    if any(term in text for term in _VERIFICATION_TERMS):
        return "verification"
    if any(term in text for term in _SPEC_TERMS):
        return "contract" if "contract" in text or "契约" in text else "spec"
    return "implementation"


def _automation_hints(step: PlanStepDraft) -> dict[str, Any]:
    metadata = step.metadata or {}
    hints = metadata.get(AUTOMATION_IMPACT_HINTS_KEY)
    if isinstance(hints, dict):
        if isinstance(hints.get("mergedStepHints"), list):
            return _merge_hint_dicts([item for item in hints["mergedStepHints"] if isinstance(item, dict)])
        return hints
    direct = {
        "affectedPaths": metadata.get("affectedPaths") or metadata.get("affected_paths"),
        "requiredCapabilities": metadata.get("requiredCapabilities") or metadata.get("required_capabilities"),
        "resourceLockHints": metadata.get("resourceLockHints") or metadata.get("resource_lock_hints"),
        "isolationHints": metadata.get("isolationHints") or metadata.get("isolation_hints"),
        "taskSplit": metadata.get("taskSplit") or metadata.get("task_split"),
    }
    return {key: value for key, value in direct.items() if value is not None}


def _merge_hint_dicts(hints: Iterable[dict[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {"schemaVersion": 1}
    for hint in hints:
        for key, value in hint.items():
            if isinstance(value, list):
                merged[key] = [*(merged.get(key) or []), *value]
            elif isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = {**merged[key], **value}
            elif key not in merged:
                merged[key] = value
    return merged


def _paths_from_hints(step: PlanStepDraft, hints: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for item in hints.get("affectedPaths") or []:
        if isinstance(item, dict):
            value = item.get("path") or item.get("glob") or item.get("value") or item.get("area")
        else:
            value = item
        if value:
            paths.append(str(value))
    for item in step.affected_areas:
        if any(marker in item for marker in ("/", "\\", "*", ".")):
            paths.append(item)
    return paths


def _capabilities_from_hints(hints: dict[str, Any]) -> list[str]:
    capabilities: list[str] = []
    for item in hints.get("requiredCapabilities") or []:
        if item:
            capabilities.append(str(item))
    for item in hints.get("resourceLockHints") or []:
        if isinstance(item, dict):
            value = item.get("capability") or item.get("name") or item.get("value")
        else:
            value = item
        if value:
            capabilities.append(str(value))
    return capabilities


def _isolation_mode_from_hints(hints: dict[str, Any]) -> WorkPackageIsolationMode:
    isolation = hints.get("isolationHints")
    if not isinstance(isolation, dict):
        return "none"
    if isolation.get("worktree_required") or isolation.get("worktreeRequired"):
        return "worktree_required"
    if isolation.get("branch_recommended") or isolation.get("branchRecommended"):
        return "branch_recommended"
    if isolation.get("worktree_recommended") or isolation.get("worktreeRecommended"):
        return "worktree_recommended"
    return "none"


def _dependency_edges_for_packages(
    ordered_steps: list[PlanStepDraft],
    packages: list[WorkPackageDraft],
) -> list[ExecutionPlanDependencyEdge]:
    package_by_step_id = {step_id: package for package in packages for step_id in package.source_step_ids}
    edges: list[ExecutionPlanDependencyEdge] = []
    for step in ordered_steps:
        downstream = package_by_step_id[step.id]
        for dependency in step.dependencies:
            upstream = package_by_step_id[dependency]
            if upstream.id == downstream.id:
                continue
            edges.append(
                ExecutionPlanDependencyEdge(
                    upstream_package_id=upstream.id,
                    downstream_package_id=downstream.id,
                    type="finish_to_start",
                    source_step_dependency=dependency,
                )
            )
    return _dedupe_dependency_edges(edges)


def _conflict_edges_for_packages(
    packages: list[WorkPackageDraft],
) -> tuple[list[ExecutionPlanConflictEdge], list[ExecutionPlanDependencyEdge]]:
    conflicts: list[ExecutionPlanConflictEdge] = []
    serialization_edges: list[ExecutionPlanDependencyEdge] = []
    ordered = sorted(packages, key=_package_order)
    for index, left in enumerate(ordered):
        for right in ordered[index + 1 :]:
            conflict = _conflict_for_pair(left, right)
            if conflict is None:
                continue
            conflicts.append(conflict)
            if conflict.severity == "blocking":
                serialization_edges.append(
                    ExecutionPlanDependencyEdge(
                        upstream_package_id=left.id,
                        downstream_package_id=right.id,
                        type="conflict_serialization",
                        reason=conflict.reason,
                    )
                )
    return conflicts, serialization_edges


def _conflict_for_pair(left: WorkPackageDraft, right: WorkPackageDraft) -> ExecutionPlanConflictEdge | None:
    shared_capabilities = sorted(set(left.required_capabilities) & set(right.required_capabilities))
    if shared_capabilities:
        severity: ConflictSeverity = "blocking" if set(shared_capabilities) & _HIGH_RISK_CAPABILITIES else "warning"
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason=f"Both packages require capability: {', '.join(shared_capabilities)}.",
            severity=severity,
        )
    overlap = _path_overlap(left.affected_paths, right.affected_paths)
    if overlap:
        severity = "blocking" if _contract_path(overlap) else "warning"
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason=f"Both packages may update shared path: {overlap}.",
            severity=severity,
        )
    if left.human_gate_required and right.human_gate_required:
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason="Both packages require human gates and should be reviewed conservatively.",
            severity="blocking",
        )
    if left.metadata.get("riskLevel") == "high" and right.metadata.get("riskLevel") == "high":
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason="Both packages are high risk and should be serialized.",
            severity="blocking",
        )
    return None


def _compute_max_parallelism(
    plan: FinalPlan,
    packages: list[WorkPackageDraft],
    policy: PlanningPolicy,
) -> int:
    values: list[int] = []
    if plan.prediction_hints and plan.prediction_hints.task_split.max_parallel_tasks:
        values.append(int(plan.prediction_hints.task_split.max_parallel_tasks))
    for step in plan.decomposition.steps:
        hints = _automation_hints(step)
        task_split = hints.get("taskSplit")
        if isinstance(task_split, dict):
            value = task_split.get("max_parallel_tasks") or task_split.get("maxParallelTasks")
            if value is not None:
                values.append(int(value))
    default_by_size = dict(policy.default_execution_plan_parallelism)
    values.append(default_by_size.get(cast(RequirementSize, plan.complexity.size), 1))
    implementation_count = sum(1 for package in packages if package.role == "implementation")
    return max(1, min(max(values), max(1, implementation_count or len(packages))))


def _compute_waves(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    max_parallelism: int,
) -> tuple[list[ExecutionWaveDraft], list[WorkPackageDraft]]:
    package_by_id = {package.id: package for package in packages}
    indegree = {package.id: 0 for package in packages}
    downstream: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        if edge.upstream_package_id not in package_by_id or edge.downstream_package_id not in package_by_id:
            continue
        downstream[edge.upstream_package_id].append(edge.downstream_package_id)
        indegree[edge.downstream_package_id] += 1
    order_key = {package.id: _package_order(package) for package in packages}
    current = sorted([package_id for package_id, value in indegree.items() if value == 0], key=lambda item: order_key[item])
    waves: list[ExecutionWaveDraft] = []
    package_to_wave: dict[str, str] = {}
    while current:
        wave_id = f"wave-{len(waves)}"
        wave_packages = list(current)
        waves.append(
            ExecutionWaveDraft(
                id=wave_id,
                index=len(waves),
                package_ids=wave_packages,
                max_parallelism=max(1, min(len(wave_packages), max_parallelism)),
            )
        )
        for package_id in wave_packages:
            package_to_wave[package_id] = wave_id
        next_ids: list[str] = []
        for package_id in wave_packages:
            for child_id in sorted(downstream[package_id], key=lambda item: order_key[item]):
                indegree[child_id] -= 1
                if indegree[child_id] == 0:
                    next_ids.append(child_id)
        current = sorted(next_ids, key=lambda item: order_key[item])
    if sum(len(wave.package_ids) for wave in waves) != len(packages):
        raise ExecutionPlanCompilerError("WorkPackage dependencies contain a cycle")
    packages = [replace(package, parallel_group=package_to_wave.get(package.id)) for package in packages]
    return waves, packages


def _inject_integration_packages(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    waves: list[ExecutionWaveDraft],
) -> tuple[list[WorkPackageDraft], list[ExecutionPlanDependencyEdge], ExecutionPlanIntegrationDraft]:
    parallel_implementation_ids: list[str] = []
    package_by_id = {package.id: package for package in packages}
    for wave in waves:
        implementation_ids = [package_id for package_id in wave.package_ids if package_by_id[package_id].role == "implementation"]
        if len(implementation_ids) >= 2:
            parallel_implementation_ids.extend(implementation_ids)
    parallel_implementation_ids = _dedupe(parallel_implementation_ids)
    if len(parallel_implementation_ids) < 2:
        return packages, edges, ExecutionPlanIntegrationDraft(required=False)
    integration = WorkPackageDraft(
        id="pkg-integration",
        title="Integration",
        description="Integrate parallel implementation packages and resolve cross-package changes.",
        source_step_ids=[],
        role="integration",
        task_type="integration",
        affected_paths=_dedupe(path for package_id in parallel_implementation_ids for path in package_by_id[package_id].affected_paths),
        required_capabilities=[],
        dependencies=list(parallel_implementation_ids),
        isolation_mode="worktree_recommended",
    )
    verification = WorkPackageDraft(
        id="pkg-verification",
        title="Integrated Verification",
        description="Verify the integrated result after parallel implementation packages converge.",
        source_step_ids=[step_id for package in packages if package.role == "verification" for step_id in package.source_step_ids],
        role="verification",
        task_type="verification",
        affected_paths=list(integration.affected_paths),
        required_capabilities=[],
        dependencies=[integration.id],
        isolation_mode="none",
    )
    next_edges = list(edges)
    for package_id in parallel_implementation_ids:
        next_edges.append(
            ExecutionPlanDependencyEdge(
                upstream_package_id=package_id,
                downstream_package_id=integration.id,
                type="finish_to_start",
                reason="Parallel implementation packages converge before integration.",
            )
        )
    next_edges.append(
        ExecutionPlanDependencyEdge(
            upstream_package_id=integration.id,
            downstream_package_id=verification.id,
            type="finish_to_start",
            reason="Verification runs after integration.",
        )
    )
    next_packages = _apply_package_dependencies([*packages, integration, verification], next_edges)
    return next_packages, next_edges, ExecutionPlanIntegrationDraft(
        required=True,
        integration_package_id=integration.id,
        verification_package_id=verification.id,
    )


def _apply_package_dependencies(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
) -> list[WorkPackageDraft]:
    dependencies_by_package: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        dependencies_by_package[edge.downstream_package_id].append(edge.upstream_package_id)
    return [replace(package, dependencies=_dedupe(dependencies_by_package.get(package.id, []))) for package in packages]


def _dedupe_dependency_edges(edges: list[ExecutionPlanDependencyEdge]) -> list[ExecutionPlanDependencyEdge]:
    seen: set[tuple[str, str, str]] = set()
    result: list[ExecutionPlanDependencyEdge] = []
    for edge in edges:
        key = (edge.upstream_package_id, edge.downstream_package_id, edge.type)
        if key in seen:
            continue
        seen.add(key)
        result.append(edge)
    return result


def _path_overlap(left: list[str], right: list[str]) -> str | None:
    for left_path in left:
        normalized_left = _normalize_path(left_path)
        for right_path in right:
            normalized_right = _normalize_path(right_path)
            if not normalized_left or not normalized_right:
                continue
            if (
                normalized_left == normalized_right
                or normalized_left.startswith(f"{normalized_right}/")
                or normalized_right.startswith(f"{normalized_left}/")
            ):
                return left_path if len(normalized_left) >= len(normalized_right) else right_path
    return None


def _normalize_path(path: str) -> str:
    normalized = path.replace("\\", "/").strip().strip("/").lower()
    for suffix in ("/**", "/*"):
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)]
    return normalized


def _contract_path(path: str) -> bool:
    normalized = _normalize_path(path)
    return any(term in normalized for term in _SHARED_CONTRACT_TERMS)


def _package_order(package: WorkPackageDraft) -> tuple[int, str]:
    order = package.metadata.get("sourceStepOrder")
    return (int(order) if isinstance(order, int) else 10_000, package.id)


def _slug(value: str) -> str:
    chars: list[str] = []
    for char in value.lower():
        chars.append(char if char.isalnum() else "-")
    slug = "".join(chars).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "package"


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _dedupe(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result

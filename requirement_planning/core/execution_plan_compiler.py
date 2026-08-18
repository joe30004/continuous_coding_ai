from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import replace
from typing import Any, cast

from .parallelization_diagnostics import build_parallelization_diagnostics
from .parallelization_optimizer import (
    infer_package_ownership,
    normalize_manifest_ownership,
    optimize_execution_plan_parallelism,
)
from .planning_policy import default_planning_policy
from .predictions import AUTOMATION_IMPACT_HINTS_KEY
from .repository_paths import (
    REPOSITORY_PATH_EXPECTATION,
    is_path_like_constraint,
    normalize_repository_path,
    repository_path_pattern_contains,
)
from .types import (
    AcceptanceTestSkeletonDraft,
    ConflictSeverity,
    DependencyHardness,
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
    SpecFreezeDraft,
    SpecFreezePolicyDecision,
    WorkPackageDraft,
    WorkPackageIsolationMode,
    WorkPackageRole,
)

EXECUTION_PLAN_SCHEMA_VERSION = 1
SPEC_FREEZE_PACKAGE_ID = "pkg-spec-freeze"
ACCEPTANCE_TEST_SKELETON_PACKAGE_ID = "pkg-acceptance-test-skeleton"
SPEC_FREEZE_VERSION = 1
SPEC_FREEZE_ARTIFACT = "specFreeze"
ACCEPTANCE_TEST_SKELETON_ARTIFACT = "acceptanceTestSkeleton"
SPEC_FREEZE_GATE_STAGE_MARKER = "spec_freeze"
SPEC_FREEZE_MUST_NOT_MODIFY = (
    "approved endpoint names",
    "approved status names",
    "approved repository method signatures",
)
_HIGH_RISK_CAPABILITIES = {"database_schema", "auth", "ci_config", "release", "deployment"}
_DEPENDENCY_MANIFEST_NAMES = {
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "requirements.txt",
    "pyproject.toml",
    "poetry.lock",
    "pipfile",
    "pipfile.lock",
    "cargo.toml",
    "cargo.lock",
    "go.mod",
    "go.sum",
}
_DEPENDENCY_TEXT_TERMS = (
    "add dependency",
    "install dependency",
    "update dependency",
    "upgrade dependency",
    "bump dependency",
    "new dependency",
    "modify package.json",
    "package manager",
    "npm install",
    "pnpm add",
    "yarn add",
    "pip install",
    "依赖",
    "安装依赖",
    "新增依赖",
    "更新依赖",
)
_SHARED_CONTRACT_TERMS = ("api", "contract", "schema", "migration", "migrations", "models", "database", "db")
_SHARED_CONTRACT_AREAS = {"db", "database", "api", "ui", "shared_api_contract"}
_VERIFICATION_TERMS = ("verify", "verification", "test", "tests", "validation", "验收", "验证", "测试")
_SPEC_TERMS = ("analysis", "analyze", "design", "spec", "contract", "plan", "确认", "分析", "设计", "规格", "契约")


class ExecutionPlanCompilerError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "execution_plan_compilation_failed",
        stage: str = "execution_plan_compilation",
        package_id: str | None = None,
        package_role: str | None = None,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.package_id = package_id
        self.package_role = package_role
        self.field = field

    def to_diagnostic(self) -> dict[str, Any]:
        diagnostic: dict[str, Any] = {
            "code": self.code,
            "type": self.__class__.__name__,
            "stage": self.stage,
            "message": str(self),
        }
        if self.package_id is not None:
            diagnostic["packageId"] = self.package_id
        if self.package_role is not None:
            diagnostic["packageRole"] = self.package_role
        if self.field is not None:
            diagnostic["field"] = self.field
        return diagnostic


class ExecutionPlanSchemaError(ValueError):
    pass


def should_compile_execution_plan(plan: FinalPlan, policy: PlanningPolicy | None = None) -> bool:
    resolved_policy = policy or default_planning_policy()
    return (
        resolved_policy.enable_execution_plan_compiler
        and plan.complexity.size in resolved_policy.execution_plan_sizes
        and bool(plan.decomposition.steps)
        and not plan.open_questions
        and (plan.validation is None or plan.validation.ok)
    )


def _waves_metadata(waves: list[ExecutionWaveDraft]) -> dict[str, Any]:
    return {
        "waves": [
            {
                "id": wave.id,
                "index": wave.index,
                "packageIds": list(wave.package_ids),
                "maxParallelism": wave.max_parallelism,
                "size": len(wave.package_ids),
            }
            for wave in waves
        ],
        "waveCount": len(waves),
        "waveSizes": [len(wave.package_ids) for wave in waves],
    }


def _validate_compiled_packages(packages: list[WorkPackageDraft]) -> None:
    for package in packages:
        if package.role != "implementation":
            continue
        owned_paths = package.metadata.get("ownedPaths")
        normalized_owned_paths = (
            [str(path).strip() for path in owned_paths if str(path).strip()]
            if isinstance(owned_paths, list)
            else []
        )
        if normalized_owned_paths:
            denies = [
                *package.metadata.get("readOnlyPaths", []),
                *package.metadata.get("integrationOnlyPaths", []),
                *(
                    value
                    for value in package.metadata.get("mustNotModify", [])
                    if is_path_like_constraint(value)
                ),
            ]
            effective_owned_paths = [
                owned_path
                for owned_path in normalized_owned_paths
                if not any(
                    repository_path_pattern_contains(denied, owned_path)
                    for denied in denies
                )
            ]
            if effective_owned_paths:
                continue
            raise ExecutionPlanCompilerError(
                f"Implementation work package {package.id} has no effective writable owned path",
                code="implementation_effective_write_scope_empty",
                package_id=package.id,
                package_role=package.role,
                field="metadata.ownedPaths",
            )
        raise ExecutionPlanCompilerError(
            f"Implementation work package {package.id} must declare at least one owned path",
            code="implementation_owned_paths_empty",
            package_id=package.id,
            package_role=package.role,
            field="metadata.ownedPaths",
        )


def compile_execution_plan(
    plan: FinalPlan,
    *,
    plan_id: str | None = None,
    policy: PlanningPolicy | None = None,
) -> ExecutionPlanDraft:
    resolved_policy = policy or default_planning_policy()
    parallelization_mode = getattr(resolved_policy, "parallelization_mode", "balanced")
    ordered_steps = _topologically_order_steps(plan.decomposition.steps)
    packages = normalize_manifest_ownership(
        [infer_package_ownership(_package_from_step(step)) for step in ordered_steps],
        mode=parallelization_mode,
    )
    dependency_edges = _dependency_edges_for_packages(ordered_steps, packages)
    conflict_edges, serialization_edges = _conflict_edges_for_packages(packages)
    dependency_edges = _dedupe_dependency_edges([*dependency_edges, *serialization_edges])
    max_parallelism = _compute_max_parallelism(plan, packages, resolved_policy)
    policy_decision = spec_freeze_policy_for_plan(plan, packages, max_parallelism=max_parallelism)
    spec_freeze: SpecFreezeDraft | None = None
    acceptance_test_skeleton: AcceptanceTestSkeletonDraft | None = None
    if policy_decision.requires_spec_freeze:
        spec_freeze = build_spec_freeze(plan, packages, plan_id=plan_id, policy_decision=policy_decision)
        acceptance_test_skeleton = build_acceptance_test_skeleton(plan, packages, plan_id=plan_id)
        packages, dependency_edges = _inject_spec_freeze_packages(
            packages,
            dependency_edges,
            spec_freeze=spec_freeze,
            acceptance_test_skeleton=acceptance_test_skeleton,
        )
        dependency_edges = _dedupe_dependency_edges(dependency_edges)
    before_waves, _ = _pack_parallel_waves(packages, dependency_edges, conflict_edges, max_parallelism)
    optimization = optimize_execution_plan_parallelism(
        packages,
        dependency_edges,
        conflict_edges,
        plan,
        resolved_policy,
    )
    packages = optimization.packages
    dependency_edges = _dedupe_dependency_edges(optimization.edges)
    conflict_edges = optimization.conflict_edges
    packages = _apply_package_dependencies(packages, dependency_edges)
    waves, packages = _pack_parallel_waves(packages, dependency_edges, conflict_edges, max_parallelism)
    packages, dependency_edges, integration = _inject_integration_packages(packages, dependency_edges, waves)
    if integration.required:
        if spec_freeze is not None:
            packages = _apply_spec_reference_to_packages(packages, spec_freeze)
        dependency_edges = _dedupe_dependency_edges(dependency_edges)
        packages = _apply_package_dependencies(packages, dependency_edges)
        waves, packages = _pack_parallel_waves(packages, dependency_edges, conflict_edges, max_parallelism)
    _validate_compiled_packages(packages)
    diagnostics = build_parallelization_diagnostics(packages, dependency_edges, conflict_edges, waves, max_parallelism)
    diagnostics.update(optimization.diagnostics)
    diagnostics["parallelizationMode"] = parallelization_mode
    diagnostics["maxParallelismSource"] = "maximize_safe_capacity" if parallelization_mode == "maximize_safe" else "policy"
    before_optimization = _waves_metadata(before_waves)
    after_optimization = _waves_metadata(waves)
    metadata = {
        "parallelizationMode": parallelization_mode,
        "beforeOptimization": before_optimization,
        "afterOptimization": after_optimization,
        "parallelizationDiagnostics": diagnostics,
    }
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
        spec_freeze=spec_freeze,
        acceptance_test_skeleton=acceptance_test_skeleton,
        metadata=metadata,
    )


def execution_plan_to_wire(plan: ExecutionPlanDraft) -> dict[str, Any]:
    metadata = dict(plan.metadata)
    diagnostics = metadata.get("parallelizationDiagnostics")
    parallelization_mode = metadata.get("parallelizationMode")
    before_optimization = metadata.get("beforeOptimization")
    after_optimization = metadata.get("afterOptimization")
    return {
        "schemaVersion": plan.schema_version,
        "strategy": plan.strategy,
        "planId": plan.plan_id,
        "maxParallelism": plan.max_parallelism,
        "metadata": metadata,
        "parallelizationMode": parallelization_mode if isinstance(parallelization_mode, str) else None,
        "beforeOptimization": before_optimization if isinstance(before_optimization, dict) else None,
        "afterOptimization": after_optimization if isinstance(after_optimization, dict) else None,
        "parallelizationDiagnostics": diagnostics if isinstance(diagnostics, dict) else None,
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
                "resourceLockHints": [dict(hint) for hint in package.resource_lock_hints],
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
                "hardness": edge.hardness,
                "metadata": dict(edge.metadata),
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
                resource_lock_hints=[dict(hint) for hint in package.get("resourceLockHints") or [] if isinstance(hint, dict)],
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
                hardness=cast(DependencyHardness, str(edge.get("hardness") or "hard")),
                metadata=dict(edge.get("metadata") or {}),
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
        metadata=_execution_plan_metadata_from_wire(payload),
    )


def _validate_wire_path(
    value: object,
    *,
    package_id: str,
    field: str,
) -> None:
    if normalize_repository_path(value) is None:
        raise ExecutionPlanSchemaError(
            f"executionPlan package {package_id} has invalid {field} path {value!r}: "
            f"{REPOSITORY_PATH_EXPECTATION}"
        )


def _validate_wire_path_list(
    values: object,
    *,
    package_id: str,
    field: str,
    path_like_only: bool = False,
) -> None:
    if values is None:
        return
    if not isinstance(values, list):
        raise ExecutionPlanSchemaError(
            f"executionPlan package {package_id} {field} must be a list"
        )
    for index, value in enumerate(values):
        if path_like_only and not is_path_like_constraint(value):
            continue
        _validate_wire_path(
            value,
            package_id=package_id,
            field=f"{field}[{index}]",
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
        resource_lock_hints = package.get("resourceLockHints", [])
        if not isinstance(resource_lock_hints, list):
            raise ExecutionPlanSchemaError("executionPlan package resourceLockHints must be a list")
        if any(not isinstance(hint, dict) for hint in resource_lock_hints):
            raise ExecutionPlanSchemaError("executionPlan package resourceLockHints must contain objects")
        _validate_wire_path_list(
            package.get("affectedPaths", []),
            package_id=package_id,
            field="affectedPaths",
        )
        metadata = package.get("metadata", {})
        if not isinstance(metadata, dict):
            raise ExecutionPlanSchemaError(
                f"executionPlan package {package_id} metadata must be an object"
            )
        for field in ("ownedPaths", "readOnlyPaths", "integrationOnlyPaths"):
            _validate_wire_path_list(
                metadata.get(field, []),
                package_id=package_id,
                field=f"metadata.{field}",
            )
        _validate_wire_path_list(
            metadata.get("mustNotModify", []),
            package_id=package_id,
            field="metadata.mustNotModify",
            path_like_only=True,
        )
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
        hardness = edge.get("hardness", "hard")
        if hardness not in {"hard", "soft"}:
            raise ExecutionPlanSchemaError("executionPlan dependency edge hardness must be hard or soft")
        metadata = edge.get("metadata", {})
        if metadata is not None and not isinstance(metadata, dict):
            raise ExecutionPlanSchemaError("executionPlan dependency edge metadata must be an object")
    for edge in payload["conflictEdges"]:
        if not isinstance(edge, dict):
            raise ExecutionPlanSchemaError("executionPlan conflictEdges must be objects")
        left = edge.get("leftPackageId")
        right = edge.get("rightPackageId")
        if left not in package_ids or right not in package_ids:
            raise ExecutionPlanSchemaError("executionPlan conflict edge references unknown package")


def _execution_plan_metadata_from_wire(payload: dict[str, Any]) -> dict[str, Any]:
    metadata = dict(payload.get("metadata") or {})
    diagnostics = payload.get("parallelizationDiagnostics")
    if isinstance(diagnostics, dict):
        metadata.setdefault("parallelizationDiagnostics", diagnostics)
    parallelization_mode = payload.get("parallelizationMode")
    if isinstance(parallelization_mode, str):
        metadata.setdefault("parallelizationMode", parallelization_mode)
    before_optimization = payload.get("beforeOptimization")
    if isinstance(before_optimization, dict):
        metadata.setdefault("beforeOptimization", before_optimization)
    after_optimization = payload.get("afterOptimization")
    if isinstance(after_optimization, dict):
        metadata.setdefault("afterOptimization", after_optimization)
    return metadata



def spec_freeze_policy_for_plan(
    plan: FinalPlan,
    packages: list[WorkPackageDraft],
    *,
    max_parallelism: int | None = None,
) -> SpecFreezePolicyDecision:
    required_capabilities = _required_capabilities_for_policy(plan, packages)
    affected_areas = _affected_areas_for_policy(plan, packages)
    high_risk_matches = sorted(required_capabilities & _HIGH_RISK_CAPABILITIES)
    broad_contract_impact = len(affected_areas & _SHARED_CONTRACT_AREAS) >= 2
    requires_spec_freeze = plan.complexity.size == "XL" or bool(high_risk_matches)
    requires_patch_queue = requires_spec_freeze and (
        plan.complexity.size == "XL"
        or (max_parallelism is not None and max_parallelism >= 4)
        or len(high_risk_matches) >= 2
        or broad_contract_impact
    )
    reasons: list[str] = []
    if plan.complexity.size == "XL":
        reasons.append("XL work item requires Spec Freeze before parallel implementation.")
    if high_risk_matches:
        reasons.append("High-risk capabilities require Spec Freeze: " + ", ".join(high_risk_matches) + ".")
    if broad_contract_impact:
        reasons.append("Multiple shared contract areas are affected.")
    return SpecFreezePolicyDecision(
        requires_spec_freeze=requires_spec_freeze,
        requires_patch_queue=requires_patch_queue,
        human_gate_required=requires_spec_freeze,
        reasons=reasons,
        high_risk_capabilities=high_risk_matches,
        shared_contract_areas=sorted(affected_areas & _SHARED_CONTRACT_AREAS),
    )


def spec_freeze_to_wire(spec_freeze: SpecFreezeDraft) -> dict[str, Any]:
    return {
        "schemaVersion": spec_freeze.schema_version,
        "id": spec_freeze.id,
        "version": spec_freeze.version,
        "status": spec_freeze.status,
        "apiContract": dict(spec_freeze.api_contract),
        "dbContract": dict(spec_freeze.db_contract),
        "stateTransitions": dict(spec_freeze.state_transitions),
        "acceptanceCriteria": list(spec_freeze.acceptance_criteria),
        "sharedTypes": dict(spec_freeze.shared_types),
        "moduleOwnership": dict(spec_freeze.module_ownership),
        "humanGateRequired": spec_freeze.human_gate_required,
        "approvedAt": spec_freeze.approved_at,
        "summary": dict(spec_freeze.summary),
    }


def acceptance_test_skeleton_to_wire(skeleton: AcceptanceTestSkeletonDraft) -> dict[str, Any]:
    return {
        "schemaVersion": skeleton.schema_version,
        "id": skeleton.id,
        "testFiles": list(skeleton.test_files),
        "expectedBehaviors": list(skeleton.expected_behaviors),
        "verificationCommands": list(skeleton.verification_commands),
    }


def build_spec_freeze(
    plan: FinalPlan,
    packages: list[WorkPackageDraft],
    *,
    plan_id: str | None,
    policy_decision: SpecFreezePolicyDecision,
) -> SpecFreezeDraft:
    spec_id = _spec_freeze_id(plan_id)
    api_paths = _dedupe(path for package in packages for path in package.affected_paths if _contains_any(path, ("api", "route", "endpoint")))
    db_paths = _dedupe(path for package in packages for path in package.affected_paths if _contains_any(path, ("db", "database", "migration", "model")))
    state_terms = _dedupe(
        step.title
        for step in plan.decomposition.steps
        if _contains_any(" ".join([step.title, step.description, *step.affected_areas]), ("status", "state", "workflow", "状态", "流转"))
    )
    shared_type_paths = _dedupe(path for package in packages for path in package.affected_paths if _contains_any(path, ("schema", "type", "model", "contract")))
    module_ownership = {
        package.id: {
            "role": package.role,
            "sourceStepIds": list(package.source_step_ids),
            "affectedPaths": list(package.affected_paths),
        }
        for package in packages
    }
    acceptance_criteria = _dedupe(
        criterion
        for step in plan.decomposition.steps
        for criterion in step.acceptance_criteria
    )
    return SpecFreezeDraft(
        schema_version=1,
        id=spec_id,
        version=SPEC_FREEZE_VERSION,
        status="draft",
        api_contract={"endpoints": api_paths, "schemas": []},
        db_contract={"tables": [], "fields": [], "paths": db_paths},
        state_transitions={"flows": state_terms},
        acceptance_criteria=acceptance_criteria,
        shared_types={"paths": shared_type_paths},
        module_ownership=module_ownership,
        human_gate_required=policy_decision.human_gate_required,
        approved_at=None,
        summary={
            "required": True,
            "apiEndpoints": api_paths,
            "dbTables": [],
            "dbPaths": db_paths,
            "stateTransitions": state_terms,
            "highRiskCapabilities": list(policy_decision.high_risk_capabilities),
            "sharedContractAreas": list(policy_decision.shared_contract_areas),
            "reasons": list(policy_decision.reasons),
        },
    )


def build_acceptance_test_skeleton(
    plan: FinalPlan,
    packages: list[WorkPackageDraft],
    *,
    plan_id: str | None,
) -> AcceptanceTestSkeletonDraft:
    test_files = _test_files_for_packages(packages)
    expected_behaviors = _dedupe(
        [plan.requirement_summary]
        + [criterion for step in plan.decomposition.steps for criterion in step.acceptance_criteria]
        + [step.expected_output for step in plan.decomposition.steps if step.expected_output]
    )
    verification_commands = [f"pytest {' '.join(test_files)}"] if test_files else ["pytest"]
    return AcceptanceTestSkeletonDraft(
        schema_version=1,
        id=f"tests-{_slug(plan_id or 'plan')}-v{SPEC_FREEZE_VERSION}",
        test_files=test_files,
        expected_behaviors=expected_behaviors,
        verification_commands=verification_commands,
    )


def _inject_spec_freeze_packages(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    *,
    spec_freeze: SpecFreezeDraft,
    acceptance_test_skeleton: AcceptanceTestSkeletonDraft,
) -> tuple[list[WorkPackageDraft], list[ExecutionPlanDependencyEdge]]:
    spec_package = WorkPackageDraft(
        id=SPEC_FREEZE_PACKAGE_ID,
        title="Spec Freeze",
        description="Freeze API, DB, state-flow, shared-type, module-ownership, and acceptance contracts before parallel implementation starts.",
        source_step_ids=[],
        role="spec",
        task_type="spec_freeze",
        human_gate_required=spec_freeze.human_gate_required,
        metadata={
            "phase06Artifact": SPEC_FREEZE_ARTIFACT,
            "specFreezeId": spec_freeze.id,
            "specVersion": spec_freeze.version,
            "allowedContractChanges": [],
            "mustNotModify": list(SPEC_FREEZE_MUST_NOT_MODIFY),
            "specFreezeGate": SPEC_FREEZE_GATE_STAGE_MARKER,
        },
    )
    skeleton_package = WorkPackageDraft(
        id=ACCEPTANCE_TEST_SKELETON_PACKAGE_ID,
        title="Acceptance Test Skeleton",
        description="Create the acceptance test skeleton or test plan that parallel implementation packages must satisfy.",
        source_step_ids=[],
        role="verification",
        task_type="acceptance_test_skeleton",
        dependencies=[SPEC_FREEZE_PACKAGE_ID],
        metadata={
            "phase06Artifact": ACCEPTANCE_TEST_SKELETON_ARTIFACT,
            "specFreezeId": spec_freeze.id,
            "specVersion": spec_freeze.version,
            "testSkeletonId": acceptance_test_skeleton.id,
            "allowedContractChanges": [],
            "mustNotModify": list(SPEC_FREEZE_MUST_NOT_MODIFY),
        },
    )
    next_packages = _apply_spec_reference_to_packages([spec_package, skeleton_package, *packages], spec_freeze)
    next_edges = [
        *edges,
        ExecutionPlanDependencyEdge(
            upstream_package_id=SPEC_FREEZE_PACKAGE_ID,
            downstream_package_id=ACCEPTANCE_TEST_SKELETON_PACKAGE_ID,
            type="finish_to_start",
            reason="Acceptance Test Skeleton is generated after Spec Freeze.",
        ),
    ]
    for package in packages:
        next_edges.append(
            ExecutionPlanDependencyEdge(
                upstream_package_id=ACCEPTANCE_TEST_SKELETON_PACKAGE_ID,
                downstream_package_id=package.id,
                type="finish_to_start",
                reason="Work packages start after Spec Freeze and Acceptance Test Skeleton.",
            )
        )
    return next_packages, next_edges


def _apply_spec_reference_to_packages(
    packages: list[WorkPackageDraft],
    spec_freeze: SpecFreezeDraft,
) -> list[WorkPackageDraft]:
    result: list[WorkPackageDraft] = []
    for package in packages:
        metadata = dict(package.metadata)
        if package.id != SPEC_FREEZE_PACKAGE_ID:
            metadata.setdefault("specFreezeId", spec_freeze.id)
            metadata.setdefault("specVersion", spec_freeze.version)
            metadata.setdefault("allowedContractChanges", [])
            if not metadata.get("mustNotModify"):
                metadata["mustNotModify"] = list(SPEC_FREEZE_MUST_NOT_MODIFY)
        result.append(replace(package, metadata=metadata))
    return result


def _required_capabilities_for_policy(plan: FinalPlan, packages: list[WorkPackageDraft]) -> set[str]:
    capabilities = {str(item) for package in packages for item in package.required_capabilities if item}
    for step in plan.decomposition.steps:
        hints = _automation_hints(step)
        capabilities.update(str(item) for item in hints.get("requiredCapabilities") or [] if item)
        for lock_hint in hints.get("resourceLockHints") or []:
            if isinstance(lock_hint, dict):
                value = lock_hint.get("capability") or lock_hint.get("name") or lock_hint.get("value")
            else:
                value = lock_hint
            if value:
                capabilities.add(str(value))
    return capabilities


def _affected_areas_for_policy(plan: FinalPlan, packages: list[WorkPackageDraft]) -> set[str]:
    areas = {str(item) for package in packages for item in package.metadata.get("affectedAreas", []) if item}
    for package in packages:
        for path in package.affected_paths:
            normalized = _normalize_path(path)
            for term in _SHARED_CONTRACT_AREAS:
                if term in normalized:
                    areas.add(term)
    for step in plan.decomposition.steps:
        areas.update(str(item) for item in step.affected_areas if item)
        hints = _automation_hints(step)
        for area_hint in hints.get("affectedAreas") or []:
            if isinstance(area_hint, dict):
                value = area_hint.get("area") or area_hint.get("name") or area_hint.get("value")
            else:
                value = area_hint
            if value:
                areas.add(str(value))
    return areas


def _test_files_for_packages(packages: list[WorkPackageDraft]) -> list[str]:
    files: list[str] = []
    all_paths = " ".join(path.lower() for package in packages for path in package.affected_paths)
    capabilities = {capability for package in packages for capability in package.required_capabilities}
    roles = {package.role for package in packages}
    if "api" in all_paths or "auth" in capabilities:
        files.append("tests/test_api_tasks.py")
    if any(term in all_paths for term in ("db", "database", "repository", "migration")) or "database_schema" in capabilities:
        files.append("tests/test_repository.py")
    if "scheduler" in all_paths or len([package for package in packages if package.role == "implementation"]) > 1:
        files.append("tests/test_materialized_plan_scheduler.py")
    if roles & {"spec", "contract", "implementation"}:
        files.append("tests/test_requirement_planning_execution_plan_compiler.py")
    return _dedupe(files) or ["tests/test_repository.py"]


def _spec_freeze_id(plan_id: str | None) -> str:
    return f"spec-{_slug(plan_id or 'plan')}-v{SPEC_FREEZE_VERSION}"


def _contains_any(value: str, terms: Iterable[str]) -> bool:
    text = str(value).lower()
    return any(term.lower() in text for term in terms)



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
    role = _role_for_step(step)
    package_id = f"pkg-{_slug(step.id)}"
    affected_paths = _dedupe(
        _paths_from_hints(step, hints, package_id=package_id, package_role=role)
    )
    capabilities = _dedupe(_capabilities_from_hints(step, hints, affected_paths, role))
    resource_lock_hints = _resource_lock_hints_from_hints(step, hints, affected_paths, role)
    metadata = {
        "sourceStepOrder": step.order,
        "riskLevel": step.risk_level,
        "verificationStrategy": list(step.verification_strategy),
        "affectedAreas": list(step.affected_areas),
    }
    affected_path_sources = _affected_path_sources_from_hints(step, hints)
    if affected_path_sources:
        metadata["affectedPathSources"] = affected_path_sources
    metadata.update(
        _ownership_metadata_from_hints(
            step,
            hints,
            package_id=package_id,
            package_role=role,
        )
    )
    return WorkPackageDraft(
        id=package_id,
        title=step.title,
        description=step.description,
        source_step_ids=[step.id],
        role=role,
        task_type=step.suggested_task_type or "code",
        workflow_id=None,
        affected_paths=affected_paths,
        required_capabilities=capabilities,
        resource_lock_hints=resource_lock_hints,
        human_gate_required=step.human_gate_required,
        dependencies=[],
        parallel_group=None,
        isolation_mode=_isolation_mode_from_hints(hints),
        metadata=metadata,
    )


def _role_for_step(step: PlanStepDraft) -> WorkPackageRole:
    metadata = step.metadata or {}
    explicit_role = metadata.get("workPackageRole") or metadata.get("role")
    if explicit_role in {"spec", "contract", "implementation", "integration", "verification"}:
        return cast(WorkPackageRole, explicit_role)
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


def _ownership_metadata_from_hints(
    step: PlanStepDraft,
    hints: dict[str, Any],
    *,
    package_id: str,
    package_role: WorkPackageRole,
) -> dict[str, Any]:
    metadata = step.metadata or {}
    isolation = hints.get("isolationHints") if isinstance(hints.get("isolationHints"), dict) else {}
    result: dict[str, Any] = {}
    for target, names in {
        "ownedPaths": ("ownedPaths", "owned_paths"),
        "readOnlyPaths": ("readOnlyPaths", "read_only_paths"),
        "integrationOnlyPaths": ("integrationOnlyPaths", "integration_only_paths"),
        "mustNotModify": ("mustNotModify", "must_not_modify"),
    }.items():
        for source in (metadata, isolation, hints):
            for name in names:
                value = source.get(name) if isinstance(source, dict) else None
                if isinstance(value, list):
                    normalized_values: list[str] = []
                    for index, item in enumerate(value):
                        if not item:
                            continue
                        if target == "mustNotModify" and not is_path_like_constraint(item):
                            normalized_values.append(str(item))
                            continue
                        normalized_values.append(
                            _normalize_package_path(
                                item,
                                package_id=package_id,
                                package_role=package_role,
                                field=f"metadata.{target}[{index}]",
                            )
                        )
                    result[target] = _dedupe(normalized_values)
                    break
            if target in result:
                break
    for target, names in {
        "parallelizable": ("parallelizable",),
        "parallelizationRationale": ("parallelizationRationale", "parallelization_rationale"),
    }.items():
        for source in (hints, isolation, metadata):
            for name in names:
                if isinstance(source, dict) and name in source:
                    result[target] = source.get(name)
                    break
            if target in result:
                break
    return result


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


def _normalize_package_path(
    value: object,
    *,
    package_id: str,
    package_role: WorkPackageRole,
    field: str,
) -> str:
    normalized = normalize_repository_path(value)
    if normalized is None:
        raise ExecutionPlanCompilerError(
            f"Invalid declared path {value!r}: {REPOSITORY_PATH_EXPECTATION}",
            code="invalid_declared_path",
            package_id=package_id,
            package_role=package_role,
            field=field,
        )
    return normalized


def _paths_from_hints(
    step: PlanStepDraft,
    hints: dict[str, Any],
    *,
    package_id: str,
    package_role: WorkPackageRole,
) -> list[str]:
    paths: list[str] = []
    for index, item in enumerate(hints.get("affectedPaths") or []):
        if isinstance(item, dict):
            value = item.get("path") or item.get("glob") or item.get("value") or item.get("area")
        else:
            value = item
        if value:
            paths.append(
                _normalize_package_path(
                    value,
                    package_id=package_id,
                    package_role=package_role,
                    field=f"affectedPaths[{index}]",
                )
            )
    for index, item in enumerate(step.affected_areas):
        if is_path_like_constraint(item) or "*" in item:
            paths.append(
                _normalize_package_path(
                    item,
                    package_id=package_id,
                    package_role=package_role,
                    field=f"affectedAreas[{index}]",
                )
            )
    return paths


def _affected_path_sources_from_hints(step: PlanStepDraft, hints: dict[str, Any]) -> dict[str, str]:
    del step
    sources: dict[str, str] = {}
    for item in hints.get("affectedPaths") or []:
        if not isinstance(item, dict):
            continue
        value = item.get("path") or item.get("glob") or item.get("value") or item.get("area")
        source = item.get("source")
        if value and source:
            normalized = normalize_repository_path(value)
            if normalized is not None:
                sources[_normalize_path(normalized)] = str(source)
    return sources


def _capabilities_from_hints(
    step: PlanStepDraft,
    hints: dict[str, Any],
    affected_paths: list[str],
    role: WorkPackageRole,
) -> list[str]:
    capabilities: list[str] = []
    for item in hints.get("requiredCapabilities") or []:
        if item:
            capability = str(item)
            if capability != "dependencies" or _dependency_capability_applies_to_step(step, affected_paths, role, hints):
                capabilities.append(capability)
    for item in hints.get("resourceLockHints") or []:
        if isinstance(item, dict):
            value = item.get("capability") or item.get("name") or item.get("value")
        else:
            value = item
        if value:
            capability = str(value)
            if capability != "dependencies" or _dependency_capability_applies_to_step(step, affected_paths, role, hints):
                capabilities.append(capability)
    return capabilities


def _resource_lock_hints_from_hints(
    step: PlanStepDraft,
    hints: dict[str, Any],
    affected_paths: list[str],
    role: WorkPackageRole,
) -> list[dict[str, Any]]:
    lock_hints: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in hints.get("resourceLockHints") or []:
        if isinstance(item, dict):
            hint = dict(item)
        elif item:
            hint = {"capability": str(item)}
        else:
            continue
        capability = str(hint.get("capability") or hint.get("name") or hint.get("value") or "").strip()
        if capability == "dependencies" and not _dependency_capability_applies_to_step(step, affected_paths, role, hints):
            continue
        key = json.dumps(hint, sort_keys=True, ensure_ascii=False, default=str)
        if key in seen:
            continue
        seen.add(key)
        lock_hints.append(hint)
    return lock_hints


def _dependency_capability_applies_to_step(
    step: PlanStepDraft,
    affected_paths: list[str],
    role: WorkPackageRole,
    hints: dict[str, Any],
) -> bool:
    if _step_touches_dependency_manifest(affected_paths):
        return True
    metadata = step.metadata or {}
    explicit_role = str(metadata.get("workPackageRole") or metadata.get("role") or role or "").lower()
    task_type = str(step.suggested_task_type or metadata.get("taskType") or metadata.get("task_type") or "").lower()
    if any(term in explicit_role for term in ("dependency", "dependencies", "package")):
        return True
    if any(term in task_type for term in ("dependency", "dependencies", "package")):
        return True
    text = "\n".join(
        str(part)
        for part in (
            step.id,
            step.title,
            step.description,
            step.expected_output,
            step.suggested_task_type,
            metadata.get("expectedOutput"),
            metadata.get("instructions"),
        )
        if part
    ).lower()
    if any(term in text for term in _DEPENDENCY_TEXT_TERMS):
        return True
    isolation = hints.get("isolationHints") if isinstance(hints.get("isolationHints"), dict) else {}
    hint_paths = affected_paths
    for item in isolation.get("affectedPaths") or isolation.get("affected_paths") or []:
        if item:
            hint_paths.append(str(item))
    return _step_touches_dependency_manifest(hint_paths)


def _step_touches_dependency_manifest(paths: Iterable[str]) -> bool:
    for path in paths:
        normalized = str(path).replace("\\", "/").lower().strip()
        filename = normalized.rsplit("/", 1)[-1]
        if filename in _DEPENDENCY_MANIFEST_NAMES:
            return True
        if filename.startswith("requirements") and filename.endswith(".txt"):
            return True
    return False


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
    if shared_capabilities and set(shared_capabilities) & _HIGH_RISK_CAPABILITIES:
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason=f"Both packages require high-risk capability: {', '.join(shared_capabilities)}.",
            severity="blocking",
        )
    owned_overlap = _path_overlap(_owned_paths(left), _owned_paths(right))
    if owned_overlap:
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason=f"Both packages own overlapping path: {owned_overlap}.",
            severity="blocking",
        )
    manifest_overlap = _path_overlap(_manifest_paths(left), _manifest_paths(right))
    if manifest_overlap and not (_dependency_or_config_package(left) and _dependency_or_config_package(right)):
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason=f"Manifest/lockfile path requires serialized ownership: {manifest_overlap}.",
            severity="blocking",
        )
    overlap = _path_overlap(_writable_affected_paths(left), _writable_affected_paths(right))
    if overlap:
        severity: ConflictSeverity = "blocking" if _contract_path(overlap) else "warning"
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason=f"Both packages may touch shared broad affected path: {overlap}.",
            severity=severity,
        )
    if shared_capabilities:
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason=f"Both packages require capability: {', '.join(shared_capabilities)}.",
            severity="warning",
        )
    if left.human_gate_required and right.human_gate_required:
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason="Both packages require human gates and should be reviewed before execution.",
            severity="warning",
        )
    if left.metadata.get("riskLevel") == "high" and right.metadata.get("riskLevel") == "high":
        return ExecutionPlanConflictEdge(
            left_package_id=left.id,
            right_package_id=right.id,
            reason="Both packages are high risk; review for resource overlap before parallel execution.",
            severity="warning",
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
    capacity = max(1, implementation_count or len(packages))
    if getattr(policy, "parallelization_mode", "balanced") == "maximize_safe":
        values.append(capacity)
    return max(1, min(max(values), capacity))


def _pack_parallel_waves(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    max_parallelism: int,
) -> tuple[list[ExecutionWaveDraft], list[WorkPackageDraft]]:
    package_by_id = {package.id: package for package in packages}
    hard_edges = [
        edge
        for edge in edges
        if _edge_is_hard(edge)
        and edge.upstream_package_id in package_by_id
        and edge.downstream_package_id in package_by_id
    ]
    upstream_by_package: dict[str, set[str]] = {package.id: set() for package in packages}
    for edge in hard_edges:
        upstream_by_package[edge.downstream_package_id].add(edge.upstream_package_id)
    unscheduled = {package.id for package in packages}
    scheduled: set[str] = set()
    waves: list[ExecutionWaveDraft] = []
    package_to_wave: dict[str, str] = {}
    limit = max(1, max_parallelism)
    while unscheduled:
        ready = sorted(
            [package_id for package_id in unscheduled if upstream_by_package[package_id] <= scheduled],
            key=lambda package_id: _wave_package_priority(package_by_id[package_id], hard_edges),
        )
        if not ready:
            raise ExecutionPlanCompilerError("WorkPackage dependencies contain a cycle")
        selected: list[str] = []
        for package_id in ready:
            if len(selected) >= limit:
                break
            candidate = package_by_id[package_id]
            if any(not _packages_can_share_wave(candidate, package_by_id[selected_id], conflict_edges) for selected_id in selected):
                continue
            selected.append(package_id)
        if not selected:
            selected = [ready[0]]
        wave_id = f"wave-{len(waves)}"
        waves.append(
            ExecutionWaveDraft(
                id=wave_id,
                index=len(waves),
                package_ids=selected,
                max_parallelism=limit,
            )
        )
        for package_id in selected:
            package_to_wave[package_id] = wave_id
            unscheduled.remove(package_id)
            scheduled.add(package_id)
    return [*waves], [replace(package, parallel_group=package_to_wave.get(package.id)) for package in packages]


def _compute_waves(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    max_parallelism: int,
) -> tuple[list[ExecutionWaveDraft], list[WorkPackageDraft]]:
    return _pack_parallel_waves(packages, edges, [], max_parallelism)


def _inject_integration_packages(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    waves: list[ExecutionWaveDraft],
) -> tuple[list[WorkPackageDraft], list[ExecutionPlanDependencyEdge], ExecutionPlanIntegrationDraft]:
    del waves
    package_by_id = {package.id: package for package in packages}
    if "pkg-integration" in package_by_id or "pkg-verification" in package_by_id:
        return packages, edges, ExecutionPlanIntegrationDraft(required=False)
    parallel_implementation_ids = _independent_implementation_package_ids(packages, edges)
    if len(parallel_implementation_ids) < 2:
        return packages, edges, ExecutionPlanIntegrationDraft(required=False)
    first_parallel_metadata = dict(package_by_id[parallel_implementation_ids[0]].metadata)
    integration_metadata = {
        key: first_parallel_metadata[key]
        for key in ("specFreezeId", "specVersion", "allowedContractChanges", "mustNotModify")
        if key in first_parallel_metadata
    }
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
        metadata=integration_metadata,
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
        metadata=dict(integration_metadata),
    )
    next_edges = list(edges)
    for package_id in parallel_implementation_ids:
        next_edges.append(
            ExecutionPlanDependencyEdge(
                upstream_package_id=package_id,
                downstream_package_id=integration.id,
                type="integration",
                reason="Parallel implementation packages converge before integration.",
            )
        )
    next_edges.append(
        ExecutionPlanDependencyEdge(
            upstream_package_id=integration.id,
            downstream_package_id=verification.id,
            type="verification",
            reason="Verification runs after integration.",
        )
    )
    next_packages = _apply_package_dependencies([*packages, infer_package_ownership(integration), infer_package_ownership(verification)], next_edges)
    return next_packages, next_edges, ExecutionPlanIntegrationDraft(
        required=True,
        integration_package_id=integration.id,
        verification_package_id=verification.id,
    )


def _independent_implementation_package_ids(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
) -> list[str]:
    implementation_ids = [package.id for package in packages if package.role == "implementation"]
    if len(implementation_ids) < 2:
        return []
    hard_reachability = _hard_reachability(edges, set(implementation_ids))
    independent: list[str] = []
    for package_id in implementation_ids:
        if any(
            package_id in hard_reachability.get(other_id, set()) or other_id in hard_reachability.get(package_id, set())
            for other_id in independent
        ):
            continue
        independent.append(package_id)
    return independent if len(independent) >= 2 else []


def _hard_reachability(edges: list[ExecutionPlanDependencyEdge], package_ids: set[str]) -> dict[str, set[str]]:
    downstream: dict[str, list[str]] = defaultdict(list)
    for edge in _hard_dependency_edges(edges):
        downstream[edge.upstream_package_id].append(edge.downstream_package_id)
    reachability = {package_id: set() for package_id in package_ids}
    for package_id in package_ids:
        queue = deque(downstream.get(package_id, []))
        while queue:
            child_id = queue.popleft()
            if child_id in reachability[package_id]:
                continue
            reachability[package_id].add(child_id)
            queue.extend(downstream.get(child_id, []))
    return reachability


def _wave_package_priority(
    package: WorkPackageDraft,
    hard_edges: list[ExecutionPlanDependencyEdge],
) -> tuple[int, int, tuple[int, str]]:
    role_priority = {"spec": 0, "contract": 0, "implementation": 2, "verification": 3, "integration": 4}
    if package.role == "verification" and package.task_type == "acceptance_test_skeleton":
        role_value = 1
    else:
        role_value = role_priority.get(package.role, 5)
    fan_out = sum(1 for edge in hard_edges if edge.upstream_package_id == package.id)
    return (role_value, -fan_out, _package_order(package))


def _packages_can_share_wave(
    left: WorkPackageDraft,
    right: WorkPackageDraft,
    conflict_edges: list[ExecutionPlanConflictEdge],
) -> bool:
    for conflict in conflict_edges:
        if conflict.severity != "blocking":
            continue
        if {conflict.left_package_id, conflict.right_package_id} == {left.id, right.id}:
            return False
    return not _resource_hints_conflict(left, right)


def _metadata_path_list(package: WorkPackageDraft, key: str) -> list[str]:
    value = package.metadata.get(key)
    if isinstance(value, list):
        return _dedupe(str(item) for item in value if item)
    return []


def _owned_paths(package: WorkPackageDraft) -> list[str]:
    return _metadata_path_list(package, "ownedPaths")


def _read_only_paths(package: WorkPackageDraft) -> list[str]:
    return _metadata_path_list(package, "readOnlyPaths")


def _integration_only_paths(package: WorkPackageDraft) -> list[str]:
    return _metadata_path_list(package, "integrationOnlyPaths")


def _must_not_modify_paths(package: WorkPackageDraft) -> list[str]:
    return _metadata_path_list(package, "mustNotModify")


def _writable_affected_paths(package: WorkPackageDraft) -> list[str]:
    read_only = {_normalize_path(path) for path in [*_read_only_paths(package), *_integration_only_paths(package), *_must_not_modify_paths(package)]}
    return [path for path in package.affected_paths if _normalize_path(path) not in read_only]


def _manifest_paths(package: WorkPackageDraft) -> list[str]:
    read_only = {_normalize_path(path) for path in [*_read_only_paths(package), *_integration_only_paths(package), *_must_not_modify_paths(package)]}
    writable_affected = [path for path in package.affected_paths if _normalize_path(path) not in read_only]
    return [path for path in [*_owned_paths(package), *writable_affected] if _dependency_manifest_path(path)]


def _dependency_manifest_path(path: str) -> bool:
    normalized = str(path).replace("\\", "/").lower().strip().strip("/")
    if _broad_path(normalized):
        return False
    filename = normalized.rsplit("/", 1)[-1]
    return filename in _DEPENDENCY_MANIFEST_NAMES or (filename.startswith("requirements") and filename.endswith(".txt"))


def _dependency_or_config_package(package: WorkPackageDraft) -> bool:
    capabilities = {str(item).lower() for item in package.required_capabilities}
    if capabilities & {"dependencies", "dependency", "package_install", "config", "configuration"}:
        return True
    text = " ".join(
        str(part)
        for part in (package.id, package.title, package.description, package.task_type or "", package.role)
        if part
    ).lower()
    return any(term in text for term in _DEPENDENCY_TEXT_TERMS) or any(
        term in text for term in ("dependency", "dependencies", "package", "config", "configuration")
    )


def _resource_hints_conflict(left: WorkPackageDraft, right: WorkPackageDraft) -> bool:
    for left_hint in left.resource_lock_hints:
        for right_hint in right.resource_lock_hints:
            if not _resource_hint_modes_conflict(_resource_hint_mode(left_hint), _resource_hint_mode(right_hint)):
                continue
            left_key = _resource_hint_key(left_hint)
            right_key = _resource_hint_key(right_hint)
            if left_key and left_key == right_key:
                return True
            if _path_overlap(_hint_paths([left_hint]), _hint_paths([right_hint])):
                return True
    return False


def _resource_hint_mode(hint: dict[str, Any]) -> str:
    return "shared" if str(hint.get("mode") or "").strip().lower() == "shared" else "exclusive"


def _resource_hint_modes_conflict(left_mode: str, right_mode: str) -> bool:
    return left_mode != "shared" or right_mode != "shared"


def _resource_hint_key(hint: dict[str, Any]) -> str | None:
    value = hint.get("resource_key") or hint.get("resourceKey") or hint.get("capability") or hint.get("name") or hint.get("value")
    if value is None:
        return None
    normalized = str(value).replace("\\", "/").strip().strip("/").lower()
    for suffix in ("/**", "/*"):
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)]
    return normalized or None


def _hint_paths(hints: list[dict[str, Any]]) -> list[str]:
    paths: list[str] = []
    for hint in hints:
        value = hint.get("path") or hint.get("glob") or hint.get("resourcePath") or hint.get("resource_path")
        if value:
            paths.append(str(value))
            continue
        resource_key = hint.get("resource_key") or hint.get("resourceKey")
        if resource_key is None:
            continue
        key = str(resource_key).strip()
        if key.lower().startswith("path:"):
            paths.append(key.split(":", 1)[1])
    return paths


def _edge_is_hard(edge: ExecutionPlanDependencyEdge) -> bool:
    return edge.hardness == "hard" and edge.type != "soft_order"


def _hard_dependency_edges(edges: list[ExecutionPlanDependencyEdge]) -> list[ExecutionPlanDependencyEdge]:
    return [edge for edge in edges if _edge_is_hard(edge)]


def _apply_package_dependencies(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
) -> list[WorkPackageDraft]:
    dependencies_by_package: dict[str, list[str]] = defaultdict(list)
    for edge in _hard_dependency_edges(edges):
        dependencies_by_package[edge.downstream_package_id].append(edge.upstream_package_id)
    return [replace(package, dependencies=_dedupe(dependencies_by_package.get(package.id, []))) for package in packages]


def _dedupe_dependency_edges(edges: list[ExecutionPlanDependencyEdge]) -> list[ExecutionPlanDependencyEdge]:
    seen: set[tuple[str, str, str, str]] = set()
    result: list[ExecutionPlanDependencyEdge] = []
    for edge in edges:
        key = (edge.upstream_package_id, edge.downstream_package_id, edge.type, edge.hardness)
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


def _broad_path(path: str) -> bool:
    normalized = path.replace("\\", "/").strip().strip("/").lower()
    return normalized.endswith("/**") or normalized.endswith("/*")


def _contract_path(path: str) -> bool:
    if _broad_path(path):
        return False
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

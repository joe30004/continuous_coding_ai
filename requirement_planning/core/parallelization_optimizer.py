from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

from .repository_paths import repository_subtree_strictly_contains
from .types import (
    ExecutionPlanConflictEdge,
    ExecutionPlanDependencyEdge,
    FinalPlan,
    PlanningPolicy,
    WorkPackageDraft,
)

LIGHTWEIGHT_CONTRACT_PACKAGE_ID = "pkg-lightweight-contract"
LIGHTWEIGHT_CONTRACT_ARTIFACT = "lightweightContract"
_BLOCKING_TERMS = (
    "auth",
    "authentication",
    "authorization",
    "security",
    "payment",
    "billing",
    "api",
    "contract",
    "database",
    "db",
    "migration",
    "migrations",
    "model",
    "schema",
    "manifest",
    "lockfile",
    "package.json",
    "package-lock",
    "package-lock.json",
    "pnpm-lock",
    "pnpm-lock.yaml",
    "yarn.lock",
    "requirements.txt",
    "pyproject.toml",
    "poetry.lock",
    "cargo.toml",
    "cargo.lock",
    "go.mod",
    "go.sum",
)
_CONTRACTABLE_ROLES = {"implementation", "verification"}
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
_ENTRYPOINT_ROUTE_TERMS = (
    "app.",
    "/app.",
    "route",
    "routes",
    "router",
    "entrypoint",
    "main.",
    "index.",
)
_READ_ONLY_ROLES = {"spec", "contract", "verification"}
_OWNERSHIP_METADATA_KEYS = (
    "ownedPaths",
    "readOnlyPaths",
    "integrationOnlyPaths",
    "mustNotModify",
)
_SKIP_MESSAGES = {
    "non_contractable_role": "Only implementation/verification ordering that can proceed from a shared contract may be softened.",
    "human_gate_required": "A package requires a human gate, so the dependency must remain hard.",
    "high_risk_package": "A high-risk package keeps its original hard ordering.",
    "blocking_conflict": "A blocking conflict requires serial execution.",
    "high_risk_capability": "High-risk capabilities require the dependency to remain hard.",
    "blocking_artifact": "Database/API/security/manifest/contract artifacts require hard ordering.",
    "same_exact_path": "Both packages write the same exact path, so parallel execution would likely conflict.",
    "explicit_manifest_write": "Explicit manifest or lockfile writes require hard ordering.",
    "final_gate_required": "Final integration or verification gates must remain hard.",
}


@dataclass(frozen=True)
class ParallelizationOptimizationResult:
    packages: list[WorkPackageDraft]
    edges: list[ExecutionPlanDependencyEdge]
    conflict_edges: list[ExecutionPlanConflictEdge]
    diagnostics: dict[str, Any]


def infer_package_ownership(package: WorkPackageDraft) -> WorkPackageDraft:
    metadata = dict(package.metadata)
    explicit_owned = "ownedPaths" in metadata or "owned_paths" in metadata
    explicit_read_only = "readOnlyPaths" in metadata or "read_only_paths" in metadata
    explicit_integration_only = "integrationOnlyPaths" in metadata or "integration_only_paths" in metadata

    read_only_paths = _metadata_paths(metadata, "readOnlyPaths", "read_only_paths")
    integration_only_paths = _metadata_paths(metadata, "integrationOnlyPaths", "integration_only_paths")
    must_not_modify = _metadata_paths(metadata, "mustNotModify", "must_not_modify")
    owned_paths = _metadata_paths(metadata, "ownedPaths", "owned_paths")
    explicit_owned_paths = list(owned_paths) if explicit_owned else []

    if explicit_owned_paths:
        read_only_paths = [
            path
            for path in read_only_paths
            if not any(
                repository_subtree_strictly_contains(path, owned_path)
                for owned_path in explicit_owned_paths
            )
        ]
        integration_only_paths = [
            path
            for path in integration_only_paths
            if not any(
                repository_subtree_strictly_contains(path, owned_path)
                for owned_path in explicit_owned_paths
            )
        ]

    manifest_paths = [path for path in package.affected_paths if _dependency_manifest_path(path)]
    dependency_package = _dependency_or_config_package(package)
    if manifest_paths and not dependency_package:
        must_not_modify = _dedupe(
            [
                *must_not_modify,
                *(
                    path
                    for path in manifest_paths
                    if not any(_normalize_path(path) == _normalize_path(owned) for owned in explicit_owned_paths)
                ),
            ]
        )
    elif manifest_paths and dependency_package and not explicit_owned:
        owned_paths = _dedupe([*owned_paths, *manifest_paths])

    if not explicit_owned:
        excluded = {_normalize_path(path) for path in [*read_only_paths, *integration_only_paths, *must_not_modify]}
        inferred_owned: list[str] = []
        inferred_read_only: list[str] = []
        inferred_integration_only: list[str] = []
        for path in package.affected_paths:
            normalized = _normalize_path(path)
            if not normalized or normalized in excluded:
                continue
            if _broad_path(path):
                if package.role in _READ_ONLY_ROLES and not explicit_read_only:
                    inferred_read_only.append(path)
                continue
            if _entrypoint_or_route_path(path) and package.role != "integration":
                if not explicit_integration_only:
                    inferred_integration_only.append(path)
                continue
            if package.role in _READ_ONLY_ROLES:
                if not explicit_read_only:
                    inferred_read_only.append(path)
                continue
            inferred_owned.append(path)
        owned_paths = _dedupe([*owned_paths, *inferred_owned])
        read_only_paths = _dedupe([*read_only_paths, *inferred_read_only])
        integration_only_paths = _dedupe([*integration_only_paths, *inferred_integration_only])

    metadata["ownedPaths"] = owned_paths
    if explicit_owned_paths:
        metadata["explicitOwnedPaths"] = _dedupe(explicit_owned_paths)
    metadata["readOnlyPaths"] = read_only_paths
    metadata["integrationOnlyPaths"] = integration_only_paths
    if not must_not_modify and metadata.get("specFreezeId"):
        must_not_modify = ["approved endpoint names", "approved status names", "approved repository method signatures"]
    metadata["mustNotModify"] = must_not_modify
    metadata["parallelizable"] = bool(metadata.get("parallelizable", _parallelizable_by_default(package, owned_paths)))
    metadata.setdefault("parallelizationRationale", _parallelization_rationale(package, owned_paths, read_only_paths, must_not_modify))

    resource_lock_hints = _merge_resource_lock_hints(
        package.resource_lock_hints,
        resource_locks_from_owned_paths(owned_paths, package.required_capabilities),
    )
    return replace(package, metadata=metadata, resource_lock_hints=resource_lock_hints)


def normalize_manifest_ownership(
    packages: list[WorkPackageDraft],
    *,
    mode: str = "balanced",
) -> list[WorkPackageDraft]:
    manifest_packages: dict[str, list[WorkPackageDraft]] = {}
    for package in packages:
        for path in _manifest_paths_for_package(package):
            manifest_packages.setdefault(_normalize_path(path), []).append(package)

    normalized_by_id = {package.id: package for package in packages}
    for normalized_path, owners in manifest_packages.items():
        if len(owners) < 2:
            continue
        explicit_owners = [package for package in owners if _explicitly_owns_manifest(package, normalized_path)]
        if len(explicit_owners) > 1:
            continue
        dependency_owners = [
            package
            for package in owners
            if _dependency_or_config_package(package) and not _broad_context_manifest(package, normalized_path)
        ]
        keep_owner_id: str | None = None
        if explicit_owners:
            keep_owner_id = explicit_owners[0].id
        elif len(dependency_owners) == 1:
            keep_owner_id = dependency_owners[0].id
        elif mode == "maximize_safe" and dependency_owners:
            keep_owner_id = sorted(dependency_owners, key=_package_order_key)[0].id

        for package in owners:
            current = normalized_by_id[package.id]
            if package.id == keep_owner_id and _dependency_or_config_package(current):
                current = _ensure_manifest_owned(current, normalized_path)
            elif not _explicitly_owns_manifest(current, normalized_path):
                current = _demote_manifest_ownership(current, normalized_path)
            normalized_by_id[package.id] = current

    return [normalized_by_id[package.id] for package in packages]


def _manifest_paths_for_package(package: WorkPackageDraft) -> list[str]:
    metadata = package.metadata
    return [
        path
        for path in _dedupe(
            [
                *package.affected_paths,
                *_metadata_paths(metadata, "ownedPaths", "owned_paths"),
                *_metadata_paths(metadata, "readOnlyPaths", "read_only_paths"),
                *_metadata_paths(metadata, "integrationOnlyPaths", "integration_only_paths"),
                *_metadata_paths(metadata, "mustNotModify", "must_not_modify"),
            ]
        )
        if _dependency_manifest_path(path)
    ]


def _explicit_manifest_owned_paths(package: WorkPackageDraft) -> list[str]:
    metadata = package.metadata
    if "explicitOwnedPaths" in metadata or "explicit_owned_paths" in metadata:
        return _metadata_paths(metadata, "explicitOwnedPaths", "explicit_owned_paths")
    if "ownedPaths" in metadata or "owned_paths" in metadata:
        return _metadata_paths(metadata, "ownedPaths", "owned_paths")
    return []


def _explicitly_owns_manifest(package: WorkPackageDraft, normalized_path: str) -> bool:
    return any(
        _normalize_path(path) == normalized_path and _dependency_manifest_path(path)
        for path in _explicit_manifest_owned_paths(package)
    )


def _broad_context_manifest(package: WorkPackageDraft, normalized_path: str) -> bool:
    sources = package.metadata.get("affectedPathSources")
    if not isinstance(sources, dict):
        return False
    source = sources.get(normalized_path)
    return str(source or "").lower() == "broad_context"


def _ensure_manifest_owned(package: WorkPackageDraft, normalized_path: str) -> WorkPackageDraft:
    metadata = dict(package.metadata)
    label = _manifest_path_label(package, normalized_path)
    owned_paths = _dedupe([*_metadata_paths(metadata, "ownedPaths", "owned_paths"), label])
    metadata["ownedPaths"] = owned_paths
    metadata["readOnlyPaths"] = _remove_normalized_path(_metadata_paths(metadata, "readOnlyPaths", "read_only_paths"), normalized_path)
    metadata["integrationOnlyPaths"] = _remove_normalized_path(
        _metadata_paths(metadata, "integrationOnlyPaths", "integration_only_paths"),
        normalized_path,
    )
    metadata["mustNotModify"] = _remove_normalized_path(_metadata_paths(metadata, "mustNotModify", "must_not_modify"), normalized_path)
    return _replace_ownership_metadata(package, metadata, owned_paths)


def _demote_manifest_ownership(package: WorkPackageDraft, normalized_path: str) -> WorkPackageDraft:
    metadata = dict(package.metadata)
    label = _manifest_path_label(package, normalized_path)
    owned_paths = _remove_normalized_path(_metadata_paths(metadata, "ownedPaths", "owned_paths"), normalized_path)
    read_only_paths = _metadata_paths(metadata, "readOnlyPaths", "read_only_paths")
    integration_only_paths = _metadata_paths(metadata, "integrationOnlyPaths", "integration_only_paths")
    must_not_modify = _metadata_paths(metadata, "mustNotModify", "must_not_modify")
    non_writable = {_normalize_path(path) for path in [*read_only_paths, *integration_only_paths, *must_not_modify]}
    if normalized_path not in non_writable:
        must_not_modify = _dedupe([*must_not_modify, label])
    metadata["ownedPaths"] = owned_paths
    metadata["readOnlyPaths"] = read_only_paths
    metadata["integrationOnlyPaths"] = integration_only_paths
    metadata["mustNotModify"] = must_not_modify
    return _replace_ownership_metadata(package, metadata, owned_paths, demoted_paths={normalized_path})


def _replace_ownership_metadata(
    package: WorkPackageDraft,
    metadata: dict[str, Any],
    owned_paths: list[str],
    *,
    demoted_paths: set[str] | None = None,
) -> WorkPackageDraft:
    generated_owned_path_locks = resource_locks_from_owned_paths(owned_paths, package.required_capabilities)
    resource_lock_hints = _merge_resource_lock_hints(
        _non_generated_resource_lock_hints(package.resource_lock_hints, demoted_paths or set()),
        generated_owned_path_locks,
    )
    return replace(package, metadata=metadata, resource_lock_hints=resource_lock_hints)


def _non_generated_resource_lock_hints(
    hints: Iterable[dict[str, Any]],
    demoted_paths: set[str],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for hint in hints or []:
        if not isinstance(hint, dict):
            continue
        if hint.get("reason") == "owned_path":
            path = str(hint.get("path") or "")
            resource_key = str(hint.get("resourceKey") or "")
            if not demoted_paths or _normalize_path(path) in demoted_paths or resource_key in {
                f"path:{path}",
                f"path:{_normalize_path(path)}",
            }:
                continue
        result.append(dict(hint))
    return result


def _remove_normalized_path(paths: list[str], normalized_path: str) -> list[str]:
    return [path for path in paths if _normalize_path(path) != normalized_path]


def _manifest_path_label(package: WorkPackageDraft, normalized_path: str) -> str:
    for path in _manifest_paths_for_package(package):
        if _normalize_path(path) == normalized_path:
            return path
    return normalized_path


def resource_locks_from_owned_paths(
    owned_paths: Iterable[str],
    required_capabilities: Iterable[str],
) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    capabilities = {str(item).strip() for item in required_capabilities if str(item).strip()}
    if "dependencies" not in capabilities:
        for path in _dedupe(path for path in owned_paths if path and not _broad_path(path)):
            hints.append(
                {
                    "resourceKey": f"path:{path}",
                    "path": path,
                    "mode": "exclusive",
                    "reason": "owned_path",
                    "lockType": "path",
                }
            )
    for capability in sorted(capabilities & _HIGH_RISK_CAPABILITIES):
        hints.append({"capability": capability, "reason": "required_capability"})
    return _merge_resource_lock_hints(hints)


def optimize_execution_plan_parallelism(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    plan: FinalPlan,
    policy: PlanningPolicy,
) -> ParallelizationOptimizationResult:
    mode = getattr(policy, "parallelization_mode", "balanced")
    if mode == "conservative":
        return ParallelizationOptimizationResult(
            packages=packages,
            edges=edges,
            conflict_edges=conflict_edges,
            diagnostics={
                "parallelizationMode": mode,
                "optimizerProfile": "conservative_skip",
                "lightweightContract": {
                    "created": False,
                    "artifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
                    "transformedEdges": [],
                    "skippedEdges": [],
                    "mode": mode,
                    "reason": "Parallelization optimization skipped by conservative mode.",
                },
            },
        )
    if mode == "maximize_safe":
        packages, edges, conflict_edges, maximize_safe_diagnostics = _downgrade_safe_artifact_conflicts_for_maximize_safe(
            packages,
            edges,
            conflict_edges,
        )
        return _optimize_contract_transform(
            packages,
            edges,
            conflict_edges,
            plan,
            mode=mode,
            maximize_safe_diagnostics=maximize_safe_diagnostics,
        )
    return _optimize_contract_transform(packages, edges, conflict_edges, plan, mode=mode)


def _optimize_contract_transform(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    plan: FinalPlan,
    *,
    mode: str,
    maximize_safe_diagnostics: dict[str, Any] | None = None,
) -> ParallelizationOptimizationResult:
    skipped: list[dict[str, Any]] = []
    transformed: list[dict[str, Any]] = []
    package_by_id = {package.id: package for package in packages}
    spec_gate_package = _spec_freeze_gate_package(packages)
    blocking_pairs = {
        frozenset((conflict.left_package_id, conflict.right_package_id))
        for conflict in conflict_edges
        if conflict.severity == "blocking"
    }
    candidate_incoming_counts: dict[str, int] = {}
    for edge in edges:
        if _edge_can_be_softened(edge):
            candidate_incoming_counts[edge.downstream_package_id] = candidate_incoming_counts.get(edge.downstream_package_id, 0) + 1
    eligible_pairs: set[str] = set()
    next_edges: list[ExecutionPlanDependencyEdge] = []
    gate_package_id = spec_gate_package.id if spec_gate_package is not None else LIGHTWEIGHT_CONTRACT_PACKAGE_ID
    for edge in edges:
        if not _edge_can_be_softened(edge):
            next_edges.append(edge)
            continue
        upstream = package_by_id.get(edge.upstream_package_id)
        downstream = package_by_id.get(edge.downstream_package_id)
        if upstream is None or downstream is None:
            next_edges.append(edge)
            continue
        skip_reason = _skip_reason_for_edge(upstream, downstream, blocking_pairs, candidate_incoming_counts, mode=mode)
        if skip_reason:
            skipped.append(
                {
                    "upstreamPackageId": upstream.id,
                    "downstreamPackageId": downstream.id,
                    "reason": skip_reason,
                    "message": _SKIP_MESSAGES[skip_reason],
                }
            )
            next_edges.append(edge)
            continue
        eligible_pairs.update((upstream.id, downstream.id))
        transformed.append(
            {
                "upstreamPackageId": upstream.id,
                "downstreamPackageId": downstream.id,
                "originalType": edge.type,
                "originalHardness": edge.hardness,
                "newType": "soft_order",
                "newHardness": "soft",
                "reason": "implementation_chain_can_share_lightweight_contract",
            }
        )
        metadata = dict(edge.metadata)
        metadata.update(
            {
                "originalType": edge.type,
                "originalHardness": edge.hardness,
                "parallelizationTransform": "lightweight_contract",
                "transformReason": "Implementation ordering can be replaced by a shared lightweight contract.",
                "contractGatePackageId": gate_package_id,
            }
        )
        next_edges.append(
            replace(
                edge,
                type="soft_order",
                hardness="soft",
                reason=edge.reason or "Original implementation order retained as a non-blocking soft ordering hint.",
                metadata=metadata,
            )
        )
    if maximize_safe_diagnostics is not None:
        participants = set(maximize_safe_diagnostics.get("contractParticipants", []))
        known_participants = [package_id for package_id in participants if package_id in package_by_id]
        for package_id in sorted(known_participants, key=lambda item: _package_order_key(package_by_id[item])):
            if not _is_final_gate_package(package_by_id[package_id]):
                eligible_pairs.add(package_id)
    if maximize_safe_diagnostics is not None:
        maximize_safe_diagnostics["contractParticipants"] = sorted(
            [package_id for package_id in eligible_pairs if package_id in package_by_id],
            key=lambda item: _package_order_key(package_by_id[item]),
        )
    diagnostics = _contract_transform_diagnostics(mode, transformed, skipped, spec_gate_package, maximize_safe_diagnostics)
    if not eligible_pairs:
        return ParallelizationOptimizationResult(
            packages=packages,
            edges=next_edges,
            conflict_edges=conflict_edges,
            diagnostics=diagnostics,
        )

    if spec_gate_package is not None:
        existing_gate_edges = {
            edge.downstream_package_id
            for edge in next_edges
            if edge.upstream_package_id == spec_gate_package.id and edge.hardness == "hard" and edge.type != "soft_order"
        }
        for package_id in sorted(eligible_pairs - existing_gate_edges, key=lambda item: _package_order_key(package_by_id[item])):
            next_edges.append(
                ExecutionPlanDependencyEdge(
                    upstream_package_id=spec_gate_package.id,
                    downstream_package_id=package_id,
                    type="contract",
                    hardness="hard",
                    reason="Implementation package starts after the reused Spec Freeze contract gate.",
                    metadata={"parallelizationTransform": "lightweight_contract", "contractGatePackageId": spec_gate_package.id},
                )
            )
        return ParallelizationOptimizationResult(
            packages=packages,
            edges=next_edges,
            conflict_edges=conflict_edges,
            diagnostics=diagnostics,
        )

    participant_packages = [package_by_id[package_id] for package_id in sorted(eligible_pairs, key=lambda item: _package_order_key(package_by_id[item]))]
    contract_package = _build_contract_package(plan, participant_packages, transformed)
    if contract_package.id not in package_by_id:
        next_packages = [contract_package, *packages]
    else:
        next_packages = packages
    for package_id in sorted(eligible_pairs, key=lambda item: _package_order_key(package_by_id[item])):
        next_edges.append(
            ExecutionPlanDependencyEdge(
                upstream_package_id=contract_package.id,
                downstream_package_id=package_id,
                type="contract",
                hardness="hard",
                reason="Implementation package starts after the lightweight contract is defined.",
                metadata={"parallelizationTransform": "lightweight_contract", "contractGatePackageId": contract_package.id},
            )
        )
    diagnostics["lightweightContract"].update(
        {
            "created": True,
            "packageId": contract_package.id,
            "contractGate": "lightweight_contract",
        }
    )
    return ParallelizationOptimizationResult(
        packages=next_packages,
        edges=next_edges,
        conflict_edges=conflict_edges,
        diagnostics=diagnostics,
    )


def _edge_can_be_softened(edge: ExecutionPlanDependencyEdge) -> bool:
    return edge.hardness == "hard" and edge.type == "finish_to_start"


def _contract_transform_diagnostics(
    mode: str,
    transformed: list[dict[str, Any]],
    skipped: list[dict[str, Any]],
    spec_gate_package: WorkPackageDraft | None,
    maximize_safe_diagnostics: dict[str, Any] | None,
) -> dict[str, Any]:
    lightweight = {
        "created": False,
        "contractGate": "spec_freeze" if spec_gate_package is not None else None,
        "reusedPackageId": spec_gate_package.id if spec_gate_package is not None else None,
        "artifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
        "transformedEdges": transformed,
        "skippedEdges": skipped,
    }
    if spec_gate_package is not None and transformed:
        lightweight["contractGate"] = "spec_freeze"
    diagnostics: dict[str, Any] = {
        "parallelizationMode": mode,
        "optimizerProfile": "maximize_safe_rewrite" if mode == "maximize_safe" else "contract_transform",
        "lightweightContract": lightweight,
    }
    if maximize_safe_diagnostics is not None:
        diagnostics["maximizeSafeRewrite"] = maximize_safe_diagnostics
    return diagnostics


def _skip_reason_for_edge(
    upstream: WorkPackageDraft,
    downstream: WorkPackageDraft,
    blocking_pairs: set[frozenset[str]],
    candidate_incoming_counts: dict[str, int],
    *,
    mode: str,
) -> str | None:
    if upstream.role not in _CONTRACTABLE_ROLES or downstream.role not in _CONTRACTABLE_ROLES:
        return "non_contractable_role"
    if upstream.role == "verification" and downstream.role == "implementation":
        return "non_contractable_role"
    if downstream.role == "verification" and candidate_incoming_counts.get(downstream.id, 0) > 1:
        return "non_contractable_role"
    blocker = _true_hard_blocker_reason(upstream, downstream, include_explicit_manifest_write=mode == "maximize_safe")
    if blocker:
        return blocker
    if mode != "maximize_safe" and _same_exact_path(_owned_paths(upstream), _owned_paths(downstream)):
        return "same_exact_path"
    if mode != "maximize_safe" and (_has_blocking_terms(upstream) or _has_blocking_terms(downstream)):
        return "blocking_artifact"
    if frozenset((upstream.id, downstream.id)) in blocking_pairs:
        return "blocking_conflict"
    return None


def _downgrade_safe_artifact_conflicts_for_maximize_safe(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
) -> tuple[list[WorkPackageDraft], list[ExecutionPlanDependencyEdge], list[ExecutionPlanConflictEdge], dict[str, Any]]:
    package_by_id = {package.id: package for package in packages}
    downgraded_pairs: set[frozenset[str]] = set()
    downgraded_conflicts: list[dict[str, Any]] = []
    preserved_hard_blockers: list[dict[str, Any]] = []
    next_conflicts: list[ExecutionPlanConflictEdge] = []
    contract_participants: set[str] = set()
    for conflict in conflict_edges:
        if conflict.severity != "blocking":
            next_conflicts.append(conflict)
            continue
        left = package_by_id.get(conflict.left_package_id)
        right = package_by_id.get(conflict.right_package_id)
        if left is None or right is None:
            next_conflicts.append(conflict)
            continue
        can_downgrade, reason = _is_downgradeable_artifact_conflict(left, right, conflict)
        if not can_downgrade:
            preserved_hard_blockers.append(
                {
                    "leftPackageId": left.id,
                    "rightPackageId": right.id,
                    "reason": conflict.reason,
                    "preservationReason": reason,
                }
            )
            next_conflicts.append(conflict)
            continue
        pair = _conflict_pair(conflict)
        downgraded_pairs.add(pair)
        contract_participants.update(pair)
        downgraded_conflicts.append(
            {
                "leftPackageId": left.id,
                "rightPackageId": right.id,
                "reason": conflict.reason,
                "downgradedTo": "warning",
                "downgradeReason": reason,
            }
        )
        next_conflicts.append(replace(conflict, severity="warning"))

    removed_serialization_edges: list[dict[str, Any]] = []
    next_edges: list[ExecutionPlanDependencyEdge] = []
    for edge in edges:
        edge_pair = frozenset((edge.upstream_package_id, edge.downstream_package_id))
        if edge.type == "conflict_serialization" and edge.hardness == "hard" and edge_pair in downgraded_pairs:
            removed_serialization_edges.append(
                {
                    "upstreamPackageId": edge.upstream_package_id,
                    "downstreamPackageId": edge.downstream_package_id,
                    "reason": edge.reason,
                    "removedReason": "safe_artifact_conflict_downgraded",
                }
            )
            continue
        next_edges.append(edge)

    next_packages = [_relax_downgraded_conflict_locks(package, downgraded_pairs) for package in packages]
    return (
        next_packages,
        next_edges,
        next_conflicts,
        {
            "enabled": True,
            "downgradedConflicts": downgraded_conflicts,
            "removedSerializationEdges": removed_serialization_edges,
            "preservedHardBlockers": preserved_hard_blockers,
            "contractParticipants": sorted(contract_participants, key=lambda item: _package_order_key(package_by_id[item])),
        },
    )


def _relax_downgraded_conflict_locks(
    package: WorkPackageDraft,
    downgraded_pairs: set[frozenset[str]],
) -> WorkPackageDraft:
    if not any(package.id in pair for pair in downgraded_pairs):
        return package
    generated_path_keys = {
        f"path:{path}"
        for path in _owned_paths(package)
        if path and _broad_context_path(package, path)
    }
    if not generated_path_keys:
        return package
    hints = []
    changed = False
    for hint in package.resource_lock_hints:
        resource_key = str(hint.get("resourceKey") or hint.get("resource_key") or "")
        if hint.get("reason") == "owned_path" and resource_key in generated_path_keys:
            changed = True
            continue
        hints.append(hint)
    return replace(package, resource_lock_hints=hints) if changed else package


def _is_downgradeable_artifact_conflict(
    left: WorkPackageDraft,
    right: WorkPackageDraft,
    conflict: ExecutionPlanConflictEdge,
) -> tuple[bool, str]:
    blocker = _true_hard_blocker_reason(left, right, conflict)
    if blocker:
        return False, blocker
    if left.role not in _CONTRACTABLE_ROLES or right.role not in _CONTRACTABLE_ROLES:
        return False, "non_contractable_role"
    if _is_final_gate_package(left) or _is_final_gate_package(right):
        return False, "final_gate_required"
    reason = conflict.reason.lower()
    if "manifest/lockfile" in reason:
        return True, "inferred_manifest_artifact"
    if "own overlapping path" in reason:
        overlap = _path_overlap(_owned_paths(left), _owned_paths(right))
        if overlap and (_broad_context_path(left, overlap) or _broad_context_path(right, overlap)):
            return True, "broad_context_owned_artifact"
    if "shared broad affected path" in reason:
        overlap = _path_overlap(_writable_paths(left), _writable_paths(right))
        if overlap and (_broad_context_path(left, overlap) or _broad_context_path(right, overlap) or _broad_path(overlap)):
            return True, "broad_or_inferred_artifact"
    return False, "blocking_conflict"


def _true_hard_blocker_reason(
    left: WorkPackageDraft,
    right: WorkPackageDraft,
    conflict: ExecutionPlanConflictEdge | None = None,
    *,
    include_explicit_manifest_write: bool = True,
) -> str | None:
    if _is_final_gate_package(left) or _is_final_gate_package(right):
        return "final_gate_required"
    if left.human_gate_required or right.human_gate_required:
        return "human_gate_required"
    if left.metadata.get("riskLevel") == "high" or right.metadata.get("riskLevel") == "high":
        return "high_risk_package"
    shared_capabilities = set(left.required_capabilities) | set(right.required_capabilities)
    if shared_capabilities & _HIGH_RISK_CAPABILITIES:
        return "high_risk_capability"
    if _shares_explicit_exact_owned_path(left, right) and not _shares_broad_context_explicit_owned_path(left, right):
        return "same_exact_path"
    if include_explicit_manifest_write and (_has_explicit_manifest_write(left) or _has_explicit_manifest_write(right)):
        return "explicit_manifest_write"
    if conflict is not None and "high-risk capability" in conflict.reason.lower():
        return "high_risk_capability"
    return None


def _conflict_pair(conflict: ExecutionPlanConflictEdge) -> frozenset[str]:
    return frozenset((conflict.left_package_id, conflict.right_package_id))


def _is_final_gate_package(package: WorkPackageDraft) -> bool:
    text = " ".join([package.id, package.title, package.description, package.task_type or "", package.role]).lower()
    return package.role == "integration" or "final verification" in text or package.id in {"pkg-integration", "pkg-verification"}


def _has_explicit_manifest_write(package: WorkPackageDraft) -> bool:
    return any(_dependency_manifest_path(path) for path in _explicit_manifest_owned_paths(package))


def _shares_explicit_exact_owned_path(left: WorkPackageDraft, right: WorkPackageDraft) -> bool:
    return _same_exact_path(_explicit_owned_paths(left), _explicit_owned_paths(right))


def _shares_broad_context_explicit_owned_path(left: WorkPackageDraft, right: WorkPackageDraft) -> bool:
    overlap = _path_overlap(_explicit_owned_paths(left), _explicit_owned_paths(right))
    return bool(overlap and (_broad_context_path(left, overlap) or _broad_context_path(right, overlap)))


def _explicit_owned_paths(package: WorkPackageDraft) -> list[str]:
    metadata = package.metadata
    if "explicitOwnedPaths" in metadata or "explicit_owned_paths" in metadata:
        return _metadata_paths(metadata, "explicitOwnedPaths", "explicit_owned_paths")
    return []


def _writable_paths(package: WorkPackageDraft) -> list[str]:
    non_writable = {
        _normalize_path(path)
        for path in [
            *_metadata_paths(package.metadata, "readOnlyPaths", "read_only_paths"),
            *_metadata_paths(package.metadata, "integrationOnlyPaths", "integration_only_paths"),
            *_metadata_paths(package.metadata, "mustNotModify", "must_not_modify"),
        ]
    }
    return [path for path in [*_owned_paths(package), *package.affected_paths] if _normalize_path(path) not in non_writable]


def _broad_context_path(package: WorkPackageDraft, path: str) -> bool:
    sources = package.metadata.get("affectedPathSources")
    if not isinstance(sources, dict):
        return False
    normalized = _normalize_path(path)
    for candidate, source in sources.items():
        if _normalize_path(str(candidate)) == normalized and str(source or "").lower() == "broad_context":
            return True
    return False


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


def _build_contract_package(
    plan: FinalPlan,
    packages: list[WorkPackageDraft],
    transformed_edges: list[dict[str, Any]],
) -> WorkPackageDraft:
    affected_paths = _dedupe(path for package in packages for path in package.affected_paths if path)
    acceptance_criteria = _dedupe(
        [
            "Stable interfaces and ownership boundaries are documented before parallel implementation starts.",
            "Mocks, stubs, or fixtures needed for independent package work are documented.",
            "Acceptance criteria are explicit enough for integration and verification packages to validate the combined result.",
        ]
        + [criterion for step in plan.decomposition.steps for criterion in step.acceptance_criteria]
    )
    return WorkPackageDraft(
        id=LIGHTWEIGHT_CONTRACT_PACKAGE_ID,
        title="Parallel implementation contract",
        description=(
            "Define stable interfaces, ownership boundaries, mocks/stubs, and acceptance criteria "
            "before independent packages run in parallel."
        ),
        source_step_ids=[],
        role="spec",
        task_type="lightweight_contract",
        affected_paths=affected_paths,
        required_capabilities=[],
        resource_lock_hints=[],
        human_gate_required=False,
        metadata={
            "parallelizationArtifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
            "requirementSummary": plan.requirement_summary,
            "ownedPathBoundaries": [
                {
                    "packageId": package.id,
                    "role": package.role,
                    "sourceStepIds": list(package.source_step_ids),
                    "affectedPaths": list(package.affected_paths),
                    "ownedPaths": _owned_paths(package),
                    "readOnlyPaths": _metadata_paths(package.metadata, "readOnlyPaths", "read_only_paths"),
                    "integrationOnlyPaths": _metadata_paths(package.metadata, "integrationOnlyPaths", "integration_only_paths"),
                    "mustNotModify": _metadata_paths(package.metadata, "mustNotModify", "must_not_modify"),
                }
                for package in packages
            ],
            "readOnlyPaths": _shared_paths(packages),
            "mustNotModify": [],
            "mockContracts": [
                {
                    "upstreamPackageId": edge["upstreamPackageId"],
                    "downstreamPackageId": edge["downstreamPackageId"],
                    "expectation": "Downstream package can proceed using the agreed mock/stub contract instead of waiting for upstream implementation output.",
                }
                for edge in transformed_edges
            ],
            "acceptanceCriteria": acceptance_criteria,
        },
    )


def _spec_freeze_gate_package(packages: list[WorkPackageDraft]) -> WorkPackageDraft | None:
    skeleton = next((package for package in packages if package.task_type == "acceptance_test_skeleton"), None)
    if skeleton is not None:
        return skeleton
    return next((package for package in packages if package.task_type == "spec_freeze"), None)


def _has_blocking_terms(package: WorkPackageDraft) -> bool:
    text = " ".join(
        [
            package.id,
            package.title,
            package.description,
            package.task_type or "",
            *package.affected_paths,
            *package.required_capabilities,
        ]
    ).lower()
    return any(term in text for term in _BLOCKING_TERMS)


def _same_exact_path(left: list[str], right: list[str]) -> bool:
    left_paths = {_normalize_path(path) for path in left if path and "*" not in path}
    right_paths = {_normalize_path(path) for path in right if path and "*" not in path}
    return bool(left_paths & right_paths)


def _shared_paths(packages: list[WorkPackageDraft]) -> list[str]:
    counts: dict[str, int] = {}
    original_by_normalized: dict[str, str] = {}
    for package in packages:
        for path in package.affected_paths:
            normalized = _normalize_path(path)
            if not normalized:
                continue
            counts[normalized] = counts.get(normalized, 0) + 1
            original_by_normalized.setdefault(normalized, path)
    return [original_by_normalized[path] for path, count in counts.items() if count > 1]


def _normalize_path(path: str) -> str:
    normalized = path.replace("\\", "/").strip().strip("/").lower()
    for suffix in ("/**", "/*"):
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)]
    return normalized


def _broad_path(path: str) -> bool:
    normalized = str(path).replace("\\", "/").strip().strip("/").lower()
    return any(char in normalized for char in "*?[]")


def _metadata_paths(metadata: dict[str, Any], *keys: str) -> list[str]:
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, (list, tuple, set)):
            return _dedupe(str(item) for item in value if item)
    return []


def _owned_paths(package: WorkPackageDraft) -> list[str]:
    owned = _metadata_paths(package.metadata, "ownedPaths", "owned_paths")
    if owned:
        return owned
    return [path for path in package.affected_paths if path and not _broad_path(path)]


def _merge_resource_lock_hints(*hint_groups: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for hints in hint_groups:
        for hint in hints or []:
            if not isinstance(hint, dict):
                continue
            key = str(sorted((str(k), str(v)) for k, v in hint.items()))
            if key in seen:
                continue
            seen.add(key)
            result.append(dict(hint))
    return result


def _parallelizable_by_default(package: WorkPackageDraft, owned_paths: list[str]) -> bool:
    if package.human_gate_required:
        return False
    if set(package.required_capabilities) & _HIGH_RISK_CAPABILITIES:
        return False
    if package.metadata.get("riskLevel") == "high":
        return False
    if package.role in _READ_ONLY_ROLES:
        return True
    return bool(owned_paths) or not package.affected_paths


def _parallelization_rationale(
    package: WorkPackageDraft,
    owned_paths: list[str],
    read_only_paths: list[str],
    must_not_modify: list[str],
) -> str:
    if owned_paths:
        return "Owns explicit paths; shared affected paths remain advisory."
    if read_only_paths:
        return "Reads affected paths without claiming write ownership."
    if must_not_modify:
        return "Shared manifest or contract paths are marked must-not-modify."
    if package.affected_paths:
        return "Affected paths are broad or shared and require ownership refinement before locking."
    return "No write ownership inferred."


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


def _entrypoint_or_route_path(path: str) -> bool:
    normalized = str(path).replace("\\", "/").strip().strip("/").lower()
    filename = normalized.rsplit("/", 1)[-1]
    return any(term in normalized for term in _ENTRYPOINT_ROUTE_TERMS) or filename in {"main.py", "main.ts", "main.tsx", "index.ts", "index.tsx", "app.py", "app.ts", "app.tsx"}


def _package_order_key(package: WorkPackageDraft) -> tuple[int, str]:
    order = package.metadata.get("sourceStepOrder")
    return (int(order) if isinstance(order, int) else 10_000, package.id)


def _dedupe(values) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result

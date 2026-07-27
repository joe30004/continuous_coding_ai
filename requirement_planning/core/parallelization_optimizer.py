from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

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
    explicit_must_not_modify = "mustNotModify" in metadata or "must_not_modify" in metadata

    read_only_paths = _metadata_paths(metadata, "readOnlyPaths", "read_only_paths")
    integration_only_paths = _metadata_paths(metadata, "integrationOnlyPaths", "integration_only_paths")
    must_not_modify = _metadata_paths(metadata, "mustNotModify", "must_not_modify")
    owned_paths = _metadata_paths(metadata, "ownedPaths", "owned_paths")
    explicit_owned_paths = list(owned_paths) if explicit_owned else []

    manifest_paths = [path for path in package.affected_paths if _dependency_manifest_path(path)]
    dependency_package = _dependency_or_config_package(package)
    if manifest_paths and not dependency_package:
        must_not_modify = _dedupe([*must_not_modify, *manifest_paths])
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
        skip_reason = _skip_reason_for_edge(upstream, downstream, blocking_pairs, candidate_incoming_counts)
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
    if not transformed:
        return ParallelizationOptimizationResult(
            packages=packages,
            edges=next_edges,
            conflict_edges=conflict_edges,
            diagnostics={
                "parallelizationMode": mode,
                "optimizerProfile": "contract_transform",
                "lightweightContract": {
                    "created": False,
                    "contractGate": "spec_freeze" if spec_gate_package is not None else None,
                    "reusedPackageId": spec_gate_package.id if spec_gate_package is not None else None,
                    "artifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
                    "transformedEdges": [],
                    "skippedEdges": skipped,
                }
            },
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
            diagnostics={
                "parallelizationMode": mode,
                "optimizerProfile": "contract_transform",
                "lightweightContract": {
                    "created": False,
                    "contractGate": "spec_freeze",
                    "reusedPackageId": spec_gate_package.id,
                    "artifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
                    "transformedEdges": transformed,
                    "skippedEdges": skipped,
                }
            },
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
    return ParallelizationOptimizationResult(
        packages=next_packages,
        edges=next_edges,
        conflict_edges=conflict_edges,
        diagnostics={
            "parallelizationMode": mode,
            "lightweightContract": {
                "created": True,
                "packageId": contract_package.id,
                "contractGate": "lightweight_contract",
                "artifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
                "transformedEdges": transformed,
                "skippedEdges": skipped,
            }
        },
    )


def _edge_can_be_softened(edge: ExecutionPlanDependencyEdge) -> bool:
    return edge.hardness == "hard" and edge.type == "finish_to_start"


def _skip_reason_for_edge(
    upstream: WorkPackageDraft,
    downstream: WorkPackageDraft,
    blocking_pairs: set[frozenset[str]],
    candidate_incoming_counts: dict[str, int],
) -> str | None:
    if upstream.role not in _CONTRACTABLE_ROLES or downstream.role not in _CONTRACTABLE_ROLES:
        return "non_contractable_role"
    if upstream.role == "verification" and downstream.role == "implementation":
        return "non_contractable_role"
    if downstream.role == "verification" and candidate_incoming_counts.get(downstream.id, 0) > 1:
        return "non_contractable_role"
    if upstream.human_gate_required or downstream.human_gate_required:
        return "human_gate_required"
    if upstream.metadata.get("riskLevel") == "high" or downstream.metadata.get("riskLevel") == "high":
        return "high_risk_package"
    shared_capabilities = set(upstream.required_capabilities) | set(downstream.required_capabilities)
    if shared_capabilities & _HIGH_RISK_CAPABILITIES:
        return "high_risk_capability"
    if _has_blocking_terms(upstream) or _has_blocking_terms(downstream):
        return "blocking_artifact"
    if _same_exact_path(_owned_paths(upstream), _owned_paths(downstream)):
        return "same_exact_path"
    if frozenset((upstream.id, downstream.id)) in blocking_pairs:
        return "blocking_conflict"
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
    return normalized.endswith("/**") or normalized.endswith("/*") or any(char in normalized for char in "?[]")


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

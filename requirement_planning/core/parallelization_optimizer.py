from __future__ import annotations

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


def optimize_execution_plan_parallelism(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    plan: FinalPlan,
    policy: PlanningPolicy,
) -> ParallelizationOptimizationResult:
    del policy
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
    if frozenset((upstream.id, downstream.id)) in blocking_pairs:
        return "blocking_conflict"
    shared_capabilities = set(upstream.required_capabilities) | set(downstream.required_capabilities)
    if shared_capabilities & _HIGH_RISK_CAPABILITIES:
        return "high_risk_capability"
    if _has_blocking_terms(upstream) or _has_blocking_terms(downstream):
        return "blocking_artifact"
    if _same_exact_path(upstream.affected_paths, downstream.affected_paths):
        return "same_exact_path"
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
    return path.replace("\\", "/").strip().strip("/").lower()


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

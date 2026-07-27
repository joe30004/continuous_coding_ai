from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from .types import ExecutionPlanConflictEdge, ExecutionPlanDependencyEdge, FinalPlan, PlanningPolicy, WorkPackageDraft

LIGHTWEIGHT_CONTRACT_PACKAGE_ID = "pkg-lightweight-contract"
LIGHTWEIGHT_CONTRACT_ARTIFACT = "lightweightContract"
_BLOCKING_TERMS = (
    "auth",
    "authentication",
    "authorization",
    "security",
    "payment",
    "billing",
    "database",
    "migration",
    "migrations",
    "model",
    "schema",
    "lockfile",
    "package.json",
    "package-lock.json",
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
_HIGH_RISK_CAPABILITIES = {"database_schema", "auth", "ci_config", "release", "deployment"}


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
    if any(package.task_type == "spec_freeze" for package in packages):
        return ParallelizationOptimizationResult(
            packages=packages,
            edges=edges,
            conflict_edges=conflict_edges,
            diagnostics={
                "lightweightContract": {
                    "created": False,
                    "transformedEdges": [],
                    "skippedEdges": [
                        {
                            "reason": "spec_freeze_already_required",
                            "message": "Spec Freeze already provides the contract gate for this plan.",
                        }
                    ],
                }
            },
        )

    package_by_id = {package.id: package for package in packages}
    blocking_pairs = {
        frozenset((conflict.left_package_id, conflict.right_package_id))
        for conflict in conflict_edges
        if conflict.severity == "blocking"
    }
    eligible_pairs: set[str] = set()
    next_edges: list[ExecutionPlanDependencyEdge] = []
    for edge in edges:
        if not _edge_can_be_softened(edge):
            next_edges.append(edge)
            continue
        upstream = package_by_id.get(edge.upstream_package_id)
        downstream = package_by_id.get(edge.downstream_package_id)
        if upstream is None or downstream is None:
            next_edges.append(edge)
            continue
        skip_reason = _skip_reason_for_edge(upstream, downstream, blocking_pairs)
        if skip_reason:
            skipped.append(
                {
                    "upstreamPackageId": upstream.id,
                    "downstreamPackageId": downstream.id,
                    "reason": skip_reason,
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
                "newType": "soft_order",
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
            diagnostics={"lightweightContract": {"created": False, "transformedEdges": [], "skippedEdges": skipped}},
        )

    contract_package = _build_contract_package(plan, packages)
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
                metadata={"parallelizationTransform": "lightweight_contract"},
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
) -> str | None:
    if upstream.role != "implementation" or downstream.role != "implementation":
        return "non_implementation_edge"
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


def _build_contract_package(plan: FinalPlan, packages: list[WorkPackageDraft]) -> WorkPackageDraft:
    affected_paths = _dedupe(path for package in packages for path in package.affected_paths if path)
    return WorkPackageDraft(
        id=LIGHTWEIGHT_CONTRACT_PACKAGE_ID,
        title="Lightweight Contract",
        description=(
            "Define the minimal interface, owned-path boundaries, and acceptance expectations "
            "that let implementation packages proceed in parallel."
        ),
        source_step_ids=[],
        role="contract",
        task_type="lightweight_contract",
        affected_paths=affected_paths,
        metadata={
            "phaseArtifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
            "requirementSummary": plan.requirement_summary,
        },
    )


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

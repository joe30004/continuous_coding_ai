from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

from .types import (
    ExecutionPlanConflictEdge,
    ExecutionPlanDependencyEdge,
    ExecutionWaveDraft,
    WorkPackageDraft,
)


def build_parallelization_diagnostics(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    waves: list[ExecutionWaveDraft],
    max_parallelism: int,
) -> dict[str, Any]:
    wave_sizes = [len(wave.package_ids) for wave in waves]
    package_count = len(packages)
    hard_edges = [edge for edge in edges if _edge_is_hard(edge)]
    soft_edges = [edge for edge in edges if not _edge_is_hard(edge)]
    warning_conflicts = [edge for edge in conflict_edges if edge.severity == "warning"]
    blocking_conflicts = [edge for edge in conflict_edges if edge.severity == "blocking"]
    bottlenecks: list[dict[str, Any]] = []
    suggestions: list[dict[str, Any]] = []

    critical_path_length = _critical_path_length(packages, hard_edges)
    average_wave_size = (sum(wave_sizes) / len(wave_sizes)) if wave_sizes else 0.0
    denominator = max(1, max_parallelism) * max(1, len(waves))
    utilization = (package_count / denominator) if package_count else 0.0

    if package_count > 1 and len(waves) == package_count and max(wave_sizes or [0]) <= 1 and hard_edges:
        bottlenecks.append(
            {
                "type": "linear_hard_dependency_chain",
                "severity": "warning",
                "message": "Hard dependency edges force execution into one-package waves.",
                "summary": "Packages are connected by hard finish-to-start dependencies.",
                "reason": "Packages are connected by finish_to_start dependencies.",
                "packageIds": _hard_chain_package_ids(packages, hard_edges),
                "hardDependencyCount": len(hard_edges),
                "criticalPathLength": critical_path_length,
            }
        )
        suggestions.append(
            {
                "type": "consider_lightweight_contract",
                "message": "If implementation packages only need a stable interface, insert a lightweight contract and soften ordering edges.",
                "summary": "Move shared interface into a contract package so implementation packages can run in parallel.",
            }
        )
    if max_parallelism > 1 and package_count > 1 and average_wave_size < min(2, max_parallelism):
        bottlenecks.append(
            {
                "type": "capacity_underutilized",
                "severity": "info",
                "message": "The plan has parallel capacity but waves are mostly narrow.",
                "averageWaveSize": round(average_wave_size, 2),
            }
        )
    for conflict in warning_conflicts:
        if "shared path" in conflict.reason.lower():
            bottlenecks.append(
                {
                    "type": "broad_path_overlap",
                    "severity": "info",
                    "message": conflict.reason,
                    "path": _path_from_conflict_reason(conflict.reason),
                    "packageIds": [conflict.left_package_id, conflict.right_package_id],
                }
            )
    for conflict in blocking_conflicts:
        bottlenecks.append(
            {
                "type": "blocking_conflict",
                "severity": "warning",
                "message": conflict.reason,
                "packageIds": [conflict.left_package_id, conflict.right_package_id],
            }
        )
    human_gate_packages = [package.id for package in packages if package.human_gate_required]
    if human_gate_packages:
        bottlenecks.append(
            {
                "type": "human_gate",
                "severity": "info",
                "message": "Some packages require human approval before execution can continue.",
                "packageIds": human_gate_packages,
            }
        )
    if warning_conflicts:
        suggestions.append(
            {
                "type": "refine_owned_paths",
                "message": "Narrow affected paths or resource hints to reduce advisory overlap between packages.",
                "summary": "Use feature-level owned paths instead of broad shared paths.",
            }
        )

    return {
        "maxParallelism": max_parallelism,
        "packageCount": package_count,
        "waveCount": len(waves),
        "waveSizes": wave_sizes,
        "averageWaveSize": round(average_wave_size, 2),
        "maxWaveSize": max(wave_sizes) if wave_sizes else 0,
        "criticalPathLength": critical_path_length,
        "parallelismUtilization": round(utilization, 2),
        "hardDependencyCount": len(hard_edges),
        "softDependencyCount": len(soft_edges),
        "warningConflictCount": len(warning_conflicts),
        "blockingConflictCount": len(blocking_conflicts),
        "bottlenecks": bottlenecks,
        "suggestions": suggestions,
    }


def _edge_is_hard(edge: ExecutionPlanDependencyEdge) -> bool:
    return edge.hardness == "hard" and edge.type != "soft_order"


def _hard_chain_package_ids(packages: list[WorkPackageDraft], edges: list[ExecutionPlanDependencyEdge]) -> list[str]:
    package_ids = {package.id for package in packages}
    ordered_ids: list[str] = []
    for edge in edges:
        if edge.upstream_package_id in package_ids and edge.upstream_package_id not in ordered_ids:
            ordered_ids.append(edge.upstream_package_id)
        if edge.downstream_package_id in package_ids and edge.downstream_package_id not in ordered_ids:
            ordered_ids.append(edge.downstream_package_id)
    return ordered_ids


def _path_from_conflict_reason(reason: str) -> str | None:
    marker = "shared path:"
    index = reason.lower().find(marker)
    if index < 0:
        return None
    path = reason[index + len(marker) :].strip()
    return path.rstrip(".") or None


def _critical_path_length(packages: list[WorkPackageDraft], edges: list[ExecutionPlanDependencyEdge]) -> int:
    package_ids = {package.id for package in packages}
    if not package_ids:
        return 0
    indegree = {package_id: 0 for package_id in package_ids}
    downstream: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        if edge.upstream_package_id not in package_ids or edge.downstream_package_id not in package_ids:
            continue
        downstream[edge.upstream_package_id].append(edge.downstream_package_id)
        indegree[edge.downstream_package_id] += 1
    ready = deque(sorted(package_id for package_id, value in indegree.items() if value == 0))
    distance = {package_id: 1 for package_id in package_ids}
    visited = 0
    while ready:
        package_id = ready.popleft()
        visited += 1
        for child_id in sorted(downstream[package_id]):
            distance[child_id] = max(distance[child_id], distance[package_id] + 1)
            indegree[child_id] -= 1
            if indegree[child_id] == 0:
                ready.append(child_id)
    if visited != len(package_ids):
        return len(package_ids)
    return max(distance.values())

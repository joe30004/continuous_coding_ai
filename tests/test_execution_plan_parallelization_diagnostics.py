from requirement_planning.core.parallelization_diagnostics import build_parallelization_diagnostics
from requirement_planning.core.types import (
    ExecutionPlanConflictEdge,
    ExecutionPlanDependencyEdge,
    ExecutionWaveDraft,
    WorkPackageDraft,
)


def _package(package_id: str, *, affected_paths: list[str] | None = None, human_gate_required: bool = False) -> WorkPackageDraft:
    return WorkPackageDraft(
        id=package_id,
        title=package_id,
        description=f"Do {package_id}",
        source_step_ids=[package_id.removeprefix("pkg-")],
        role="implementation",
        task_type="code",
        affected_paths=affected_paths or [],
        human_gate_required=human_gate_required,
    )


def test_parallelization_diagnostics_detects_linear_hard_dependency_chain():
    packages = [_package(f"pkg-{index}") for index in range(3)]
    edges = [
        ExecutionPlanDependencyEdge("pkg-0", "pkg-1"),
        ExecutionPlanDependencyEdge("pkg-1", "pkg-2"),
    ]
    waves = [
        ExecutionWaveDraft(id="wave-0", index=0, package_ids=["pkg-0"], max_parallelism=3),
        ExecutionWaveDraft(id="wave-1", index=1, package_ids=["pkg-1"], max_parallelism=3),
        ExecutionWaveDraft(id="wave-2", index=2, package_ids=["pkg-2"], max_parallelism=3),
    ]

    diagnostics = build_parallelization_diagnostics(packages, edges, [], waves, 3)

    assert diagnostics["criticalPathLength"] == 3
    assert diagnostics["waveSizes"] == [1, 1, 1]
    chain = next(item for item in diagnostics["bottlenecks"] if item["type"] == "linear_hard_dependency_chain")
    assert chain["packageIds"] == ["pkg-0", "pkg-1", "pkg-2"]
    assert chain["reason"] == "Packages are connected by finish_to_start dependencies."
    contract = next(item for item in diagnostics["suggestions"] if item["type"] == "consider_lightweight_contract")
    assert "contract package" in contract["summary"]


def test_parallelization_diagnostics_counts_soft_edges_and_path_bottlenecks():
    packages = [_package("pkg-a", affected_paths=["frontend/src/**"]), _package("pkg-b", affected_paths=["frontend/src/**"])]
    edges = [ExecutionPlanDependencyEdge("pkg-a", "pkg-b", type="soft_order", hardness="soft")]
    conflicts = [ExecutionPlanConflictEdge("pkg-a", "pkg-b", reason="Both packages may update shared path: frontend/src/**.")]
    waves = [ExecutionWaveDraft(id="wave-0", index=0, package_ids=["pkg-a", "pkg-b"], max_parallelism=2)]

    diagnostics = build_parallelization_diagnostics(packages, edges, conflicts, waves, 2)

    assert diagnostics["hardDependencyCount"] == 0
    assert diagnostics["softDependencyCount"] == 1
    assert diagnostics["parallelismUtilization"] == 1.0
    bottleneck = next(item for item in diagnostics["bottlenecks"] if item["type"] == "broad_path_overlap")
    assert bottleneck["path"] == "frontend/src/**"
    assert any(item["type"] == "refine_owned_paths" and item["summary"] for item in diagnostics["suggestions"])


def test_parallelization_diagnostics_reports_multi_package_wave_utilization():
    packages = [_package("pkg-a"), _package("pkg-b"), _package("pkg-c")]
    waves = [
        ExecutionWaveDraft(id="wave-0", index=0, package_ids=["pkg-a", "pkg-b"], max_parallelism=3),
        ExecutionWaveDraft(id="wave-1", index=1, package_ids=["pkg-c"], max_parallelism=3),
    ]

    diagnostics = build_parallelization_diagnostics(packages, [], [], waves, 3)

    assert diagnostics["waveSizes"] == [2, 1]
    assert diagnostics["maxWaveSize"] == 2
    assert diagnostics["parallelismUtilization"] > 0


def test_parallelization_diagnostics_reports_blocking_conflicts_and_human_gates():
    packages = [_package("pkg-a", human_gate_required=True), _package("pkg-b")]
    conflicts = [ExecutionPlanConflictEdge("pkg-a", "pkg-b", reason="Both packages need exclusive database access.", severity="blocking")]
    waves = [ExecutionWaveDraft(id="wave-0", index=0, package_ids=["pkg-a"], max_parallelism=2)]

    diagnostics = build_parallelization_diagnostics(packages, [], conflicts, waves, 2)

    assert diagnostics["blockingConflictCount"] == 1
    blocking = next(item for item in diagnostics["bottlenecks"] if item["type"] == "blocking_conflict")
    assert blocking["packageIds"] == ["pkg-a", "pkg-b"]
    human_gate = next(item for item in diagnostics["bottlenecks"] if item["type"] == "human_gate")
    assert human_gate["packageIds"] == ["pkg-a"]


def test_parallelization_diagnostics_reports_capacity_underutilization():
    packages = [_package("pkg-a"), _package("pkg-b")]
    waves = [
        ExecutionWaveDraft(id="wave-0", index=0, package_ids=["pkg-a"], max_parallelism=4),
        ExecutionWaveDraft(id="wave-1", index=1, package_ids=["pkg-b"], max_parallelism=4),
    ]

    diagnostics = build_parallelization_diagnostics(packages, [], [], waves, 4)

    assert any(item["type"] == "capacity_underutilized" for item in diagnostics["bottlenecks"])


def test_parallelization_diagnostics_handles_empty_plan():
    diagnostics = build_parallelization_diagnostics([], [], [], [], 4)

    assert diagnostics["packageCount"] == 0
    assert diagnostics["waveSizes"] == []
    assert diagnostics["criticalPathLength"] == 0

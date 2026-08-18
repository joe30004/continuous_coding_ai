from dataclasses import replace

import pytest

from requirement_planning.core import (
    ACCEPTANCE_TEST_SKELETON_PACKAGE_ID,
    AUTOMATION_IMPACT_HINTS_KEY,
    SPEC_FREEZE_PACKAGE_ID,
    ComplexityAssessment,
    FinalPlan,
    PlanDecomposition,
    PlanStepDraft,
    RequirementInput,
    ValidationResult,
    compile_execution_plan,
    default_planning_policy,
    execution_plan_from_wire,
    execution_plan_to_wire,
    plan_requirement_rule_only,
    should_compile_execution_plan,
    validate_execution_plan_wire,
)
from requirement_planning.core.execution_plan_compiler import (
    ExecutionPlanCompilerError,
    ExecutionPlanSchemaError,
    _dedupe_dependency_edges,
    _pack_parallel_waves,
)
from requirement_planning.core.types import (
    COMPLEXITY_DIMENSIONS,
    ExecutionPlanDependencyEdge,
    WorkPackageDraft,
)


def _complexity(size: str = "L") -> ComplexityAssessment:
    score_by_size = {"XS": 0, "S": 3, "M": 6, "L": 10, "XL": 15}
    return ComplexityAssessment(
        size=size,
        score=score_by_size[size],
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
    )


def _step(
    step_id: str,
    *,
    order: int,
    title: str | None = None,
    dependencies: list[str] | None = None,
    affected_paths: list[str] | None = None,
    affected_path_sources: dict[str, str] | None = None,
    capabilities: list[str] | None = None,
    resource_lock_hints: list[dict[str, object]] | None = None,
    role: str | None = None,
    human_gate_required: bool = False,
    ownership_metadata: dict[str, object] | None = None,
    max_parallel_tasks: int | None = 2,
    allow_empty_ownership: bool = False,
) -> PlanStepDraft:
    metadata = {}
    effective_title = (title or step_id).lower()
    read_only_role = role in {"spec", "contract", "verification"} or (
        role is None
        and any(term in effective_title for term in ("analy", "design", "spec", "contract", "verify", "verification", "test"))
    )
    if ownership_metadata is None and not read_only_role and not allow_empty_ownership:
        inferred_test_paths = [
            path
            for path in affected_paths or []
            if not path.endswith("/**") and path.rsplit("/", 1)[-1].lower() not in {"package-lock.json", "package.json"}
        ]
        ownership_metadata = {"ownedPaths": inferred_test_paths or [f"src/{step_id}.py"]}
    if affected_paths is not None or capabilities is not None or resource_lock_hints is not None:
        task_split = {"recommended": True}
        if max_parallel_tasks is not None:
            task_split["max_parallel_tasks"] = max_parallel_tasks
        metadata[AUTOMATION_IMPACT_HINTS_KEY] = {
            "schemaVersion": 1,
            "affectedPaths": [
                {"path": path, **({"source": affected_path_sources[path]} if affected_path_sources and path in affected_path_sources else {})}
                for path in affected_paths or []
            ],
            "requiredCapabilities": capabilities or [],
            "resourceLockHints": resource_lock_hints or [],
            "taskSplit": task_split,
        }
    if ownership_metadata:
        task_split = {"recommended": True}
        if max_parallel_tasks is not None:
            task_split["max_parallel_tasks"] = max_parallel_tasks
        target = metadata.setdefault(
            AUTOMATION_IMPACT_HINTS_KEY,
            {
                "schemaVersion": 1,
                "affectedPaths": [
                    {"path": path, **({"source": affected_path_sources[path]} if affected_path_sources and path in affected_path_sources else {})}
                    for path in affected_paths or []
                ],
                "requiredCapabilities": capabilities or [],
                "resourceLockHints": resource_lock_hints or [],
                "taskSplit": task_split,
            },
        )
        target.update(ownership_metadata)
    if role is not None:
        metadata["workPackageRole"] = role
    return PlanStepDraft(
        id=step_id,
        title=title or step_id,
        description=f"Do {step_id}",
        order=order,
        expected_output=f"{step_id} done",
        acceptance_criteria=["Accepted"],
        dependencies=dependencies or [],
        verification_strategy=["Run tests"],
        human_gate_required=human_gate_required,
        metadata=metadata,
    )


def _plan(steps: list[PlanStepDraft], size: str = "L") -> FinalPlan:
    return FinalPlan(
        requirement_summary="Compile execution plan",
        complexity=_complexity(size),
        decomposition=PlanDecomposition(strategy="delivery_then_process_phase", steps=steps),
    )


def _wave_index_by_package(wire: dict[str, object]) -> dict[str, int]:
    return {
        package_id: index
        for index, wave in enumerate(wire["waves"])
        for package_id in wave["packageIds"]
    }


def _edge_exists(
    wire: dict[str, object],
    upstream: str,
    downstream: str,
    *,
    edge_type: str | None = None,
    hardness: str | None = None,
) -> bool:
    return any(
        edge["upstreamPackageId"] == upstream
        and edge["downstreamPackageId"] == downstream
        and (edge_type is None or edge["type"] == edge_type)
        and (hardness is None or edge["hardness"] == hardness)
        for edge in wire["dependencyEdges"]
    )


@pytest.mark.parametrize(
    ("size", "expected"),
    [("XS", False), ("S", True), ("M", True), ("L", True), ("XL", True)],
)
def test_should_compile_execution_plan_for_s_m_l_xl_but_not_xs(size, expected):
    plan = _plan([_step("one", order=1)], size=size)

    assert should_compile_execution_plan(plan) is expected


def test_should_compile_execution_plan_requires_steps_valid_plan_and_resolved_questions():
    assert should_compile_execution_plan(_plan([], size="S")) is False
    invalid = replace(_plan([_step("one", order=1)], size="S"), validation=ValidationResult(ok=False))
    unresolved = replace(_plan([_step("one", order=1)], size="S"), open_questions=["Which API should be used?"])
    resolved = replace(unresolved, open_questions=[])

    assert should_compile_execution_plan(invalid) is False
    assert should_compile_execution_plan(unresolved) is False
    assert should_compile_execution_plan(resolved) is True


def test_compile_execution_plan_topologically_layers_step_dag():
    plan = _plan(
        [
            _step("contract", order=1, title="Design API contract"),
            _step("api", order=2, title="Implement API", dependencies=["contract"], affected_paths=["app/api/**"]),
            _step("ui", order=3, title="Implement UI", dependencies=["contract"], affected_paths=["app/ui/**"]),
            _step("verify", order=4, title="Verify delivery", dependencies=["api", "ui"]),
        ]
    )

    execution_plan = compile_execution_plan(plan, plan_id="plan-1")
    wire = execution_plan_to_wire(execution_plan)

    assert wire["schemaVersion"] == 1
    assert wire["planId"] == "plan-1"
    assert wire["waves"][0]["packageIds"] == ["pkg-contract"]
    assert set(wire["waves"][1]["packageIds"]) == {"pkg-api", "pkg-ui"}
    assert any(edge["upstreamPackageId"] == "pkg-contract" and edge["downstreamPackageId"] == "pkg-api" for edge in wire["dependencyEdges"])


def test_compile_execution_plan_injects_integration_and_verification_for_parallel_implementation():
    plan = _plan(
        [
            _step("contract", order=1, title="Design contract"),
            _step("api", order=2, title="Implement API", dependencies=["contract"], affected_paths=["app/api/**"]),
            _step("worker", order=3, title="Implement worker", dependencies=["contract"], affected_paths=["app/worker/**"]),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    wave_index_by_package = _wave_index_by_package(wire)

    assert wire["integration"] == {
        "required": True,
        "integrationPackageId": "pkg-integration",
        "verificationPackageId": "pkg-verification",
    }
    package_ids = {package["id"] for package in wire["packages"]}
    assert {"pkg-integration", "pkg-verification"}.issubset(package_ids)
    implementation_ids = [package["id"] for package in wire["packages"] if package["role"] == "implementation"]
    assert all(
        _edge_exists(wire, package_id, "pkg-integration", edge_type="integration", hardness="hard")
        for package_id in implementation_ids
    )
    assert _edge_exists(wire, "pkg-integration", "pkg-verification", edge_type="verification", hardness="hard")
    assert all(wave_index_by_package[package_id] < wave_index_by_package["pkg-integration"] for package_id in implementation_ids)
    assert wave_index_by_package["pkg-integration"] < wave_index_by_package["pkg-verification"]
    assert wave_index_by_package["pkg-verification"] == max(wave_index_by_package.values())
    assert not any(
        edge["type"] == "soft_order" and "pkg-verification" in {edge["upstreamPackageId"], edge["downstreamPackageId"]}
        for edge in wire["dependencyEdges"]
    )


def test_compile_execution_plan_detects_path_and_capability_conflicts():
    plan = _plan(
        [
            _step("migration-a", order=1, title="Implement migration A", affected_paths=["db/migrations/**"], capabilities=["database_schema"]),
            _step("migration-b", order=2, title="Implement migration B", affected_paths=["db/migrations/**"], capabilities=["database_schema"]),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    wave_index_by_package = _wave_index_by_package(wire)

    assert wire["conflictEdges"]
    assert wire["conflictEdges"][0]["severity"] == "blocking"
    assert any(edge["type"] == "conflict_serialization" for edge in wire["dependencyEdges"])
    assert wave_index_by_package["pkg-migration-a"] != wave_index_by_package["pkg-migration-b"]


def test_compile_execution_plan_injects_spec_freeze_before_high_risk_implementation():
    plan = _plan(
        [
            _step("api", order=1, title="Implement API", affected_paths=["app/api/routes.py"]),
            _step(
                "db",
                order=2,
                title="Implement database migration",
                affected_paths=["app/db/schema.py"],
                capabilities=["database_schema"],
            ),
        ]
    )

    execution_plan = compile_execution_plan(plan, plan_id="plan-1")
    wire = execution_plan_to_wire(execution_plan)
    package_by_id = {package["id"]: package for package in wire["packages"]}

    assert SPEC_FREEZE_PACKAGE_ID in package_by_id
    assert ACCEPTANCE_TEST_SKELETON_PACKAGE_ID in package_by_id
    assert execution_plan.spec_freeze is not None
    assert execution_plan.acceptance_test_skeleton is not None
    assert wire["waves"][0]["packageIds"] == [SPEC_FREEZE_PACKAGE_ID]
    assert wire["waves"][1]["packageIds"] == [ACCEPTANCE_TEST_SKELETON_PACKAGE_ID]
    assert package_by_id[SPEC_FREEZE_PACKAGE_ID]["humanGateRequired"] is True
    implementation = package_by_id["pkg-db"]
    assert implementation["metadata"]["specFreezeId"] == execution_plan.spec_freeze.id
    assert implementation["metadata"]["specVersion"] == 1
    assert implementation["metadata"]["mustNotModify"]
    assert any(
        edge["upstreamPackageId"] == ACCEPTANCE_TEST_SKELETON_PACKAGE_ID
        and edge["downstreamPackageId"] == "pkg-db"
        for edge in wire["dependencyEdges"]
    )


def test_compile_execution_plan_skips_spec_freeze_for_low_risk_l_plan():
    wire = execution_plan_to_wire(
        compile_execution_plan(_plan([_step("one", order=1, affected_paths=["app/service.py"])]), plan_id="plan-1")
    )

    assert SPEC_FREEZE_PACKAGE_ID not in {package["id"] for package in wire["packages"]}



def test_compile_execution_plan_keeps_broad_path_conflicts_advisory():
    plan = _plan(
        [
            _step("ui-a", order=1, title="Implement UI panel", affected_paths=["frontend/src/**"]),
            _step("ui-b", order=2, title="Implement UI controls", affected_paths=["frontend/src/**"]),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))

    assert wire["conflictEdges"]
    assert {edge["severity"] for edge in wire["conflictEdges"]} == {"warning"}
    assert not any(edge["type"] == "conflict_serialization" for edge in wire["dependencyEdges"])
    assert {"pkg-ui-a", "pkg-ui-b"}.issubset(set(wire["waves"][0]["packageIds"]))


def test_compile_execution_plan_uses_owned_paths_for_blocking_conflicts():
    plan = _plan(
        [
            _step("ui-a", order=1, affected_paths=["frontend/src/**"], ownership_metadata={"ownedPaths": ["frontend/src/panel-a.tsx"]}),
            _step("ui-b", order=2, affected_paths=["frontend/src/**"], ownership_metadata={"ownedPaths": ["frontend/src/panel-b.tsx"]}),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    packages = {package["id"]: package for package in wire["packages"]}

    assert packages["pkg-ui-a"]["metadata"]["ownedPaths"] == ["frontend/src/panel-a.tsx"]
    assert packages["pkg-ui-b"]["metadata"]["ownedPaths"] == ["frontend/src/panel-b.tsx"]
    assert not any(edge["severity"] == "blocking" for edge in wire["conflictEdges"])
    assert not any("frontend/src/**" == hint.get("path") for package in packages.values() for hint in package["resourceLockHints"])


def test_compile_execution_plan_prunes_broad_read_only_ancestor_for_explicit_owned_paths():
    wire = execution_plan_to_wire(
        compile_execution_plan(
            _plan(
                [
                    _step(
                        "ui",
                        order=1,
                        affected_paths=["frontend/src/**"],
                        ownership_metadata={
                            "ownedPaths": ["frontend/src/games/snake3d/Snake3DView.tsx"],
                            "readOnlyPaths": ["frontend/src/**", "frontend/src/games/snake3d/contracts.ts"],
                        },
                    )
                ]
            ),
            plan_id="plan-1",
        )
    )

    package = next(item for item in wire["packages"] if item["id"] == "pkg-ui")
    assert package["metadata"]["ownedPaths"] == ["frontend/src/games/snake3d/Snake3DView.tsx"]
    assert package["metadata"]["explicitOwnedPaths"] == ["frontend/src/games/snake3d/Snake3DView.tsx"]
    assert package["metadata"]["readOnlyPaths"] == ["frontend/src/games/snake3d/contracts.ts"]


def test_compile_execution_plan_prunes_broad_integration_only_ancestor_for_explicit_owned_paths():
    wire = execution_plan_to_wire(
        compile_execution_plan(
            _plan(
                [
                    _step(
                        "ui",
                        order=1,
                        affected_paths=["frontend/src/**"],
                        ownership_metadata={
                            "ownedPaths": ["frontend/src/games/snake3d/Snake3DView.tsx"],
                            "integrationOnlyPaths": ["frontend/src/**"],
                        },
                    )
                ]
            ),
            plan_id="plan-1",
        )
    )

    package = next(item for item in wire["packages"] if item["id"] == "pkg-ui")
    assert package["metadata"]["ownedPaths"] == ["frontend/src/games/snake3d/Snake3DView.tsx"]
    assert package["metadata"]["integrationOnlyPaths"] == []


def test_compile_execution_plan_keeps_exact_owned_path_denied():
    plan = _plan(
        [
            _step(
                "ui",
                order=1,
                affected_paths=["frontend/src/games/snake3d/Snake3DView.tsx"],
                ownership_metadata={
                    "ownedPaths": ["frontend/src/games/snake3d/Snake3DView.tsx"],
                    "readOnlyPaths": ["frontend/src/games/snake3d/Snake3DView.tsx"],
                },
            )
        ]
    )

    with pytest.raises(ExecutionPlanCompilerError) as error:
        compile_execution_plan(plan, plan_id="plan-1")

    assert error.value.to_diagnostic()["code"] == "implementation_effective_write_scope_empty"


def test_compile_execution_plan_keeps_must_not_modify_owned_path_denied():
    plan = _plan(
        [
            _step(
                "ui",
                order=1,
                affected_paths=["frontend/src/games/snake3d/Snake3DView.tsx"],
                ownership_metadata={
                    "ownedPaths": ["frontend/src/games/snake3d/Snake3DView.tsx"],
                    "mustNotModify": ["frontend/src/**", "approved endpoint names"],
                },
            )
        ]
    )

    with pytest.raises(ExecutionPlanCompilerError) as error:
        compile_execution_plan(plan, plan_id="plan-1")

    assert error.value.to_diagnostic()["code"] == "implementation_effective_write_scope_empty"


def test_compile_execution_plan_blocks_same_owned_file():
    plan = _plan(
        [
            _step("ui-a", order=1, affected_paths=["frontend/src/shared/widget.tsx"]),
            _step("ui-b", order=2, affected_paths=["frontend/src/shared/widget.tsx"]),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))

    assert any(edge["severity"] == "blocking" and "own overlapping path" in edge["reason"] for edge in wire["conflictEdges"])
    assert any(edge["type"] == "conflict_serialization" for edge in wire["dependencyEdges"])


def test_compile_execution_plan_rejects_interior_glob_with_structured_diagnostic():
    plan = _plan(
        [
            _step(
                "impl",
                order=1,
                affected_paths=["frontend/src/**/Snake3D*"],
                ownership_metadata={"ownedPaths": ["frontend/src/**/Snake3D*"]},
            )
        ]
    )

    with pytest.raises(ExecutionPlanCompilerError) as error:
        compile_execution_plan(plan, plan_id="plan-1")

    assert error.value.to_diagnostic() == {
        "code": "invalid_declared_path",
        "type": "ExecutionPlanCompilerError",
        "stage": "execution_plan_compilation",
        "packageId": "pkg-impl",
        "packageRole": "implementation",
        "field": "affectedPaths[0]",
        "message": (
            "Invalid declared path 'frontend/src/**/Snake3D*': expected an exact "
            "repo-relative path or a terminal 'dir/**' subtree"
        ),
    }


def test_compile_execution_plan_canonicalizes_declared_paths():
    wire = execution_plan_to_wire(
        compile_execution_plan(
            _plan(
                [
                    _step(
                        "impl",
                        order=1,
                        affected_paths=[r".\frontend\src\Snake3D.tsx"],
                        ownership_metadata={
                            "ownedPaths": [r".\frontend\src\Snake3D.tsx"],
                            "readOnlyPaths": [r".\frontend\src\shared\**"],
                            "mustNotModify": ["approved endpoint names"],
                        },
                    )
                ]
            ),
            plan_id="plan-1",
        )
    )

    package = next(item for item in wire["packages"] if item["id"] == "pkg-impl")
    assert package["affectedPaths"] == ["frontend/src/Snake3D.tsx"]
    assert package["metadata"]["ownedPaths"] == ["frontend/src/Snake3D.tsx"]
    assert package["metadata"]["readOnlyPaths"] == ["frontend/src/shared/**"]
    assert package["metadata"]["mustNotModify"] == ["approved endpoint names"]


def test_execution_plan_wire_rejects_legacy_interior_glob():
    wire = execution_plan_to_wire(
        compile_execution_plan(_plan([_step("impl", order=1)]), plan_id="plan-1")
    )
    package = next(item for item in wire["packages"] if item["id"] == "pkg-impl")
    package["metadata"]["ownedPaths"] = ["frontend/src/**/Snake3D*"]

    with pytest.raises(ExecutionPlanSchemaError, match=r"pkg-impl.*ownedPaths\[0\].*Snake3D"):
        validate_execution_plan_wire(wire)


def test_compile_execution_plan_read_only_overlap_does_not_block():
    plan = _plan(
        [
            _step("producer", order=1, affected_paths=["app/services/catalog.py"]),
            _step(
                "consumer",
                order=2,
                affected_paths=["app/services/catalog.py"],
                role="verification",
                ownership_metadata={"readOnlyPaths": ["app/services/catalog.py"]},
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))

    assert not any(edge["severity"] == "blocking" for edge in wire["conflictEdges"])


def test_compile_execution_plan_rejects_implementation_without_owned_paths():
    plan = _plan(
        [
            _step(
                "impl",
                order=1,
                affected_paths=["package-lock.json"],
                allow_empty_ownership=True,
            )
        ]
    )

    with pytest.raises(ExecutionPlanCompilerError) as error:
        compile_execution_plan(plan, plan_id="plan-1")

    assert error.value.to_diagnostic() == {
        "code": "implementation_owned_paths_empty",
        "type": "ExecutionPlanCompilerError",
        "stage": "execution_plan_compilation",
        "packageId": "pkg-impl",
        "packageRole": "implementation",
        "field": "metadata.ownedPaths",
        "message": "Implementation work package pkg-impl must declare at least one owned path",
    }


def test_compile_execution_plan_allows_read_only_package_without_owned_paths():
    wire = execution_plan_to_wire(
        compile_execution_plan(
            _plan(
                [
                    _step(
                        "verify",
                        order=1,
                        role="verification",
                        affected_paths=["app/services/catalog.py"],
                        ownership_metadata={"readOnlyPaths": ["app/services/catalog.py"]},
                    )
                ]
            ),
            plan_id="plan-1",
        )
    )

    package = next(package for package in wire["packages"] if package["id"] == "pkg-verify")
    assert package["metadata"]["ownedPaths"] == []
    assert package["metadata"]["readOnlyPaths"] == ["app/services/catalog.py"]


def test_compile_execution_plan_shared_inferred_manifest_does_not_block_parallel_implementations():
    plan = _plan(
        [
            _step("ui-a", order=1, affected_paths=["frontend/package.json", "frontend/src/panel-a.tsx"]),
            _step("ui-b", order=2, affected_paths=["frontend/package.json", "frontend/src/panel-b.tsx"]),
            _step("ui-c", order=3, affected_paths=["frontend/package.json", "frontend/src/panel-c.tsx"]),
        ]
    )
    policy = replace(default_planning_policy(), parallelization_mode="maximize_safe")

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1", policy=policy))
    packages = {package["id"]: package for package in wire["packages"]}

    for package_id in ("pkg-ui-a", "pkg-ui-b", "pkg-ui-c"):
        assert "frontend/package.json" not in packages[package_id]["metadata"]["ownedPaths"]
        assert "frontend/package.json" in packages[package_id]["metadata"]["mustNotModify"]
    assert not any("Manifest/lockfile" in edge["reason"] for edge in wire["conflictEdges"])
    assert not any(edge["type"] == "conflict_serialization" and "Manifest/lockfile" in edge["reason"] for edge in wire["dependencyEdges"])
    assert max(wire["afterOptimization"]["waveSizes"]) >= 2


def test_compile_execution_plan_dependency_package_keeps_shared_manifest_ownership():
    plan = _plan(
        [
            _step("deps", order=1, title="Add dependency", affected_paths=["frontend/package.json"], capabilities=["dependencies"]),
            _step("ui-a", order=2, affected_paths=["frontend/package.json", "frontend/src/panel-a.tsx"]),
            _step("ui-b", order=3, affected_paths=["frontend/package.json", "frontend/src/panel-b.tsx"]),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    packages = {package["id"]: package for package in wire["packages"]}

    assert "frontend/package.json" in packages["pkg-deps"]["metadata"]["ownedPaths"]
    assert "frontend/package.json" not in packages["pkg-ui-a"]["metadata"]["ownedPaths"]
    assert "frontend/package.json" not in packages["pkg-ui-b"]["metadata"]["ownedPaths"]
    assert "frontend/package.json" in packages["pkg-ui-a"]["metadata"]["mustNotModify"]
    assert "frontend/package.json" in packages["pkg-ui-b"]["metadata"]["mustNotModify"]
    assert not any(
        "Manifest/lockfile" in edge["reason"] and {edge["leftPackageId"], edge["rightPackageId"]} == {"pkg-ui-a", "pkg-ui-b"}
        for edge in wire["conflictEdges"]
    )


def test_compile_execution_plan_explicit_manifest_ownership_remains_blocking():
    plan = _plan(
        [
            _step("deps-a", order=1, affected_paths=["frontend/package.json"], ownership_metadata={"ownedPaths": ["frontend/package.json"]}),
            _step("deps-b", order=2, affected_paths=["frontend/package.json"], ownership_metadata={"ownedPaths": ["frontend/package.json"]}),
        ]
    )
    policy = replace(default_planning_policy(), parallelization_mode="maximize_safe")

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1", policy=policy))
    diagnostics = wire["parallelizationDiagnostics"]["maximizeSafeRewrite"]

    assert any(edge["severity"] == "blocking" and "own overlapping path" in edge["reason"] for edge in wire["conflictEdges"])
    assert any(edge["type"] == "conflict_serialization" for edge in wire["dependencyEdges"])
    assert diagnostics["downgradedConflicts"] == []
    assert any(item["preservationReason"] == "same_exact_path" for item in diagnostics["preservedHardBlockers"])


def test_compile_execution_plan_broad_context_manifest_does_not_block():
    plan = _plan(
        [
            _step(
                "ui-a",
                order=1,
                affected_paths=["frontend/package.json", "frontend/src/panel-a.tsx"],
                affected_path_sources={"frontend/package.json": "broad_context"},
            ),
            _step(
                "ui-b",
                order=2,
                affected_paths=["frontend/package.json", "frontend/src/panel-b.tsx"],
                affected_path_sources={"frontend/package.json": "broad_context"},
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    packages = {package["id"]: package for package in wire["packages"]}

    assert packages["pkg-ui-a"]["metadata"]["affectedPathSources"] == {"frontend/package.json": "broad_context"}
    assert packages["pkg-ui-b"]["metadata"]["affectedPathSources"] == {"frontend/package.json": "broad_context"}
    assert not any("Manifest/lockfile" in edge["reason"] for edge in wire["conflictEdges"])



def test_maximize_safe_downgrades_broad_context_artifact_conflict():
    plan = _plan(
        [
            _step(
                "api-a",
                order=1,
                title="Implement API client A",
                affected_paths=["app/api/schema.py"],
                affected_path_sources={"app/api/schema.py": "broad_context"},
                ownership_metadata={"ownedPaths": ["app/api/schema.py"]},
            ),
            _step(
                "api-b",
                order=2,
                title="Implement API client B",
                affected_paths=["app/api/schema.py"],
                affected_path_sources={"app/api/schema.py": "broad_context"},
                ownership_metadata={"ownedPaths": ["app/api/schema.py"]},
            ),
        ]
    )
    balanced = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    maximize = execution_plan_to_wire(
        compile_execution_plan(
            plan,
            plan_id="plan-1",
            policy=replace(default_planning_policy(), parallelization_mode="maximize_safe"),
        )
    )
    diagnostics = maximize["parallelizationDiagnostics"]["maximizeSafeRewrite"]

    assert any(edge["severity"] == "blocking" for edge in balanced["conflictEdges"])
    assert any(edge["type"] == "conflict_serialization" for edge in balanced["dependencyEdges"])
    assert any(edge["severity"] == "warning" and "own overlapping path" in edge["reason"] for edge in maximize["conflictEdges"])
    assert not any(edge["type"] == "conflict_serialization" for edge in maximize["dependencyEdges"])
    assert diagnostics["downgradedConflicts"]
    assert diagnostics["removedSerializationEdges"]
    assert set(diagnostics["contractParticipants"]) == {"pkg-api-a", "pkg-api-b"}
    assert any(set(wave["packageIds"]) >= {"pkg-api-a", "pkg-api-b"} for wave in maximize["waves"])


def test_compile_execution_plan_honors_metadata_role_before_text_heuristics():
    plan = _plan(
        [
            _step("test-prep", order=1, title="Verify fixture builder", role="implementation"),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))

    assert wire["packages"][0]["role"] == "implementation"



def test_execution_plan_wire_schema_rejects_missing_or_wrong_schema_version():
    with pytest.raises(ExecutionPlanSchemaError):
        validate_execution_plan_wire({})
    with pytest.raises(ExecutionPlanSchemaError):
        validate_execution_plan_wire({"schemaVersion": 2})


def test_execution_plan_wire_round_trips():
    execution_plan = compile_execution_plan(_plan([_step("one", order=1)]), plan_id="plan-1")
    diagnostics = execution_plan.metadata["parallelizationDiagnostics"]
    wire = execution_plan_to_wire(execution_plan)

    round_tripped = execution_plan_from_wire(wire)

    assert wire["parallelizationDiagnostics"] == diagnostics
    assert wire["metadata"]["parallelizationDiagnostics"] == diagnostics
    assert diagnostics["packageCount"] == len(execution_plan.packages)
    assert diagnostics["waveSizes"] == [len(wave.package_ids) for wave in execution_plan.waves]
    assert round_tripped.metadata["parallelizationDiagnostics"] == diagnostics
    assert execution_plan_to_wire(round_tripped) == wire


def test_execution_plan_wire_backfills_metadata_from_top_level_parallelization_diagnostics():
    wire = execution_plan_to_wire(compile_execution_plan(_plan([_step("one", order=1)]), plan_id="plan-1"))
    diagnostics = wire["parallelizationDiagnostics"]
    wire["metadata"] = {}

    round_tripped = execution_plan_from_wire(wire)

    assert round_tripped.metadata["parallelizationDiagnostics"] == diagnostics


def test_execution_plan_wire_exposes_parallelization_mode_and_optimization_snapshots():
    wire = execution_plan_to_wire(compile_execution_plan(_plan([_step("one", order=1)]), plan_id="plan-1"))
    round_tripped = execution_plan_from_wire(wire)

    assert wire["parallelizationMode"] == "balanced"
    assert wire["metadata"]["parallelizationMode"] == "balanced"
    assert wire["beforeOptimization"]["waveSizes"]
    assert wire["afterOptimization"]["waveSizes"]
    assert round_tripped.metadata["parallelizationMode"] == "balanced"
    assert round_tripped.metadata["beforeOptimization"] == wire["beforeOptimization"]
    assert round_tripped.metadata["afterOptimization"] == wire["afterOptimization"]


def test_compile_execution_plan_conservative_mode_skips_lightweight_contract_transform():
    plan = _plan(
        [
            _step("first", order=1, title="Implement first component"),
            _step("second", order=2, title="Implement second component", dependencies=["first"]),
        ]
    )
    policy = replace(default_planning_policy(), parallelization_mode="conservative")

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1", policy=policy))
    lightweight = wire["parallelizationDiagnostics"]["lightweightContract"]

    assert wire["parallelizationMode"] == "conservative"
    assert wire["parallelizationDiagnostics"]["optimizerProfile"] == "conservative_skip"
    assert lightweight["created"] is False
    assert lightweight["transformedEdges"] == []
    assert lightweight["reason"] == "Parallelization optimization skipped by conservative mode."
    assert any(edge["hardness"] == "hard" and edge["type"] == "finish_to_start" for edge in wire["dependencyEdges"])


def test_maximize_safe_medium_frontend_plan_has_parallel_implementation_wave():
    plan = plan_requirement_rule_only(
        RequirementInput(
            title="Add frontend dashboard page",
            description="Build a frontend UI page with API workflow wiring and e2e verification.",
            metadata={"planningLanguage": "en-US"},
        )
    )
    policy = replace(default_planning_policy(), parallelization_mode="maximize_safe")

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-frontend", policy=policy))
    diagnostics = wire["parallelizationDiagnostics"]
    implementation_ids = {package["id"] for package in wire["packages"] if package["role"] == "implementation"}
    wave_index_by_package = _wave_index_by_package(wire)
    implementation_wave_ids = {
        wave["id"]
        for wave in wire["waves"]
        if len(set(wave["packageIds"]) & implementation_ids) >= 2
    }
    final_package_ids = {package["id"] for package in wire["packages"] if package["role"] in {"integration", "verification"}}

    assert wire["parallelizationMode"] == "maximize_safe"
    assert max(wire["afterOptimization"]["waveSizes"]) > 1
    assert diagnostics["maxWaveSize"] > 1
    assert implementation_wave_ids
    assert "linear_hard_dependency_chain" not in {item["type"] for item in diagnostics["bottlenecks"]}
    assert all(
        wave_index_by_package[impl_id] < wave_index_by_package[final_id]
        for impl_id in implementation_ids
        for final_id in final_package_ids
    )


    plan = _plan(
        [
            _step("one", order=1, title="Implement one"),
            _step("two", order=2, title="Implement two"),
            _step("three", order=3, title="Implement three"),
        ],
        size="S",
    )

    balanced = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    maximize = execution_plan_to_wire(
        compile_execution_plan(
            plan,
            plan_id="plan-1",
            policy=replace(default_planning_policy(), parallelization_mode="maximize_safe"),
        )
    )

    assert balanced["parallelizationMode"] == "balanced"
    assert maximize["parallelizationMode"] == "maximize_safe"
    assert balanced["maxParallelism"] == 2
    assert maximize["maxParallelism"] == 3
    assert maximize["parallelizationDiagnostics"]["maxParallelismSource"] == "maximize_safe_capacity"
    assert maximize["parallelizationDiagnostics"]["optimizerProfile"] == "maximize_safe_rewrite"
    assert maximize["parallelizationDiagnostics"]["maximizeSafeRewrite"]["enabled"] is True
    assert max(maximize["afterOptimization"]["waveSizes"]) == 3


def test_execution_plan_wire_preserves_resource_lock_hints():
    plan = _plan(
        [
            _step(
                "deps",
                order=1,
                title="Add dependency",
                affected_paths=["frontend/package.json"],
                resource_lock_hints=[{"capability": "dependencies", "reason": "Package manifest change"}],
            )
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    package = next(item for item in wire["packages"] if item["id"] == "pkg-deps")
    round_tripped = execution_plan_from_wire(wire)

    assert package["requiredCapabilities"] == ["dependencies"]
    assert package["resourceLockHints"] == [{"capability": "dependencies", "reason": "Package manifest change"}]
    assert execution_plan_to_wire(round_tripped) == wire


def test_execution_plan_wire_defaults_old_edges_to_hard_and_preserves_metadata():
    wire = execution_plan_to_wire(
        compile_execution_plan(
            _plan([_step("one", order=1), _step("two", order=2, dependencies=["one"])]),
            plan_id="plan-1",
        )
    )
    edge = wire["dependencyEdges"][0]
    edge.pop("hardness", None)
    edge.pop("metadata", None)

    validate_execution_plan_wire(wire)
    round_tripped = execution_plan_from_wire(wire)
    round_tripped_edge = execution_plan_to_wire(round_tripped)["dependencyEdges"][0]

    assert round_tripped_edge["hardness"] == "hard"
    assert round_tripped_edge["metadata"] == {}


def test_execution_plan_wire_preserves_mixed_hard_and_soft_edge_metadata():
    wire = execution_plan_to_wire(
        compile_execution_plan(
            _plan(
                [
                    _step("db", order=1, title="Implement database migration", capabilities=["database_schema"]),
                    _step("api", order=2, title="Implement API model", dependencies=["db"]),
                ]
            ),
            plan_id="plan-1",
        )
    )
    hard_edge = wire["dependencyEdges"][0]
    hard_edge["metadata"] = {"testEdge": "hard"}
    hard_edge["hardness"] = "hard"
    wire["dependencyEdges"].append(
        {
            **hard_edge,
            "hardness": "soft",
            "metadata": {"testEdge": "soft_finish_to_start"},
        }
    )

    validate_execution_plan_wire(wire)
    round_tripped_edges = [
        edge
        for edge in execution_plan_to_wire(execution_plan_from_wire(wire))["dependencyEdges"]
        if edge["metadata"].get("testEdge") in {"hard", "soft_finish_to_start"}
    ]

    assert [edge["type"] for edge in round_tripped_edges] == ["finish_to_start", "finish_to_start"]
    assert [edge["hardness"] for edge in round_tripped_edges] == ["hard", "soft"]
    assert [edge["metadata"] for edge in round_tripped_edges] == [
        {"testEdge": "hard"},
        {"testEdge": "soft_finish_to_start"},
    ]


def test_execution_plan_dependency_edge_dedupe_preserves_hardness_distinction():
    hard_edge = ExecutionPlanDependencyEdge(
        upstream_package_id="pkg-one",
        downstream_package_id="pkg-two",
        type="finish_to_start",
        hardness="hard",
    )
    soft_edge = ExecutionPlanDependencyEdge(
        upstream_package_id="pkg-one",
        downstream_package_id="pkg-two",
        type="finish_to_start",
        hardness="soft",
    )

    deduped = _dedupe_dependency_edges([hard_edge, soft_edge, hard_edge])

    assert deduped == [hard_edge, soft_edge]


def test_execution_plan_wire_rejects_invalid_edge_hardness():
    wire = execution_plan_to_wire(
        compile_execution_plan(
            _plan([_step("one", order=1), _step("two", order=2, dependencies=["one"])]),
            plan_id="plan-1",
        )
    )
    wire["dependencyEdges"][0]["hardness"] = "maybe"

    with pytest.raises(ExecutionPlanSchemaError):
        validate_execution_plan_wire(wire)


def test_compile_execution_plan_softens_contractable_implementation_chain():
    plan = _plan(
        [
            _step("impl-a", order=1, title="Implement panel A", affected_paths=["frontend/src/panel-a.tsx"]),
            _step(
                "impl-b",
                order=2,
                title="Implement panel B",
                dependencies=["impl-a"],
                affected_paths=["frontend/src/panel-b.tsx"],
            ),
            _step(
                "impl-c",
                order=3,
                title="Implement panel C",
                dependencies=["impl-b"],
                affected_paths=["frontend/src/panel-c.tsx"],
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    package_by_id = {package["id"]: package for package in wire["packages"]}
    package_ids = set(package_by_id)
    soft_edges = [edge for edge in wire["dependencyEdges"] if edge["hardness"] == "soft"]
    hard_dependencies_by_package = {package["id"]: set(package["dependencies"]) for package in wire["packages"]}
    diagnostics = wire["parallelizationDiagnostics"]["lightweightContract"]

    assert "pkg-lightweight-contract" in package_ids
    contract_package = package_by_id["pkg-lightweight-contract"]
    assert contract_package["title"] == "Parallel implementation contract"
    assert contract_package["role"] == "spec"
    assert contract_package["taskType"] == "lightweight_contract"
    assert contract_package["humanGateRequired"] is False
    assert contract_package["requiredCapabilities"] == []
    assert contract_package["resourceLockHints"] == []
    assert contract_package["affectedPaths"] == [
        "frontend/src/panel-a.tsx",
        "frontend/src/panel-b.tsx",
        "frontend/src/panel-c.tsx",
    ]
    metadata = contract_package["metadata"]
    assert metadata["parallelizationArtifact"] == "lightweightContract"
    assert {boundary["packageId"] for boundary in metadata["ownedPathBoundaries"]} == {
        "pkg-impl-a",
        "pkg-impl-b",
        "pkg-impl-c",
    }
    assert metadata["readOnlyPaths"] == []
    assert metadata["mustNotModify"] == []
    assert len(metadata["mockContracts"]) == 2
    assert "Accepted" in metadata["acceptanceCriteria"]
    assert {edge["type"] for edge in soft_edges} == {"soft_order"}
    assert {edge["metadata"]["contractGatePackageId"] for edge in soft_edges} == {"pkg-lightweight-contract"}
    assert hard_dependencies_by_package["pkg-impl-a"] == {"pkg-lightweight-contract"}
    assert hard_dependencies_by_package["pkg-impl-b"] == {"pkg-lightweight-contract"}
    assert hard_dependencies_by_package["pkg-impl-c"] == {"pkg-lightweight-contract"}
    assert any(set(wave["packageIds"]) >= {"pkg-impl-a", "pkg-impl-b", "pkg-impl-c"} for wave in wire["waves"])
    assert wire["afterOptimization"]["waveSizes"] != wire["beforeOptimization"]["waveSizes"]
    assert max(wire["afterOptimization"]["waveSizes"]) >= 2
    assert diagnostics["created"] is True
    assert diagnostics["packageId"] == "pkg-lightweight-contract"
    assert diagnostics["contractGate"] == "lightweight_contract"
    assert diagnostics["artifact"] == "lightweightContract"
    assert len(diagnostics["transformedEdges"]) == 2
    assert {edge["newType"] for edge in diagnostics["transformedEdges"]} == {"soft_order"}
    assert {edge["newHardness"] for edge in diagnostics["transformedEdges"]} == {"soft"}


def test_compile_execution_plan_reuses_spec_freeze_as_contract_gate():
    plan = _plan(
        [
            _step("impl-a", order=1, title="Implement panel A"),
            _step("impl-b", order=2, title="Implement panel B", dependencies=["impl-a"]),
            _step("impl-c", order=3, title="Implement panel C", dependencies=["impl-b"]),
        ],
        size="XL",
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    package_ids = {package["id"] for package in wire["packages"]}
    soft_edges = [edge for edge in wire["dependencyEdges"] if edge["hardness"] == "soft"]
    diagnostics = wire["parallelizationDiagnostics"]["lightweightContract"]

    assert "pkg-lightweight-contract" not in package_ids
    assert SPEC_FREEZE_PACKAGE_ID in package_ids
    assert ACCEPTANCE_TEST_SKELETON_PACKAGE_ID in package_ids
    assert {edge["type"] for edge in soft_edges} == {"soft_order"}
    assert {edge["metadata"]["contractGatePackageId"] for edge in soft_edges} == {ACCEPTANCE_TEST_SKELETON_PACKAGE_ID}
    assert any(set(wave["packageIds"]) >= {"pkg-impl-a", "pkg-impl-b", "pkg-impl-c"} for wave in wire["waves"])
    assert diagnostics["created"] is False
    assert diagnostics["contractGate"] == "spec_freeze"
    assert diagnostics["reusedPackageId"] == ACCEPTANCE_TEST_SKELETON_PACKAGE_ID
    assert diagnostics["artifact"] == "lightweightContract"
    assert len(diagnostics["transformedEdges"]) == 2


@pytest.mark.parametrize(
    ("step_kwargs", "expected_reason"),
    [
        (
            {
                "title": "Implement database migration",
                "affected_paths": ["db/migrations/001.py"],
                "capabilities": ["database_schema"],
            },
            "high_risk_capability",
        ),
        ({"title": "Implement API schema", "affected_paths": ["app/api/schema.py"]}, "blocking_artifact"),
        ({"title": "Update package manifest", "affected_paths": ["frontend/package.json"]}, "blocking_artifact"),
        ({"title": "Implement auth boundary", "affected_paths": ["app/auth/service.py"]}, "blocking_artifact"),
        ({"title": "Implement gated change", "human_gate_required": True}, "human_gate_required"),
        ({"title": "Implement same file", "affected_paths": ["app/service.py"]}, "same_exact_path"),
    ],
)
def test_compile_execution_plan_keeps_true_blockers_hard(step_kwargs, expected_reason):
    downstream_paths = ["app/service.py"] if expected_reason == "same_exact_path" else ["app/feature.py"]
    plan = _plan(
        [
            _step("blocked", order=1, role="implementation", **step_kwargs),
            _step(
                "consumer",
                order=2,
                title="Implement consumer",
                dependencies=["blocked"],
                affected_paths=downstream_paths,
                role="implementation",
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    diagnostics = wire["parallelizationDiagnostics"]["lightweightContract"]

    assert not any(edge["hardness"] == "soft" for edge in wire["dependencyEdges"])
    assert "pkg-lightweight-contract" not in {package["id"] for package in wire["packages"]}
    assert diagnostics["created"] is False
    assert any(edge["reason"] == expected_reason for edge in diagnostics["skippedEdges"])



def test_compile_execution_plan_softens_implementation_to_verification_edge():
    plan = _plan(
        [
            _step("impl", order=1, title="Implement panel", role="implementation", affected_paths=["frontend/src/panel.tsx"]),
            _step(
                "verify",
                order=2,
                title="Verify panel behavior",
                dependencies=["impl"],
                role="verification",
                affected_paths=["tests/test_panel.py"],
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))

    assert any(edge["type"] == "soft_order" and edge["hardness"] == "soft" for edge in wire["dependencyEdges"])
    assert "pkg-lightweight-contract" in {package["id"] for package in wire["packages"]}



def test_compile_execution_plan_keeps_verification_to_implementation_hard():
    plan = _plan(
        [
            _step("verify", order=1, title="Verify fixture", role="verification", affected_paths=["tests/fixture.py"]),
            _step(
                "impl",
                order=2,
                title="Implement panel",
                dependencies=["verify"],
                role="implementation",
                affected_paths=["frontend/src/panel.tsx"],
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    diagnostics = wire["parallelizationDiagnostics"]["lightweightContract"]

    assert not any(edge["hardness"] == "soft" for edge in wire["dependencyEdges"])
    assert "pkg-lightweight-contract" not in {package["id"] for package in wire["packages"]}
    assert any(edge["reason"] == "non_contractable_role" for edge in diagnostics["skippedEdges"])



def test_compile_execution_plan_packs_ready_packages_to_max_parallelism():
    plan = _plan([_step(f"impl-{index}", order=index, title=f"Implement part {index}") for index in range(5)], size="L")

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    implementation_wave_sizes = [
        len([package_id for package_id in wave["packageIds"] if package_id.startswith("pkg-impl-")])
        for wave in wire["waves"]
    ]

    assert max(implementation_wave_sizes) <= wire["maxParallelism"]
    assert wire["maxParallelism"] == 4
    assert 4 in implementation_wave_sizes


def test_compile_execution_plan_packs_five_ready_packages_into_three_then_two():
    plan = _plan(
        [
            _step(
                f"impl-{index}",
                order=index,
                title=f"Implement part {index}",
                affected_paths=[f"app/part_{index}.py"],
                max_parallel_tasks=3,
            )
            for index in range(5)
        ],
        size="L",
    )

    policy = replace(default_planning_policy(), default_execution_plan_parallelism=(("S", 2), ("M", 2), ("L", 3), ("XL", 6)))
    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1", policy=policy))
    implementation_wave_sizes = [
        len([package_id for package_id in wave["packageIds"] if package_id.startswith("pkg-impl-")])
        for wave in wire["waves"]
        if any(package_id.startswith("pkg-impl-") for package_id in wave["packageIds"])
    ]

    assert wire["maxParallelism"] == 3
    assert implementation_wave_sizes == [3, 2]
    assert all(len(wave["packageIds"]) <= wire["maxParallelism"] for wave in wire["waves"])


def test_compile_execution_plan_separates_exclusive_resource_hint_conflicts_across_waves():
    plan = _plan(
        [
            _step(
                "cache-writer-a",
                order=1,
                title="Implement cache writer A",
                affected_paths=["app/cache/a.py"],
                resource_lock_hints=[{"resourceKey": "capability:test:shared-cache", "mode": "exclusive"}],
            ),
            _step(
                "cache-writer-b",
                order=2,
                title="Implement cache writer B",
                affected_paths=["app/cache/b.py"],
                resource_lock_hints=[{"resourceKey": "capability:test:shared-cache", "mode": "exclusive"}],
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    wave_index_by_package = _wave_index_by_package(wire)

    assert wave_index_by_package["pkg-cache-writer-a"] != wave_index_by_package["pkg-cache-writer-b"]


def test_compile_execution_plan_allows_shared_resource_hints_in_same_wave():
    plan = _plan(
        [
            _step(
                "cache-reader-a",
                order=1,
                title="Implement cache reader A",
                affected_paths=["app/cache/read_a.py"],
                resource_lock_hints=[{"resourceKey": "capability:test:read-cache", "mode": "shared"}],
            ),
            _step(
                "cache-reader-b",
                order=2,
                title="Implement cache reader B",
                affected_paths=["app/cache/read_b.py"],
                resource_lock_hints=[{"resourceKey": "capability:test:read-cache", "mode": "shared"}],
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    wave_index_by_package = _wave_index_by_package(wire)

    assert wave_index_by_package["pkg-cache-reader-a"] == wave_index_by_package["pkg-cache-reader-b"]


def test_compile_execution_plan_separates_exclusive_shared_resource_hint_conflict():
    plan = _plan(
        [
            _step(
                "cache-writer",
                order=1,
                title="Implement cache writer",
                affected_paths=["app/cache/write.py"],
                resource_lock_hints=[{"resourceKey": "capability:test:mixed-cache", "mode": "exclusive"}],
            ),
            _step(
                "cache-reader",
                order=2,
                title="Implement cache reader",
                affected_paths=["app/cache/read.py"],
                resource_lock_hints=[{"resourceKey": "capability:test:mixed-cache", "mode": "shared"}],
            ),
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    wave_index_by_package = _wave_index_by_package(wire)

    assert wave_index_by_package["pkg-cache-writer"] != wave_index_by_package["pkg-cache-reader"]


def test_pack_parallel_waves_detects_hard_dependency_cycle():
    packages = [
        WorkPackageDraft(
            id="pkg-a",
            title="A",
            description="Do A",
            source_step_ids=["a"],
            role="implementation",
            task_type="implementation",
        ),
        WorkPackageDraft(
            id="pkg-b",
            title="B",
            description="Do B",
            source_step_ids=["b"],
            role="implementation",
            task_type="implementation",
        ),
    ]
    edges = [
        ExecutionPlanDependencyEdge(upstream_package_id="pkg-a", downstream_package_id="pkg-b"),
        ExecutionPlanDependencyEdge(upstream_package_id="pkg-b", downstream_package_id="pkg-a"),
    ]

    with pytest.raises(ExecutionPlanCompilerError, match="cycle"):
        _pack_parallel_waves(packages, edges, [], max_parallelism=2)


def test_execution_plan_filters_broad_dependency_capability_from_unrelated_step():
    plan = _plan(
        [
            _step(
                "game-engine",
                order=1,
                title="Implement snake core game state",
                affected_paths=["frontend/src/games/snake3d/**"],
                capabilities=["dependencies"],
                resource_lock_hints=[{"capability": "dependencies", "reason": "Work item level hint"}],
                ownership_metadata={"ownedPaths": ["frontend/src/games/snake3d/game-state.ts"]},
            )
        ]
    )

    wire = execution_plan_to_wire(compile_execution_plan(plan, plan_id="plan-1"))
    package = next(item for item in wire["packages"] if item["id"] == "pkg-game-engine")

    assert package["requiredCapabilities"] == []
    assert not any(hint.get("capability") == "dependencies" for hint in package["resourceLockHints"])
    assert any(hint.get("path") == "frontend/src/games/snake3d/game-state.ts" for hint in package["resourceLockHints"])

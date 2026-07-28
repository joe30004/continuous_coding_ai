# Phase 3：lightweight contract package

## 目标

将可 contract 化的实现链从：

```text
A -> B -> C
```

改写为：

```text
Contract
  ├─ A
  ├─ B
  └─ C
A/B/C -> Integration
```

这是提升并行度的核心阶段。

## 新增常量

```python
LIGHTWEIGHT_CONTRACT_PACKAGE_ID = "pkg-lightweight-contract"
LIGHTWEIGHT_CONTRACT_ARTIFACT = "lightweightContract"
```

## 新增模块

```text
requirement_planning/core/parallelization_optimizer.py
```

核心入口：

```python
@dataclass(frozen=True)
class ParallelizationOptimizationResult:
    packages: list[WorkPackageDraft]
    edges: list[ExecutionPlanDependencyEdge]
    conflict_edges: list[ExecutionPlanConflictEdge]
    diagnostics: dict[str, Any]


def optimize_execution_plan_parallelism(
    *,
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    plan: FinalPlan,
    policy: PlanningPolicy,
) -> ParallelizationOptimizationResult:
    ...
```

## 注入条件

第一版启发式：

```python
should_inject_contract_package = (
    len(implementation_packages) >= 2
    and has_serial_dependency_candidates
    and not spec_freeze_already_required
)
```

其中 `has_serial_dependency_candidates` 表示存在 implementation / verification 包之间的 `finish_to_start` 链，且该链不是 DB/API/security/manifest 等 hard blocker。

## 依赖改写规则

可转 contract 的边：

- 上游/下游都是 implementation 或 verification；
- 依赖语义更像接口、类型、props、mock、fixture、入口确认、状态 snapshot；
- 下游可以通过 mock/stub 独立开发；
- 上下游没有同 exact owned file 写冲突。

不可转 contract 的边：

- DB migration -> model/service；
- API schema/contract -> client/server implementation；
- package manifest / lockfile；
- auth/security/payment 等高风险 capability；
- human gate required；
- 同一 exact file 都要写。

改写：

```text
A -> B hard finish_to_start
```

变成：

```text
Contract -> A hard contract
Contract -> B hard contract
A -> B soft_order
```

`soft_order` 保留解释性，但不阻止并行，也不生成 task dependency。

## Contract package

生成：

```python
WorkPackageDraft(
    id=LIGHTWEIGHT_CONTRACT_PACKAGE_ID,
    title="Parallel implementation contract",
    description=(
        "Define stable interfaces, ownership boundaries, mocks/stubs, "
        "and acceptance criteria before independent packages run in parallel."
    ),
    source_step_ids=[],
    role="spec",
    task_type="lightweight_contract",
    affected_paths=_contract_paths_for_packages(packages),
    required_capabilities=[],
    resource_lock_hints=[],
    human_gate_required=False,
    metadata={
        "parallelizationArtifact": LIGHTWEIGHT_CONTRACT_ARTIFACT,
        "ownedPathBoundaries": ...,
        "readOnlyPaths": ...,
        "mustNotModify": ...,
        "mockContracts": ...,
        "acceptanceCriteria": ...,
    },
)
```

## Tests

1. 线性 implementation 链被重写成 contract + 并行 implementation wave。
2. DB/API/lockfile 依赖不被重写。
3. 已有 Spec Freeze 时不重复注入 lightweight contract。
4. `soft_order` edge 存在于 executionPlan，但不进入 package.dependencies。
5. diagnostics 标明执行了 contract transform。

## 验收标准

- 可 contract 化的实现链能显著减少 hard dependency 数量。
- Contract package 在 implementation packages 前执行。
- Contract transform 的每条改写都有 diagnostics 记录。
- 高风险或真实产物依赖不会被错误转成 soft dependency。

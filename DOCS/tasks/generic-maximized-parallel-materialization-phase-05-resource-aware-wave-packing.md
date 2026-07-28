# Phase 5：resource-aware wave packing

## 目标

替换或增强当前简单拓扑分层 `_compute_waves()`，改为在 hard dependency 与 blocking resource constraints 下尽量填满每个 wave。

## 新函数

```python
def _pack_parallel_waves(
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    max_parallelism: int,
) -> tuple[list[ExecutionWaveDraft], list[WorkPackageDraft]]:
    ...
```

只使用 hard edges 计算 indegree：

```python
hard_edges = [
    edge for edge in edges
    if edge.hardness == "hard" and edge.type != "soft_order"
]
```

## Packing 逻辑

伪代码：

```python
while unscheduled:
    ready = packages_with_all_hard_upstreams_scheduled()
    wave = []

    for candidate in sorted(ready, key=priority):
        if len(wave) >= max_parallelism:
            break
        if has_blocking_conflict(candidate, wave):
            continue
        if has_resource_hint_conflict(candidate, wave):
            continue
        wave.append(candidate)

    if not wave:
        # fallback: avoid deadlock
        wave = [highest_priority(ready)]

    schedule(wave)
```

## Priority 规则

```text
1. contract/spec package
2. 高 fan-out package
3. implementation package
4. docs_tests / verification skeleton
5. integration package
6. final verification package
```

示例：

```python
def _package_wave_priority(package, downstream_count):
    role_order = {
        "spec": 0,
        "implementation": 10,
        "verification": 20,
        "integration": 30,
    }
    return (
        role_order.get(package.role, 50),
        -downstream_count.get(package.id, 0),
        _package_order(package),
    )
```

## Integration package 注入修正

当前条件如果依赖“同 wave 有多个 implementation”会错过并行优化机会。

建议改为：

```python
def _should_inject_integration_package(packages, edges):
    implementation_packages = [
        package for package in packages
        if package.role == "implementation"
    ]
    independent_implementation_packages = [
        package for package in implementation_packages
        if not _has_hard_dependency_between_implementations(
            package,
            implementation_packages,
            edges,
        )
    ]
    return len(independent_implementation_packages) >= 2
```

Integration package 依赖所有 implementation package：

```python
ExecutionPlanDependencyEdge(
    upstream_package_id=impl.id,
    downstream_package_id="pkg-integration",
    type="integration",
    hardness="hard",
    reason="Integration runs after independent implementation packages complete.",
)
```

Final verification 依赖 integration：

```python
ExecutionPlanDependencyEdge(
    upstream_package_id="pkg-integration",
    downstream_package_id="pkg-final-verification",
    type="verification",
    hardness="hard",
)
```

## Tests

1. 5 个 independent packages，`maxParallelism=3`，waves 为 `[3, 2]`。
2. 有 blocking conflict 的两个 package 不在同 wave。
3. soft edge 不影响 wave packing。
4. integration package 注入到 implementation waves 后面。
5. final verification 在 integration 后面。
6. cycle 检测仍然有效。

## 验收标准

- `maxParallelism` 作为 wave size 上限实际生效。
- hard dependency 仍严格约束 wave 顺序。
- soft dependency 不影响 wave packing。
- blocking conflict 和 resource hint conflict 不会进入同一 wave。
- 多个独立 implementation package 后自动出现 integration package。

# 通用型最大化并行物化任务方案总览

## 背景

当前 WorkItem 的物化任务并行度主要受 execution plan 的 DAG 形状影响。即使 `maxParallelism` 大于 1，只要计划步骤被生成成线性 `finish_to_start` 依赖链，编译出的 waves 仍会是一层一个任务。

典型线性输入：

```text
step-01 -> step-02 -> step-03 -> step-04 -> step-05
```

典型输出：

```text
wave-0: pkg-step-01
wave-1: pkg-step-02
wave-2: pkg-step-03
wave-3: pkg-step-04
wave-4: pkg-step-05
```

因此，最大化并行不能只调大 `maxParallel`，而需要在计划编译层引入“安全最大并行”优化：typed dependency、轻量 contract package、文件 ownership、resource-aware wave packing，以及调度器兜底。

## 目标

在不破坏正确性、不绕过 human gate / spec freeze / resource lock、不制造高概率冲突的前提下，让同一时间 ready 的物化任务数量尽可能多。

目标结构：

```text
FinalPlan
  -> initial WorkPackageDraft + raw edges
  -> classify dependencies
  -> inject lightweight contract package when useful
  -> refine ownership/resource hints
  -> pack waves with hard deps + resource constraints
  -> inject integration/final verification packages
  -> materialize hard dependencies only
  -> scheduler runtime safety checks
```

期望将可并行的计划从：

```text
wave-0: A
wave-1: B
wave-2: C
wave-3: D
wave-4: E
```

优化为：

```text
wave-0: Contract
wave-1: B, C, D, Tests
wave-2: Integration
wave-3: Verification
```

## 非目标

- 不允许为了并行而忽略真正 hard dependency。
- 不允许跳过 pending human gate、spec freeze approval 或运行时 resource lock。
- 不要求第一阶段改变现有调度行为。
- 不要求依赖 LLM 二次调用才能完成 MVP；初版应使用确定性启发式。

## 新增核心模块

```text
requirement_planning/core/parallelization_diagnostics.py
requirement_planning/core/parallelization_optimizer.py
```

## 主要接入点

```text
requirement_planning/core/execution_plan_compiler.py
requirement_planning/core/types.py
app/db/repository.py
app/services/materialized_dag_scheduler.py
app/services/work_item_observability.py
app/api/schemas.py
app/api/routes.py
```

## 推荐编译流程

```python
ordered_steps = _topologically_order_steps(plan.decomposition.steps)
packages = [_package_from_step(step) for step in ordered_steps]
dependency_edges = _dependency_edges_for_packages(ordered_steps, packages)
conflict_edges, serialization_edges = _conflict_edges_for_packages(packages)
dependency_edges = _dedupe_dependency_edges([*dependency_edges, *serialization_edges])

optimization = optimize_execution_plan_parallelism(
    packages=packages,
    edges=dependency_edges,
    conflict_edges=conflict_edges,
    plan=plan,
    policy=resolved_policy,
)
packages = optimization.packages
dependency_edges = optimization.edges
conflict_edges = optimization.conflict_edges

packages = _apply_package_dependencies(packages, _hard_dependency_edges(dependency_edges))
max_parallelism = _compute_max_parallelism(plan, packages, resolved_policy)

waves, packages = _pack_parallel_waves(
    packages,
    dependency_edges,
    conflict_edges,
    max_parallelism,
)

packages, dependency_edges, integration = _inject_integration_packages(
    packages,
    dependency_edges,
    waves,
)

diagnostics = build_parallelization_diagnostics(...)
```

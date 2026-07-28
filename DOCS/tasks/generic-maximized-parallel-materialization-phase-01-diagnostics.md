# Phase 1：并行诊断先行

## 目标

先让系统能解释：

- 为什么 plan 不能并行；
- 当前 `maxParallelism` 是多少；
- 实际 wave size 是多少；
- 瓶颈来自 hard dependency、path conflict、capacity 还是 human gate；
- 如果要优化，系统建议怎么拆。

此阶段不改变物化和调度行为，风险最低。

## 新增模块

```text
requirement_planning/core/parallelization_diagnostics.py
```

核心函数：

```python
def build_parallelization_diagnostics(
    *,
    packages: list[WorkPackageDraft],
    edges: list[ExecutionPlanDependencyEdge],
    conflict_edges: list[ExecutionPlanConflictEdge],
    waves: list[ExecutionWaveDraft],
    max_parallelism: int,
) -> dict[str, Any]:
    ...
```

## 诊断输出

将诊断写入 `executionPlan` JSON：

```json
{
  "parallelizationDiagnostics": {
    "maxParallelism": 4,
    "waveSizes": [1, 1, 1, 1, 1],
    "averageWaveSize": 1.0,
    "maxWaveSize": 1,
    "criticalPathLength": 5,
    "parallelismUtilization": 0.25,
    "hardDependencyCount": 4,
    "warningConflictCount": 10,
    "blockingConflictCount": 0,
    "bottlenecks": [
      {
        "type": "linear_hard_dependency_chain",
        "packageIds": ["pkg-a", "pkg-b", "pkg-c"],
        "reason": "Packages are connected by finish_to_start dependencies."
      },
      {
        "type": "broad_path_overlap",
        "path": "frontend/src/App.*",
        "packageIds": ["pkg-a", "pkg-b"]
      }
    ],
    "suggestions": [
      {
        "type": "convert_to_contract_dependency",
        "summary": "Move shared interface into a contract package so implementation packages can run in parallel."
      },
      {
        "type": "split_owned_paths",
        "summary": "Use feature-level owned paths instead of broad App/routes paths."
      }
    ]
  }
}
```

## 类型落点

建议在 `ExecutionPlanDraft` 增加：

```python
metadata: dict[str, Any] = field(default_factory=dict)
```

并在 `execution_plan_to_wire()` 输出：

```python
"metadata": dict(plan.metadata),
"parallelizationDiagnostics": plan.metadata.get("parallelizationDiagnostics"),
```

兼容旧数据：

```python
metadata=dict(payload.get("metadata") or {})
```

## Overview 暴露

`WorkItemObservabilityService._overview_from_context()` 增加：

```json
{
  "parallelization": {
    "diagnostics": {},
    "suggestions": []
  }
}
```

数据来源：

```python
context.current_plan.raw_plan["executionPlan"]["parallelizationDiagnostics"]
```

## 测试

新增：

```text
tests/test_execution_plan_parallelization_diagnostics.py
```

覆盖：

1. 5 个 package 串行链，诊断出 `linear_hard_dependency_chain`。
2. 多 package 同 wave，`parallelismUtilization` 大于 0。
3. path overlap 产生 `broad_path_overlap` 瓶颈。
4. 空 plan / 单 package plan 不报错。

## 验收标准

- 不改变现有 execution plan 的 waves、dependencies 和 materialization 行为。
- 所有新旧 execution plan 均可安全生成 diagnostics。
- WorkItem overview 能展示并行瓶颈与优化建议。

# Phase 2：typed dependency 与 hard-only 物化

## 目标

区分真正阻塞并行的 hard dependency 和只表达顺序偏好的 soft dependency。

## 类型扩展

在 `requirement_planning/core/types.py` 中扩展：

```python
ExecutionDependencyType = Literal[
    "finish_to_start",
    "contract",
    "soft_order",
    "integration",
    "verification",
    "resource_serialization",
    "conflict_serialization",
]

DependencyHardness = Literal["hard", "soft"]
```

扩展 `ExecutionPlanDependencyEdge`：

```python
@dataclass(frozen=True)
class ExecutionPlanDependencyEdge:
    upstream_package_id: str
    downstream_package_id: str
    type: ExecutionDependencyType = "finish_to_start"
    source_step_dependency: str | None = None
    reason: str = ""
    hardness: DependencyHardness = "hard"
    metadata: dict[str, Any] = field(default_factory=dict)
```

兼容策略：

- 旧 edge 无 `hardness` 时默认为 `hard`。
- 旧 edge 无 `metadata` 时默认为 `{}`。
- 旧 `dependencies: list[str]` 仍按 hard 处理。

## Wire schema

`execution_plan_to_wire()` 输出：

```python
{
    "upstreamPackageId": edge.upstream_package_id,
    "downstreamPackageId": edge.downstream_package_id,
    "type": edge.type,
    "hardness": edge.hardness,
    "sourceStepDependency": edge.source_step_dependency,
    "reason": edge.reason,
    "metadata": dict(edge.metadata),
}
```

`execution_plan_from_wire()` 读取：

```python
hardness=cast(DependencyHardness, str(edge.get("hardness") or "hard")),
metadata=dict(edge.get("metadata") or {}),
```

`validate_execution_plan_wire()` 增加宽松校验：

```python
if "hardness" in edge and edge["hardness"] not in {"hard", "soft"}:
    raise ExecutionPlanSchemaError("executionPlan dependency edge hardness must be hard or soft")
```

## 物化规则

只将 hard edges 物化为 `task_dependencies`。

应生成任务依赖的类型：

```text
finish_to_start + hard
integration + hard
verification + hard
resource_serialization + hard
conflict_serialization + hard
contract + hard, when contract package is a real prerequisite task
```

不应生成任务依赖的类型：

```text
soft_order
contract + soft
any edge with hardness == soft
```

建议新增 helper：

```python
def _edge_materializes_as_task_dependency(edge: ExecutionPlanDependencyEdge) -> bool:
    if edge.hardness != "hard":
        return False
    if edge.type == "soft_order":
        return False
    return True
```

## 代码落点

- `requirement_planning/core/types.py`
- `requirement_planning/core/execution_plan_compiler.py`
- `app/db/repository.py` 中 execution plan materialization 创建 `task_dependencies` 的逻辑

## Tests

覆盖：

1. old-style dependency 默认 hard。
2. soft edge 不生成 `task_dependencies`。
3. hard edge 继续生成 `task_dependencies`。
4. wire roundtrip 保留 `hardness` 和 `metadata`。

## 验收标准

- 旧 plan wire 数据仍可读取。
- 旧计划行为保持不变。
- 新 soft edge 不阻塞 wave packing，不生成 task dependency。
- materialized task readiness 只受 hard task dependencies 阻塞。

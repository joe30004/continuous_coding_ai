# Phase 6：API / UI 并行模式

## 目标

让用户和 UI 能选择并行优化策略，并在 preview / overview 中看到 before/after waves、瓶颈和建议。

## API schema

`MaterializeWorkItemPlanRequest` 增加：

```python
parallelization_mode: Literal[
    "conservative",
    "balanced",
    "maximize_safe",
] = Field(default="balanced", alias="parallelizationMode")
```

Preview API 也应支持同一参数。

## 模式语义

```text
conservative
  保持旧逻辑，所有 step dependencies 默认 hard。

balanced
  typed dependency + diagnostics + safe contract transform。

maximize_safe
  积极注入 lightweight contract、拆 soft dependency、resource-aware packing。
```

## PlanningPolicy

增加：

```python
parallelization_mode: Literal["conservative", "balanced", "maximize_safe"] = "balanced"
enable_parallelization_optimizer: bool = True
enable_lightweight_contract_package: bool = True
enable_resource_aware_wave_packing: bool = True
```

如果不想立即改 policy dataclass，可先通过 compiler 参数或 metadata 控制。

## UI 展示

WorkItem overview 增加 parallelism section：

```text
Parallelism
- Max parallelism: 4
- Actual wave sizes: 1 / 4 / 1
- Utilization: 50%
- Bottleneck:
  - Linear hard dependency chain
  - Broad path overlap frontend/src/App.*
- Suggestions:
  - Convert state-render dependency to contract dependency
  - Split owned paths
```

Preview 页面展示 before/after：

```text
Before optimization:
wave-0 A
wave-1 B
wave-2 C

After optimization:
wave-0 Contract
wave-1 A B C
wave-2 Integration
```

## API 返回建议

在 preview response 中补充：

```json
{
  "parallelizationMode": "maximize_safe",
  "parallelizationDiagnostics": {},
  "beforeOptimization": {
    "waves": []
  },
  "afterOptimization": {
    "waves": []
  }
}
```

## Tests

1. `parallelizationMode` request alias 可用。
2. conservative 模式保持旧 waves。
3. maximize_safe 模式返回优化后 diagnostics。
4. preview response 包含 before/after 对比。

## 验收标准

- 用户可在 preview/materialize 时选择并行策略。
- UI 能解释当前并行度与瓶颈。
- 用户可回退 conservative 行为。
- API 对旧客户端兼容，未传 `parallelizationMode` 时默认 balanced。

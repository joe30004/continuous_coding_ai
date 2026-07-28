# 通用型最大化并行物化任务 MVP 与滚动实施计划

## MVP 范围

优先做 4 个最小闭环。

### MVP-1：诊断

新增：

```text
parallelizationDiagnostics
```

让系统能解释：

```text
当前 plan 为什么 wave size = 1
```

对应：[Phase 1：并行诊断先行](generic-maximized-parallel-materialization-phase-01-diagnostics.md)

### MVP-2：soft dependency 兼容

给 edge 增加：

```text
hardness
metadata
```

并让 materialization 只生成 hard task dependencies。

对应：[Phase 2：typed dependency 与 hard-only 物化](generic-maximized-parallel-materialization-phase-02-typed-dependency.md)

### MVP-3：contract-first transform

将明显可 contract 化的 implementation 串行链改成：

```text
contract -> impl A
contract -> impl B
contract -> impl C
impl A/B/C -> integration
integration -> verification
```

对应：[Phase 3：lightweight contract package](generic-maximized-parallel-materialization-phase-03-lightweight-contract.md)

### MVP-4：wave packing

用 hard edges 重新 pack waves，让同一层尽量塞满到 `maxParallelism`。

对应：[Phase 5：resource-aware wave packing](generic-maximized-parallel-materialization-phase-05-resource-aware-wave-packing.md)

## 推荐开发顺序

```text
1. Phase 1 diagnostics
2. Phase 2 typed dependency + materialization hard-only
3. Phase 3 lightweight contract optimizer
4. Phase 5 resource-aware wave packing
5. Phase 4 owned paths/resource hints refinement
6. Phase 6 API/UI mode selection
7. Phase 7 scheduler explanation enhancement
```

其中 Phase 4 和 Phase 5 可并行开发，但建议先完成 Phase 2，确保 hard/soft edge 语义稳定。

## 关键验收标准

1. 对线性但可 contract 化的计划，系统能生成多任务并行 wave。
2. 对真正 hard dependency，如 DB migration -> model -> API，不会错误并行。
3. `maxParallelism` 成为有效上限，而不是无效配置。
4. soft dependency 不生成 `task_dependencies`。
5. scheduler 仍能用 runtime locks/capacity 兜底。
6. UI 能解释每个任务为什么不能并行。
7. 用户可以选择 `conservative` 回退旧行为。
8. 旧 execution plan wire 数据仍可读取。
9. 旧 `dependencies: list[str]` 行为保持 hard dependency 兼容。

## 风险与缓解

### 风险：错误并行导致集成冲突

缓解：

- conservative 模式保留旧行为；
- high-risk capability、DB/API/lockfile 默认 blocking；
- scheduler resource lock 继续兜底；
- integration package 必须存在并执行最终合并验证。

### 风险：soft dependency 误判

缓解：

- MVP 只对明确 implementation/interface/mock 类型依赖做 contract transform；
- diagnostics 记录每个 transform 的原因；
- UI 支持 preview before/after。

### 风险：schema 兼容

缓解：

- 新字段全部有默认值；
- wire parser 对缺失字段兼容；
- 旧 list dependencies 默认 hard。

### 风险：过度拆分导致任务管理成本上升

缓解：

- `maxParallelism` 仍作为上限；
- policy 可按复杂度控制最大拆分数；
- integration/final verification 汇总结果。

## 阶段交付建议

### 第一批交付

- Phase 1
- Phase 2

目标：不改变行为，但让系统可解释并为 hard/soft dependency 打基础。

### 第二批交付

- Phase 3
- Phase 5

目标：让可 contract 化的线性实现链真正变成并行 wave。

### 第三批交付

- Phase 4
- Phase 6
- Phase 7

目标：减少资源冲突、完善用户控制和运行时解释。

# 通用型最大化并行物化任务技术方案索引

> **状态：partial / roadmap index（2026-07-28 标注）**
>
> 本索引对应的诊断、typed dependency、optimizer、resource-aware packing 和 API/UI 模式已部分落地；仍需以 `DOCS/tasks/README.md` 中的状态矩阵判断每个阶段的实现程度。

本方案已按阶段拆分到以下文件，便于逐步实现、评审和验收。

## 总览与滚动计划

- [方案总览](generic-maximized-parallel-materialization-overview.md)
- [MVP 与推荐实施顺序](generic-maximized-parallel-materialization-mvp-rollout.md)

## 分阶段实现

1. [Phase 1：并行诊断先行](generic-maximized-parallel-materialization-phase-01-diagnostics.md)
2. [Phase 2：typed dependency 与 hard-only 物化](generic-maximized-parallel-materialization-phase-02-typed-dependency.md)
3. [Phase 3：lightweight contract package](generic-maximized-parallel-materialization-phase-03-lightweight-contract.md)
4. [Phase 4：owned paths 与 resource hints 精细化](generic-maximized-parallel-materialization-phase-04-owned-paths-resource-hints.md)
5. [Phase 5：resource-aware wave packing](generic-maximized-parallel-materialization-phase-05-resource-aware-wave-packing.md)
6. [Phase 6：API / UI 并行模式](generic-maximized-parallel-materialization-phase-06-api-ui-modes.md)
7. [Phase 7：调度器解释增强](generic-maximized-parallel-materialization-phase-07-scheduler-explanations.md)

## 目标结构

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

## 核心验收

- 可 contract 化的线性实现链能生成多任务并行 wave。
- 真正 hard dependency 不会被错误并行。
- `maxParallelism` 成为有效上限。
- soft dependency 不生成 `task_dependencies`。
- scheduler 继续用 locks/capacity/human gates 兜底。
- UI 能解释为什么不能并行以及如何优化。

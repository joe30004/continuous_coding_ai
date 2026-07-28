# Phase 7：调度器解释增强

## 目标

调度器继续作为运行时安全兜底，同时增强 blocked/skipped 的解释，让 UI 能回答“为什么这个 ready task 没有被启动”。

## 保留的安全检查

`app/services/materialized_dag_scheduler.py` 中的 `select_ready_materialized_work_item_tasks()` 继续检查：

- task startable status；
- unsatisfied dependencies；
- human gate；
- capacity；
- active resource lock；
- selected batch lock conflict。

## 增强 BlockedMaterializedTask

增加：

```python
parallelization_hint: str | None = None
```

示例 hint：

```text
unsatisfied_dependency:
  This task is blocked by hard dependencies. If this is only an interface dependency, regenerate the plan with parallelizationMode=maximize_safe.

predicted_resource_conflict:
  Split ownedPaths or move shared entrypoint changes into integration package.

parallelism_limit_reached:
  Increase maxParallel only if diagnostics show enough independent ready packages.
```

## Dry-run start preview

增强 dry-run start response，返回：

```json
{
  "selectedTaskIds": [],
  "blocked": [],
  "parallelizationDiagnostics": {}
}
```

## Reason 到 hint 映射

建议新增 helper：

```python
def _parallelization_hint_for_blocked_task(
    *,
    reason: str,
    task_id: str,
    resource_key: str | None = None,
    upstream_task_ids: list[str] | None = None,
) -> str | None:
    ...
```

初版映射：

```text
unsatisfied_dependency -> explain hard dependency / suggest contract dependency
human_gate_pending -> explain approval/spec freeze
human_gate_required -> explain manual gate
project_task_capacity_full -> explain project capacity
work_item_task_capacity_full -> explain work item capacity
code_capacity_full -> explain code bucket limit
resource_lock_conflict -> explain active lock
predicted_resource_conflict -> explain selected-batch conflict and ownedPaths split
parallelism_limit_reached -> explain maxParallel cap
```

## Tests

1. unsatisfied dependency 返回 upstream task ids 和 hint。
2. selected batch lock conflict 返回 conflicting task id、resource key 和 hint。
3. capacity full 返回对应 capacity reason 和 hint。
4. dry-run response 包含 diagnostics。

## 验收标准

- 调度器不负责静态优化，只做运行时安全兜底。
- 每类 blocked reason 都有可读解释。
- UI 能展示 blocked reason、conflicting task、resource key、upstream task 和建议。
- dry-run 能预览本次最多能启动哪些任务。

# Task Parallel Implementation Phase 04: Auto Continuation and Isolation Gates

## 背景

Phase 03 已实现 materialized DAG 的 ready-task 启动服务，但仍需要用户或外部调用手动启动下一批 ready tasks。

Phase 04 的目标是让 DAG 能在上游 Task 完成后自动续跑下游 Task，并把 `max_parallelism`、human gate、resource lock / isolation hints 纳入启动前 gate，使并行从“能跑”升级为“安全地自动跑”。

---

## 目标

1. 上游 Task 成功后自动发现下游 ready tasks。
2. 自动启动下一批 ready tasks，而不是要求用户手动点击。
3. `max_parallelism` 对同一 WorkItemPlan / ExecutionPlan 生效。
4. 启动前检查 human gate、resource hints、capability/path 冲突。
5. `plan_task_execution` 优先读取 WorkPackage structured isolation hints。
6. runtime lock conflict 时任务进入 blocked / retry，而不是直接失败。
7. reconciler 提供 missed trigger 兜底。

---

## 非目标

1. 不引入 Temporal parent workflow；该能力放到 Phase 05。
2. 不修改 workflow YAML 内部 node DAG 并行能力。
3. 不实现 PatchSet / Arbiter。
4. 不新增 WorkPackage / PatchSet 独立表。

---

## 自动续跑流程

```text
TaskWorkflow finalizes upstream task
  -> mark task SUCCEEDED / FAILED
  -> recompute WorkItem status
  -> find downstream ready tasks for same materialized plan
  -> apply max_parallelism and isolation gate
  -> enqueue/start next ready batch
```

只启动“下一批 ready tasks”，避免在单个 finalize activity 中递归启动整条长链。

---

## 启动前 Gate

```text
can_start(task):
  dependencies_satisfied
  AND task_status_startable
  AND plan_materialized
  AND planning/materialization_gate_satisfied
  AND runtime_human_gate_not_preblocking
  AND plan_parallelism_capacity_available
  AND no_predicted_exclusive_lock_conflict_in_batch
```

`start_existing_task_workflow` 中已有 dependency check 必须保留，作为最后防线。

---

## Isolation Hints 数据结构

WorkPackage materialized Task 应携带结构化 hints：

```json
{
  "executionPlan": {
    "schemaVersion": 1,
    "planId": "plan_xxx",
    "packageId": "pkg-api",
    "waveId": "wave-2",
    "parallelGroup": "wave-2",
    "maxParallelism": 3
  },
  "isolationHints": {
    "affectedPaths": ["app/api/**"],
    "requiredCapabilities": ["api_contract"],
    "resourceLockHints": [
      {
        "resourceKey": "path:app/api",
        "mode": "exclusive",
        "reason": "Predicted API path modification"
      }
    ],
    "worktreeRequired": true,
    "branchRecommended": true
  },
  "humanGateRequired": false
}
```

Isolation 优先级：

```text
1. WorkPackage structured hints
2. workflow YAML isolation
3. task text / path token fallback
```

---

## Dynamic Downgrade

同一个 wave 内如果 ready tasks 有 lock conflict，应自动降级为较小 batch：

```text
Wave 2 planned:
  A || B || C

Predicted conflict:
  A conflicts with B on app/api/**

Actual batch:
  Batch 2.1: A || C
  Batch 2.2: B after A completes
```

这不是失败，而是安全降级。

---

## Repository / Service 能力

建议新增或扩展：

```python
select_next_ready_materialized_plan_tasks(
    work_item_id: str,
    plan_id: str,
    max_parallel: int | None,
    exclude_running: bool = True,
) -> ReadyTaskSelection

record_task_blocked_by_parallelism(task_id: str, reason: str) -> None
record_task_blocked_by_resource_lock(task_id: str, lock_key: str) -> None
```

`ReadyTaskSelection` 应包含：

- selected tasks。
- ready but deferred tasks。
- blocked reasons。
- parallelism count。
- predicted conflict edges。

---

## Reconciler 兜底

`reconciler` 应定期扫描：

```text
materialized WorkItemPlan
  with succeeded upstream tasks
  and downstream startable tasks
  and no running workflow_start_outbox item
```

发现 missed trigger 后调用 Phase 03 的 start-ready service。

---

## 关键代码触点

- `app/temporal_app/activities.py`
  - `finalize_task`
  - `finalize_pipeline_task`
  - `plan_task_execution`
  - `_resource_locks_for_isolation`
  - `acquire_code_write_lock`
- `app/db/repository.py`
  - task status 更新。
  - WorkItem status recalculation。
  - ready downstream 查询。
  - resource lock records。
- `app/services/task_starter.py`
  - 复用 `start_existing_task_workflow`。
- `app/services/reconciler.py`
  - 增加 missed ready task 兜底。
- `app/workflows/isolation.py`
  - path lock specs / overlap 检测。
- `app/workflows/models.py`
  - `WorkflowIsolationSpec`。
- `requirement_planning/core/predictions.py`
  - `TaskSplitHint.max_parallel_tasks`。
- `tests/test_temporal_activities.py`
- `tests/test_reconciler.py`
- `tests/test_repository.py`

---

## 测试计划

### Auto continuation tests

- upstream succeeded 后 downstream 自动进入 start outbox。
- upstream failed 后 downstream 不启动。
- 多个 downstream ready 时按 `max_parallelism` 限制启动。
- already running / succeeded task 不重复启动。
- missed trigger 可由 reconciler 找回。

### Isolation / lock tests

- structured affected paths 优先生成 path locks。
- capability conflict 不在同 batch 启动。
- path overlap 被预测为 conflict。
- runtime lock conflict 时任务 blocked/retry。
- fallback 到 workflow YAML isolation 仍可用。

### Human gate tests

- planning/materialization gate pending 时不自动续跑。
- human gate required task 不绕过审批。
- independent branch 是否继续执行由 policy 控制。

---

## 验收标准

1. 用户启动 root tasks 后，DAG 可自动推进到下一批 ready tasks。
2. `max_parallelism` 对同一 plan 生效。
3. structured isolation hints 能进入 `plan_task_execution`。
4. resource/capability/path conflict 能导致 batch 降级或 blocked/retry。
5. reconciler 能恢复 missed downstream start。
6. 现有单 TaskWorkflow 行为不被破坏。

---

## 风险与缓解

### 风险 1：自动续跑造成启动风暴

缓解：每次 finalize 只启动下一批，且受 `max_parallelism` 和 outbox 幂等保护。

### 风险 2：过度加锁降低并行收益

缓解：MVP 先保守；后续通过 telemetry 调整 path lock 粒度。

### 风险 3：Temporal activity 中直接启动 workflow 太重

缓解：优先写入 `workflow_start_outbox`，由 reconciler / starter 执行。

---

## 下一阶段

进入 Phase 05：引入 Temporal parent workflow，将整个 WorkItemPlan DAG 作为 durable orchestration 管理。

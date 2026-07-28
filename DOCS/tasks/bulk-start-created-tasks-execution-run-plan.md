# 批量勾选 CREATED 任务并按依赖自动执行方案

> **状态：partial（2026-07-28 标注）**
>
> 本文提出的 execution run 语义已部分体现在 materialized DAG scheduler、execution continuation 和 plan execution API 中；完整的一等 Execution Run 控制面仍属于 project-hardening Phase 02。

## 背景

当前任务启动逻辑只会启动“此刻可以运行”的任务：

- 依赖已满足的任务可以进入 `QUEUED` / `RUNNING`。
- 依赖未满足的任务会继续停留在 `CREATED`。
- 当前可运行阶段可能只是某个 wave，例如 WAVE2。

用户期望是：在页面中勾选所有 `CREATED` 任务并点击启动后，系统不要只处理当前 wave，而是把所有勾选任务纳入同一次执行；当前能运行的立即运行，其他任务保持 `CREATED`，等依赖满足后自动按顺序继续运行。可并行的并行运行，必须串行的按依赖顺序运行。

## 目标

实现“批量启动所有勾选 CREATED 任务”的产品语义：

1. 用户可以一次性选择所有 `CREATED` 任务并启动。
2. 系统只立即启动当前 ready frontier，例如 WAVE2。
3. 其他未满足依赖的任务保持 `CREATED`，不强行进入 `QUEUED` / `RUNNING`。
4. 已勾选但暂不可运行的任务被记录为“已纳入本次执行”。
5. 当前 wave 完成后，调度器自动推进后续 ready wave。
6. 同一 wave 内可并行的任务并行运行；存在依赖、资源锁、人工门禁或并发限制的任务继续等待。

## 非目标

本方案不建议：

- 绕过依赖检查强行启动所有任务 workflow。
- 将所有勾选任务立即改为 `QUEUED`。
- 为等待依赖的任务新增主状态 `WAITING_DEPENDENCY`。
- 让大量 Temporal workflow 提前启动后在 workflow 内部空等依赖。

原因是这些做法会破坏现有任务生命周期语义，并绕过依赖、资源锁、human gate、spec freeze、max parallelism 等调度规则。

## 核心方案

引入或复用一个“执行计划 / execution run”概念，把“用户已经选择这些任务参与执行”和“这些任务现在是否可以启动”分开表达。

点击“启动所有勾选 CREATED 任务”时，系统不逐个强制启动所有 task，而是：

1. 创建一个 active execution run。
2. 记录用户勾选的 task ids。
3. 立即调用现有 ready-task scheduler，只启动当前满足依赖和调度条件的任务。
4. 未满足条件的任务保持 `CREATED`，但通过 execution run / parallel status 显示为“已纳入执行，等待依赖或等待调度条件”。
5. 当任务完成、gate 通过或资源释放后，自动再次调度，推进下一批 ready tasks。

## 推荐用户体验

用户操作：

1. 勾选所有 `CREATED` 任务。
2. 点击启动。
3. 页面显示：

```text
已创建执行计划。
当前可运行任务已启动；其余任务将按依赖关系自动继续执行。
```

任务列表中：

- WAVE2 ready 任务：`QUEUED` / `RUNNING`。
- WAVE3/WAVE4 未 ready 任务：仍是 `CREATED`。
- 未 ready 但已纳入执行的任务显示补充状态：

```text
CREATED · 已纳入执行 · 等待依赖
```

或：

```text
CREATED · 已纳入执行 · 等待 human gate
CREATED · 已纳入执行 · 等待资源锁
CREATED · 已纳入执行 · 等待并发槽位
```

## 后端流程

### 批量启动入口

新增或复用一个 endpoint，例如：

```http
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution-runs
```

请求示例：

```json
{
  "taskIds": ["task-1", "task-2", "task-3"],
  "mode": "auto",
  "maxParallel": null,
  "startMode": "enqueue"
}
```

处理流程：

```text
bulkStartCreatedTasks(project_id, work_item_id, plan_id, task_ids)
  1. 校验 project / work item / plan 存在且匹配
  2. 校验 task_ids 都属于该 plan
  3. 校验 task 当前状态属于可纳入启动集合，例如 CREATED / FAILED / RETRY_LATER
  4. 创建 execution_run，记录 selected_task_ids
  5. 调用 start_ready_materialized_work_item_tasks(...)
  6. 返回已启动、阻塞、跳过、剩余 ready 数量和 execution_run_id
```

响应示例：

```json
{
  "executionRunId": "exec-xxx",
  "status": "RUNNING",
  "started": [
    {
      "taskId": "wave2-task-1",
      "status": "QUEUED"
    }
  ],
  "blocked": [
    {
      "taskId": "wave3-task-1",
      "reason": "dependencies_not_satisfied"
    }
  ],
  "skipped": [],
  "remainingReadyCount": 0
}
```

### Preview / dry-run

建议提供 preview，点击启动前展示影响范围：

```http
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution-runs/preview
```

响应示例：

```json
{
  "wouldStartNow": 3,
  "wouldWaitForDependencies": 12,
  "wouldWaitForHumanGate": 2,
  "wouldWaitForResourceLock": 0,
  "wouldSkip": 1
}
```

UI 可展示：

```text
将立即启动 3 个任务；12 个任务等待依赖；2 个任务等待人工审批；1 个任务将被跳过。
```

## 自动续跑机制

执行 run 创建后，需要在以下事件发生时触发调度：

- task `SUCCEEDED`
- task `FAILED`
- task `RETRY_LATER`
- human gate approved / rejected
- spec freeze gate approved
- resource lock released
- reconciler 发现 active execution run 仍有可推进任务

触发逻辑：

```text
onTaskOrGateStateChanged(event)
  1. 找到相关 work_item / plan 的 active execution_run
  2. 调用 start_ready_materialized_work_item_tasks(...)
  3. 根据返回结果更新 execution_run 汇总状态
  4. 如果仍有未完成任务，保持 RUNNING
  5. 如果所有纳入执行的任务都已终态，结束 execution_run
```

## 与现有 scheduler 的关系

现有 `start_ready_materialized_work_item_tasks(...)` 已经具备核心 ready selection 语义：

- 跳过非 startable 状态任务。
- 阻塞未满足依赖的任务。
- 尊重 spec freeze / human gate。
- 尊重 resource lock。
- 尊重 project / work item / bucket / plan max parallelism。
- 只启动 selected ready task ids。

因此本方案应优先复用现有 scheduler，而不是新增一套并行 DAG 启动逻辑。

推荐新增的是：

1. execution run 持久化。
2. selected task ids 的纳入执行记录。
3. 自动续跑触发器。
4. UI 派生状态。

## Task 状态语义

不建议为等待依赖任务修改主状态。

推荐：

```text
task.status = CREATED
```

同时通过派生字段表达它已纳入执行：

```json
{
  "status": "CREATED",
  "parallelStatus": {
    "includedInExecution": true,
    "executionRunId": "exec-xxx",
    "ready": false,
    "blockedReason": "dependencies_not_satisfied",
    "waitingForTaskIds": ["task-a", "task-b"]
  }
}
```

这样可以同时保持：

- 生命周期准确：任务还没有真正启动 workflow。
- 用户体验准确：任务已经被纳入本次“启动所有”的执行意图。
- 调度语义清晰：等待依赖、等待资源锁、等待 gate、等待并发槽位都属于派生状态。

## Execution run 状态

建议 execution run 支持以下状态：

```text
CREATED
RUNNING
PAUSED_NEEDS_HUMAN
SUCCEEDED
FAILED
PARTIAL_FAILED
CANCELLED
```

汇总信息可包含：

```json
{
  "total": 17,
  "queued": 2,
  "running": 3,
  "succeeded": 5,
  "failed": 0,
  "waitingForDependencies": 7,
  "waitingForHumanGate": 0,
  "waitingForResourceLock": 0,
  "waitingForCapacity": 0
}
```

页面顶部可展示：

```text
执行中：已完成 5 / 17，运行中 3，等待依赖 7。
```

## 并发与顺序规则

调度器每次推进时都重新计算 ready frontier：

1. 所有上游依赖已成功的任务成为候选。
2. human gate 未通过的任务阻塞。
3. spec freeze 未通过的任务阻塞。
4. resource lock 冲突的任务阻塞。
5. 达到 project / work item / bucket / plan 并发限制时，剩余 ready 任务继续等待。
6. 同一轮中没有冲突且容量允许的任务并行启动。

因此：

- WAVE2 内可并行的任务会并行启动。
- WAVE3 只有在 WAVE2 对应依赖完成后才启动。
- 如果某个下游任务只依赖 WAVE2 中的一个任务，它可以在该依赖完成后尽早启动，不必等待整个 WAVE2 全部完成，除非计划显式要求 wave barrier。

## 错误与边界情况

### 部分任务不可纳入执行

如果用户勾选的任务中包含非 startable 状态任务，例如已经 `RUNNING` / `SUCCEEDED`，建议返回 `skipped`，不要使整个请求失败，除非全部都不可纳入。

### 依赖失败

如果上游依赖失败，下游任务应继续保持 `CREATED`，并在派生状态中显示：

```text
CREATED · 已纳入执行 · 上游失败
```

execution run 可进入：

```text
PARTIAL_FAILED
```

或在策略要求 all-or-nothing 时进入：

```text
FAILED
```

### 人工门禁

如果存在 pending human gate，execution run 可以保持：

```text
PAUSED_NEEDS_HUMAN
```

通过后继续自动调度。

### 取消执行

取消 execution run 不一定要取消已经运行中的 task；建议分为两个选项：

1. 取消后续自动启动：已运行任务继续完成。
2. 取消全部：尝试取消已 queued / running 的 workflow，并停止后续自动启动。

## 分阶段实施计划

### Phase 1：批量启动意图

- 新增或复用 execution run 表 / 字段。
- 支持保存 selected task ids。
- 新增 bulk start endpoint。
- 首次调用 `start_ready_materialized_work_item_tasks(...)`。
- 未 ready 任务保持 `CREATED`。

### Phase 2：自动续跑

- 在 task 终态变更后触发 scheduler。
- 在 human gate / spec freeze gate 通过后触发 scheduler。
- 在 resource lock 释放后触发 scheduler。
- 增加 reconciler 兜底，扫描 active execution runs 并推进 ready tasks。

### Phase 3：UI 派生状态

- 在 task summary / parallel status 中返回 `includedInExecution`、`executionRunId`、`blockedReason` 等字段。
- 列表中展示“已纳入执行 / 等待依赖 / 等待 gate / 等待资源锁 / 等待并发槽位”。
- 顶部展示 execution run 汇总进度。

### Phase 4：终态聚合与取消

- 根据 selected task ids 计算 execution run 终态。
- 支持 `SUCCEEDED` / `FAILED` / `PARTIAL_FAILED` / `CANCELLED`。
- 支持取消后续自动启动。

## 验收标准

1. 勾选所有 `CREATED` 任务并启动时，请求成功创建 execution run。
2. 当前 ready wave 的任务进入 `QUEUED` / `RUNNING`。
3. 未满足依赖的任务保持 `CREATED`。
4. 未满足依赖但已纳入执行的任务能在 UI / API 中显示“已纳入执行”。
5. 上游任务成功后，下游 ready 任务能自动启动。
6. 并行限制、resource lock、human gate、spec freeze 仍然生效。
7. 所有纳入执行的任务完成后，execution run 自动进入终态。
8. 不会出现未满足依赖的任务被强行启动 workflow 的情况。

## 一句话结论

“启动所有 CREATED”应实现为“创建一个 active execution run 并自动推进 DAG”，而不是“立即启动每个 task”。当前可运行 wave 立即启动，其他任务保持 `CREATED` 并标记为已纳入执行；后续由 scheduler / parent workflow 按依赖和并发规则自动推进。
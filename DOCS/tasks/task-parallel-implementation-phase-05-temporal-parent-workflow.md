# Task Parallel Implementation Phase 05: Temporal Parent Workflow for WorkItemPlan DAG

## 背景

Phase 03/04 用应用层 service、finalize trigger 和 reconciler 实现 DAG 启动与续跑。该方案落地风险低，但 orchestration 状态分散在 API/service/reconciler/TaskWorkflow 中。

Phase 05 将 materialized WorkItemPlan DAG 提升为 Temporal durable orchestration，由 parent workflow 统一管理 child TaskWorkflow 的启动、等待、失败策略和并发批次。

---

## 目标

1. 新增 `WorkItemPlanExecutionWorkflow` 或类似 parent workflow。
2. Parent workflow 读取 materialized DAG。
3. Parent workflow 并发启动 ready child `TaskWorkflow`。
4. Parent workflow 等待 child completion 并解锁 downstream batch。
5. 支持 fail-fast / continue-independent 失败策略。
6. 统一记录 plan execution running / completed / failed。
7. 保留 Phase 03/04 service path 作为 fallback。

---

## 非目标

1. 不修改单个 workflow YAML 内部 node DAG 串行限制。
2. 不让 child TaskWorkflow 绕过自身 dependency / lock / human gate 检查。
3. 不实现 Patch Queue。
4. 不自动 merge patch。

---

## Parent Workflow 模型

```text
WorkItemPlanExecutionWorkflow.run(work_item_id, plan_id)
  -> load materialized task DAG
  -> mark plan execution running
  -> while unfinished tasks exist:
       select ready batch
       start child TaskWorkflow for each ready task
       await child completions
       record status
       apply failure policy
  -> mark plan execution completed / failed
```

Child workflow 仍使用现有：

```text
TaskWorkflow.run(task_id)
```

---

## Batch Selection

Parent workflow 可复用 Phase 03/04 的 selection 逻辑：

```text
ready tasks
  - dependencies satisfied
  - not running/succeeded
  - within max_parallelism
  - no predicted lock conflict in selected batch
  - human gate policy allows start
```

Temporal workflow 内不宜直接做复杂 DB 查询，应通过 activities 加载 snapshot / 更新状态。

---

## Failure Policy

建议支持三种策略：

```text
fail_fast:
  任一 child failed，则停止启动后续 tasks，plan execution failed。

continue_independent:
  某个 branch failed，只阻塞依赖它的 downstream，其他 independent branch 继续。

manual_review:
  failed 后暂停 plan execution，等待 human decision。
```

MVP 推荐：`fail_fast`，后续支持 `continue_independent`。

---

## 状态模型

如果暂不新增表，可在 `work_item_plans.raw_plan.executionRun` 或 workflow_runs 关联中记录 snapshot。

长期建议状态：

```json
{
  "executionRun": {
    "schemaVersion": 1,
    "workflowId": "wf_plan_xxx",
    "status": "running",
    "startedAt": "...",
    "completedAt": null,
    "runningTaskIds": [],
    "succeededTaskIds": [],
    "failedTaskIds": [],
    "blockedTaskIds": [],
    "failurePolicy": "fail_fast"
  }
}
```

---

## API

新增或扩展：

```text
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start
GET  /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/status
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/cancel
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry
```

Start request：

```json
{
  "mode": "temporal_parent_workflow",
  "maxParallel": 3,
  "failurePolicy": "fail_fast"
}
```

---

## 关键代码触点

- `app/temporal_app/workflows.py`
  - 新增 `WorkItemPlanExecutionWorkflow`。
  - 参考 `ProjectAgentWorkflow` 的 child workflow / `asyncio.gather` 模式。
- `app/temporal_app/activities.py`
  - load materialized DAG。
  - mark plan execution running/completed/failed。
  - select ready nodes。
  - record child task status。
- `app/temporal_app/worker.py`
  - 注册新 workflow / activities。
- `app/db/repository.py`
  - plan execution status 查询和更新。
  - materialized DAG snapshot。
- `app/api/routes.py`
  - start/status/cancel/retry endpoints。
- `app/api/schemas.py`
  - execution run request / response。
- `tests/test_temporal_activities.py`
- `tests/test_worker_runtime.py`
- `tests/test_api_tasks.py`

---

## 测试计划

### Workflow tests

- parent workflow 启动 root child tasks。
- root child succeeded 后启动 downstream child tasks。
- `maxParallel` 限制 child concurrency。
- child failed 时 `fail_fast` 停止后续启动。
- independent branch 可在后续策略中继续。
- parent workflow retry 不重复启动已完成 child。

### Activity tests

- load materialized DAG 正确。
- ready batch selection 正确。
- execution status update 幂等。
- cancel/retry 状态转换正确。

### API tests

- start execution 创建 parent workflow。
- status 返回 running/succeeded/failed/blocked counts。
- 已有 execution running 时重复 start 返回幂等或 conflict。

---

## 验收标准

1. 一个 WorkItemPlan 可以作为 parent workflow durable execution 启动。
2. Parent workflow 能并发启动 child TaskWorkflow。
3. Parent workflow 能根据 child completion 推进 downstream。
4. Parent workflow 状态可查询。
5. 失败策略明确且可测试。
6. Phase 03/04 service/reconciler path 仍可作为 fallback。

---

## 风险与缓解

### 风险 1：Parent workflow 与 service scheduler 双重启动

缓解：引入 plan execution lock / workflow id 幂等；同一 plan 同时只允许一种 execution mode。

### 风险 2：Temporal workflow 内部逻辑过重

缓解：复杂查询、状态计算放 activity；workflow 只做 deterministic orchestration。

### 风险 3：已有 TaskWorkflow 内部 human gate 与 parent 状态不一致

缓解：Phase 06 专门处理 DAG 级 human gate 策略；本阶段先把 pending child 视为 running/blocked。

---

## 下一阶段

进入 Phase 06：实现 Spec Freeze 与 Acceptance Test Skeleton，把并行 implementation 前置到稳定规格和验收目标之后。

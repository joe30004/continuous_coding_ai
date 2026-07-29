# Phase 02：Execution Run 一等控制面

## 背景

当前 Execution Run 已经形成 plan-scoped detail/continue、全局 run-id detail wrapper、next action 和 UI 面板的控制面闭环。用户可以通过聚合接口知道一个 WorkItem 当前执行到哪里、为什么卡住、下一步该做什么。

当前已有链路：

- 启动 execution：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start`
- 查询 status：`GET /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/status`
- 查询 plan-scoped detail：`GET /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/detail`
- 查询 run-id detail：`GET /execution-runs/{execution_run_id}/detail`
- cancel：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/cancel`
- retry：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry`
- continue：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/continue`
- selected task execution run：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution-runs`
- start-ready：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start-ready`

相关代码：

- `app/api/routes_legacy.py` 中的 execution run handlers。
- `app/api/routes/execution_runs.py` 中的 execution run route bridge。
- `app/services/execution_run_detail.py`
- `app/services/execution_run_continuation.py`
- `app/db/repository.py` 中的 `WorkItemPlanExecutionRunRecord` 与 `get_work_item_plan_execution_run_by_id(...)`。
- `app/static/ui/app.js` 中的 `renderExecutionRunDetailPanel(...)`。

## 阶段目标

把 Execution Run 从“plan 上的一段状态 payload”提升为用户可操作的一等控制面。

目标是用户能回答：

> 这个 WorkItem 现在卡在哪里，为什么卡住，下一步谁来做？

## 设计原则

- 不破坏现有 plan-scoped API。
- 先新增 detail 聚合接口，再逐步抽象为 `/execution-runs/{id}`。
- 所有 blocked / skipped / selected / started 原因必须可解释。
- UI 不应自行拼接多个底层接口才能理解 run 状态。

## 实施步骤

### Step 1：定义 Execution Run Detail response

新增 schema，例如：

```python
class ExecutionRunDetailResponse(BaseModel):
    execution: WorkItemPlanExecutionRunResponse
    work_item: WorkItemResponse
    plan: WorkItemPlanSummaryResponse | None
    tasks: list[TaskSummary]
    running: list[TaskSummary]
    succeeded: list[TaskSummary]
    failed: list[TaskSummary]
    blocked: list[TaskSummary]
    skipped: list[TaskSummary]
    blocked_details: list[ExecutionRunBlockedDetailResponse]
    human_gates: list[ApprovalRequestResponse]
    resource_locks: list[ResourceLockResponse]
    retryable_task_ids: list[str]
    cancellable: bool
    continuable: bool
    next_action: ExecutionRunNextActionResponse
```

### Step 2：新增 detail API

短期沿用现有路径：

```http
GET /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/detail
```

已新增全局资源 detail 路径：

```http
GET /execution-runs/{execution_run_id}/detail
```

该路径复用当前 plan-scoped detail 聚合；当前 run 仍存储在 `work_item_plans.raw_plan_json.executionRun`，不是独立历史表。

### Step 3：补 next action 计算

定义 next action 枚举：

- `wait_running_tasks`
- `continue_ready_tasks`
- `resolve_human_gate`
- `release_or_wait_resource_lock`
- `retry_failed_tasks`
- `cancel_available`
- `completed`
- `failed_terminal`
- `no_action_available`

计算输入：

- execution status
- task statuses
- blocked details
- human gates
- active locks
- failed task ids
- selected task ids

### Step 4：补 continuation 操作

新增：

```http
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/continue
```

行为：

- 仅 service scheduler mode 或可 continuation 的状态允许。
- 调用 `continue_work_item_plan_execution_run(...)`。
- 返回 `ExecutionRunDetailResponse` 或 continuation result。

### Step 5：补 UI 展示

在 WorkItem 页面中增加 Execution Run 面板：

- status badge
- counts
- running tasks
- blocked tasks
- blocker category
- next action
- retry / cancel / continue 按钮
- related human gates
- related locks

### Step 6：补测试

测试入口建议：

- `tests/test_api_execution_runs.py`
- 或从 `tests/test_api_tasks.py` 拆出 execution run 相关测试。

覆盖：

- 未启动返回 404。
- active run detail 返回 running/blocked/succeeded counts。
- blocked by dependency/resource/capacity/human gate 分类正确。
- terminal completed next action 为 completed。
- failed run 暴露 retryable task ids。
- continue endpoint 幂等。

## 验收标准

- 新 API 能返回一个 WorkItem Plan Execution Run 的完整详情。
- 用户无需额外查多个接口即可知道 run 状态和下一步动作。
- blocked reason 被分类为 dependency/resource/capacity/human/hard-failed 等。
- retry/cancel/continue 是否可用由后端明确返回。
- UI 有 Execution Run 面板，能展示 next action。
- 覆盖主要状态组合的 API 测试通过。

## 非目标

本阶段不重构 Temporal workflow，不重写 scheduler，不做 Resource Lock 治理 API 的完整实现。Resource Lock 细节在 Phase 03 补齐。

## 后续依赖

本阶段依赖 Phase 01 的绿色质量基线。完成后进入 Phase 03：Resource Lock 控制面。

# Phase 08：可观测性、调度信号与 WorkItem 生命周期增强实现计划

## Context

用户要求基于 `DOCS/tasks/requirement-planning-phase-08-observability-scheduling-phase-lifecycle.md` 开发实现第 8 阶段能力。当前代码已经完成 WorkItem / Plan / Step 持久化、审批、单任务/多任务 materialization、任务重试、资源锁、人工审批、验证 artifact 与调度基础能力，但缺少面向 WorkItem 的统一可观测视图：无法直接看到总体进度、Plan/Step/Task/Workflow/Artifact 映射、按 DeliveryPhase/ProcessPhase 聚合的状态、风险/锁/人审/验证状态、WorkItem 级交付报告，以及供调度系统读取的 planning scheduling signal。

本次推荐先交付“派生式只读观测 + 调度信号 + UI 展示”，不立即引入独立 `work_item_plan_phases` 表。原因是当前 `work_item_plan_steps` 已保存 delivery/process phase 字段，Phase 08 的核心验收大多可以从现有表派生；独立 phase 表只有在需要 Phase 独立状态、独立审批、独立 artifact、独立恢复或调度器按 phase 编排执行时才值得引入。

## Recommended Approach

### 1. 新增 WorkItem 观测服务层

新增 `app/services/work_item_observability.py`，把复杂聚合逻辑从 API route 和 repository 中隔离出来。

该服务负责生成：

- WorkItem overview；
- progress summary；
- derived plan structure（DeliveryPhase -> ProcessPhase -> Step）；
- execution map（PlanStep -> Task -> PipelineStep -> WorkflowRun -> Artifact）；
- risk / lock / human gate / verification view model；
- WorkItem delivery report；
- planning scheduling signal；
- recovery action 列表（先只读，不立即新增危险 mutation）。

服务应复用现有 repository 查询能力和状态常量，避免改动现有执行引擎。

### 2. Repository 增加批量只读上下文查询

修改 `app/db/repository.py`，新增少量只读 dataclass / 方法，为服务层提供一次性上下文，避免 N+1 查询。

建议新增聚合上下文：

- `WorkItemExecutionContext`：包含 `work_item`、`current_plan`、`steps`、`task_links`、`tasks`、`task_dependencies`、`pipeline_steps`、`workflow_runs`、`workflow_node_runs`、`artifacts`、`planning_approvals`、`active_resource_locks`、`planning_traces`。

建议新增方法：

- `get_work_item_execution_context(work_item_id: str, plan_id: str | None = None)`；
- `list_active_resource_locks_for_tasks(task_ids: list[str])`（如现有单 task/project 查询不足）；
- 如需要，新增批量 workflow/artifact/node-run 查询 helpers。

必须复用现有方法 / 结构：

- `get_work_item_plan_detail()` / `_get_work_item_plan_detail_in_connection()`；
- `_work_item_task_links_for_plan_in_connection()`；
- `_task_dependencies_for_plan_in_connection()`；
- `get_task_detail()` 的查询模式；
- `list_planning_approval_records()`；
- `list_planning_agent_run_traces()`；
- `list_artifacts_for_workflow_runs()`；
- `list_active_resource_locks()` / `list_active_resource_locks_for_task()`；
- `_recalculate_work_item_status_for_plan_in_connection()` 的状态聚合经验。

### 3. 状态聚合规则

Step 没有独立状态字段，本阶段按执行映射派生：

- 无关联 task 且依赖未满足：`blocked`；
- 无关联 task 且依赖满足：`pending`；
- 任一关联 task 为 `FAILED` / `DEAD_LETTER`：`failed`；
- 任一关联 task 为 `NEEDS_HUMAN` / `WAITING_FOR_APPROVAL` / `BLOCKED_BY_RESOURCE_LOCK`：`blocked`；
- 任一关联 task 为 `RUNNING` / `QUEUED` / `RETRY_LATER`：`running`；
- 所有关联 task 为 `SUCCEEDED`：`completed`；
- 关联 task 为 `CANCELLED`：`cancelled`。

需要同时处理：

- `work_item_task_links.plan_step_id`；
- `work_item_task_links.source_plan_step_ids`；
- 单 pipeline task 覆盖多个 plan steps 的场景。

Phase 状态从子 step 状态派生，并在返回值中标记 `source: "derived"`：

- 任一 failed -> `failed`；
- 任一 blocked -> `blocked` / `awaiting_approval`（由 blocking reason 决定）；
- 任一 running -> `running`；
- 全部 completed -> `completed`；
- 全部 cancelled -> `cancelled`；
- 否则 -> `pending`。

Progress summary 计算：

- `total_steps`、`completed_steps`、`running_steps`、`failed_steps`、`blocked_steps`、`pending_steps`、`cancelled_steps`；
- `progress_percent = completed_steps / total_steps * 100`，无 step 时为 0；
- `current_delivery_phase` / `current_process_phase` / `current_step` 取第一个 running，其次 blocked，其次 pending 的 step；
- `blocking_reasons` 聚合来自 planning approvals、runtime human gates、resource lock 事件、失败 task、未满足依赖。

### 4. API schemas

修改 `app/api/schemas.py`，新增 Phase 08 view-model schemas。代表性新增模型：

- `WorkItemProgressSummaryResponse`；
- `WorkItemOverviewResponse`；
- `WorkItemPlanStepStatusResponse`；
- `WorkItemProcessPhaseResponse`；
- `WorkItemDeliveryPhaseResponse`；
- `WorkItemPlanStructureResponse`；
- `WorkItemExecutionMapEntryResponse`；
- `WorkItemExecutionMapResponse`；
- `PlanningSchedulingSignalResponse`；
- `WorkItemDeliveryReportResponse`；
- `WorkItemRecoveryActionResponse`。

复用已有 schema：

- `WorkItemResponse`；
- `WorkItemPlanSummaryResponse`；
- `WorkItemPlanStepResponse`；
- `PlanningApprovalRecordResponse`；
- `WorkItemTaskLinkResponse`；
- `TaskSummary`；
- `TaskPipelineStepResponse`；
- `WorkflowRunResponse`；
- `WorkflowNodeRunResponse`；
- `ArtifactResponse`；
- `ApprovalRequestResponse`；
- `ResourceLockResponse`（若已有则复用；没有则新增）。

### 5. API routes

修改 `app/api/routes.py`，在现有 WorkItem route block 附近新增 project-scoped endpoints，保持项目现有风格，不新增文档中的全局 `/api/work-items/...` 形式。

新增：

- `GET /projects/{project_id}/work-items/{work_item_id}/overview`；
- `GET /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/structure`；
- `GET /projects/{project_id}/work-items/{work_item_id}/execution-map`；
- `GET /projects/{project_id}/work-items/{work_item_id}/delivery-report`；
- `GET /projects/{project_id}/work-items/{work_item_id}/scheduling-signal`；
- `GET /projects/{project_id}/work-items/{work_item_id}/recovery-actions`。

每个 endpoint 使用现有 `ensure_project_work_item(repository, project_id, work_item_id)` 做 project scope 校验，并按现有 `to_*_response` 风格转换响应。

本次不优先实现 `POST .../phases/{phase_id}:retry` / `:skip`。原因：当前没有 phase 持久状态，也没有 step skipped 持久字段。恢复操作先通过只读 `recovery-actions` 暴露可执行建议，并继续复用现有：

- `POST /projects/{project_id}/work-items/{work_item_id}/tasks/{task_id}/retry`。

如实现过程中必须补充 phase retry，限定为 derived phase 下 failed task 的批量 retry，且高风险 phase 返回需人工审批的阻塞响应，不新增 phase 状态。

### 6. Scheduling signal

在 `app/services/work_item_observability.py` 中先实现纯查询 `PlanningSchedulingSignal`，不改变 `app/services/backlog_scheduler.py` 的执行行为。

初版 signal：

- `work_item_id`；
- `plan_id`；
- `ready_step_ids`；
- `blocked_step_ids`；
- `required_capabilities`；
- `human_gate_blocked`；
- `risk_level`；
- `recommended_concurrency`；
- `blocking_reasons`。

规则：

- ready step：`pending` 且依赖 step 全部 completed，且无 pending human gate；
- blocked step：依赖未满足、人审阻塞、失败上游、锁阻塞或 task blocked；
- capabilities 从 step metadata 的 automation impact hints / materialization metadata 聚合；
- risk level 取 plan/step 最大风险；
- `recommended_concurrency` 初版：高风险或人审阻塞为 1，否则 `min(len(ready_step_ids), 3)`。

### 7. Delivery report

在服务层生成 WorkItem 级报告，不覆盖现有 task-level delivery report。

报告包含：

- original requirement / work item；
- current or approved plan summary；
- actual task summaries；
- completed / skipped / failed / blocked steps；
- planning approvals；
- runtime human gate approvals（可从 linked tasks 查）；
- verification artifacts：`VERIFY_RESULT`、`TEST_RESULT`、`LINT_RESULT`、`TYPECHECK_RESULT`；
- delivery artifacts；
- planning agent fallback traces：来自 `planning_agent_run_traces`；
- active / historical lock summary（初版可优先 active locks + lock events）；
- follow-up recommendations。

### 8. Embedded UI

当前没有独立 frontend 目录，UI 是 `app/api/routes.py` 中 `/ui` 的内嵌 HTML/CSS/vanilla JS。需在同一文件中扩展 UI。

新增 WorkItems 导航和页面：

- WorkItem list；
- WorkItem detail / overview；
- Plan structure；
- Execution map；
- WorkItem delivery report。

需要修改的 UI 区域：

- sidebar nav；
- page sections；
- `state` 增加 WorkItem 相关字段；
- route parser / `allowedRoutes`；
- route hash helpers；
- `renderRoute()` / `refreshCurrentPage()`；
- `changeSelectedProject()` 重置 WorkItem state；
- fetch helpers 使用现有 `api(path, options)`。

复用现有 UI 模式：

- `badgeClass()`；
- `.summary-grid` / `.summary-card`；
- `.detail-grid` / `.detail-item`；
- `.stage-card` / `.artifact-list`；
- `renderArtifact()`；
- `renderDeliveryReport()`；
- `renderHumanGateCard()`；
- task detail 中的 pipeline/workflow/artifact 展示模式。

### 9. Tests

新增 `tests/test_work_item_observability.py`，覆盖 service / repository 聚合：

- plan step -> task -> pipeline step 映射；
- progress summary 统计 succeeded/running/failed/blocked/pending；
- DeliveryPhase / ProcessPhase 派生结构与排序；
- pending approval 产生 blocking reason；
- failed task 映射回 plan step / phase；
- scheduling signal 的 ready/blocked step 与 recommended concurrency；
- execution map 包含 workflow run 与 artifact；
- delivery report 包含 approvals / verification / fallback records。

扩展 `tests/test_api_tasks.py`：

- overview endpoint；
- plan structure endpoint；
- execution-map endpoint；
- delivery-report endpoint；
- scheduling-signal endpoint；
- recovery-actions endpoint；
- cross-project access 404。

扩展现有 UI tests（同文件中已有 `/ui` 渲染和 JS syntax 检查）：

- sidebar/page/allowedRoutes 包含新增 WorkItem routes；
- `refreshCurrentPage()` 覆盖新增 routes；
- 内嵌 JS 仍可通过语法检查。

### 10. Verification

实现后优先运行：

```powershell
python -m pytest tests/test_work_item_observability.py
python -m pytest tests/test_repository.py -k "work_item or materialization or resource_lock"
python -m pytest tests/test_api_tasks.py -k "work_item or ui"
```

再运行更完整验证：

```powershell
python -m pytest
python -m compileall app tests requirement_planning
```

如项目已有 ruff 配置，再运行：

```powershell
python -m ruff check .
```

## Critical Files

- `app/services/work_item_observability.py`（新增）
- `app/db/repository.py`
- `app/api/schemas.py`
- `app/api/routes.py`
- `tests/test_work_item_observability.py`（新增）
- `tests/test_api_tasks.py`
- 可能少量扩展：`tests/test_repository.py`

## Out of Scope for This Implementation

- 不重写 Task 执行引擎；
- 不改变 backlog scheduler 的实际 claim/start 行为；
- 不默认新增 `work_item_plan_phases` 表；
- 不实现需要新持久化审计语义的 `mark step skipped` / `regenerate plan from failed step` / `cancel remaining tasks` / `create follow-up WorkItem` mutation；
- 不把规划 Agent 变成执行 Agent。

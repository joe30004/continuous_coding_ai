# 当前架构总览

日期：2026-07-28

## 1. 系统定位

本项目当前不是单纯的长任务 Task Manager，而是一个面向 AI coding 和长期软件工程任务的 **WorkItem Execution Orchestrator / AI coding task orchestration platform**。

它把自然语言需求或项目 backlog 组织成可审计、可审批、可并行、可恢复的执行链路：

```text
WorkItem
  -> Plan
  -> Execution Plan / WorkPackage DAG
  -> Materialized Task DAG
  -> Execution Run
  -> Resource Lock / Human Gate / Patch Queue
  -> Integration Arbiter
  -> Observe / Retry / Cancel / Recover
```

当前系统已经具备“安全并行任务编排”的骨架；下一阶段重点不是继续堆功能，而是把控制面、解释性、恢复语义和生产化验证补齐。

## 2. 系统边界

```text
FastAPI API / Prototype UI
  - HTTP API、原型 UI、请求校验、错误转换
  - 调用 repository / service / Temporal Client
  - 暴露 WorkItem、Task、Execution Run、Human Gate、Integration 等控制面

SQLite Repository
  - projects / tasks / task_events / artifacts
  - work_items / work_item_plans / materialized task links
  - workflow runs / execution runs / resource locks
  - patch sets / integration runs / project agent state

Requirement Planning Core
  - 纯 Python planning 类型、规则、校验、归一化
  - ExecutionPlan compiler、parallelization optimizer、diagnostics
  - 不直接依赖 app/db/Temporal/resource lock

Temporal Worker
  - TaskWorkflow：单个 Task 的 durable pipeline
  - WorkItemPlanExecutionWorkflow：materialized DAG parent execution
  - IntegrationArbiterWorkflow：patch queue / integration orchestration
  - ProjectAgentWorkflow：项目级持续调度 loop
  - Activities：DB、workflow runtime、git/worktree、agent/backend 等副作用

Runtime Guards
  - Human Gate：人工或策略自动审批
  - Resource Lock：path/capability/integration 等冲突保护
  - Capacity / runtime limits：项目、WorkItem、任务类型容量约束
  - Spec Freeze / Patch Queue：并行 worker 的共同 contract 和集成入口
```

Temporal workflow 只做确定性编排；数据库、时间、文件、git、网络、LangGraph / workflow runtime、agent 调用等副作用放在 API、service 或 activity 层。

## 3. 核心实体

### Project

Project 是执行边界，保存 `repo_path`、默认分支、agent 配置、workflow definitions、project state 等。worker 执行任务时以 Project 的 repo 作为目标上下文。

主要入口：

- API：`POST /projects`、`GET /projects/{project_id}`、`GET /projects/{project_id}/tasks`
- Repository：`app/db/repository.py`

### WorkItem

WorkItem 表达一个需求、问题或项目 backlog 项。它不是直接执行单元，而是 planning 和 execution 的业务根。

主要入口：

- API：`POST /projects/{project_id}/work-items`
- API：`GET /projects/{project_id}/work-items/{work_item_id}/overview`
- API：`GET /projects/{project_id}/work-items/{work_item_id}/execution-map`
- Observability：`app/services/work_item_observability.py`

### Plan / WorkItemPlan

Plan 是需求分析后的逻辑计划，包含步骤、复杂度、风险、human gates、materialization mode 等。它回答“应该做什么”。

主要入口：

- API：`POST /projects/{project_id}/work-items/{work_item_id}/plans/generate`
- API：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/accept`
- Tests：`tests/test_requirement_planning_*`

### Execution Plan / WorkPackage DAG

Execution Plan 是并行执行编译层。它从 PlanStep 生成 WorkPackage、DependencyEdge、ExecutionWave、ConflictGraph、Spec Freeze、Acceptance Test Skeleton 等结构，回答“怎么安全并行执行”。

主要入口：

- Compiler：`requirement_planning/core/execution_plan_compiler.py`
- Optimizer：`requirement_planning/core/parallelization_optimizer.py`
- Diagnostics：`requirement_planning/core/parallelization_diagnostics.py`
- API：`GET /projects/{project_id}/work-items/{work_item_id}/execution-plan`
- Tests：`tests/test_requirement_planning_execution_plan_compiler.py`、`tests/test_execution_plan_parallelization_diagnostics.py`

### Materialized Task

Materialized Task 是真正交给 TaskWorkflow 执行的 Task。它可以来自旧路径 `PlanStep -> Task`，也可以来自新路径 `WorkPackage -> Task`。Task dependencies 表示物化后的 DAG。

主要入口：

- API：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/materialize`
- Scheduler：`app/services/materialized_dag_scheduler.py`
- Tests：`tests/test_materialized_plan_scheduler.py`

### Execution Run

Execution Run 表示一次 materialized WorkItemPlan DAG 的执行尝试，记录 selected / started / blocked / failed / succeeded tasks、attempt、workflow id、failure policy、max_parallel 等。

当前已有 WorkItemPlan 级 execution start/status/cancel/retry，但还不是完整的一等控制面资源。

主要入口：

- API：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start`
- API：`GET /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/status`
- API：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/cancel`
- API：`POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry`
- Continuation：`app/services/execution_run_continuation.py`
- Parent workflow：`app/temporal_app/workflows.py`

### Resource Lock

Resource Lock 是运行时并行安全的核心机制，用于表达 task 或 arbiter 对 path、capability、integration 等资源的占用。scheduler 会在启动前预测冲突；TaskWorkflow / activities 仍保留 runtime lock gate 作为最后防线。

主要入口：

- Scheduler blocker：`app/services/materialized_dag_scheduler.py`
- Task detail：`GET /tasks/{task_id}` 返回 active locks 和 resource lock blocker
- Integration status：`GET /projects/{project_id}/work-items/{work_item_id}/integration/status` 返回 integration active locks
- Repository lock methods：`app/db/repository.py`

当前缺口：active locks API、lock timeline、stale lock 查询、冲突解释、类型化 resource key 治理仍需补齐。

### Human Gate

Human Gate 覆盖 WorkItem planning / materialization 前置审批和 Task workflow 内部审批。策略配置可以决定总是要求人工、按策略自动通过或按 gate type 覆盖。

主要入口：

- Config：`app/work_item_human_gate_config.py`
- Policy：`human_gate_policy.yaml`
- API：`GET /projects/{project_id}/approval-requests`
- API：`GET /projects/{project_id}/human-participation`
- API：`POST /approval-requests/{approval_request_id}/approve`
- API：`POST /human-gates/{approval_request_id}/approve`
- Tests：`tests/test_work_item_human_gate_config.py`、`tests/test_requirement_planning_human_gate_policy.py`

### Patch Queue / PatchSet

Patch Queue 把并行 worker 的代码修改结果结构化为 PatchSet，避免每个 worker 直接修改主工作区并宣称交付。PatchSet 记录 base commit、diff/ref、affected paths、verification result、risk level、spec drift 等。

主要入口：

- Service：`app/services/patch_queue.py`
- API：`GET /projects/{project_id}/work-items/{work_item_id}/patch-queue`
- API：`POST /projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/approve-drift`
- Tests：`tests/test_patch_queue_service.py`

### Integration Arbiter

Integration Arbiter 负责读取 Patch Queue，计算/执行集成，处理 drift、repair work package 和 full verification。WorkItemPlanExecutionWorkflow 已在每个 ready batch 成功后加入 integration barrier，避免下一批任务基于过期 base 继续执行。

主要入口：

- Workflow：`IntegrationArbiterWorkflow` in `app/temporal_app/workflows.py`
- API：`POST /projects/{project_id}/work-items/{work_item_id}/integration/start`
- API：`GET /projects/{project_id}/work-items/{work_item_id}/integration/status`
- API：`POST /projects/{project_id}/work-items/{work_item_id}/integration/cancel`
- API：`POST /projects/{project_id}/work-items/{work_item_id}/integration/retry`
- Tests：`tests/test_patch_queue_service.py`、`tests/test_temporal_activities.py`

## 4. 状态流转

### WorkItem planning flow

```text
WorkItem CREATED
  -> generate plan
  -> optional human gate / approval
  -> accept plan
  -> materialize plan
  -> Task DAG created
```

Plan 侧关注需求和执行结构，不直接执行代码。

### Materialized DAG execution flow

```text
Materialized tasks CREATED
  -> scheduler selects ready batch
  -> TaskWorkflow child runs selected tasks
  -> task succeeds / fails / blocks
  -> batch PatchSet integration barrier
  -> next ready batch
  -> execution run completed / failed / blocked / cancelled
```

ready batch 同时受以下约束影响：

- 上游 task dependencies 是否满足。
- task status 是否 startable。
- max_parallel / capacity 是否允许。
- Human Gate / Spec Freeze 是否放行。
- predicted path/capability/integration resource locks 是否冲突。
- runtime lock gate 是否仍能成功获取锁。

### TaskWorkflow flow

```text
Task CREATED
  -> QUEUED
  -> RUNNING
  -> workflow/runtime nodes
  -> optional human gate
  -> artifacts / patch set / delivery report
  -> SUCCEEDED / FAILED / blocked-like terminal or retry state
```

单个 TaskWorkflow 仍是串行 durable pipeline；并行发生在 WorkItemPlan parent execution 和 materialized task DAG 层。

### Integration flow

```text
PatchSets pending
  -> IntegrationArbiterWorkflow starts
  -> lock integration resource
  -> validate patch sets and drift
  -> apply or report blockers
  -> targeted/full verification
  -> passed / failed / paused_for_drift / needs_repair / cancelled
```

当前系统已有 batch integration barrier，但真实 git integration target、repair loop、回滚和生产级恢复仍是后续重点。

## 5. API 分层

### 基础运行与配置

- `GET /health`
- `GET /ready`
- `GET /ui`
- `GET /builtins` / `GET /builtin-nodes`
- `GET /workflows`、workflow validate / publish / delete
- `GET /human-gate-policy`
- `GET /runtime-limits`

### Project / Task

- `POST /projects`
- `GET /projects`
- `POST /projects/{project_id}/tasks`
- `GET /projects/{project_id}/tasks`
- `POST /projects/{project_id}/tasks/start`
- `POST /tasks/{task_id}/start`
- `POST /tasks/{task_id}/cancel`
- `GET /tasks/{task_id}`
- `GET /tasks/{task_id}/events`
- `GET /tasks/{task_id}/human-gates`

### WorkItem planning / materialization / execution

- `POST /projects/{project_id}/work-items`
- `GET /projects/{project_id}/work-items/{work_item_id}/overview`
- `GET /projects/{project_id}/work-items/{work_item_id}/execution-map`
- `GET /projects/{project_id}/work-items/{work_item_id}/execution-plan`
- `POST /projects/{project_id}/work-items/{work_item_id}/plans/generate`
- `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/materialize`
- `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start`
- `GET /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/status`
- `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/cancel`
- `POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry`

### Human Gate / Project Agent / Integration

- `GET /projects/{project_id}/approval-requests`
- `GET /projects/{project_id}/human-participation`
- `POST /approval-requests/{approval_request_id}/approve`
- `POST /human-gates/{approval_request_id}/approve`
- `POST /projects/{project_id}/agent/start`
- `POST /projects/{project_id}/agent/wake`
- `GET /projects/{project_id}/agent/runs`
- `GET /projects/{project_id}/work-items/{work_item_id}/patch-queue`
- `POST /projects/{project_id}/work-items/{work_item_id}/integration/start`
- `GET /projects/{project_id}/work-items/{work_item_id}/integration/status`

## 6. Temporal workflow 与 activity 分工

### Workflow 职责

Workflow 只负责 deterministic orchestration：

- 选择下一步 activity。
- 等待 child workflow。
- 接收 signal。
- 根据 activity 返回值决定 completed / failed / blocked / cancelled。
- 维护 batch index、workflow id、failure policy 等确定性状态。

### Activity / Service 职责

Activity、service 或 API 层负责所有副作用：

- DB 读写。
- Task 状态、execution run 状态、lock 状态更新。
- Workflow YAML / built-in node 执行。
- git/worktree/patch apply。
- agent backend / Claude CLI 等外部进程。
- 时间、网络和文件系统访问。

## 7. Resource Lock 与并行调度关系

Execution Plan 的 wave 只表示“候选并行”，不能保证实际可并行。实际启动还要经过 scheduler 的运行时约束：

```text
candidate wave / ready set
  -> dependency check
  -> status check
  -> human gate / spec freeze check
  -> max_parallel / capacity check
  -> predicted resource lock compatibility
  -> start TaskWorkflow
  -> runtime resource lock acquisition
```

因此，Resource Lock 是 DAG 并行的兜底安全机制；后续要把它从底层 gate 提升为用户可理解的控制面：谁锁住了谁、冲突资源是什么、何时释放、用户下一步能做什么。

## 8. Human Gate 与审批流关系

Human Gate 是执行安全边界，不只是 UI 待办。它可能出现在：

- WorkItem planning / materialization 前：确认需求、确认计划、确认高风险 materialization。
- TaskWorkflow 内：需求确认、diff review、patch review 等节点。
- Patch Queue / Integration：spec drift approval、高风险 patch delivery approval。

策略自动通过也必须留下审计记录，不能静默跳过。人工决策后需要 signal 对应 workflow 或唤醒 project agent，避免审批完成后系统不继续。

## 9. 当前缺口和下一阶段路线

### Phase 00 已解决的问题

- 根 README 的项目定位从早期 MVP 更新为 WorkItem execution orchestration platform。
- 当前架构、核心实体和主链路被集中说明。
- `DOCS/tasks` 主要阶段文档建立状态矩阵。
- 明显过期文档被标注为历史快照、过期或部分实现。

### 下一阶段优先级

1. **Phase 01：质量基线和 CI（已完成当前基线）**
   - Ruff、pytest collection 和 full pytest 已作为当前门禁固定。
   - CI 已覆盖 Python 3.12、Node 22、Ruff、pytest 和 degraded smoke。
   - 默认 pytest 收集会跳过 focused re-export 测试文件，避免同一批 API 测试重复运行；显式指定 focused 文件时仍可单独运行。

2. **Phase 02：Execution Run 控制面（已完成当前控制面切片）**
   - Plan-scoped detail/continue、全局 run-id detail wrapper、next action、retry/cancel/continue 可用性和 UI 面板已形成闭环。
   - 当前 run 仍存储在 `work_item_plans.raw_plan_json.executionRun`；后续如需完整历史，再引入独立 execution run 表。
   - 后续继续补 timeline、scheduler decision events 和更细 recovery 解释。

3. **Phase 03：Resource Lock 控制面**
   - active locks API、lock timeline、task blockers、stale lock、conflict explanation。

4. **Phase 04：Retry / Cancel / Recovery 协议**
   - 明确 Task、WorkflowRun、ExecutionRun、ResourceLock、Outbox 的状态机和恢复规则。

5. **Phase 05+：模块化、真实 agent execution loop、生产化验证**
   - 拆分 UI/API/repository 服务边界。
   - 让 Project Agent 和真实 Claude CLI / backend execution 成为可控闭环。
   - 完善真实 git integration、repair loop、verification 和交付准入。

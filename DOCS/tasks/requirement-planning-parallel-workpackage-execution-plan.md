# Requirement Planning: Parallel WorkPackage Execution Plan

> **状态：historical-snapshot / partial（2026-07-28 标注）**
>
> 本文是 WorkPackage / ExecutionPlan 并行执行的基础设计。compiler、optimizer、materialization、scheduler 和 parent workflow 已部分落地；具体当前状态请以 `DOCS/tasks/README.md` 中的并行执行矩阵和代码为准。

## 背景

本项目已经具备 `WorkItem -> WorkItemPlan -> WorkItemPlanStep -> Task` 的基础链路，也已有 `multi_task` 物化、`task_dependencies`、workflow isolation、resource lock、worktree 等能力。

直接方案是将一个 `WorkItemPlanStep` 物化成一个 `Task`，通过 step dependencies 形成 Task DAG。该方案实现简单，也能复用现有 `multi_task`，但长期看会把“需求怎么拆”和“任务怎么跑”绑定得过紧。

更好的方案是引入一个并行执行编译层：

```text
WorkItem
  -> Logical Plan DAG                 # 需求语义拆分
  -> Execution Plan / WorkPackage DAG # 并行执行编排
  -> Task / WorkflowRun               # 实际执行单元
```

核心原则：**PlanStep 不直接等于 Task。PlanStep 表达“应该做什么”，WorkPackage 表达“怎么并行执行”。**

---

## 目标

1. 支持将一个较大的 WorkItem 安全拆成多个可并行执行单元。
2. 避免 “一个 PlanStep = 一个 Task” 导致的任务碎片化。
3. 在 materialization 前预测路径锁、能力锁、依赖冲突和 human gate。
4. 支持 preview 展示并行 wave、冲突原因、最大并行度和降级策略。
5. 让并行实现最终通过受控 integration / verification 收口。
6. 保持 `requirement_planning.core` 与 app/db/Temporal/resource lock 的架构边界。

---

## 非目标

1. 不在第一阶段实现单个 `TaskWorkflow` 内部的 DAG 并行执行。
2. 不让 core 层直接依赖 DB、Temporal、workflow loader、resource lock 或 worktree。
3. 不默认为每个拆分任务创建独立 worktree；是否隔离应由 ExecutionPlan 和锁预测决定。
4. 不允许并行任务绕过 integration / full verification 直接交付。

---

## 推荐架构

```text
WorkItem
  ↓
Requirement Plan
  - requirement_summary
  - decomposition_strategy
  - open_questions
  - risks
  - human_gates
  - logical_steps[]

  ↓

Parallelization Compiler
  - impact analysis
  - dependency normalization
  - conflict graph
  - wave planning
  - work package grouping
  - lock prediction
  - human gate placement

  ↓

Execution Plan
  - execution_waves[]
  - work_packages[]
  - dependency_edges[]
  - conflict_edges[]
  - integration_nodes[]
  - max_parallelism

  ↓

Materialization
  - Task[]
  - task_dependencies[]
  - workflow isolation metadata
  - integration task
  - verification task
```

四层职责分离：

```text
需求层:     WorkItem / RequirementInput
计划层:     Logical PlanStep DAG
执行编排层: WorkPackage / ExecutionWave / ConflictGraph
运行层:     Task / WorkflowRun / ResourceLock / Worktree
```

---

## 核心概念

### Logical PlanStep

`PlanStep` 表达需求语义，回答：这个需求需要哪些逻辑工作？

示例：

```text
1. 梳理用户标签的数据模型
2. 增加标签表和迁移
3. 增加标签 API
4. 增加前端管理页
5. 增加测试
6. 完成集成验证
```

这些步骤是产品 / 工程语义，不一定等于实际执行 Task。

建议字段：

```json
{
  "id": "step-api",
  "title": "增加标签 API",
  "description": "实现用户标签的创建、查询和删除接口",
  "dependencies": ["step-contract"],
  "affectedPaths": ["app/api/**"],
  "requiredCapabilities": ["api_contract"],
  "riskLevel": "medium",
  "humanGateRequired": false
}
```

### WorkPackage

`WorkPackage` 表达执行单元，回答：哪些逻辑步骤可以由一个 agent / workflow / worktree 独立完成？

示例：

```text
Package A: contract-design
  source steps:
    - 数据模型约定
    - API contract
  role:
    - serial precondition

Package B: database-implementation
  source steps:
    - migration
    - repository
    - DB tests
  affected paths:
    - app/db/**
    - tests/test_repository.py

Package C: api-implementation
  source steps:
    - API schema
    - route handlers
    - API tests
  affected paths:
    - app/api/**
    - tests/test_api_tasks.py

Package D: frontend-implementation
  source steps:
    - UI page
    - client API
  affected paths:
    - frontend/**

Package E: integration-verification
  source steps:
    - merge
    - full test
    - status update
```

### ExecutionWave

`ExecutionWave` 表达并行批次。Wave 内部的 package 理论上可以并行，但仍受 task dependency、resource lock、human gate 和 worker capacity 限制。

示例：

```text
Wave 0:
  - requirement-analysis

Wave 1:
  - contract-design

Wave 2:
  - database-implementation
  - api-implementation
  - frontend-implementation
  - docs-or-tests

Wave 3:
  - integration-merge

Wave 4:
  - full-verification
```

### ConflictGraph

`ConflictGraph` 记录哪些 package 不应并行，以及原因。

冲突来源包括：

1. `affectedPaths` 重叠。
2. `requiredCapabilities` 冲突。
3. 都需要修改 database schema。
4. 都需要修改同一个 API contract。
5. 一个依赖另一个的输出。
6. 一个是 high risk / human gate step。
7. 二者都需要独占 workflow capability。

示例：

```json
{
  "leftPackageId": "pkg-api",
  "rightPackageId": "pkg-db",
  "reason": "Both packages may update app/api/schemas.py contract types",
  "severity": "blocking"
}
```

---

## 并行编译算法

### Step 1: 生成 Logical Plan DAG

先生成普通 plan，保留需求语义和依赖关系。

```text
logical_steps:
  - id
  - title
  - description
  - dependencies
  - affected_paths
  - required_capabilities
  - risk_level
  - human_gate_required
```

对于 L / XL WorkItem，不应默认生成纯链式依赖：

```text
step-1 -> step-2 -> step-3 -> step-4
```

应生成可并行的 DAG：

```text
analysis -> contract
contract -> implement-api
contract -> implement-db
contract -> implement-ui
contract -> implement-tests
implement-* -> integration
integration -> verification
```

### Step 2: 构造 ConflictGraph

对每两个 logical step 或 candidate package 判断是否冲突。

```text
step-api  --conflict?-- step-db
step-api  --no conflict-- step-ui
step-ui   --no conflict-- step-docs
```

冲突结果不一定只用于禁止并行，也可以用于 package 合并。例如 API 与 DB 如果共享 contract 文件，可能应合并为一个 `backend-contract-implementation` package。

### Step 3: 按依赖做拓扑分层

基于 dependencies 形成初始 wave：

```text
Wave 0: 无依赖
Wave 1: 只依赖 Wave 0
Wave 2: 只依赖 Wave 0/1
```

### Step 4: 在每个 wave 内做 packing

不要机械地把每个 step 变成一个 Task。应把适合一起执行的 step 合并成 WorkPackage。

可以合并：

- 同一路径模块。
- 同一能力域。
- 同一测试边界。
- 任务太小。
- 拆开后集成成本高。
- 存在 blocking conflict，但合并后更安全。

不合并：

- 路径互不重叠且可独立完成。
- 能并行节省明显时间。
- 不同 worktree 更安全。
- human gate 风险不同。
- 验证边界可以独立闭环。

### Step 5: 限制最大并行度

最大并行度应保守计算：

```text
max_parallel_tasks = min(
  taskSplit.maxParallelTasks,
  available_worker_capacity,
  non_conflicting_package_count,
  repo_policy_limit
)
```

建议默认：

```text
S/M: max 1-2
L:   max 2-3
XL:  max 3-4
```

不要一开始就启用大量并行 agent，否则合并成本和冲突风险可能超过收益。

### Step 6: 强制生成 integration / verification package

只要出现并行 implementation package，就必须生成收口节点：

```text
integration-merge
full-verification
delivery-summary
```

规则：**Implementation can be parallel. Integration must be controlled.**

---

## 示例

需求：为 WorkItem 增加批量物化和审批配置能力。

不推荐直接拆成：

```text
Task 1: 修改 schema
Task 2: 修改 API
Task 3: 修改前端
Task 4: 修改测试
```

推荐拆成：

```text
Wave 0:
  Package A: requirement-contract
    - 确定状态流
    - 确定 API contract
    - 确定 DB 字段含义

Wave 1:
  Package B: db-and-repository
    - schema migration
    - repository methods
    - repository tests

  Package C: api-and-schemas
    - pydantic schemas
    - route handlers
    - API tests

  Package D: frontend-or-docs
    - UI preview
    - docs update

Wave 2:
  Package E: integration
    - resolve interface mismatch
    - run full test
    - update final status
```

如果 contract 不明确，则 API 和 DB 不应并行，应先完成 `requirement-contract`。

---

## Product / UI Preview

用户在 materialization 前看到的应是 ExecutionPlan，而不只是 PlanStep 列表。

示例：

```text
这个 WorkItem 被拆成 5 个执行包：

Wave 1:
  1. Contract Design
     串行，必须先完成

Wave 2:
  2. DB Implementation
     可并行
     affected: app/db/**

  3. API Implementation
     可并行
     affected: app/api/**

  4. UI / Docs
     可并行
     affected: frontend/**, DOCS/**

Wave 3:
  5. Integration Verification
     等待 2,3,4 完成

预计最大并行度: 3
需要 human gate: DB migration
锁冲突: 无
推荐 materialization: multi_task
```

如果发现冲突：

```text
API Implementation 和 DB Implementation 都可能修改 app/api/schemas.py。
推荐合并为一个 WorkPackage，避免并行冲突。
```

Preview 应展示：

- execution waves。
- package 列表。
- package 来源 PlanStep。
- affected paths。
- required capabilities。
- human gate。
- conflict reasons。
- max parallelism。
- dynamic downgrade reason。
- integration / verification 收口节点。

---

## 推荐数据模型

第一阶段可以不新增表，把 ExecutionPlan 放在 `work_item_plans.raw_plan.executionPlan` 或 step metadata 中。长期建议独立建模。

### ExecutionPlan

```python
class ExecutionPlan:
    work_item_plan_id: str
    waves: list[ExecutionWave]
    packages: list[WorkPackage]
    dependency_edges: list[ExecutionDependency]
    conflict_edges: list[ConflictEdge]
    max_parallelism: int
```

### ExecutionWave

```python
class ExecutionWave:
    id: str
    index: int
    package_ids: list[str]
    max_parallelism: int
```

### WorkPackage

```python
class WorkPackage:
    id: str
    title: str
    description: str
    source_step_ids: list[str]
    task_type: str
    workflow_id: str | None
    affected_paths: list[str]
    required_capabilities: list[str]
    human_gate_required: bool
    dependencies: list[str]
    parallel_group: str | None
    isolation_mode: str
```

### ConflictEdge

```python
class ConflictEdge:
    left_package_id: str
    right_package_id: str
    reason: str
    severity: str
```

---

## Materialization 策略

Materialization 不应简单执行 `PlanStep -> Task`。应执行：

```text
ExecutionPlan.WorkPackage -> Task
ExecutionPlan.DependencyEdge -> task_dependencies
ExecutionPlan isolation hints -> Task / Workflow isolation metadata
ExecutionPlan integration node -> integration Task
```

推荐规则：

1. 一个 WorkPackage 默认物化为一个 Task。
2. 小而强相关的 PlanStep 可合并到同一个 WorkPackage / Task。
3. 并行 implementation package 必须依赖 contract/design package。
4. integration package 必须依赖所有 implementation package。
5. verification package 必须依赖 integration package。
6. 有 human gate 的 package 在 approval 前不可执行。
7. materialized Task 应携带结构化 isolation hints，而不是只依赖自然语言描述推断路径。

---

## Scheduler 要求

为了让并行安全，scheduler / TaskWorkflow 启动前必须满足：

1. 当前 Task 的所有 `task_dependencies` 已完成。
2. 当前 Task 所需 resource locks 可获取。
3. human gate 已通过或不需要 human gate。
4. worker capacity 未超过 ExecutionPlan 的 `max_parallelism`。
5. 同一 wave 内如发生 runtime lock conflict，应自动等待或降级为串行 batch。

动态降级示例：

```text
Wave 2 originally:
  A || B || C

Runtime conflict:
  A conflicts with B

Actual execution:
  Batch 2.1:
    A || C
  Batch 2.2:
    B
```

---

## Rollout Plan

### Phase 1: MVP，不加新表

- 保持现有 WorkItemPlan / WorkItemPlanStep 表。
- 在 `raw_plan.executionPlan` 或 step metadata 中保存 ExecutionPlan。
- 增加 Parallelization Compiler。
- Preview API 展示 wave / package / conflict / max parallelism。
- Materialization 从 ExecutionPlan 生成 Task。

### Phase 2: 调度门控补强

- 确认并补齐 Task 启动前的 dependency check。
- Task 启动前检查 resource lock 和 human gate。
- 支持 wave 内 runtime conflict 降级。

### Phase 3: isolation hints 接入执行层

- materialized Task 写入 affected paths 和 required capabilities。
- `plan_task_execution` 优先读取结构化 isolation hints。
- fallback 才从 workflow YAML 或 task text 中推断 path tokens。

### Phase 4: 独立持久化 WorkPackage

新增表，例如：

```text
work_item_plan_execution_packages
work_item_plan_execution_dependencies
work_item_plan_execution_conflicts
```

用于更稳定地支持 preview、approval、materialization、retry 和审计。

### Phase 5: IntegrationWorkflow 强化

- 支持多个 upstream worktree / branch / patch。
- 支持冲突检测。
- 支持合并顺序选择。
- 支持完整验证。
- 失败时生成修复 WorkPackage / Task。
- 成功后统一更新 WorkItem 状态。

---

## 与直接 multi_task 方案的关系

直接 `PlanStep -> Task` 仍可作为 fallback 或简单需求的快捷路径：

```text
XS/S/M: direct task 或 simple multi_task
L/XL:   ExecutionPlan / WorkPackage 编译
```

推荐策略：

- 简单需求：继续用单 Task 或直接 multi_task。
- 中等需求：允许少量 PlanStep 直接物化。
- 大型需求：必须经过 ExecutionPlan 编译。
- 出现并行 implementation：必须生成 integration / verification 收口。

---

## 最终建议

目标架构应是：

```text
WorkItemPlan 负责“需求怎么拆”
ExecutionPlan 负责“任务怎么跑”
TaskWorkflow 负责“单个执行包怎么执行”
IntegrationWorkflow 负责“多个执行结果怎么合并”
```

也就是：

```text
WorkItem
  -> Logical Plan DAG
  -> Parallelization Compiler
  -> ExecutionPlan:
       Wave 0: analysis
       Wave 1: contract
       Wave 2: api || db || ui || docs
       Wave 3: integration
       Wave 4: verification
  -> Materialized Tasks
```

该方案相比直接 `PlanStep -> Task` 更稳、更可解释，也更适合后续做自动调度、锁预测、失败恢复和 UI 可视化。

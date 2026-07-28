# WorkItem 不限流、Task 执行限流改造方案

> **状态：superseded / partial（2026-07-28 标注）**
>
> 本文的核心语义已被 materialized DAG scheduler、runtime limits、capacity gate 和 resource-aware 调度吸收。后续并发控制请以 `DOCS/current-architecture-overview.md` 与 `project-hardening-phase-03-resource-lock-control-plane.md` 为准。

## 背景

当前系统已经支持把一个 WorkItem 的执行计划物化为多个 Task，并通过 materialized DAG scheduler 启动 ready tasks。现有并行控制主要分散在三处：

1. WorkItem materialized plan 启动时的 `maxParallel` / `executionPlan.maxParallelism`。
2. ProjectAgent 的 `max_concurrent_tasks`。
3. `runtime_limits.yaml` 中的 `code_task_isolation.concurrency`。

这些机制已经能限制“拆分后的 Task”并行启动，但语义上仍容易被理解为“WorkItem 层并行限制”。为了让模型更清晰，建议明确改造成：

```text
WorkItem 层：需求/计划/状态聚合，不做执行并发限制。
Task 层：真正执行时做并发、类型、资源锁和 DAG 依赖限制。
```

---

## 目标

1. WorkItem 创建、规划、物化不因执行并行数被限制。
2. 拆分后的 Task 在启动执行前统一经过 Task-level concurrency gate。
3. 支持按 Project、WorkItem、Task 类型和资源锁控制并发。
4. 保留 DAG dependency check：只有 ready tasks 可以进入执行候选集。
5. 保留人工收紧能力：API 请求仍可以传 `maxParallel` 临时降低某次启动批次的并行度。
6. 对 UI/API 文案明确：限制对象是 Task execution，不是 WorkItem。

---

## 非目标

1. 不取消 DAG 依赖校验。
2. 不取消资源锁。
3. 不取消人工 gate / spec freeze gate。
4. 不让所有 materialized tasks 一次性无保护启动。
5. 不改变单个 TaskWorkflow 内部的串行 pipeline 执行模型。

---

## 当前现状

### 1. Materialized plan 的 `maxParallel`

API request schema 中已有 `maxParallel`：

```text
app/api/schemas.py
- StartReadyMaterializedPlanRequest.max_parallel
- WorkItemPlanExecutionStartRequest.max_parallel
- WorkItemPlanExecutionRetryRequest.max_parallel
```

启动入口：

```text
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start-ready
```

路由中把请求的 `maxParallel` 传给 scheduler：

```text
app/api/routes.py
- start_ready_project_work_item_plan_execution(...)
```

调度服务：

```text
app/services/materialized_dag_scheduler.py
- select_ready_materialized_work_item_tasks(..., max_parallel=None)
- start_ready_materialized_work_item_tasks(..., max_parallel=None)
```

当前有效并行数来自：

```text
requested_max_parallel
executionPlan.maxParallelism
```

解析逻辑：

```text
app/db/repository.py
- resolve_materialized_plan_max_parallel(...)
```

当前规则是：如果多个来源都存在，取更小值；都不存在则不设置这一层上限。

### 2. ProjectAgent 的 `max_concurrent_tasks`

ProjectAgent 创建/更新时有 `max_concurrent_tasks`，默认值为 1：

```text
app/api/schemas.py
- CreateProjectAgentRequest.max_concurrent_tasks = 1
- UpdateProjectAgentRequest.max_concurrent_tasks

app/db/schema.py
- project_agents.max_concurrent_tasks INTEGER NOT NULL DEFAULT 1
```

自动调度 backlog 时用于计算容量：

```text
app/temporal_app/project_agent_activities.py
- capacity = max(0, min(limit, agent.max_concurrent_tasks - active_count))
```

### 3. Runtime limits 的任务类型隔离

默认配置定义在：

```text
app/platform_nodes/runtime_limits.py
```

默认值：

```yaml
code_task_isolation:
  concurrency:
    max_code_tasks_per_project: 1
    max_doc_test_tasks_per_project: 2
```

API：

```text
GET /runtime-limits
PUT /runtime-limits
```

当前没有保存 `runtime_limits.yaml` 时，API 会返回默认 YAML。该限制主要用于 ProjectAgent 选择可运行 backlog items 时的 task bucket capacity。

---

## 推荐目标模型

### 分层语义

```text
WorkItem
  - 需求/计划单元
  - 可以并行创建
  - 可以并行规划
  - 可以并行物化
  - 不代表执行资源占用

Task
  - 执行单元
  - 启动前必须通过 concurrency gate
  - 受 DAG 依赖、资源锁、人工 gate 和类型限流约束
```

### 推荐配置结构

建议保留兼容旧字段，同时新增更直观的 Task execution 配置：

```yaml
task_execution:
  concurrency:
    max_running_tasks_per_project: 3
    max_running_tasks_per_work_item: 2
    max_code_tasks_per_project: 1
    max_doc_test_tasks_per_project: 2
```

字段含义：

| 字段 | 含义 |
|---|---|
| `max_running_tasks_per_project` | 同一 Project 下最多同时 QUEUED/RUNNING 的 Task 数 |
| `max_running_tasks_per_work_item` | 同一 WorkItem 物化出的 Task 最多同时 QUEUED/RUNNING 的数量 |
| `max_code_tasks_per_project` | 同一 Project 下 code bucket Task 并发上限 |
| `max_doc_test_tasks_per_project` | 同一 Project 下 docs/tests bucket Task 并发上限 |

兼容策略：

```text
新字段存在：优先使用 task_execution.concurrency。
新字段不存在：回退到 code_task_isolation.concurrency。
```

---

## 调度规则

对每次要启动的 ready task batch，统一计算：

```text
project_capacity = max_running_tasks_per_project - active_project_task_count
work_item_capacity = max_running_tasks_per_work_item - active_work_item_task_count
request_capacity = request.maxParallel, if provided
plan_capacity = executionPlan.maxParallelism, if provided

effective_capacity = min(non-null capacities)
```

然后从 ready tasks 中按顺序选择，逐个检查：

1. Task 状态是否 startable。
2. 是否已有 `workflow_id` 或 active workflow。
3. 上游 dependencies 是否全部满足。
4. 是否被 human gate / spec freeze gate 阻塞。
5. 是否超过 project/work_item capacity。
6. 是否超过 code/docs/tests bucket capacity。
7. 是否与 active resource locks 冲突。
8. 是否与本批次已选择 tasks 的 predicted locks 冲突。

未被选择的 Task 应返回明确原因，例如：

```text
parallelism_limit_reached
project_task_capacity_full
work_item_task_capacity_full
code_capacity_full
doc_test_capacity_full
resource_lock_conflict
predicted_resource_conflict
unsatisfied_dependency
human_gate_pending
not_startable_status
already_running
already_succeeded
```

---

## API 语义调整

### 保留 `maxParallel`

保留当前请求体：

```json
{
  "maxParallel": 2,
  "dryRun": false
}
```

但文档和 UI 应明确：

> `maxParallel` 是本次启动 ready tasks 的临时上限，不是 WorkItem 数量上限。

### Response 建议增加容量字段

当前 response 已有 `maxParallel`、`effectiveMaxParallel`、`activeCount`、`capacity` 等字段。建议进一步区分：

```json
{
  "limits": {
    "requestedMaxParallel": 2,
    "planMaxParallelism": 4,
    "maxRunningTasksPerProject": 3,
    "maxRunningTasksPerWorkItem": 2,
    "maxCodeTasksPerProject": 1,
    "maxDocTestTasksPerProject": 2,
    "effectiveCapacity": 1
  },
  "activeCounts": {
    "project": 2,
    "workItem": 1,
    "code": 1,
    "docsTests": 0
  }
}
```

这样用户可以看出为什么某些 Task 没有启动。

---

## 数据模型建议

### MVP：不新增表

MVP 可以复用现有数据：

- `tasks.status`
- `tasks.workflow_id`
- `work_item_task_links`
- `task_dependencies`
- `resource_locks`
- task/materialized execution hints

通过查询计算 active counts。

### 后续优化：可增加统计视图或 Repository 聚合方法

建议新增 repository 方法：

```python
count_active_tasks_for_project(project_id: str) -> int
count_active_tasks_for_work_item(work_item_id: str, plan_id: str | None = None) -> int
count_active_task_buckets_for_project(project_id: str) -> dict[str, int]
```

active task 定义建议统一为：

```text
tasks.status IN ('QUEUED', 'RUNNING')
OR workflow_start_outbox.status IN active statuses
```

---

## 代码改造步骤

### Phase 1：命名和文档澄清

1. 更新 API/OpenAPI/UI 文案：`maxParallel` 表示 ready Task 启动上限。
2. 在 response 中显示 `effectiveMaxParallel` 和 active counts。
3. 将现有 docs 中“WorkItem 并行数”统一改成“WorkItem 内 Task 执行并行数”。

### Phase 2：新增通用 Task execution concurrency config

1. 在 `app/platform_nodes/runtime_limits.py` 增加 `task_execution.concurrency` 模型。
2. 在 `app/api/schemas.py` 增加对应 response/request schema。
3. `GET /runtime-limits` 默认 YAML 增加新字段。
4. `PUT /runtime-limits` 支持保存新字段。
5. 保留 `code_task_isolation.concurrency` 兼容旧配置。

### Phase 3：Repository 增加 active count 聚合

新增方法：

```python
count_active_tasks_for_project(project_id)
count_active_tasks_for_work_item(work_item_id, plan_id)
count_active_task_buckets_for_project(project_id)
```

并补测试覆盖：

- QUEUED/RUNNING 计入 active。
- SUCCEEDED/FAILED/CREATED 不计入 active。
- workflow_start_outbox 中等待启动的任务计入 active。

### Phase 4：Materialized DAG scheduler 接入 Task-level gate

在 `select_ready_materialized_work_item_tasks` 中新增：

1. project-level capacity。
2. work-item-level capacity。
3. code/docs/tests bucket capacity。
4. response 中返回详细 capacity snapshot。

保持现有检查顺序：

```text
状态 -> 依赖 -> human gate -> capacity -> locks -> selected
```

### Phase 5：ProjectAgent 复用统一 Task-level gate

目前 ProjectAgent 内部已有 `max_concurrent_tasks` 和 bucket capacity 检查。建议逐步抽出公共服务，例如：

```python
TaskExecutionConcurrencyService
```

由以下路径共同使用：

- materialized DAG scheduler
- ProjectAgent backlog selection
- parent WorkItemPlanExecutionWorkflow auto continuation

避免并发规则在多个文件中漂移。

---

## 兼容性策略

1. 现有 API 请求体 `maxParallel` 不变。
2. 现有 `executionPlan.maxParallelism` 不变。
3. 现有 `code_task_isolation.concurrency` 继续可读。
4. 新增 `task_execution.concurrency` 后优先使用新字段。
5. 如果所有 limit 都为空，则只受 DAG、状态、human gate 和资源锁限制。

---

## 风险与注意事项

### 1. SQLite 写竞争

Task 并行数提高后，SQLite 写入竞争会更明显。需要确认 repository 写操作具备合理 retry / transaction 边界。

### 2. Temporal workflow 爆发

如果 project-level 上限设置过高，Temporal workflow 和 activity 数量会快速增加。建议默认值保守。

### 3. 资源锁比并行数更重要

即使并行容量允许，也不能绕过 resource lock。容量只回答“还能启动几个”，资源锁回答“这些任务是否安全同时启动”。

### 4. UI 需要解释 blocked reason

如果用户只看到“没启动”，很难判断是依赖、并发、资源锁还是 human gate。Response 和 UI 都应该显示具体 blocked reason。

---

## 建议默认值

```yaml
task_execution:
  concurrency:
    max_running_tasks_per_project: 3
    max_running_tasks_per_work_item: 2
    max_code_tasks_per_project: 1
    max_doc_test_tasks_per_project: 2
```

理由：

- 同项目最多 3 个执行任务，避免本地资源被打满。
- 同 WorkItem 最多 2 个子任务，允许前后端/测试文档等低冲突并行。
- code task 仍保持 1，降低文件冲突和集成风险。
- docs/tests 可为 2，通常冲突和风险较低。

---

## 验收标准

1. 可以同时创建/规划/物化多个 WorkItem，不受 Task 执行并发限制。
2. 启动 materialized tasks 时，超过容量的 Task 返回明确 blocked reason。
3. `maxParallel` 只影响本次 Task 启动批次，不限制 WorkItem 创建/规划/物化。
4. `runtime_limits.yaml` 可以配置 project/work_item/task bucket 级并发。
5. ProjectAgent 和 materialized DAG scheduler 使用一致的并发规则或共享服务。
6. 测试覆盖：
   - project capacity full
   - work item capacity full
   - code bucket full
   - docs/tests bucket full
   - request `maxParallel` 收紧
   - execution plan `maxParallelism` 收紧
   - resource lock 与 capacity 同时存在时的 blocked reason

---

## 推荐结论

应该将语义明确为：

```text
WorkItem 不限流；Task 执行限流。
```

WorkItem 是需求和计划聚合对象，Task 才是执行资源占用对象。现有代码已经部分符合这个方向，下一步应通过配置命名、response 字段和公共 concurrency gate 服务，把这个模型固定下来。

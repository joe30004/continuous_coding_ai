# Phase 06：多 Task Materialization 与状态聚合技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 6 阶段技术实现文档，聚焦一个 `WorkItem` / `ApprovedPlan` 如何落地为多个本项目现有 `Task`，以及如何聚合子任务状态、处理失败恢复和重跑。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-03-workitem-plan-persistence-api.md`
- `DOCS/tasks/requirement-planning-phase-04-materialization-to-task.md`
- `DOCS/tasks/requirement-planning-phase-05-approval-audit-fallback.md`
- `DOCS/tasks/task-decomposition-model.md`

---

## 1. 阶段目标

Phase 04 使用保守策略：一个 ApprovedPlan 生成一个 pipeline Task。

本阶段在此基础上扩展为：

```text
WorkItem
  -> ApprovedPlan
      -> PlanStep A -> Task A
      -> PlanStep B -> Task B
      -> PlanStep C -> Task C
  -> WorkItem status aggregation
```

核心目标：

1. 支持一个 WorkItem materialize 成多个 Task。
2. 支持 PlanStep 与 Task 的多种映射关系。
3. 支持 Task 之间依赖关系。
4. 支持 WorkItem 状态从子 Task 聚合。
5. 支持失败子任务重试和局部重跑。
6. 为后续自动化调度、锁预测和并发执行打基础。

---

## 2. 非目标

本阶段不做：

- 不实现 Agent 自动判断所有拆分边界。
- 不实现 resource lock 真实预测算法。
- 不实现代码 worktree 隔离细节。
- 不实现复杂 UI。
- 不强制引入 Phase 独立生命周期表。
- 不自动合并多个 PR。

---

## 3. 多 Task 生成策略

支持三种模式：

### 3.1 多个 PlanStep -> 一个 pipeline Task

这是 Phase 04 模式，继续保留。

适合：

- 小任务；
- 强顺序步骤；
- 不需要独立失败恢复；
- 不需要独立锁。

### 3.2 一个 PlanStep -> 一个 Task

适合：

- Step 需要独立执行生命周期；
- Step 需要独立验证；
- Step 需要独立 resource lock；
- Step 可以单独失败和重试。

### 3.3 一个 PlanStep -> 多个 Task

适合：

- 一个 Step 内部包含多个并行实现单元；
- 需要按模块拆分；
- 需要独立 worktree / branch；
- 需要多 Agent 并行处理。

第一版建议优先实现 3.2。

---

## 4. 何时生成独立 Task

推荐规则：

| 条件 | 是否独立 Task |
|---|---|
| 需要独立 resource lock | 是 |
| 需要独立 worktree / branch | 是 |
| 可以并发执行 | 是 |
| 失败恢复边界明确 | 是 |
| 验证方式完全不同 | 是 |
| 涉及不同模块负责人 | 是 |
| 只是同一实现的连续小步骤 | 否 |
| 只是分析 / 设计 / 验证流水步骤 | 通常否 |

Policy 示例：

```yaml
multiTaskMaterialization:
  enabledForSizes: ["L", "XL"]
  splitWhen:
    independentLocks: true
    independentVerification: true
    parallelizable: true
    highRiskIsolation: true
```

---

## 5. Materialization Planner

在真正创建 Task 前，先生成 materialization plan。

```ts
interface MaterializationPlanner {
  plan(input: ApprovedPlan): Promise<TaskMaterializationPlan>;
}

interface TaskMaterializationPlan {
  workItemId: string;
  planId: string;
  taskSpecs: TaskSpec[];
  taskDependencies: TaskDependencySpec[];
  aggregationPolicy: AggregationPolicy;
}
```

`TaskSpec`：

```ts
interface TaskSpec {
  idempotencyKey: string;
  sourcePlanStepIds: string[];
  title: string;
  description: string;
  taskType: "pipeline" | "single";
  priority?: number;
  riskLevel: "low" | "medium" | "high";
  affectedAreas: string[];
  requiredCapabilities: string[];
  verificationStrategy: string[];
  metadata: Record<string, unknown>;
}
```

---

## 6. Task 依赖关系

PlanStep dependencies 应转换为 Task dependencies。

规则：

```text
如果 Step A -> Task A
并且 Step B depends on Step A
则 Task B depends on Task A
```

如果多个 Step 合并到同一个 Task：

```text
内部依赖保留为 pipeline step needs
跨 Task 依赖提升为 task dependency
```

如果一个 Step 拆成多个 Task：

```text
下游依赖应等待该 Step 的所有 Task 完成
```

建议模型：

```ts
interface TaskDependencySpec {
  upstreamTaskKey: string;
  downstreamTaskKey: string;
  dependencyType: "finish_to_start";
  sourcePlanStepDependency: string;
}
```

---

## 7. work_item_task_links 扩展

多 Task 模式下，`work_item_task_links` 需要表达 Step 到 Task 的精确关系。

建议字段补充：

```text
plan_step_id
source_plan_step_ids_json
link_type
materialization_key
```

`link_type`：

```text
single_pipeline_task
step_task
split_step_task
aggregate_task
verification_task
```

---

## 8. WorkItem 状态聚合

### 8.1 聚合输入

- 子 Task 状态；
- Task dependency 状态；
- human gate 状态；
- verification 状态；
- materialization errors。

### 8.2 聚合规则

```text
如果任一子 Task failed 且不可自动重试：
  WorkItem = failed 或 partially_failed

如果任一子 Task running：
  WorkItem = running

如果所有子 Task completed：
  WorkItem = completed

如果存在 blocked human gate：
  WorkItem = awaiting_approval

如果存在 pending 但依赖未满足：
  WorkItem = running 或 waiting
```

建议新增 WorkItem 状态：

```text
partially_failed
waiting
```

如果不想扩展状态，也可通过 metadata 表达。

---

## 9. 失败恢复

支持局部恢复：

```text
retry failed task
rerun from failed plan step
rematerialize missing task
cancel remaining tasks
```

规则：

- 不重跑已成功且输出仍有效的 Task。
- 如果上游 Task 输出变化，下游 Task 应标记 stale。
- 如果 Plan 被替换，旧 Task 不应继续自动推进，除非显式允许。

---

## 10. 幂等性

多 Task materialization 更需要幂等控制。

每个 TaskSpec 必须有：

```text
idempotencyKey = plan_id + source_plan_step_ids + task_spec_version
```

重复 materialize：

- 已存在 Task：返回已有 Task。
- 缺失 Task：补创建。
- TaskSpec 变化：需要新 materialization version，不覆盖旧 Task。

---

## 11. 与 resource lock / isolation 的关系

本阶段只承载预测结果，不实际申请锁。

TaskSpec 中预留：

```ts
requiredCapabilities: string[];
affectedAreas: string[];
resourceLockHints?: ResourceLockHint[];
isolationHints?: IsolationHint[];
```

真实预测和申请由 Phase 07 及现有执行系统处理。

---

## 12. API 扩展

### 12.1 预览 materialization

```http
POST /api/work-items/{workItemId}/plans/{planId}:preview-materialization
```

返回：

```json
{
  "taskSpecs": [],
  "dependencies": [],
  "warnings": []
}
```

### 12.2 执行 materialization

```http
POST /api/work-items/{workItemId}/plans/{planId}:materialize
```

请求可指定模式：

```json
{
  "mode": "single_pipeline_task | multi_task",
  "requirePreviewAccepted": true
}
```

### 12.3 重试失败子任务

```http
POST /api/work-items/{workItemId}/tasks/{taskId}:retry
```

---

## 13. 测试策略

单元测试：

- PlanStep -> TaskSpec。
- 多 Step 合并为一个 pipeline Task。
- 一个 Step 生成一个 Task。
- Step dependency 转 Task dependency。
- 一个 Step 拆多个 Task 时下游等待所有子 Task。
- WorkItem 状态聚合。
- 失败子任务重试策略。
- 幂等 materialization。

集成测试：

- L Plan materialize 成多个 Task。
- 一个子 Task 失败后 WorkItem 状态正确。
- 重试失败 Task 不重建成功 Task。
- 重新 materialize 不重复创建 Task。
- human gate 阻塞时 WorkItem 状态正确。

---

## 14. 阶段交付物

本阶段交付物：

- MaterializationPlanner；
- TaskSpec 生成；
- 多 Task 创建；
- Task dependency 写入；
- work_item_task_links 扩展；
- WorkItem 状态聚合器；
- 局部重试 API；
- materialization preview API；
- 幂等修复逻辑；
- 单元测试和集成测试。

验收标准：

- 一个 ApprovedPlan 可以生成多个 Task。
- Task 依赖能正确反映 PlanStep dependencies。
- WorkItem 状态能从子 Task 聚合。
- 子 Task 失败可以局部重试。
- 重复 materialization 不会重复创建任务。
- Phase 04 的单 pipeline Task 模式仍可用。

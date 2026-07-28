# Task Parallel Implementation Phase 02: WorkPackage Materialization

## 背景

Phase 01 只生成并预览 `ExecutionPlan`。Phase 02 开始改变 materialization 粒度：从 `PlanStep -> Task` 升级为 `WorkPackage -> Task`。

本阶段是实现任务并行的第一个关键落地点。

---

## 目标

1. `multi_task` / `execution_plan` materialization 能优先读取 `raw_plan.executionPlan`。
2. 一个 WorkPackage 默认物化为一个 Task。
3. 多个 PlanStep 可以合并到一个 WorkPackage / Task。
4. `ExecutionPlan.dependencyEdges` 写入 `task_dependencies`。
5. 并行 implementation package 出现时，integration / verification package 必须物化为 Task。
6. 保持旧 `PlanStep -> Task` materialization 作为 fallback。

---

## 非目标

1. 不自动启动 materialized tasks。
2. 不实现 ready task scheduler。
3. 不新增 WorkPackage 持久化表。
4. 不实现 PatchSet。
5. 不实现 Integration Arbiter 自动应用 patch。

---

## Materialization 规则

旧路径：

```text
WorkItemPlanStep -> Task
PlanStep.dependencies -> task_dependencies
```

新路径：

```text
ExecutionPlan.WorkPackage -> Task
ExecutionPlan.DependencyEdge -> task_dependencies
ExecutionPlan integration package -> integration Task
ExecutionPlan verification package -> verification Task
```

兼容规则：

```text
mode=multi_task:
  如果 executionPlan 存在且 feature flag 开启，按 WorkPackage materialize
  否则按旧 PlanStep materialize

mode=execution_plan:
  必须存在 executionPlan
  否则返回 400/409
```

---

## 数据模型调整

现有 `TaskMaterializationSpec` 已有大量可复用字段，例如：

- `materialization_key`
- `source_plan_step_ids`
- `title`
- `description`
- `pipeline_steps`
- `affected_paths`
- `required_capabilities`
- `resource_lock_hints`
- `isolation_hints`
- `human_gate_required`
- `verification_strategy`

建议补充字段：

```python
work_package_id: str | None
execution_wave_id: str | None
work_package_role: str | None
parallel_group: str | None
integration_required: bool
```

如果短期不想改 dataclass，可以先放到 task metadata / isolation hints 中：

```json
{
  "executionPlan": {
    "schemaVersion": 1,
    "planId": "plan_xxx",
    "workPackageId": "pkg-api",
    "waveId": "wave-2",
    "role": "implementation",
    "sourceStepIds": ["step-api", "step-tests"],
    "parallelGroup": "wave-2"
  }
}
```

---

## Materialization Key

旧 key：

```text
{plan_id}:step:{step_id}:v1
```

新 key：

```text
{plan_id}:package:{work_package_id}:v1
```

要求：

- ExecutionPlan 模式使用 package key。
- 旧 multi_task fallback 继续使用 step key。
- 重复 materialization 不创建重复 Task。
- 如果 WorkPackage 被重新编译，应通过 schemaVersion / package id / plan version 控制幂等边界。

---

## Task link 语义

一个 Task 可能对应多个 source PlanStep。

建议 `work_item_task_links` 或 link metadata 表达：

```json
{
  "linkType": "work_package_task",
  "sourcePlanStepIds": ["step-api", "step-api-tests"],
  "workPackageId": "pkg-api",
  "executionWaveId": "wave-2",
  "role": "implementation"
}
```

特殊 linkType：

```text
work_package_task
integration_task
verification_task
repair_task   # 后续 Phase 使用
```

---

## API 行为

### Materialize request

建议支持显式模式：

```json
{
  "mode": "execution_plan",
  "requirePreviewAccepted": true
}
```

兼容模式：

```json
{
  "mode": "multi_task"
}
```

当 `mode=multi_task` 且 executionPlan 可用时，可根据 policy 决定是否走 WorkPackage materialization。

### Materialize response

响应应能表达：

- task 对应哪个 WorkPackage。
- task 来源哪些 PlanStep。
- integration / verification task 是否自动生成。
- task_dependencies 是否生成。

示例：

```json
{
  "createdTasks": [
    {
      "taskId": "task_api",
      "workPackageId": "pkg-api",
      "sourcePlanStepIds": ["step-api", "step-tests"],
      "role": "implementation"
    }
  ],
  "dependencies": [
    {
      "upstreamTaskId": "task_contract",
      "downstreamTaskId": "task_api",
      "type": "finish_to_start"
    }
  ]
}
```

---

## 关键代码触点

- `app/db/repository.py`
  - `TaskMaterializationSpec`
  - `TaskDependencySpec`
  - `TaskMaterializationPlan`
  - `_build_task_materialization_plan_in_connection`
  - `_materialize_work_item_plan_as_multi_task`
  - `_insert_task_dependency_in_connection`
  - `_task_dependencies_for_plan_in_connection`
  - `_precheck_work_item_plan_materialization`
- `app/db/schema.py`
  - `work_item_task_links`
  - `task_dependencies`
- `app/api/schemas.py`
  - `MaterializeWorkItemPlanRequest`
  - `MaterializeWorkItemPlanResponse`
  - `PreviewWorkItemPlanMaterializationResponse`
- `app/api/routes.py`
  - preview materialization route
  - materialize route
- `tests/test_repository.py`
- `tests/test_api_tasks.py`

---

## 测试计划

### Repository tests

- ExecutionPlan 有 5 个 WorkPackage，物化出 5 个 Task。
- 一个 WorkPackage 包含多个 PlanStep，Task link 中 `sourcePlanStepIds` 正确。
- dependencyEdges 正确写入 `task_dependencies`。
- integration task 依赖所有 implementation tasks。
- verification task 依赖 integration task。
- 重复 materialization 不重复创建 Task。
- 缺少 executionPlan 时，`mode=execution_plan` 返回错误。
- 旧 `mode=multi_task` fallback 行为不变。

### API tests

- preview 中的 WorkPackage 和 materialization 结果一致。
- response 展示 workPackageId / role / sourcePlanStepIds。
- human gate precheck 仍然生效。

---

## 验收标准

1. WorkPackage 可物化为 Task。
2. 多个 PlanStep 可合并为一个 Task。
3. WorkPackage dependencies 可写入 `task_dependencies`。
4. integration / verification package 可自动补齐并物化。
5. Materialization 幂等。
6. 旧 PlanStep materialization fallback 可用。
7. 未审批 planning/materialization gate 时仍不可 materialize。

---

## 风险与缓解

### 风险 1：UI 假设一个 PlanStep 对应一个 Task

缓解：新增 `sourcePlanStepIds`，用多对一关系替代单一 step id。

### 风险 2：integration / verification task 没有对应 PlanStep

缓解：使用 `linkType=integration_task` / `verification_task`，允许 `plan_step_id` 为空或使用 synthetic step id。

### 风险 3：幂等 key 变化造成重复任务

缓解：ExecutionPlan 模式使用 package key，旧模式继续 step key；测试覆盖重复 materialization。

---

## 下一阶段

进入 Phase 03：新增 materialized plan DAG 的 ready-task scheduler，让已物化的 WorkPackage tasks 可以按依赖启动第一批 root tasks。

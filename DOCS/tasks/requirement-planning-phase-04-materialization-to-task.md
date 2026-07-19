# Phase 04：Plan 到现有 Task / Pipeline 的 Materialization 技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 4 阶段技术实现文档，聚焦如何将已批准的 `ApprovedPlan` 转换为本项目现有 `Task` / `task_pipeline_steps` 执行结构。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-01-core-model-and-rules.md`
- `DOCS/tasks/requirement-planning-phase-03-workitem-plan-persistence-api.md`
- `DOCS/tasks/task-decomposition-model.md`

---

## 1. 阶段目标

本阶段目标是实现从“可审查计划”到“可执行任务”的受控落地。

输入：

```text
ApprovedPlan
work_item_plan_steps
```

输出：

```text
Task
TaskPipelineStep[]
work_item_task_links
```

第一版推荐采用保守模式：

```text
WorkItem -> ApprovedPlan -> PlanSteps -> 一个 pipeline Task
```

即：一个 WorkItem 的一个 ApprovedPlan materialize 成一个现有 Task，该 Task 内部包含多个 pipeline steps。

---

## 2. 非目标

本阶段不做：

- 一个 WorkItem 自动生成多个独立 Task。
- 多 Task 依赖调度。
- 子任务并发执行。
- 子任务独立失败恢复。
- Phase 独立生命周期。
- 自动锁分配。
- 自动创建 PR。

这些能力延后到 Phase 06 / Phase 07。

---

## 3. MaterializationAdapter

独立规划模块不直接知道本项目 `Task`，本项目集成层提供 Adapter。

接口：

```ts
interface MaterializationAdapter {
  materialize(plan: ApprovedPlan): Promise<MaterializationResult>;
}

interface MaterializationResult {
  workItemId: string;
  planId: string;
  createdTaskIds: string[];
  createdPipelineStepIds: string[];
  links: WorkItemTaskLink[];
}
```

Adapter 只接受 `ApprovedPlan`。

禁止：

```text
PlanDraft -> materialize
FinalPlan 未审批 -> materialize
validation failed plan -> materialize
```

---

## 4. 第一版落地策略

### 4.1 单 pipeline Task 模式

推荐第一版：

```text
WorkItem
  -> ApprovedPlan
      -> PlanStep A
      -> PlanStep B
      -> PlanStep C
  -> Task(type=pipeline)
      -> task_pipeline_steps(A)
      -> task_pipeline_steps(B)
      -> task_pipeline_steps(C)
```

优点：

- 复用现有 Task 生命周期。
- 避免过早引入多 Task 调度复杂度。
- 审计链路清晰。
- 可在一个 Task 内部表达步骤依赖。

限制：

- Step 不能独立拥有完整 Task 生命周期。
- Step 失败恢复依赖现有 pipeline 能力。
- 并发执行能力有限。

### 4.2 适用范围

适合：

- XS / S / M；
- 大多数 L 的 MVP；
- 需要先验证 Plan -> Task 链路的场景。

不适合：

- XL 长期多阶段计划；
- 多个 Step 必须并行执行；
- 每个 Step 需要独立 worktree / lock / PR；
- Step 之间需要复杂失败恢复。

---

## 5. PlanStep 到 PipelineStep 映射

建议映射：

| PlanStep 字段 | PipelineStep 字段 / 含义 |
|---|---|
| `title` | step name |
| `description` | step instruction |
| `expectedOutput` | expected artifact / result |
| `acceptanceCriteria` | verification criteria |
| `dependencies` | pipeline step needs |
| `suggestedTaskType` | builtin node / workflow type hint |
| `affectedAreas` | isolation / lock prediction metadata |
| `verificationStrategy` | verification node config |
| `riskLevel` | human gate / review hint |
| `humanGateRequired` | inject human gate marker |
| `deliveryPhase*` | grouping metadata |
| `processPhase*` | grouping metadata |

---

## 6. Pipeline Step 生成规则

### 6.1 Step id

```text
pipeline_step.id = normalize(plan_step.step_key)
```

要求：

- 稳定；
- 不重复；
- 可追踪回 plan step。

### 6.2 needs 映射

```text
pipeline_step.needs = plan_step.dependencies.map(step_key -> pipeline_step_id)
```

写入前必须校验：

- 所有 dependency 存在；
- 无循环；
- 不依赖被过滤掉的 step。

### 6.3 node type 选择

第一版可以使用通用内置节点：

```text
builtin:agent_step
builtin:verification_step
builtin:human_gate
builtin:deliver
```

映射建议：

```text
humanGateRequired = true
  -> 在该 step 前插入 builtin:human_gate

processPhaseName = Verification
  -> builtin:verification_step

其他
  -> builtin:agent_step
```

### 6.4 phase metadata

即使第一版不创建独立 phase 表，也应把 phase metadata 写入 pipeline step metadata：

```json
{
  "workItemId": "wi_123",
  "planId": "plan_1",
  "planStepId": "step_1",
  "deliveryPhase": {
    "id": "mvp",
    "name": "MVP",
    "order": 1
  },
  "processPhase": {
    "id": "implementation",
    "name": "Implementation",
    "order": 3
  }
}
```

---

## 7. Human Gate Marker

本阶段不重新实现 human gate，只在 materialization 时插入或标记需要人审的节点。

规则：

```text
Plan.humanGates 包含 before_materialization：
  materialization 前必须已审批

PlanStep.humanGateRequired = true：
  在对应 pipeline step 前插入 builtin:human_gate
```

示例：

```text
step_design
  -> gate_before_implementation
  -> step_implementation
```

---

## 8. work_item_task_links 写入

materialization 成功后写入：

```text
work_item_task_links
  work_item_id
  plan_id
  plan_step_id? 可空
  task_id
  link_type = single_pipeline_task
```

第一版可写两类 link：

```text
Plan -> Task
PlanStep -> TaskPipelineStep metadata
```

如果 `work_item_task_links` 只存 Task 级别，则 Step 级映射应保存在 pipeline step metadata 中。

---

## 9. 状态流转

materialization 流程：

```text
precheck approved plan
  -> work_item.status = materializing
  -> create Task
  -> create task_pipeline_steps
  -> write work_item_task_links
  -> plan.status = materialized
  -> work_item.status = running 或 approved
```

失败：

```text
transaction rollback
work_item.status = approved 或 failed
plan.status 保持 approved
记录 materialization error
```

推荐：如果失败发生在事务内，恢复为 `approved`，允许重试。

---

## 10. 幂等性

materialization 必须幂等。

规则：

- 同一个 `plan_id` 不应重复创建多个 pipeline Task，除非显式 force rematerialize。
- 如果已存在 `work_item_task_links`，重复请求应返回已有结果。
- 如果上次部分失败，应通过事务避免半成品；无法避免时需要 repair job。

幂等键：

```text
materialization_key = work_item_id + plan_id + plan_version
```

---

## 11. Verification Strategy 映射

PlanStep 中的验证策略应转换为 pipeline 中的验证节点或 metadata。

示例：

```json
{
  "verificationStrategy": [
    "unit tests for complexity scorer",
    "API test for plan approval",
    "manual review for L/XL policy"
  ]
}
```

转换：

```text
如果当前 step 是 Verification phase：
  作为 verification_step instruction
否则：
  保存为该 step 的 expected verification metadata
```

---

## 12. 安全与副作用控制

materialization 是第一个会写入本项目执行系统的阶段，必须受控。

要求：

- 只允许 ApprovedPlan。
- L / XL 如果策略要求人审，必须确认审批已完成。
- 写入 Task / Pipeline 必须在事务内。
- 不得由 Agent 直接调用本阶段 API。
- API 必须记录操作者和来源。

---

## 13. 测试策略

单元测试：

- ApprovedPlan -> Task 映射。
- PlanStep -> PipelineStep 映射。
- dependencies -> needs 映射。
- humanGateRequired 插入 gate。
- Verification phase 映射到 verification node。
- phase metadata 保留。

集成测试：

- materialize 一个 S Plan。
- materialize 一个 M Plan。
- materialize 一个 L Plan，包含 DeliveryPhase + human gate。
- 重复 materialize 返回幂等结果。
- 未审批 Plan materialize 失败。
- 依赖环或缺失依赖时拒绝写入。

---

## 14. 阶段交付物

本阶段交付物：

- `MaterializationAdapter`；
- ApprovedPlan precheck；
- 单 pipeline Task materializer；
- PlanStep -> PipelineStep mapper；
- human gate marker 注入；
- work_item_task_links 写入；
- materialization API 实现；
- 幂等控制；
- 单元测试和集成测试。

验收标准：

- ApprovedPlan 可以稳定转换为一个 pipeline Task。
- PlanStep 的验收标准、依赖、验证策略和 phase metadata 不丢失。
- 未审批 Plan 不能 materialize。
- 重复调用不会重复创建 Task。
- 本阶段不引入多 Task 调度复杂度。

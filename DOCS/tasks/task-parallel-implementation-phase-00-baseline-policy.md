# Task Parallel Implementation Phase 00: Baseline Policy and Compatibility Boundary

## 背景

本阶段基于以下两个设计文档落地：

- `DOCS/tasks/requirement-planning-parallel-workpackage-execution-plan.md`
- `DOCS/tasks/requirement-planning-spec-first-patch-queue-integration-arbiter.md`

当前项目已经有 `WorkItem -> WorkItemPlan -> WorkItemPlanStep -> Task`、`multi_task` 物化、`task_dependencies`、workflow isolation、resource lock、human gate、Temporal `TaskWorkflow` 等基础能力。

Phase 00 不改变执行行为，只定义并行能力的启用边界、兼容策略和后续阶段的共同术语，避免一开始把所有 WorkItem 强制迁移到复杂并行流。

---

## 目标

1. 明确现有 `single_pipeline_task` / `multi_task` 与新 `ExecutionPlan` / `Patch Queue` 的关系。
2. 定义不同复杂度 WorkItem 的默认执行策略。
3. 定义 feature flag / policy / preview 中需要展示的降级原因。
4. 固化现有能力作为后续阶段的测试基线。
5. 保证所有后续改造都能回退到现有 `multi_task` 行为。

---

## 非目标

1. 不新增 DB 表。
2. 不改变当前 materialization 行为。
3. 不启动 ready tasks。
4. 不实现 WorkPackage materialization。
5. 不实现 PatchSet / Patch Queue / Integration Arbiter。
6. 不修改 Temporal workflow 编排方式。

---

## 当前基线

### 已有能力

- `work_item_plans` 保存 WorkItem 计划。
- `work_item_plan_steps` 保存计划步骤和 step dependencies。
- `materialize_work_item_plan(..., mode="multi_task")` 已能将多个 PlanStep 物化为多个 Task。
- `task_dependencies` 已能表达上游 Task 完成后下游 Task 才可启动。
- `start_existing_task_workflow` 启动前会检查 unsatisfied dependencies。
- workflow isolation 已能从 workflow YAML 推导 affected paths / capabilities / human gate。
- resource lock 已能在 TaskWorkflow 执行期间做冲突保护。
- planning human gate 已能在 plan acceptance / materialization 前阻塞。

### 已知缺口

- `multi_task` 只创建 tasks，不自动执行 DAG。
- PlanStep 仍直接对应 Task，缺少 WorkPackage 执行编排层。
- `TaskSplitHint.max_parallel_tasks` 尚未贯穿到调度层。
- materialization preview 中的 isolation hints 尚未成为启动调度决策。
- 缺少 WorkItem 级 DAG scheduler / parent workflow。
- 并行 worker 的最终合并仍缺少 PatchSet / Arbiter 控制。

---

## 策略分层

后续系统应保留四种执行策略：

```text
single_pipeline_task
  用于 XS/S 简单需求，一个 Task 内串行完成。

multi_task
  用于 S/M 或简单 L 需求，PlanStep 直接物化为 Task，保留当前能力。

execution_plan
  用于 L/XL 或跨模块需求，PlanStep 先编译为 WorkPackage / ExecutionWave / ConflictGraph。

patch_queue
  用于高风险、高并行、跨 contract 的需求，在 ExecutionPlan 上增加 Spec Freeze、PatchSet、Integration Arbiter。
```

推荐默认策略：

```text
XS:
  single_pipeline_task

S:
  single_pipeline_task 或 multi_task

M:
  默认 multi_task，可 preview ExecutionPlan

L:
  默认 ExecutionPlan
  如果涉及多个 implementation package，必须生成 integration / verification package

XL:
  默认 ExecutionPlan
  推荐 Spec Freeze
  如果跨 DB/API/UI 或高风险，推荐 Patch Queue

高风险变更:
  DB schema / auth / release / deployment / shared API contract
  必须 Spec Freeze
  可进入 Patch Queue 模式
```

---

## 推荐策略模型

短期不新增表，可以在 `raw_plan` 或 preview response 中增加策略 snapshot：

```json
{
  "parallelizationPolicy": {
    "schemaVersion": 1,
    "strategy": "direct_multi_task",
    "eligible": true,
    "downgradeReasons": [],
    "maxRecommendedParallelism": 2,
    "requiresExecutionPlan": false,
    "requiresSpecFreeze": false,
    "requiresPatchQueue": false,
    "fallbackStrategy": "multi_task"
  }
}
```

长期可以把该策略提升为独立 execution policy 表或项目级配置，但 Phase 00 不做。

---

## API / Preview 要求

扩展 materialization preview 的语义，而不是新增大量 endpoint。

Preview 至少应表达：

```json
{
  "strategy": "multi_task",
  "fallbackStrategy": "single_pipeline_task",
  "parallelizationEligible": true,
  "downgradeReasons": [],
  "warnings": [],
  "requiresHumanGate": false,
  "requiresSpecFreeze": false,
  "requiresPatchQueue": false
}
```

本阶段可以只在文档和测试中固化这些字段语义；实际字段可在 Phase 01/02 增加。

---

## 关键代码触点

- `app/db/repository.py`
  - `materialize_work_item_plan`
  - `preview_work_item_plan_materialization`
  - `_build_task_materialization_plan_in_connection`
  - `_materialize_work_item_plan_as_multi_task`
  - `_precheck_work_item_plan_materialization`
- `app/api/schemas.py`
  - `MaterializeWorkItemPlanRequest`
  - `PreviewWorkItemPlanMaterializationResponse`
  - `MaterializeWorkItemPlanResponse`
- `app/api/routes.py`
  - materialization preview route
  - materialization route
- `requirement_planning/core/predictions.py`
  - `TaskSplitHint`
  - `AutomationPredictionBundle`
- `requirement_planning/core/human_gate_policy.py`
- `app/work_item_human_gate_config.py`
- `tests/test_repository.py`
- `tests/test_api_tasks.py`

---

## 测试计划

### 单元测试

- 小需求默认不强制进入 ExecutionPlan。
- L/XL 需求推荐 ExecutionPlan。
- DB/auth/release/deployment 能触发 Spec Freeze 推荐。
- 高并行/跨模块需求推荐 Patch Queue。
- feature flag 关闭时，策略降级到当前 `multi_task`。

### 回归测试

- 当前 `multi_task` materialization 现有测试全部通过。
- 当前 `single_pipeline_task` 行为不变。
- 当前 plan approval / materialization human gate 行为不变。

---

## 验收标准

1. 已形成明确的策略分层文档。
2. 后续 Phase 01-08 都能引用本阶段定义的策略名称。
3. 现有 `multi_task` 和 `single_pipeline_task` 行为不变。
4. Preview 设计能解释：
   - 为什么使用当前策略。
   - 为什么不进入更高级策略。
   - 是否需要 human gate / Spec Freeze / Patch Queue。
5. 所有新并行能力都有 fallback 策略。

---

## 风险与缓解

### 风险 1：过早复杂化

缓解：默认只对 L/XL 或高风险需求启用 ExecutionPlan / Patch Queue，XS/S/M 继续使用现有路径。

### 风险 2：策略字段与后续真实行为不一致

缓解：Phase 00 只定义 snapshot 语义；Phase 01/02 开始由 compiler / materialization 生成真实字段。

### 风险 3：用户误以为 preview 后会自动执行并行 DAG

缓解：Preview 明确展示当前阶段能力，例如 `materializationOnly: true`、`autoExecution: false`。

---

## 下一阶段

进入 Phase 01：实现 `ExecutionPlan` MVP 编译与 Preview，让系统能从 PlanStep DAG 生成 WorkPackage / ExecutionWave / ConflictGraph，但仍不改变真实执行行为。

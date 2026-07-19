# Phase 03：本项目 WorkItem / Plan 数据模型与基础 API 技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 3 阶段技术实现文档，聚焦本项目集成层如何承载独立规划模块输出的 `WorkItem`、`Plan`、`PlanStep`，并提供基础 API。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-00-architecture-boundary.md`
- `DOCS/tasks/requirement-planning-phase-01-core-model-and-rules.md`
- `DOCS/tasks/requirement-planning-phase-02-agent-runtime-claude-cli.md`（可选）

---

## 1. 阶段目标

本阶段目标是在本项目中新增一层“用户原始需求 / 顶层工作项”的持久化模型，使用户输入不再直接等同于现有 `tasks`。

输入：

```text
RequirementInput
FinalPlan / PlanDraft
Approval decision? 可选
```

输出：

```text
work_items
work_item_plans
work_item_plan_steps
work_item_task_links? 后续阶段写入
```

核心目标：

1. 保存用户原始需求为 `WorkItem`。
2. 保存规划模块输出的 `Plan`。
3. 以第一版扁平化结构保存 `PlanStep`。
4. 支持 Plan 查询、审批状态流转和后续 materialization。
5. 不在本阶段启动执行任务。

---

## 2. 非目标

本阶段不做：

- 不创建本项目现有 `Task`。
- 不写入 `task_pipeline_steps`。
- 不实现多 Task materialization。
- 不实现 resource lock 申请。
- 不实现 workflow 调度。
- 不实现复杂 UI。
- 不引入独立 Phase 生命周期表。

---

## 3. 数据模型概览

推荐第一版使用以下表：

```text
work_items
  用户原始需求 / 顶层工作项

work_item_plans
  针对 WorkItem 的规划版本

work_item_plan_steps
  Plan 中的可审查步骤，扁平化表达 DeliveryPhase / ProcessPhase / Step

work_item_task_links
  WorkItem / Plan / Step 与现有 Task 的映射，Phase 04 起写入
```

第一版不新增 `work_item_plan_phases` 表，避免过早引入 Phase 独立生命周期。

---

## 4. work_items

### 4.1 语义

`work_items` 表示用户提出的顶层需求。

它不是当前可执行任务单元。

### 4.2 字段建议

```sql
CREATE TABLE work_items (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  description TEXT,
  source TEXT NOT NULL DEFAULT 'manual',
  requester TEXT,
  status TEXT NOT NULL,
  current_plan_id TEXT,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 4.3 状态流转

```text
draft
  -> planning
  -> awaiting_approval
  -> approved
  -> materializing
  -> running
  -> completed

任意非终态
  -> failed
  -> cancelled
```

状态含义：

| 状态 | 含义 |
|---|---|
| `draft` | 已创建但尚未生成计划 |
| `planning` | 正在进行需求分析与计划生成 |
| `awaiting_approval` | 计划已生成，等待确认 |
| `approved` | 计划已批准，允许 materialize |
| `materializing` | 正在转换为现有 Task / Pipeline |
| `running` | 已进入执行系统 |
| `completed` | 所有落地任务完成 |
| `failed` | 规划、审批或落地失败 |
| `cancelled` | 用户或系统取消 |

---

## 5. work_item_plans

### 5.1 语义

`work_item_plans` 保存规划模块输出的一版计划。

一个 WorkItem 可以有多个 Plan 版本：

```text
WorkItem
  -> Plan v1 rejected
  -> Plan v2 approved
  -> Plan v3 superseded
```

### 5.2 字段建议

```sql
CREATE TABLE work_item_plans (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL,
  requirement_summary TEXT NOT NULL,
  complexity_size TEXT NOT NULL,
  complexity_score INTEGER NOT NULL,
  complexity_json TEXT NOT NULL,
  decomposition_strategy TEXT NOT NULL,
  open_questions_json TEXT NOT NULL,
  risks_json TEXT NOT NULL,
  human_gates_json TEXT NOT NULL,
  raw_plan_json TEXT NOT NULL,
  validation_status TEXT NOT NULL,
  validation_errors_json TEXT,
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  approved_at TEXT,
  rejected_at TEXT,
  superseded_at TEXT
);
```

### 5.3 Plan 状态

```text
proposed
  -> approved
  -> rejected
  -> superseded
  -> materialized
```

规则：

- 同一 WorkItem 同一时间最多一个 `approved` Plan。
- 新 Plan 批准后，旧 `proposed` Plan 应变为 `superseded`。
- 只有 `approved` Plan 可以进入 materialization。
- `materialized` 表示已经转换到本项目执行系统。

---

## 6. work_item_plan_steps

### 6.1 语义

第一版采用扁平化 Step 表，用可空字段表达 DeliveryPhase / ProcessPhase。

这样可以支持：

```text
XS: Step only
S: Step only
M: ProcessPhase + Step
L: DeliveryPhase + ProcessPhase + Step
XL: 多 DeliveryPhase + ProcessPhase + Step
```

同时避免过早设计独立 Phase 表。

### 6.2 字段建议

```sql
CREATE TABLE work_item_plan_steps (
  id TEXT PRIMARY KEY,
  plan_id TEXT NOT NULL,
  step_key TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  step_order INTEGER NOT NULL,

  delivery_phase_id TEXT,
  delivery_phase_name TEXT,
  delivery_phase_order INTEGER,

  process_phase_id TEXT,
  process_phase_name TEXT,
  process_phase_order INTEGER,

  expected_output TEXT NOT NULL,
  acceptance_criteria_json TEXT NOT NULL,
  dependencies_json TEXT NOT NULL,
  suggested_task_type TEXT,
  affected_areas_json TEXT,
  verification_strategy_json TEXT NOT NULL,
  risk_level TEXT NOT NULL,
  human_gate_required INTEGER NOT NULL DEFAULT 0,
  metadata_json TEXT,

  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 6.3 排序规则

推荐排序：

```text
delivery_phase_order ASC NULLS FIRST
process_phase_order ASC NULLS FIRST
step_order ASC
```

### 6.4 依赖表达

`dependencies_json` 存储依赖的 `step_key` 列表：

```json
["analysis-01", "design-01"]
```

写入前必须校验：

- 引用的 step 存在；
- 不允许自依赖；
- 不允许循环依赖。

---

## 7. work_item_task_links

### 7.1 语义

该表用于后续 Phase 04 / Phase 06 将计划与现有执行系统关联。

本阶段可以先建表，不写入。

### 7.2 字段建议

```sql
CREATE TABLE work_item_task_links (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  plan_step_id TEXT,
  task_id TEXT NOT NULL,
  link_type TEXT NOT NULL,
  created_at TEXT NOT NULL
);
```

`link_type` 建议值：

```text
single_pipeline_task
step_task
aggregate_task
verification_task
```

---

## 8. Repository 接口

```ts
interface WorkItemRepository {
  createWorkItem(input: CreateWorkItemInput): Promise<WorkItem>;
  getWorkItem(id: string): Promise<WorkItem | null>;
  updateWorkItemStatus(id: string, status: WorkItemStatus): Promise<void>;
  setCurrentPlan(workItemId: string, planId: string): Promise<void>;
}

interface WorkItemPlanRepository {
  createPlan(input: CreatePlanInput): Promise<WorkItemPlan>;
  savePlanSteps(planId: string, steps: PlanStepDraft[]): Promise<void>;
  getPlan(planId: string): Promise<WorkItemPlan | null>;
  listPlans(workItemId: string): Promise<WorkItemPlan[]>;
  approvePlan(planId: string): Promise<void>;
  rejectPlan(planId: string, reason?: string): Promise<void>;
  markMaterialized(planId: string): Promise<void>;
}
```

---

## 9. 基础 API

### 9.1 创建 WorkItem

```http
POST /api/work-items
```

请求：

```json
{
  "title": "实现需求分析与任务拆分模块",
  "description": "支持复杂度判断、Plan 生成和 Claude CLI Agent",
  "source": "manual"
}
```

响应：

```json
{
  "workItemId": "wi_123",
  "status": "draft"
}
```

### 9.2 生成 Plan

```http
POST /api/work-items/{workItemId}/plans:generate
```

行为：

```text
work_item.status -> planning
调用 requirement-planning-core
保存 work_item_plans
保存 work_item_plan_steps
如果需要人审：work_item.status -> awaiting_approval
否则可配置为 approved 或仍需显式批准
```

### 9.3 查询 Plan

```http
GET /api/work-items/{workItemId}/plans/{planId}
```

返回：

- Plan 元数据；
- complexity；
- decomposition strategy；
- grouped steps；
- open questions；
- risks；
- human gates；
- validation result。

### 9.4 审批 Plan

```http
POST /api/work-items/{workItemId}/plans/{planId}:approve
POST /api/work-items/{workItemId}/plans/{planId}:reject
```

规则：

- 只有 `proposed` Plan 可以 approve。
- approve 后 WorkItem 进入 `approved`。
- reject 后 WorkItem 回到 `draft` 或保持 `awaiting_approval`，取决于产品策略。

### 9.5 触发 Materialization

```http
POST /api/work-items/{workItemId}/plans/{planId}:materialize
```

本阶段只定义 API，具体实现由 Phase 04 完成。

---

## 10. 与 Agent Runtime 的关系

本阶段应支持两种模式：

```text
RuleOnly:
  API -> Core RuleOnly -> save Plan

Agent Assisted:
  API -> Core -> PlanningAgentRuntime -> save Plan
```

Repository 不关心 Plan 来源，只保存已经过 core validation 的结果。

---

## 11. 事务边界

生成 Plan 时建议事务：

```text
begin
  update work_item.status = planning
  insert work_item_plans
  insert work_item_plan_steps
  update work_item.current_plan_id
  update work_item.status = awaiting_approval / approved
commit
```

失败时：

```text
rollback
work_item.status = failed 或恢复原状态
记录错误事件
```

---

## 12. 测试策略

数据库测试：

- 创建 WorkItem。
- 为同一 WorkItem 创建多个 Plan 版本。
- 保存 XS / S / M / L / XL 不同形态的 steps。
- 校验 Step 依赖引用不存在时失败。
- approve Plan 后旧 Plan 状态正确变化。
- 只有 approved Plan 可 materialize。

API 测试：

- 创建 WorkItem。
- 生成 RuleOnly Plan。
- 查询 Plan grouped view。
- approve / reject Plan。
- materialize 未实现时返回明确状态或 feature flag 错误。

---

## 13. 阶段交付物

本阶段交付物：

- 数据库迁移；
- WorkItem repository；
- WorkItemPlan repository；
- PlanStep 持久化；
- 基础 API；
- Plan grouped view DTO；
- 状态流转校验；
- 数据库和 API 测试。

验收标准：

- 用户原始需求可以保存为 WorkItem。
- 规划结果可以保存为 Plan 和 PlanSteps。
- PlanStep 能表达无 phase、process phase、delivery + process phase 三种形态。
- Plan 可以被批准、拒绝、替换。
- 本阶段不会创建现有 `Task`，不会启动执行副作用。

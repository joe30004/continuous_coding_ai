# Phase 08：可观测性、调度优化与 Phase 生命周期增强技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 8 阶段技术实现文档，聚焦 WorkItem / Plan / Step / Task 的可观测性、执行状态展示、调度优化，以及是否引入独立 Phase 生命周期。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-03-workitem-plan-persistence-api.md`
- `DOCS/tasks/requirement-planning-phase-05-approval-audit-fallback.md`
- `DOCS/tasks/requirement-planning-phase-06-multi-task-materialization.md`
- `DOCS/tasks/requirement-planning-phase-07-automation-impact-lock-prediction.md`

---

## 1. 阶段目标

本阶段目标是让 WorkItem 从“有计划、有任务”进一步变成“可观察、可恢复、可调度、可治理”的长期工作单元。

核心目标：

1. 展示 WorkItem 总体进度。
2. 展示 Plan / Step / Task 映射关系。
3. 按 DeliveryPhase / ProcessPhase 分组展示状态。
4. 展示风险、锁、验证、人审、失败恢复入口。
5. 支持调度系统基于 Plan / Phase / Step 信息做更优决策。
6. 评估并可选引入独立 `work_item_plan_phases` 表。

---

## 2. 非目标

本阶段不做：

- 不重新设计现有 Task 执行引擎。
- 不强制废弃 Phase 03 的扁平化 steps 结构。
- 不让 Phase 直接替代 Task。
- 不自动解决所有跨 Task merge 冲突。
- 不把规划 Agent 变成执行 Agent。

---

## 3. 可观测性视图

### 3.1 WorkItem Overview

展示：

```text
WorkItem title
status
current plan
complexity size / score
progress percentage
active phase / step
open risks
blocking approvals
failed tasks
next action
```

### 3.2 Plan Structure View

按结构展示：

```text
DeliveryPhase: MVP
  ProcessPhase: Analysis
    Step: 梳理现有 Task 语义 -> completed
  ProcessPhase: Implementation
    Step: 新增 work_items 表 -> running

DeliveryPhase: Enhancement
  ProcessPhase: Design
    Step: 多 Task 状态聚合设计 -> pending
```

### 3.3 Execution Mapping View

展示计划与执行系统映射：

```text
PlanStep -> Task -> PipelineStep -> WorkflowRun -> Artifact
```

用于回答：

```text
这个需求现在执行到哪一步？
某个 Task 对应计划中的哪个 Step？
某个失败属于哪个 Phase？
```

---

## 4. 状态聚合指标

建议计算：

```ts
interface WorkItemProgressSummary {
  totalSteps: number;
  completedSteps: number;
  runningSteps: number;
  failedSteps: number;
  blockedSteps: number;
  progressPercent: number;
  currentDeliveryPhase?: string;
  currentProcessPhase?: string;
  currentStep?: string;
  blockingReasons: string[];
}
```

聚合来源：

- `work_item_plan_steps`；
- `work_item_task_links`；
- `tasks`；
- `task_pipeline_steps`；
- human gate records；
- agent run traces；
- verification artifacts；
- resource lock state。

---

## 5. 风险与锁展示

展示：

```text
risk level
risk reasons
affected areas
affected paths
required capabilities
lock status
lock blockers
human gate status
verification status
```

锁状态来自执行系统，不来自规划预测。

规划预测只展示为：

```text
Predicted lock hints
Predicted affected paths
```

实际执行展示为：

```text
Acquired locks
Waiting locks
Released locks
Lock conflict reason
```

---

## 6. Delivery Report

每个 WorkItem 完成后生成交付报告。

报告包含：

- 原始需求摘要；
- ApprovedPlan 摘要；
- 实际执行 Task 列表；
- 完成的 Step；
- 跳过的 Step；
- 失败和恢复记录；
- 验证结果；
- 人审记录；
- Agent fallback 记录；
- 代码变更 / PR 链接；
- 后续建议。

---

## 7. 是否引入 work_item_plan_phases 表

Phase 03 采用扁平化 Step 表。

当出现以下需求时，再考虑引入独立 phase 表：

| 需求 | 是否需要 phase 表 |
|---|---|
| 只按 phase 分组展示 | 不需要 |
| phase 需要独立状态 | 需要 |
| phase 需要独立审批 | 需要 |
| phase 需要独立失败恢复 | 需要 |
| phase 有独立 artifact | 需要 |
| 调度系统按 phase 执行 | 需要 |
| phase 间存在复杂依赖 | 需要 |

---

## 8. work_item_plan_phases 设计

如果引入，建议：

```sql
CREATE TABLE work_item_plan_phases (
  id TEXT PRIMARY KEY,
  plan_id TEXT NOT NULL,
  phase_type TEXT NOT NULL,
  phase_key TEXT NOT NULL,
  parent_phase_id TEXT,
  name TEXT NOT NULL,
  phase_order INTEGER NOT NULL,
  status TEXT NOT NULL,
  goal TEXT,
  acceptance_criteria_json TEXT,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

`phase_type`：

```text
delivery
process
```

状态：

```text
pending
running
awaiting_approval
completed
failed
skipped
cancelled
```

---

## 9. Phase 生命周期

可选增强流程：

```text
DeliveryPhase pending
  -> ProcessPhase Analysis running
  -> ProcessPhase Analysis completed
  -> ProcessPhase Design running
  -> human gate before implementation
  -> ProcessPhase Implementation running
  -> ProcessPhase Verification running
  -> DeliveryPhase completed
```

注意：Phase 生命周期是聚合 / 编排视角，不应替代 Task 生命周期。

---

## 10. 调度优化

调度系统可利用规划信息：

- 优先执行无依赖 Step；
- 并发执行无锁冲突 Task；
- 高风险 Step 插入人审；
- 失败后只重跑受影响 Step；
- 长期 XL WorkItem 分阶段推进；
- 对等待外部审批的 WorkItem 降低调度优先级。

调度输入：

```ts
interface PlanningSchedulingSignal {
  workItemId: string;
  planId: string;
  readyStepIds: string[];
  blockedStepIds: string[];
  requiredCapabilities: string[];
  humanGateBlocked: boolean;
  riskLevel: "low" | "medium" | "high";
  recommendedConcurrency: number;
}
```

---

## 11. 失败恢复入口

UI / API 应提供：

```text
retry failed task
retry failed phase
regenerate plan from failed step
request human decision
cancel remaining tasks
mark step skipped
create follow-up WorkItem
```

规则：

- `regenerate plan` 应创建新 Plan version。
- `mark skipped` 需要记录原因。
- 高风险恢复动作需要人审。

---

## 12. API 建议

### 12.1 WorkItem overview

```http
GET /api/work-items/{workItemId}/overview
```

### 12.2 Plan structure

```http
GET /api/work-items/{workItemId}/plans/{planId}/structure
```

### 12.3 Execution mapping

```http
GET /api/work-items/{workItemId}/execution-map
```

### 12.4 Delivery report

```http
GET /api/work-items/{workItemId}/delivery-report
```

### 12.5 Phase action

```http
POST /api/work-items/{workItemId}/phases/{phaseId}:retry
POST /api/work-items/{workItemId}/phases/{phaseId}:skip
```

---

## 13. 测试策略

单元测试：

- Step 状态聚合为 phase 状态。
- Task 状态聚合为 WorkItem progress。
- human gate blocked 显示阻塞原因。
- failed Task 映射回 PlanStep。
- delivery report 包含验证和审计记录。

集成测试：

- WorkItem 从 planning 到 completed 的 overview。
- 多 Task WorkItem 的 execution map。
- L Plan 按 DeliveryPhase / ProcessPhase 分组展示。
- 失败后 retry 入口生成正确操作。
- phase 表开启 / 关闭两种模式都能展示结构。

---

## 14. 阶段交付物

本阶段交付物：

- WorkItem overview query；
- Plan structure query；
- execution map query；
- progress aggregator；
- risk / lock / human gate view model；
- delivery report generator；
- optional phase table migration；
- phase lifecycle service；
- scheduling signal generator；
- recovery action API；
- 测试。

验收标准：

- 用户可以看到 WorkItem 总体进度和当前阻塞点。
- 可以从 Task 追踪回 PlanStep / Phase。
- 可以从 PlanStep 追踪到 Task / PipelineStep / Artifact。
- 风险、锁、人审、验证状态可见。
- 多 Task WorkItem 的失败可以定位并提供恢复入口。
- 是否引入独立 phase 表有明确策略，不强制过早复杂化。

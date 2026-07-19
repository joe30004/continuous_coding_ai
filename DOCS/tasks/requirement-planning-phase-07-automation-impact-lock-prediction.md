# Phase 07：自动化拆分、影响面预测与锁预测技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 7 阶段技术实现文档，聚焦规则 + Agent 混合判断、项目上下文注入、影响面预测、capability lock 预测、human gate 预测和验证策略推荐。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-02-agent-runtime-claude-cli.md`
- `DOCS/tasks/requirement-planning-phase-03-workitem-plan-persistence-api.md`
- `DOCS/tasks/requirement-planning-phase-04-materialization-to-task.md`
- `DOCS/tasks/requirement-planning-phase-06-multi-task-materialization.md`
- `DOCS/code-task-isolation-phased-plan.md`

---

## 1. 阶段目标

本阶段目标是在计划生成时更准确地预测：

- 需求影响哪些模块；
- 可能修改哪些路径；
- 需要哪些 capability locks；
- 是否需要代码任务隔离；
- 是否需要 human gate；
- 需要什么验证策略；
- 是否适合拆成多个并行 Task。

输出仍然只是 Plan 建议和 hints，不直接申请锁、不直接创建 worktree、不直接执行任务。

---

## 2. 非目标

本阶段不做：

- 不真实申请 resource lock。
- 不真实创建 worktree / branch。
- 不启动代码修改 Agent。
- 不自动合并 PR。
- 不让规划 Agent 写项目文件。
- 不绕过 Plan approval。

---

## 3. ProjectContextProvider

上下文由本项目显式注入，而不是让 Agent 默认读取整个仓库。

接口：

```ts
interface ProjectContextProvider {
  buildPlanningContext(input: RequirementInput): Promise<PlanningContext>;
}
```

输出：

```ts
interface PlanningContext {
  project?: {
    moduleCatalog: ModuleDescriptor[];
    taskTypeCatalog: TaskTypeDescriptor[];
    riskCatalog: RiskDescriptor[];
    verificationCatalog: VerificationDescriptor[];
    capabilityCatalog: CapabilityDescriptor[];
    pathOwnershipCatalog: PathOwnershipDescriptor[];
  };
  examples?: PlanningExample[];
}
```

---

## 4. 项目上下文目录

本项目可注入的上下文：

```json
{
  "moduleCatalog": [
    "api",
    "db",
    "repository",
    "temporal",
    "frontend",
    "scheduler",
    "resource_locks",
    "isolation",
    "human_gate",
    "workflow"
  ],
  "riskCatalog": [
    "task lifecycle",
    "workflow",
    "lock",
    "concurrency",
    "migration",
    "human gate",
    "external side effect"
  ],
  "verificationCatalog": [
    "unit",
    "api",
    "ui",
    "e2e",
    "concurrency",
    "recovery",
    "manual_review"
  ]
}
```

---

## 5. 预测器组件

建议拆成多个可测试组件：

```text
ComplexityClassifier
AffectedAreaPredictor
AffectedPathPredictor
CapabilityLockPredictor
HumanGatePredictor
VerificationStrategyRecommender
TaskSplitRecommender
```

每个组件应支持：

```text
rule-only mode
agent-assisted mode
mock mode for tests
```

---

## 6. AffectedAreaPredictor

职责：根据需求和上下文预测影响模块。

接口：

```ts
interface AffectedAreaPredictor {
  predict(input: PredictAffectedAreaInput): Promise<AffectedAreaPrediction>;
}

interface AffectedAreaPrediction {
  areas: string[];
  confidence: number;
  reasons: string[];
}
```

规则示例：

| 关键词 | affected area |
|---|---|
| workflow / pipeline / Temporal | `workflow`, `temporal` |
| task status / lifecycle | `task_lifecycle`, `db`, `api` |
| lock / resource / concurrency | `resource_locks`, `scheduler` |
| worktree / branch / isolation | `isolation`, `execution` |
| approval / human gate | `human_gate`, `approval` |
| UI / page / button | `frontend`, `api` |

---

## 7. AffectedPathPredictor

职责：预测可能涉及的路径，不要求 100% 准确。

输出：

```ts
interface AffectedPathPrediction {
  paths: Array<{
    pattern: string;
    reason: string;
    confidence: number;
  }>;
}
```

示例：

```json
{
  "paths": [
    {
      "pattern": "app/workflows/**",
      "reason": "需求涉及 workflow 编排",
      "confidence": 0.7
    },
    {
      "pattern": "frontend/src/**",
      "reason": "需要展示计划审批状态",
      "confidence": 0.5
    }
  ]
}
```

用途：

- materialization metadata；
- resource lock hint；
- code task isolation hint；
- 人审提示。

---

## 8. CapabilityLockPredictor

职责：预测任务执行前可能需要的 capability locks。

接口：

```ts
interface CapabilityLockPredictor {
  predict(input: PredictCapabilityLockInput): Promise<CapabilityLockPrediction>;
}

interface CapabilityLockPrediction {
  requiredCapabilities: Array<{
    capability: string;
    scope: string;
    reason: string;
    confidence: number;
  }>;
}
```

示例：

```json
{
  "requiredCapabilities": [
    {
      "capability": "db_schema",
      "scope": "work_items",
      "reason": "计划持久化需要新增表",
      "confidence": 0.8
    },
    {
      "capability": "workflow_definition",
      "scope": "task_pipeline_steps",
      "reason": "PlanStep 会映射到 pipeline step",
      "confidence": 0.7
    }
  ]
}
```

注意：本阶段只输出 hint，不申请锁。

---

## 9. HumanGatePredictor

职责：根据复杂度、风险和预测结果决定人审建议。

输入：

- `ComplexityAssessment`
- affected areas；
- capability locks；
- verification complexity；
- delivery span；
- policy。

输出：

```ts
interface HumanGatePrediction {
  gates: HumanGateDraft[];
  reasons: string[];
}
```

规则：

```text
L / XL -> before_plan_acceptance
涉及 migration / lock / concurrency -> before_execution
涉及外部副作用 -> before_external_side_effect
需要 materialize 多 Task -> before_materialization
```

---

## 10. VerificationStrategyRecommender

职责：为 Plan 或 PlanStep 推荐验证方式。

输出：

```ts
interface VerificationStrategyRecommendation {
  strategies: Array<{
    type: "unit" | "api" | "ui" | "e2e" | "concurrency" | "recovery" | "manual_review";
    target: string;
    reason: string;
    required: boolean;
  }>;
}
```

规则示例：

| 风险 | 验证策略 |
|---|---|
| complexity scorer | unit tests |
| API status transition | API tests |
| Plan approval UI | UI tests |
| resource lock | concurrency tests |
| workflow recovery | recovery tests |
| L / XL policy | manual review |

---

## 11. TaskSplitRecommender

职责：判断是否适合多 Task materialization。

输出：

```ts
interface TaskSplitRecommendation {
  mode: "single_pipeline_task" | "multi_task";
  reasons: string[];
  proposedGroups: Array<{
    sourceStepIds: string[];
    suggestedTaskTitle: string;
    independentLocks: boolean;
    parallelizable: boolean;
  }>;
}
```

默认规则：

```text
XS/S/M -> single_pipeline_task
L -> 默认 single_pipeline_task，可建议 multi_task
XL -> 建议 multi_task，但必须人审
```

---

## 12. Agent Assisted Prediction

对于复杂任务，可以将规则预测结果传给 Agent 复核。

输入：

```json
{
  "requirement": {},
  "rulePredictions": {},
  "projectContext": {},
  "policy": {},
  "outputSchema": {}
}
```

Agent 只能输出结构化 JSON，不得直接读取项目根目录。

规则与 Agent 合并：

```text
规则和 Agent 一致：提高 confidence
Agent 给出新风险：加入 predictions，并标记 source=agent
两者冲突：保留更保守结果，要求人审
```

---

## 13. Plan 中的承载位置

预测结果应进入：

```text
PlanStep.affectedAreas
PlanStep.verificationStrategy
PlanStep.humanGateRequired
TaskSpec.requiredCapabilities
TaskSpec.resourceLockHints
TaskSpec.isolationHints
Plan.risks
Plan.humanGates
```

不要直接写入执行系统状态。

---

## 14. 与代码任务隔离的关系

本阶段为代码任务隔离提供前置 hints：

```text
is_code_task: true / false
affected_paths: []
required_capabilities: []
worktree_required: true / false
human_gate_required: true / false
```

后续执行链路仍应重新校验：

```text
classify_code_task
predict_affected_resources
acquire_resource_locks
create_worktree_and_branch
run_agent_implementation
```

规划阶段预测不能替代执行前锁申请。

---

## 15. 测试策略

单元测试：

- 关键词到 affected areas。
- affected areas 到 path hints。
- risk signals 到 human gate。
- affected areas 到 verification strategy。
- size 到 split recommendation。
- rule / agent 冲突时取保守结果。

集成测试：

- 需求涉及 workflow，预测 workflow / temporal。
- 需求涉及 resource lock，预测 lock capability 和 concurrency tests。
- 需求涉及 UI，预测 frontend / api 和 UI tests。
- XL 需求建议 multi_task 且要求 human gate。

---

## 16. 阶段交付物

本阶段交付物：

- ProjectContextProvider；
- module / risk / verification / capability catalogs；
- AffectedAreaPredictor；
- AffectedPathPredictor；
- CapabilityLockPredictor；
- HumanGatePredictor；
- VerificationStrategyRecommender；
- TaskSplitRecommender；
- Agent assisted prediction schema；
- Plan / TaskSpec hint 写入；
- 测试。

验收标准：

- 计划生成时能输出 affected areas、path hints、capability hints 和验证建议。
- 预测结果不会直接申请锁或执行任务。
- Agent 预测结果必须经过规则合并和 policy 校验。
- 多 Task 建议必须可解释并可被人审。

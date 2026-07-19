# Phase 01：核心规则模型与 Plan 契约技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 1 阶段技术实现文档，聚焦独立核心模块的类型、规则、复杂度评分、拆分策略、Plan schema、Plan 校验与 RuleOnly 降级能力。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-00-architecture-boundary.md`
- `DOCS/tasks/requirement-analysis-agent-isolation-design.md`
- `DOCS/tasks/task-decomposition-model.md`

---

## 1. 阶段目标

本阶段目标是实现一个不依赖 Claude CLI、不依赖本项目数据库、不依赖执行系统的核心规划模块。

输入：

```text
RequirementInput
PlanningPolicy
PlanningContext? 可选
```

输出：

```text
RequirementAnalysis
ComplexityAssessment
PlanDraft / FinalPlan
ValidationResult
```

本阶段完成后，即使没有 Agent，也可以通过规则系统完成：

- 需求标准化；
- 复杂度初评；
- 拆分策略选择；
- RuleOnly Plan 生成；
- Plan schema 校验；
- Plan policy 校验；
- Plan normalization。

---

## 2. 非目标

本阶段不做：

- Claude CLI 调用；
- prompt 设计；
- Agent 审计；
- WorkItem / Plan 数据库存储；
- human gate 实现；
- materialize 到本项目 Task；
- resource lock 申请；
- 前端展示。

---

## 3. 核心类型

### 3.1 RequirementInput

```ts
interface RequirementInput {
  id?: string;
  title: string;
  description?: string;
  requester?: string;
  source?: "manual" | "scheduler" | "api" | "agent";
  metadata?: Record<string, unknown>;
}
```

说明：

- `title` 必填。
- `description` 可选，但复杂需求建议提供。
- `metadata` 只作为外部透传信息，核心规则不依赖特定字段。

### 3.2 RequirementAnalysis

```ts
interface RequirementAnalysis {
  normalizedGoal: string;
  inScope: string[];
  outOfScope: string[];
  assumptions: string[];
  unclearPoints: string[];
  acceptanceCriteria: string[];
  riskSignals: string[];
  suggestedContextNeeds: string[];
}
```

### 3.3 ComplexityAssessment

```ts
type RequirementSize = "XS" | "S" | "M" | "L" | "XL";

type ComplexityDimension =
  | "clarity"
  | "moduleImpact"
  | "scopeSize"
  | "stateRisk"
  | "dependency"
  | "verification"
  | "deliverySpan";

interface ComplexityAssessment {
  size: RequirementSize;
  score: number;
  dimensionScores: Record<ComplexityDimension, number>;
  reasons: string[];
  requiresAgent: boolean;
  requiresHumanReview: boolean;
  confidence: number;
}
```

### 3.4 PlanDraft

```ts
interface PlanDraft {
  requirementSummary: string;
  complexity: ComplexityAssessment;
  decomposition: PlanDecomposition;
  openQuestions: string[];
  risks: string[];
  humanGates: HumanGateDraft[];
  agent?: AgentPlanMetadata;
}
```

### 3.5 PlanDecomposition

```ts
type DecompositionStrategy =
  | "direct_task"
  | "steps_only"
  | "process_phase"
  | "delivery_then_process_phase"
  | "multi_delivery_phase"
  | "clarification_first";

interface PlanDecomposition {
  strategy: DecompositionStrategy;
  deliveryPhases: DeliveryPhaseDraft[];
  processPhases: ProcessPhaseDraft[];
  steps: PlanStepDraft[];
}
```

### 3.6 Phase 与 Step

```ts
interface DeliveryPhaseDraft {
  id: string;
  name: string;
  order: number;
  goal: string;
  acceptanceCriteria: string[];
}

interface ProcessPhaseDraft {
  id: string;
  deliveryPhaseId?: string;
  name: "Analysis" | "Design" | "Implementation" | "Verification" | "Delivery" | string;
  order: number;
  goal: string;
}

interface PlanStepDraft {
  id: string;
  deliveryPhaseId?: string;
  processPhaseId?: string;
  title: string;
  description: string;
  order: number;
  expectedOutput: string;
  acceptanceCriteria: string[];
  dependencies: string[];
  suggestedTaskType?: string;
  affectedAreas?: string[];
  verificationStrategy: string[];
  riskLevel: "low" | "medium" | "high";
  humanGateRequired: boolean;
}
```

### 3.7 HumanGateDraft

```ts
interface HumanGateDraft {
  required: boolean;
  reason: string;
  stage:
    | "before_plan_acceptance"
    | "before_materialization"
    | "before_execution"
    | "before_external_side_effect";
  relatedStepIds?: string[];
}
```

---

## 4. 复杂度评分模型

复杂度总分由 7 个维度组成，每个维度 0～3 分：

```text
complexity_score =
  clarity_score
+ module_score
+ code_scope_score
+ risk_score
+ dependency_score
+ verification_score
+ delivery_score
```

### 4.1 评分维度

| 维度 | 字段 | 0 分 | 1 分 | 2 分 | 3 分 |
|---|---|---|---|---|---|
| 需求明确度 | `clarity` | 完全明确 | 有少量假设 | 多个不确定点 | 目标不清，需要澄清 |
| 影响模块数量 | `moduleImpact` | 单点 | 1～2 个模块 | 3～5 个模块 | 跨核心链路 |
| 修改范围 | `scopeSize` | 文案 / 配置 | 少量文件 | 多文件 / 接口 | 结构性改造 |
| 数据 / 状态风险 | `stateRisk` | 无状态 | 局部状态 | 生命周期 / 并发 | 迁移 / 恢复 / 锁 |
| 依赖复杂度 | `dependency` | 无外部依赖 | 少量确认 | 多系统 / 多角色 | 多轮审批或外部阻塞 |
| 验证复杂度 | `verification` | 简单检查 | 单元 / API | UI / e2e | 并发 / 恢复 / 回归 |
| 交付跨度 | `deliverySpan` | 一次完成 | 小增强 | MVP + 后续 | 长期演进 |

### 4.2 分数到大小映射

| 分数 | Size | 默认策略 |
|---:|---|---|
| 0～2 | XS | `direct_task` |
| 3～5 | S | `steps_only` |
| 6～9 | M | `process_phase` |
| 10～14 | L | `delivery_then_process_phase` |
| 15+ | XL | `multi_delivery_phase` |

---

## 5. 规则预分析

`RuleAnalyzer` 根据输入文本和上下文生成初步分析。

建议接口：

```ts
interface RuleAnalyzer {
  analyze(input: RequirementInput, context?: PlanningContext): RequirementAnalysis;
}
```

规则信号示例：

| 信号 | 影响 |
|---|---|
| 包含“修复 typo / 修改文案 / 默认值” | 降低范围分 |
| 包含“数据库 / 迁移 / 状态机 / 并发 / 锁” | 提高状态风险分 |
| 包含“workflow / Temporal / scheduler / human gate” | 提高模块影响和验证分 |
| 包含“自动化 / 长期 / 演进 / 多阶段” | 提高交付跨度分 |
| 包含“需要确认 / 不确定 / 待定” | 提高清晰度风险和人审需求 |

---

## 6. 拆分策略选择

建议接口：

```ts
interface StrategySelector {
  select(assessment: ComplexityAssessment, policy: PlanningPolicy): DecompositionStrategy;
}
```

默认规则：

```text
XS -> direct_task
S  -> steps_only
M  -> process_phase
L  -> delivery_then_process_phase
XL -> multi_delivery_phase
```

特殊规则：

```text
如果 unclearPoints 不为空且阻塞验收：
  strategy = clarification_first

如果 size = XS：
  不允许出现 DeliveryPhase 或 ProcessPhase

如果 size = L：
  必须包含 DeliveryPhase + ProcessPhase

如果 size = XL：
  必须包含多个 DeliveryPhase 和 human gate
```

---

## 7. RuleOnly Plan 生成

RuleOnly 计划生成用于：

- XS / S 小任务；
- Agent 不可用；
- Agent 输出不可解析；
- schema 校验失败后的降级；
- 测试环境。

建议接口：

```ts
interface RulePlanGenerator {
  generate(input: RequirementInput, analysis: RequirementAnalysis, complexity: ComplexityAssessment): PlanDraft;
}
```

### 7.1 XS 模板

```text
PlanDraft
  strategy: direct_task
  steps:
    - 完成该需求
```

### 7.2 S 模板

```text
PlanDraft
  strategy: steps_only
  steps:
    - 定位 / 确认问题
    - 修改实现
    - 验证结果
```

### 7.3 M 模板

```text
PlanDraft
  strategy: process_phase
  processPhases:
    - Analysis
    - Design
    - Implementation
    - Verification
```

### 7.4 L 模板

```text
PlanDraft
  strategy: delivery_then_process_phase
  deliveryPhases:
    - MVP
    - Enhancement
  each delivery phase:
    - Analysis
    - Design
    - Implementation
    - Verification
```

### 7.5 XL 模板

```text
PlanDraft
  strategy: multi_delivery_phase
  deliveryPhases:
    - Discovery
    - MVP
    - Multi-task Materialization
    - Automation
    - Observability
    - Optimization
  humanGates:
    - before_plan_acceptance
    - before_materialization
```

---

## 8. Plan 校验

### 8.1 Schema Validation

校验结构字段是否完整：

- `requirementSummary` 必填；
- `complexity.size` 必须是合法枚举；
- `decomposition.strategy` 必须是合法枚举；
- `steps[].title` 必填；
- `steps[].expectedOutput` 必填；
- `steps[].acceptanceCriteria` 至少 1 条；
- `dependencies` 必须引用存在的 step id。

### 8.2 Policy Validation

策略校验规则：

```text
XS 不允许出现 DeliveryPhase
XS 不允许出现 ProcessPhase
S 不允许出现 DeliveryPhase
S 不允许出现 ProcessPhase
M 可以有 ProcessPhase，但不应默认有 DeliveryPhase
L 必须有 DeliveryPhase + ProcessPhase
XL 必须有多个 DeliveryPhase
XL 必须有人审点
每个 Step 必须有验收标准
每个 Step 必须有 expectedOutput
依赖不能成环
阶段 order 不能重复
human_gate_required 必须符合策略
```

### 8.3 Normalization

标准化处理：

- 补齐缺失 id；
- 统一 order；
- 去重 acceptance criteria；
- 将空数组规范化为空数组而不是 `null`；
- 压缩过度拆分的小任务；
- 对缺失验证策略的 Step 补默认验证项；
- 将 policy violation 标记为错误或自动修正。

---

## 9. 复杂度合并接口预留

虽然本阶段不实现 Agent，但应预留规则评分与 Agent 评分合并接口：

```ts
interface ComplexityReconciler {
  reconcile(
    ruleResult: ComplexityAssessment,
    agentResult: ComplexityAssessment | undefined,
    policy: ComplexityPolicy
  ): ComplexityAssessment;
}
```

默认策略：

```text
无 Agent 结果：使用 ruleResult
Agent 与规则差异小：加权合并
Agent 与规则差异大：取更高复杂度，并标记 requiresHumanReview
配置 preferConservativeSizing：永远取更高复杂度
```

---

## 10. 建议文件结构

```text
requirement-planning/
  src/
    core/
      types.ts
      planning-policy.ts
      requirement-normalizer.ts
      rule-analyzer.ts
      complexity-scorer.ts
      strategy-selector.ts
      rule-plan-generator.ts
      plan-validator.ts
      plan-normalizer.ts
      complexity-reconciler.ts
      plan-requirement.ts
```

---

## 11. 主流程伪代码

```ts
async function planRequirementRuleOnly(input: RequirementInput): Promise<FinalPlan> {
  const normalized = requirementNormalizer.normalize(input);
  const analysis = ruleAnalyzer.analyze(normalized);
  const complexity = complexityScorer.score(analysis);
  const strategy = strategySelector.select(complexity, planningPolicy);

  const draft = rulePlanGenerator.generate({
    input: normalized,
    analysis,
    complexity,
    strategy,
  });

  const validation = planValidator.validate(draft, planningPolicy);

  if (!validation.ok) {
    throw new PlanValidationError(validation.errors);
  }

  return planNormalizer.normalize(draft, planningPolicy);
}
```

---

## 12. 测试策略

单元测试覆盖：

1. 复杂度评分边界：0～2、3～5、6～9、10～14、15+。
2. XS / S 禁止 phase。
3. L 必须包含 DeliveryPhase + ProcessPhase。
4. XL 必须包含多个 DeliveryPhase 和 human gate。
5. Step 缺少验收标准时校验失败或被标准化补齐。
6. step dependencies 成环时校验失败。
7. RuleOnly 在 Agent 不可用时可以生成合法 Plan。
8. 过度拆分的小任务会被压缩。

---

## 13. 阶段交付物

本阶段交付物：

- 核心类型定义；
- 复杂度评分器；
- 策略选择器；
- RuleOnly Plan 生成器；
- Plan validator；
- Plan normalizer；
- RuleOnly 主流程；
- 单元测试。

验收标准：

- 不依赖 Claude CLI 也能生成合法 `FinalPlan`。
- 核心模块不依赖本项目数据库和执行系统。
- 所有复杂度尺寸都有稳定映射策略。
- Plan 校验能拦截违反策略的结构。
- RuleOnly 输出可作为 Agent 失败后的降级结果。

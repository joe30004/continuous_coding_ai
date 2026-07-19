# 需求分析、复杂度判断与任务拆分模块设计

本文基于 `DOCS/tasks/task-decomposition-model.md` 中的任务分层、复杂度评分和阶段拆分模型，进一步设计一个**尽量独立于本项目**的“需求分析及任务拆分模块”。

模块目标是：

1. 接收用户提出的原始需求。
2. 先判断需求难易度 / 复杂度。
3. 再决定是否需要拆分。
4. 如果需要拆分，判断应按交付维度拆分，还是按研发流程 Phase 拆分，或两者组合。
5. 支持把用于分析和拆分的 Agent 配置为本系统可用的 Claude CLI。
6. 除 Claude CLI Adapter 外，其余部分尽量保持独立、可替换、可测试、可降级。

---

## 1. 总体原则

用户输入的原始需求不应直接等同于系统可执行任务。

推荐抽象：

```text
Requirement / WorkItem
  用户提出的原始需求或顶层工作项

RequirementAnalysis
  对需求目标、范围、风险、约束和缺失信息的结构化理解

ComplexityAssessment
  对需求难易度、复杂度和拆分深度的判断

Plan
  一版可审查、可批准、可 materialize 的执行计划

DeliveryPhase
  按交付价值、版本范围或 MVP / Enhancement 划分的阶段

ProcessPhase
  按研发流程划分的阶段，例如分析、设计、实现、验证、交付

Step
  阶段中的具体子任务或计划步骤

ExecutableTask
  外部系统最终可执行的任务单元
```

完整关系：

```text
Requirement
  -> RequirementAnalysis
  -> ComplexityAssessment
  -> Plan
      -> DeliveryPhase?
          -> ProcessPhase?
              -> Step
                  -> ExecutableTask?
```

其中：

- `DeliveryPhase` 回答：**先交付什么，后交付什么？**
- `ProcessPhase` 回答：**一个交付内容内部如何从想法变成结果？**
- `Step` 回答：**具体要做什么？**
- `ExecutableTask` 是对外部任务系统的适配结果，不属于模块核心。

---

## 2. 模块边界

该模块应尽量独立于本项目，不直接依赖：

- 本项目数据库表；
- 本项目 `Task` 实体；
- 本项目 workflow / pipeline；
- Temporal；
- resource locks；
- code task isolation；
- human gate 实现；
- 前端页面；
- 具体执行器。

模块只负责输出：

```text
PlanDraft / FinalPlan / ApprovedPlan
```

不直接负责：

```text
创建 Task
启动 workflow
写数据库
提交代码
调用外部系统产生副作用
```

外部系统如果需要接入，应通过 Adapter 完成。

---

## 3. 推荐架构

整体可以分为四层：

```text
requirement-planning-core
  独立规则、类型、复杂度评分、拆分策略、Plan 校验

agent-runtime-port
  抽象 Agent 调用接口

agent-runtime-claude-cli
  Claude CLI 适配器

integration-layer
  本项目或其他系统的上下文、审批、任务落地适配
```

调用关系：

```text
Requirement Input
  ↓
Core Rule Analyzer
  ↓
AgentRuntimePort
  ├─ RuleOnlyAgentRuntime
  ├─ ClaudeCliAgentRuntime
  ├─ ClaudeApiAgentRuntime
  └─ MockAgentRuntime
  ↓
PlanDraft
  ↓
Core Plan Validator
  ↓
Approved Plan
  ↓
External Adapter
```

核心原则：

> 核心模块不依赖 Claude CLI；Claude CLI 只是 Agent Runtime 的一种可配置实现。

---

## 4. 核心处理流程

推荐主流程：

```text
用户输入需求
  ↓
需求标准化
  ↓
规则预分析
  ↓
规则复杂度评分
  ↓
判断是否需要 Agent
  ↓
可选调用 Agent 做语义分析和计划生成
  ↓
复杂度合并与策略选择
  ↓
生成 PlanDraft
  ↓
Schema 校验
  ↓
策略校验
  ↓
Plan Normalization
  ↓
必要时进入 Human Approval
  ↓
输出 FinalPlan / ApprovedPlan
```

伪代码：

```ts
async function planRequirement(input: RequirementInput): Promise<PlanResult> {
  const preAnalysis = ruleAnalyzer.analyze(input);
  const ruleComplexity = complexityScorer.score(preAnalysis);

  if (!agentRouting.shouldUseAgent(ruleComplexity.size)) {
    return rulePlanGenerator.generate(input, preAnalysis, ruleComplexity);
  }

  const agentAnalysis = await agent.analyzeRequirement({
    input,
    preAnalysis,
    policy: planningPolicy
  });

  const agentComplexity = await agent.assessComplexity({
    input,
    ruleComplexity,
    agentAnalysis,
    policy: planningPolicy
  });

  const finalComplexity = reconcileComplexity(
    ruleComplexity,
    agentComplexity,
    planningPolicy
  );

  const planDraft = await agent.proposePlan({
    input,
    analysis: agentAnalysis,
    complexity: finalComplexity,
    policy: planningPolicy
  });

  const validatedPlan = planValidator.validateAndNormalize(planDraft);

  if (shouldReview(finalComplexity)) {
    const review = await agent.reviewPlan?.({
      plan: validatedPlan,
      policy: planningPolicy
    });

    return applyReview(validatedPlan, review);
  }

  return validatedPlan;
}
```

---

## 5. 复杂度判断模型

沿用任务拆分文档中的 7 个评分维度，每个维度 0～3 分。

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

### 5.1 评分维度

| 维度 | 含义 |
|---|---|
| 需求明确度 | 目标、范围、完成标准是否清晰 |
| 影响模块数量 | 是否跨 API、DB、前端、workflow、scheduler、lock 等模块 |
| 修改范围 | 预计修改文件、接口、数据结构或配置的范围 |
| 数据 / 状态风险 | 是否涉及状态机、生命周期、迁移、锁、并发、恢复 |
| 依赖复杂度 | 是否依赖用户确认、外部系统、多轮审批 |
| 验证复杂度 | 是否需要 unit / API / UI / e2e / 并发 / 恢复测试 |
| 交付跨度 | 是否一次性交付，还是需要 MVP / 增强 / 长期演进 |

### 5.2 复杂度映射

| 分数 | 任务大小 | 拆分策略 |
|---:|---|---|
| 0～2 | XS | 直接 Task |
| 3～5 | S | Step -> Task |
| 6～9 | M | ProcessPhase -> Step -> Task |
| 10～14 | L | DeliveryPhase -> ProcessPhase -> Step -> Task |
| 15+ | XL | 多 DeliveryPhase + 多 Task + 人工确认 |

---

## 6. 拆分策略

### 6.1 XS：不拆分

适合：

- 修改文案；
- 修复 typo；
- 改一个配置默认值；
- 单文件、低风险、完成标准明确。

形态：

```text
Task
```

---

### 6.2 S：只拆 Step

适合：

- 明确 bug；
- 影响 1～3 个文件；
- 需要少量定位和验证；
- 不需要阶段级管理。

形态：

```text
Step 1: 定位问题
Step 2: 修改代码
Step 3: 验证结果
  -> Task
```

---

### 6.3 M：按 ProcessPhase 拆分

适合：

- 一次性交付；
- 涉及多个研发环节；
- 需要分析、设计、实现、验证；
- 但没有明显 MVP / 后续版本。

形态：

```text
ProcessPhase: Analysis
  -> Step
ProcessPhase: Design
  -> Step
ProcessPhase: Implementation
  -> Step
ProcessPhase: Verification
  -> Step
```

---

### 6.4 L：先按 DeliveryPhase，再按 ProcessPhase

适合：

- 需求较大；
- 功能边界不完全明确；
- 可以先交付 MVP；
- 后续有增强版本；
- 涉及多个模块；
- 涉及 workflow、锁、调度、人审等复杂机制。

形态：

```text
DeliveryPhase: MVP
  ProcessPhase: Analysis
  ProcessPhase: Design
  ProcessPhase: Implementation
  ProcessPhase: Verification

DeliveryPhase: Enhancement
  ProcessPhase: Design
  ProcessPhase: Implementation
  ProcessPhase: Verification
```

---

### 6.5 XL：多 DeliveryPhase + 多轮确认

适合：

- 长期能力建设；
- 多系统；
- 多轮规划；
- 自动化调度；
- 并发、恢复、审批、可观测性都涉及；
- 一次性规划容易失真。

形态：

```text
DeliveryPhase 1: Research / Discovery
DeliveryPhase 2: MVP
DeliveryPhase 3: Multi-task Materialization
DeliveryPhase 4: Automation & Prediction
DeliveryPhase 5: Observability & Recovery
DeliveryPhase 6: Optimization & Governance
```

每个 DeliveryPhase 内部再按：

```text
Analysis
Design
Implementation
Verification
Delivery
```

拆分。

---

## 7. DeliveryPhase 与 ProcessPhase 的选择规则

二者不是互斥关系。

```text
如果问题是“先交付哪个范围，后交付哪个范围”：
  使用 DeliveryPhase

如果问题是“这个交付内容如何从想法变成结果”：
  使用 ProcessPhase

如果两个问题都存在：
  先 DeliveryPhase，再在每个 DeliveryPhase 内部使用 ProcessPhase
```

总结：

| 情况 | 推荐拆法 |
|---|---|
| 需求很小，完成标准明确 | 不拆，直接 Task |
| 小 bug / 小改动 | Step -> Task |
| 一次性交付，但需要研发流程 | ProcessPhase -> Step |
| 可以先做 MVP，后做增强 | DeliveryPhase -> ProcessPhase -> Step |
| 长期演进能力，多轮审批和调度 | 多 DeliveryPhase + ProcessPhase + Human Gate |
| 需求不清楚 | 先 Clarification / Research，不直接拆开发任务 |

---

## 8. Agent 的定位

如果模块和本项目完全隔离，Agent 不应作为核心依赖，而应作为可插拔规划推理器。

Agent 不应该：

- 直接读取本项目数据库；
- 直接访问本项目代码仓库；
- 直接创建本项目 Task；
- 直接调用 Temporal / workflow / resource lock；
- 直接决定最终执行；
- 直接拥有不可控工具权限。

Agent 应该只做：

```text
Requirement
  -> 语义理解
  -> 复杂度辅助判断
  -> 拆分方案生成
  -> 风险和不确定性提示
  -> 输出结构化 PlanDraft
```

最终结果仍要经过：

```text
规则校验
结构校验
策略校验
人工确认
外部系统适配
```

---

## 9. Agent 抽象接口

核心模块只依赖接口：

```ts
interface PlanningAgentRuntime {
  analyzeRequirement(
    input: AnalyzeRequirementInput
  ): Promise<AnalyzeRequirementOutput>;

  assessComplexity(
    input: AssessComplexityInput
  ): Promise<AssessComplexityOutput>;

  proposePlan(
    input: ProposePlanInput
  ): Promise<ProposePlanOutput>;

  reviewPlan?(
    input: ReviewPlanInput
  ): Promise<ReviewPlanOutput>;
}
```

实现可以包括：

```text
RuleOnlyAgentRuntime
ClaudeCliAgentRuntime
ClaudeApiAgentRuntime
LocalModelAgentRuntime
MockAgentRuntime
```

模块核心不关心底层实现。

---

## 10. Agent 角色设计

不要一开始做成一个万能 Agent。可以逻辑上拆成多个角色，但第一版可由同一个 Claude CLI 后端承担。

### 10.1 Requirement Analyzer Agent

职责：

```text
理解用户需求
抽取目标、范围、约束、验收标准、风险、缺失信息
```

输出示例：

```json
{
  "normalized_goal": "...",
  "in_scope": [],
  "out_of_scope": [],
  "unclear_points": [],
  "assumptions": [],
  "acceptance_criteria": [],
  "risk_signals": []
}
```

---

### 10.2 Complexity Judge Agent

职责：

```text
辅助判断 XS/S/M/L/XL
解释每个评分维度
发现规则评分没有覆盖的隐含复杂度
```

输出示例：

```json
{
  "suggested_size": "L",
  "suggested_score": 12,
  "dimension_scores": {
    "clarity": 1,
    "module_impact": 2,
    "scope_size": 2,
    "state_risk": 2,
    "dependency": 2,
    "verification": 2,
    "delivery_span": 1
  },
  "reasons": [],
  "confidence": 0.78
}
```

---

### 10.3 Decomposition Agent

职责：

```text
根据复杂度和策略生成拆分方案
```

输入中必须明确：

```json
{
  "requirement_analysis": {},
  "complexity": {},
  "allowed_strategies": [
    "direct_task",
    "steps_only",
    "process_phase",
    "delivery_then_process_phase",
    "multi_delivery_phase"
  ],
  "policy": {
    "xs_must_not_have_phase": true,
    "l_must_have_delivery_phase": true,
    "xl_requires_human_gate": true
  }
}
```

输出：

```json
{
  "strategy": "delivery_then_process_phase",
  "delivery_phases": [],
  "process_phases": [],
  "steps": [],
  "human_gates": [],
  "risks": [],
  "verification_strategy": []
}
```

---

### 10.4 Plan Critic / Verifier Agent

可选，建议对 L / XL 任务启用。

职责：

```text
检查拆分是否过度、是否漏掉验证、是否阶段顺序不合理、是否缺少人工确认点
```

输出：

```json
{
  "is_valid": true,
  "issues": [],
  "missing_items": [],
  "over_decomposition": false,
  "recommendations": []
}
```

---

## 11. Claude CLI 作为可配置 Agent 后端

根据要求，Agent 要可配置为本系统的 Claude CLI。

设计原则：

```text
独立模块不直接绑定 Claude CLI
Claude CLI 只作为 PlanningAgentRuntime 的一个 Adapter
```

示例配置：

```yaml
agent:
  provider: claude_cli

  claudeCli:
    command: "claude"
    workingDirectoryMode: "temporary"
    permissionMode: "read_context_only"
    timeoutSeconds: 300
    maxRetries: 1

    agents:
      requirementAnalyzer:
        enabled: true
        promptTemplate: "prompts/requirement-analyzer.md"
        outputSchema: "schemas/requirement-analysis.schema.json"

      complexityJudge:
        enabled: true
        promptTemplate: "prompts/complexity-judge.md"
        outputSchema: "schemas/complexity-assessment.schema.json"

      planGenerator:
        enabled: true
        promptTemplate: "prompts/plan-generator.md"
        outputSchema: "schemas/plan-draft.schema.json"

      planReviewer:
        enabledForSizes: ["L", "XL"]
        promptTemplate: "prompts/plan-reviewer.md"
        outputSchema: "schemas/plan-review.schema.json"
```

通过工厂创建运行时：

```ts
function createPlanningAgentRuntime(config: AgentConfig): PlanningAgentRuntime {
  switch (config.provider) {
    case "claude_cli":
      return new ClaudeCliAgentRuntime(config.claudeCli);

    case "rule_only":
      return new RuleOnlyAgentRuntime();

    case "mock":
      return new MockAgentRuntime();

    default:
      throw new Error(`Unsupported agent provider: ${config.provider}`);
  }
}
```

---

## 12. ClaudeCliAgentRuntime 职责

`ClaudeCliAgentRuntime` 是唯一和 Claude CLI 耦合的地方。

它负责：

1. 渲染 prompt。
2. 准备临时工作目录。
3. 注入上下文文件。
4. 调用 Claude CLI。
5. 捕获 stdout / stderr。
6. 解析结构化 JSON。
7. 校验 schema。
8. 失败重试。
9. 生成审计记录。
10. 把结果返回给核心模块。

伪代码：

```ts
class ClaudeCliAgentRuntime implements PlanningAgentRuntime {
  constructor(private config: ClaudeCliAgentConfig) {}

  async proposePlan(input: ProposePlanInput): Promise<ProposePlanOutput> {
    const run = await this.prepareRunDirectory("plan-generator", input);

    const prompt = await this.renderPrompt(
      this.config.agents.planGenerator.promptTemplate,
      input
    );

    const result = await this.invokeClaudeCli({
      cwd: run.directory,
      prompt,
      expectedSchema: this.config.agents.planGenerator.outputSchema,
      timeoutSeconds: this.config.timeoutSeconds
    });

    return this.parseAndValidate<ProposePlanOutput>(result);
  }
}
```

---

## 13. Claude CLI 的工作目录隔离

为了保持模块独立，Claude CLI 不应该默认运行在项目根目录。

推荐默认运行在临时隔离目录：

```text
/tmp/requirement-planning-runs/{run_id}/
  input.json
  context.json
  policy.md
  output.schema.json
  prompt.md
  result.json
  trace.log
```

默认配置：

```yaml
workingDirectoryMode: temporary
```

只有外部系统明确允许时，才允许：

```yaml
workingDirectoryMode: project_context
projectRoot: "/path/to/project"
```

第一版建议不要让规划 Agent 直接读项目根目录。

---

## 14. 上下文注入

Agent 能否准确判断影响面、风险、验证成本，取决于给它什么上下文。

上下文应该由外部系统通过 `ContextProvider` 显式注入，而不是让 Agent 自己到处查。

```ts
interface PlanningContextProvider {
  buildContext(input: RequirementInput): Promise<PlanningContext>;
}
```

上下文结构：

```ts
interface PlanningContext {
  domain?: {
    glossary: string[];
    businessRules: string[];
  };

  project?: {
    moduleCatalog: ModuleDescriptor[];
    taskTypeCatalog: TaskTypeDescriptor[];
    riskCatalog: RiskDescriptor[];
    verificationCatalog: VerificationDescriptor[];
  };

  policy?: {
    complexityScoringRules: string;
    decompositionRules: string;
    humanGateRules: string;
  };

  examples?: PlanningExample[];
}
```

Claude CLI Adapter 可以把上下文写成文件：

```text
input.json
planning-policy.md
complexity-model.md
project-context.json
examples.json
output-schema.json
```

Prompt 要求：

```text
你是需求分析与任务拆分 Agent。

请读取以下输入：

- input.json：用户需求
- planning-policy.md：复杂度和拆分规则
- project-context.json：外部系统提供的项目上下文
- output-schema.json：你必须输出的 JSON Schema

要求：
1. 不要创建任务。
2. 不要修改文件。
3. 只输出符合 schema 的 JSON。
4. 如果需求不清楚，输出 clarification_first。
```

---

## 15. Claude CLI 权限模式

该 Agent 做的是分析和规划，不应该默认有写权限。

### 15.1 `none`

不用 Agent。

```yaml
agent:
  provider: rule_only
```

---

### 15.2 `read_context_only`

默认推荐。

Agent 只能读取临时目录中的输入文件。

```yaml
claudeCli:
  permissionMode: read_context_only
  workingDirectoryMode: temporary
```

用途：

```text
需求分析
复杂度判断
任务拆分
计划审查
```

---

### 15.3 `read_project_context`

允许读外部项目上下文，但仍不允许写。

```yaml
claudeCli:
  permissionMode: read_project_context
  workingDirectoryMode: project_context
  allowedPaths:
    - "DOCS/"
    - "README.md"
    - "package.json"
```

用途：

```text
需要根据项目结构判断影响模块
需要参考已有文档或模块目录
```

---

### 15.4 `planning_with_tools`

允许搜索、读取、有限命令，但禁止修改。

```yaml
claudeCli:
  permissionMode: planning_with_tools
  allowedTools:
    - read
    - grep
    - glob
  deniedTools:
    - write
    - edit
    - bash_mutation
```

用途：

```text
复杂项目中的需求影响面评估
```

---

### 15.5 不建议：`execution`

需求拆分模块不应该使用执行级权限。

不建议给它：

```text
write
edit
delete
git commit
start workflow
create task
database mutation
external API mutation
```

这些应该交给后续执行系统。

---

## 16. Agent 输出契约

Claude CLI 输出不能直接当最终结果使用。

必须输出结构化 JSON，并经过 schema 校验。

```ts
interface AgentCliResult<T> {
  ok: boolean;
  data?: T;
  rawOutput: string;
  errors?: string[];
  usage?: {
    durationMs: number;
  };
}
```

主输出结构：

```ts
interface PlanDraft {
  requirementSummary: string;

  complexity: {
    size: "XS" | "S" | "M" | "L" | "XL";
    score: number;
    reasons: string[];
  };

  decomposition: {
    strategy:
      | "direct_task"
      | "steps_only"
      | "process_phase"
      | "delivery_then_process_phase"
      | "multi_delivery_phase"
      | "clarification_first";

    deliveryPhases: DeliveryPhaseDraft[];
    processPhases: ProcessPhaseDraft[];
    steps: PlanStepDraft[];
  };

  openQuestions: string[];
  risks: string[];
  humanGates: HumanGateDraft[];
}
```

处理规则：

```text
第一次解析失败：让 Claude CLI 修复 JSON
第二次仍失败：降级到规则模板
```

---

## 17. Plan 校验规则

即使 Agent 输出了计划，也不能直接接受。

核心模块必须校验：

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
每个 Step 必须有明确 expectedOutput
依赖不能成环
阶段 order 不能重复
human_gate_required 必须符合策略
```

处理方式：

```text
Agent PlanDraft
  ↓
Schema Validation
  ↓
Policy Validation
  ↓
Normalization
  ↓
Final Plan
```

---

## 18. Agent 与规则的结果合并

Agent 决策不能直接作为最终决策。

推荐三段式：

```text
Rule Assessment
  +
Agent Assessment
  +
Policy Reconciliation
  =
Final Assessment
```

保守策略：

```text
如果 Agent 评分和规则评分差异较大：
  取更高复杂度
  标记需要人工确认
```

伪代码：

```ts
function reconcileComplexity(
  ruleResult: ComplexityAssessment,
  agentResult: ComplexityAssessment,
  policy: ComplexityPolicy
): ComplexityAssessment {
  if (policy.preferConservativeSizing) {
    return maxBySize(ruleResult, agentResult);
  }

  if (Math.abs(ruleResult.score - agentResult.score) >= policy.disagreementThreshold) {
    return {
      ...maxBySize(ruleResult, agentResult),
      requiresHumanReview: true,
      disagreement: {
        rule: ruleResult,
        agent: agentResult
      }
    };
  }

  return weightedMerge(ruleResult, agentResult);
}
```

---

## 19. 按复杂度启用 Agent

不是所有任务都需要 Claude CLI。

推荐配置：

```yaml
agentRouting:
  XS:
    useAgent: false

  S:
    useAgent: false

  M:
    useAgent: true
    agents:
      - requirementAnalyzer
      - planGenerator

  L:
    useAgent: true
    agents:
      - requirementAnalyzer
      - complexityJudge
      - planGenerator
      - planReviewer

  XL:
    useAgent: true
    agents:
      - requirementAnalyzer
      - complexityJudge
      - planGenerator
      - planReviewer
    requireHumanApproval: true
```

这样可以避免小任务被过度 Agent 化。

---

## 20. Human Gate 设计

独立模块只输出人审标记，不直接实现审批系统。

```ts
interface HumanGate {
  required: boolean;
  reason: string;
  stage:
    | "before_plan_acceptance"
    | "before_materialization"
    | "before_execution"
    | "before_external_side_effect";
}
```

触发规则：

| 条件 | 是否人审 |
|---|---|
| XS/S | 通常不需要 |
| M 且方案明确 | 可选 |
| M 且需求有不确定项 | 需要 |
| L | 需要 |
| XL | 必须 |
| Agent 与规则评分差异大 | 需要 |
| 涉及数据、权限、迁移、并发、发布 | 需要 |
| 需要 materialize 到外部任务系统 | 建议需要 |

---

## 21. 降级策略

Claude CLI 是外部运行时，不能成为单点故障。

| 场景 | 处理 |
|---|---|
| Claude CLI 不存在 | 使用 RuleOnly |
| Claude CLI 超时 | 使用 RuleOnly，标记 `agent_unavailable` |
| CLI 输出不是 JSON | 重试一次 |
| 重试仍失败 | 使用模板计划 |
| Agent 判断与规则差异过大 | 取更高复杂度，要求人审 |
| Agent 生成过度拆分 | PlanValidator 压缩计划 |
| Agent 漏掉验收标准 | PlanValidator 补齐或要求重生成 |

输出中应带：

```json
{
  "agent": {
    "provider": "claude_cli",
    "status": "failed",
    "fallback_used": "rule_only"
  }
}
```

---

## 22. 审计记录

每次 Agent 判断都要留下审计记录。

```ts
interface AgentRunTrace {
  runId: string;
  agentProvider: "claude_cli" | "rule_only" | "claude_api" | "mock";
  agentRole:
    | "requirement_analyzer"
    | "complexity_judge"
    | "plan_generator"
    | "plan_reviewer";

  promptTemplateVersion: string;
  inputHash: string;
  contextHash: string;
  outputHash: string;

  command?: string;
  workingDirectory?: string;
  permissionMode?: string;

  startedAt: string;
  finishedAt: string;
  durationMs: number;

  exitCode?: number;
  parseStatus: "success" | "failed";
  schemaValidationStatus: "success" | "failed";

  ruleScore?: ComplexityAssessment;
  agentScore?: ComplexityAssessment;
  finalScore?: ComplexityAssessment;

  fallbackUsed?: string;
}
```

审计目标：

```text
这个计划是谁生成的？
用了哪个 prompt？
基于什么上下文？
为什么判断为 L？
Agent 输出有没有被系统修正？
是否走了人审？
```

建议至少保存：

- 输入摘要；
- 上下文版本；
- 规则版本；
- Prompt 版本；
- 模型或 Agent 后端版本；
- 评分明细；
- Agent 输出；
- 系统修正结果；
- 人审结果。

涉及隐私或敏感内容时，可以保存 hash + 脱敏摘要。

---

## 23. 与本项目的集成边界

本项目只应该提供 Adapter，而不是让独立模块依赖本项目内部实现。

### 23.1 ProjectContextProvider

负责把本项目信息转成独立模块能理解的上下文。

```ts
interface ProjectContextProvider {
  buildPlanningContext(input: RequirementInput): Promise<PlanningContext>;
}
```

示例上下文：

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
    "isolation"
  ],
  "riskCatalog": [
    "task lifecycle",
    "workflow",
    "lock",
    "concurrency",
    "migration",
    "human gate"
  ]
}
```

---

### 23.2 ApprovalAdapter

负责接入本项目的人审机制。

```ts
interface ApprovalAdapter {
  requestApproval(plan: Plan): Promise<ApprovalResult>;
}
```

---

### 23.3 MaterializationAdapter

负责把独立模块输出的 Plan 转成本项目 WorkItem / Task / PipelineStep。

```ts
interface MaterializationAdapter {
  materialize(plan: ApprovedPlan): Promise<MaterializationResult>;
}
```

独立模块不直接知道本项目的数据表。

---

## 24. 推荐目录结构

如果做成独立模块，可以这样组织：

```text
requirement-planning/
  src/
    core/
      types.ts
      complexity-scorer.ts
      strategy-selector.ts
      plan-validator.ts
      plan-normalizer.ts

    agents/
      planning-agent-runtime.ts
      rule-only-agent-runtime.ts

    adapters/
      claude-cli/
        claude-cli-agent-runtime.ts
        claude-cli-config.ts
        claude-cli-process-runner.ts
        prompt-renderer.ts
        output-parser.ts

    prompts/
      requirement-analyzer.md
      complexity-judge.md
      plan-generator.md
      plan-reviewer.md

    schemas/
      requirement-analysis.schema.json
      complexity-assessment.schema.json
      plan-draft.schema.json
      plan-review.schema.json

    audit/
      agent-run-trace.ts
      audit-store.ts

    index.ts
```

本项目中只保留集成层：

```text
task-manager/
  integrations/
    requirement-planning/
      task-manager-context-provider.ts
      task-manager-approval-adapter.ts
      task-manager-materialization-adapter.ts
```

---

## 25. MVP 范围建议

第一版不要做复杂 Agent 编排。

建议 MVP：

1. 输入用户需求。
2. 规则系统做基础分析和复杂度评分。
3. XS/S 直接走规则模板。
4. M/L/XL 调用 Claude CLI Agent。
5. Claude CLI 运行在临时目录。
6. Agent 只接收显式上下文文件。
7. Agent 只输出 JSON PlanDraft。
8. 系统进行 schema + policy 校验。
9. L/XL 或冲突场景标记人审。
10. 输出 FinalPlan，不直接创建本项目任务。

MVP 不做：

- 自动执行任务；
- 自动写数据库；
- 自动创建本项目 Task；
- 多 Agent 并发；
- 独立 Phase 生命周期；
- 自动调度；
- resource lock 真实分配。

---

## 26. 最终结论

推荐设计为：

```text
独立模块：
  负责需求分析、复杂度判断、拆分策略、Plan 校验

Claude CLI Adapter：
  负责把 Claude CLI 作为 Agent Runtime 调起来

本项目集成层：
  负责提供上下文、审批、materialize 到 WorkItem / Task
```

核心结论：

> Agent 可以配置为本系统的 Claude CLI，但必须通过 `PlanningAgentRuntime` 抽象接入。Claude CLI 只作为一个可替换 Adapter，运行在受控临时目录中，只接收显式上下文，只输出结构化 `PlanDraft`，不直接访问本项目内部状态，也不直接创建任务或执行副作用。这样既能复用本系统已有 Claude CLI 能力，又能保持需求分析与任务拆分模块的独立性。

# Phase 02：Agent Runtime 抽象与 Claude CLI 隔离适配技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 2 阶段技术实现文档，聚焦 Agent Runtime 抽象、Agent 角色设计、Claude CLI Adapter、临时目录隔离、上下文注入、结构化输出、重试与降级。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-00-architecture-boundary.md`
- `DOCS/tasks/requirement-planning-phase-01-core-model-and-rules.md`
- `DOCS/tasks/requirement-analysis-agent-isolation-design.md`

---

## 1. 阶段目标

本阶段目标是让规划模块可以可选地调用 Agent 辅助完成：

- 需求语义分析；
- 复杂度辅助判断；
- 拆分计划生成；
- L / XL 计划审查。

同时保证：

1. Core 不依赖 Claude CLI。
2. Claude CLI 只作为 `PlanningAgentRuntime` 的一种 Adapter。
3. Claude CLI 默认运行在临时隔离目录。
4. Agent 只接收显式上下文。
5. Agent 只输出结构化 JSON。
6. Agent 失败时可以回退到 RuleOnly。

---

## 2. 非目标

本阶段不做：

- WorkItem / Plan 数据库存储；
- Plan 审批 UI；
- 创建本项目 Task；
- 启动 workflow；
- resource lock 真实分配；
- 让 Agent 修改项目文件；
- 多 Agent 并发编排。

---

## 3. Agent Runtime 抽象

核心接口：

```ts
interface PlanningAgentRuntime {
  analyzeRequirement(input: AnalyzeRequirementInput): Promise<AnalyzeRequirementOutput>;

  assessComplexity(input: AssessComplexityInput): Promise<AssessComplexityOutput>;

  proposePlan(input: ProposePlanInput): Promise<ProposePlanOutput>;

  reviewPlan?(input: ReviewPlanInput): Promise<ReviewPlanOutput>;
}
```

实现类型：

```text
RuleOnlyAgentRuntime
ClaudeCliAgentRuntime
ClaudeApiAgentRuntime
LocalModelAgentRuntime
MockAgentRuntime
```

第一版至少实现：

- `RuleOnlyAgentRuntime`
- `ClaudeCliAgentRuntime`
- `MockAgentRuntime` 用于测试

---

## 4. Agent 角色设计

第一版可以由同一个 Claude CLI 后端承担多个逻辑角色，但 prompt、schema 和审计记录应按角色区分。

### 4.1 Requirement Analyzer Agent

职责：

```text
理解用户需求
抽取目标、范围、约束、验收标准、风险、缺失信息
```

输出：

```ts
interface AnalyzeRequirementOutput {
  normalizedGoal: string;
  inScope: string[];
  outOfScope: string[];
  unclearPoints: string[];
  assumptions: string[];
  acceptanceCriteria: string[];
  riskSignals: string[];
}
```

### 4.2 Complexity Judge Agent

职责：

```text
辅助判断 XS/S/M/L/XL
解释每个评分维度
发现规则评分未覆盖的隐含复杂度
```

输出：

```ts
interface AssessComplexityOutput {
  suggestedSize: "XS" | "S" | "M" | "L" | "XL";
  suggestedScore: number;
  dimensionScores: Record<string, number>;
  reasons: string[];
  confidence: number;
}
```

### 4.3 Decomposition Agent

职责：

```text
根据分析结果、复杂度和策略生成 PlanDraft
```

输入必须包含：

- `requirementAnalysis`
- `complexity`
- `allowedStrategies`
- `planningPolicy`
- `planningContext`
- `outputSchema`

### 4.4 Plan Critic / Verifier Agent

对 L / XL 任务启用。

职责：

```text
检查拆分是否过度
检查是否漏掉验证
检查阶段顺序是否合理
检查是否缺少人工确认点
```

输出：

```ts
interface ReviewPlanOutput {
  isValid: boolean;
  issues: string[];
  missingItems: string[];
  overDecomposition: boolean;
  recommendations: string[];
}
```

---

## 5. Agent Routing

不是所有任务都需要 Agent。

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

规则：

- XS / S 默认 RuleOnly。
- M 可使用 Agent 生成更完整计划。
- L / XL 必须做计划审查。
- Agent 失败不得阻塞基础规划，应回退 RuleOnly。

---

## 6. Claude CLI 配置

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

工厂函数：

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

## 7. Claude CLI 工作目录隔离

默认运行目录：

```text
<temp_root>/requirement-planning-runs/{run_id}/
  input.json
  context.json
  planning-policy.md
  complexity-model.md
  output.schema.json
  prompt.md
  result.json
  trace.log
```

默认配置：

```yaml
workingDirectoryMode: temporary
```

禁止默认使用项目根目录。

只有外部系统明确允许时，才允许：

```yaml
workingDirectoryMode: project_context
projectRoot: "/path/to/project"
```

即使使用 `project_context`，也应通过 allowlist 限定只读路径。

---

## 8. 权限模式

### 8.1 `read_context_only`

默认推荐。

含义：

```text
Agent 只能读取临时目录中的输入、上下文、策略和 schema 文件。
```

适用：

- 需求分析；
- 复杂度判断；
- 任务拆分；
- 计划审查。

### 8.2 `read_project_context`

允许读取项目文档或配置，但仍不允许写。

```yaml
allowedPaths:
  - "DOCS/"
  - "README.md"
  - "package.json"
```

适用：

- 需要参考项目模块目录；
- 需要读取架构说明；
- 需要判断影响面。

### 8.3 `planning_with_tools`

允许有限搜索和读取工具，禁止修改。

```yaml
allowedTools:
  - read
  - grep
  - glob
deniedTools:
  - write
  - edit
  - bash_mutation
```

### 8.4 禁止 `execution`

规划 Agent 不应拥有：

- write；
- edit；
- delete；
- git commit；
- start workflow；
- create task；
- database mutation；
- external API mutation。

---

## 9. 上下文注入

Agent 不应自己到处查上下文，应由外部系统显式注入。

接口：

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

写入临时目录的文件：

```text
input.json
planning-policy.md
complexity-model.md
project-context.json
examples.json
output-schema.json
```

---

## 10. Prompt 契约

所有 prompt 必须包含以下约束：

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
3. 不要调用外部系统。
4. 只输出符合 schema 的 JSON。
5. 如果需求不清楚，输出 clarification_first。
```

禁止 prompt 要求 Agent：

- 写代码；
- 修改仓库；
- 提交 git；
- 创建本项目 Task；
- 调用数据库；
- 启动 workflow。

---

## 11. ClaudeCliAgentRuntime 流程

```text
method call
  -> create run id
  -> prepare temporary directory
  -> write input/context/policy/schema
  -> render prompt.md
  -> invoke claude cli
  -> capture stdout/stderr
  -> extract JSON
  -> schema validate
  -> retry repair once if parse failed
  -> return typed output
  -> write audit trace
```

伪代码：

```ts
class ClaudeCliAgentRuntime implements PlanningAgentRuntime {
  constructor(private config: ClaudeCliAgentConfig) {}

  async proposePlan(input: ProposePlanInput): Promise<ProposePlanOutput> {
    const run = await this.prepareRunDirectory("plan-generator", input);

    const prompt = await this.renderPrompt(
      this.config.agents.planGenerator.promptTemplate,
      input,
    );

    const result = await this.invokeClaudeCli({
      cwd: run.directory,
      prompt,
      expectedSchema: this.config.agents.planGenerator.outputSchema,
      timeoutSeconds: this.config.timeoutSeconds,
    });

    return this.parseAndValidate<ProposePlanOutput>(result);
  }
}
```

---

## 12. 输出解析与重试

Agent 输出契约：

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

处理规则：

```text
第一次解析成功 + schema 成功：返回 data
第一次解析失败：调用 JSON repair prompt 重试一次
第二次仍失败：返回 failed，fallback RuleOnly
schema 校验失败：可重试一次
重试仍失败：fallback RuleOnly
CLI 超时：fallback RuleOnly
CLI 不存在：fallback RuleOnly
```

---

## 13. 与 Core 主流程集成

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
    policy: planningPolicy,
  });

  const agentComplexity = await agent.assessComplexity({
    input,
    ruleComplexity,
    agentAnalysis,
    policy: planningPolicy,
  });

  const finalComplexity = reconcileComplexity(
    ruleComplexity,
    agentComplexity,
    planningPolicy,
  );

  const planDraft = await agent.proposePlan({
    input,
    analysis: agentAnalysis,
    complexity: finalComplexity,
    policy: planningPolicy,
  });

  return planValidator.validateAndNormalize(planDraft);
}
```

---

## 14. 测试策略

单元测试：

- config provider 创建正确 runtime；
- prompt renderer 注入所有必需文件引用；
- output parser 能提取 JSON；
- schema validation 能拒绝非法输出；
- retry 只执行一次；
- CLI 不存在时 fallback RuleOnly；
- timeout 时 fallback RuleOnly；
- L / XL 会调用 reviewPlan；
- XS / S 默认不调用 Agent。

集成测试：

- 使用 Mock CLI 输出合法 JSON；
- 使用 Mock CLI 输出非法 JSON，验证 repair；
- 使用 Mock CLI 返回非零 exit code，验证 fallback；
- 验证临时目录包含输入、上下文、schema、prompt、trace。

---

## 15. 阶段交付物

本阶段交付物：

- `PlanningAgentRuntime` 接口；
- Agent role input / output 类型；
- Agent routing；
- Claude CLI config；
- Claude CLI process runner；
- prompt renderer；
- output parser；
- schema validation wrapper；
- retry / fallback 机制；
- 临时目录隔离；
- MockAgentRuntime；
- 单元测试和集成测试。

验收标准：

- Core 只依赖 `PlanningAgentRuntime`，不 import Claude CLI 适配器。
- Claude CLI 默认只读取临时目录。
- Agent 输出必须经过 JSON parse + schema validation。
- Agent 失败后可以稳定回退 RuleOnly。
- L / XL 支持 plan review。
- 审计记录所需字段可以被后续 Phase 05 捕获。

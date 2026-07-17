# Phase 00：总体架构与边界确认技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 0 阶段技术实现文档，基于：

- `DOCS/tasks/requirement-analysis-agent-isolation-design.md`
- `DOCS/tasks/task-decomposition-model.md`

本阶段不实现业务代码，目标是固化术语、模块边界、分层架构和后续阶段的设计约束，避免后续实现把独立规划模块与本项目 `Task`、数据库、workflow、Temporal、resource lock、human gate 等执行系统耦合在一起。

---

## 1. 阶段目标

本阶段要产出一份可被后续阶段共同遵守的架构边界说明。

核心目标：

1. 明确用户原始需求不是系统可直接执行的 `Task`。
2. 明确独立规划模块只负责分析、评分、拆分、校验和输出计划。
3. 明确 Claude CLI 只能作为可替换 Agent Runtime Adapter。
4. 明确本项目只通过集成层接入规划模块。
5. 明确哪些能力属于 MVP，哪些能力必须延后。

本阶段完成后，后续阶段应使用统一抽象：

```text
Requirement / WorkItem
  -> RequirementAnalysis
  -> ComplexityAssessment
  -> PlanDraft / FinalPlan / ApprovedPlan
      -> DeliveryPhase?
          -> ProcessPhase?
              -> Step
                  -> ExecutableTask?
```

---

## 2. 非目标

本阶段明确不做：

- 不设计数据库迁移细节。
- 不实现 Agent 调用。
- 不实现 Claude CLI 适配器。
- 不创建本项目 `Task`。
- 不启动 workflow。
- 不分配 resource lock。
- 不实现 human gate。
- 不设计前端页面。

以上内容分别在后续阶段处理。

---

## 3. 核心术语

### 3.1 Requirement / WorkItem

用户提出的原始需求或顶层工作项。

示例：

```text
增加一个需求分析 Agent，可以自动判断任务复杂度并拆分执行阶段。
```

它通常不应直接等同于本项目现有 `tasks` 表中的可执行任务。

### 3.2 RequirementAnalysis

对原始需求的结构化理解，包含：

- 标准化目标；
- 需求范围；
- 非范围；
- 假设；
- 缺失信息；
- 验收标准；
- 风险信号。

### 3.3 ComplexityAssessment

对需求难度和拆分深度的判断，包含：

- 复杂度分数；
- 任务大小：`XS | S | M | L | XL`；
- 分维度评分；
- 是否需要 Agent；
- 是否需要人工确认；
- 评分理由。

### 3.4 Plan

一版可审查、可批准、可 materialize 的执行计划。

计划分三类状态：

```text
PlanDraft    Agent 或规则生成的草案
FinalPlan    经过 schema / policy / normalization 后的最终建议
ApprovedPlan 经外部审批系统确认后，可落地到本项目任务体系
```

### 3.5 DeliveryPhase

按交付价值、版本范围、MVP / Enhancement 划分的阶段。

它回答：

```text
先交付什么，后交付什么？
```

### 3.6 ProcessPhase

按研发流程划分的阶段。

它回答：

```text
一个交付内容如何从想法变成结果？
```

常见值：

```text
Analysis
Design
Implementation
Verification
Delivery
```

### 3.7 Step

阶段中的具体计划步骤。

Step 应包含：

- 明确目标；
- 输入；
- 输出；
- 验收标准；
- 依赖关系；
- 风险；
- 推荐验证方式。

### 3.8 ExecutableTask

外部系统最终可执行的任务单元。

在本项目中，第一版通常对应：

```text
Task
TaskPipelineStep
```

但它不属于独立规划模块核心。

---

## 4. 模块分层

推荐分为四层：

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

调用方向必须保持单向：

```text
integration-layer
  -> requirement-planning-core
  -> agent-runtime-port
      -> agent-runtime-claude-cli
```

核心模块不得反向依赖本项目实现。

---

## 5. 边界约束

### 5.1 Core 边界

`requirement-planning-core` 可以包含：

- 核心类型；
- 规则预分析；
- 复杂度评分；
- 拆分策略选择；
- Plan schema 定义；
- Plan policy validation；
- Plan normalization；
- RuleOnly 降级计划生成。

不得包含：

- 本项目数据库访问；
- 本项目 `Task` 实体；
- workflow / Temporal 代码；
- resource lock 真实分配；
- human gate 真实审批；
- 前端 UI；
- Claude CLI 进程调用细节。

### 5.2 Agent Runtime Port 边界

`agent-runtime-port` 只定义接口和数据契约，例如：

```ts
interface PlanningAgentRuntime {
  analyzeRequirement(input: AnalyzeRequirementInput): Promise<AnalyzeRequirementOutput>;
  assessComplexity(input: AssessComplexityInput): Promise<AssessComplexityOutput>;
  proposePlan(input: ProposePlanInput): Promise<ProposePlanOutput>;
  reviewPlan?(input: ReviewPlanInput): Promise<ReviewPlanOutput>;
}
```

不得假设底层一定是 Claude CLI。

### 5.3 Claude CLI Adapter 边界

`agent-runtime-claude-cli` 是唯一和 Claude CLI 耦合的地方。

它负责：

- 渲染 prompt；
- 准备临时目录；
- 写入显式上下文文件；
- 调用 Claude CLI；
- 捕获 stdout / stderr；
- 解析结构化 JSON；
- schema 校验；
- 失败重试；
- 审计记录。

它不得：

- 直接创建本项目 Task；
- 直接写本项目数据库；
- 直接调用 Temporal；
- 直接申请 resource lock；
- 直接修改代码；
- 默认运行在项目根目录。

### 5.4 Integration Layer 边界

本项目集成层负责：

- 提供 `PlanningContext`；
- 调用独立规划模块；
- 保存 WorkItem / Plan；
- 连接 human gate；
- 将 `ApprovedPlan` materialize 到本项目 Task / Pipeline；
- 展示状态和审计信息。

---

## 6. 推荐目录结构

独立模块建议目录：

```text
requirement-planning/
  src/
    core/
      types.ts
      requirement-normalizer.ts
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

本项目集成层建议目录：

```text
task-manager/
  integrations/
    requirement-planning/
      task-manager-context-provider.ts
      task-manager-approval-adapter.ts
      task-manager-materialization-adapter.ts
```

如果第一版不抽成独立包，也应保持同样的目录分层和依赖方向。

---

## 7. 端到端概念流程

```text
用户输入需求
  -> RequirementInput
  -> RequirementNormalizer
  -> RuleAnalyzer
  -> ComplexityScorer
  -> AgentRouting
  -> PlanningAgentRuntime? 可选
  -> ComplexityReconciliation
  -> PlanDraft
  -> SchemaValidation
  -> PolicyValidation
  -> PlanNormalization
  -> FinalPlan
  -> ApprovalAdapter? 可选
  -> ApprovedPlan
  -> MaterializationAdapter? 外部阶段处理
```

其中 `MaterializationAdapter` 不属于独立模块核心。

---

## 8. MVP 与延后范围

### 8.1 MVP 范围

MVP 只要求：

1. 输入用户需求。
2. 规则系统做基础分析和复杂度评分。
3. XS / S 直接走规则模板。
4. M / L / XL 可调用 Claude CLI Agent。
5. Claude CLI 运行在临时目录。
6. Agent 只接收显式上下文文件。
7. Agent 只输出 JSON `PlanDraft`。
8. Core 做 schema + policy 校验。
9. L / XL 或冲突场景标记人审。
10. 输出 `FinalPlan`，不直接创建本项目任务。

### 8.2 延后范围

延后到后续阶段：

- 自动执行任务；
- 自动写数据库；
- 自动创建多个 Task；
- 多 Agent 并发规划；
- Phase 独立生命周期；
- 自动调度；
- resource lock 真实分配；
- UI 可视化；
- 多 WorkItem 状态聚合。

---

## 9. 阶段交付物

本阶段交付物：

1. 术语表。
2. 模块分层说明。
3. Core / Agent / Adapter / Integration 边界说明。
4. MVP 与延后范围说明。
5. 后续阶段依赖关系。

验收标准：

- 后续阶段能引用统一术语，不再重新定义 WorkItem / Plan / Step / Task。
- Core 模块边界中没有本项目数据库、Temporal、resource lock、human gate 实现依赖。
- Claude CLI 被明确限定为 Adapter，而不是核心依赖。
- Materialization 被明确放在本项目集成层，不属于 Core。

---

## 10. Architecture Contract / 架构契约

本节是 Phase 01-08 必须遵守的规范性边界。后续阶段可以在本节定义的目录和依赖方向内增量实现，但不得绕过这些边界直接把规划核心与本项目执行系统耦合。

### 10.1 术语约束

- `Requirement / WorkItem` 表示用户原始需求或顶层工作项，不等同于本项目 `tasks` 表、`TaskRecord` 或现有可执行 `Task`。
- `PlanDraft -> FinalPlan -> ApprovedPlan` 表示计划从草案到校验后建议再到外部审批通过的过程。
- 只有 `ApprovedPlan` 才能在后续 integration / materialization 阶段落地为本项目 `Task` / `TaskPipelineStep`。
- `DeliveryPhase` / `ProcessPhase` 是规划层概念，不直接等同于 `WorkflowPhaseSpec` 或 LangGraph 的 `PLAN` 阶段。
- `ExecutableTask` 是外部执行系统的适配结果，不属于 `requirement_planning.core`。

### 10.2 Python 包边界

本仓库中的实现应使用以下 Python 包边界映射 Phase 00 的四层架构：

```text
requirement_planning.core
  独立规则、类型、复杂度评分、拆分策略、Plan 校验与 normalization

requirement_planning.agents
  Agent Runtime Port；只定义可替换运行时契约

requirement_planning.adapters.claude_cli
  Claude CLI Adapter；唯一允许耦合 Claude CLI 的 planning 包位置

app.integrations.requirement_planning
  本项目集成层；负责上下文、持久化、审批桥接与 materialization
```

依赖方向只能是：

```text
app.integrations.requirement_planning
  -> requirement_planning.core / requirement_planning.agents
  -> requirement_planning.adapters.claude_cli? 可选
```

`requirement_planning.core` 不得反向依赖 `app.*`。

### 10.3 禁止依赖

`requirement_planning.core` 禁止导入或直接依赖：

- `app.*`；
- `app.db` / `TaskRepository` / `TaskRecord`；
- `app.api` / FastAPI route 或 response schema；
- `app.temporal_app` / `TaskWorkflow` / `ProjectAgentWorkflow`；
- `app.services` / workflow start 或 signal service；
- `app.workflows` / executable workflow YAML loader / compiler；
- `app.platform_nodes` / human gate / agent backend 实现；
- `sqlite3`、`temporalio`、`fastapi`、`langgraph`、`anthropic`、`subprocess`。

`requirement_planning.agents` 只能表达 adapter-neutral runtime port，不得导入 Claude CLI、`anthropic`、`subprocess`、Temporal、DB 或 `app.*`。

`requirement_planning.adapters.claude_cli` 后续可以实现 Claude CLI 适配，但仍不得创建本项目 `Task`、写数据库、调用 Temporal、申请 resource lock、调用 human gate 或修改项目代码。

### 10.4 Phase 00 允许与禁止的仓库变更

Phase 00 允许：

- 文档和架构契约；
- namespace marker / docstring-only 包；
- 静态 import-boundary 测试；
- 为新 namespace 可导入而需要的 packaging 配置。

Phase 00 禁止：

- Pydantic 业务模型、复杂度 scorer、normalizer、strategy selector、plan validator；
- Agent runtime 方法实现、Claude CLI process runner、prompt renderer、output parser；
- 数据库 schema / migration / repository method；
- API route / API schema；
- 创建现有 `Task` 或写入 `task_pipeline_steps`；
- Temporal workflow / activity / workflow YAML 修改；
- resource lock 真实分配；
- human gate 实现；
- frontend / UI。

---

## 11. 后续阶段依赖

```text
Phase 00：总体架构与边界确认
  -> Phase 01：核心规则模型与 Plan 契约
  -> Phase 02：Agent Runtime 抽象与 Claude CLI 隔离适配
  -> Phase 03：本项目 WorkItem / Plan 数据模型与基础 API
  -> Phase 04：Plan 到现有 Task / Pipeline 的 Materialization
  -> Phase 05：人审、审计与降级治理
  -> Phase 06：多 Task Materialization 与状态聚合
  -> Phase 07：自动化拆分、影响面预测与锁预测
  -> Phase 08：可观测性、调度优化与 Phase 生命周期增强
```

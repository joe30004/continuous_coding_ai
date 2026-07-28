# 任务分层、阶段划分与拆分模型

> **状态：historical-snapshot / foundational（2026-07-28 标注）**
>
> 本文记录早期任务分层和拆分模型。许多概念已经演进为 WorkItemPlan、ExecutionPlan、WorkPackage、Materialized Task DAG、Execution Run、Resource Lock、Human Gate 和 Integration Arbiter；当前模型请以 `DOCS/current-architecture-overview.md` 为准。

本文整理关于本项目任务体系的设计讨论，重点回答：用户输入的粗略任务是否需要前置拆分、拆分后的内容存在哪里、现有 `Task` 应该承担什么语义、任务大小如何判断，以及不同大小任务应采用什么拆分深度。

## 1. 背景与核心结论

本项目当前已经不是简单的任务管理 CRUD 系统，而是包含：

- `tasks` 执行任务；
- `task_pipeline_steps` pipeline 任务步骤；
- workflow definition；
- Temporal workflow / activity；
- task events / artifacts；
- automation decision；
- backlog scheduler；
- code task isolation；
- resource locks；
- human gate。

因此，用户输入的粗略任务不宜直接等同于系统当前的 `tasks`。

核心结论：

> 用户输入的任务应该作为上层 `WorkItem`；经过阶段划分、任务拆分、风险判断和执行计划确认后，再生成一个或多个当前系统已有的 `Task`，进入 workflow、pipeline、isolation、lock、execution 流程。

建议语义：

```text
WorkItem = 用户原始需求 / 顶层工作项
Plan = 对 WorkItem 的一版执行计划
DeliveryPhase = 按交付价值或版本范围划分的阶段，例如 MVP、增强版、自动化版
ProcessPhase = 按研发流程划分的阶段，例如分析、设计、实现、验证、交付
Step = 阶段中的具体子任务
Task = 当前系统已有的可执行任务单元
TaskPipelineStep = 当前系统已有的 workflow pipeline 编排步骤
WorkflowRun = 实际执行记录
```

完整关系：

```text
WorkItem
  -> WorkItemPlan
    -> DeliveryPhase
      -> ProcessPhase
        -> Step
          -> Task
            -> TaskPipelineStep / WorkflowRun
```

但不是所有任务都必须使用完整层级。任务越小，层级越少。

---

## 2. 当前系统中的 Task 语义

当前 `tasks` 更适合作为“系统可执行任务单元”，而不是“用户原始需求”。

现有 `Task` 通常会绑定：

- 单个 workflow definition；或
- 多个 `task_pipeline_steps`。

因此当前任务有两种模式：

```text
tasks
  ├─ 普通任务：tasks.workflow_definition_id / version / sha256
  └─ pipeline 任务：task_pipeline_steps 记录多个 workflow step
```

当前 `task_pipeline_steps` 保存的是 workflow 编排步骤，不是完整的自然语言任务拆分计划。

它更接近：

```text
Task
  -> Workflow Step 1
  -> Workflow Step 2
  -> Workflow Step 3
```

而不是：

```text
用户原始需求
  -> 语义拆分计划
      -> 子任务 A
      -> 子任务 B
      -> 子任务 C
```

所以需要新增上层概念来承接用户输入与拆分过程。

---

## 3. 为什么需要前置拆分

对于代码类、多模块、高风险任务，本项目有必要做前置拆分，原因包括：

### 3.1 已存在 pipeline / workflow 体系

系统已经支持一个 Task 关联多个 workflow step。前置拆分可以顺势把粗略任务转成更清晰的执行结构。

### 3.2 isolation plan 依赖预判范围

代码任务隔离和资源锁需要提前判断：

- 是否是代码修改任务；
- 影响哪些路径；
- 需要哪些 capability locks；
- 是否需要 human gate；
- 是否可以与其他任务并发执行。

如果用户只输入一句粗略任务，例如：

```text
优化任务执行稳定性
```

系统很难直接判断：

- 是否影响 DB；
- 是否影响 Temporal workflow；
- 是否影响 scheduler；
- 是否需要 path lock；
- 是否需要人工确认；
- 应该如何验证。

前置拆分可以提升 `affected_paths`、`capability_locks`、`human_gate_required` 的准确度。

### 3.3 避免锁粒度过粗或过细

不拆分时容易出现两种问题：

- 锁太粗：影响并发能力；
- 锁太细：遗漏实际修改路径，导致冲突或隔离失效。

通过拆分，可以让每个步骤有更准确的影响范围和锁需求。

### 3.4 human gate 更精确

有些任务不是整体都需要人工确认，而是某些阶段需要。例如：

```text
分析阶段：不需要 human gate
方案设计：可能需要 human gate
代码修改：需要 human gate
测试验证：不需要 human gate
提交或发布：需要 human gate
```

前置拆分可以把人审点放在合适位置。

---

## 4. 是否所有任务都需要拆分

不需要。

任务层级是为了管理复杂度，不是所有任务都强制套模板。

建议按任务大小动态选择拆分深度：

```text
XS 极小任务：Task
S  小任务：Step -> Task
M  中等任务：ProcessPhase -> Step -> Task
L  大任务：DeliveryPhase -> ProcessPhase -> Step -> Task
XL 超大任务：多 DeliveryPhase + 多 Task + 人工确认
```

表格：

| 任务大小 | 是否需要交付阶段 | 是否需要研发流程阶段 | 是否需要 Step | 执行形态 |
|---|---|---|---|---|
| XS | 否 | 否 | 否 | 直接 Task |
| S | 否 | 否 | 是 | Step -> Task |
| M | 否 | 是 | 是 | ProcessPhase -> Step -> Task |
| L | 是 | 是 | 是 | DeliveryPhase -> ProcessPhase -> Step -> Task |
| XL | 是 | 是 | 是 | 多 DeliveryPhase + 多 Task + 人工确认 |

---

## 5. DeliveryPhase 与 ProcessPhase 的区别

讨论中存在两种“阶段”。它们都属于阶段性开发，但维度不同。

### 5.1 DeliveryPhase：交付阶段 / 版本阶段 / 范围阶段

它回答：

```text
先交付什么，后交付什么？
```

典型例子：

```text
DeliveryPhase 1: MVP
DeliveryPhase 2: 增强功能
DeliveryPhase 3: 自动化能力
DeliveryPhase 4: 可观测性和规模化优化
```

它关注的是交付价值、范围边界和版本演进。

### 5.2 ProcessPhase：研发流程阶段

它回答：

```text
一个交付阶段内部怎么从想法变成可交付结果？
```

典型例子：

```text
ProcessPhase 1: 需求澄清 / 分析
ProcessPhase 2: 方案设计
ProcessPhase 3: 实现
ProcessPhase 4: 测试验证
ProcessPhase 5: 交付总结
```

它关注的是研发过程。

### 5.3 两者关系

对于较大的真实需求，一般先按交付维度拆，再在每个交付阶段内部按研发流程拆：

```text
WorkItem
  -> DeliveryPhase: MVP
    -> ProcessPhase: Analysis
    -> ProcessPhase: Design
    -> ProcessPhase: Implementation
    -> ProcessPhase: Verification

  -> DeliveryPhase: Enhancement
    -> ProcessPhase: Design
    -> ProcessPhase: Implementation
    -> ProcessPhase: Verification
```

但是对于小任务，可以跳过 DeliveryPhase，甚至跳过 ProcessPhase。

---

## 6. 任务大小与拆分深度

### 6.1 XS：极小任务，直接 Task

适用场景：

- 修改一个文案；
- 修复一个 typo；
- 修改一个配置默认值；
- 单文件、低风险、完成标准明确。

形态：

```text
Task
```

例子：

```text
把任务详情页 Start 按钮文案改成 Run
```

不需要 Plan、Phase、Step。

### 6.2 S：小任务，Step -> Task

适用场景：

- 明确 bug；
- 影响 1~3 个文件；
- 需要少量定位和验证；
- 不需要版本化交付；
- 不需要阶段级状态。

形态：

```text
Step 1: 定位问题
Step 2: 修改代码
Step 3: 验证
  -> Task
```

例子：

```text
修复任务详情页 pipeline_steps 不显示
```

### 6.3 M：中等任务，ProcessPhase -> Step -> Task

适用场景：

- 新增一个 API；
- 新增一个数据表；
- 新增一个页面；
- 涉及 DB / repository / API / tests 中的多个部分；
- 一次性交付即可，但需要明显的分析、设计、实现、验证阶段。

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
    -> Task
```

例子：

```text
新增 WorkItem 创建 API
```

### 6.4 L：大任务，DeliveryPhase -> ProcessPhase -> Step -> Task

适用场景：

- 需求较大；
- 功能边界不明确；
- 可以先出 MVP；
- 涉及多个模块；
- 涉及状态流转、workflow、资源锁或人审；
- 需要分批交付。

形态：

```text
DeliveryPhase: MVP
  -> ProcessPhase: Analysis
  -> ProcessPhase: Design
  -> ProcessPhase: Implementation
  -> ProcessPhase: Verification
    -> Step
      -> Task

DeliveryPhase: Enhancement
  -> ProcessPhase...
```

例子：

```text
实现任务前置拆分 MVP
```

### 6.5 XL：超大任务，多 DeliveryPhase + 多 Task + 人工确认

适用场景：

- 长期演进能力；
- 自动规划、多任务编排；
- 涉及 resource locks、并发、恢复、调度；
- 需要多轮确认；
- 需要持续观测与状态聚合。

形态：

```text
WorkItem
  -> 多个 DeliveryPhase
    -> 多个 ProcessPhase
      -> 多个 Step
        -> 多个 Task
          -> 多个 WorkflowRun
```

例子：

```text
完整智能任务规划系统：自动判断复杂度、生成多阶段计划、预测 affected_paths、capability_locks、人审点，并自动 materialize 多个 Task
```

---

## 7. 如何判断任务大小

任务大小不应只看描述长短，也不应只看预计工时。应该综合以下维度：

```text
任务大小 = 明确度 + 影响面 + 修改范围 + 数据/状态风险 + 依赖复杂度 + 验证成本 + 交付跨度
```

建议使用复杂度评分模型。

### 7.1 需求明确度

| 情况 | 分数 |
|---|---:|
| 非常明确 | 0 |
| 基本明确 | 1 |
| 有多个解释 | 2 |
| 很模糊 | 3 |

例子：

```text
把 Start 按钮改成 Run
```

明确度高。

```text
优化任务执行体验
```

明确度低。

### 7.2 影响模块数量

模块可包括：

- API；
- DB / schema；
- repository；
- services；
- Temporal workflow / activities；
- frontend；
- tests；
- config；
- scheduler / automation；
- resource locks / isolation。

| 影响模块 | 分数 |
|---|---:|
| 1 个模块 | 0 |
| 2 个模块 | 1 |
| 3~4 个模块 | 2 |
| 5 个以上模块 | 3 |

### 7.3 代码修改范围

| 范围 | 分数 |
|---|---:|
| 0~1 个文件 | 0 |
| 2~3 个文件 | 1 |
| 4~8 个文件 | 2 |
| 8 个以上文件 | 3 |

如果涉及数据库 migration，可以额外 +1。

### 7.4 数据 / 状态风险

本项目高风险区域包括：

- task lifecycle；
- workflow start / retry；
- Temporal workflow；
- resource lock；
- isolation plan；
- backlog scheduler；
- automation decision；
- DB schema migration；
- human gate；
- 并发控制。

| 风险 | 分数 |
|---|---:|
| 无状态风险 | 0 |
| 普通状态更新 | 1 |
| 涉及任务生命周期 / workflow | 2 |
| 涉及锁、并发、迁移、恢复 | 3 |

### 7.5 依赖和阻塞关系

| 依赖 | 分数 |
|---|---:|
| 无依赖 | 0 |
| 需要读现有代码即可 | 1 |
| 需要用户确认方案 / API 契约 | 2 |
| 需要多轮确认 / 外部系统 / 分阶段审批 | 3 |

### 7.6 验证复杂度

| 验证方式 | 分数 |
|---|---:|
| 肉眼或单个测试即可 | 0 |
| 单元测试 / API 测试 | 1 |
| 多层测试：unit + API + UI / smoke | 2 |
| 需要并发、恢复、Temporal、端到端验证 | 3 |

### 7.7 交付是否可分阶段

| 交付方式 | 分数 |
|---|---:|
| 一次性交付 | 0 |
| 可以分成小步骤但一次完成 | 1 |
| 明显可拆 MVP + 增强 | 2 |
| 必须多阶段交付 / 长期演进 | 3 |

### 7.8 总分映射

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

| 分数 | 任务大小 | 拆分策略 |
|---:|---|---|
| 0~2 | XS | 直接 Task |
| 3~5 | S | Step -> Task |
| 6~9 | M | ProcessPhase -> Step -> Task |
| 10~14 | L | DeliveryPhase -> ProcessPhase -> Step -> Task |
| 15+ | XL | 多 DeliveryPhase + 多 Task + 人工确认 |

---

## 8. 快速判断规则

如果不想逐项评分，可以使用以下快速规则。

### 8.1 是否可以一句话定义完成标准

如果不能，至少是 M。

例如：

```text
优化任务执行体验
```

完成标准不明确，至少 M。

### 8.2 是否只改一个局部

如果不是，至少 S 或 M。

### 8.3 是否涉及状态、数据库、锁、并发、workflow

如果涉及，至少 M。

如果同时涉及多个，通常是 L。

### 8.4 是否需要用户确认方案

如果需要，至少 M。

### 8.5 是否有 MVP / 后续版本

如果有，通常是 L 或 XL。

---

## 9. 推荐的数据模型

### 9.1 第一版建议：扁平化 PlanStep

第一版不建议一开始就建完整的 Phase 表。可以用一张 `work_item_plan_steps` 承载多种层级信息。

```text
work_items
work_item_plans
work_item_plan_steps
work_item_task_links
```

### 9.2 work_items

```text
work_items
- id
- project_id
- title
- raw_description
- normalized_goal
- source_type
- source_id
- status
- priority
- risk_level
- created_by
- created_at
- updated_at
```

建议状态：

```text
draft
planning
awaiting_approval
approved
materializing
running
completed
failed
cancelled
```

### 9.3 work_item_plans

```text
work_item_plans
- id
- work_item_id
- version
- status
- summary
- rationale
- confidence
- complexity
- complexity_score
- decomposition_depth
- created_by
- created_at
- approved_at
- superseded_at
```

建议状态：

```text
proposed
approved
rejected
superseded
materialized
```

### 9.4 work_item_plan_steps

```text
work_item_plan_steps
- id
- plan_id

- delivery_phase_key nullable
- delivery_phase_name nullable
- delivery_phase_order nullable

- process_phase_key nullable
- process_phase_name nullable
- process_phase_order nullable

- step_order
- title
- description
- task_type
- code_modification
- affected_paths_json
- capability_locks_json
- human_gate_required
- suggested_workflow_id
- suggested_workflow_version
- verification_strategy
- depends_on_json
- confidence
- status
- created_at
- updated_at
```

这样同一张表可以表达：

```text
XS: 没有 step 或只有 1 个 step
S: 有 step，但没有 delivery_phase / process_phase
M: 有 process_phase + step
L/XL: 有 delivery_phase + process_phase + step
```

### 9.5 work_item_task_links

```text
work_item_task_links
- id
- work_item_id
- plan_id
- plan_step_id nullable
- task_id
- role
- created_at
```

用于记录 PlanStep 与当前系统 `tasks` 的映射关系。

它支持：

```text
一个 Step -> 一个 Task
一个 Step -> 多个 Task
多个 Step -> 一个 pipeline Task
```

---

## 10. 是否需要独立 Phase 表

第一版可以不建独立 Phase 表。

建议在 `work_item_plan_steps` 上使用字段：

```text
delivery_phase_key
delivery_phase_name
delivery_phase_order
process_phase_key
process_phase_name
process_phase_order
```

当 Phase 只是展示分组时，这样足够。

未来如果 Phase 自己需要生命周期，再建独立表。

### 10.1 什么时候需要 work_item_plan_phases

当需要以下能力时，可以引入独立表：

- Phase 独立审批；
- Phase 独立状态；
- Phase 独立开始、暂停、失败、恢复；
- Phase 独立时间预算；
- Phase 独立风险等级；
- Phase 独立 artifact；
- Phase 之间有依赖；
- 调度系统按 Phase 逐阶段执行。

可选表：

```text
work_item_plan_phases
- id
- plan_id
- phase_type              # delivery 或 process
- parent_phase_id nullable
- phase_order
- phase_key
- phase_name
- description
- status
- approval_required
- risk_level
- created_at
- updated_at
```

但这属于后续增强，不是 MVP 必需。

---

## 11. Materialization：从 Step 到 Task

拆分计划确认后，需要把 PlanStep 转成当前系统已有 `Task`。

有两种主要方式。

### 11.1 一个 WorkItem 生成一个 pipeline Task

适合线性任务和 MVP。

```text
WorkItem
  -> Plan
    -> PlanSteps
      -> one Task
        -> task_pipeline_steps
```

优点：

- 与现有 `task_pipeline_steps` 兼容；
- 改动小；
- UI 上清楚；
- Temporal 执行链路简单。

缺点：

- 子步骤独立状态较弱；
- 并发能力有限；
- 每个子步骤的锁和失败恢复粒度较粗。

### 11.2 一个 WorkItem 生成多个 Task

适合复杂任务。

```text
WorkItem
  -> Plan
    -> PlanSteps
      -> Task A
      -> Task B
      -> Task C
```

优点：

- 每个 Task 有独立 workflow、锁、状态、重试；
- 更适合并发；
- 更适合失败恢复；
- 更适合复杂执行图。

缺点：

- 需要 parent-child 或 dependency 关系；
- UI 和状态聚合复杂；
- 调度复杂度更高。

### 11.3 推荐演进

短期：

```text
WorkItem -> Plan -> PlanSteps -> 一个 pipeline Task
```

中期：

```text
WorkItem -> Plan -> PlanSteps -> 多个 Task
```

长期：

```text
PlanStep 根据锁、风险、依赖和验证策略自动决定生成独立 Task 还是 pipeline step
```

判断规则：

```text
如果 Step 需要独立锁、独立验证、独立失败恢复，则生成独立 Task；
否则可以作为 pipeline step。
```

---

## 12. 推荐实现路线

### 12.1 MVP

目标：用户输入 WorkItem，系统生成 Plan 和 Steps，用户确认后生成一个现有 Task。

范围：

- 新增 `work_items`；
- 新增 `work_item_plans`；
- 新增 `work_item_plan_steps`；
- 新增 `work_item_task_links`；
- 支持复杂度分类；
- 支持计划生成与确认；
- 支持 materialize 成一个 pipeline Task；
- 基础 API；
- 基础测试。

不包含：

- 多 Task dependency；
- 自动并发调度；
- 完整 UI 可观测性；
- Phase 独立生命周期；
- 高级自动化重规划。

### 12.2 Phase 2：多 Task Materialization

目标：一个 WorkItem 可以生成多个系统 Task，并支持依赖和状态聚合。

范围：

- 一个 PlanStep 对应一个或多个 Task；
- Task 之间依赖关系；
- WorkItem 状态从子 Task 聚合；
- 支持失败任务重试；
- 支持只重跑失败子任务。

### 12.3 Phase 3：自动化拆分与锁预测

目标：系统自动根据任务描述判断复杂度、预测影响路径和锁需求。

范围：

- complexity classifier；
- affected_paths predictor；
- capability_locks predictor；
- human_gate_required 判断；
- 规则 + LLM 混合判断；
- 与 resource lock 集成。

### 12.4 Phase 4：可观测性与调度优化

目标：展示 WorkItem 总体进度和每个阶段/任务执行结果。

范围：

- WorkItem 详情页；
- Plan / Step / Task 映射展示；
- DeliveryPhase / ProcessPhase 分组展示；
- 风险、锁、验证状态展示；
- 失败恢复入口；
- delivery report 聚合。

---

## 13. 示例：任务前置拆分系统

用户输入：

```text
实现任务前置拆分机制
```

### 13.1 DeliveryPhase 划分

```text
DeliveryPhase 1: MVP
目标：支持手动创建 WorkItem，系统生成 Plan 和 Steps，用户确认后生成一个 Task。

DeliveryPhase 2: 多 Task Materialization
目标：一个 WorkItem 可以生成多个系统 Task，并支持依赖关系。

DeliveryPhase 3: 自动化拆分与锁预测
目标：系统自动预测 affected_paths、capability_locks、human_gate_required。

DeliveryPhase 4: 可观测性与调度优化
目标：展示 WorkItem 总进度，并支持失败恢复、重试、状态聚合。
```

### 13.2 MVP 内部 ProcessPhase 与 Steps

```text
MVP / Analysis
  Step 1: 梳理现有 tasks、task_pipeline_steps、templates、automation decision
  Step 2: 确认 WorkItem 与 Task 的边界

MVP / Design
  Step 1: 设计 work_items 表
  Step 2: 设计 work_item_plans 表
  Step 3: 设计 work_item_plan_steps 表
  Step 4: 设计 work_item_task_links 表
  Step 5: 设计状态流转与 materialization 规则

MVP / Implementation
  Step 1: 添加数据库 schema migration
  Step 2: 实现 repository 方法
  Step 3: 实现 API schema 和 routes
  Step 4: 实现基础 plan generation service
  Step 5: 实现 materialize 成 Task

MVP / Verification
  Step 1: 增加 repository 测试
  Step 2: 增加 API 测试
  Step 3: 验证一个 WorkItem 可以生成一个 Task

MVP / Delivery
  Step 1: 生成交付报告
  Step 2: 记录后续增强项
```

### 13.3 Materialized Tasks

短期可以生成一个 pipeline Task：

```text
Task: 实现 WorkItem 前置拆分 MVP
  TaskPipelineStep 1: analysis workflow
  TaskPipelineStep 2: implementation workflow
  TaskPipelineStep 3: verification workflow
```

中期可以生成多个 Task：

```text
Task A: 新增 WorkItem 数据模型
Task B: 实现 WorkItem API
Task C: 实现 Plan 生成与确认流程
Task D: 实现 materialization
Task E: 补充测试
```

---

## 14. 规则 + LLM 的判断方式

任务大小和拆分深度建议使用“规则 + LLM”混合判断。

规则适合判断：

- 是否命中 DB、migration、workflow、lock、concurrency、UI 等关键字；
- 是否涉及多个模块；
- 是否明确提到 MVP、阶段、后续、增强；
- 是否是小 bug、文案或配置修改；
- 是否有结构化 workflow_id / pipeline 信息。

LLM 适合判断：

- 需求是否模糊；
- 是否有隐含范围；
- 是否应该拆 MVP；
- 可能影响哪些路径；
- 是否需要 human gate；
- 验证策略是否足够。

建议输出：

```json
{
  "size": "M",
  "score": 8,
  "decomposition_depth": "process_phases",
  "signals": {
    "clarity": 1,
    "modules": 2,
    "code_scope": 1,
    "risk": 2,
    "dependencies": 1,
    "verification": 1,
    "delivery": 0
  },
  "reasons": [
    "涉及数据库和 API",
    "需要 repository 与 schema 变更",
    "需要 API 测试验证"
  ]
}
```

---

## 15. 最终建议

本项目最终建议采用以下抽象：

```text
WorkItem
  用户要完成的大目标

WorkItemPlan
  针对该目标的一版整体计划，可版本化、可审批、可重生成

DeliveryPhase
  按交付价值或版本范围划分，例如 MVP、增强版、自动化版

ProcessPhase
  按研发流程划分，例如分析、设计、实现、验证、交付

Step
  具体可执行子任务，包含影响路径、锁、人审、验证方式等信息

Task
  当前系统已有的可执行任务，进入 workflow、pipeline、Temporal、lock、artifact、event 体系
```

第一版实现上不必立即建立所有层级的独立表，可以用 `work_item_plan_steps` 的可空字段承载不同复杂度任务：

```text
delivery_phase_* nullable
process_phase_* nullable
```

这样可以同时支持：

```text
XS: Task
S: Step -> Task
M: ProcessPhase -> Step -> Task
L/XL: DeliveryPhase -> ProcessPhase -> Step -> Task
```

一句话总结：

> 用户输入的是 WorkItem，不是现有 Task；WorkItem 根据复杂度决定拆分深度；拆分结果经过确认后 materialize 成一个或多个现有 Task；现有 Task 专注执行，WorkItem 专注表达需求、计划和交付进度。

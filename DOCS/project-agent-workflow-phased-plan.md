# ProjectAgentWorkflow 长期运行阶段性落地方案

> 基于 `DOCS/continuous-project-agent-workflow.md` 的设计分析，并结合当前 `TaskWorkflow` / Temporal / LangGraph 实现现状整理。
>
> 结论：采用 `ProjectAgentWorkflow` 作为长期运行的项目级监督者是正确方向，但不应把现有 `TaskWorkflow` 改造成无限循环。`TaskWorkflow` 应继续保持有限任务执行器的职责。

## 1. 核心结论

采用 `ProjectAgentWorkflow` 的推荐架构是：

```text
ProjectAgentWorkflow / SupervisorWorkflow
  ├─ 等待 timer / signal / webhook / backlog / CI 事件
  ├─ 观察项目状态
  ├─ 生成或更新 backlog
  ├─ 按风险、预算、并发、审批策略过滤任务
  ├─ 启动有限的 TaskWorkflow 子任务
  ├─ 收集结果、artifact、metrics
  └─ sleep 或 continue-as-new
```

不要做成：

```text
TaskWorkflow while True:
  反复扫描、反复执行、反复调用 LLM
```

也就是说：

- `ProjectAgentWorkflow` 负责长期存在、项目级调度和治理。
- `TaskWorkflow` 负责单个明确任务的有限执行。
- `LangGraph` 负责单个任务内部的有限智能推理和执行，不负责无限循环。

这个拆分可以保证：

- 单任务输入输出清晰。
- Temporal retry / cancel / audit 更容易处理。
- 项目级 backlog、预算、并发、审批可以集中治理。
- 长期运行不等于一直消耗 CPU / LLM 资源，而是事件驱动和定时唤醒。

## 2. 当前实现状态

### 2.1 已具备的基础

当前代码中已经有有限任务执行器：

- `app/temporal_app/workflows.py` 中的 `TaskWorkflow`。
- `TaskWorkflow.run(task_id)` 当前流程是：
  - `mark_task_running`
  - `plan_task_execution`
  - 普通模式执行 `run_task_graph`
  - pipeline 模式执行多个 `run_task_graph_for_workflow_run`
  - `finalize_task` / `finalize_pipeline_task`
  - 异常时 `mark_task_failed`

因此，当前系统已经适合作为 `ProjectAgentWorkflow` 的子执行器基础。

此外，当前也已有一定的 artifact / event / node run 记录能力，例如：

- graph step started / completed / failed
- artifact created
- verify result
- workflow node run started / completed / failed

这些能力可以复用到长期运行系统中。

### 2.2 主要缺口

当前系统更接近“单任务执行器 MVP”，还不是完整的长期运行项目 agent。主要缺口包括：

1. 缺少 `project_agents` / `backlog_items` / `automation_rules` / `project_agent_runs` 等长期状态表。
2. 缺少项目级 scheduler / supervisor workflow。
3. 缺少事件去重、幂等键、调度 ledger。
4. 缺少 durable approval。
5. 缺少预算、并发、token / cost 控制。
6. 缺少 Temporal 与本地 SQLite 状态之间的 reconciliation。
7. 缺少长期 artifact / stdout / stderr / agent output 的体积限制和 retention 策略。
8. 缺少面向长期运行的 observability，例如活跃 project agent、队列长度、失败原因、预算消耗、审批等待、worker heartbeat 等。

## 3. 总体运行模型

推荐采用两层 workflow 模型：

```text
ProjectAgentWorkflow(project_id)
  ├─ durable supervisor
  ├─ 维护项目状态和自动化规则
  ├─ 接收 timer / signal / webhook
  ├─ 发现候选任务
  ├─ 创建或更新 backlog
  ├─ 进行风险、审批、预算、并发判断
  └─ start_child_workflow(TaskWorkflow, task_id)

TaskWorkflow(task_id)
  ├─ 有限执行一个明确任务
  ├─ 调用 LangGraph / activities
  ├─ 产出 artifacts / events / result
  └─ 结束
```

其中：

- Temporal 负责长期可靠编排：timer、signal、child workflow、retry、recovery、continue-as-new。
- LangGraph 负责有限智能执行：规划、实现、验证、产物生成。
- SQLite / 数据库负责记录长期状态：backlog、automation rule、approval、budget、artifact、workflow run。

## 4. 阶段性落地方案

## Phase 1：稳住有限任务执行器，建立 backlog 驱动 MVP

### 目标

先不要直接开启自治 agent。第一阶段的目标是把现有有限 `TaskWorkflow` 变成可以被 backlog / scheduler 稳定喂任务的执行器。

### 范围

- 保持 `TaskWorkflow` 有限执行。
- 引入最小 backlog。
- 引入最小 scheduler。
- 只支持 manual mode：用户明确创建的任务或显式配置的扫描任务。

### 需要实现

新增核心表：

- `backlog_items`
- `scheduled_jobs` 或 `project_automation_rules`
- `scheduler_firings` / `automation_rule_runs`
- task source / workflow run 关联字段

`backlog_items` 至少包含：

- `id`
- `project_id`
- `title`
- `description`
- `source_type`
- `source_id`
- `status`
- `priority`
- `risk_level`
- `created_at`
- `claimed_at`
- `task_id`
- `workflow_id`
- `result_summary`

需要设计幂等键：

- `source_type`
- `source_id`
- `rule_id`
- `window_start`

scheduler 的最小职责：

1. 扫描 pending backlog。
2. 原子 claim 一个 item。
3. 创建有限 Task。
4. 启动当前 `TaskWorkflow`。
5. 记录 task / workflow ID。
6. 完成后回写 backlog 状态。

### 验证门槛

- 同一个 backlog item 不会被重复启动。
- 同一个 schedule window 不会重复创建 task。
- 没有 backlog 时不调用 LLM。
- `TaskWorkflow` 仍然执行一次后退出。
- SQLite / Temporal / worker readiness 正常。

### 退出标准

- 能从 backlog item 端到端跑完一个 `TaskWorkflow`。
- 能看到 backlog → task → workflow → artifacts → result 的完整链路。
- scheduler 可以重复触发但不会重复创建同一任务。
- 不启用 autonomous mode。

### 主要风险

- 如果 scheduler 创建逻辑不幂等，重复 timer 或重启会制造重复任务。
- 如果 claim 不是原子操作，并发 scheduler / worker 可能重复消费 backlog item。
- 如果先启动 Temporal 再写本地 metadata，SQLite 写失败可能产生 orphaned running workflow。

## Phase 2：补齐长期运行所需的恢复、幂等和故障隔离

### 目标

在真正引入 `ProjectAgentWorkflow` 前，先保证系统重启、重复事件、Temporal retry、活动副作用不会导致重复执行或状态损坏。

### 背景

当前 `TaskWorkflow` 中的 graph activity 粒度相对较粗。Temporal activity retry 可能重跑内部逻辑。如果内部包含 agent 调用、命令执行、文件写入、artifact 写入，就必须有外部幂等保护。

### 需要实现

#### 1. 启动协议改造

推荐采用 queued run / outbox 模式：

1. 先写本地 queued run / outbox。
2. 再启动 Temporal workflow。
3. 再回写 Temporal workflow ID。
4. 如果中间失败，用 reconciler 修复。

#### 2. 启动恢复 reconciler

reconciler 需要：

- 扫描 `QUEUED` / `RUNNING` 本地记录。
- 查询 Temporal 实际状态。
- 修复 orphaned / stale / missing workflow 状态。

#### 3. 副作用幂等

每个 side-effect node 使用稳定 key：

- `workflow_run_id`
- `node_id`
- `attempt`
- `side_effect_type`

记录状态：

- `started`
- `completed`
- `failed`
- `external_ref`

activity retry 时，如果该 side effect 已经 `completed`，则不重复执行外部动作。

#### 4. backlog claim 原子化

可采用：

- 唯一约束
- 事务
- lease
- compare-and-set style update

目标是避免多个 scheduler / worker 同时 claim 同一个 backlog item。

#### 5. 失败状态分层

不要只使用一个 `FAILED` 状态。建议增加：

- `RETRY_LATER`
- `NEEDS_HUMAN`
- `WAITING_FOR_APPROVAL`
- `DEAD_LETTER`
- `CANCELLED`

#### 6. artifact / output 体积控制

长期运行会不断产生 stdout、stderr、diff、agent output、review 等内容，需要：

- stdout / stderr 截断。
- 大 artifact 外置存储。
- SQLite 只存摘要、元信息、引用。
- 设置 retention policy。

### 验证门槛

- 模拟“Temporal 已启动但本地 DB 写失败”，系统能恢复。
- activity retry 不重复执行已完成的命令、文件写入或 agent 调用。
- 并发 scheduler 不会 claim 同一个 backlog item。
- 大输出不会撑爆 SQLite 或 API response。
- 连续失败任务能进入 cooldown 或 dead-letter。

### 退出标准

- 有明确的 queued / running / orphaned / stale / retry-later / dead-letter 恢复路径。
- side-effect 节点有幂等记录。
- scheduler firing 可审计、可去重。
- 长期运行的数据增长有上限。

### 主要风险

- 只在 workflow node run 层记录状态，不足以保护外部副作用。
- SQLite 在多 worker / 多 scheduler 场景下可能出现锁竞争或竞态。
- 粗粒度 graph activity 会降低 Temporal 对内部节点进度和 retry 的可见性。
- 过度截断会影响排障，需要配合结构化摘要或外部 artifact 存储。

## Phase 3：引入真正的 ProjectAgentWorkflow，但默认 assisted mode

### 目标

实现长期存在的 `ProjectAgentWorkflow(project_id)`，但先不要让它完全自治。它先负责观察、发现、提议、排队、调度已批准或低风险任务。

### 新增核心表

#### `project_agents`

建议字段：

- `id`
- `project_id`
- `mode`
- `enabled`
- `max_concurrent_tasks`
- `daily_budget`
- `next_wakeup_at`
- `last_observed_at`
- `state`

#### `automation_rules`

建议字段：

- `id`
- `project_id`
- `source_type`
- `schedule`
- `mode`
- `risk_policy`
- `enabled`

#### `project_agent_runs` / `observation_runs`

记录每次 wakeup / observation：

- 输入事件
- 发现项
- 去重结果
- 风险过滤结果
- 创建的 backlog items
- 启动的 child workflows
- 预算和策略决策

#### `project_memory` / `project_state`

可记录：

- 项目摘要
- 最近失败
- 最近变更
- 已知 TODO
- CI 状态
- 需要注意的约束

#### `budget_usage`

按 project / day / model / backend 维度记录：

- token
- cost
- runtime
- task count

### ProjectAgentWorkflow 主循环

推荐逻辑：

```python
while enabled:
    wait for timer/signal/webhook/backlog_event

    observe project state

    discover candidate work

    deduplicate candidates

    rank and filter by:
      - priority
      - risk
      - approval policy
      - concurrency
      - budget
      - source rule

    for allowed candidate:
        create or update backlog item

    for approved/runnable backlog item:
        start child TaskWorkflow

    collect child results

    update project state, memory, metrics

    continue-as-new if history is large
```

注意：Temporal workflow 内部不能做非确定性外部调用，观察、扫描、LLM 分析等应放在 activity 中。

### Trigger 启用顺序

建议按风险递增逐步启用：

1. 用户手动 backlog。
2. 定时 code-health scan。
3. TODO / FIXME scan。
4. issue import。
5. CI failure import。
6. dependency / security scan。
7. monitoring / incident feedback。

### 验证门槛

- `ProjectAgentWorkflow` 能从 timer 唤醒。
- `ProjectAgentWorkflow` 能从 signal / webhook 唤醒。
- 没有任务时能 sleep，不 busy loop。
- 发现候选任务后默认生成 backlog proposal，而不是直接改代码。
- child `TaskWorkflow` 成功 / 失败 / 取消后能回写 project agent state。
- continue-as-new 不丢状态。

### 退出标准

- 一个项目可以长期运行 `ProjectAgentWorkflow`。
- worker 重启后能恢复。
- `ProjectAgentWorkflow` 能调度有限 `TaskWorkflow` 子任务。
- assisted mode 是默认模式。
- 高风险任务不会自动执行。

### 主要风险

- `ProjectAgentWorkflow` 是主要实现跃迁，不能一次性混入 autonomous 能力。
- signal / webhook 可能重复投递，需要 source ID 和时间窗口去重。
- continue-as-new 时如果状态没有显式持久化或传递，容易丢失 pending approval / active child / next wakeup。
- project memory 如果没有来源引用和时间戳，可能变成过期或误导性上下文。

## Phase 4：加上审批、预算、并发和可观测性控制

### 目标

让长期运行系统从“能跑”变成“可控、可审计、可运营”。

### 审批模型

不要把 approval 做成普通失败，也不要只在内存里等用户确认。

建议引入：

- `approval_requests`
- `WAITING_FOR_APPROVAL` 状态
- Temporal signal / update handler
- approval timeout
- approval audit log

`approval_requests` 建议包含：

- `project_id`
- `task_id`
- `workflow_id`
- `risk_reason`
- `diff_summary`
- `commands_to_run`
- `files_to_modify`
- `requested_by`
- `approved_by`
- `decision`
- `decided_at`

### 默认必须审批的类别

建议默认保守，下列类别必须审批：

- 数据库 migration
- auth / permission / payment
- deployment / production release
- destructive command
- 删除大量文件
- 依赖大版本升级
- breaking API change
- 跨模块大重构
- 修改 CI/CD、secret、infra 配置
- 自动 merge

### 预算控制

预算检查必须发生在昂贵动作启动前，而不是 LLM 调用结束后。

预算维度：

- per project daily token budget
- per project daily task count
- per task max tokens
- per task max runtime
- per model / backend budget
- max concurrent child workflows

### Usage 记录

对 Anthropic SDK 路径，建议记录：

- `model`
- `effort`
- `max_tokens`
- `input_tokens`
- `output_tokens`
- `cache_creation_tokens`
- `cache_read_tokens`
- `stop_reason`
- `request_id`
- `latency`

对本地 CLI backend，建议记录：

- command
- timeout
- wall time
- exit code
- stdout / stderr size
- 如果能解析，也记录 token usage。

### Observability

至少提供这些视图或 API：

- active project agents
- next wakeup time
- active child workflows
- queued / running / failed backlog
- schedule lag
- oldest backlog age
- approval wait time
- worker heartbeat age
- token / cost spend
- dead-letter count
- top failure reasons

### 验证门槛

- 高风险任务进入 `WAITING_FOR_APPROVAL`，审批 signal 后恢复。
- 并发限制能阻止超过 `max_concurrent_tasks`。
- 达到预算后不再启动昂贵 agent 节点。
- operators 能看见 stuck workflow、schedule lag、预算耗尽、审批等待。

### 退出标准

- 长期运行不再是黑盒。
- 每个任务为什么被执行、为什么被拒绝、花了多少、谁批准，都能追踪。
- 重复失败能进入 cooldown / dead-letter / needs-human。
- `ProjectAgentWorkflow` 不能绕过策略直接执行高风险动作。

### 主要风险

- 非 durable approval 可能在恢复后丢失决策状态。
- 不同 backend 的 usage 字段可用性不同，本地 CLI backend 可能只能可靠提供 wall time / timeout / exit code。
- 预算如果只在调用后记录，不能阻止超支。
- autonomous policy 过宽会导致高风险动作绕过人工审查。

## Phase 5：Autonomous readiness / shadow mode

### 目标

在 assisted mode 稳定后，先不要直接开启真实自动执行，而是先让自治策略系统以 shadow mode 运行。

这一阶段的目标是让系统能够回答：

```text
如果允许 autonomous，这个候选任务会不会被自动执行？为什么？
```

Phase 5 只做策略评估、风险分类、decision trace 和风暴控制，不自动改代码、不自动开 PR。

### 范围

每条 automation rule 可以设置：

```text
propose-only
approval-required
shadow-auto-run
disabled
```

其中 `shadow-auto-run` 只记录 “would have run” 决策，不启动真实执行链路。

需要实现或强化：

- low-risk classifier
- sensitive path denylist
- command allowlist
- diff / file / dependency / ownership 风险判断
- backlog storm 控制
- cooldown
- daily auto candidate cap
- project agent pause
- rule pause
- policy decision trace
- would-run 记录

### Phase 5 不做

- 不自动创建 branch。
- 不自动修改代码。
- 不自动运行高成本 agent 执行链。
- 不自动创建 PR。
- 不自动 merge。

### Low-risk classifier

低风险判断至少考虑：

- source type
- touched files
- diff size
- command allowlist
- dependency category
- test coverage
- ownership
- historical failure rate
- sensitive path denylist
- rule scope
- recent failure / cooldown state

### 决策记录

建议新增或强化 `automation_decisions` 记录，用于审计 shadow mode 和后续真实自治执行。

建议字段：

- `id`
- `project_id`
- `rule_id`
- `backlog_item_id`
- `candidate_id`
- `mode`
- `decision`
- `would_run`
- `risk_level`
- `risk_reasons`
- `matched_allowlist`
- `matched_denylist`
- `budget_snapshot`
- `concurrency_snapshot`
- `created_at`

### 验证门槛

- 低风险样例会被判定为 `would_auto_run=true`。
- 高风险样例稳定进入 `approval-required` 或 blocked。
- sensitive paths 命中后不会被判定为自动执行。
- 重复 TODO / CI failure / recurring scan 不会制造 backlog storm。
- 达到预算、并发、daily cap 后，decision 变成 blocked / delayed。
- operator 可以暂停 project agent 或某条 rule。
- 每个 decision 都有 trace，能解释为什么会或不会自动执行。

### 退出标准

- 连续 shadow 运行一段时间，无明显高风险误判。
- 高风险任务没有被判定为可自动执行。
- classifier / policy decision 的误报和漏报可观察。
- backlog storm 控制有效。
- operator 能审计每个 would-run 决策。

### 主要风险

- 低风险分类本身是一个需要验证的系统，不能和真实自动执行混在同一阶段交付。
- sensitive path denylist 如果不完整，可能把敏感区域的小改动误判为低风险。
- recurring scans 和 monitoring feedback 如果没有强去重、优先级和 cooldown，会制造 backlog 噪声。
- shadow mode 如果缺少真实 trace，后续开启 auto-run-to-PR 时仍然无法解释决策。

## Phase 6：受限 auto-run-to-PR

### 目标

在 Phase 5 的 policy / classifier / controls 经 shadow mode 验证后，只对明确低风险任务开启真实自动执行。

Phase 6 允许自动开 branch、执行有限任务、运行允许的验证命令并创建 PR，但仍然禁止自动 merge。

### 自治范围建议

第一批允许范围应保持很窄：

- 文档修正
- 小型测试补充
- lint / format 修复
- 明确 isolated 的 bugfix
- 非敏感区域的小型重构
- 生成 PR，不自动 merge

默认禁止：

- 自动 merge
- 生产发布
- DB migration
- auth / payment 修改
- 大范围重构
- 删除数据
- 修改 secret / infra / CI/CD 敏感配置
- 未审批的依赖大版本升级

### 执行模式

Phase 6 才引入真实执行模式：

```text
auto-run-to-pr
```

即允许自动开 branch / PR，但不自动合并。

### 必须具备的执行保护

- 每个 autonomous task 使用独立 branch。
- PR title / body 标明 autonomous source、policy decision 和 trace。
- 限制 max changed files。
- 限制 max diff lines。
- 使用 command allowlist。
- 使用 test command allowlist。
- 限制 max runtime。
- 限制 max tokens / cost。
- 限制 max auto PR per day。
- failing CI 后进入 cooldown。
- reviewer 必须人工 review。
- no auto merge。
- kill switch / pause rule / pause project agent。

### 验证门槛

- 低风险任务能自动生成 PR。
- 高风险样例仍然进入 approval，不会自动执行。
- 不超过预算、不超过并发、不超过 daily cap。
- 重复 CI failure / TODO scan 不会制造 backlog storm 或 PR storm。
- CI failure 不会无限重试。
- operator 能暂停 project agent 或某条 rule。

### 退出标准

- 连续试运行一段时间无重复任务风暴。
- 无预算超支。
- 无高风险自动执行。
- 自动 PR 数量可控，没有显著增加 review 噪声。
- 每个 autonomous PR 都有完整 trace：
  - source
  - policy decision
  - risk reasons
  - child workflow ID
  - branch
  - artifacts
  - tests
  - usage
  - final status

### 主要风险

- 低风险分类可能误判，尤其是 auth、payment、migration、deployment 配置等敏感区域的小改动。
- 自治任务可能快速消耗预算。
- 自动创建大量 PR 可能增加 review 负担而不是提升交付效率。
- 如果 auto-run-to-PR 没有 daily cap / cooldown / kill switch，失败任务可能形成 PR storm。

## 5. 推荐实施优先级

建议按以下顺序落地：

1. 保持 `TaskWorkflow` 的有限边界。
2. 新增 backlog / automation rule / scheduler ledger。
3. 实现幂等、reconciliation、atomic claim。
4. 实现 `ProjectAgentWorkflow` assisted mode。
5. 实现 durable approval、budget、concurrency、observability。
6. 先开启 autonomous readiness / shadow mode，只评估和记录 would-run 决策。
7. 最后开启受限 auto-run-to-PR。

对应优先级：

```text
finite TaskWorkflow
  → backlog-driven scheduler
  → idempotency / recovery
  → ProjectAgentWorkflow assisted mode
  → approval / budget / observability
  → autonomous readiness / shadow mode
  → constrained auto-run-to-PR
```

## 6. 最小可行版本 MVP

推荐 MVP 范围：

```text
MVP = backlog_items
    + automation_rules
    + scheduler_firings
    + ProjectAgentWorkflow timer wakeup
    + create backlog proposal
    + manual approval
    + start child TaskWorkflow
    + record result
    + continue-as-new
```

MVP 不应包含：

- 自动 merge
- 自动 deploy
- 高风险自动执行
- 无限循环 TaskWorkflow
- 无预算 LLM 调用
- 无审批 destructive command

## 7. 关键设计原则

### 7.1 长期运行不等于一直执行

系统应该是 event-driven / timer-driven。

没事时 sleep，有事时启动有限子 workflow。

### 7.2 ProjectAgentWorkflow 负责项目级决策

包括：

- 观察
- backlog
- 优先级
- 风险
- 预算
- 并发
- 审批
- 子任务调度

### 7.3 TaskWorkflow 负责单任务执行

要求：

- 输入明确
- 输出明确
- 生命周期有限
- 容易 retry / cancel / audit

### 7.4 LangGraph 负责有限智能执行

不要把 LangGraph 做成长跑 loop。它应在 Temporal activity 或 child task 内完成一个 bounded reasoning / execution graph。

### 7.5 自治能力最后开启

推荐模式演进：

```text
manual
  → assisted
  → policy-evaluated shadow autonomy
  → constrained auto-run-to-PR
```

不要跳过 assisted 直接进入 autonomous。

## 8. 建议下一步 PR 拆分

如果马上进入实现，建议先从 Phase 1 拆成以下 PR：

1. 新增 backlog / automation rule / scheduler firing schema。
2. 新增 repository 方法：create / claim / complete / fail backlog item。
3. 新增 scheduler service：扫描 backlog 并启动现有 `TaskWorkflow`。
4. 新增 API：创建 backlog、查看 backlog、手动触发 scheduler。
5. 加测试：去重、并发 claim、重复 schedule window、不重复启动 workflow。

这样可以在不破坏现有 `TaskWorkflow` 的情况下，把系统从“单任务执行器”推进到“可被长期 supervisor 驱动的项目任务系统”。

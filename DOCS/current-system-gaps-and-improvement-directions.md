# 当前系统欠缺与改进方向分析

日期：2026-07-27

## 总体判断

当前系统的“规划、物化、并行调度”骨架已经较强，但还欠“可控、可解释、可恢复、可生产化”的闭环。

因此，接下来不宜继续盲目加功能，而应把以下主链路打磨稳定：

```text
WorkItem → Plan → Task DAG → Execution Run → Resource Lock → Retry/Cancel/Observe
```

当前仓库已经从最初的 long-running task MVP 演进成一个：

> 需求规划 + WorkItem 拆分 + Task DAG 物化 + 并行执行调度 + 可观测诊断系统。

已有的关键能力包括：

- 需求规划与执行计划编译：`requirement_planning/core/execution_plan_compiler.py`
- 并行优化与 lightweight contract transform：`requirement_planning/core/parallelization_optimizer.py`
- materialized DAG ready-task scheduler：`app/services/materialized_dag_scheduler.py`
- 批量启动 execution run / continuation：`app/services/execution_run_continuation.py`
- WorkItem plan execution API：`app/api/routes.py`
- 资源锁、human gate、spec freeze、capacity 约束等运行时保护

这说明系统已经具备“安全并行任务编排”的雏形。

---

## 主要欠缺

### 1. 产品定义和文档已经落后于代码

这是最先要补的。

例如 `requirement_planning/README.md` 仍像是早期 Phase 00 说明，但实际已经有完整 planning core、agent runtime、execution compiler、parallel optimizer。

现在 `DOCS/tasks` 中也混合了：

- 已完成设计
- 部分实现方案
- 后续计划
- 实验性方向

缺少统一状态标识。

#### 改进方向

- 更新 README，明确当前系统不是简单 Task Manager，而是 WorkItem execution orchestrator。
- 给 `DOCS/tasks` 增加状态：`planned / implemented / partial / obsolete / superseded`。
- 写一份当前架构总览，解释 WorkItem、Plan、Materialized Task、Execution Run、Resource Lock、Temporal Workflow 的关系。

---

### 2. Execution Run 还缺少完整控制面

现在已经能创建 execution run，并且只启动 ready tasks，blocked tasks 保持 `CREATED`，这个方向是对的。

但用户还不能非常清楚地看到：

- 当前 run 启动了哪些 task？
- 哪些 task 被依赖阻塞？
- 哪些被资源锁阻塞？
- 哪些被 capacity 阻塞？
- 哪些需要 human gate？
- 哪些已经失败？
- 系统会不会自动继续？
- 用户此刻能做什么？

#### 改进方向

优先把 Execution Run 做成一等资源。

建议补：

- `GET /execution-runs/{id}`
- `GET /execution-runs/{id}/timeline`
- `POST /execution-runs/{id}/continue`
- `POST /execution-runs/{id}/cancel`
- `POST /execution-runs/{id}/retry-failed`
- blocked reason 持久化
- scheduler decision event 持久化

目标是让用户能回答一句话：

> 这个 WorkItem 现在卡在哪里，为什么卡住，下一步谁来做？

---

### 3. Resource Lock 机制有了，但还缺治理和解释

资源锁现在已经是并行安全的核心，但它仍偏底层。

当前风险是：系统能用 resource lock 防冲突，但用户不容易理解“谁锁住了谁”。

#### 改进方向

把 Resource Lock 从底层机制升级为控制面能力。

建议补：

- active locks API
- task blockers API
- lock timeline
- stale lock / expiring lock 查询
- lock conflict explanation
- resource key 类型化：
  - path
  - module
  - manifest
  - project
  - capability
  - integration
- human gate 持锁策略显式化

尤其要解释：

> task A 不能启动，是因为它请求的资源 X 被 task B 以 exclusive 模式持有，预计何时释放。

---

### 4. 失败、取消、重试、恢复语义还不够产品化

代码里已经有局部能力：

- task cancel
- materialized failed task retry
- workflow start outbox
- reconciler
- Temporal already-started 恢复
- resource lock TTL / heartbeat

但整体状态机还不够清晰。

现在需要明确：

- retry 是 retry 同一个 task，还是 clone task？
- execution run cancel 后是否允许 retry subset？
- child task failed 后 parent run 是 failed、partial_failed，还是 waiting_user_action？
- Temporal 启动成功但 DB ack 失败如何恢复？
- DB queued 但 Temporal 未启动如何恢复？
- worker crash 后谁恢复 lock 和 continuation？

#### 改进方向

建立统一恢复协议。

建议先写状态机文档，然后让代码和测试对齐：

- Task state machine
- WorkflowRun state machine
- ExecutionRun state machine
- ResourceLock state machine
- Backlog / Outbox state machine

并补恢复测试：

- outbox pending 后重启
- duplicate continuation 不重复启动
- active lock holder terminal 后释放
- partial batch start 后继续执行
- cancel 后不会误启动 downstream

---

### 5. 并行计划生成还需要前移到 planner

当前 `maximize_safe` 已经能通过 optimizer 改写部分线性链，但如果输入 plan 本身已经强线性化，后面很难救回来。

也就是说，现在并行能力主要在：

- compiler
- optimizer
- scheduler

但还不够前置到：

- planning prompt
- rule generator
- WorkPackage schema
- ownership metadata

#### 改进方向

让 planner 默认生成 parallel-friendly plan。

建议增强：

- contract-first planning
- 多个 implementation package 默认 sibling parallel
- integration / final verification 作为 hard gate
- ownedPaths / readOnlyPaths / mustNotModify 强 schema
- manifest / lockfile ownership 精准化
- high-risk package 保留 hard dependency
- low-risk implementation chain 可 soft_order

目标是让计划源头就天然长这样：

```text
Contract
  ├─ Backend implementation
  ├─ Frontend implementation
  ├─ Tests implementation
  └─ Docs update
Integration
Final verification
```

而不是：

```text
Step 1 -> Step 2 -> Step 3 -> Step 4 -> Step 5
```

---

### 6. UI/API 仍是 prototype，不适合继续承载复杂流程

`app/api/routes.py` 已经非常大，inline UI 也承载了越来越多功能。

现在系统功能已经包含：

- WorkItem
- Plan
- materialization
- execution run
- resource locks
- human gates
- parallel diagnostics
- retry/cancel
- integration arbiter
- project agent

继续堆在单个 routes 和 inline JS 里会越来越难维护。

#### 改进方向

从 prototype UI 变成操作控制台。

建议 API 拆模块：

- projects
- tasks
- work_items
- plans
- executions
- resource_locks
- human_gates
- integrations
- health

UI 按用户流程重组：

1. 创建 WorkItem
2. 生成计划
3. 审核计划
4. 预览并行 DAG
5. 启动 execution run
6. 查看 blockers
7. 处理 human gate
8. retry / cancel / continue
9. 查看 integration result / delivery report

---

### 7. LangGraph 执行仍偏 stub，自动交付闭环未完成

`app/graph/task_graph.py` 附近的 explore / plan / verify 等阶段仍有 stub 色彩。

所以当前系统更准确地说是：

> 规划与调度系统已经较强，但真实自动开发执行器还不完整。

如果目标是自动完成代码任务，还需要补真实节点：

- real explore
- real plan
- real implement
- real verify
- repair loop
- delivery summary
- artifact validation

但不建议现在马上把重点放在这里。

更合理的顺序是：

1. 先把调度、锁、恢复、观测做好。
2. 再替换真实 agent 执行节点。

否则上层 agent 越智能，底层状态越难 debug。

---

### 8. 持久化和仓储层已经接近拆分临界点

`app/db/repository.py` 现在承担了太多职责：

- DAO
- row mapping
- domain state transition
- scheduler query
- lock operation
- execution run operation
- approval operation
- integration operation

短期能跑，但长期会成为复杂度瓶颈。

#### 改进方向

按领域拆 repository / service。

建议逐步拆出：

- `TaskRepository`
- `WorkItemRepository`
- `PlanRepository`
- `ExecutionRunRepository`
- `ResourceLockRepository`
- `WorkflowRunRepository`
- `ApprovalRepository`
- `IntegrationRepository`

并保留 facade 兼容现有调用，避免一次性大迁移。

---

### 9. 生产化能力还缺很多

如果目标只是本地个人工具，当前 SQLite + prototype UI 可以继续。

如果目标是团队或生产系统，还缺：

- 认证
- 权限
- 多用户隔离
- 审计日志
- 项目级权限边界
- 租户隔离
- 数据保留策略
- Postgres 迁移准备
- CI E2E
- UI 自动化测试
- 真 Temporal worker 环境 smoke test

---

## 建议改进路线

### 第一阶段：Execution Run Explainability

目标：让用户清楚知道“为什么跑 / 为什么不跑 / 下一步是什么”。

交付：

- execution run detail API
- execution timeline
- blocked reason 持久化
- scheduler decision events
- WorkItem overview 显示 next action
- dry-run 与真实 run 的解释一致

这是最值得优先做的，因为它直接提升可用性。

---

### 第二阶段：Resource Lock Control Plane

目标：资源锁不只是防冲突，还要能被用户理解和治理。

交付：

- active locks API
- task blocker API
- stale lock visibility
- lock conflict explanation
- lock timeline
- human gate lock strategy 配置
- 并发锁获取测试

---

### 第三阶段：Retry / Cancel / Recovery Protocol

目标：系统失败后能稳定恢复，而不是靠人工猜状态。

交付：

- task retry/cancel 语义统一
- execution run cancel / retry failed subset
- outbox recovery tests
- duplicate continuation tests
- Temporal already-started recovery tests
- lock holder crash recovery tests

---

### 第四阶段：Parallel-Friendly Planning

目标：从源头生成更适合并行的计划，而不是事后优化线性链。

交付：

- planning prompt 调整
- rule generator 调整
- owned/read-only path schema
- manifest/lockfile ownership normalization
- realistic fixture 验证 `maxWaveSize > 1`
- UI 显示 before/after wave graph

---

### 第五阶段：UI/API 控制台化

目标：从后端能力验证变成真实可操作产品。

交付：

- routes 拆模块
- static UI 或轻量前端工程
- WorkItem execution dashboard
- Plan DAG 可视化
- blockers panel
- locks panel
- retry/cancel/continue 操作入口

---

### 第六阶段：真实 Agent 执行闭环

目标：从调度平台演进成自动交付系统。

交付：

- real explore
- real implement
- real verify
- repair loop
- integration arbiter 强化
- delivery report
- agent backend profile / sandbox / budget / approval

---

## 最重要的方向总结

如果只选一个方向，建议：

> 把 WorkItem Execution Run 做成稳定、可解释、可恢复的主控制面。

因为它是所有核心能力的交汇点：

- DAG 依赖
- 并行调度
- resource lock
- human gate
- retry/cancel
- Temporal workflow
- UI 可观测
- 用户操作路径

等这个控制面稳定后，再继续加强 planner 并行度、真实 agent 执行和生产化能力，会稳得多。

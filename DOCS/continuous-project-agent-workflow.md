# Continuous project agent workflow

本文档记录“如何让系统持续不停工作”的架构分析。

前置讨论中的三段式 workflow：

```text
需求理解 / 任务拆分
  ↓
开发实现 / 自测
  ↓
集成合并 / 最终验证
```

本质上仍然是任务型 workflow。它需要一个明确 Task 输入，运行完成后就结束。因此，如果目标是让系统持续运行、主动发现任务并持续推进项目，就需要在三段式 TaskWorkflow 外面再增加一层长期运行的项目级 Agent / Supervisor。

## 核心结论

三段式 workflow 解决的是：

```text
一个具体需求如何从输入到交付
```

但持续工作系统要解决的是：

```text
没有用户持续输入时，系统如何自己发现和推进工作
```

因此推荐架构是：

```text
ProjectAgentWorkflow / SupervisorWorkflow    长期运行
  ↓
发现、创建、调度 Task
  ↓
TaskWorkflow                                 有限运行
  ↓
单个需求的三段式开发流程
```

一句话总结：

```text
不要让三段式 workflow 一直 running；
要让 ProjectAgentWorkflow 一直 running，
由它不断生成和调度三段式 TaskWorkflow。
```

## 总体架构

推荐结构：

```text
ProjectAgentWorkflow              长期运行，项目级 Agent / Supervisor
  ↓
Backlog / Task Generator           自动发现或生成任务
  ↓
Task Queue                         待办任务队列
  ↓
TaskWorkflow                       单个任务的有限运行父 workflow
      └── Pipeline steps（可选）
          ├── Workflow A：需求理解 / 拆分
          ├── Workflow B：worktree 开发 / 自测
          └── Workflow C：集成合并 / 验证
  ↓
Result / Artifact / Learning       结果沉淀，更新项目状态
  ↓
ProjectAgentWorkflow 继续下一轮
```

也可以表示为：

```text
┌────────────────────────────────────────────┐
│          ProjectAgentWorkflow              │
│      长期运行 / 持续观察 / 持续调度          │
└────────────────────────────────────────────┘
        │
        ├── 发现 GitHub issue
        ├── 发现 TODO / FIXME
        ├── 发现失败测试
        ├── 定期做依赖更新
        ├── 定期做安全扫描
        ├── 定期做代码质量检查
        └── 接收用户新需求
        │
        ▼
┌────────────────────────────────────────────┐
│              Task Queue / Backlog          │
└────────────────────────────────────────────┘
        │
        ▼
┌────────────────────────────────────────────┐
│          TaskWorkflow 三段式                │
│  Understand → Implement → Integrate        │
└────────────────────────────────────────────┘
        │
        ▼
┌────────────────────────────────────────────┐
│     Artifact / Events / Summary / Metrics  │
└────────────────────────────────────────────┘
        │
        ▼
    回到 ProjectAgentWorkflow
```

## 不推荐把 TaskWorkflow 改成无限循环

不推荐：

```text
TaskWorkflow:
  while true:
    等待需求
    开发
    合并
```

推荐：

```text
ProjectAgentWorkflow:
  while project active:
    observe project
    decide next task
    create task
    run TaskWorkflow
    record result
    wait / sleep / receive signal
```

原因：

```text
- TaskWorkflow 应该是有限的，输入和输出明确
- ProjectAgentWorkflow 才应该长期运行
- 有限任务更容易恢复、审计、重试和取消
- 项目级 workflow 更适合管理 backlog、并发、预算和审批
```

## 持续工作系统的任务来源

如果系统不依赖用户每次输入，就需要主动发现任务。常见来源如下。

### 1. 用户输入型

当前已有模式：

```text
用户创建 Task
  ↓
TaskWorkflow 运行
```

这是被动模式。

### 2. Backlog 型

系统维护 backlog：

```text
backlog_items
  - title
  - description
  - source
  - priority
  - risk
  - status
```

ProjectAgent 持续从 backlog 中取任务：

```text
发现 pending backlog item
  ↓
创建 Task
  ↓
运行三段式 workflow
  ↓
更新 backlog 状态
```

### 3. GitHub / GitLab issue 型

ProjectAgent 定期或通过 webhook 读取：

```text
- GitHub issues
- GitLab issues
- Linear tickets
- Jira tickets
```

然后自动转换成 Task：

```text
新 issue
  ↓
分类
  ↓
风险判断
  ↓
生成 Task
  ↓
运行开发 workflow
```

### 4. CI / 测试失败型

系统监听 CI：

```text
main 分支测试失败
  ↓
自动创建 bugfix task
  ↓
Agent 分析失败日志
  ↓
创建 worktree 修复
  ↓
提交 PR
```

这类任务非常适合自动化。

### 5. 定期维护型

例如每天或每周执行：

```text
- 依赖更新
- 安全扫描
- lint 清理
- flaky test 检查
- 文档同步
- 死代码扫描
- TODO/FIXME 扫描
```

这类任务不需要用户每次输入。

### 6. 代码健康巡检型

ProjectAgent 定期扫描代码库：

```text
- 复杂函数
- 重复代码
- 缺失测试
- 高风险模块
- 老旧依赖
- 类型错误
- 安全风险
```

然后生成候选任务。

这类任务默认不应直接自动合并，更适合：

```text
自动发现 → 自动提案 → 用户确认 → 自动开发
```

### 7. 监控反馈型

线上系统可以通过监控触发：

```text
错误率升高
  ↓
创建 incident task
  ↓
Agent 分析日志
  ↓
定位可能代码区域
  ↓
提出修复或生成 PR
```

## 持续工作不等于一直消耗资源

“持续不停工作”不应该理解为 CPU 或 LLM 一直运行。

更合理的模式是：

```text
长期存活
  +
事件驱动
  +
定时唤醒
  +
有任务才执行
```

即：

```text
while true:
    等待事件或定时器
    观察项目状态
    如果有任务:
        执行任务
    如果没有任务:
        休眠
```

Temporal 非常适合这类长期流程，因为它支持：

```text
- 等待 signal
- 等待 timer
- 定期 schedule
- worker 重启后恢复
- continue-as-new 防止 workflow history 过长
```

## Temporal 与 LangGraph 的分工

### Temporal 负责外层常驻

```text
ProjectAgentWorkflow
  - 长期运行
  - 定时醒来
  - 接收用户 signal
  - 接收 webhook
  - 创建 TaskWorkflow
  - 等待 Child Workflow 完成
  - 控制并发
  - 控制预算
  - 失败重试
  - continue-as-new
```

### LangGraph 负责智能判断

```text
ProjectObservationGraph
  - 分析 backlog
  - 扫描 issue
  - 判断优先级
  - 生成候选任务

TaskImplementationGraph
  - 需求理解
  - 代码探索
  - 开发
  - 测试失败修复
  - review
```

不要让 LangGraph 自己无限运行。LangGraph 更适合作为 Temporal Activity 内的一次智能执行。

推荐结构：

```text
Temporal ProjectAgentWorkflow
  ↓
Activity: run_project_observation_graph()
  ↓
如果产生候选任务
  ↓
Child Workflow: TaskWorkflow(task_id)
  ↓
等待完成
  ↓
Temporal timer sleep
  ↓
下一轮
```

## 推荐的 ProjectAgentWorkflow 流程

```text
ProjectAgentWorkflow(project_id):

  初始化项目状态

  loop:
    1. 等待以下任一事件:
       - 用户新需求 signal
       - GitHub webhook
       - CI 失败事件
       - 定时器到期
       - backlog 有 pending item

    2. 运行项目观察:
       - 收集 issues
       - 检查 CI
       - 扫描 TODO
       - 检查依赖
       - 读取 backlog

    3. 生成候选任务:
       - bugfix
       - feature
       - refactor
       - docs
       - dependency update
       - security check

    4. 任务筛选:
       - 风险等级
       - 优先级
       - 是否需要人工确认
       - 是否允许自动执行
       - 当前并发数
       - token / 时间预算

    5. 创建 Task:
       - 绑定 workflow_id
       - 写入 task queue
       - 记录来源 artifact

    6. 启动 TaskWorkflow:
       - 需求理解
       - 开发实现
       - 验证
       - 提交 / PR / 等待合并

    7. 收集结果:
       - 成功
       - 失败
       - 需要人工
       - 被跳过

    8. 更新项目状态:
       - backlog
       - artifacts
       - metrics
       - next wakeup time

    9. continue-as-new 或 sleep
```

## 当前项目的落地路线

结合当前项目已有 Task、WorkflowDefinition、WorkflowRun、Artifact、Temporal TaskWorkflow 和 LangGraph TaskGraph，建议分三步演进。

### 第一阶段：增加定时调度器，自动创建 Task

先不引入复杂 ProjectAgentWorkflow，可以先做一个简单 Scheduler：

```text
每 N 分钟运行一次
  ↓
扫描 backlog / issue / TODO
  ↓
生成 Task
  ↓
调用现有 TaskWorkflow
```

数据上可以先加：

```text
scheduled_jobs
backlog_items
```

或者更简单：

```text
project_automation_rules
```

示例规则：

```text
- 每天 09:00 扫描依赖更新
- 每小时检查 CI 失败
- 每天扫描 TODO/FIXME
- 每周运行代码质量检查
```

这一步可以让系统从“只响应用户任务”变成“能够主动产生任务”。

### 第二阶段：ProjectAgentWorkflow

引入真正长期运行的项目级 workflow：

```text
ProjectAgentWorkflow(project_id)
```

它负责：

```text
- 定时醒来
- 接收 signal
- 创建 Task
- 启动 TaskWorkflow
- 等待结果
- 更新 backlog
```

此时系统变成：

```text
ProjectAgentWorkflow 长期 RUNNING
  ↓
TaskWorkflow 短期 RUNNING
```

### 第三阶段：自治策略和多任务并发

增加策略控制：

```text
autonomy_policy:
  max_concurrent_tasks: 2
  allow_auto_implement: true
  allow_auto_commit: true
  allow_auto_merge: false
  require_approval_for:
    - database_migration
    - auth
    - payment
    - destructive_change
  daily_budget:
    max_tasks: 5
    max_tokens: ...
    max_runtime_minutes: ...
```

这样系统可以持续工作，但不会失控。

## 需要新增的核心概念

### 1. Project Agent

```text
project_agents
  - id
  - project_id
  - status
  - mode
  - autonomy_policy
  - last_heartbeat_at
  - next_wakeup_at
```

模式可以是：

```text
manual       只处理用户任务
assisted     自动发现任务，但执行前确认
autonomous   自动发现并执行低风险任务
```

### 2. Backlog Item

```text
backlog_items
  - id
  - project_id
  - title
  - description
  - source
  - priority
  - risk
  - status
  - workflow_id
  - linked_task_id
```

来源可以是：

```text
user
github_issue
ci_failure
todo_scan
dependency_scan
security_scan
scheduled_rule
agent_suggestion
```

### 3. Automation Rule

```text
automation_rules
  - id
  - project_id
  - trigger_type
  - schedule
  - source
  - workflow_id
  - enabled
  - policy
```

例如：

```text
- 每日扫描依赖更新
- 每小时检查 CI 失败
- 每周运行安全扫描
- 每次 push 后检查测试失败
```

### 4. Project Memory / State

项目级 Agent 需要记住：

```text
- 最近做过什么
- 哪些任务失败了
- 哪些文件高风险
- 哪些任务需要用户确认
- 哪些建议被用户拒绝
- 当前项目目标
```

否则每次醒来都像新系统，无法积累项目上下文。

## 持续工作模式档位

建议不要只有开 / 关，而是至少三档。

### Mode 1: Manual

```text
只响应用户创建的 task
不主动扫描
不主动开发
```

适合默认安全模式。

### Mode 2: Assisted

```text
系统主动发现任务
生成 backlog / 建议
但执行前需要用户确认
```

适合大多数项目。

示例：

```text
发现 3 个可做任务：
1. 修复 CI 失败
2. 更新 lodash 依赖
3. 为 task list 增加缺失测试

请选择是否执行。
```

### Mode 3: Autonomous

```text
系统主动发现低风险任务
自动创建 task
自动开发
自动测试
自动 commit / PR
高风险动作仍需审批
```

适合成熟项目。

即使在自动模式，也建议默认：

```text
allow_auto_merge: false
```

也就是最多自动做到 PR 或 feature branch commit。

## 适合自动持续执行的任务

适合自动化：

```text
- 修复明确的测试失败
- 更新文档
- 增加缺失测试
- 修复 lint / typecheck
- 小范围依赖更新
- 代码格式化
- TODO/FIXME 提案
- CI 失败分析
- 重复代码检测
```

不建议全自动：

```text
- 数据库迁移
- 权限逻辑
- 支付逻辑
- 删除数据
- 大规模重构
- API breaking change
- 自动发布生产环境
```

这些应该进入审批。

## 最终推荐结构

```text
System
  ├── ProjectAgentWorkflow(project_id)          长期运行
  │     ├── observe_project_activity
  │     ├── generate_backlog_activity
  │     ├── prioritize_backlog_activity
  │     ├── create_task_activity
  │     ├── start_child_task_workflow
  │     ├── wait_for_task_result
  │     ├── update_project_state_activity
  │     └── sleep / continue-as-new
  │
  ├── TaskWorkflow(task_id)                     有限运行
  │     ├── requirement_breakdown
  │     ├── create_worktree
  │     ├── implement
  │     ├── verify
  │     ├── commit_or_pr
  │     └── deliver
  │
  ├── IntegrationWorkflow(optional)             有限运行
  │     ├── merge
  │     ├── conflict_resolution
  │     ├── post_merge_verify
  │     └── cleanup
  │
  └── ReleaseWorkflow(optional)                 有限运行
        ├── deploy
        ├── smoke_test
        ├── monitor
        └── rollback_if_needed
```

## 最小可行方案

当前项目可以从以下 MVP 开始：

```text
1. 保留现有 TaskWorkflow
2. 新增 one_sentence_to_product 复合 workflow
3. 新增 backlog_items 表
4. 新增 scheduler / project agent loop
5. scheduler 定期扫描 backlog
6. 若发现 pending item，则自动创建 Task 并启动 TaskWorkflow
7. TaskWorkflow 完成后更新 backlog item
```

MVP 可以先是：

```text
每 10 分钟:
  - 检查是否有 pending backlog item
  - 如果有，创建 task
  - 运行 one_sentence_to_product workflow
  - 完成后记录结果
```

然后逐步加入：

```text
- GitHub issue 导入
- CI 失败导入
- TODO/FIXME 扫描
- 自动优先级排序
- 自动审批策略
- 多任务并发
- ProjectAgentWorkflow 长期运行
```

## 设计结论

三段式 workflow 仍然需要 Task 输入才能运行，因此它本身不能让系统持续工作。

持续工作需要新增一层：

```text
ProjectAgentWorkflow / SupervisorWorkflow
```

它长期运行，负责：

```text
- 观察项目
- 发现任务
- 维护 backlog
- 创建 Task
- 启动三段式 TaskWorkflow
- 收集结果
- 更新项目状态
- 等待下一轮
```

最终分工应是：

```text
长期 Project Agent 负责“持续工作”
短期 Task Workflow 负责“完成单个任务”
LangGraph 负责“智能推理和实现”
Temporal 负责“长期可靠编排和等待”
Git worktree 负责“代码隔离”
CI / test runner 负责“确定性验证”
```

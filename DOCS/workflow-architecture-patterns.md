# Workflow architecture patterns for AI development systems

本文档记录除“三段式 workflow”之外，自动开发系统中常见的 workflow 形态，以及真实大工程里更典型的系统架构。

## 背景

前置讨论中的三段式流程是：

```text
1. 需求理解 / 任务拆分
2. 开发实现 / 自测
3. 集成合并 / 发布前验证
```

这个三段式很常见，可以看作传统软件工程中：

```text
需求分析 → 开发实现 → 集成验证
```

在 AI 编程 Agent 系统中的压缩表达。

但真实大工程通常不会只有三段，而是会演化为分层、分级、可暂停、可回滚、可审计的工程交付系统。

## 常见 workflow 形态

### 1. 两段式：Plan → Execute

最简单的形态：

```text
计划
  ↓
执行
```

适合：

```text
- 修改文案
- 修复明显 bug
- 调整配置
- 单文件小改动
```

优点是快，缺点是缺少独立验证和集成阶段。

在 Agent 系统中通常表现为：

```text
理解需求 + 制定计划
  ↓
实现 + 测试 + 总结
```

适合 MVP 或低风险小任务。

### 2. 三段式：Understand → Implement → Integrate

也就是当前讨论的默认模型：

```text
需求理解 / 拆分
  ↓
开发实现 / 自测
  ↓
集成合并 / 最终验证
```

适合：

```text
- 单个 feature
- 单个 bugfix
- 中等复杂需求
- 一个 repo 内完成的改动
```

这是当前项目最适合优先落地的形态。

### 3. 四段式：Spec → Plan → Build → Verify

比三段式更强调“需求规格”和“技术计划”的分离：

```text
Spec: 明确需求与验收标准
  ↓
Plan: 设计实现方案
  ↓
Build: 编码实现
  ↓
Verify: 测试验证
```

适合：

```text
- 复杂筛选功能
- 模块级重构
- API + 前端页面联动
- 中等复杂度产品需求
```

其中：

```text
Spec 更偏产品定义
Plan 更偏技术设计
```

### 4. 五段式：Triage → Spec → Implement → Review → Merge

更接近真实团队开发流程：

```text
Triage: 判断需求类型、风险、优先级
  ↓
Spec: 形成需求说明和验收标准
  ↓
Implement: 开发实现
  ↓
Review: 代码审查 / 安全审查 / 测试审查
  ↓
Merge: 合并与最终验证
```

适合：

```text
- 多人项目
- 质量要求高的代码库
- 需要审查和审批的需求
- 可能影响线上行为的改动
```

在 Agent 系统中，这个模型很实用，因为 review 可以独立出来，由专用 Agent 或人工执行。

### 5. 七段式：真实软件交付流水线

更完整的工程交付流程通常是：

```text
1. Intake       接收需求
2. Triage       分流和风险判断
3. Spec         需求规格化
4. Design       技术设计
5. Implement    开发实现
6. Verify       测试验证
7. Integrate    合并 / 发布前集成
```

如果是生产系统，还会继续：

```text
8. Release      发布
9. Monitor      监控
10. Rollback    必要时回滚
11. Postmortem  复盘
```

这是更接近真实大工程的形态。

### 6. 迭代式：Plan → Act → Observe → Repair Loop

AI Agent 系统中特别常见的是循环模型：

```text
计划
  ↓
执行
  ↓
观察结果
  ↓
如果失败，修复
  ↓
再次验证
```

例如自动开发中的典型循环：

```text
实现功能
  ↓
运行测试
  ↓
测试失败
  ↓
分析失败原因
  ↓
修复
  ↓
再次测试
```

可以表示为：

```text
Implement
  ↓
Verify
  ↓
Repair
  └── 回到 Verify
```

这个循环很重要，因为自动实现第一次通常不一定完整或正确。

### 7. DAG 式 workflow

真实系统里很多流程不是线性的，而是 DAG：

```text
          ┌── 前端实现 ── 前端测试 ┐
需求拆分 ─┤                        ├── 集成测试 ── 合并
          └── 后端实现 ── 后端测试 ┘
```

或者：

```text
需求理解
  ├── 安全风险评估
  ├── 数据模型分析
  ├── UI 影响分析
  └── 测试策略生成
        ↓
      汇总设计
        ↓
      实现
```

适合中大型需求，尤其是前后端、数据、权限、测试等子系统可以并行分析或实现时。

### 8. Supervisor / Worker 模式

多 Agent 系统中常见：

```text
Supervisor Agent
  ├── Requirement Agent
  ├── Architecture Agent
  ├── Frontend Agent
  ├── Backend Agent
  ├── Test Agent
  ├── Review Agent
  └── Integration Agent
```

Supervisor 的职责不是亲自完成所有工作，而是：

```text
- 拆分任务
- 分配任务
- 收集结果
- 处理冲突
- 推进阶段
- 判断是否进入下一阶段
```

这比单 Agent 从头做到尾更适合复杂工程。

### 9. PR-based workflow

真实工程中非常常见：

```text
需求
  ↓
创建分支
  ↓
提交 commit
  ↓
创建 PR
  ↓
CI
  ↓
Code Review
  ↓
Merge
```

对自动开发系统来说，PR-based workflow 比直接合并主分支更安全：

```text
Agent 开发
  ↓
Agent 自测
  ↓
Agent 创建 PR
  ↓
CI 跑测试
  ↓
Agent 修复 CI 失败
  ↓
Human / Agent Review
  ↓
Merge
```

### 10. Release Train / Batch Integration 模式

大团队里不一定每个 feature 做完就立刻发布，而是：

```text
多个 feature branch
  ↓
合入 integration branch
  ↓
统一测试
  ↓
统一发布
```

适合：

```text
- 多人协作
- 多个功能并行
- 发布窗口固定
- 线上风险高
```

Agent 系统中可对应为：

```text
多个需求并行开发
  ↓
进入 integration branch
  ↓
批量验证
  ↓
统一发布
```

## 真实大工程的一般架构

真实大工程通常不是单个 workflow，而是多层系统：

```text
产品 / 项目层
  ↓
需求 / Ticket 层
  ↓
任务拆分 / Plan 层
  ↓
执行 / Agent 层
  ↓
代码隔离 / Git 层
  ↓
验证 / CI 层
  ↓
审查 / Approval 层
  ↓
集成 / Release 层
  ↓
监控 / Feedback 层
```

一个完整 AI 开发平台通常类似：

```text
┌─────────────────────────────────────────────┐
│                 Product UI                  │
│  需求输入 / 任务列表 / 审批 / diff / 日志       │
└─────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────┐
│              Task / Project API             │
│  Project, Task, WorkflowRun, Artifact, Policy│
└─────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────┐
│          Durable Orchestrator               │
│              Temporal / Queue               │
│  长流程、重试、超时、暂停、恢复、信号、子流程     │
└─────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────┐
│              Agent Runtime                  │
│      LangGraph / Agent SDK / Tool Runner     │
│  需求理解、代码探索、实现、测试失败修复、review │
└─────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────┐
│              Execution Sandbox              │
│  worktree / container / VM / devcontainer    │
│  文件系统、shell、git、依赖安装、测试执行        │
└─────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────┐
│              Git / Code Platform            │
│  branch, commit, PR, merge, conflict, diff   │
└─────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────┐
│              CI / Verification              │
│  unit test, typecheck, lint, build, e2e      │
└─────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────┐
│              Observability                  │
│  logs, artifacts, trace, metrics, audit      │
└─────────────────────────────────────────────┘
```

## 真实大工程的核心模块

### 1. Project Registry

管理项目元信息：

```text
- repo path
- default branch
- test command
- build command
- coding rules
- allowed paths
- risk policy
- deployment target
```

当前项目已有 `projects` 概念，是良好基础。

### 2. Task / Ticket System

管理用户需求：

```text
- title
- description
- status
- priority
- owner
- workflow_id
- project_id
- artifacts
- events
```

当前项目已有 `tasks`，这是核心数据结构。

### 3. Workflow Definition System

管理可选流程模板：

```text
- bugfix workflow
- feature workflow
- refactor workflow
- docs workflow
- security workflow
- release workflow
- one_sentence_to_product workflow
```

当前项目已有 YAML WorkflowDefinition，这是正确方向。

### 4. Orchestrator

负责可靠执行，典型选择是 Temporal：

```text
- 启动任务
- 记录状态
- 失败重试
- 等待审批
- 等待 CI
- 启动 child workflow
- 超时处理
```

Orchestrator 不应直接做 LLM 推理，它更像“流程操作系统”。

### 5. Agent Runtime

负责智能部分，典型选择是 LangGraph 或 Agent SDK：

```text
- 理解需求
- 搜索代码
- 生成计划
- 修改代码
- 运行工具
- 根据错误修复
- 生成总结
```

Agent Runtime 是“智能执行图”。

### 6. Workspace Manager

负责代码隔离：

```text
- git worktree
- branch
- container
- dependency cache
- cleanup
- disk quota
```

没有 workspace manager，自动开发很容易污染主工作区。

### 7. Policy / Permission Engine

控制风险：

```text
- 是否允许自动写文件
- 是否允许自动安装依赖
- 是否允许访问外网
- 是否允许修改数据库迁移
- 是否允许自动 merge
- 高风险文件是否需要审批
```

真实大工程一定需要这一层。

### 8. Verification Engine

负责确定性验证：

```text
- local test
- lint
- typecheck
- build
- e2e
- security scan
- CI status
```

Agent 不能只说“我觉得好了”，必须有可复现的验证结果。

### 9. Review Engine

负责质量审查：

```text
- human review
- agent review
- security review
- architecture review
- test coverage review
```

真实大工程中，review 通常是独立阶段。

### 10. Artifact Store

保存中间产物：

```text
- requirement package
- task breakdown
- plan
- diff
- patch
- test output
- review report
- commit sha
- PR URL
- merge result
```

当前项目已有 artifacts 概念，应继续强化。

### 11. Event / Audit Log

记录过程：

```text
- 谁触发了任务
- Agent 做了什么
- 跑了什么命令
- 改了哪些文件
- 测试结果是什么
- 谁批准了合并
```

自动化系统中，审计日志非常重要。

## 真实大工程的典型完整流程

比较完整的自动化工程流程可以是：

```text
1. Intake
   用户提交自然语言需求

2. Classification
   判断是 bugfix / feature / refactor / docs / release / security

3. Triage
   判断风险、影响面、是否需要澄清

4. Spec Generation
   生成需求规格和验收标准

5. Planning
   生成技术方案、任务拆分、测试策略

6. Workspace Preparation
   创建 branch / worktree / container

7. Implementation
   Agent 或开发者实现

8. Local Verification
   单测 / lint / typecheck / build

9. Repair Loop
   如果失败，自动修复并重新验证

10. Code Review
   Agent review / human review

11. PR Creation
   创建 PR，附带说明和测试结果

12. CI Verification
   等待远程 CI

13. CI Repair
   如果 CI 失败，拉日志、修复、重新推送

14. Approval
   等待人工批准

15. Merge
   合并主分支

16. Post-merge Verification
   合并后测试 / smoke test

17. Release
   发布或等待发布窗口

18. Monitor
   监控错误率、日志、指标

19. Close Task
   记录交付报告
```

## Temporal 与 LangGraph 的职责划分

推荐分工：

```text
Temporal 管“阶段推进”
LangGraph 管“智能决策”
```

Temporal workflow 可以负责：

```text
Temporal Workflow
  ├── classify_task_activity
  ├── run_requirement_graph_activity
  ├── wait_for_spec_approval_signal
  ├── create_worktree_activity
  ├── run_implementation_graph_activity
  ├── run_tests_activity
  ├── run_review_graph_activity
  ├── wait_for_merge_approval_signal
  ├── merge_activity
  ├── run_post_merge_tests_activity
  └── close_task_activity
```

适合 LangGraph 的部分：

```text
- requirement_graph
- planning_graph
- implementation_graph
- repair_graph
- review_graph
- conflict_resolution_graph
```

适合普通 Temporal Activity 的部分：

```text
- create_worktree
- run_command
- git_commit
- git_merge
- create_pr
- poll_ci_status
- cleanup_worktree
```

也就是说：

```text
Temporal = 长流程、状态、重试、超时、审批、恢复
LangGraph = LLM 推理、工具调用、代码探索、实现、修复、review
Git worktree / container = 执行隔离
CI / test runner = 确定性验证
```

## 当前项目的推荐演进路线

### 第一阶段：复合 workflow

保持当前模型：

```text
一个 Task → 一个 WorkflowDefinition → 多个节点
```

新增：

```text
one_sentence_to_product
```

节点内部表达：

```text
需求理解 → worktree 开发 → 测试 → commit → deliver
```

这是最容易落地的版本。

### 第二阶段：阶段分组和审批

在 UI 和数据层增强阶段概念：

```text
Phase: Intake
Phase: Spec
Phase: Implement
Phase: Verify
Phase: Integrate
```

同时支持：

```text
manual approval pause / resume
```

这一阶段仍可以保持一个 Task 对应一个 WorkflowDefinition，但体验上已经接近真实工程流程。

### 第三阶段：Pipeline / 父子任务

当需求变大后，引入：

```text
Pipeline
  ├── Task A: Requirement Workflow
  ├── Task B: Implementation Workflow
  ├── Task C: Merge Workflow
  └── Task D: Release Workflow
```

这时系统才真正变成：

```text
一个用户需求 → 多个任务 → 多个 workflow
```

## 建议的大工程目标架构

可以设计成五层：

```text
Layer 1: Product Task Layer
- Project
- Requirement
- Task
- Pipeline
- Approval

Layer 2: Durable Workflow Layer
- Temporal Workflow
- Child Workflow
- Signal
- Retry
- Timeout

Layer 3: Agent Intelligence Layer
- LangGraph
- Requirement Agent
- Planning Agent
- Implement Agent
- Review Agent
- Repair Agent

Layer 4: Execution Layer
- Git worktree
- Shell commands
- Test runner
- CI
- PR / GitHub / GitLab

Layer 5: Audit & Artifact Layer
- Events
- Logs
- Artifacts
- Diffs
- Test results
- Commit sha
- PR links
```

## 三段式与大工程流程的关系

三段式不是错误设计，而是大工程流程的压缩版。

可以这样映射：

```text
Understand
  = Intake + Triage + Spec + Design

Implement
  = Build + Local Verify + Repair

Integrate
  = Review + Merge + CI + Release + Monitor
```

因此推荐演进路线是：

```text
先做三段式复合 workflow
  ↓
再扩展为五段式或七段式
  ↓
最后升级为 Pipeline + Child Task + Child Workflow 架构
```

这样不会一开始就把系统复杂度拉满，但方向上可以平滑演进到真实大工程架构。

## 结论

除三段式之外，常见 workflow 形态包括：

```text
- 两段式：Plan → Execute
- 四段式：Spec → Plan → Build → Verify
- 五段式：Triage → Spec → Implement → Review → Merge
- 七段式：Intake → Triage → Spec → Design → Implement → Verify → Integrate
- 循环式：Plan → Act → Observe → Repair
- DAG 式：多分支并行开发 / 验证 / 汇总
- Supervisor / Worker 式：协调器管理多个专用 Agent
- PR-based 式：开发 → PR → CI → Review → Merge
- Release Train 式：多需求批量集成和发布
```

真实大工程里，一般不是单个 workflow，而是：

```text
Task / Pipeline 系统
  + Temporal durable orchestration
  + LangGraph intelligent agent runtime
  + Git worktree / sandbox
  + CI verification
  + Review / Approval
  + Artifact / Audit log
```

对当前项目而言，最合理路线是：

```text
第一步：实现 one_sentence_to_product 三段式复合 workflow
第二步：增强阶段分组、审批、review、CI/验证能力
第三步：升级为 Pipeline + Child Task + Child Workflow 架构
```

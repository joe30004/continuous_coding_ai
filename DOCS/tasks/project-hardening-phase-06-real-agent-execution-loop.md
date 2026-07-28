# Phase 06：真实 Agent 执行闭环

## 背景

当前系统的规划、物化、调度、锁、状态和审批能力已经较强，但真实自动开发执行器仍不完整。`LangGraph TaskGraph` 和 simulated runner 仍带有 stub 色彩。

当前文档和代码中可见流程：

```text
INTAKE -> EXPLORE -> PLAN -> VERIFY -> DELIVER
```

以及模拟执行：

- `app/graph/simulated_runner.py`
- `app/graph/task_graph.py`
- `app/platform_nodes/agent_backends/local_cli.py`
- `app/platform_nodes/agent_backends/anthropic_sdk.py`
- `app/workflows/defaults/*agent*`

真实自动交付仍需要：

- real explore
- real implement
- real verify
- repair loop
- delivery summary
- artifact validation
- sandbox / budget / approval

## 阶段目标

在 Execution Run、Resource Lock、Retry/Recovery 控制面稳定后，将系统从“调度平台”推进为“可自动交付代码任务的平台”。

## 前置条件

必须先完成：

- Phase 01：质量基线与 CI
- Phase 02：Execution Run 控制面
- Phase 03：Resource Lock 控制面
- Phase 04：Retry / Cancel / Recovery 协议

否则真实 agent 越强，底层状态越难 debug。

## 实施步骤

### Step 1：定义真实执行节点契约

为每个阶段定义输入、输出和 artifact schema：

- `EXPLORE_REPORT`
- `IMPLEMENT_PLAN`
- `PATCH_SET`
- `VERIFY_RESULT`
- `REPAIR_PLAN`
- `DELIVERY_REPORT`

每个 artifact 必须包含：

- schema version
- task id
- workflow run id
- node id / node type
- status
- summary
- structured payload
- validation errors

### Step 2：实现 real explore

能力：

- 读取 repo context
- 定位相关文件
- 总结影响面
- 生成探索 artifact

约束：

- 只读
- 不产生 patch
- 记录搜索路径和关键证据

### Step 3：实现 real implement

能力：

- 基于 plan 修改代码
- 产出 patch set
- 记录 modified files
- 记录 risk / assumptions

约束：

- 必须在隔离工作区或受控路径下执行。
- 必须尊重 Resource Lock 和 owned paths。
- 不能绕过 Human Gate 策略。

### Step 4：实现 real verify

能力：

- 运行指定测试或验证命令
- 解析退出码和输出
- 产出 structured verify result
- 支持 allowed failure / known limitation 标记

### Step 5：实现 repair loop

流程：

```text
implement -> verify failed -> repair plan -> implement repair -> verify
```

需要限制：

- 最大 repair 次数
- 超时
- token / cost budget
- patch drift 检测
- human gate escalation

### Step 6：Integration Arbiter 强化

当多个 parallel tasks 产出 patch 后：

- 检测 patch 冲突
- 检测 drift
- 合并到 integration branch/worktree
- 运行 integration verify
- 失败时生成 repair work package

### Step 7：Delivery Report

最终交付报告需要包含：

- 用户目标
- 完成项
- 修改文件
- 测试结果
- 未完成/风险
- follow-up tasks
- artifacts 链接

## 验收标准

- 一个简单代码任务可以从 WorkItem 规划到 agent implement，再到 verify 和 delivery report。
- 所有执行阶段都有结构化 artifacts。
- verify 失败能进入 repair loop。
- repair 超限后能进入 human action / failed 状态。
- 多 task patch 能通过 integration arbiter 进行合并验证。
- Execution Run detail 能展示真实 agent 阶段产物。
- Resource Lock 和 Human Gate 策略在真实执行中被遵守。

## 非目标

本阶段不追求完全替代人工开发，不追求所有任务类型自动完成。先覆盖低风险、边界清晰的小型代码任务。

## 后续依赖

完成本阶段后，再考虑生产化：认证、权限、多用户、审计、Postgres、租户隔离和长期运行成本治理。

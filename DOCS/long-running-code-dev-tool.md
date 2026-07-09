# 长时间运行代码开发工具架构方案

本文档描述一种面向长期运行代码开发任务的工具架构：将 Claude Code、Codex、Managed Agents、Raw Claude API 或未来其他 coding agent 都视为可配置、可替换的执行部件，由上层平台负责任务生命周期、权限、安全、验证、恢复与交付。

## 1. 需求定位

新的需求不是“基于某一个 Claude/Agent 产品做代码工具”，而是构建一个长期运行的代码任务编排平台。

核心原则：

> 平台控制任务生命周期，执行器只负责在隔离工作区里尝试完成代码任务。

因此：

- Claude Code 不是系统中心，而是一个 backend。
- Codex 不是系统中心，而是另一个 backend。
- Agent 不直接掌握生产凭证。
- Agent 不直接决定是否 merge、deploy 或执行高风险动作。
- Orchestrator 才是事实源。

## 2. 总体架构

```text
用户 / Issue / Webhook / 定时任务
        │
        ▼
Task Orchestrator  长任务编排层
        │
        ├── Workspace Manager  工作区 / worktree / container
        ├── Policy Engine      权限 / 审批 / 风险控制
        ├── Event Store        执行轨迹 / 日志 / 工具调用
        ├── Artifact Store     diff / patch / test log / PR
        ├── Budget Manager     时间 / token / 费用 / turn 限制
        │
        ▼
Execution Backend Adapter
        │
        ├── ClaudeCodeBackend
        ├── CodexBackend
        ├── ManagedAgentsBackend
        ├── RawClaudeApiBackend
        └── FutureBackend...
```

平台层负责：

- 任务队列
- 长任务状态机
- 工作区隔离
- 事件持久化
- 权限审批
- 成本与预算控制
- 验证测试
- diff / patch / PR 产物管理
- 执行失败后的 retry / resume / fallback

执行器负责：

- 理解代码
- 修改文件
- 运行局部命令
- 尝试修复测试失败
- 输出总结

## 3. Backend Adapter 抽象

所有执行器都应实现统一接口。无论底层是 Claude Code CLI、Claude Agent SDK、Codex CLI、Managed Agents，平台都通过相同协议调用。

示例 TypeScript 风格接口：

```ts
export interface CodeExecutionBackend {
  name: string;

  capabilities(): BackendCapabilities;

  start(input: StartTaskInput): Promise<BackendRun>;

  resume(input: ResumeTaskInput): Promise<BackendRun>;

  interrupt(runId: string): Promise<void>;

  collectArtifacts(runId: string): Promise<BackendArtifacts>;
}

export interface StartTaskInput {
  taskId: string;
  workspacePath: string;
  prompt: string;
  repo: RepoContext;
  branch: string;
  limits: ExecutionLimits;
  permissions: PermissionPolicy;
  env: Record<string, string>;
  mcpConfig?: string;
}

export interface BackendRun {
  backendRunId: string;
  eventStream: AsyncIterable<NormalizedAgentEvent>;
}

export interface NormalizedAgentEvent {
  type:
    | "message"
    | "thinking"
    | "tool_call"
    | "tool_result"
    | "file_change"
    | "test_result"
    | "permission_request"
    | "error"
    | "done";
  timestamp: string;
  backend: string;
  payload: unknown;
}
```

每个 backend 暴露自己的能力：

```ts
export interface BackendCapabilities {
  supportsResume: boolean;
  supportsStreaming: boolean;
  supportsToolApproval: boolean;
  supportsMcp: boolean;
  supportsStructuredEvents: boolean;
  supportsNativeSandbox: boolean;
  supportsMultiAgent: boolean;
}
```

平台根据能力决定：

- 能不能 resume。
- 能不能审批 tool call。
- 能不能接 MCP。
- 能不能 native streaming。
- 失败后是继续 session，还是重启新 attempt。

## 4. Claude Code 作为执行部件

Claude Code 适合作为代码仓库内的高自主执行器，负责理解代码、改文件、跑测试、调试和产出 patch。

### 4.1 CLI Worker 方式

最快落地方式是把 Claude Code 当作子进程执行器。

示例：

```bash
claude -p "修复这个 bug，并运行相关测试" \
  --output-format stream-json \
  --max-turns 40
```

集成方式：

```text
Orchestrator
  └── 创建隔离 worktree/container
      └── spawn claude -p ...
          └── 读取 stream-json
              └── 转成 NormalizedAgentEvent
```

优点：

- 接入快。
- 复用 Claude Code 的代码理解、编辑、测试能力。
- 适合 repo 内开发任务。

缺点：

- 进程协议相对粗。
- 长任务恢复能力要由平台补。
- 权限、审批、event 标准化要自己做。
- 不应把 Claude Code CLI 本身当作长期 daemon。

### 4.2 Claude Agent SDK 方式

如果需要更强控制，可以使用 Claude Agent SDK，把 Claude Code 能力作为库集成。

适合：

- 自定义权限审批。
- 自定义 hooks。
- MCP 集成。
- 事件流控制。
- session resume / fork。
- 更稳定地嵌入服务端。

## 5. Codex 作为执行部件

Codex 也应作为一个 backend，而不是特殊分支。

```text
CodexBackend
  ├── prepare workspace
  ├── spawn codex / call SDK / call API
  ├── parse output
  ├── watch file diff
  ├── run configured verification
  └── emit normalized events
```

不同执行器的事件格式、权限模型、恢复能力都不同，因此通过 capability registry 处理。

示例配置：

```yaml
backends:
  claude_code:
    type: cli
    command: claude
    args:
      - -p
      - "{{prompt}}"
      - --output-format
      - stream-json
      - --max-turns
      - "40"
    supports:
      streaming: true
      resume: true
      mcp: true

  codex:
    type: cli
    command: codex
    args:
      - "{{prompt}}"
    supports:
      streaming: true
      resume: false
      mcp: false
```

## 6. 长期运行任务状态机

长期运行不能依赖一个 shell 进程从头跑到底。每个任务应建成 durable state machine。

建议状态：

```text
CREATED
  ↓
QUEUED
  ↓
PREPARING_WORKSPACE
  ↓
RUNNING_AGENT
  ↓
WAITING_APPROVAL
  ↓
VERIFYING
  ↓
REVIEWING
  ↓
DELIVERING
  ↓
DONE

FAILED
CANCELLED
TIMED_OUT
NEEDS_HUMAN
```

每个状态都要落库。Worker 崩溃后可以从数据库恢复。

## 7. 数据模型建议

### 7.1 tasks

```sql
tasks (
  id,
  title,
  description,
  repo_url,
  base_branch,
  work_branch,
  backend_name,
  status,
  current_attempt_id,
  created_by,
  created_at,
  updated_at,
  deadline_at,
  budget_seconds,
  budget_tokens,
  budget_usd
)
```

### 7.2 task_attempts

一次任务可以多次尝试。例如 Claude Code 失败后换 Codex，或同一 backend 重跑。

```sql
task_attempts (
  id,
  task_id,
  backend_name,
  workspace_id,
  backend_run_id,
  status,
  started_at,
  ended_at,
  exit_code,
  failure_reason
)
```

### 7.3 agent_events

```sql
agent_events (
  id,
  task_id,
  attempt_id,
  backend_name,
  event_type,
  payload_json,
  created_at
)
```

### 7.4 workspace_snapshots

```sql
workspace_snapshots (
  id,
  task_id,
  attempt_id,
  git_commit,
  diff_stat,
  patch_path,
  created_at
)
```

### 7.5 approvals

```sql
approvals (
  id,
  task_id,
  attempt_id,
  requested_action,
  risk_level,
  payload_json,
  status,
  decided_by,
  decided_at
)
```

### 7.6 artifacts

```sql
artifacts (
  id,
  task_id,
  attempt_id,
  type,
  path,
  metadata_json,
  created_at
)
```

## 8. Workspace 设计

每个任务必须隔离。

推荐目录结构：

```text
/workspaces/
  task_123/
    repo/          # git worktree or clone
    logs/
    artifacts/
    patches/
```

每次 attempt 可以对应独立目录：

```text
task_123_attempt_1
task_123_attempt_2
```

执行流程：

1. clone 或 git worktree。
2. checkout base branch。
3. 创建工作分支。
4. 执行 backend。
5. 记录 diff。
6. 跑验证。
7. 生成 patch / commit / PR。

重要规则：

- 不允许多个 agent 同时写同一个 worktree。
- 多 agent 并行时，每个 agent 一个 worktree。
- 合并由 Orchestrator 做。
- Agent 输出不是最终真相，Git diff 才是最终产物。

## 9. 权限与安全边界

执行器不应直接拥有高权限。

### 9.1 Agent 可做

- 读代码。
- 改代码。
- 跑本地测试。
- 生成 patch。
- 写说明。

### 9.2 Agent 需要审批

- push branch。
- create PR。
- 删除大量文件。
- 修改 CI/CD。
- 修改权限配置。
- 访问生产 API。
- 部署。
- 发外部消息。

### 9.3 Agent 永远不能直接做

- 读裸 secret。
- 操作生产数据库。
- 直接 merge main。
- 绕过审计发请求。
- 修改平台自己的权限策略。

高权限动作应做成 Orchestrator tool，而不是让 agent 用 bash 随意 curl。

## 10. 权限实现方式

### 10.1 Claude Code

可以通过以下方式实现权限控制：

- settings。
- allowed / denied tools。
- permission prompt tool。
- MCP approval tool。
- sandbox 限制。
- wrapper script。

### 10.2 Codex

如果 Codex 没有等价权限协议，则用更底层限制：

- container no secret。
- read-only mount。
- network deny by default。
- git push wrapper。
- command allowlist。
- egress proxy。
- syscall/container policy。

### 10.3 通用策略

```text
Agent 看到的是受限环境。
真正高权限操作由平台 API 执行。
```

## 11. 事件标准化

Claude Code 有自己的 JSON stream，Codex 可能有另一个格式。UI 不应直接消费原始事件，而应消费统一事件。

示例：

```json
{
  "type": "tool_call",
  "backend": "claude_code",
  "payload": {
    "tool": "bash",
    "input": {
      "command": "npm test"
    }
  }
}
```

```json
{
  "type": "file_change",
  "backend": "codex",
  "payload": {
    "path": "src/payment.ts",
    "change_type": "modified"
  }
}
```

```json
{
  "type": "test_result",
  "payload": {
    "command": "npm test",
    "exit_code": 0,
    "summary": "128 passed"
  }
}
```

这样后端可替换，前端不用变。

## 12. 长任务可靠性机制

### 12.1 Worker lease

任务分配给 worker 时加租约：

```text
worker heartbeat every 10s
lease timeout 60s
timeout 后任务可被重新调度
```

### 12.2 Checkpoint

定期保存：

- event cursor。
- git diff。
- 当前状态摘要。
- backend session id。
- 测试结果。

### 12.3 Resume 策略

分三档。

#### 原生 resume

如果 backend 支持 session resume，就恢复原 backend run。

#### 上下文恢复

如果不支持 resume：

- 保留 workspace。
- 生成当前状态 summary。
- 重新启动 backend。
- 告诉它原始任务、已修改文件、当前 diff、已运行测试、失败点。

#### 换 backend 接手

例如：

```text
attempt_1: Claude Code 修改了部分代码但测试失败
attempt_2: Codex 接收 diff + test failure，继续修
attempt_3: Reviewer backend 审查最终 diff
```

## 13. 验证层必须独立于执行器

不要完全相信 agent 说“测试通过了”。Orchestrator 应自己跑验证命令。

示例配置：

```yaml
verification:
  commands:
    - npm test
    - npm run lint
    - npm run typecheck
```

流程：

```text
Agent 完成
  ↓
Orchestrator 检查 git diff
  ↓
Orchestrator 运行测试
  ↓
失败则把失败日志发回 backend
  ↓
最多 N 轮
```

也就是：

```text
Agent implements
Orchestrator verifies
Agent fixes
Orchestrator verifies again
```

## 14. 多后端调度策略

### 14.1 单后端模式

用户指定：

```yaml
backend: claude_code
```

### 14.2 自动选择

根据任务类型选择：

```text
复杂重构 → claude_code
小型 patch → codex
代码审查 → claude_code_review
低成本探索 → cheap backend
```

### 14.3 竞赛模式

多个 backend 并行做同一任务：

```text
Claude Code attempt
Codex attempt
        │
        ▼
Diff evaluator / reviewer
        │
        ▼
选择更好 patch
```

该模式成本高，但适合重要任务。

### 14.4 接力模式

```text
Explorer backend → 找相关文件
Implementer backend → 改代码
Verifier backend → 跑测试
Reviewer backend → 审 diff
```

## 15. 配置示例

```yaml
project:
  repo: git@github.com:org/repo.git
  default_branch: main
  verification:
    commands:
      - npm test
      - npm run lint
      - npm run typecheck

backends:
  claude_code:
    type: cli
    command: claude
    args:
      - -p
      - "{{prompt}}"
      - --output-format
      - stream-json
      - --max-turns
      - "40"
    timeout_minutes: 180
    env:
      ANTHROPIC_MODEL: claude-opus-4-8
    permissions:
      network: limited
      allow_push: false
      require_approval:
        - git_push
        - delete_many_files
        - modify_ci

  codex:
    type: cli
    command: codex
    args:
      - "{{prompt}}"
    timeout_minutes: 120
    permissions:
      network: limited
      allow_push: false

policies:
  max_attempts: 3
  max_total_runtime_minutes: 360
  require_human_approval_before_pr: true
  require_tests_before_done: true
```

## 16. Backend Worker 伪代码

```ts
async function runTask(task: Task) {
  await markStatus(task.id, "PREPARING_WORKSPACE");

  const workspace = await workspaceManager.prepare({
    repo: task.repoUrl,
    baseBranch: task.baseBranch,
    workBranch: task.workBranch,
  });

  const backend = backendRegistry.get(task.backendName);

  await markStatus(task.id, "RUNNING_AGENT");

  const run = await backend.start({
    taskId: task.id,
    workspacePath: workspace.path,
    prompt: buildPrompt(task),
    repo: task.repo,
    branch: task.workBranch,
    limits: task.limits,
    permissions: task.permissions,
    env: buildSafeEnv(task),
  });

  for await (const event of run.eventStream) {
    await eventStore.append(task.id, event);

    if (event.type === "permission_request") {
      await markStatus(task.id, "WAITING_APPROVAL");
      const decision = await approvalService.waitForDecision(event);
      await backend.resume({
        taskId: task.id,
        backendRunId: run.backendRunId,
        approval: decision,
      });
      await markStatus(task.id, "RUNNING_AGENT");
    }

    if (event.type === "error") {
      await handleBackendError(task, event);
    }
  }

  await markStatus(task.id, "VERIFYING");

  const verification = await verifier.run(workspace.path, task.verification);

  if (!verification.ok) {
    if (task.attempts < task.maxAttempts) {
      await continueWithFailureLog(task, backend, verification);
    } else {
      await markStatus(task.id, "FAILED");
    }
    return;
  }

  const patch = await workspaceManager.collectPatch(workspace.path);
  await artifactStore.savePatch(task.id, patch);

  await markStatus(task.id, "DONE");
}
```

## 17. 给执行器的 Prompt 结构

Prompt 不应太像聊天，而应像任务规格。

应包含：

- 任务目标。
- 仓库路径。
- 允许修改范围。
- 禁止事项。
- 验证命令。
- 成功标准。
- 输出格式。
- 遇到权限需求时如何处理。

示例：

```text
你是代码执行后端。请在当前仓库中完成任务。

目标：
修复 checkout 时优惠券金额为 0 导致支付失败的问题。

约束：
- 只修改与 checkout/payment/coupon 相关的代码。
- 不要重构无关模块。
- 不要 push。
- 不要修改 CI 配置。
- 如果需要删除文件或大规模格式化，停止并请求审批。

验证：
- npm test
- npm run typecheck

完成标准：
- 添加或更新回归测试。
- 所有相关测试通过。
- 输出修改摘要、测试结果、风险点。
```

## 18. 成果统一格式

无论 Claude Code 还是 Codex，都要求最终产物统一。

```json
{
  "summary": "...",
  "changed_files": ["..."],
  "tests": [
    {
      "command": "npm test",
      "status": "passed"
    }
  ],
  "risks": ["..."],
  "patch_path": "...",
  "recommended_next_action": "create_pr"
}
```

实际不要只信 agent 自报，还要从 Git 和测试日志生成这份结果。

## 19. MVP 实现路径

### Step 1：只支持 Claude Code CLI

实现：

- task 表。
- workspace manager。
- spawn `claude -p`。
- 解析 stream-json。
- 保存 event。
- 收集 diff。
- 跑测试。
- 输出 patch。

先不要做多后端。

### Step 2：抽象 Backend Adapter

把 Claude Code 包成：

```ts
class ClaudeCodeCliBackend implements CodeExecutionBackend {}
```

然后增加：

```ts
class CodexCliBackend implements CodeExecutionBackend {}
```

此时系统开始真正可插拔。

### Step 3：加长任务能力

增加：

- worker lease。
- heartbeat。
- checkpoint。
- interrupt。
- retry。
- resume。
- approval。
- artifact store。
- UI event stream。

### Step 4：加智能调度和多 agent

增加：

- backend 自动选择。
- reviewer backend。
- verifier backend。
- 并行 attempt。
- 成本/成功率统计。
- 项目级 memory。

## 20. 推荐默认技术栈

如果要快速做平台，建议：

```text
Backend service: TypeScript 或 Go
Queue: Redis Queue / Temporal / BullMQ / NATS JetStream
DB: Postgres
Worker: containerized worker
Workspace: git worktree / ephemeral clone
Event stream: SSE / WebSocket
Artifacts: S3-compatible storage
Sandbox: Docker / Kubernetes Job / Firecracker 可选
Backend 1: Claude Code CLI
Backend 2: Codex CLI
Backend 3: Claude Agent SDK or Managed Agents
```

如果很重视长任务可靠性，优先考虑 Temporal，因为它天然适合 durable workflow、retry、heartbeat、timeout、human approval。

架构可以是：

```text
Temporal Workflow: CodeDevTaskWorkflow
  Activity: prepareWorkspace
  Activity: runBackendAttempt
  Activity: verifyPatch
  Activity: requestApproval
  Activity: createPullRequest
```

Worker 里再调用 Claude Code / Codex。

## 21. 最重要的设计判断

这个工具的核心不是“调用 Claude Code 或 Codex”，而是：

> 如何让不可靠、能力不同、运行时间很长的 AI 执行器，在受控环境中反复尝试，最终产出可审计、可验证、可回滚的代码变更。

因此重点应放在：

1. 统一 backend adapter。
2. durable task state machine。
3. sandbox / worktree 隔离。
4. event sourcing。
5. approval / policy engine。
6. independent verification。
7. artifact / diff contract。
8. resume / retry / fallback。
9. cost / budget control。
10. backend capability registry。

## 22. 一句话总结

把 Claude Code、Codex 都封装成“在隔离工作区内产生 patch 的执行器”，上层用 durable orchestrator 管状态、权限、验证、恢复和交付。不要让任何单个 agent 产品成为系统架构中心。

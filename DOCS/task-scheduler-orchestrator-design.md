# 任务调度与任务分拆调度器设计建议

本文基于 `DOCS/long-running-code-dev-tool.md`，进一步聚焦本项目如果以“任务调度、任务分拆的调度器”为核心，应如何设计系统架构、任务抽象、调度模型、执行 backend 与 MVP 路线。

核心定位建议：

> 不要先做“会写代码的 agent 平台”，而是先做一个 **durable task graph orchestrator**：把一个长期代码任务拆成可调度、可恢复、可验证、可审计的任务图；Claude Code、Codex、Claude Agent SDK、Managed Agents 都只是执行某些节点的 backend。

---

## 1. 核心抽象从 Task 升级为 Task Graph

原始文档主要描述的是长任务状态机：

```text
CREATED → QUEUED → PREPARING_WORKSPACE → RUNNING_AGENT → VERIFYING → DONE
```

如果目标是“任务调度、任务分拆”，建议引入更核心的抽象：

```text
RootTask
  └── Plan
      ├── TaskNode A: explore codebase
      ├── TaskNode B: implement backend change
      ├── TaskNode C: implement frontend change
      ├── TaskNode D: add tests
      ├── TaskNode E: run verification
      └── TaskNode F: review / merge patch
```

每个 `TaskNode` 都应该是可持久化、可重试、可替换 backend 的最小调度单元。

建议数据模型：

```ts
type TaskNodeStatus =
  | "PENDING"
  | "READY"
  | "CLAIMED"
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "WAITING_DEPENDENCY"
  | "VERIFYING"
  | "SUCCEEDED"
  | "FAILED"
  | "CANCELLED"
  | "NEEDS_HUMAN";

interface TaskNode {
  id: string;
  rootTaskId: string;
  parentNodeId?: string;

  kind:
    | "PLAN"
    | "EXPLORE"
    | "IMPLEMENT"
    | "TEST"
    | "VERIFY"
    | "REVIEW"
    | "MERGE"
    | "DELIVER";

  title: string;
  spec: string;

  dependencies: string[];
  status: TaskNodeStatus;

  backendPolicy: BackendSelectionPolicy;
  workspacePolicy: WorkspacePolicy;
  permissionPolicy: PermissionPolicy;
  verificationPolicy: VerificationPolicy;

  inputArtifacts: ArtifactRef[];
  outputArtifacts: ArtifactRef[];

  retryPolicy: RetryPolicy;
  budgetPolicy: BudgetPolicy;
}
```

重点是：**调度器调度的不是一句 prompt，而是一张任务图。**

---

## 2. 任务分拆分成两层：LLM Planner + Deterministic Scheduler

不要让 LLM 直接控制调度。建议拆成：

```text
User Request / Issue
        │
        ▼
Planner Backend
  - 理解需求
  - 输出结构化 Task Graph 草案
        │
        ▼
Plan Validator
  - 检查 DAG 是否合法
  - 检查依赖
  - 检查权限边界
  - 检查是否需要人工确认
        │
        ▼
Scheduler
  - 按依赖和资源锁调度节点
  - 分配 workspace
  - 选择 backend
  - 处理 retry / fallback / resume
```

也就是说：

- LLM 可以“建议怎么拆”。
- Orchestrator 决定“能不能这么拆、何时执行、谁来执行、是否需要审批”。

### Planner 输出必须结构化

不要让 planner 输出自然语言计划，建议强制输出 JSON schema：

```json
{
  "summary": "Implement checkout coupon zero amount fix",
  "nodes": [
    {
      "id": "explore-checkout",
      "kind": "EXPLORE",
      "title": "Find checkout coupon flow",
      "spec": "Identify files related to checkout, payment and coupon validation.",
      "depends_on": [],
      "expected_outputs": ["relevant_files", "risk_notes"]
    },
    {
      "id": "implement-fix",
      "kind": "IMPLEMENT",
      "title": "Fix zero amount coupon handling",
      "spec": "Modify only checkout/payment/coupon related files.",
      "depends_on": ["explore-checkout"],
      "expected_outputs": ["patch"]
    },
    {
      "id": "verify",
      "kind": "VERIFY",
      "title": "Run tests and typecheck",
      "depends_on": ["implement-fix"],
      "expected_outputs": ["test_report"]
    }
  ]
}
```

平台应验证：

- DAG 是否无环。
- 每个节点是否有明确输入和输出。
- 是否涉及危险操作。
- 节点粒度是否过大。
- 是否存在多个节点同时写同一目录或同一文件的风险。

---

## 3. 调度器最重要的是资源模型，不只是队列

普通 queue 只能回答“谁下一个执行”。代码任务调度器还要回答：

1. 哪些节点能并行？
2. 哪些节点不能并行？
3. 谁拥有哪个 workspace？
4. 哪些文件或路径被锁定？
5. 哪个 backend 更适合这个节点？
6. 节点失败后是 retry、resume、replan，还是换 backend？
7. 最终 patch 如何合并？

建议把资源显式建模。

### Workspace 是第一类资源

```ts
interface WorkspaceLease {
  id: string;
  taskNodeId: string;
  repoUrl: string;
  baseBranch: string;
  workBranch: string;
  workspacePath: string;
  mode: "read_only" | "write";
  status: "ACTIVE" | "RELEASED" | "DIRTY" | "FAILED";
}
```

规则：

- `EXPLORE` 节点可以共享 read-only workspace。
- `IMPLEMENT` 节点必须独占 write workspace。
- 并行 implementation 节点最好各自独立 worktree。
- 最终合并由 Orchestrator 做，不能让 agent 自己 merge。

### 文件级 / 目录级写锁

如果未来支持多 agent 并行修改，建议加 path lock：

```ts
interface PathLock {
  taskId: string;
  nodeId: string;
  pathPattern: string; // "src/payment/**"
  mode: "read" | "write";
}
```

例如：

```text
Node A: write src/payment/**
Node B: write src/coupon/**
Node C: write src/payment/**
```

A 和 B 可以并行，A 和 C 不行。

---

## 4. 推荐的调度循环

可以把调度器设计成一个持续运行的 reconcile loop，而不是单次函数：

```text
while true:
  1. 找到 READY 节点
  2. 检查依赖是否完成
  3. 检查资源锁 / workspace / budget
  4. 选择 backend
  5. 创建 attempt
  6. 派发给 worker
  7. 持续消费事件
  8. 节点结束后收集 artifact
  9. 独立验证
  10. 更新图状态
  11. 必要时 replan / retry / fallback
```

伪代码：

```ts
async function schedulerTick() {
  const readyNodes = await taskGraphStore.findReadyNodes();

  for (const node of readyNodes) {
    if (!(await dependencyService.isSatisfied(node))) continue;
    if (!(await resourceManager.canAcquire(node))) continue;
    if (!(await budgetManager.canRun(node))) continue;

    const lease = await resourceManager.acquire(node);
    const backend = await backendSelector.select(node);

    const attempt = await attemptStore.create({
      nodeId: node.id,
      backendName: backend.name,
      workspaceId: lease.workspaceId,
    });

    await queue.enqueue({
      type: "RUN_NODE_ATTEMPT",
      nodeId: node.id,
      attemptId: attempt.id,
      backendName: backend.name,
    });
  }
}
```

---

## 5. 任务节点建议按角色拆，不要按 agent 拆

一个常见误区是：

```text
Claude Agent 1
Claude Agent 2
Claude Agent 3
```

更好的方式是：

```text
Explore Node
Implement Node
Test Node
Review Node
Verify Node
Delivery Node
```

backend 是节点执行策略，不是架构中心。

例如：

```yaml
node_kinds:
  EXPLORE:
    preferred_backends: [claude_code, cheap_claude_api]
    workspace: read_only
    max_parallelism: 8

  IMPLEMENT:
    preferred_backends: [claude_code]
    workspace: isolated_write
    require_path_lock: true

  VERIFY:
    preferred_backends: [local_runner]
    workspace: produced_patch
    agent_allowed: false

  REVIEW:
    preferred_backends: [claude_code_review, raw_claude_api]
    workspace: read_only_diff
```

这样以后接 Codex、Managed Agents、Claude Agent SDK、内部 runner 都不会改调度核心。

---

## 6. Claude Code 更适合作为 IMPLEMENT backend，不适合作为调度核心

Claude Code 的优势是：

- 理解代码仓库。
- 修改文件。
- 跑测试。
- 根据错误继续修。
- 产出 patch。

但不要让 Claude Code：

- 决定全局任务图。
- 决定是否 merge。
- 直接 push。
- 直接创建 PR。
- 管理多个 agent 的依赖。
- 持有生产凭证。

推荐接口：

```text
Orchestrator
  └── TaskNode: IMPLEMENT
      └── ClaudeCodeCliBackend
          ├── spawn claude -p ...
          ├── parse stream-json
          ├── collect file changes
          └── return BackendArtifacts
```

Claude Code prompt 应该是节点级规格，而不是整张大任务：

```text
你是代码执行 backend。当前任务节点是 IMPLEMENT。

目标：
修复 checkout 时优惠券金额为 0 导致支付失败的问题。

输入：
- Explorer 已识别相关文件：...
- 允许修改范围：checkout/payment/coupon
- 上游发现：...

约束：
- 不要 push
- 不要创建 PR
- 不要修改 CI
- 不要改无关模块

验证：
- npm test ...
- npm run typecheck

输出：
- 修改摘要
- 变更文件
- 测试结果
- 风险点
```

---

## 7. Claude Agent SDK 更适合高控制 backend / 自定义 agent runtime

如果只是快速 MVP，Claude Code CLI 足够。

但如果要做真正的调度平台，Claude Agent SDK / Claude API agent loop 更适合这些场景：

1. **自定义权限审批**
   - tool call 进入平台审批流。
   - 高风险动作变成 typed tool，不走 bash。

2. **结构化事件**
   - 更容易把 tool_use、tool_result、message、error 标准化。

3. **自定义工具**
   - `run_tests`
   - `create_patch`
   - `request_approval`
   - `report_progress`
   - `fetch_issue_context`

4. **更细的上下文控制**
   - prompt caching。
   - compaction。
   - task budget。
   - resume / replay。

5. **host-side secret**
   - agent 通过 custom tool 请求操作。
   - 平台用自己的凭证执行。
   - secret 不进入 sandbox。

简单判断：

| 场景 | 推荐 |
|---|---|
| 快速让 agent 在仓库里改代码 | Claude Code CLI |
| 要长期服务化、严格权限、事件可控 | Claude Agent SDK / Claude API tool loop |
| 要 Anthropic 托管 agent loop 和容器 | Managed Agents |
| 要自己管容器、网络、凭证 | Claude Agent SDK + 自建 worker |

---

## 8. 任务分拆需要可回收和可重规划

长期任务里，初始拆分经常不准。所以不要把 plan 当成一次性真理。

建议支持三种 replan。

### 8.1 Local replan

某个节点失败，只重写这个节点的后续子图。

```text
IMPLEMENT failed due to unexpected schema mismatch
  → add EXPLORE_DB_SCHEMA node
  → update IMPLEMENT spec
  → retry
```

### 8.2 Global replan

发现初始方案方向错了，整张图进入 `NEEDS_REPLAN`。

```text
Explorer finds repo architecture different from assumption
  → pause existing implement nodes
  → planner receives new context
  → generate new DAG
```

### 8.3 Human replan

权限、需求、冲突无法自动解决：

```text
Node requires modifying CI/CD
  → WAITING_APPROVAL
  → user approves / denies
  → graph continues or replans
```

数据模型上可以保留 plan version：

```sql
task_plans (
  id,
  root_task_id,
  version,
  status,
  created_by,
  reason,
  plan_json,
  created_at
)
```

---

## 9. 验证节点必须独立于执行节点

不要相信 agent 说“测试通过”。建议任务图中强制有 `VERIFY` 节点，并且 `VERIFY` 不由写代码 agent 执行。

```text
IMPLEMENT node
  ↓ produces patch
VERIFY node
  ↓ applies patch in clean workspace
  ↓ runs configured commands
  ↓ emits test_report artifact
REVIEW node
  ↓ reviews diff + test_report
```

验证器最好是确定性 runner：

```ts
interface VerificationRunner {
  run(input: {
    workspacePath: string;
    patchRef: ArtifactRef;
    commands: string[];
    timeout: number;
  }): Promise<VerificationResult>;
}
```

失败后，不是直接失败整个任务，而是生成新的 fix node：

```text
VERIFY failed
  → create FIX_TEST_FAILURE node
  → input includes failure logs
  → backend continues from patch
```

---

## 10. Artifact Contract 比 agent 总结更重要

任务调度平台最应该相信的是 artifact，而不是 agent 自报。

建议每个节点都有输入/输出 artifact：

```ts
type ArtifactType =
  | "PLAN_JSON"
  | "RELEVANT_FILES"
  | "PATCH"
  | "DIFF_STAT"
  | "TEST_LOG"
  | "REVIEW_FINDINGS"
  | "APPROVAL_RECORD"
  | "FINAL_REPORT";
```

例如：

```text
EXPLORE
  output: relevant_files.json, architecture_notes.md

IMPLEMENT
  input: relevant_files.json
  output: patch.diff, changed_files.json

VERIFY
  input: patch.diff
  output: test.log, verification.json

REVIEW
  input: patch.diff, verification.json
  output: review_findings.json
```

最终交付应该由 Orchestrator 汇总 Git diff、测试日志、review 结果，而不是复述 agent 最后一句话。

---

## 11. Backend selection 可以先规则化，后续再智能化

MVP 不需要一开始就做复杂调度智能。可以先用规则：

```ts
function selectBackend(node: TaskNode): BackendName {
  switch (node.kind) {
    case "EXPLORE":
      return "claude_code";
    case "IMPLEMENT":
      return "claude_code";
    case "REVIEW":
      return "claude_api_reviewer";
    case "VERIFY":
      return "local_runner";
  }
}
```

后续再加入统计：

```text
backend_success_rate
backend_avg_runtime
backend_avg_cost
backend_failure_reason
backend_patch_acceptance_rate
```

然后实现：

```text
简单任务 → cheap backend
复杂 refactor → Claude Code / Opus backend
测试修复 → Claude Code resume
审查 → reviewer backend
重要任务 → 竞赛模式
```

---

## 12. 建议的系统模块

如果以“任务调度、任务分拆”为核心，建议模块这样分：

```text
API / UI
  ├── Task Intake
  ├── Plan Preview / Approval
  └── Live Event Stream

Core Orchestrator
  ├── TaskGraphService
  ├── PlannerService
  ├── SchedulerService
  ├── DependencyResolver
  ├── ResourceLockManager
  ├── WorkspaceManager
  ├── AttemptManager
  ├── RetryResumeManager
  ├── ReplanManager
  └── BudgetManager

Execution Layer
  ├── BackendRegistry
  ├── ClaudeCodeCliBackend
  ├── ClaudeAgentSdkBackend
  ├── CodexBackend
  └── LocalVerificationBackend

Safety / Governance
  ├── PolicyEngine
  ├── ApprovalService
  ├── SecretBoundary
  └── AuditLog

Storage
  ├── Postgres: tasks, graph, attempts, events
  ├── Object Store: patches, logs, artifacts
  └── Git Workspace Store
```

---

## 13. MVP 路线建议

建议把 MVP 改成下面这样，比原始文档里的 MVP 更贴近“调度器”目标。

### Phase 1：单任务图 + Claude Code backend

目标：能把一个任务拆成固定几类节点并跑完。

支持：

- Root task 创建。
- Planner 生成 DAG。
- 人工确认 DAG。
- Scheduler 执行节点。
- Claude Code CLI 执行 `EXPLORE` / `IMPLEMENT`。
- Local runner 执行 `VERIFY`。
- 保存 events / artifacts / patch。

先不要做：

- 多 backend 自动选择。
- 竞赛模式。
- 复杂 UI。
- 多 agent 合并。
- 自动 PR。

### Phase 2：动态 replan / retry

加入：

- 节点失败后生成 fix node。
- VERIFY failure 自动回传给 implement backend。
- backend attempt retry。
- workspace checkpoint。
- resume summary。

### Phase 3：资源锁和并行

加入：

- DAG ready queue。
- workspace lease。
- path lock。
- 并行 explore。
- 并行 independent implement。
- patch merge evaluator。

### Phase 4：多 backend

加入：

- Codex backend。
- Claude Agent SDK backend。
- reviewer backend。
- backend capability registry。
- backend 成功率统计。

### Phase 5：长期自治能力

加入：

- Temporal / durable workflow。
- scheduled tasks。
- webhook triggers。
- human approval inbox。
- PR creation。
- project memory。
- cost dashboard。

---

## 14. 技术栈建议

如果最看重“长期运行 + 可恢复 + human approval”，优先考虑：

```text
Workflow engine: Temporal
DB: Postgres
Queue: Temporal task queue / NATS / BullMQ
Worker: containerized workers
Workspace: git worktree initially, container later
Artifacts: S3-compatible object storage
Event stream: SSE first, WebSocket later
Backend language: TypeScript or Go
```

如果想快速 MVP：

```text
TypeScript + Postgres + BullMQ + git worktree + Claude Code CLI
```

如果想一步到位做 durable orchestration：

```text
Temporal + Postgres + container workers + artifact store
```

Temporal 很适合：

- activity retry
- heartbeat
- timeout
- durable workflow state
- human approval wait
- worker crash recovery
- long-running orchestration

---

## 15. 推荐的最小闭环

建议最小闭环不要是“agent 接受任务并尝试完成”，而是这个：

```text
1. 用户提交代码任务
2. Planner 输出 Task Graph
3. 用户确认 plan
4. Scheduler 执行 EXPLORE
5. Scheduler 执行 IMPLEMENT
6. Orchestrator 收集 patch
7. Orchestrator 在 clean workspace 验证
8. 失败 → 创建 FIX node
9. 成功 → REVIEW node
10. 输出 final artifact：patch + test log + summary
```

这会迫使系统从第一天就形成正确边界：

- LLM 负责建议和执行。
- Orchestrator 负责状态、调度、验证、交付。
- Git diff / test log / artifacts 是事实源。

---

## 16. 最重要的设计原则

建议把本项目的核心原则写成这几条：

1. **Task Graph 是核心，不是 agent session。**
2. **Planner 只产出计划，Scheduler 才能调度。**
3. **每个 TaskNode 都必须有明确输入、输出、依赖、权限和验证方式。**
4. **每个写代码节点必须运行在隔离 workspace。**
5. **多个 agent 不能同时写同一个 worktree。**
6. **实现由 agent 做，验证由 Orchestrator 做。**
7. **最终交付以 artifact 为准，不以 agent 总结为准。**
8. **失败不是异常路径，而是长期任务的正常状态。**
9. **Claude Code、Codex、Claude Agent SDK 都只是 backend adapter。**
10. **任务分拆可以用 LLM，但调度必须是确定性系统。**

一句话总结：

> 这个项目最值得做的是一个 **面向代码任务的 durable DAG scheduler**：LLM 负责拆任务和执行节点，平台负责校验计划、分配 workspace、调度依赖、控制权限、收集 artifact、独立验证和失败恢复。

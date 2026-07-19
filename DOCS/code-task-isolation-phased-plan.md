# 代码修改型任务隔离阶段性开发方案

本文档记录长期运行开发系统中，代码修改型任务如何通过 worktree、branch 和资源锁进行隔离，避免多个无人值守任务同时修改代码时互相污染、互相覆盖或制造不可控合并冲突。

## 1. 背景

长期运行的 `ProjectAgentWorkflow` 会持续观察项目、生成 backlog、选择可执行任务，并启动多个 `TaskWorkflow`。当多个任务都涉及代码修改时，仅依赖任务状态或 Temporal 并发控制是不够的。

需要同时解决三类问题：

```text
执行目录污染：多个任务不能共享同一个工作目录修改代码。
版本线污染：多个任务不能共享一个长期分支承载修改。
逻辑冲突：多个任务即使在不同 worktree 中执行，也可能修改同一资源，最终合并冲突。
```

因此推荐隔离模型是：

```text
worktree 隔离执行目录
branch 隔离版本线
resource lock 隔离逻辑冲突
human gate 隔离高风险决策
PR 隔离最终汇合
```

一句话总结：

```text
每个代码修改型 Task 默认独立 worktree + 独立 branch；启动实现前申请资源锁；完成后通过 PR 或 delivery report 汇合。
```

## 2. 核心结论

### 2.1 只用 branch 不够

如果多个任务共享同一个工作目录，即使使用不同 branch，也会相互影响：

```text
Task A checkout agent/task-a
Task A 开始运行测试
Task B checkout agent/task-b
Task A 的工作目录被切换，测试结果失真
```

因此代码修改型任务不能共享同一个工作目录。

### 2.2 只用 worktree 不够

worktree 可以隔离文件系统，但不能避免逻辑冲突：

```text
Task A 修改 app/workflows/compiler.py
Task B 也修改 app/workflows/compiler.py
```

两个任务在不同 worktree 中都可能成功，但最终 PR/merge 时冲突。因此还需要资源锁。

### 2.3 只用 human gate 不够

Human gate 解决的是高风险动作是否允许继续，不解决机器并发冲突。

正确关系是：

```text
resource lock：防止机器并发冲突
human gate：防止高风险动作未经确认
```

## 3. 推荐总体模型

```text
Project Repo
  ├── main worktree                 只读/管理用途，不执行修改型任务
  ├── agent worktree root
  │     ├── task-101
  │     ├── task-102
  │     └── task-103
  └── branches
        ├── agent/task-manager/task-101-fix-human-gate-signal
        ├── agent/task-manager/task-102-add-tests
        └── agent/task-manager/task-103-update-docs
```

每个代码修改型任务的标准流程：

```text
TaskWorkflow
  -> classify_code_task
  -> predict_affected_resources
  -> acquire_resource_locks
  -> create_worktree_and_branch
  -> run_agent_implementation
  -> run_verification
  -> summarize_diff
  -> human_gate_when_required
  -> create_pr_or_delivery_report
  -> release_resource_locks
  -> cleanup_or_keep_worktree
```

## 4. Worktree 隔离设计

### 4.1 每个 Task 一个 worktree

推荐路径：

```text
<worktree_root>/<project_slug>/<task_id>/
```

示例：

```text
D:/work/agent-worktrees/task-manager/task-123/
```

不建议把自动任务 worktree 放在主源码目录下，避免被项目自身工具扫描、格式化或误删。

### 4.2 Worktree 命名

推荐命名规则：

```text
worktree_path = <worktree_root>/<project_slug>/<task_id>
branch_name   = agent/<project_slug>/<task_id>-<short-title>
```

示例：

```text
path:   D:/work/agent-worktrees/task-manager/task-42
branch: agent/task-manager/task-42-fix-human-gate-signal
```

### 4.3 Worktree 元数据

建议为每个代码修改型任务记录 worktree 元数据：

```json
{
  "task_id": "task-42",
  "project_id": "project-task-manager",
  "repo_path": "D:/work/prj_task_manager",
  "worktree_path": "D:/work/agent-worktrees/task-manager/task-42",
  "branch_name": "agent/task-manager/task-42-fix-human-gate-signal",
  "base_ref": "origin/master",
  "base_commit": "...",
  "head_commit": "...",
  "status": "READY"
}
```

可选状态：

```text
CREATING
READY
DIRTY
VERIFIED
DELIVERED
CLEANED
FAILED
```

### 4.4 Worktree 清理策略

不建议任务结束后无条件删除 worktree。

推荐策略：

```text
任务成功 + PR 已创建：
  可以删除本地 worktree，保留 branch/PR。

任务成功 + 无 PR：
  保留一段时间，或等待人工确认后删除。

任务失败：
  默认保留 worktree，便于排查。

任务取消：
  如果无修改，自动删除。
  如果有修改，进入 human gate 决定保留或删除。
```

建议 TTL：

```text
successful worktree: 24 小时后清理
failed worktree: 7 天后提醒或清理
abandoned worktree: 7 天后提醒或清理
```

## 5. Branch 隔离设计

### 5.1 每个 Task 一个 branch

推荐分支名：

```text
agent/<project_slug>/<task_id>-<short-slug>
```

不要让多个自动任务共享同一个长期分支。共享分支会导致：

```text
任务结果互相污染
难以回滚
难以审计
PR 粒度不清楚
失败任务影响成功任务
```

### 5.2 Branch 基线

默认从项目默认分支的远端引用创建：

```text
base_ref = origin/<default_branch>
```

示例：

```text
origin/master
```

创建时必须记录：

```text
base_ref
base_commit
created_at
branch_name
```

这样后续可以清晰知道 diff 范围：

```text
base_commit..HEAD
```

### 5.3 PR 汇合策略

低风险代码修改任务可以自动创建 PR；中高风险任务应在创建 PR 前或 merge 前进入 human gate。

推荐 PR 标题：

```text
[Agent] <task title>
```

推荐 PR body 包含：

```text
Task ID
Requirement summary
Implementation summary
Changed files
Tests run
Human gates
Known issues
Delivery report link
```

## 6. Resource Lock 隔离设计

### 6.1 锁的目的

Resource lock 用于避免明显会冲突的任务同时执行。

典型冲突：

```text
两个任务同时修改同一核心文件
两个任务同时升级依赖并修改 lockfile
两个任务同时修改数据库 schema
一个任务正在 merge，另一个任务正在 rebase
两个任务同时 deploy 到同一环境
```

### 6.2 锁层级

建议支持四类资源锁。

#### A. Project 级锁

```text
project:{project_id}:exclusive
```

适用场景：

```text
大规模重构
依赖升级
数据库迁移
release
merge
deploy
```

#### B. Repo 级锁

```text
repo:{project_id}:{repo_path_hash}
```

适用场景：

```text
git fetch --prune
git worktree prune
删除 branch
清理 worktree
repo 级维护操作
```

普通实现任务不一定需要 repo exclusive lock，因为不同 worktree 可以并行。

#### C. Path / Module 级锁

```text
path:{project_id}:app/workflows/**
path:{project_id}:app/db/schema.py
path:{project_id}:package-lock.json
```

适用场景：

```text
避免多个任务同时修改同一模块、同一关键文件或同一 lockfile。
```

Task 在计划阶段应预测 affected paths：

```json
{
  "predicted_paths": [
    "app/temporal_app/workflows.py",
    "app/temporal_app/activities.py",
    "tests/test_temporal_activities.py"
  ]
}
```

系统将路径转换为锁：

```text
path:project-id:app/temporal_app/**
path:project-id:tests/test_temporal_activities.py
```

#### D. Capability 级锁

```text
capability:{project_id}:dependencies
capability:{project_id}:database_schema
capability:{project_id}:auth
capability:{project_id}:ci_config
capability:{project_id}:deployment
capability:{project_id}:release
```

适用场景：

```text
依赖升级
数据库 schema 修改
认证授权模块修改
CI/CD 配置修改
发布部署
```

### 6.3 锁模式

MVP 阶段建议先只支持 exclusive lock。

稳定后可扩展为：

```text
shared
exclusive
```

冲突规则：

```text
exclusive 与任何 active lock 冲突
shared 与 exclusive 冲突
shared 与 shared 不冲突
```

示例：

```text
代码分析任务：shared project lock
普通代码修改：shared project lock + exclusive path/module lock
依赖升级：exclusive capability:dependencies
merge/deploy：exclusive project/release/deployment lock
```

### 6.4 锁表建议

建议新增资源锁表：

```sql
resource_locks (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  resource_key TEXT NOT NULL,
  mode TEXT NOT NULL,
  holder_type TEXT NOT NULL,
  holder_id TEXT NOT NULL,
  task_id TEXT,
  workflow_run_id TEXT,
  acquired_at TEXT NOT NULL,
  expires_at TEXT,
  heartbeat_at TEXT,
  status TEXT NOT NULL,
  metadata_json TEXT
)
```

推荐状态：

```text
ACTIVE
RELEASED
EXPIRED
FAILED
```

如果 MVP 只支持 exclusive lock，可以用应用层保证：

```text
同一个 resource_key 同时只能存在一个 ACTIVE exclusive lock。
```

### 6.5 TTL 与 heartbeat

长期运行系统必须防止死锁。

每个锁应包含：

```text
expires_at
heartbeat_at
```

规则：

```text
TaskWorkflow running：定期 heartbeat lock
Task succeeded/failed/cancelled：释放 lock
Worker crash：expires_at 到期后由 reconciler reclaim
```

Human gate 等待期间是否持锁，需要按阶段处理：

```text
Plan gate，尚未改代码：
  可以释放锁，approval 后重新申请。

Implementation 后等待 review gate：
  如果后续会继续修改同一 worktree，保留 path lock 或降级为 reservation。

PR 已创建：
  普通 path lock 可以释放，后续冲突交给 PR merge/rebase 处理。
```

## 7. 阶段性落地方案

## Phase 1：保守串行隔离 MVP

### 目标

先确保无人值守代码修改任务不会互相污染，牺牲部分吞吐，换取安全性和可审计性。

### 范围

- 所有代码修改型 Task 必须使用独立 worktree。
- 所有代码修改型 Task 必须使用独立 branch。
- 单项目默认只允许一个代码修改 Task 同时运行。
- 引入项目级 code-write exclusive lock。
- 失败任务保留 worktree。
- 成功并创建 PR 后可清理 worktree。

### 最小锁类型

```text
project:{project_id}:code-write
```

### 执行流程

```text
classify_code_task
  -> acquire project:{project_id}:code-write
  -> create worktree
  -> create branch
  -> run implementation
  -> run verification
  -> create delivery report / PR
  -> release lock
  -> cleanup or retain worktree
```

### 验收标准

- 两个代码修改型任务不会同时修改同一个项目。
- 每个代码修改型任务都有独立 worktree 和 branch。
- 任务失败后可以定位到保留的 worktree。
- 任务成功后可以通过 delivery report 找到 branch、base commit、head commit 和 diff summary。

## Phase 2：增加能力域锁

### 目标

允许低风险任务适度并发，同时对高冲突领域继续串行。

### 新增锁

```text
capability:{project_id}:dependencies
capability:{project_id}:database_schema
capability:{project_id}:auth
capability:{project_id}:ci_config
capability:{project_id}:release
capability:{project_id}:deployment
```

### 策略

```text
文档/测试小任务：可并发。
普通代码任务：受 max_code_tasks_per_project 控制。
依赖/schema/auth/CI/release/deploy：必须申请 capability exclusive lock。
```

### 验收标准

- 文档和测试任务可以在不同 worktree 中并发。
- 依赖升级任务不会与其他依赖升级任务并发。
- schema/auth/CI/release/deploy 修改默认进入 human gate。

## Phase 3：增加 Path / Module 级锁

### 目标

在保证安全的前提下，提高同项目内并发能力。

### 新增能力

- 从 requirement / implementation plan 预测 affected paths。
- 将 path 转换为 module lock。
- 冲突任务回到 backlog，状态为 `BLOCKED_BY_RESOURCE_LOCK`。

### 示例

```text
Task A locks path:project-a:app/workflows/**
Task B locks path:project-a:DOCS/**

两者可以并发。

Task C locks path:project-a:app/workflows/compiler.py
Task A 已持有 app/workflows/**

Task C blocked。
```

### 验收标准

- 同项目中修改不同模块的低风险任务可以并发。
- 修改同一模块或同一关键文件的任务不会并发。
- lock 冲突不会导致 workflow 长时间 busy wait，而是回到 backlog 等下次调度。

## Phase 4：补齐 shared/exclusive、heartbeat 和 reconciler

### 目标

让 resource lock 成为长期运行系统中的可靠基础设施。

### 新增能力

- shared/exclusive lock。
- lock heartbeat。
- lock TTL。
- stale lock reclaim。
- lock audit event。
- lock conflict reason。

### 验收标准

- worker crash 后锁会自动过期或被 reconciler 回收。
- lock 获取、续约、释放、过期都有事件记录。
- human gate 等待期间可以按策略持锁、释放锁或降级为 reservation。

## Phase 5：PR / merge / deploy 资源隔离

### 目标

把最终汇合动作也纳入资源锁，而不是只隔离实现阶段。

### 新增锁

```text
repo:{project_id}:push
repo:{project_id}:merge
project:{project_id}:release
environment:{project_id}:{env}:deploy
```

### 策略

```text
push branch：repo push lock
merge PR：repo merge 或 project release lock
部署环境：environment deploy lock
```

### 验收标准

- 同一个项目不会同时执行多个 merge。
- 同一个环境不会同时执行多个 deploy。
- merge/deploy 默认需要 human gate，除非项目策略显式允许。

## 8. 推荐默认配置

```yaml
code_task_isolation:
  worktree:
    enabled: true
    root: "D:/work/agent-worktrees"
    cleanup_success_after_hours: 24
    cleanup_failed_after_days: 7

  branch:
    prefix: "agent"
    base_ref: "origin/{default_branch}"

  concurrency:
    max_code_tasks_per_project: 1
    max_doc_test_tasks_per_project: 2
    max_global_agent_commands: 2

  locks:
    mvp_default_code_write_lock: "project:{project_id}:code-write"
    exclusive_capabilities:
      - dependencies
      - database_schema
      - auth
      - ci_config
      - release
      - deployment

  human_gate:
    require_before_pr_for_risk:
      - medium
      - high
    require_before_merge: true
    require_before_deploy: true
```

## 9. 调度策略建议

当资源锁冲突时，不建议让 workflow busy wait。

推荐处理：

```text
1. 标记 backlog item 为 BLOCKED_BY_RESOURCE_LOCK。
2. 记录 blocking_resource_key 和 blocking_holder_id。
3. 当前 ProjectAgent cycle 跳过该任务。
4. 下次 cycle 重新尝试。
```

示例：

```json
{
  "status": "BLOCKED_BY_RESOURCE_LOCK",
  "resource_key": "path:project-a:app/workflows/**",
  "blocked_by_task_id": "task-123"
}
```

## 10. 与现有 Workflow 的衔接点

建议将隔离能力拆成可复用节点或 activity：

```text
builtin:classify_code_task
builtin:predict_affected_resources
builtin:acquire_resource_locks
builtin:create_worktree
builtin:agent_implement_in_worktree
builtin:verify_in_worktree
builtin:diff_summary
builtin:create_pr
builtin:release_resource_locks
builtin:cleanup_worktree
```

其中：

- `ProjectAgentWorkflow` 负责根据 backlog、风险、预算、并发选择任务。
- `TaskWorkflow` 负责执行单个任务。
- Workflow node 负责申请锁、创建 worktree、实现、验证、交付。
- Reconciler 负责修复 stale lock、stale worktree、workflow start outbox 等长期一致性问题。

## 11. 最小可落地版本

如果只做第一版，建议实现：

```text
每个 Task 一个 worktree
每个 Task 一个 branch
同项目一个 code-write lock
成功 PR 后释放 lock
失败保留 worktree
高风险操作 human gate
```

这个版本吞吐不高，但足够安全，适合无人值守长期运行的早期阶段。

后续再升级为：

```text
path/module/capability 细粒度锁
shared/exclusive 锁
lock heartbeat/TTL
resource-aware scheduler
merge/deploy 环境锁
```

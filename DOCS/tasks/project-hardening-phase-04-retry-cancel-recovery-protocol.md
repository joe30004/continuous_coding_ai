# Phase 04：Retry / Cancel / Recovery 协议统一

## 背景

系统已经有局部 retry、cancel、outbox、reconciler、Temporal already-started 恢复和 Resource Lock TTL/heartbeat 能力，但整体状态机仍不够统一。

当前风险：

- retry 是重跑同一个 task 还是 clone task 不够统一。
- execution run cancel 后 downstream task 是否保证不会误启动需要明确。
- Temporal 启动成功但 DB ack 失败的恢复路径需要测试。
- DB queued 但 Temporal 未启动的恢复路径需要测试。
- worker crash 后 lock 和 continuation 谁恢复需要明确。

相关代码：

- `app/services/task_starter.py`
- `app/services/execution_run_continuation.py`
- `app/services/reconciler.py`
- `app/db/repository.py`
- `app/temporal_app/workflows.py`
- `app/temporal_app/activities.py`

## 阶段目标

建立统一的状态机和恢复协议，让系统失败后能稳定恢复，而不是靠人工猜状态。

## 实施步骤

### Step 1：编写状态机文档

建议新增：

```text
DOCS/state-machines.md
```

覆盖：

- Task state machine
- WorkflowRun state machine
- WorkItemPlanExecutionRun state machine
- ResourceLock state machine
- ApprovalRequest / HumanGate state machine
- Backlog / Outbox state machine
- PatchSet / IntegrationRun state machine

每个状态机说明：

- 状态列表
- 允许转移
- 触发 API/activity
- 幂等键
- 失败恢复策略
- 终态

### Step 2：明确 retry 语义

需要区分：

#### 单 task retry

现有入口：

```http
POST /projects/{project_id}/work-items/{work_item_id}/tasks/{task_id}/retry
```

明确：

- 是否复用 task id。
- 是否清理 workflow_id。
- 是否保留历史 artifacts/events。
- retry actor 如何记录。

#### Execution run retry

现有入口：

```http
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry
```

明确：

- retry failed subset 还是全量 selected set。
- succeeded tasks 是否跳过。
- blocked tasks 是否 reset。
- attempt 如何递增。
- workflow id 如何生成。

### Step 3：明确 cancel 语义

需要定义：

- cancel active parent workflow。
- cancel service scheduler execution run。
- cancel 后是否取消 running child workflows。
- cancel 后 downstream 是否禁止启动。
- cancel 是否释放 locks。
- cancel reason 是否持久化。

### Step 4：补恢复测试

新增测试文件建议：

```text
tests/test_recovery_protocol.py
tests/test_execution_run_retry_cancel.py
tests/test_resource_lock_recovery.py
```

重点测试：

- outbox pending 后重启能恢复。
- duplicate continuation 不重复启动同一 task。
- active lock holder terminal 后释放或过期。
- partial batch start 后继续执行。
- cancel 后不会误启动 downstream。
- retry failed subset 不重复启动 succeeded task。
- Temporal already-started 后 run id recovery。
- DB ack failure 后 reconciler 修复状态。

### Step 5：补恢复 API / 操作入口

已有 WorkItem recovery actions 入口线索：

```http
GET /projects/{project_id}/work-items/{work_item_id}/recovery-actions
```

建议补齐：

```http
POST /projects/{project_id}/work-items/{work_item_id}/recover
POST /execution-runs/{id}/recover
POST /tasks/{task_id}/recover-start
```

所有 recover 操作必须：

- 幂等
- 记录 event
- 返回执行了什么 / 什么都没做及原因

## 验收标准

- 有完整状态机文档，并和代码状态常量一致。
- retry/cancel 语义在 API 文档和测试中明确。
- cancel 后 downstream 不会误启动。
- retry failed subset 不会重跑 succeeded task。
- Temporal already-started / DB ack failure / stale lock 都有测试覆盖。
- recover 操作可解释且幂等。

## 非目标

本阶段不做大规模前端改版，不替换真实 agent 执行节点。重点是状态一致性和恢复可靠性。

## 后续依赖

依赖 Phase 02 的 Execution Run detail 和 Phase 03 的 Resource Lock blockers。完成后进入 Phase 05：UI/API/Repository 结构拆分。

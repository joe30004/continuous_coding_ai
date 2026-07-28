# Phase 03：Resource Lock 控制面与阻塞解释

## 背景

Resource Lock 已经参与调度决策，但仍偏底层。系统能用锁防止冲突，但用户不容易理解“谁锁住了谁、为什么当前任务不能启动、锁什么时候会释放”。

当前底层能力包括：

- `TaskRepository.list_active_resource_locks(...)`
- Resource Lock TTL / heartbeat
- path lock / capability lock
- Project Agent backlog selection 中的 active lock 检查
- Materialized DAG scheduler 中的 resource conflict 检查

相关代码：

- `app/db/repository.py:9252`
- `app/temporal_app/project_agent_activities.py:186`
- `app/services/materialized_dag_scheduler.py`
- `app/temporal_app/activities.py`
- `runtime_limits.yaml`

## 阶段目标

把 Resource Lock 从底层并发保护机制升级为用户可查询、可解释、可治理的控制面。

目标是 UI/API 能解释：

> task A 不能启动，因为它请求的 resource X 被 task B 以 exclusive 模式持有，最后 heartbeat 在 Y，预计过期时间为 Z。

## 实施步骤

### Step 1：新增 Resource Lock 查询 API

新增：

```http
GET /projects/{project_id}/resource-locks
GET /projects/{project_id}/resource-locks/active
```

查询参数：

- `status`
- `resourceKeyPrefix`
- `holderType`
- `taskId`
- `limit`

返回已有 `ResourceLockResponse`。

### Step 2：新增 Task Blockers API

新增：

```http
GET /tasks/{task_id}/blockers
```

或 plan-scoped：

```http
GET /projects/{project_id}/work-items/{work_item_id}/tasks/{task_id}/blockers
```

返回：

- dependency blockers
- resource lock blockers
- capacity blockers
- human gate blockers
- spec freeze blockers
- retry/cancel restrictions

### Step 3：统一 blocker response schema

建议 schema：

```python
class TaskBlockerResponse(BaseModel):
    kind: Literal[
        "dependency",
        "resource_lock",
        "capacity",
        "human_gate",
        "spec_freeze",
        "workflow_state",
    ]
    reason: str
    message: str
    upstream_task_ids: list[str] = []
    resource_key: str | None = None
    requested_mode: str | None = None
    blocking_resource_key: str | None = None
    blocking_mode: str | None = None
    blocking_holder_id: str | None = None
    blocking_task_id: str | None = None
    blocking_lock_heartbeat_at: str | None = None
    blocking_lock_expires_at: str | None = None
    next_action: str | None = None
```

### Step 4：Resource Lock timeline

新增：

```http
GET /projects/{project_id}/resource-locks/timeline
```

短期可从 task events / resource lock records 推导。
长期建议新增专门事件：

- `RESOURCE_LOCK_ACQUIRED`
- `RESOURCE_LOCK_HEARTBEAT`
- `RESOURCE_LOCK_RELEASED`
- `RESOURCE_LOCK_EXPIRED`
- `RESOURCE_LOCK_CONFLICT`

### Step 5：Stale lock 可见性和回收

新增只读接口：

```http
GET /projects/{project_id}/resource-locks/stale
```

可选操作接口：

```http
POST /projects/{project_id}/resource-locks/reclaim-stale
```

注意：回收是有副作用操作，必须有明确 reason 和审计 event。

### Step 6：UI 展示

在控制台中加入：

- Active Locks panel
- Task Blockers panel
- Lock conflict explanation
- Stale lock warning
- Holder task link
- Expiration countdown / heartbeat time

## 验收标准

- 用户可以查询项目当前 active locks。
- 用户可以查询某个 task 为什么被 resource lock 阻塞。
- Blocker response 包含 blocking holder、resource key、mode、heartbeat、expires_at。
- Execution Run detail 能嵌入相关 resource lock blockers。
- UI 能展示“谁锁住了谁”。
- stale lock 至少可查询；是否允许 API 回收由配置或后续阶段决定。

## 非目标

本阶段不改变锁冲突算法，不默认改变 `human_gate_lock_strategy`。只做可见性、解释和治理入口。

## 后续依赖

本阶段依赖 Phase 02 的 Execution Run detail。完成后进入 Phase 04：Retry / Cancel / Recovery 协议统一。

# ProjectAgent 运行时长与调度机制

本文档记录当前 `ProjectAgentWorkflow` 的运行间隔、触发机制、存在的问题，以及推荐的后续调度机制演进方案。

## 1. 当前结论

当前 `ProjectAgentWorkflow` 的默认运行间隔是 **15 分钟**。

相关代码常量：

```python
# app/temporal_app/workflows.py
PROJECT_AGENT_IDLE_TIMEOUT = timedelta(minutes=15)
```

```python
# app/temporal_app/project_agent_activities.py
DEFAULT_WAKEUP_SECONDS = 15 * 60
```

因此当前行为可以理解为：

```text
启动 Supervisor
  ↓
立即运行一轮
  ↓
进入 Temporal wait_condition 等待
  ↓
收到 signal 或等待 15 分钟 timeout
  ↓
再运行下一轮
```

这不是传统 cron，也不是前端轮询，而是 **Temporal 长运行 Workflow + signal + timer timeout**。

## 2. 当前采用的运行机制

`ProjectAgentWorkflow` 是一个长期存在的 Temporal Workflow。它在 Temporal 中保持 `Running` 状态，但空闲时不会一直占用 CPU 或 LLM 资源。

核心机制在 `ProjectAgentWorkflow.run()` 中：

```python
if not self._pending_triggers:
    await workflow.wait_condition(
        lambda: bool(self._pending_triggers) or self._enabled_override is not None,
        timeout=PROJECT_AGENT_IDLE_TIMEOUT,
    )

trigger = self._pending_triggers.pop(0) if self._pending_triggers else {"type": "timer"}
```

含义：

1. 如果已有 pending trigger，则立即处理。
2. 如果没有 trigger，则等待以下任一条件：
   - 收到 signal，例如 UI 点击 `Wake Now`。
   - `PROJECT_AGENT_IDLE_TIMEOUT` 超时。
3. 如果是 timeout 唤醒，则本轮 trigger 为：

```python
{"type": "timer"}
```

## 3. 立即触发运行的来源

### 3.1 启动 Supervisor

UI 上点击“确保 Supervisor 运行”会调用：

```http
POST /projects/{project_id}/agent/start
```

首次启动时，workflow 初始化会带默认 trigger：

```python
pending_triggers or [{"type": "started"}]
```

因此首次启动后会立即运行一轮。

### 3.2 Wake Now

UI 上点击 `Wake Now` 会调用：

```http
POST /projects/{project_id}/agent/wake
```

后端向 Temporal Workflow 发送 signal：

```python
await signal(ProjectAgentWorkflow.wake, trigger)
```

Workflow 收到后会把 trigger 加入队列：

```python
self._pending_triggers.append(trigger or {"type": "signal"})
```

随后 `wait_condition` 条件满足，workflow 立即醒来运行。

### 3.3 Enable / Disable

Workflow 内部支持 `set_enabled(enabled)` signal：

```python
self._enabled_override = enabled
self._pending_triggers.append({"type": "config", "enabled": enabled})
```

不过当前 UI 的 Enable / Disable 主要通过 `PATCH /projects/{project_id}/agent` 修改数据库配置；它会影响下一轮 `load_project_agent_context` 时读取到的 `enabled` 状态。

## 4. 每轮运行做什么

一轮 `ProjectAgentWorkflow` 大致流程：

```text
load_project_agent_context
  ↓
如果 disabled：记录 skipped/disabled
  ↓
expire_due_project_agent_approvals
  ↓
observe_project
  ↓
create_project_agent_backlog_proposals
  ↓
evaluate_project_agent_shadow_autonomy
  ↓
select_runnable_project_backlog
  ↓
必要时启动 child TaskWorkflow
  ↓
complete_project_agent_cycle
  ↓
回到等待
```

也就是说，每次 timer 或 signal 唤醒后，ProjectAgent 会观察项目、生成 backlog proposals、评估自治策略，并在策略允许时调度有限的 `TaskWorkflow`。

## 5. `next_wakeup_at` 的含义

每轮完成后会写入：

```python
next_wakeup_at = now + wakeup_seconds
```

默认 `wakeup_seconds` 为 900 秒，即 15 分钟。

当前 `next_wakeup_at` 更偏向 UI / 数据库展示字段，用于告诉用户“预计下一次唤醒时间”。

需要注意：当前真实 Temporal 等待时间仍由 `PROJECT_AGENT_IDLE_TIMEOUT` 决定。

## 6. 当前实现的问题

当前已经存在 `settings.wakeup_seconds` 的概念：

```python
agent.settings.get("wakeup_seconds")
```

但它目前只用于计算 `next_wakeup_at`：

```python
next_wakeup_at = _next_wakeup_timestamp(
    int((agent.settings or {}).get("wakeup_seconds") or DEFAULT_WAKEUP_SECONDS)
)
```

真实等待逻辑仍然写死为：

```python
PROJECT_AGENT_IDLE_TIMEOUT = timedelta(minutes=15)
```

这会造成一个语义问题：

```text
用户以为配置了 wakeup_seconds 就能改变运行间隔；
但实际上它只改变页面上的 next_wakeup_at，不改变 Temporal 的真实唤醒间隔。
```

因此后续应该让 `settings.wakeup_seconds` 真正参与 workflow 的 `wait_condition(timeout=...)`。

## 7. 是否建议自定义运行间隔

建议支持自定义，但不建议做成完全无约束的任意值。

不同场景需要不同间隔：

```text
本地测试 / Demo        30s ~ 60s
普通开发项目           10min ~ 30min
大项目 / 成本敏感项目   1h ~ 6h
CI / incident 场景      事件驱动，不应依赖固定轮询
```

建议配置范围：

```text
min:     60 秒
默认值: 900 秒
max:     86400 秒
```

也就是：

```text
1 分钟 ~ 24 小时
```

同时建议加入 jitter，避免多个 ProjectAgent 在同一时间一起唤醒：

```text
实际唤醒 = wakeup_seconds ± 5% 抖动
```

例如 15 分钟配置，实际唤醒可落在约 14 分 15 秒到 15 分 45 秒之间。

## 8. 推荐的调度机制

推荐机制不是单纯固定轮询，而是：

```text
事件驱动 + 可配置定时唤醒 + 自适应退避
```

### 8.1 Signal 优先

以下事件应该立即 signal 唤醒，不等待 interval：

```text
- 用户点击 Wake Now
- 用户批准 approval
- 新 backlog item 创建
- CI webhook
- GitHub / GitLab issue webhook
- ProjectAgent 配置变更
```

这类事件应调用：

```python
ProjectAgentWorkflow.wake(...)
```

### 8.2 Timer 兜底

如果没有任何事件，则按配置的 `wakeup_seconds` 定时巡检：

```text
每 N 秒观察一次项目状态
```

这保证在 webhook 丢失或外部系统没有事件推送时，ProjectAgent 仍然能周期性发现工作。

### 8.3 自适应退避

后续可根据上轮结果动态调整下一次唤醒间隔：

```text
有 backlog / 有候选任务  → 1~5 分钟后再看
没有任何变化            → 15~60 分钟
连续多轮无变化          → 逐步退避到 1~6 小时
运行失败                → 失败退避，例如 5、15、30、60 分钟
等待人工审批            → 不频繁跑，主要等 approval signal
```

这样可以做到：

```text
有事时响应快；
没事时成本低；
失败时不过度重试；
人工审批时不无意义轮询。
```

## 9. 推荐配置模型

可以先在 `project_agents.settings_json` 中支持最小配置：

```json
{
  "wakeup_seconds": 900
}
```

后续增强为：

```json
{
  "wakeup_seconds": 900,
  "min_wakeup_seconds": 60,
  "max_wakeup_seconds": 3600,
  "adaptive_wakeup": true,
  "idle_backoff": {
    "enabled": true,
    "empty_cycle_threshold": 3,
    "multiplier": 2,
    "max_seconds": 3600
  },
  "scan_todos": true,
  "auto_run_low_risk": false
}
```

字段含义：

```text
wakeup_seconds         基础唤醒间隔
min_wakeup_seconds     最小允许间隔
max_wakeup_seconds     最大允许间隔
adaptive_wakeup        是否启用自适应间隔
idle_backoff           连续空跑时的退避策略
scan_todos             是否扫描 TODO/FIXME
auto_run_low_risk       是否允许自动执行低风险 backlog
```

## 10. 推荐落地步骤

### Step 1：修正当前配置语义

让 `settings.wakeup_seconds` 真正控制 Temporal 等待时间，而不只是影响 `next_wakeup_at` 显示。

建议：

```text
- 默认 900 秒。
- clamp 到 60~86400 秒。
- workflow 内保存上一次读取到的 wakeup_seconds。
- 每轮 load_project_agent_context 后更新该值。
- 下一次 wait_condition 使用该值。
```

当前结构是“先等，再 load context”，因此实现时可以在 workflow 内维护：

```python
wakeup_seconds = DEFAULT_WAKEUP_SECONDS
```

每轮加载 context 后更新：

```python
settings = context.get("settings") or {}
wakeup_seconds = clamp(settings.get("wakeup_seconds"), 60, 86400)
```

下一轮等待时使用：

```python
timeout=timedelta(seconds=wakeup_seconds)
```

### Step 2：在 UI 暴露基础配置

ProjectAgent 页面建议显示并允许编辑：

```text
Supervisor wake interval: [900] seconds
```

同时显示：

```text
当前状态：IDLE / RUNNING / DISABLED
上次运行：last_observed_at
下次预计运行：next_wakeup_at
实际机制：signal 或 timer 唤醒
```

### Step 3：引入事件驱动 signal

以下动作完成后应 signal ProjectAgent：

```text
- 创建 backlog item
- 审批通过 / 拒绝
- automation rule 变更
- 外部 webhook 接入
```

### Step 4：引入自适应退避

在稳定支持可配置 interval 后，再加入 adaptive wakeup：

```text
- empty cycle count
- failure backoff
- pending approval wait
- backlog present fast-follow
```

## 11. 推荐最终形态

最终建议的 ProjectAgent 调度模型：

```text
Temporal ProjectAgentWorkflow 长驻
  ↓
Signal 立即唤醒：用户、审批、webhook、backlog、CI
  ↓
Timer 兜底唤醒：wakeup_seconds
  ↓
Adaptive backoff 控制成本
  ↓
每轮完成后写入 last_observed_at / next_wakeup_at / project_agent_runs
  ↓
达到 PROJECT_AGENT_MAX_CYCLES 后 continue-as-new
```

当前实现已经具备正确的基础方向：

```text
Temporal long-running workflow + signal + timer timeout
```

下一步重点是：

```text
让 wakeup_seconds 从展示字段变成真实调度参数，
并逐步从固定 interval 演进到事件驱动和自适应调度。
```

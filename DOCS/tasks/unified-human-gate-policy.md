# Unified Human Gate Policy

> **状态：partial（2026-07-28 标注）**
>
> 统一 Human Gate 配置、planning gate 与 task workflow gate 已部分落地；自动/人工决策来源展示、审批体验和与执行恢复的衔接仍需继续产品化。

## 背景

当前系统已经有 `human_gate_policy.yaml`，并且支持：

```yaml
version: 1
work_item_planning:
  human_gate_mode: always_skip
```

但该配置只覆盖 WorkItem planning / materialization 前置 gate。Task workflow 内部的 `builtin:human_gate`，例如 `diff_review_with_human_gate` 生成的 `diff_review` 审核，仍会创建 `approval_requests` 并等待人工处理。

因此会出现表面不一致：

1. WorkItem Plan 可以因为 `work_item_planning.human_gate_mode: always_skip` 自动物化。
2. 物化后的第一个 Task 运行到 task workflow 内部 `diff_review` gate 时仍然进入人工待办。
3. 如果该审批没有被处理，Task 可能失败，下游 materialized DAG tasks 会因为依赖未满足而无法启动。

本方案目标是把 Human Gate 策略统一为一个可覆盖 planning gate 与 task workflow gate 的配置模型。

---

## 目标

1. 一个配置文件统一控制所有 Human Gate 行为。
2. 继续支持现有 WorkItem planning gate 行为，不破坏兼容性。
3. 新增 Task workflow human gate 策略，覆盖 `approval_requests` 中 `metadata.kind == HUMAN_GATE` 的 gate。
4. 支持按 gate type 精细控制，例如：
   - `requirement_confirmation`
   - `requirement_analysis_review`
   - `diff_review`
   - `patch_review`
5. 支持全局默认策略与 per gate type override。
6. 自动跳过时保留审计记录：系统应写入 `APPROVED` 决策，而不是静默丢弃 gate。
7. UI 和 API 应能清楚展示某条审批是“人工处理”还是“策略自动通过”。

---

## 非目标

1. 不绕过现有 hard safety checks，例如依赖顺序、resource locks、runtime limits。
2. 不让已失败的历史 Task 自动恢复；配置变更只影响后续 gate 或 retry 后的新执行。
3. 不默认关闭所有高风险 gate；默认策略应保持保守，只有用户显式配置 `always_skip` 时才跳过。
4. 不改变外部审批语义：`request_changes` / `reject` 仍应使 workflow 进入 needs-human 或失败路径。

---

## 推荐配置格式

建议扩展 `human_gate_policy.yaml` 为：

```yaml
version: 1

work_item_planning:
  human_gate_mode: always_skip

task_workflow:
  human_gate_mode: policy_based
  auto_decided_by: human_gate_policy
  auto_decision_reason: Skipped by Human Gate policy.
  gate_types:
    requirement_confirmation: always_skip
    requirement_analysis_review: always_skip
    diff_review: always_require
    patch_review: always_require
```

### 字段说明

- `work_item_planning.human_gate_mode`
  - 现有配置，继续控制 WorkItem Plan 物化前的人审 gate。
- `task_workflow.human_gate_mode`
  - Task workflow 内部 human gate 的默认模式。
- `task_workflow.gate_types`
  - 按 `metadata.gate_type` 或 `HumanGateConfig.gate_type` 覆盖默认模式。
- `task_workflow.auto_decided_by`
  - 自动决策写入 `approval_requests.approved_by` 的值。
- `task_workflow.auto_decision_reason`
  - 自动决策写入 `approval_requests.decision_reason` 的说明。

---

## Policy Mode

所有 gate mode 使用同一组值：

```text
always_skip
policy_based
always_require
```

### always_skip

自动通过 gate。

行为要求：

1. 创建或记录 approval request。
2. 立即写入：
   - `status = APPROVED`
   - `decision = APPROVED`
   - `approved_by = task_workflow.auto_decided_by`
   - `decision_reason = task_workflow.auto_decision_reason`
3. workflow 不进入等待人工状态，继续执行后续节点。
4. 人工待办中不作为 Pending 出现，但可作为 Approved 历史出现。

### always_require

始终需要人工审批。

行为要求：

1. 创建 `approval_requests`。
2. 状态保持 `PENDING`。
3. workflow 进入等待人工状态。
4. UI 人工待办应展示该记录。

### policy_based

由 gate type、risk level、配置白名单或未来规则决定。

建议第一版规则：

```text
if gate_type override exists:
  use override
else if risk_level == high:
  always_require
else:
  always_skip
```

后续可扩展：

- 按项目风险等级。
- 按 affected paths。
- 按命令权限。
- 按是否会写代码 / 创建 PR。
- 按 Agent Backend 类型。

---

## 推荐默认值

为了兼容和安全，默认值建议保持保守：

```yaml
version: 1
work_item_planning:
  human_gate_mode: policy_based

task_workflow:
  human_gate_mode: policy_based
  auto_decided_by: human_gate_policy
  auto_decision_reason: Skipped by Human Gate policy.
  gate_types:
    requirement_confirmation: always_skip
    requirement_analysis_review: always_skip
    diff_review: always_require
    patch_review: always_require
```

如果用户希望全局跳过全部人工审核，可以显式配置：

```yaml
version: 1
work_item_planning:
  human_gate_mode: always_skip

task_workflow:
  human_gate_mode: always_skip
  auto_decided_by: human_gate_policy
  auto_decision_reason: Skipped by global Human Gate policy.
```

---

## 当前问题示例

某 WorkItem 已设置：

```yaml
work_item_planning:
  human_gate_mode: always_skip
```

它能自动物化 Plan，但第一个 Task 的 workflow 是：

```text
diff_review_with_human_gate
```

该 workflow 内部节点生成：

```text
gate_type: diff_review
metadata.kind: HUMAN_GATE
approval_requests.status: PENDING
```

因为现有配置不覆盖 Task workflow human gate，所以该 gate 未跳过。若 workflow 等待超时或未恢复，Task 会失败；下游 DAG tasks 因为依赖该 Task `SUCCEEDED` 而无法启动。

统一策略后，如果配置：

```yaml
task_workflow:
  human_gate_mode: always_skip
```

则该 `diff_review` gate 应自动通过，不进入 Pending 人工待办。

---

## 关键代码触点

### 配置模型

- `app/work_item_human_gate_config.py`
  - 扩展 `HumanGatePolicyConfig`。
  - 新增 `TaskWorkflowHumanGateConfig`。
  - 新增 per gate type override 字段。
  - 保持旧配置文件仍可解析。

### Workflow human gate 生成与等待

- `app/platform_nodes/builtins/platform.py`
  - `human_gate()` 当前总是返回 `WAITING_FOR_APPROVAL`。
  - 需要在 runtime 或调用层拿到 policy 后决定是否 auto-approve。

### Approval request 创建 / 决策

- `app/db/repository.py`
  - `approval_requests` 写入处应支持自动决策。
  - 需要保证自动跳过仍保留审计记录。
  - 可新增 helper：

```python
resolve_task_workflow_human_gate_mode(
    gate_type: str,
    risk_level: str | None,
) -> HumanGateMode
```

或者放在 service 层。

### Task workflow 执行

- `app/temporal_app/activities.py`
  - 找到创建 human gate approval request、等待或恢复 workflow 的 activity。
  - 在创建 approval request 后，如果 policy 决定 auto approve，应立即写入 approved 决策并返回 continue。

- `app/temporal_app/workflows.py`
  - Task workflow 等待 human gate decision 的逻辑应能接收 auto-approved 结果。

### UI / API

- `app/api/routes.py`
  - `/human-gate-policy` GET/PUT 展示和保存新增配置。
  - 人工待办页面应区分：
    - Pending manual approval。
    - Auto approved by policy。

- `app/api/schemas.py`
  - 扩展 `HumanGatePolicyConfigResponse` / values schema。

---

## 行为设计

### 自动跳过时的审计记录

自动跳过不应等同于“不创建记录”。推荐保留记录：

```text
approval_requests.status = APPROVED
approval_requests.decision = APPROVED
approval_requests.approved_by = human_gate_policy
approval_requests.decision_reason = Skipped by Human Gate policy.
approval_requests.metadata.auto_decided = true
approval_requests.metadata.policy_mode = always_skip
approval_requests.metadata.policy_source = human_gate_policy.yaml
```

这样可以在历史中追踪为什么没有人工处理。

### 人工待办显示

- 默认过滤 `PENDING` 时不显示 auto-approved 记录。
- `全部` / `已处理` 中可以显示，并用 badge 标记：

```text
AUTO APPROVED
```

### 已失败任务

如果 Task 已经 `FAILED`，修改策略不会自动继续该 workflow。

恢复建议：

1. 修改策略。
2. Retry failed task。
3. 新执行遇到同类 gate 时自动通过。

---

## 测试计划

### 配置解析

- 旧配置只含 `work_item_planning` 时仍可解析。
- 新配置含 `task_workflow` 时可解析。
- `gate_types` override 生效。
- 非法 mode 返回校验错误。

### WorkItem planning gate

- `work_item_planning.human_gate_mode: always_skip` 仍跳过 plan/materialization gate。
- `always_require` 仍要求 planning approval。

### Task workflow gate

- `task_workflow.human_gate_mode: always_skip`：
  - human gate 自动 approved。
  - workflow 继续。
  - 不留下 Pending approval。
  - 保留 Approved audit record。

- `task_workflow.human_gate_mode: always_require`：
  - human gate 进入 Pending。
  - 人工待办可见。
  - workflow 等待人工决策。

- `policy_based` + gate type override：
  - `requirement_confirmation: always_skip` 自动通过。
  - `diff_review: always_require` 保持 Pending。

### API / UI

- `/human-gate-policy` 返回新字段。
- PUT 保存新字段。
- 人工待办不显示 auto-approved 记录为 pending。
- 已处理列表显示 auto-approved 审计记录。

---

## 验收标准

1. `human_gate_policy.yaml` 能统一控制 WorkItem planning gate 与 Task workflow gate。
2. 用户配置全局 `always_skip` 后，新启动或 retry 的 task workflow human gate 不再卡在人工待办。
3. 自动跳过有审计记录，不丢失审批历史。
4. 高风险 gate 可通过 per gate type override 强制保留人工审核。
5. 现有 WorkItem materialized DAG 的 dependency safety 不受影响。

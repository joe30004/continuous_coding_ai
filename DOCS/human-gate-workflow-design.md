# HUMAN_GATE Workflow 人工审核设计方案

> **状态：historical-snapshot / partial（2026-07-28 标注）**
>
> 本文是通用 `HUMAN_GATE` 的早期设计。当前系统已部分落地 task workflow gate、approval_requests、human gate policy 和审批 API；当前状态请以 `DOCS/current-architecture-overview.md`、`DOCS/tasks/README.md` 和 `DOCS/tasks/unified-human-gate-policy.md` 为准。

本文记录将“需求分析人工确认”升级为通用 `HUMAN_GATE` 能力的设计方案。

核心结论：

> 不再设计需求确认专用节点，而是将人工审核抽象为 workflow 的一等控制节点：`builtin:human_gate`。需求分析确认只是 `HUMAN_GATE` 的一个具体场景。

---

## 1. 设计目标

`HUMAN_GATE` 是 workflow 中的人工决策节点，用于在关键风险点暂停自动化流程，等待用户审核后再继续。

它应覆盖以下场景：

```text
需求分析确认
技术方案确认
实现前确认
代码 diff 审核
发 PR 前确认
部署前确认
失败后人工介入
高风险操作确认
```

需求分析确认只是其中一种：

```text
gate_type = requirement_confirmation
```

---

## 2. 为什么要改为 HUMAN_GATE

原先可以设计一个需求专用节点，例如：

```text
builtin:requirement_approval_request
```

但这种设计会导致后续每个审核场景都出现一个专用节点：

```text
requirement_approval_request
design_approval_request
implementation_approval_request
diff_review_request
pr_approval_request
deployment_approval_request
```

这会让 workflow 平台能力碎片化。

更合理的做法是统一抽象：

```text
builtin:human_gate
```

不同场景通过配置表达：

```yaml
gate_type: requirement_confirmation
```

这样可以同时满足当前需求确认和未来更多人工审核场景。

---

## 3. 现实系统中的类似设计

类似系统一般都会有人工审核，但成熟做法不是“每一步都人工卡点”，而是将人工审核设计为风险控制点。

### 3.1 CI/CD 发布系统

常见设计：

```text
部署到 staging 自动执行
部署到 production 需要人工 approve
approve 后 pipeline 继续
```

对应到本系统：

```text
低风险分析自动继续
需求确认 / 发 PR / 部署前进入 HUMAN_GATE
```

### 3.2 GitHub PR Review

常见设计：

```text
代码提交后不能直接 merge
需要 reviewer approve 或 request changes
```

对应到本系统：

```text
agent 生成实现计划 / diff 后
用户可以 approve 或 request_changes
```

因此 `request_changes` 是一个重要动作，不应只支持 approve / reject。

### 3.3 ServiceNow / Jira 审批流

常见设计：

```text
审批项独立存在
有状态、有审批人、有原因、有时间、有审计记录
```

对应到本系统：

```text
HUMAN_GATE 不只是 workflow node
还必须落库为 approval request，支持列表、查询、审计
```

### 3.4 RPA / Agent 自动化系统

常见设计：

```text
机器人可以自动执行低风险步骤
涉及外部提交、删除、付款、发布时暂停等人
```

对应到本系统：

```text
HUMAN_GATE 应和 risk_level / side_effect_level 结合
```

---

## 4. 推荐命名

统一使用：

```text
builtin:human_gate
```

对应 artifact 类型：

```text
HUMAN_GATE_REQUEST
```

对应 approval 类型：

```text
human_gate
```

推荐状态语义：

```text
WAITING_FOR_HUMAN_GATE
```

如果当前系统已有 `WAITING_FOR_APPROVAL`，第一版可以先复用底层状态，但 UI 和文档上建议展示为 Human Gate。

---

## 5. Workflow 写法

需求分析 workflow 应改为：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: requirement_analysis_with_human_gate
  version: 1
  name: 需求分析与人工确认
  description: 生成需求分析包，并通过 HUMAN_GATE 等待用户确认后再继续。
  category: engineering
  pinned: true

spec:
  entrypoint: intake

  phases:
    - id: understand
      name: 需求分析
      order: 1

    - id: gate
      name: 人工确认
      order: 2

  nodes:
    - id: intake
      uses: builtin:intake
      phase: understand

    - id: requirement_breakdown
      uses: builtin:requirement_breakdown
      phase: understand
      needs: [intake]
      with:
        instruction: |
          Analyze the user's requirement and produce a confirmation-ready package.
          Include normalized requirement, assumptions, acceptance criteria,
          implementation tasks, risks, open questions, and test plan.

    - id: confirm_requirements
      uses: builtin:human_gate
      phase: gate
      needs: [requirement_breakdown]
      with:
        gate_type: requirement_confirmation
        title: 确认需求分析结果
        prompt: |
          请确认需求分析结果是否准确，是否允许进入实现阶段。
        required_decision: single
        allowed_actions:
          - approve
          - request_changes
          - reject
        on_approve: continue
        on_request_changes: needs_human
        on_reject: needs_human
        risk_level: medium
        display_artifacts:
          - node: requirement_breakdown
            artifact_type: REQUIREMENT_PACKAGE

    - id: deliver
      uses: builtin:deliver
      phase: gate
      needs: [confirm_requirements]
```

重点是：

```yaml
uses: builtin:human_gate
```

而不是需求专用审批节点。

---

## 6. HUMAN_GATE 配置设计

建议配置 schema：

```python
class HumanGateConfig(BaseModel):
    gate_type: Literal[
        "requirement_confirmation",
        "design_review",
        "implementation_approval",
        "diff_review",
        "pr_approval",
        "deployment_approval",
        "manual_intervention",
    ] = "manual_intervention"

    title: str
    prompt: str | None = None

    risk_level: Literal["low", "medium", "high", "critical"] = "medium"

    allowed_actions: list[
        Literal["approve", "reject", "request_changes", "cancel"]
    ] = ["approve", "reject"]

    on_approve: Literal["continue"] = "continue"

    on_reject: Literal[
        "needs_human",
        "fail",
        "cancel",
    ] = "needs_human"

    on_request_changes: Literal[
        "needs_human",
        "reanalyze",
        "rerun_previous",
        "fail",
    ] = "needs_human"

    approver: str | None = None
    required_role: str | None = None

    expires_in_seconds: int | None = None

    display_artifacts: list[dict] = []
```

第一版可以只实现其中一部分字段，但字段命名应为长期能力预留空间。

---

## 7. HUMAN_GATE 节点职责

`builtin:human_gate` 不应该自己长时间等待用户。

它的职责是：

1. 收集需要人工审核的上下文。
2. 生成 `HUMAN_GATE_REQUEST` artifact。
3. 创建或触发创建 approval request。
4. 告诉外层执行器当前 workflow 需要暂停。
5. 由 Temporal `TaskWorkflow` 等待用户 signal。
6. 用户决策后，`TaskWorkflow` 继续或停止。

职责边界：

```text
HumanGate node = 创建审核点
TaskWorkflow = 等待与恢复
Approval API = 用户决策入口
UI / 通知系统 = 展示与触达用户
```

---

## 8. HUMAN_GATE Artifact 设计

节点输出 artifact：

```json
{
  "artifact_type": "HUMAN_GATE_REQUEST",
  "payload": {
    "gate_type": "requirement_confirmation",
    "title": "确认需求分析结果",
    "prompt": "请确认需求分析结果是否准确，是否允许进入实现阶段。",
    "risk_level": "medium",
    "allowed_actions": [
      "approve",
      "request_changes",
      "reject"
    ],
    "display_artifacts": [
      {
        "node": "requirement_breakdown",
        "artifact_type": "REQUIREMENT_PACKAGE"
      }
    ],
    "blocking": true,
    "resume_supported": true,
    "on_approve": "continue",
    "on_request_changes": "needs_human",
    "on_reject": "needs_human"
  }
}
```

该 artifact 用于：

1. 驱动 UI 展示。
2. 创建 approval request。
3. 记录 workflow 运行时间线。
4. 支撑后续审计与排查。

---

## 9. Approval Request 设计

底层可以继续复用现有 `approval_requests` 表，但语义上将其视为 `HUMAN_GATE` 的实例。

建议 metadata：

```json
{
  "kind": "HUMAN_GATE",
  "gate_type": "requirement_confirmation",
  "task_id": "task_123",
  "workflow_run_id": "run_456",
  "node_id": "confirm_requirements",
  "artifact_id": "artifact_789",
  "resume_target": "task_workflow",
  "risk_level": "medium",
  "allowed_actions": [
    "approve",
    "request_changes",
    "reject"
  ],
  "on_approve": "continue",
  "on_request_changes": "needs_human",
  "on_reject": "needs_human"
}
```

审批主记录：

```json
{
  "id": "approval_123",
  "type": "human_gate",
  "status": "PENDING",
  "title": "确认需求分析结果",
  "summary": "请确认需求分析结果是否允许进入实现阶段",
  "task_id": "task_123",
  "workflow_run_id": "run_456",
  "created_at": "...",
  "expires_at": null,
  "decided_by": null,
  "decision": null,
  "decision_reason": null
}
```

---

## 10. 用户审核动作

第一版建议支持三个动作：

```text
approve
request_changes
reject
```

### 10.1 Approve

含义：

```text
确认通过，workflow 可以继续。
```

API 可设计为：

```http
POST /human-gates/{gate_id}/approve
```

或复用现有：

```http
POST /approval-requests/{approval_request_id}/approve
```

body：

```json
{
  "decided_by": "user@example.com",
  "reason": "需求分析确认无误，可以进入实现"
}
```

结果：

```text
approval_request -> APPROVED
TaskWorkflow receives signal
task -> RUNNING
workflow continues next step
```

### 10.2 Request Changes

含义：

```text
不是彻底拒绝，而是要求 agent 根据反馈修改分析结果。
```

API：

```http
POST /human-gates/{gate_id}/request-changes
```

body：

```json
{
  "decided_by": "user@example.com",
  "reason": "验收标准需要增加权限控制、异常处理和性能要求"
}
```

第一版结果：

```text
approval_request -> REQUEST_CHANGES
task -> NEEDS_HUMAN
```

第二版可以自动进入：

```text
rerun requirement_breakdown with feedback
```

### 10.3 Reject

含义：

```text
不允许继续，当前任务应停止或进入人工处理。
```

API：

```http
POST /human-gates/{gate_id}/reject
```

body：

```json
{
  "decided_by": "user@example.com",
  "reason": "该需求暂不实现"
}
```

结果：

```text
approval_request -> REJECTED
task -> NEEDS_HUMAN / CANCELLED / FAILED
workflow stops
```

---

## 11. 状态机设计

### 11.1 Task / WorkflowRun 状态

推荐状态流：

```text
RUNNING
  -> WAITING_FOR_HUMAN_GATE
      -> APPROVED
          -> RUNNING
      -> REQUEST_CHANGES
          -> NEEDS_HUMAN 或 REANALYZING
      -> REJECTED
          -> NEEDS_HUMAN / CANCELLED / FAILED
      -> EXPIRED
          -> NEEDS_HUMAN
```

如果为了兼容现有系统，可以映射为：

```text
WAITING_FOR_HUMAN_GATE -> WAITING_FOR_APPROVAL
```

但 UI、文档和新接口建议使用 `HUMAN_GATE` 语义。

### 11.2 Human Gate 状态

```text
PENDING
APPROVED
REQUEST_CHANGES
REJECTED
EXPIRED
CANCELLED
SUPERSEDED
```

其中 `REQUEST_CHANGES` 很重要。真实系统中，用户更多时候不是“拒绝”，而是“需要修改后再来”。

---

## 12. TaskWorkflow 如何处理 HUMAN_GATE

第一版建议仍然采用 pipeline step 边界暂停。

流程：

```text
workflow step 跑完
  -> 检测是否产生 HUMAN_GATE_REQUEST
  -> 创建 approval request
  -> task 状态进入 WAITING_FOR_HUMAN_GATE
  -> TaskWorkflow wait signal
  -> 用户决策后继续或停止
```

伪代码：

```python
for step in plan.get("steps", []):
    started = await workflow.execute_activity(
        "start_pipeline_step",
        args=[task_id, step["step_order"], results],
        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
        retry_policy=SHORT_RETRY,
    )

    result = await workflow.execute_activity(
        "run_task_graph_for_workflow_run",
        args=[task_id, started["workflow_run_id"]],
        start_to_close_timeout=GRAPH_ACTIVITY_TIMEOUT,
        retry_policy=GRAPH_RETRY,
    )

    result = await workflow.execute_activity(
        "complete_pipeline_step",
        result,
        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
        retry_policy=SHORT_RETRY,
    )

    results.append(result)

    human_gate = result.get("human_gate")
    if human_gate:
        await workflow.execute_activity(
            "mark_task_waiting_for_human_gate",
            args=[task_id, human_gate["approval_request_id"]],
            start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
            retry_policy=SHORT_RETRY,
        )

        self._human_gate_decision = None

        await workflow.wait_condition(
            lambda: self._human_gate_decision is not None
        )

        decision = self._human_gate_decision

        if decision["action"] == "approve":
            await workflow.execute_activity(
                "mark_task_running_after_human_gate",
                args=[task_id, human_gate["approval_request_id"]],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            continue

        if decision["action"] == "request_changes":
            return await workflow.execute_activity(
                "mark_task_needs_human_after_human_gate",
                args=[
                    task_id,
                    human_gate["approval_request_id"],
                    decision.get("reason"),
                ],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )

        if decision["action"] == "reject":
            return await workflow.execute_activity(
                "mark_task_needs_human_after_human_gate",
                args=[
                    task_id,
                    human_gate["approval_request_id"],
                    decision.get("reason"),
                ],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
```

---

## 13. TaskWorkflow Signal 设计

新增 signal：

```python
@workflow.signal
async def submit_human_gate_decision(self, decision: dict) -> None:
    self._human_gate_decision = decision
```

approve payload：

```json
{
  "type": "human_gate_decision",
  "approval_request_id": "approval_123",
  "gate_type": "requirement_confirmation",
  "action": "approve",
  "decided_by": "user@example.com",
  "reason": "需求分析确认无误，可以进入实现"
}
```

request changes payload：

```json
{
  "type": "human_gate_decision",
  "approval_request_id": "approval_123",
  "gate_type": "requirement_confirmation",
  "action": "request_changes",
  "decided_by": "user@example.com",
  "reason": "请增加权限、异常和性能验收标准"
}
```

reject payload：

```json
{
  "type": "human_gate_decision",
  "approval_request_id": "approval_123",
  "gate_type": "requirement_confirmation",
  "action": "reject",
  "decided_by": "user@example.com",
  "reason": "该需求暂不实现"
}
```

---

## 14. UI 设计

### 14.1 项目级 Human Gate 列表

```text
Human Gates / 待人工确认

- [需求分析确认] 实现任务筛选功能
  风险：Medium
  状态：Pending
  创建时间：2026-07-13 10:30

- [发 PR 前确认] 修复工作流失败问题
  风险：High
  状态：Pending
  创建时间：2026-07-13 11:20
```

### 14.2 任务详情页 Human Gate 卡片

```text
┌──────────────────────────────────────────────┐
│ HUMAN_GATE：确认需求分析结果                   │
├──────────────────────────────────────────────┤
│ Gate Type：requirement_confirmation           │
│ 风险等级：Medium                              │
│ 当前状态：Pending                             │
│ Workflow Run：run_123                         │
├──────────────────────────────────────────────┤
│ 审核说明                                      │
│ 请确认需求分析结果是否准确，是否允许进入实现阶段。 │
├──────────────────────────────────────────────┤
│ 需求分析摘要                                  │
│ - 目标：支持任务列表按状态、负责人、优先级筛选   │
│ - 假设：已有用户权限模型                       │
│ - 风险：分页和筛选条件组合可能影响查询性能       │
├──────────────────────────────────────────────┤
│ 验收标准                                      │
│ 1. 用户可以按状态筛选                          │
│ 2. 用户可以按负责人筛选                        │
│ 3. 筛选条件刷新后保留                          │
├──────────────────────────────────────────────┤
│ 实现拆解                                      │
│ 1. 扩展任务查询 API                            │
│ 2. 增加前端筛选组件                            │
│ 3. 增加 API 和 UI 测试                         │
├──────────────────────────────────────────────┤
│ [确认并继续] [要求修改] [拒绝]                 │
└──────────────────────────────────────────────┘
```

按钮语义：

```text
确认并继续 -> approve
要求修改   -> request_changes
拒绝       -> reject
```

---

## 15. HUMAN_GATE 与风险策略结合

第一版可以显式在 YAML 中写 `human_gate`。

长期建议支持 policy 自动触发或自动插入：

```yaml
human_gate_policy:
  require_gate_when:
    - risk_level >= medium
    - side_effect_level >= write
    - touches:
        - "migrations/**"
        - "infra/**"
    - command_side_effect: true
    - confidence < 0.8
```

执行时：

```text
低风险：自动继续
中风险：任务创建者确认
高风险：maintainer 确认
critical：多人确认
```

但 MVP 先做显式节点即可。

---

## 16. MVP 边界

第一版明确支持：

```text
1. YAML 中可写 builtin:human_gate
2. human_gate 可用于 requirement_confirmation
3. human_gate 生成 HUMAN_GATE_REQUEST artifact
4. 系统创建 approval_request
5. UI 展示 Human Gate 卡片
6. 支持 approve / request_changes / reject
7. approve 后 TaskWorkflow 继续
8. request_changes / reject 后进入 NEEDS_HUMAN
9. 所有决策有审计记录
```

第一版暂不支持：

```text
1. 任意节点中途 resume
2. 多个 human_gate 串联等待
3. 多人审批
4. 复杂角色审批
5. 直接编辑 artifact
6. 自动重新需求分析
7. policy 自动插入 human_gate
```

但命名和数据结构应为这些能力预留空间。

---

## 17. 需要改动的核心模块

### 17.1 Workflow / Node

新增：

```text
builtin:human_gate
```

注册到默认 `NodeRegistry`。

新增 config schema：

```text
HumanGateConfig
```

新增 artifact type：

```text
HUMAN_GATE_REQUEST
```

### 17.2 Workflow YAML

新增或替换为：

```text
requirement_analysis_with_human_gate_v1.yaml
```

### 17.3 Activity / Graph result

需要在 workflow run 完成后识别：

```text
是否产生 HUMAN_GATE_REQUEST artifact
```

并返回：

```json
{
  "status": "WAITING_FOR_HUMAN_GATE",
  "human_gate": {
    "approval_request_id": "approval_123",
    "gate_type": "requirement_confirmation",
    "node_id": "confirm_requirements"
  }
}
```

如果当前 `GraphResult.status` 不方便扩展，第一版可以让 `complete_pipeline_step` 返回这个结构。

### 17.4 Repository

可以先复用现有 approval request 读写能力。

也可以新增语义化方法：

```text
create_human_gate_request
list_human_gate_requests
approve_human_gate
request_changes_human_gate
reject_human_gate
```

底层仍可写入 `approval_requests`。

### 17.5 API

可以先复用：

```http
GET /projects/{project_id}/approval-requests
POST /approval-requests/{id}/approve
POST /approval-requests/{id}/reject
```

但建议新增更语义化的别名：

```http
GET /projects/{project_id}/human-gates
GET /tasks/{task_id}/human-gates
POST /human-gates/{id}/approve
POST /human-gates/{id}/request-changes
POST /human-gates/{id}/reject
```

### 17.6 Temporal

`TaskWorkflow` 新增：

```python
submit_human_gate_decision
```

API 在审批后 signal 该 workflow。

---

## 18. 测试建议

### 18.1 节点测试

```text
human_gate 节点生成 HUMAN_GATE_REQUEST artifact
artifact 包含 gate_type / allowed_actions / risk_level
artifact 包含 display_artifacts
requirement_confirmation 能引用 requirement package
```

### 18.2 Workflow YAML 测试

```text
requirement_analysis_with_human_gate_v1.yaml 能被加载
validator 通过
human_gate 配置合法
```

### 18.3 Repository 测试

```text
创建 human gate request
approve 后状态变 APPROVED
request_changes 后状态变 REQUEST_CHANGES
reject 后状态变 REJECTED
重复决策返回冲突
```

### 18.4 API 测试

```text
GET /tasks/{task_id}/human-gates 返回 pending gate
POST approve 后 signal TaskWorkflow
POST request-changes 后 task NEEDS_HUMAN
POST reject 后 task NEEDS_HUMAN
```

### 18.5 Temporal 测试

```text
pipeline step 生成 HUMAN_GATE_REQUEST
TaskWorkflow 进入 WAITING_FOR_HUMAN_GATE
approve signal 后继续下一 step
request_changes signal 后停止并 NEEDS_HUMAN
reject signal 后停止并 NEEDS_HUMAN
```

---

## 19. 推荐落地顺序

### Phase 1：HUMAN_GATE MVP

1. 新增 `builtin:human_gate`。
2. 新增 `HUMAN_GATE_REQUEST` artifact。
3. 新增 `requirement_analysis_with_human_gate_v1.yaml`。
4. workflow run 完成后识别 `HUMAN_GATE_REQUEST`。
5. 创建 approval request。
6. `TaskWorkflow` 等待 `submit_human_gate_decision` signal。
7. approve 后继续下一 pipeline step。
8. request_changes / reject 后进入 `NEEDS_HUMAN`。
9. UI 展示 Human Gate 卡片。
10. 记录完整审计信息。

### Phase 2：Request Changes 自动重跑

支持：

```text
request_changes with feedback
  -> rerun previous requirement_breakdown
  -> generate revised package
  -> submit HUMAN_GATE again
```

### Phase 3：通用 node-level suspend / resume

支持任意 workflow 节点中间暂停与恢复，而不局限于 pipeline step 边界。

### Phase 4：高级审批策略

支持：

```text
多人审批
角色审批
超时升级
policy 自动插入 human_gate
artifact 在线编辑与版本化
消息通知集成
审批评论
```

---

## 20. 最终方案

最终建议改为：

```text
builtin:human_gate
```

第一版具体语义：

```text
需求分析 workflow
  -> requirement_breakdown
  -> human_gate(gate_type=requirement_confirmation)
  -> 生成 HUMAN_GATE_REQUEST
  -> TaskWorkflow 进入 WAITING_FOR_HUMAN_GATE
  -> 用户在 UI/API 中 approve / request_changes / reject
  -> approve 后继续实现
  -> request_changes / reject 后进入 NEEDS_HUMAN
```

该方案优点：

1. 当前需求分析确认可以落地。
2. 命名符合长期平台能力。
3. 后续设计确认、代码审核、PR 审核、部署审核都能复用。
4. 与真实 CI/CD、PR Review、RPA、ServiceNow 类系统的人工审核模式一致。
5. 避免现在做需求专用节点，后续再重构成通用人工审核。

---

## 21. End-to-End Workflow Stages

前面的设计主要覆盖了第一阶段：

```text
需求分析
  -> HUMAN_GATE(requirement_confirmation)
  -> 用户确认
```

但完整的 agent delivery workflow 不应只停在需求确认。`requirement_confirmation` 只是第一个 gate，后续还应围绕方案、实现、验证、代码变更、PR、合并、部署等阶段设计不同类型的 `HUMAN_GATE`。

推荐完整链路：

```text
Requirement Analysis
  -> HumanGate(requirement_confirmation)
  -> Design / Implementation Planning
  -> Optional HumanGate(design_review)
  -> Agent Implementation
  -> Verification / Auto-Fix Loop
  -> HumanGate(diff_review)
  -> PR / Merge / Deploy
  -> Optional HumanGate(pr_approval / merge_approval / deployment_approval)
  -> Delivery Report
```

更展开的阶段：

```text
阶段 1：需求分析
  -> HUMAN_GATE：确认需求

阶段 2：技术方案 / 实现计划
  -> HUMAN_GATE：确认方案，可选

阶段 3：自动实现
  -> 通常自动执行，高风险操作可触发 HUMAN_GATE

阶段 4：验证 / 测试 / 自修复
  -> 失败多次后 HUMAN_GATE：人工介入

阶段 5：变更审核
  -> HUMAN_GATE：确认 diff / 是否允许发 PR

阶段 6：PR / 合并 / 发布
  -> HUMAN_GATE：合并或发布前确认，可选但高风险场景必须有

阶段 7：交付总结
  -> 自动生成结果报告
```

---

## 22. 阶段 1：需求分析与确认

这是当前 MVP 的核心阶段。

目标：把用户原始需求转化为结构化需求包。

产出 artifact：

```text
REQUIREMENT_PACKAGE
```

建议内容：

```text
原始需求
标准化需求
假设条件
开放问题
验收标准
实现拆解
风险点
测试计划
```

对应 gate：

```yaml
gate_type: requirement_confirmation
```

用户动作：

```text
approve          -> 进入后续阶段
request_changes  -> 补充反馈，第一版进入 NEEDS_HUMAN，后续可重新分析
reject           -> 停止或进入 NEEDS_HUMAN
```

---

## 23. 阶段 2：技术方案 / 实现计划

需求确认后，不建议立即写代码。更稳妥的做法是先生成实现方案。

目标：把确认后的需求包转为可执行实现计划。

产出 artifact：

```text
IMPLEMENTATION_PLAN
```

建议内容：

```text
影响范围
需要修改的文件 / 模块
数据模型变化
API 变化
前端变化
测试策略
风险点
回滚方案
执行顺序
```

示例 workflow：

```yaml
metadata:
  id: implementation_planning
  version: 1
  name: 实现方案规划

spec:
  entrypoint: plan_implementation

  nodes:
    - id: plan_implementation
      uses: builtin:agent_plan
      with:
        input_artifacts:
          - REQUIREMENT_PACKAGE

    - id: design_gate
      uses: builtin:human_gate
      needs: [plan_implementation]
      with:
        gate_type: design_review
        title: 确认实现方案
        prompt: 请确认该实现方案是否合理，是否允许进入编码阶段。
        allowed_actions:
          - approve
          - request_changes
          - reject
        risk_level: medium
        display_artifacts:
          - node: plan_implementation
            artifact_type: IMPLEMENTATION_PLAN
```

是否每次都要 `design_review` gate，应由风险决定：

```text
低风险需求：跳过 design_review gate
中风险需求：任务创建者确认
高风险需求：maintainer 确认
```

示例：

```text
只改文档 / 小 UI 文案 -> 可跳过
涉及数据库迁移 / 权限 / 架构变更 -> 必须确认方案
```

---

## 24. 阶段 3：自动实现

目标：根据 `REQUIREMENT_PACKAGE` 和 `IMPLEMENTATION_PLAN` 自动实现。

产出 artifact：

```text
PATCH
DIFF_SUMMARY
IMPLEMENTATION_LOG
CHANGED_FILES
```

示例 workflow：

```yaml
metadata:
  id: agent_implementation
  version: 1
  name: 自动实现

spec:
  entrypoint: implement

  nodes:
    - id: implement
      uses: builtin:agent_implement_in_worktree
      with:
        input_artifacts:
          - REQUIREMENT_PACKAGE
          - IMPLEMENTATION_PLAN

    - id: summarize_diff
      uses: builtin:diff_summary
      needs: [implement]
```

这个阶段通常不需要固定人工审核，因为需求和方案已确认。但应支持策略型 gate：

```text
如果 agent 准备执行高风险命令 -> HUMAN_GATE(command_approval)
如果变更文件数量超过阈值 -> HUMAN_GATE(implementation_approval)
如果涉及 migrations / infra / auth -> HUMAN_GATE(implementation_approval)
如果要安装新依赖 -> HUMAN_GATE(command_approval)
```

长期可以通过 policy 自动触发，第一版可以先仅支持显式节点。

---

## 25. 阶段 4：验证 / 测试 / 自修复

实现后必须进入验证阶段。

目标：运行测试、lint、类型检查、smoke check，并允许 agent 尝试自动修复。

产出 artifact：

```text
TEST_RESULT
VERIFY_RESULT
FAILURE_ANALYSIS
FIX_ATTEMPT_LOG
```

推荐流程：

```text
run tests
  -> 如果通过：进入 diff review
  -> 如果失败：agent 尝试修复
  -> 修复后再验证
  -> 连续失败 N 次：进入 HUMAN_GATE(manual_intervention)
```

对应 gate：

```yaml
gate_type: manual_intervention
```

用户应看到：

```text
失败命令
失败日志摘要
agent 已尝试修复次数
agent 的失败原因分析
建议下一步
```

用户动作可以设计为：

```text
continue_auto_fix  -> 继续让 agent 修复
request_changes    -> 用户补充指导，后续重新执行
reject / cancel    -> 停止任务
```

第一版可以简化为：

```text
request_changes / reject -> NEEDS_HUMAN
```

---

## 26. 阶段 5：变更审核 Diff Review

这是完整交付链路中非常重要的阶段，类似 GitHub PR Review。

目标：在实现和验证通过后，让用户确认代码变更是否可以进入 PR / merge / delivery。

产出 artifact：

```text
DIFF_REVIEW_PACKAGE
```

建议内容：

```text
变更摘要
修改文件列表
关键 diff
测试结果
风险点
需求符合性
未解决问题
```

对应 gate：

```yaml
gate_type: diff_review
```

示例：

```yaml
- id: diff_review_gate
  uses: builtin:human_gate
  needs: [verify]
  with:
    gate_type: diff_review
    title: 确认代码变更
    prompt: 请审核本次代码变更和测试结果，确认是否允许创建 PR。
    allowed_actions:
      - approve
      - request_changes
      - reject
    risk_level: high
    display_artifacts:
      - node: summarize_diff
        artifact_type: DIFF_SUMMARY
      - node: verify
        artifact_type: VERIFY_RESULT
```

用户动作：

```text
approve          -> 创建 PR / 进入交付
request_changes  -> 带反馈回到实现阶段
reject           -> 停止或进入 NEEDS_HUMAN
```

这对应真实系统里的：

```text
GitHub PR Review
CI/CD manual approval
变更管理审批
```

---

## 27. 阶段 6：PR / 合并 / 发布

这个阶段取决于系统定位。

### 27.1 如果目标是创建 PR

流程：

```text
diff_review approve
  -> create PR
  -> deliver PR link
```

可以选择两种模式：

```text
设计 A：创建 PR 前在系统内人工确认 diff
设计 B：自动创建 PR，然后走 GitHub reviewer 审核
```

如果已经依赖 GitHub PR Review，系统内可以不重复做过重审批，只需把 PR 链接交付出去。

### 27.2 如果目标是自动合并

必须有更高等级 gate：

```yaml
gate_type: merge_approval
```

用户确认：

```text
允许合并到 master / main
```

### 27.3 如果目标是部署

必须有部署 gate：

```yaml
gate_type: deployment_approval
```

部署前应展示：

```text
发布内容
影响范围
目标环境
回滚方案
测试结果
监控指标
审批人
```

原则：

```text
创建 PR 可以是中风险动作
自动合并是高风险动作
生产部署是 critical 风险动作
```

---

## 28. 阶段 7：交付总结

最后应有 deliver 阶段。

目标：生成最终报告。

产出 artifact：

```text
DELIVERY_REPORT
```

建议内容：

```text
需求摘要
最终实现内容
修改文件
测试结果
人工审批记录
PR 链接
遗留问题
后续建议
```

这一阶段通常不需要人工审核。

---

## 29. Pipeline 版本设计

在当前系统中，建议先用 pipeline step 表达完整流程，不急着实现任意节点 resume。

长期自然形态：

```text
Pipeline Step 1:
  requirement_analysis_with_human_gate

Pipeline Step 2:
  implementation_planning

Pipeline Step 3:
  agent_implementation_and_verification

Pipeline Step 4:
  diff_review_with_human_gate

Pipeline Step 5:
  pr_or_delivery
```

如果当前 pipeline 暂时固定或更适合三段式，可以先压缩成：

```text
Step 1：需求分析 + requirement_confirmation gate

Step 2：方案规划 + 自动实现 + 验证

Step 3：diff_review gate + PR / deliver
```

长期建议放宽 pipeline step 数量限制，让 workflow 更自然地表达完整交付过程。

---

## 30. 多个 HUMAN_GATE 的 TaskWorkflow 设计

后续阶段会出现多个 gate，例如：

```text
requirement_confirmation
design_review
diff_review
deployment_approval
```

因此 `TaskWorkflow` 不应只支持单个 `_human_gate_decision`，而应支持按 `approval_request_id` 匹配多个 gate。

推荐内部结构：

```python
self._human_gate_decisions: dict[str, dict] = {}
```

signal：

```python
@workflow.signal
async def submit_human_gate_decision(self, decision: dict) -> None:
    approval_request_id = decision["approval_request_id"]
    self._human_gate_decisions[approval_request_id] = decision
```

等待时：

```python
await workflow.wait_condition(
    lambda: approval_request_id in self._human_gate_decisions
)
```

第一版可以限制：

```text
同一时间只能有一个 pending HUMAN_GATE
```

但数据结构应按多个 gate 设计，避免后续重构。

---

## 31. 推荐预置 Gate Types

建议预置以下 gate type：

```text
requirement_confirmation
design_review
implementation_approval
command_approval
diff_review
pr_approval
merge_approval
deployment_approval
manual_intervention
```

| gate_type | 审核内容 | 常见动作 |
|---|---|---|
| `requirement_confirmation` | 需求理解、验收标准、开放问题 | approve / request_changes / reject |
| `design_review` | 技术方案、影响范围、风险 | approve / request_changes / reject |
| `implementation_approval` | 是否允许开始写代码或继续扩大变更 | approve / reject |
| `command_approval` | 是否允许执行高风险命令 | approve / reject |
| `diff_review` | 代码变更、测试结果、风险 | approve / request_changes / reject |
| `pr_approval` | 是否允许创建 PR | approve / reject |
| `merge_approval` | 是否允许合并 | approve / reject |
| `deployment_approval` | 是否允许发布 | approve / reject |
| `manual_intervention` | 异常处理、失败恢复 | continue / request_changes / cancel |

---

## 32. Request Changes Feedback Loops

`request_changes` 在不同阶段含义不同。

### 32.1 需求阶段

```text
request_changes -> 重新生成需求分析包
```

第一版可先处理为：

```text
request_changes -> NEEDS_HUMAN
```

### 32.2 方案阶段

```text
request_changes -> 根据反馈重新生成实现计划
```

### 32.3 Diff Review 阶段

```text
request_changes -> 把反馈交给 agent，再次修改代码
```

### 32.4 部署阶段

```text
request_changes -> 通常不自动修改，转 NEEDS_HUMAN
```

长期可以支持更细的配置：

```yaml
on_request_changes:
  action: rerun
  target_node: requirement_breakdown
  include_feedback: true
```

或：

```yaml
on_request_changes:
  action: rerun_previous
  include_feedback: true
```

第一版建议统一处理成：

```text
request_changes -> NEEDS_HUMAN
```

后续再增强为自动反馈回路。

---

## 33. 长期完整交付形态

长期理想流程：

```text
Requirement Analysis
  -> HumanGate(requirement_confirmation)
      approve -> Design
      request_changes -> Reanalyze
      reject -> Cancel / NeedsHuman

Design
  -> HumanGate(design_review, if risk >= medium)
      approve -> Implement
      request_changes -> Redesign
      reject -> NeedsHuman

Implement
  -> Verify
      pass -> DiffReview
      fail -> AutoFixLoop
      repeated_fail -> HumanGate(manual_intervention)

DiffReview
  -> HumanGate(diff_review)
      approve -> PR / Merge / Deliver
      request_changes -> ImplementWithFeedback
      reject -> NeedsHuman

PR / Merge / Deploy
  -> HumanGate(pr_approval / merge_approval / deployment_approval, if needed)
      approve -> Execute
      reject -> NeedsHuman

Deliver
  -> Done
```

这个形态里，需求确认不是终点，只是第一个 gate。`HUMAN_GATE` 是贯穿整条自动化交付链路的风险控制机制。

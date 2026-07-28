# Stage 1：需求分析与需求确认技术实现文档

> **状态：historical-snapshot（2026-07-28 标注）**
>
> 本文属于早期 HUMAN_GATE 端到端阶段设计，不代表当前完整实现状态。当前 human gate 能力已演进到统一策略、approval API 和 TaskWorkflow signal 机制；请以 `DOCS/tasks/unified-human-gate-policy.md` 和 `DOCS/tasks/README.md` 为准。

本文是 `HUMAN_GATE` 端到端交付链路的第一阶段技术实现文档，聚焦：

```text
用户创建任务
  -> 需求分析
  -> 生成 REQUIREMENT_PACKAGE
  -> HUMAN_GATE(requirement_confirmation)
  -> 用户确认 / 要求修改 / 拒绝
```

本阶段的目标不是实现代码，而是把用户的自然语言需求转化成可执行、可审核、可传递给后续阶段的结构化需求包。

---

## 1. 阶段目标

输入：

```text
Task.title
Task.description
Task.project context
已有 artifacts，可选
```

输出：

```text
REQUIREMENT_PACKAGE
HUMAN_GATE_REQUEST(gate_type=requirement_confirmation)
approval_request(type=human_gate)
```

用户确认通过后，后续阶段才能进入实现方案规划。

---

## 2. Workflow 定义

建议新增内置 workflow：

```text
requirement_analysis_with_human_gate_v1.yaml
```

示例：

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
        prompt: 请确认需求分析结果是否准确，是否允许进入实现阶段。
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

---

## 3. 节点实现

### 3.1 `builtin:intake`

职责：

- 读取 task title / description。
- 规范化输入上下文。
- 产出供后续节点使用的初始 artifact。

### 3.2 `builtin:requirement_breakdown`

职责：

- 调用 agent backend 分析需求。
- 生成 `REQUIREMENT_PACKAGE`。

建议 artifact payload：

```json
{
  "original_request": "...",
  "normalized_requirement": "...",
  "assumptions": [],
  "open_questions": [],
  "acceptance_criteria": [],
  "implementation_tasks": [],
  "risks": [],
  "test_plan": [],
  "human_approval_required": true
}
```

### 3.3 `builtin:human_gate`

本阶段使用：

```text
gate_type = requirement_confirmation
```

职责：

- 读取 `REQUIREMENT_PACKAGE`。
- 生成 `HUMAN_GATE_REQUEST` artifact。
- 标记当前 workflow step 需要暂停。
- 不在节点内部等待用户。

---

## 4. HUMAN_GATE_REQUEST Artifact

示例：

```json
{
  "artifact_type": "HUMAN_GATE_REQUEST",
  "payload": {
    "gate_type": "requirement_confirmation",
    "title": "确认需求分析结果",
    "prompt": "请确认需求分析结果是否准确，是否允许进入实现阶段。",
    "risk_level": "medium",
    "allowed_actions": ["approve", "request_changes", "reject"],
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

---

## 5. Approval Request 落库

当 workflow run 完成后，activity 或 `complete_pipeline_step` 应识别 `HUMAN_GATE_REQUEST` 并创建 approval request。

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
  "allowed_actions": ["approve", "request_changes", "reject"],
  "on_approve": "continue",
  "on_request_changes": "needs_human",
  "on_reject": "needs_human"
}
```

---

## 6. TaskWorkflow 行为

本阶段结束后，`TaskWorkflow` 进入等待：

```text
RUNNING
  -> WAITING_FOR_HUMAN_GATE
```

伪代码：

```python
result = await workflow.execute_activity("complete_pipeline_step", graph_result)
human_gate = result.get("human_gate")
if human_gate:
    await workflow.execute_activity(
        "mark_task_waiting_for_human_gate",
        args=[task_id, human_gate["approval_request_id"]],
    )
    await workflow.wait_condition(
        lambda: human_gate["approval_request_id"] in self._human_gate_decisions
    )
```

用户操作后：

```text
approve          -> task RUNNING，进入 Stage 2
request_changes  -> task NEEDS_HUMAN，一期停止；后续可重新分析
reject           -> task NEEDS_HUMAN / CANCELLED
```

---

## 7. API

建议支持：

```http
GET /tasks/{task_id}/human-gates
POST /human-gates/{id}/approve
POST /human-gates/{id}/request-changes
POST /human-gates/{id}/reject
```

第一版也可以复用现有 approval API：

```http
GET /projects/{project_id}/approval-requests?status=PENDING
POST /approval-requests/{id}/approve
POST /approval-requests/{id}/reject
```

但 `request_changes` 建议新增语义化接口。

---

## 8. UI

任务详情页展示 Human Gate 卡片：

```text
HUMAN_GATE：确认需求分析结果
Gate Type：requirement_confirmation
风险等级：Medium
状态：Pending

需求分析摘要
验收标准
实现拆解
风险点
测试计划

[确认并继续] [要求修改] [拒绝]
```

---

## 9. 测试建议

### 节点测试

- `requirement_breakdown` 生成 `REQUIREMENT_PACKAGE`。
- `human_gate` 生成 `HUMAN_GATE_REQUEST`。
- `display_artifacts` 能引用 `REQUIREMENT_PACKAGE`。

### Repository 测试

- 创建 `requirement_confirmation` 类型 approval request。
- approve / request_changes / reject 状态正确。
- 重复决策返回冲突或保持幂等。

### Temporal 测试

- Stage 1 完成后进入 `WAITING_FOR_HUMAN_GATE`。
- approve signal 后进入 Stage 2。
- request_changes / reject 后不继续执行后续阶段。

---

## 10. MVP 与后续增强

MVP：

```text
request_changes -> NEEDS_HUMAN
reject -> NEEDS_HUMAN
approve -> continue
```

后续增强：

```text
request_changes -> rerun requirement_breakdown with feedback
```

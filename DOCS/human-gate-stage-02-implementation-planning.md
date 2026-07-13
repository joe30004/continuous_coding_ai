# Stage 2：技术方案 / 实现计划技术实现文档

本文是 `HUMAN_GATE` 端到端交付链路的第二阶段技术实现文档，聚焦：

```text
已确认的 REQUIREMENT_PACKAGE
  -> 生成 IMPLEMENTATION_PLAN
  -> 可选 HUMAN_GATE(design_review)
  -> 用户确认方案后进入自动实现
```

本阶段目标是在写代码前生成清晰、可审核、可执行的技术方案，降低后续自动实现风险。

---

## 1. 阶段目标

输入：

```text
REQUIREMENT_PACKAGE
Stage 1 approval decision
项目上下文
历史 artifacts，可选
```

输出：

```text
IMPLEMENTATION_PLAN
可选 HUMAN_GATE_REQUEST(gate_type=design_review)
```

---

## 2. 为什么需要本阶段

需求确认只回答“做什么”。实现计划阶段回答“怎么做”。

它应明确：

```text
影响范围
要修改哪些模块
是否涉及 API / DB / UI / 权限
测试怎么做
风险在哪里
是否需要人工确认技术方案
```

对于低风险任务，本阶段可自动通过；对于中高风险任务，应进入 `design_review` gate。

---

## 3. Workflow 定义

建议新增内置 workflow：

```text
implementation_planning_v1.yaml
```

示例：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: implementation_planning
  version: 1
  name: 实现方案规划
  description: 基于已确认需求包生成实现计划，并在需要时请求人工确认。
  category: engineering

spec:
  entrypoint: plan_implementation

  phases:
    - id: plan
      name: 方案规划
      order: 1
    - id: gate
      name: 方案确认
      order: 2

  nodes:
    - id: plan_implementation
      uses: builtin:agent_plan
      phase: plan
      with:
        input_artifacts:
          - REQUIREMENT_PACKAGE

    - id: design_gate
      uses: builtin:human_gate
      phase: gate
      needs: [plan_implementation]
      with:
        gate_type: design_review
        title: 确认实现方案
        prompt: 请确认该实现方案是否合理，是否允许进入编码阶段。
        allowed_actions:
          - approve
          - request_changes
          - reject
        on_approve: continue
        on_request_changes: needs_human
        on_reject: needs_human
        risk_level: medium
        display_artifacts:
          - node: plan_implementation
            artifact_type: IMPLEMENTATION_PLAN
```

如果低风险任务不需要人工确认，可以提供无 gate 版本：

```text
implementation_planning_auto_v1.yaml
```

---

## 4. `builtin:agent_plan` 节点

职责：

- 读取 `REQUIREMENT_PACKAGE`。
- 分析代码库影响面。
- 生成实现计划。
- 给出风险分级建议。
- 判断是否建议人工确认。

建议输出 artifact：

```text
IMPLEMENTATION_PLAN
```

payload 示例：

```json
{
  "summary": "...",
  "scope": {
    "backend": [],
    "frontend": [],
    "database": [],
    "tests": []
  },
  "files_likely_touched": [],
  "api_changes": [],
  "data_model_changes": [],
  "ui_changes": [],
  "security_considerations": [],
  "test_strategy": [],
  "rollback_plan": "...",
  "execution_order": [],
  "risk_level": "medium",
  "requires_design_review": true
}
```

---

## 5. `design_review` HUMAN_GATE

本阶段 gate：

```text
gate_type = design_review
```

触发策略：

```text
risk_level >= medium
涉及 database / auth / infra / migration
修改范围较大
implementation_plan 标记 requires_design_review = true
```

用户审核重点：

```text
技术方案是否合理
影响范围是否可接受
风险是否被识别
测试策略是否充分
是否允许进入编码阶段
```

用户动作：

```text
approve          -> 进入 Stage 3 自动实现
request_changes  -> 根据反馈重写实现计划，MVP 可进入 NEEDS_HUMAN
reject           -> 停止或 NEEDS_HUMAN
```

---

## 6. TaskWorkflow 行为

如果 Stage 2 产生 `HUMAN_GATE_REQUEST`：

```text
RUNNING
  -> WAITING_FOR_HUMAN_GATE(design_review)
```

approve 后进入 Stage 3。

如果没有产生 gate：

```text
Stage 2 complete -> 直接进入 Stage 3
```

注意：从本阶段开始，一个 task 生命周期内可能存在多个 gate。因此 `TaskWorkflow` 应以 `approval_request_id` 匹配决策：

```python
self._human_gate_decisions: dict[str, dict] = {}
```

---

## 7. API 与 UI

API 复用 human gate 接口：

```http
GET /tasks/{task_id}/human-gates
POST /human-gates/{id}/approve
POST /human-gates/{id}/request-changes
POST /human-gates/{id}/reject
```

UI 卡片：

```text
HUMAN_GATE：确认实现方案
Gate Type：design_review
风险等级：Medium / High

实现摘要
影响范围
计划修改文件
API / DB / UI 变化
测试策略
回滚方案

[确认并继续] [要求修改] [拒绝]
```

---

## 8. 状态与 Artifact 传递

Stage 2 成功后，后续阶段必须能读取：

```text
REQUIREMENT_PACKAGE
IMPLEMENTATION_PLAN
```

如果用户确认了 design gate，应记录：

```text
approval_request.status = APPROVED
approval_request.decision_reason
approval_request.decided_by
```

后续实现阶段应使用被确认的 `IMPLEMENTATION_PLAN`，而不是重新推断方案。

---

## 9. 测试建议

### 节点测试

- `agent_plan` 能生成 `IMPLEMENTATION_PLAN`。
- plan 包含 scope、risk、test_strategy。
- human gate 能展示 `IMPLEMENTATION_PLAN`。

### Workflow 测试

- 低风险计划可无 gate 直接进入下一阶段。
- 中高风险计划生成 `design_review` gate。
- approve 后进入自动实现阶段。
- request_changes / reject 后不进入实现阶段。

### API 测试

- `GET /tasks/{task_id}/human-gates` 能看到 design review gate。
- approve signal 能恢复 TaskWorkflow。

---

## 10. MVP 与后续增强

MVP：

```text
固定显示 design_review gate，或按 workflow 显式配置决定是否显示。
request_changes -> NEEDS_HUMAN
```

后续增强：

```text
根据 risk_level 自动决定是否插入 gate
request_changes -> rerun plan_implementation with feedback
支持用户选择多个设计方案
```

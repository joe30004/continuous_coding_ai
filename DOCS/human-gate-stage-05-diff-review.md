# Stage 5：变更审核 Diff Review 技术实现文档

本文是 `HUMAN_GATE` 端到端交付链路的第五阶段技术实现文档，聚焦：

```text
实现与验证完成
  -> 生成 DIFF_REVIEW_PACKAGE
  -> HUMAN_GATE(diff_review)
  -> 用户确认是否允许创建 PR / 交付
```

本阶段对应真实系统中的 GitHub PR Review、CI/CD manual approval、变更管理审批。

---

## 1. 阶段目标

输入：

```text
REQUIREMENT_PACKAGE
IMPLEMENTATION_PLAN
DIFF_SUMMARY
CHANGED_FILES
VERIFY_RESULT
TEST_RESULT
```

输出：

```text
DIFF_REVIEW_PACKAGE
HUMAN_GATE_REQUEST(gate_type=diff_review)
approval_request(type=human_gate)
```

---

## 2. 为什么需要 Diff Review

即使需求、方案和测试都通过，也不应默认直接发 PR / 合并 / 发布。

Diff Review 用于让用户确认：

```text
代码变更是否符合需求
测试结果是否可信
风险是否可接受
是否允许进入 PR / 合并 / 交付阶段
```

---

## 3. Workflow 定义

建议新增内置 workflow：

```text
diff_review_with_human_gate_v1.yaml
```

示例：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: diff_review_with_human_gate
  version: 1
  name: 变更审核与人工确认
  description: 汇总代码变更、验证结果与风险，并等待用户确认是否允许创建 PR。
  category: engineering

spec:
  entrypoint: build_diff_review_package

  phases:
    - id: review
      name: 变更审核
      order: 1
    - id: gate
      name: 人工确认
      order: 2

  nodes:
    - id: build_diff_review_package
      uses: builtin:diff_review_package
      phase: review
      with:
        input_artifacts:
          - REQUIREMENT_PACKAGE
          - IMPLEMENTATION_PLAN
          - DIFF_SUMMARY
          - VERIFY_RESULT

    - id: diff_review_gate
      uses: builtin:human_gate
      phase: gate
      needs: [build_diff_review_package]
      with:
        gate_type: diff_review
        title: 确认代码变更
        prompt: 请审核本次代码变更和测试结果，确认是否允许创建 PR。
        allowed_actions:
          - approve
          - request_changes
          - reject
        on_approve: continue
        on_request_changes: needs_human
        on_reject: needs_human
        risk_level: high
        display_artifacts:
          - node: build_diff_review_package
            artifact_type: DIFF_REVIEW_PACKAGE
```

---

## 4. `builtin:diff_review_package` 节点

职责：

- 汇总需求、方案、变更和验证结果。
- 生成用户可审核的变更包。
- 明确是否存在未解决风险。

输出 artifact：

```text
DIFF_REVIEW_PACKAGE
```

payload 示例：

```json
{
  "summary": "...",
  "requirement_coverage": [],
  "changed_files": [],
  "notable_diffs": [],
  "test_results": {
    "status": "SUCCEEDED",
    "commands": []
  },
  "risk_notes": [],
  "unresolved_issues": [],
  "recommendation": "approve_for_pr"
}
```

---

## 5. `diff_review` HUMAN_GATE

本阶段 gate：

```text
gate_type = diff_review
```

用户审核重点：

```text
变更是否符合需求
是否修改了不该修改的文件
测试是否通过
风险是否可接受
是否允许创建 PR 或交付
```

用户动作：

```text
approve          -> 进入 Stage 6 PR / merge / delivery
request_changes  -> 带反馈回到实现阶段；MVP 进入 NEEDS_HUMAN
reject           -> 停止或 NEEDS_HUMAN
```

---

## 6. TaskWorkflow 行为

本阶段通常必须等待人工确认：

```text
RUNNING
  -> WAITING_FOR_HUMAN_GATE(diff_review)
      -> approve -> RUNNING，进入 Stage 6
      -> request_changes -> NEEDS_HUMAN 或重新实现
      -> reject -> NEEDS_HUMAN / CANCELLED
```

如果系统只创建 PR，不自动合并，是否必须 diff review 可由项目策略决定。但对 agent 自动写代码系统，建议默认开启。

---

## 7. API 与 UI

API：

```http
GET /tasks/{task_id}/human-gates
POST /human-gates/{id}/approve
POST /human-gates/{id}/request-changes
POST /human-gates/{id}/reject
```

UI 卡片：

```text
HUMAN_GATE：确认代码变更
Gate Type：diff_review
风险等级：High

变更摘要
修改文件列表
关键 diff
测试结果
风险点
未解决问题

[确认并创建 PR] [要求修改] [拒绝]
```

---

## 8. Request Changes 反馈回路

MVP：

```text
request_changes -> NEEDS_HUMAN
```

后续增强：

```text
request_changes with feedback
  -> agent_implementation receives feedback
  -> 修改代码
  -> verification
  -> diff_review again
```

推荐配置形态：

```yaml
on_request_changes:
  action: rerun
  target_workflow: agent_implementation
  include_feedback: true
```

---

## 9. Artifact 传递

Stage 6 需要读取：

```text
DIFF_REVIEW_PACKAGE
DIFF_SUMMARY
VERIFY_RESULT
approval_request(decision=APPROVED)
```

如果创建 PR，PR 描述可以直接复用 `DIFF_REVIEW_PACKAGE`。

---

## 10. 测试建议

### 节点测试

- `diff_review_package` 汇总所有输入 artifacts。
- 包含 changed files、test results、risk notes。

### Human Gate 测试

- 生成 `diff_review` gate。
- approve 后进入 Stage 6。
- request_changes / reject 后不创建 PR。

### UI / API 测试

- diff review 卡片展示变更摘要和测试结果。
- approve API signal TaskWorkflow。

---

## 11. MVP 与后续增强

MVP：

```text
Diff Review 必须人工确认
approve -> 创建 PR 或进入交付
request_changes/reject -> NEEDS_HUMAN
```

后续增强：

```text
request_changes 自动回到实现阶段
支持显示 inline diff
支持按文件评论
支持与 GitHub Review 同步
```

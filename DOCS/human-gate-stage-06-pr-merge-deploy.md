# Stage 6：PR / 合并 / 发布技术实现文档

本文是 `HUMAN_GATE` 端到端交付链路的第六阶段技术实现文档，聚焦：

```text
Diff Review 通过
  -> 创建 PR / 合并 / 发布
  -> 根据风险触发 pr_approval / merge_approval / deployment_approval
```

本阶段的风险最高，因为它可能产生对外可见或难以回滚的副作用。

---

## 1. 阶段目标

输入：

```text
DIFF_REVIEW_PACKAGE
DIFF_SUMMARY
VERIFY_RESULT
CHANGED_FILES
approval_request(diff_review=APPROVED)
```

输出：

```text
PR_LINK
MERGE_RESULT，可选
DEPLOYMENT_RESULT，可选
RELEASE_NOTES，可选
HUMAN_GATE_REQUEST(pr_approval / merge_approval / deployment_approval)，可选
```

---

## 2. 三种运行模式

### 2.1 创建 PR 模式

```text
diff_review approve
  -> create PR
  -> deliver PR link
```

这是推荐 MVP。

### 2.2 自动合并模式

```text
create PR
  -> HUMAN_GATE(merge_approval)
  -> merge
```

自动合并属于高风险能力，不建议第一版默认开启。

### 2.3 自动部署模式

```text
merge / release
  -> HUMAN_GATE(deployment_approval)
  -> deploy
```

生产部署属于 critical 风险，必须人工确认。

---

## 3. Workflow 定义：创建 PR

建议新增：

```text
pr_delivery_v1.yaml
```

示例：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: pr_delivery
  version: 1
  name: 创建 PR 并交付链接
  description: 在 diff review 通过后创建 PR，并生成交付结果。
  category: engineering

spec:
  entrypoint: create_pr

  phases:
    - id: pr
      name: PR 创建
      order: 1

  nodes:
    - id: create_pr
      uses: builtin:create_pr
      phase: pr
      with:
        input_artifacts:
          - DIFF_REVIEW_PACKAGE
          - DIFF_SUMMARY
          - VERIFY_RESULT
```

输出 artifact：

```text
PR_RESULT
```

---

## 4. Workflow 定义：合并审批

如果支持自动合并，建议新增 gate：

```yaml
- id: merge_gate
  uses: builtin:human_gate
  needs: [create_pr]
  with:
    gate_type: merge_approval
    title: 确认合并
    prompt: 请确认是否允许合并到目标分支。
    allowed_actions:
      - approve
      - reject
    on_approve: continue
    on_reject: needs_human
    risk_level: high
    display_artifacts:
      - node: create_pr
        artifact_type: PR_RESULT
```

approve 后执行：

```text
builtin:merge_pr
```

---

## 5. Workflow 定义：部署审批

如果支持自动部署，必须使用：

```text
gate_type = deployment_approval
risk_level = critical
```

示例：

```yaml
- id: deployment_gate
  uses: builtin:human_gate
  with:
    gate_type: deployment_approval
    title: 确认生产发布
    prompt: 请确认是否允许发布到生产环境。
    allowed_actions:
      - approve
      - reject
    on_approve: continue
    on_reject: needs_human
    risk_level: critical
    display_artifacts:
      - node: build_release_notes
        artifact_type: RELEASE_NOTES
      - node: verify
        artifact_type: VERIFY_RESULT
```

部署前必须展示：

```text
发布内容
影响范围
目标环境
回滚方案
测试结果
监控指标
审批人
```

---

## 6. 节点职责

### 6.1 `builtin:create_pr`

职责：

- 基于当前 worktree / branch 创建 PR。
- PR 标题和描述来自 `DIFF_REVIEW_PACKAGE`。
- 附带测试结果。
- 返回 PR 链接。

输出：

```text
PR_RESULT
```

### 6.2 `builtin:merge_pr`

职责：

- 在 `merge_approval` 通过后合并 PR。
- 记录 merge commit / target branch。

输出：

```text
MERGE_RESULT
```

### 6.3 `builtin:deploy`

职责：

- 在 `deployment_approval` 通过后部署。
- 记录环境、版本、结果和回滚信息。

输出：

```text
DEPLOYMENT_RESULT
```

---

## 7. HUMAN_GATE 策略

建议风险分级：

```text
创建 PR：medium
自动合并：high
生产部署：critical
```

推荐策略：

```text
MVP：diff_review approve 后只创建 PR，不自动合并或部署
自动合并：必须 merge_approval
生产部署：必须 deployment_approval
```

---

## 8. TaskWorkflow 行为

创建 PR 模式：

```text
Stage 5 diff_review APPROVED
  -> Stage 6 create_pr
  -> Stage 7 delivery_report
```

自动合并模式：

```text
create_pr
  -> WAITING_FOR_HUMAN_GATE(merge_approval)
  -> approve -> merge_pr
```

部署模式：

```text
build_release
  -> WAITING_FOR_HUMAN_GATE(deployment_approval)
  -> approve -> deploy
```

---

## 9. API 与 UI

UI：

```text
PR 创建确认 / 合并确认 / 部署确认

PR 链接
目标分支
测试结果
发布内容
风险提示
回滚方案

[确认执行] [拒绝]
```

API 仍复用 human gate：

```http
POST /human-gates/{id}/approve
POST /human-gates/{id}/reject
```

---

## 10. 测试建议

### PR 测试

- diff review approve 后创建 PR。
- PR 描述包含需求、变更摘要、测试结果。
- 创建失败时任务进入 FAILED 或 NEEDS_HUMAN。

### Merge Gate 测试

- merge 前必须等待 `merge_approval`。
- reject 后不合并。

### Deployment Gate 测试

- deployment 前必须等待 `deployment_approval`。
- approve 后执行 deploy。
- reject 后不部署。

---

## 11. MVP 与后续增强

MVP：

```text
diff_review approve -> create PR -> delivery report
不自动 merge
不自动 deploy
```

后续增强：

```text
merge_approval
production deployment_approval
发布窗口
回滚工作流
部署后监控
与 GitHub / CI/CD 状态同步
```

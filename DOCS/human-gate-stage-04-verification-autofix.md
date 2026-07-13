# Stage 4：验证 / 测试 / 自修复技术实现文档

本文是 `HUMAN_GATE` 端到端交付链路的第四阶段技术实现文档，聚焦：

```text
代码实现完成
  -> 运行测试 / lint / typecheck / smoke
  -> 失败时自动修复
  -> 连续失败后 HUMAN_GATE(manual_intervention)
```

本阶段用于保障自动实现结果可验证，并在 agent 无法继续时升级给人工。

---

## 1. 阶段目标

输入：

```text
PATCH
CHANGED_FILES
IMPLEMENTATION_LOG
DIFF_SUMMARY
REQUIREMENT_PACKAGE
IMPLEMENTATION_PLAN
```

输出：

```text
TEST_RESULT
VERIFY_RESULT
FAILURE_ANALYSIS
FIX_ATTEMPT_LOG
可选 HUMAN_GATE_REQUEST(manual_intervention)
```

---

## 2. Workflow 定义

建议新增内置 workflow：

```text
verification_autofix_v1.yaml
```

示例：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: verification_autofix
  version: 1
  name: 验证与自动修复
  description: 运行验证命令，失败时尝试自动修复，多次失败后请求人工介入。
  category: engineering

spec:
  entrypoint: run_verification

  phases:
    - id: verify
      name: 验证
      order: 1
    - id: fix
      name: 自动修复
      order: 2
    - id: gate
      name: 人工介入
      order: 3

  nodes:
    - id: run_verification
      uses: builtin:run_tests
      phase: verify

    - id: analyze_failure
      uses: builtin:failure_analysis
      phase: fix
      needs: [run_verification]

    - id: auto_fix
      uses: builtin:agent_fix
      phase: fix
      needs: [analyze_failure]

    - id: manual_intervention_gate
      uses: builtin:human_gate
      phase: gate
      needs: [auto_fix]
      with:
        gate_type: manual_intervention
        title: 验证失败，需要人工介入
        prompt: Agent 已尝试自动修复但仍未通过验证，请确认下一步。
        allowed_actions:
          - request_changes
          - reject
          - cancel
        on_request_changes: needs_human
        on_reject: needs_human
        risk_level: high
        display_artifacts:
          - node: run_verification
            artifact_type: VERIFY_RESULT
          - node: analyze_failure
            artifact_type: FAILURE_ANALYSIS
          - node: auto_fix
            artifact_type: FIX_ATTEMPT_LOG
```

MVP 可简化为只运行验证，不做循环自动修复。

---

## 3. 验证节点

建议节点：

```text
builtin:run_tests
builtin:run_lint
builtin:run_typecheck
builtin:smoke_check
```

或者用一个聚合节点：

```text
builtin:verify
```

职责：

- 运行项目配置的验证命令。
- 捕获 stdout / stderr。
- 识别是否通过。
- 生成结构化结果。

输出：

```text
VERIFY_RESULT
TEST_RESULT
```

payload 示例：

```json
{
  "status": "FAILED",
  "commands": [
    {
      "argv": ["pytest"],
      "exit_code": 1,
      "summary": "...",
      "log_artifact_id": "artifact_log_123"
    }
  ],
  "failed_tests": [],
  "duration_seconds": 42
}
```

---

## 4. 自动修复循环

推荐流程：

```text
run verification
  -> pass: 进入 Stage 5 diff review
  -> fail: failure_analysis
  -> agent_fix
  -> run verification again
  -> pass: 进入 Stage 5
  -> fail 且 attempts < max: 继续修复
  -> fail 且 attempts >= max: HUMAN_GATE(manual_intervention)
```

MVP 可先实现：

```text
run verification
  -> pass: continue
  -> fail: NEEDS_HUMAN
```

增强版再做自动修复循环。

---

## 5. `manual_intervention` HUMAN_GATE

触发条件：

```text
验证失败
自动修复超过最大次数
失败原因不明确
agent 判断需要人工决策
```

用户应看到：

```text
失败命令
失败日志摘要
失败测试
agent 已尝试修复次数
失败原因分析
建议下一步
```

用户动作：

```text
request_changes -> 用户补充指导，MVP 进入 NEEDS_HUMAN
reject          -> 停止任务
cancel          -> 取消任务
```

后续可增加：

```text
continue_auto_fix -> 继续让 agent 修复
```

---

## 6. TaskWorkflow 行为

验证通过：

```text
Stage 4 complete -> Stage 5 diff review
```

验证失败且需要人工介入：

```text
RUNNING
  -> WAITING_FOR_HUMAN_GATE(manual_intervention)
      -> request_changes -> NEEDS_HUMAN 或重新修复
      -> reject/cancel -> NEEDS_HUMAN / CANCELLED
```

---

## 7. Artifact 传递

Stage 5 需要读取：

```text
VERIFY_RESULT
TEST_RESULT
DIFF_SUMMARY
CHANGED_FILES
```

如果验证失败并停止，也应保留：

```text
FAILURE_ANALYSIS
FIX_ATTEMPT_LOG
```

用于 UI 展示和后续人工排查。

---

## 8. UI

验证通过：

```text
验证结果：通过
命令：pytest / lint / typecheck
耗时：...
```

验证失败：

```text
HUMAN_GATE：验证失败，需要人工介入
Gate Type：manual_intervention
风险等级：High

失败命令：...
失败摘要：...
已尝试修复：2 次
建议：...

[补充指导] [拒绝] [取消]
```

---

## 9. 测试建议

### 验证节点测试

- 成功命令生成 `VERIFY_RESULT(status=SUCCEEDED)`。
- 失败命令生成 `VERIFY_RESULT(status=FAILED)`。
- 日志 artifact 正确保存。

### 自动修复测试

- 失败后触发 `failure_analysis`。
- 修复后重新验证。
- 超过最大次数后生成 `manual_intervention` gate。

### Temporal 测试

- 验证通过进入 Stage 5。
- 验证失败进入 `WAITING_FOR_HUMAN_GATE`。
- request_changes / reject 后状态正确。

---

## 10. MVP 与后续增强

MVP：

```text
运行验证
通过 -> continue
失败 -> NEEDS_HUMAN 或 manual_intervention gate
```

后续增强：

```text
自动修复循环
continue_auto_fix 动作
失败分类
测试结果趋势分析
验证策略按项目配置
```

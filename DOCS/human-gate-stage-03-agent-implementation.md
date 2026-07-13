# Stage 3：自动实现技术实现文档

本文是 `HUMAN_GATE` 端到端交付链路的第三阶段技术实现文档，聚焦：

```text
已确认的 REQUIREMENT_PACKAGE + IMPLEMENTATION_PLAN
  -> agent 自动实现
  -> 产出代码变更与变更摘要
  -> 高风险操作可触发 HUMAN_GATE
```

本阶段是 agent 真正写代码的阶段，但不建议在每次普通实现前都固定人工审核。人工审核应由风险策略触发。

---

## 1. 阶段目标

输入：

```text
REQUIREMENT_PACKAGE
IMPLEMENTATION_PLAN
Stage 1/2 approval decisions
项目代码库上下文
```

输出：

```text
PATCH
DIFF_SUMMARY
IMPLEMENTATION_LOG
CHANGED_FILES
可选 HUMAN_GATE_REQUEST(command_approval / implementation_approval)
```

---

## 2. Workflow 定义

建议新增内置 workflow：

```text
agent_implementation_v1.yaml
```

示例：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: agent_implementation
  version: 1
  name: 自动实现
  description: 基于已确认需求和实现计划在隔离工作区中完成代码修改。
  category: engineering

spec:
  entrypoint: implement

  phases:
    - id: implement
      name: 自动实现
      order: 1
    - id: summarize
      name: 变更摘要
      order: 2

  nodes:
    - id: implement
      uses: builtin:agent_implement_in_worktree
      phase: implement
      with:
        input_artifacts:
          - REQUIREMENT_PACKAGE
          - IMPLEMENTATION_PLAN

    - id: summarize_diff
      uses: builtin:diff_summary
      phase: summarize
      needs: [implement]
```

---

## 3. `builtin:agent_implement_in_worktree`

职责：

- 读取 `REQUIREMENT_PACKAGE` 和 `IMPLEMENTATION_PLAN`。
- 创建或使用隔离 worktree。
- 按计划修改代码。
- 记录执行日志。
- 产出 patch / changed files / implementation log。

建议输出 artifacts：

```text
PATCH
IMPLEMENTATION_LOG
CHANGED_FILES
```

payload 示例：

```json
{
  "changed_files": [],
  "summary": "...",
  "commands_run": [],
  "new_dependencies": [],
  "side_effects": [],
  "risk_flags": [],
  "worktree_path": "..."
}
```

---

## 4. `builtin:diff_summary`

职责：

- 汇总改动。
- 给出用户可读的变更说明。
- 为后续 diff review 阶段准备输入。

建议输出：

```text
DIFF_SUMMARY
```

payload 示例：

```json
{
  "summary": "...",
  "files_changed": [],
  "notable_changes": [],
  "risk_notes": [],
  "test_recommendations": []
}
```

---

## 5. 本阶段 HUMAN_GATE 策略

默认情况下，已通过需求确认和方案确认的普通实现不需要固定 gate。

但以下情况应触发 HUMAN_GATE：

```text
执行高风险命令
安装新依赖
修改 migrations / infra / auth / permissions
变更文件数量超过阈值
agent 计划扩大实现范围
需要访问外部服务
需要执行不可逆操作
```

对应 gate types：

```text
command_approval
implementation_approval
```

示例配置：

```yaml
- id: command_gate
  uses: builtin:human_gate
  with:
    gate_type: command_approval
    title: 确认高风险命令
    prompt: Agent 请求执行高风险命令，请确认是否允许。
    allowed_actions:
      - approve
      - reject
    risk_level: high
```

---

## 6. 风险策略输入

实现节点应输出或上报：

```text
commands_to_run
new_dependencies
files_to_modify
side_effect_level
estimated_file_change_count
risk_flags
```

后续可以由 policy 判断是否需要 gate：

```yaml
human_gate_policy:
  require_gate_when:
    - command_side_effect: true
    - new_dependency: true
    - touches:
        - "migrations/**"
        - "infra/**"
        - "auth/**"
    - file_changes > 20
```

MVP 可先不做 policy 自动插入，只在显式 workflow 中配置 gate。

---

## 7. TaskWorkflow 行为

如果实现阶段没有产生 gate：

```text
Stage 3 complete -> Stage 4 verification
```

如果产生 `command_approval` 或 `implementation_approval`：

```text
RUNNING
  -> WAITING_FOR_HUMAN_GATE
      -> approve -> RUNNING，继续实现
      -> reject -> NEEDS_HUMAN / FAILED
```

注意：如果 gate 发生在实现中途，MVP 可以限制为“实现节点结束后阶段边界处理”。真正的 node-level 中途暂停属于后续阶段能力。

---

## 8. Artifact 传递

Stage 3 完成后，Stage 4 必须读取：

```text
PATCH
CHANGED_FILES
IMPLEMENTATION_LOG
DIFF_SUMMARY
```

这些 artifacts 是验证和 diff review 的基础。

---

## 9. UI

普通自动实现阶段可展示运行日志：

```text
当前阶段：自动实现
状态：RUNNING
已修改文件：...
执行命令：...
风险提示：...
```

如果触发 gate：

```text
HUMAN_GATE：确认高风险操作
Gate Type：command_approval
风险等级：High

Agent 请求执行：...
原因：...
影响：...

[允许执行] [拒绝]
```

---

## 10. 测试建议

### 节点测试

- 实现节点能读取 `REQUIREMENT_PACKAGE` 和 `IMPLEMENTATION_PLAN`。
- 输出 `CHANGED_FILES` / `IMPLEMENTATION_LOG`。
- diff summary 生成正确。

### 风险策略测试

- 新依赖触发 `command_approval`。
- 修改 migrations 触发 `implementation_approval`。
- 低风险文档改动不触发 gate。

### Temporal 测试

- 无 gate 时进入验证阶段。
- gate approve 后继续。
- gate reject 后停止。

---

## 11. MVP 与后续增强

MVP：

```text
自动实现阶段不默认插入 gate
只支持阶段边界后的结果处理
```

后续增强：

```text
高风险命令执行前实时 HUMAN_GATE
policy 自动插入 gate
支持 agent 实现中途暂停 / 恢复
支持限制命令白名单和权限边界
```

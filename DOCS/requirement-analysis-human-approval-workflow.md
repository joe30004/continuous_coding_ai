# 需求分析 Workflow 与人工确认设计

本文记录“需求分析 workflow 中需要用户参与确认”的设计分析，聚焦以下问题：

1. 需求分析 workflow 应如何接入现有 workflow / task / approval 架构。
2. 是否应该一步到位做通用 `human_gate` / `suspend` / `resume` 能力。
3. 人工审核应以什么方式参与。
4. 推荐的 MVP 与长期演进路线。

---

## 1. 背景与目标

目标是在任务正式进入实现前，先由系统生成一份结构化需求分析包，并让用户确认。

理想流程：

```text
用户创建任务
  -> 需求分析
  -> 生成需求分析包
  -> 等待人工确认
  -> 用户确认通过
  -> 继续实现 / 测试 / 交付
```

如果用户驳回：

```text
用户创建任务
  -> 需求分析
  -> 生成需求分析包
  -> 等待人工确认
  -> 用户驳回并填写原因
  -> 任务进入 NEEDS_HUMAN，或带反馈重新分析
```

需求分析包建议包含：

- 原始需求
- 标准化后的需求描述
- 假设条件
- 待确认问题
- 验收标准
- 实现拆解
- 风险点
- 测试计划
- 是否允许进入实现阶段

---

## 2. 现有架构约束

当前系统已经具备以下基础能力：

1. Workflow 通过 YAML 定义，由 `WorkflowDefinition` / `WorkflowSpec` / `WorkflowNodeSpec` 建模。
2. Workflow 节点通过 `NodeRegistry` 注册，节点以 `uses` 引用。
3. `TaskWorkflow` 负责 Temporal 层的长期任务编排。
4. 系统已有 `approval_requests` 表和 approve / reject API。
5. 系统已有 `WAITING_FOR_APPROVAL`、`NEEDS_HUMAN` 等状态概念。

但当前也有一些限制：

1. Workflow compiler 更偏向串行执行，节点成功后继续执行 dependent。
2. Graph 层暂不适合长时间等待用户。
3. 如果要支持任意节点中途暂停并恢复，需要 graph checkpoint / resume 能力。
4. 现有 approval API 主要服务 ProjectAgent，需要扩展为也能 signal TaskWorkflow。

因此，第一版不建议把“等待用户确认”放在 LangGraph 节点内部长时间阻塞，而应交给 Temporal workflow 层处理。

---

## 3. 推荐总体方案

推荐采用：

> **需求分析作为 pipeline 的第一阶段；需求分析完成后创建 approval request；TaskWorkflow 在 pipeline step 边界等待用户确认；确认后继续下一阶段。**

整体流程：

```text
TaskWorkflow
  ├─ Step 1: requirement_analysis_with_confirmation
  │    ├─ intake
  │    ├─ requirement_breakdown
  │    ├─ requirement_approval_request
  │    └─ deliver
  │
  ├─ 等待用户 approve / reject
  │
  ├─ 如果 approve:
  │    └─ Step 2: implementation workflow
  │
  └─ 如果 reject:
       └─ task -> NEEDS_HUMAN，记录用户反馈
```

这个方案的核心是：

- 需求分析 workflow 负责产出需求包与审批请求。
- Temporal `TaskWorkflow` 负责长期等待、signal、恢复执行。
- Approval API 负责记录用户决策。
- 后续实现 workflow 通过前序 artifacts 获取确认后的需求包。

---

## 4. Workflow 设计

建议新增内置 workflow：

```text
requirement_analysis_with_confirmation_v1.yaml
```

示例：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: requirement_analysis_with_confirmation
  version: 1
  name: 需求分析与用户确认
  description: 生成需求分析包，并等待用户确认后再允许后续执行。
  category: engineering
  pinned: true

spec:
  entrypoint: intake

  phases:
    - id: understand
      name: 需求分析
      order: 1
    - id: confirm
      name: 用户确认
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

    - id: request_confirmation
      uses: builtin:requirement_approval_request
      phase: confirm
      needs: [requirement_breakdown]
      with:
        prompt: |
          请确认以下需求分析结果是否可以进入实现阶段。
        on_reject: needs_human

    - id: deliver
      uses: builtin:deliver
      phase: confirm
      needs: [request_confirmation]
```

---

## 5. 新增节点：`builtin:requirement_approval_request`

不建议第一版直接复用现有 `manual_approval` 语义，因为它当前更像一个平台节点 / artifact 节点，不是完整的可恢复等待机制。

建议新增专用节点：

```python
class RequirementApprovalRequestConfig(BaseModel):
    prompt: str | None = None
    approver: str | None = None
    on_reject: Literal["needs_human", "fail", "reanalyze"] = "needs_human"
    expires_in_seconds: int | None = None
```

节点职责：

1. 读取前序 `requirement_breakdown` 产出的需求包。
2. 生成 `REQUIREMENT_APPROVAL_REQUEST` artifact。
3. 标记当前 workflow step 需要人工确认。
4. 不在节点函数内长时间等待用户。
5. 不直接继续实现阶段。

artifact payload 示例：

```json
{
  "type": "requirement_confirmation",
  "blocking": true,
  "resume_supported": true,
  "prompt": "请确认需求分析结果是否可以进入实现阶段",
  "requirement_package": {},
  "on_reject": "needs_human"
}
```

---

## 6. Approval Request 设计

复用现有 `approval_requests` 表。

需求确认类 approval request 建议记录：

```json
{
  "id": "approval_123",
  "type": "requirement_confirmation",
  "status": "PENDING",
  "task_id": "task_123",
  "workflow_run_id": "run_456",
  "created_at": "...",
  "decided_at": null,
  "approved_by": null,
  "decision_reason": null,
  "metadata": {
    "node_id": "request_confirmation",
    "requirement_package_artifact_id": "artifact_789",
    "resume_target": "task_workflow",
    "on_reject": "needs_human"
  }
}
```

如果现有 schema 暂时没有 `node_id` / `artifact_id` 专列，MVP 可以先放入 metadata。

---

## 7. TaskWorkflow 集成

`TaskWorkflow` 需要支持接收审批结果 signal。

示例：

```python
@workflow.signal
async def submit_approval_decision(self, decision: dict) -> None:
    self._approval_decision = decision
```

pipeline step 执行后，如果发现当前 step 需要审批：

```python
if result.get("requires_approval"):
    await workflow.execute_activity(
        "mark_task_waiting_for_approval",
        args=[task_id, result["approval_request_id"]],
    )

    self._approval_decision = None
    await workflow.wait_condition(lambda: self._approval_decision is not None)

    if self._approval_decision["decision"] == "APPROVED":
        await workflow.execute_activity(
            "mark_task_running_after_approval",
            args=[task_id, result["approval_request_id"]],
        )
        continue

    await workflow.execute_activity(
        "mark_task_needs_human_after_rejection",
        args=[
            task_id,
            result["approval_request_id"],
            self._approval_decision.get("reason"),
        ],
    )
    return {
        "task_id": task_id,
        "status": "NEEDS_HUMAN",
        "approval_request_id": result["approval_request_id"],
    }
```

审批结果驱动逻辑：

```text
POST /approval-requests/{id}/approve
  -> repository.approve_approval_request(...)
  -> signal TaskWorkflow.submit_approval_decision(...)
  -> TaskWorkflow 继续下一阶段
```

```text
POST /approval-requests/{id}/reject
  -> repository.reject_approval_request(...)
  -> signal TaskWorkflow.submit_approval_decision(...)
  -> TaskWorkflow 进入 NEEDS_HUMAN 或重新分析
```

---

## 8. 状态流转

任务状态建议：

```text
CREATED
  -> RUNNING
  -> WAITING_FOR_APPROVAL
  -> RUNNING
  -> SUCCEEDED
```

如果用户驳回：

```text
CREATED
  -> RUNNING
  -> WAITING_FOR_APPROVAL
  -> NEEDS_HUMAN
```

如果系统错误：

```text
CREATED
  -> RUNNING
  -> FAILED
```

Approval request 状态：

```text
PENDING
  -> APPROVED
  -> REJECTED
  -> EXPIRED
```

需要同步维护：

- task status
- workflow run status
- approval request status
- node / artifact timeline

---

## 9. 人工审核参与方式

人工审核建议设计成三层：

```text
审批请求
  -> 可视化确认页 / API / 消息通知
  -> approve/reject 后 signal workflow
```

### 9.1 Web UI 审批页

推荐作为主入口。

项目级待审批列表：

```http
GET /projects/{project_id}/approval-requests?status=PENDING
```

任务详情页审批卡片：

```text
当前状态：WAITING_FOR_APPROVAL

需要你确认：需求分析结果

[确认并继续] [驳回并填写原因]
```

审批卡片建议展示：

```text
┌──────────────────────────────────────────────┐
│ 当前需要确认：需求分析结果                     │
├──────────────────────────────────────────────┤
│ 任务：实现 xxx 功能                            │
│ Workflow Run：run_123                          │
│ 生成时间：2026-07-13 10:30                     │
│ 状态：等待确认                                 │
├──────────────────────────────────────────────┤
│ 标准化需求                                     │
│ ...                                            │
│                                                │
│ 假设条件                                       │
│ - ...                                          │
│                                                │
│ 验收标准                                       │
│ - ...                                          │
│                                                │
│ 实现拆解                                       │
│ - ...                                          │
│                                                │
│ 风险                                           │
│ - ...                                          │
│                                                │
│ 测试计划                                       │
│ - ...                                          │
├──────────────────────────────────────────────┤
│ [确认并继续]  [驳回并填写原因]                 │
└──────────────────────────────────────────────┘
```

### 9.2 API 审批

确认：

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

驳回：

```http
POST /approval-requests/{approval_request_id}/reject
```

body：

```json
{
  "decided_by": "user@example.com",
  "reason": "验收标准需要增加权限控制和异常场景"
}
```

### 9.3 消息通知审批

可作为 Web UI 的补充，例如飞书、Slack、邮件：

```text
任务「实现项目看板筛选功能」需要确认需求分析。

摘要：
- 目标：支持按负责人、状态、优先级筛选
- 验收标准：...
- 风险：...
- 测试计划：...

[确认并继续] [驳回并填写原因]
```

按钮背后仍然调用 approve / reject API。

### 9.4 CLI 审批

可选提供：

```bash
task-manager approvals list --project xxx
task-manager approvals show approval_123
task-manager approvals approve approval_123 --reason "OK"
task-manager approvals reject approval_123 --reason "缺少性能验收标准"
```

---

## 10. 用户确认时能否编辑需求包

### 方案一：只允许 approve / reject

用户不能直接改需求包，只能：

```text
确认通过
驳回 + 原因
```

优点：

- 实现简单
- 审计清晰
- 需求包不会被人为静默修改

缺点：

- 小修改也需要重新跑需求分析
- 交互略生硬

适合 MVP。

### 方案二：允许填写补充意见

用户驳回时填写：

```text
请增加以下要求：
1. 管理员和普通用户权限不同
2. 筛选条件需要保存在 URL 中
3. 响应时间低于 500ms
```

系统将 reason 记录到 approval request，然后任务进入：

```text
NEEDS_HUMAN
```

或二期进入：

```text
reanalyze with feedback
```

这是推荐的一期方案。

### 方案三：允许直接编辑需求分析包

用户可以直接编辑：

- 验收标准
- 实现任务
- 风险列表
- 测试计划

然后点击：

```text
保存并确认
```

优点：

- 效率高
- 用户可以直接修正 AI 输出

缺点：

- 审计复杂
- 需要区分 AI 生成内容和人工修改内容
- 后续节点要使用人工修订后的 artifact
- 需要 artifact versioning

不建议 MVP 一开始就做。

---

## 11. 一步到位做通用 human_gate 的优缺点

这里的“一步到位”是指直接实现通用 workflow 内 `human_gate` / `suspend` / `resume` 能力，让任意节点后都可以等待用户确认。

理想形态：

```yaml
nodes:
  - id: requirement_breakdown
    uses: builtin:requirement_breakdown

  - id: confirm_requirements
    uses: builtin:human_gate
    needs: [requirement_breakdown]
    with:
      prompt: 请确认需求分析结果
      on_approve: continue
      on_reject: revise_or_stop

  - id: implement
    uses: builtin:agent_implement
    needs: [confirm_requirements]
```

执行时：

```text
requirement_breakdown
  -> human_gate
  -> workflow 暂停
  -> 用户确认
  -> 从 human_gate 后面继续 implement
```

### 11.1 优点

#### 产品形态完整

用户可以在任意关键节点插入确认：

```text
需求分析后确认
设计方案后确认
修改计划后确认
代码变更前确认
测试失败后确认
发 PR 前确认
上线前确认
```

#### Workflow 语义自然

YAML 中可以直接表达：

```text
A -> B -> 用户确认 -> C -> D
```

这比把确认逻辑藏在 pipeline 外层更直观。

#### 可复用性强

通用 `human_gate` 可服务多种场景：

```yaml
- uses: builtin:human_gate
  with:
    title: 确认数据库迁移
    required_roles: ["maintainer"]
    timeout: 86400
    on_timeout: fail
```

#### 更适合复杂流程

例如：

```text
需求分析
  -> 用户确认
    -> 如果通过：实现
    -> 如果拒绝：带反馈重新分析
      -> 再次用户确认
```

#### 审计和可观测性更统一

确认点作为 workflow 节点后，可以形成完整 timeline：

```text
10:00 requirement_breakdown completed
10:01 human_gate waiting for approval
10:15 user approved
10:16 implement started
```

### 11.2 缺点

#### 改动面大

需要改：

- graph state schema
- `GraphResult.status`
- workflow compiler routing
- node wrapper
- activity 返回值
- workflow run 状态
- task 状态
- approval request 绑定
- Temporal signal
- resume 逻辑
- artifact 幂等
- 测试用例

#### graph resume 是最大难点

当前 graph 执行更接近：

```text
从 entrypoint 开始 invoke
```

但用户确认后理想上应该是：

```text
从 human_gate 后面的节点继续
```

这要求系统知道：

- 暂停时的 graph state 是什么
- 已执行过哪些节点
- 哪些 artifact 已产生
- 哪些 side effect 不能重复执行
- resume 时从哪个 node 开始
- workflow 定义更新后如何处理

#### side effect 幂等复杂

如果 resume 实现不严谨，可能导致 approve 后重复执行前序节点，进而造成：

- 重复创建 artifact
- 重复调用 API
- 重复创建任务
- 重复写文件
- 重复发消息

#### 状态机会复杂

状态会从简单的：

```text
RUNNING -> SUCCEEDED / FAILED
```

扩展为：

```text
RUNNING
WAITING_FOR_APPROVAL
APPROVED_RESUMING
REJECTED
NEEDS_HUMAN
EXPIRED
TIMED_OUT
FAILED
SUCCEEDED
```

而且要同步 task、workflow_run、node、approval_request、artifact 等多处状态。

#### Temporal 和 LangGraph 边界更难设计

合理边界应该是：

```text
Temporal 负责长生命周期等待、signal、重试
LangGraph 负责短生命周期节点执行
```

如果强行让 LangGraph 节点表达长时间等待，需要避免 activity 长时间占用 worker。

#### 测试成本高

需要覆盖：

- 确认点在第一个节点后
- 确认点在中间节点后
- 确认点在最后节点前
- approve 后继续
- reject 后停止
- reject 后重新分析
- timeout 后失败
- 重复 approve / reject
- worker 重启后恢复
- approval 已决定但 signal 丢失
- 前序节点不能重复执行
- artifact 能正确恢复

---

## 12. 推荐策略：对外抽象一步到位，内部实现分阶段

推荐采用折中方案：

> 对外抽象使用长期稳定的 `human_gate` / `requirement_approval_request` 语义；内部第一版限制它只能作为 pipeline step 末尾确认点。

也就是说：

- YAML 和 UI 上看起来是通用人工确认节点。
- 第一版执行引擎只支持阶段边界等待。
- 后续再升级为真正的 node-level suspend / resume。

第一版限制：

```text
human_gate 只能放在 pipeline step 的末尾
approve 后进入下一个 pipeline step
reject 后进入 NEEDS_HUMAN
暂不支持任意节点中间 resume
```

这样可以避免未来重命名和迁移，同时不会把第一版做得过重。

---

## 13. MVP 落地顺序

### Phase 1：可用 MVP

1. 新增 `builtin:requirement_approval_request` 节点。
2. 新增 `requirement_analysis_with_confirmation_v1.yaml`。
3. 将新 workflow 加入内置 workflow loader。
4. graph step 完成后识别 `requires_approval`。
5. `TaskWorkflow` pipeline step 间等待 approval signal。
6. approve / reject API 扩展为支持 signal TaskWorkflow。
7. task / workflow_run 状态支持 `WAITING_FOR_APPROVAL` / `NEEDS_HUMAN`。
8. 任务详情页展示需求包，并提供“确认 / 驳回并填写原因”。

### Phase 2：驳回后重新分析

支持：

```text
reject with feedback
  -> requirement_breakdown again
  -> generate revised package
  -> wait approval again
```

### Phase 3：通用 human gate

支持任意 workflow 中：

```yaml
- uses: builtin:human_gate
```

并具备真正的 suspend / resume 能力。

### Phase 4：高级审批能力

可选扩展：

- 多人审核
- 角色审批
- 超时策略
- 审批评论
- 直接编辑需求包
- artifact versioning
- 审批通知集成飞书 / Slack / 邮件

---

## 14. 测试建议

### 节点测试

验证 `requirement_approval_request`：

- 生成正确 artifact。
- payload 包含 `blocking: true`。
- payload 包含 `resume_supported: true`。
- 不直接把 graph 标记成失败。

### Workflow YAML 测试

验证：

- 新 workflow 能被解析。
- 新 workflow 能通过 validator。
- approval 节点配置符合限制。

### Repository 测试

验证：

- 创建 task-bound approval request。
- approve / reject 更新状态。
- 重复 approve / reject 返回冲突或保持幂等。

### Temporal workflow 测试

验证：

- pipeline 第一步完成后进入等待。
- approve signal 后继续下一 step。
- reject signal 后不继续执行实现 step。
- worker 重启后能恢复等待。

### API 测试

验证：

- 查询 pending approval。
- approve 后 signal TaskWorkflow。
- reject 后 task 进入 `NEEDS_HUMAN`。
- 非 pending 审批再次操作返回 409。

---

## 15. 最终建议

第一版建议实现：

```text
需求分析 workflow 生成 requirement package 和 approval request
  -> 用户在任务详情页确认或驳回
  -> approve / reject API 记录决定
  -> API signal TaskWorkflow
  -> TaskWorkflow 继续或进入 NEEDS_HUMAN
```

人工参与方式建议第一版只支持：

```text
确认并继续
驳回并填写原因
```

暂不建议第一版实现：

- 在线编辑需求包
- 多级审批
- 复杂角色权限
- 评论协作
- 任意节点中途 resume

但建议数据结构和命名预留长期演进空间，避免未来重构。
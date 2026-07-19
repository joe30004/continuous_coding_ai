# Phase 05：人审、审计与降级治理技术实现文档

本文是“需求分析、复杂度判断与任务拆分模块”的第 5 阶段技术实现文档，聚焦 Human Gate 策略、ApprovalAdapter、Agent 审计记录、降级治理、敏感信息处理和可追溯性。

本阶段依赖：

- `DOCS/tasks/requirement-planning-phase-01-core-model-and-rules.md`
- `DOCS/tasks/requirement-planning-phase-02-agent-runtime-claude-cli.md`
- `DOCS/tasks/requirement-planning-phase-03-workitem-plan-persistence-api.md`
- `DOCS/tasks/requirement-planning-phase-04-materialization-to-task.md`

---

## 1. 阶段目标

本阶段目标是确保规划结果在进入执行系统前可审查、可解释、可追踪、可降级。

核心目标：

1. 定义什么时候必须人工确认。
2. 定义独立模块与本项目审批系统的边界。
3. 记录 Agent 与规则系统的审计信息。
4. 定义 Claude CLI 失败、超时、输出错误时的降级策略。
5. 保护敏感信息，避免审计记录泄露完整输入。

---

## 2. 非目标

本阶段不做：

- 不重新实现完整 human gate workflow。
- 不设计审批前端细节。
- 不改变本项目现有 Task 执行状态机。
- 不让 Agent 直接做审批决策。
- 不让 Agent 直接 materialize 或执行任务。

---

## 3. Human Gate 策略

独立规划模块只输出人审建议，不直接实现审批系统。

核心结构：

```ts
interface HumanGate {
  required: boolean;
  reason: string;
  stage:
    | "before_plan_acceptance"
    | "before_materialization"
    | "before_execution"
    | "before_external_side_effect";
}
```

---

## 4. 人审触发规则

| 条件 | 策略 |
|---|---|
| XS / S | 通常不需要 |
| M 且方案明确 | 可选 |
| M 且需求有不确定项 | 需要 |
| L | 需要 |
| XL | 必须 |
| Agent 与规则评分差异大 | 需要 |
| 涉及数据、权限、迁移、并发、发布 | 需要 |
| 需要 materialize 到外部任务系统 | 建议需要 |
| PlanValidator 自动修正过关键结构 | 需要 |
| Agent fallback 到 RuleOnly 且任务 >= M | 需要 |

推荐默认：

```text
before_plan_acceptance:
  M 且存在 unclearPoints
  L / XL
  评分分歧较大

before_materialization:
  所有 L / XL
  所有会写入 Task / Pipeline 的计划

before_execution:
  涉及代码修改、迁移、锁、发布

before_external_side_effect:
  调用外部系统、发消息、提交 PR、部署
```

---

## 5. ApprovalAdapter

本项目集成层负责实际审批。

接口：

```ts
interface ApprovalAdapter {
  requestApproval(plan: FinalPlan, gate: HumanGate): Promise<ApprovalRequest>;
  getApprovalResult(requestId: string): Promise<ApprovalResult>;
}

interface ApprovalResult {
  status: "approved" | "rejected" | "changes_requested" | "expired";
  approver?: string;
  comment?: string;
  decidedAt?: string;
}
```

边界：

```text
requirement-planning-core:
  输出 humanGates

integration-layer:
  创建审批请求
  保存审批状态
  根据审批结果推进 WorkItem / Plan 状态
```

---

## 6. Plan 审批状态联动

建议状态流：

```text
Plan proposed
  -> awaiting approval request
  -> approved / rejected
```

WorkItem 联动：

```text
planning complete
  -> awaiting_approval
  -> approved
  -> materializing
```

规则：

- 如果 `humanGates.required = true`，不得自动 approve。
- 如果审批拒绝，Plan 状态为 `rejected`。
- 如果要求修改，应生成新 Plan 版本，不直接覆盖旧 Plan。
- 审批结果必须进入审计记录。

---

## 7. AgentRunTrace

每次 Agent 判断都要留下审计记录。

结构：

```ts
interface AgentRunTrace {
  runId: string;
  agentProvider: "claude_cli" | "rule_only" | "claude_api" | "mock";
  agentRole:
    | "requirement_analyzer"
    | "complexity_judge"
    | "plan_generator"
    | "plan_reviewer";

  promptTemplateVersion: string;
  inputHash: string;
  contextHash: string;
  outputHash: string;

  command?: string;
  workingDirectory?: string;
  permissionMode?: string;

  startedAt: string;
  finishedAt: string;
  durationMs: number;

  exitCode?: number;
  parseStatus: "success" | "failed";
  schemaValidationStatus: "success" | "failed";

  ruleScore?: ComplexityAssessment;
  agentScore?: ComplexityAssessment;
  finalScore?: ComplexityAssessment;

  fallbackUsed?: string;
}
```

---

## 8. 审计保存策略

建议至少保存：

- 输入摘要；
- 输入 hash；
- 上下文版本；
- 上下文 hash；
- 规则版本；
- Prompt 版本；
- Agent provider；
- CLI command；
- permission mode；
- 评分明细；
- Agent 输出 hash；
- 系统修正结果；
- fallback 结果；
- 人审结果。

不建议默认保存：

- 完整敏感需求文本；
- 完整 prompt；
- 完整上下文文件；
- 可能包含 token / secret 的 stdout / stderr。

可通过配置开启完整 trace，但应只在开发或受控环境使用。

---

## 9. 审计表建议

```sql
CREATE TABLE planning_agent_run_traces (
  id TEXT PRIMARY KEY,
  work_item_id TEXT,
  plan_id TEXT,
  run_id TEXT NOT NULL,
  agent_provider TEXT NOT NULL,
  agent_role TEXT NOT NULL,
  prompt_template_version TEXT,
  input_hash TEXT NOT NULL,
  context_hash TEXT,
  output_hash TEXT,
  command TEXT,
  working_directory TEXT,
  permission_mode TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL,
  duration_ms INTEGER NOT NULL,
  exit_code INTEGER,
  parse_status TEXT NOT NULL,
  schema_validation_status TEXT NOT NULL,
  rule_score_json TEXT,
  agent_score_json TEXT,
  final_score_json TEXT,
  fallback_used TEXT,
  error_summary TEXT,
  created_at TEXT NOT NULL
);
```

审批审计：

```sql
CREATE TABLE planning_approval_records (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  gate_stage TEXT NOT NULL,
  required_reason TEXT NOT NULL,
  approval_status TEXT NOT NULL,
  approver TEXT,
  comment TEXT,
  requested_at TEXT NOT NULL,
  decided_at TEXT
);
```

---

## 10. 降级策略

| 场景 | 处理 |
|---|---|
| Claude CLI 不存在 | 使用 RuleOnly |
| Claude CLI 超时 | 使用 RuleOnly，标记 `agent_timeout` |
| CLI 输出不是 JSON | 重试一次 |
| 重试仍失败 | 使用 RuleOnly，标记 `json_parse_failed` |
| schema 校验失败 | 重试一次或 RuleOnly |
| Agent 判断与规则差异过大 | 取更高复杂度，要求人审 |
| Agent 生成过度拆分 | PlanValidator 压缩计划 |
| Agent 漏掉验收标准 | PlanValidator 补齐或要求重生成 |
| PlanValidator 无法修复 | 标记 plan failed，不 materialize |

输出中应包含：

```json
{
  "agent": {
    "provider": "claude_cli",
    "status": "failed",
    "fallback_used": "rule_only"
  }
}
```

---

## 11. 复杂度分歧治理

当规则评分和 Agent 评分差异较大时：

```ts
function reconcileComplexity(ruleResult, agentResult, policy) {
  if (Math.abs(ruleResult.score - agentResult.score) >= policy.disagreementThreshold) {
    return {
      ...maxBySize(ruleResult, agentResult),
      requiresHumanReview: true,
      disagreement: {
        rule: ruleResult,
        agent: agentResult,
      },
    };
  }

  return weightedMerge(ruleResult, agentResult);
}
```

默认建议：

```text
preferConservativeSizing = true
disagreementThreshold = 3
```

即：出现明显分歧时取更高复杂度，并要求人审。

---

## 12. 敏感信息处理

### 12.1 Hash

所有输入和输出建议保存 hash：

```text
inputHash = sha256(normalized_input)
contextHash = sha256(context_json)
outputHash = sha256(agent_output_json)
```

### 12.2 摘要

保存可读摘要时应脱敏：

- token；
- password；
- secret；
- private key；
- 邮箱 / 电话等个人信息；
- 内部 URL 可按策略脱敏。

### 12.3 Trace 文件保留

Claude CLI 临时目录中的 trace 文件建议设置保留策略：

```text
success: 保留 hash + 摘要，临时文件可清理
failed: 短期保留脱敏 trace，便于排查
security sensitive: 只保留 hash
```

---

## 13. 与 Materialization 的拦截点

Phase 04 materialization 前必须检查：

```text
Plan.status == approved
Plan.validation_status == success
所有 required human gate 已 approved
无 unresolved openQuestions
无 blocking validation errors
```

否则拒绝 materialize。

---

## 14. 测试策略

单元测试：

- XS / S 默认不要求人审。
- L / XL 要求人审。
- 评分分歧超过阈值要求人审。
- Agent timeout 触发 RuleOnly。
- 非 JSON 输出触发 retry。
- retry 后仍失败触发 fallback。
- fallback metadata 写入 Plan。
- 敏感字段被脱敏。

集成测试：

- 生成 L Plan 后创建 approval request。
- 审批通过后 Plan 变 approved。
- 审批拒绝后 Plan 变 rejected。
- 未审批 Plan 无法 materialize。
- AgentRunTrace 记录完整字段。

---

## 15. 阶段交付物

本阶段交付物：

- Human gate policy evaluator；
- ApprovalAdapter 接口；
- 审批记录持久化；
- AgentRunTrace 持久化；
- fallback metadata；
- 复杂度分歧治理；
- 脱敏和 hash 工具；
- materialization precheck；
- 单元测试和集成测试。

验收标准：

- L / XL 和高风险 Plan 必须经过人审标记。
- Agent 失败不会导致规划能力整体不可用。
- 每次 Agent 调用可追踪 provider、prompt、输入 hash、输出 hash、校验状态和 fallback。
- 未满足审批要求的 Plan 不能 materialize。
- 审计记录不默认泄露敏感完整内容。

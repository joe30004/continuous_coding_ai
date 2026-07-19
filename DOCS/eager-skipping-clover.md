# Phase 02 Agent Runtime 与 Claude CLI 隔离适配实现计划

## Context

用户要求基于 `DOCS/tasks/requirement-planning-phase-02-agent-runtime-claude-cli.md` 开发实现 Phase 02。该文档用 TypeScript 风格描述接口，但当前仓库是 Python-first（未发现 TypeScript/package.json），且 Phase 01 需求规划核心已经落在 `requirement_planning/core`。本次实现目标是在不破坏现有 RuleOnly 流程与架构边界的前提下，新增 Agent Runtime 抽象、Mock/RuleOnly runtime、Claude CLI adapter、临时目录隔离、JSON/schema 校验、一次 repair retry、失败回退 RuleOnly、以及 L/XL plan review 支持。

核心原则：

- 保持 `requirement_planning.core` 纯净，不引入 Claude CLI、subprocess、app/db/workflow 依赖。
- `requirement_planning.agents` 只承载 adapter-neutral runtime contract、routing、orchestration、conversion/schema/prompt、Mock/RuleOnly runtime。
- `requirement_planning.adapters.claude_cli` 承载 Claude CLI 进程调用；允许使用 `subprocess`，但不得依赖 `app.platform_nodes`、DB、Temporal、workflow、service 层。
- Claude CLI 默认在临时 run directory 中运行，只读取显式写入的上下文文件。
- Agent 输出必须经过 JSON parse + schema validation + core dataclass conversion + `normalize_plan`/`validate_plan`。
- 任意 Agent/CLI/解析/校验失败都稳定回退到现有 `plan_requirement_rule_only`。

## Reuse Existing Code

复用以下 Phase 01 core API，不重写规则规划逻辑：

- `requirement_planning/core/types.py`
  - `RequirementInput`, `PlanningContext`, `PlanningPolicy`
  - `RequirementAnalysis`, `ComplexityAssessment`
  - `PlanDraft`, `PlanDecomposition`, `PlanStepDraft`, `DeliveryPhaseDraft`, `ProcessPhaseDraft`, `HumanGateDraft`
  - `AgentPlanMetadata`, `FinalPlan`
- `requirement_planning/core/plan_requirement.py`
  - 保持 `plan_requirement_rule_only` 不变，用作 fallback。
- `requirement_planning/core/rule_analyzer.py`
  - 复用 `analyze_requirement` 做 pre-analysis。
- `requirement_planning/core/complexity_scorer.py`
  - 复用 `score_complexity` 与既有 size/dimension 模型。
- `requirement_planning/core/complexity_reconciler.py`
  - 复用 `reconcile_complexity` 合并 L/XL 的 rule 与 agent complexity。
- `requirement_planning/core/rule_plan_generator.py`
  - 复用 `generate_rule_plan` 作为 RuleOnly runtime 和 fallback plan source。
- `requirement_planning/core/plan_normalizer.py`
  - 复用 `normalize_plan` 作为 agent plan 的最终规范化入口。
- `requirement_planning/core/plan_validator.py`
  - 复用 `validate_plan`/`raise_for_invalid` 做最终结构与策略校验。

参考但不直接 import：

- `app/platform_nodes/agent_backends/local_cli.py`
  - 借鉴 `shell=False`、stdin prompt、`claude` → `claude.cmd` fallback、`--output-format json` 的 `{result}` 提取、timeout/nonzero/empty-output 错误映射。
- `tests/test_agent_nodes.py`
  - 借鉴 subprocess mock 与 CLI fallback 测试模式。

## Implementation Steps

### 1. 新增 adapter-neutral runtime contract

创建 `requirement_planning/agents/runtime.py`：

- 定义输入 dataclass：
  - `AnalyzeRequirementInput`
  - `AssessComplexityInput`
  - `ProposePlanInput`
  - `ReviewPlanInput`
- 定义输出 dataclass：
  - `ReviewPlanOutput`
- 定义 `PlanningAgentRuntime` `Protocol`：
  - `analyze_requirement(...) -> RequirementAnalysis`
  - `assess_complexity(...) -> ComplexityAssessment`
  - `propose_plan(...) -> PlanDraft`
  - `review_plan(...) -> ReviewPlanOutput`
- 定义 adapter-neutral 错误：
  - `PlanningAgentError`
  - `PlanningAgentUnavailableError`
  - `PlanningAgentTimeoutError`
  - `PlanningAgentInvalidOutputError`

### 2. 新增 Agent routing

创建 `requirement_planning/agents/routing.py`：

- 定义 `AgentRoute` 与 `AgentRoutingPolicy`。
- 实现 `default_agent_routing_policy()`：
  - XS/S：不使用 Agent。
  - M：`requirement_analyzer` + `plan_generator`。
  - L/XL：`requirement_analyzer` + `complexity_judge` + `plan_generator` + `plan_reviewer`。
  - XL：标记 `require_human_approval=True`。
- 实现 `route_for_size(size, policy=None)`。

### 3. 新增 RuleOnly 与 Mock runtime

创建：

- `requirement_planning/agents/rule_only.py`
- `requirement_planning/agents/mock.py`

`RuleOnlyAgentRuntime`：

- `analyze_requirement` 返回 pre-analysis。
- `assess_complexity` 返回 rule complexity。
- `propose_plan` 调用 `generate_rule_plan`。
- `review_plan` 调用 `validate_plan` 并返回 `ReviewPlanOutput`。

`MockAgentRuntime`：

- 用于测试 routing/fallback。
- 支持预置 analysis/complexity/plan/review。
- 记录调用序列 `calls`。
- 支持 `fail_on` 指定某个 role 抛 `PlanningAgentError`。

### 4. 新增 agent-assisted planning orchestration

创建 `requirement_planning/agents/planner.py`：

- 定义 `AgentPlanningResult`：
  - `final_plan: FinalPlan`
  - `used_agent: bool`
  - `fallback_reason: str | None`
  - `review: ReviewPlanOutput | None`
- 实现 `plan_requirement_with_runtime(...)`：
  1. resolve `PlanningPolicy` 与 `PlanningContext`。
  2. 运行既有 preflight：`normalize_requirement` → `analyze_requirement` → `score_complexity`。
  3. 根据 rule complexity size 查 routing。
  4. XS/S 或 runtime 缺失时直接调用 `plan_requirement_rule_only`。
  5. M：调用 analyzer + plan generator，complexity 使用 rule complexity。
  6. L/XL：调用 analyzer + complexity judge，使用 `reconcile_complexity` 得到 final complexity，再调用 plan generator 和 reviewer。
  7. 对 agent plan 调用 `normalize_plan`，由 core validator 兜底。
  8. 任意 `PlanningAgentError`、conversion error、schema error、normalization/validation error、review invalid，均 fallback 到 `plan_requirement_rule_only` 并记录 `fallback_reason`。

不修改 `requirement_planning/core/plan_requirement.py`，避免 core 反向依赖 agent runtime。

### 5. 新增 conversion 与 schema validation

创建：

- `requirement_planning/agents/conversion.py`
- `requirement_planning/agents/schema_validation.py`
- `requirement_planning/agents/schemas.py`

`conversion.py`：

- 将 core dataclass 转 JSON-safe dict。
- 将 agent JSON payload 转回 core dataclass。
- Schema/prompt 使用 Python 项目一致的 snake_case。
- 防御性接受常见 camelCase alias（例如 `normalizedGoal` → `normalized_goal`, `dimensionScores` → `dimension_scores`, `deliveryPhases` → `delivery_phases`, `humanGateRequired` → `human_gate_required`）。
- Plan generator 输出中的 complexity 不作为权威值；由 orchestrator 注入 rule/reconciled complexity。

`schema_validation.py`：

- 实现小型内部 validator，避免新增依赖。
- 支持本阶段需要的 JSON Schema 子集：`type`, `required`, `properties`, `items`, `enum`, `additionalProperties: false`。
- 提供 `SchemaIssue`, `SchemaValidationError`, `validate_json_schema_instance(...)`。

`schemas.py`：

- 定义 role 输出 schema：
  - `REQUIREMENT_ANALYSIS_SCHEMA`
  - `COMPLEXITY_ASSESSMENT_SCHEMA`
  - `PLAN_DRAFT_SCHEMA`
  - `PLAN_REVIEW_SCHEMA`
- 字段以 snake_case 为准，严格拒绝未知字段。

### 6. 新增 prompt builders

创建 `requirement_planning/agents/prompts.py`：

- 实现 role prompt builder。
- 所有 prompt 必须包含 Phase 02 契约：
  - 只读取当前 run directory 中的 `input.json`, `context.json`, `planning-policy.md`, `complexity-model.md`, `output-schema.json`。
  - 不创建任务。
  - 不修改文件。
  - 不调用外部系统。
  - 不写代码、不提交 git、不访问 DB、不启动 workflow、不分配 resource lock。
  - 只输出符合 schema 的 JSON，不使用 markdown fence。
- 分别补充 analyzer/complexity judge/plan generator/reviewer 的 role-specific 要求。

### 7. 新增 Claude CLI adapter config/run directory/runner/parser/runtime

创建以下文件：

- `requirement_planning/adapters/claude_cli/config.py`
- `requirement_planning/adapters/claude_cli/run_directory.py`
- `requirement_planning/adapters/claude_cli/runner.py`
- `requirement_planning/adapters/claude_cli/output_parser.py`
- `requirement_planning/adapters/claude_cli/runtime.py`

`config.py`：

- 定义 `ClaudeCliAgentConfig`。
- 默认 command：`("claude", "-p", "--input-format", "text", "--output-format", "json", "--permission-mode", "plan")`。
- 默认 `working_directory_mode="temporary"`。
- 默认 `timeout_seconds=300`, `max_retries=1`。
- 不要求 `ANTHROPIC_API_KEY`，让 Claude CLI 自行处理登录/OAuth/profile/env auth。

`run_directory.py`：

- 默认在 temp root 创建：`requirement-planning-runs/{run_id}/`。
- 写入：
  - `input.json`
  - `context.json`
  - `planning-policy.md`
  - `complexity-model.md`
  - `output-schema.json`
  - `prompt.md`
  - `result.json`
  - `trace.log`

`runner.py`：

- 使用 `subprocess.run(..., shell=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=...)`。
- 通过 stdin 传 prompt。
- `cwd` 必须是 run directory，而不是 repo root。
- Windows 下 `claude` 找不到时尝试 `claude.cmd`；仅对 Claude 命令启用该 fallback。
- 映射错误：
  - missing executable → `PlanningAgentUnavailableError`
  - timeout → `PlanningAgentTimeoutError`
  - nonzero exit / empty stdout → `PlanningAgentError` / `PlanningAgentInvalidOutputError`

`output_parser.py`：

- 支持 Claude CLI JSON wrapper：stdout 为 `{"result": "..."}` 时提取 `result`。
- 支持 raw JSON stdout。
- 支持严格 JSON parse；必要时可支持 fenced JSON/单个 balanced object 提取。
- 调用 schema validator；失败抛 `PlanningAgentInvalidOutputError`。

`runtime.py`：

- 实现 `ClaudeCliAgentRuntime(PlanningAgentRuntime)`。
- 每个 role 方法：prepare run directory → 写入上下文/schema/prompt → 调 CLI → parse/validate → conversion → 返回 core dataclass。
- parse/schema/conversion 失败时，用 repair prompt 重试一次。
- CLI missing/timeout/nonzero 不做 repair retry，直接抛错给 orchestrator fallback。
- trace 记录 run id、role、command、cwd、attempts、exit code、stdout/stderr byte count、parse/schema errors、最终状态。

### 8. 更新 package exports

更新 `requirement_planning/agents/__init__.py`：

- 只导出 adapter-neutral API、routing、orchestrator、RuleOnly/Mock runtime。
- 不导出也不 import `ClaudeCliAgentRuntime`，避免 `agents` 包传递导入 `subprocess`。

更新 `requirement_planning/adapters/claude_cli/__init__.py`：

- 导出 `ClaudeCliAgentConfig`, `ClaudeCliAgentRuntime`。

保持 `requirement_planning/adapters/__init__.py` 尽量 marker-only。

## Tests

新增/修改以下测试。

### `tests/test_requirement_planning_agents.py`

覆盖 adapter-neutral orchestration：

- XS/S route 不调用 runtime。
- M route 调 analyzer + plan generator，不调 complexity judge/reviewer。
- L/XL route 调 analyzer + complexity judge + plan generator + reviewer。
- runtime 抛错 fallback 到 rule-only。
- agent plan 无效 fallback 到 rule-only。
- L/XL review invalid fallback 到 rule-only。
- 成功 agent plan 会经过 `normalize_plan` 并返回 valid `FinalPlan`。
- 不回归现有 `plan_requirement_rule_only` 行为。

### `tests/test_requirement_planning_agent_conversion.py`

覆盖 schema/conversion：

- snake_case analyzer payload 转 `RequirementAnalysis`。
- camelCase analyzer payload 被兼容。
- 缺失 complexity dimension 被拒绝。
- 非法 size enum 被拒绝。
- PlanDraft nested delivery/process/steps/human gates 转换正确。
- `additionalProperties: false` 拒绝未知字段。
- reviewer payload 转 `ReviewPlanOutput`。

### `tests/test_requirement_planning_claude_cli.py`

覆盖 Claude CLI adapter：

- `subprocess.run` 使用 `shell=False`。
- prompt 通过 stdin 传入。
- `cwd` 为临时 run directory。
- run directory 包含所有 Phase 02 文件。
- 支持 stdout wrapper `{"result": "{...json...}"}`。
- 支持 raw JSON stdout。
- `claude` missing 时尝试 `claude.cmd`。
- timeout/nonzero/empty/malformed JSON 映射到对应 agent error。
- parse/schema invalid 触发且只触发一次 repair retry。
- adapter 不检查 `ANTHROPIC_API_KEY`。

### `tests/test_requirement_planning_boundaries.py`

保持现有 boundary 约束通过；必要时仅扩展断言：

- `requirement_planning.agents` 不 import `subprocess`、`anthropic`、`app.*`。
- `requirement_planning.adapters.claude_cli` 允许本地 `subprocess`，但继续禁止 `app.db`、`app.temporal_app`、`app.services`、`app.workflows`、`app.platform_nodes`、`sqlite3`。

## Verification

实施后先跑 targeted tests：

```powershell
python -m pytest tests/test_requirement_planning_boundaries.py
python -m pytest tests/test_requirement_planning_agents.py
python -m pytest tests/test_requirement_planning_agent_conversion.py
python -m pytest tests/test_requirement_planning_claude_cli.py
```

再跑 requirement planning 全套：

```powershell
python -m pytest tests/test_requirement_planning_*.py
```

再跑相关既有 CLI/command 参考测试，确认未破坏 app-level agent 行为：

```powershell
python -m pytest tests/test_agent_nodes.py tests/test_platform_nodes.py
```

最后跑 lint 与全量测试：

```powershell
python -m ruff check requirement_planning tests/test_requirement_planning_*.py
python -m pytest
```

## Notes

- 本阶段不做 WorkItem/Plan DB 存储、审批 UI、创建项目 Task、启动 workflow、resource lock 分配、Agent 修改项目文件、多 Agent 并发编排。
- `ClaudeApiAgentRuntime` 与 `LocalModelAgentRuntime` 只保留扩展空间，不在本阶段实现。
- 如未来实现 `ClaudeApiAgentRuntime`，应使用官方 Anthropic SDK，并默认 `claude-opus-4-8`；不要把 API Tool Runner 与本阶段的 Claude CLI adapter 混用。

# Phase 07：自动化拆分、影响面预测与锁预测实现计划

## Context

本阶段基于 `DOCS/tasks/requirement-planning-phase-07-automation-impact-lock-prediction.md`，目标是在需求计划生成阶段输出更完整的 advisory hints：影响模块、可能路径、capability lock 需求、隔离建议、human gate、验证策略和多 Task 拆分建议。现有系统已具备计划生成、复杂度评估、人审策略、WorkItem Plan 持久化、多 Task materialization、执行期 lock/isolation 规划等能力；本次应把 Phase 07 的预测能力接入这些现有管线，但保持规划阶段只产出建议，不申请锁、不创建 worktree、不启动实现 Agent、不绕过 Plan approval。

## Recommended approach

### 1. 在 pure core 中新增预测模型与规则预测器

新增 `requirement_planning/core/predictions.py`，只依赖 `requirement_planning.core` 类型，不导入 `app.*`、DB、Temporal、workflow 执行模块。

实现以下结构化模型与组件：

- `AutomationPredictionBundle`：Phase 07 预测总包，包含 `affected_areas`、`affected_paths`、`capability_lock_hints`、`isolation`、`human_gate_hints`、`verification`、`task_split`、`conflicts`、`requires_human_review`、`sources`。
- `AffectedAreaPredictor`
- `AffectedPathPredictor`
- `CapabilityLockPredictor`
- `HumanGatePredictor`
- `VerificationStrategyRecommender`
- `TaskSplitRecommender`
- `build_rule_prediction_bundle(requirement, context, analysis, complexity, policy)`：规则预测总入口。
- `merge_prediction_bundles(rule, agent, policy)`：规则与 Agent 预测的保守合并。
- `apply_prediction_hints_to_plan(draft, predictions)`：把结构化预测投影到现有 Plan/Step 字段和 step metadata。

规则映射复用现有 `requirement_planning/core/rule_analyzer.py` 的关键词风格和 `requirement_planning/core/complexity_scorer.py` 的风险维度语义：

- workflow / pipeline / Temporal → `workflow`, `temporal`，路径 `app/workflows/**`, `app/temporal_app/**`，验证 `recovery`/`api`。
- task status / lifecycle → `task_lifecycle`, `db`, `api`，路径 `app/db/**`, `app/api/**`，验证 `api`/`unit`。
- lock / resource / concurrency → `resource_locks`, `scheduler`，验证 `concurrency`，human gate `before_execution`。
- worktree / branch / isolation → `isolation`，`worktree_required=true`。
- approval / human gate → `human_gate`, `approval`，验证 `manual_review`。
- UI / page / button → `frontend`, `api`，路径 `frontend/src/**`, `app/api/**`，验证 `ui`/`api`。

Capability 名称优先对齐现有 `app/workflows/models.py` 的 `CapabilityName` 词汇：`dependencies`, `database_schema`, `auth`, `ci_config`, `release`, `deployment`。文档中的非现有 capability（如 `workflow_definition`）不要直接当成可申请锁，除非同步扩展执行期能力；本阶段更适合放入风险/影响面 hint。

### 2. 扩展核心 Plan 类型用于携带 hints

修改 `requirement_planning/core/types.py`：

- 给 `PlanStepDraft` 增加 `metadata: dict[str, Any] = field(default_factory=dict)`。
- 给 `PlanDraft` 和 `FinalPlan` 增加 `prediction_hints: AutomationPredictionBundle | None = None`（或等价纯 dataclass 类型）。

保留现有兼容字段作为 API/DB 的平铺摘要：

- `PlanStepDraft.affected_areas`
- `PlanStepDraft.verification_strategy`
- `PlanStepDraft.human_gate_required`
- `PlanDraft.risks`
- `PlanDraft.human_gates`

结构化结果放在 `prediction_hints` 和每步 `metadata["automationImpactHints"]` 中，再由 `apply_prediction_hints_to_plan` 投影到上述平铺字段。

### 3. 接入 rule-only 计划生成流程

修改 `requirement_planning/core/plan_requirement.py`：

现有流程：

```text
normalize_requirement -> analyze_requirement -> score_complexity -> generate_rule_plan -> normalize_plan
```

调整为：

```text
normalize_requirement
-> analyze_requirement
-> score_complexity
-> build_rule_prediction_bundle
-> generate_rule_plan
-> apply_prediction_hints_to_plan
-> normalize_plan
```

修改 `requirement_planning/core/rule_plan_generator.py` 时保持 `generate_rule_plan` 主要负责分解计划，不把预测逻辑散落到 `_step` 中。推荐让 `generate_rule_plan` 仍创建基础 decomposition，再统一调用 `apply_prediction_hints_to_plan` 填充：

- step affected areas
- verification strategy strings
- step human gate flag
- top-level risks/human gates
- step `metadata["automationImpactHints"]`

### 4. 保守合并 Agent-assisted prediction

修改 `requirement_planning/agents/runtime.py`：

- 给 `ProposePlanInput` 增加 `rule_predictions: AutomationPredictionBundle | None = None`。

修改 `requirement_planning/agents/planner.py`：

在 `plan_requirement_with_runtime` 中，最终 complexity 确定后、`runtime.propose_plan(...)` 前构建 rule predictions，并传入 `ProposePlanInput`。Agent 返回 draft 后：

1. 从 agent plan 中取 `prediction_hints`（如果有）。
2. 调用 `merge_prediction_bundles(rule_predictions, agent_predictions, policy)`。
3. 调用 `apply_prediction_hints_to_plan(draft, merged_predictions)`。
4. 再执行现有 `apply_human_gate_policy`、review、`normalize_plan`。

合并规则：

- 规则与 Agent 一致：保留一条并提高 confidence，上限 1.0。
- Agent 新增风险：加入，标记 `source="agent"`，但不能删除规则结果。
- 冲突：保留更保守结果，记录 conflict，设置 `requires_human_review=true`，增加相应 human gate。
- migration / lock / concurrency / external side effect / XL multi-task 任一出现时，强制保留对应 human gate hint。
- 预测只作为 hint，不能触发锁申请、worktree 创建或执行 Agent。

### 5. 更新 Claude CLI agent runtime 的输入、schema 与转换

修改：

- `requirement_planning/adapters/claude_cli/runtime.py`
- `requirement_planning/agents/schemas.py`
- `requirement_planning/agents/conversion.py`
- `requirement_planning/agents/mock.py`
- `requirement_planning/agents/rule_only.py`（如构造 `ProposePlanInput` 需要同步）

Claude CLI `propose_plan` run directory 输入中增加：

```json
{
  "requirement": {},
  "analysis": {},
  "complexity": {},
  "rulePredictions": {},
  "projectContext": {}
}
```

Prompt 要明确：

- 只能基于提供的 requirement/context/rulePredictions/policy/schema 输出结构化 JSON。
- 不读取项目根目录。
- 不申请锁。
- 不创建 worktree/branch。
- 不启动代码修改 Agent。
- 与规则冲突时采用更保守建议并要求人审。

Schema 侧新增严格的 `PREDICTION_HINTS_SCHEMA`，并把 `prediction_hints` 加入 `PLAN_DRAFT_SCHEMA`。转换侧：

- 扩展 `_ALIASES` 支持 `predictionHints`、`affectedPaths`、`capabilityLockHints`、`humanGateHints`、`resourceLockHints`、`isolationHints` 等常用 camelCase。
- `_step_from_payload` 解析 step `metadata`（如果 schema 允许）。
- `plan_draft_from_payload` 解析 top-level `prediction_hints`。
- `final_plan_to_plan_draft` 保留 `prediction_hints` 和 step metadata。

Claude/API 相关注意点：继续沿用项目现有 runtime 机制和本地 schema 校验；不要引入 assistant prefill、`budget_tokens` 或未配置的模型参数。若后续直接调用 Anthropic SDK，使用当前 structured output 形态 `output_config.format`，而不是 deprecated output/prefill 方式。

### 6. 项目上下文注入放在 app integration 层

新增或扩展：

- `app/integrations/requirement_planning/context_provider.py`

实现 `ProjectContextProvider.build_planning_context(requirement) -> PlanningContext`，把项目 catalog 放入 `PlanningContext.metadata["project"]`，例如：

- `moduleCatalog`
- `taskTypeCatalog`
- `riskCatalog`
- `verificationCatalog`
- `capabilityCatalog`
- `pathOwnershipCatalog`

修改 `app/db/repository.py` 的 `generate_rule_only_work_item_plan`：

- 仍从 `WorkItemRecord` 构建 `RequirementInput`。
- 调用 provider 构建 `PlanningContext`。
- 传入 `plan_requirement_rule_only(requirement, context, policy)`。

如果边界测试要求 `app/integrations/requirement_planning` 只含 marker，需要更新为：允许 app integration provider 存在，但继续断言 `requirement_planning/core` 不导入 `app.*`、DB、Temporal、FastAPI、Anthropic SDK 或 subprocess。

### 7. 使用现有 metadata 持久化，避免 DB migration

不新增数据库列，复用现有字段：

- `work_item_plans.raw_plan_json`：保存完整 `FinalPlan`，包含 `prediction_hints`。
- `work_item_plan_steps.metadata_json`：保存 `PlanStepDraft.metadata`，当前字段存在但 insert 时写 `None`。
- `task_pipeline_steps.metadata_json`：现有 `_materialized_step_metadata` 已会把 step metadata 放进 `planStepMetadata`。

修改 `app/db/repository.py`：

- `_insert_work_item_plan_steps_in_connection`：把 `step.metadata` 写入 `metadata_json`，不再固定 `None`。
- `_work_item_plan_step_from_row` 已读取 metadata，确认无需改或只做类型兜底。
- `_materialized_step_metadata` 已转发 `step.metadata` 为 `planStepMetadata`，保留并确保 Phase 07 hints 可到达 materialized pipeline steps。

### 8. 扩展 materialization preview 的 TaskSpec hints

现有 Python 等价类型是 `app/db/repository.py` 的 `TaskMaterializationSpec`。

扩展 `TaskMaterializationSpec` 可选字段：

- `affected_paths`
- `required_capabilities`
- `resource_lock_hints`
- `isolation_hints`
- `human_gate_required`
- `verification_strategy`

在 `_build_task_materialization_plan_in_connection` / `_build_materialized_single_step_pipeline_steps` 中从源 plan step metadata 派生这些字段。

修改 `app/api/routes.py` 的 `preview_project_work_item_plan_materialization` 手动序列化，增加兼容字段：

- `affectedPaths`
- `requiredCapabilities`
- `resourceLockHints`
- `isolationHints`
- `humanGateRequired`
- `verificationStrategy`

不要改名或删除已有响应字段。

### 9. 与执行期 lock/isolation 的关系

本阶段仅输出 planning hints。可以复用或对齐以下现有模型/工具的词汇，但不能调用会改变系统状态的 API：

- `app/workflows/models.py` 的 `WorkflowIsolationSpec` / `CapabilityName`
- `app/workflows/isolation.py` 的路径/lock key 纯 helper（如 `path_lock_specs_for_paths`，若确认无副作用）
- `app/temporal_app/activities.py` 的执行期 `plan_task_execution` 逻辑作为后续消费方向参考

明确不调用：

- `acquire_resource_lock`
- worktree/branch 创建逻辑
- code implementation Agent/runtime
- materialize task 的执行路径（除了 preview 中展示 hints）

## Critical files to modify

Core planning:

- `requirement_planning/core/types.py`
- `requirement_planning/core/predictions.py`（新增）
- `requirement_planning/core/plan_requirement.py`
- `requirement_planning/core/rule_plan_generator.py`
- `requirement_planning/core/plan_normalizer.py`
- `requirement_planning/core/plan_validator.py`（仅在需要校验 hint shape 时修改）
- `requirement_planning/core/__init__.py`

Agent-assisted planning:

- `requirement_planning/agents/runtime.py`
- `requirement_planning/agents/planner.py`
- `requirement_planning/agents/schemas.py`
- `requirement_planning/agents/conversion.py`
- `requirement_planning/agents/mock.py`
- `requirement_planning/agents/rule_only.py`
- `requirement_planning/adapters/claude_cli/runtime.py`

App integration/persistence/API:

- `app/integrations/requirement_planning/context_provider.py`（新增）
- `app/db/repository.py`
- `app/api/routes.py`
- `app/api/schemas.py`（如 response model 需要显式字段）

Tests:

- `tests/test_requirement_planning_predictions.py`（新增）
- `tests/test_requirement_planning_rule_only.py`
- `tests/test_requirement_planning_plan_normalization.py`
- `tests/test_requirement_planning_plan_validation.py`
- `tests/test_requirement_planning_agents.py`
- `tests/test_requirement_planning_agent_conversion.py`
- `tests/test_requirement_planning_claude_cli.py`
- `tests/test_repository.py`
- `tests/test_api_tasks.py`
- `tests/test_requirement_planning_boundaries.py` 或项目中对应边界测试文件

## Existing utilities to reuse

- `requirement_planning/core/rule_analyzer.py`：关键词、risk/context signal 风格。
- `requirement_planning/core/complexity_scorer.py`：复杂度维度与 risk signals。
- `requirement_planning/core/human_gate_policy.py` / `apply_human_gate_policy`：最终 human gate policy enforcement。
- `requirement_planning/core/plan_normalizer.py`：dedupe、policy validation；需补齐 compression 保守合并。
- `requirement_planning/agents/conversion.py` 的 `canonicalize_payload` / `to_json_safe`。
- `app/workflows/models.py` 的 `WorkflowIsolationSpec` / `CapabilityName` 词汇。
- `app/workflows/isolation.py` 的 path lock helper（只用于生成 hint，不用于申请锁）。
- `app/db/repository.py` 的 `_materialized_step_metadata`：把 plan step metadata 传递到 pipeline step metadata。

## Verification plan

先跑新增和核心测试：

```powershell
python -m pytest tests/test_requirement_planning_predictions.py tests/test_requirement_planning_rule_only.py tests/test_requirement_planning_plan_normalization.py tests/test_requirement_planning_plan_validation.py
```

Agent runtime/schema/conversion：

```powershell
python -m pytest tests/test_requirement_planning_agents.py tests/test_requirement_planning_agent_conversion.py tests/test_requirement_planning_claude_cli.py
```

Repository/API/materialization：

```powershell
python -m pytest tests/test_repository.py tests/test_api_tasks.py -k "work_item_plan or multi_task or materializ or preview"
```

Boundary tests：

```powershell
python -m pytest tests/test_requirement_planning_boundaries.py
```

Broader validation：

```powershell
python -m pytest
python -m ruff check .
```

Manual/API smoke expectation after implementation：

1. Create or use a WorkItem whose description includes workflow/resource lock/UI signals.
2. Generate plan via `POST /projects/{project_id}/work-items/{work_item_id}/plans/generate`.
3. Confirm response/raw plan includes affected areas, verification strategy, human gates, and `prediction_hints`.
4. Confirm persisted plan steps expose `metadata.automationImpactHints`.
5. Call preview materialization and confirm task specs include resource/isolation/capability hints.
6. Confirm no `resource_locks` rows are created and no worktree/branch side effects occur during plan generation or preview.

## Key risks and mitigations

- **Compression drops hints**：update `_compress_xs` / `_compress_s` to aggregate metadata, affected areas, verification strategy, human gate flags, and max risk level.
- **Capability taxonomy drift**：canonicalize to existing `CapabilityName` values; keep non-lockable concepts as risks/areas rather than lock hints.
- **Agent overrules rules**：merge must preserve rule-derived hints and only add conservative Agent hints.
- **Core/app boundary violation**：keep provider in `app/integrations/...`; core only consumes `PlanningContext` and pure dataclasses.
- **Metadata schema sprawl**：use one versioned `automationImpactHints` object with a strict local schema and camelCase API serialization.
- **Accidental side effects**：tests should assert planning/preview do not acquire locks, create worktrees, materialize tasks, or run implementation agents.

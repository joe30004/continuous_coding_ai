# 每个 wave/batch 后自动集成 PatchSet

> **状态：partial / high-risk follow-up（2026-07-28 标注）**
>
> 父执行 workflow 的 batch integration barrier 已部分落地，但真实 git integration target、target head 注入、patch apply 恢复和后续 wave base 语义仍需要端到端验证。

## Context

当前 materialized WorkItem 执行流程中，`TaskWorkflow` 只负责在隔离 worktree 中生成 `PATCH_SET`，任务状态 `SUCCEEDED` 并不表示补丁已经落盘到目标 repo。`WorkItemPlanExecutionWorkflow` 会在一批 ready task 成功后直接选择下一批 task；因此后续 wave 的 worktree 仍基于项目 default branch/base commit，而不是上一 wave 的集成结果。

用户要求改为：每个 ready wave/batch 完成后自动集成该批 task 产生的 PatchSet；集成通过并形成新的 integration head 后，才启动下一批 task，使下一 wave 基于上一 wave 已落盘代码继续工作。

## Recommended approach

实现按“实际调度 batch”作为第一阶段集成边界；当前 scheduler 的 `selected_task_ids` 是实际 ready batch，受依赖、资源锁和 capacity 影响，不一定严格等于 execution plan 的 logical wave。这样最小且更保守：每批成功就落盘，再启动下一批。后续可在 `executionWaveId` 上进一步做严格 logical wave grouping。

### 1. 在父执行 workflow 中插入 batch integration barrier

修改 `app/temporal_app/workflows.py`：

- 在 `WorkItemPlanExecutionWorkflow.run` 中维护 deterministic `wave_index` / `batch_index`。
- 每轮 `selected_task_ids` 的 child `TaskWorkflow` 全部 `normalized_status == "succeeded"` 后，不再立刻进入下一轮 select。
- 启动 child `IntegrationArbiterWorkflow.run`，传入 options：
  - `scope: "work_item_plan_batch"`
  - `producing_task_ids: selected_task_ids`
  - `require_patch_sets_for_task_ids: true`
  - `mark_work_item_completed: false`
  - `persist_integration_state: true`
  - `batch_index` / `parent_workflow_id`
- 等待 integration child 完成：
  - passed：继续下一轮 `select_work_item_plan_ready_batch`
  - needs repair / lock blocked / spec drift：block plan execution，不启动下一批
  - failed / unexpected：fail plan execution
- 保持 child task failed/blocked 的现有 fail/block 逻辑。

### 2. 让 Integration Arbiter 支持 scoped/partial integration

修改 `app/temporal_app/activities.py` 与 `app/temporal_app/workflows.py`：

- `load_integration_arbiter_context` 读取 `payload["options"]`。
- 如果 options 包含 `producing_task_ids`，只加载 `work_item_patch_sets.producing_task_id` 在该列表中的 `pending/applying` PatchSet。
- `require_patch_sets_for_task_ids=true` 时，若某个 selected task 没有对应 PatchSet，返回明确 blocker/错误，父 workflow 不继续下一批。
- 未传 scope/options 时保持手动 `POST /integration/start` 的原有 plan 级行为。
- `complete_integration_arbiter_run` 增加 `mark_work_item_completed` 控制；默认保持现有手动行为，中间 batch integration 传 `false`，避免提前把 WorkItem 标记 completed。

### 3. 修正 integration target head 推进

修改 `app/temporal_app/workflows.py` 和 `app/temporal_app/activities.py`：

- `IntegrationArbiterWorkflow.run` 中每个 patch apply 成功后，用 `apply_result.targetCommitAfter` 更新 in-memory `target.headCommit`。
- 调用 `mark_patch_set_applied` 时传更新后的 `target`。
- `mark_patch_set_applied` 将 integration run 的 `target_head_commit` 更新为最新 head。
- `complete_integration_arbiter_run` 在 full verification 通过时也应保留最终 `target_head_commit`，必要时用 verification 的 `finalCommit` 兜底。

### 4. 将 simulated apply 升级为真实 git integration target

为了让下一批 worktree 能基于真实 ref，auto batch integration 不能只产生模拟 commit 字符串。

修改 `app/temporal_app/activities.py`：

- `prepare_integration_target`：
  - 读取项目 repo 路径。
  - 优先从当前 WorkItem/Plan 最新 passed integration run 或保存的 integration state 取得上一 head。
  - 无上一 head 时从项目 default branch / PatchSet common base 开始。
  - 创建或复用 integration branch/ref，例如 `task-manager/integration/{work_item_id}/{plan_id}`。
  - 创建隔离 integration worktree，例如 `.task-manager/integration/{work_item_id}/{plan_id}/{integration_run_id}`。
  - 写入 `work_item_integration_runs.target_base_commit` 和 `target_head_commit`。
- `apply_patch_set_to_integration_target`：
  - 支持 `diffArtifactPath` 和 inline `diff` 两种来源。
  - 在 integration worktree 中执行 `git apply --check`、`git apply`、`git add`、`git commit`。
  - 返回真实 `targetCommitBefore` / `targetCommitAfter` / `targetRef`。
- 保留 simulated mode 仅用于显式测试/兼容；auto batch integration 应要求真实 git target，否则不能满足下一 wave base 语义。

### 5. 持久化并注入下一批任务的 integration base

复用现有 DB 字段和 project state，避免污染 `projects.default_branch`。

修改 `app/db/repository.py` 与 `app/temporal_app/activities.py`：

- 使用现有 `work_item_integration_runs.target_head_commit`、`target_base_commit`、`applied_patch_set_ids_json` 记录每次 batch integration 的结果。
- 使用现有 `project_state` KV 保存当前 WorkItem/Plan 的 latest integration state，例如 key：
  - `work_item_plan_integration:{work_item_id}:{plan_id}`
- value 包含：
  - `headRef`
  - `headCommit`
  - `baseRef`
  - `baseCommit`
  - `lastIntegrationRunId`
  - `appliedPatchSetIds`
- 在 `_run_task_graph_for_workflow_run` 构造 `project_context` 时，若 task 是 materialized WorkItem task，则查询该 state，并注入：
  - `project.base_ref`
  - `project.base_commit`
  - `project.integration_run_id`
  - `project.original_default_branch`
- 如果没有 integration state，则 `project.base_ref` fallback 到 `origin/{project.default_branch}` 或原 default branch 行为。

### 6. 让默认开发 workflow 使用 injected base_ref

修改：

- `app/platform_nodes/builtins/generic.py`
- `app/workflows/defaults/development_implementation_v1.yaml`

计划：

- 扩展 `_render_template` 支持：
  - `{{ project.base_ref }}`
  - `{{ project.base_commit }}`
  - `{{ project.original_default_branch }}`
- 将 `development_implementation_v1.yaml` 的 `create_worktree.with.base_branch` 从 `{{ project.default_branch }}` 改为 `{{ project.base_ref }}`。
- `git_worktree_create` 已能接受任意 branch/ref/commit 作为 base，无需大改；若模板渲染为空，仍按现有 fallback 到 default branch。

### 7. PatchSet diff 持久化/读取兼容

当前 PatchSet model 允许 inline `diff` 或 `diffArtifactPath`，但 integration apply 只接受 `diffArtifactPath`。需要修复：

- 优先最小实现：让 `load_integration_arbiter_context` 返回 PatchSet 时保留可用 diff 来源。
- 若 DB 当前未保存 inline diff，则选择一种实现：
  - 给 `work_item_patch_sets` 增加 `diff_text` 字段，并在 `create_patch_set` 保存 inline diff；或
  - 在 PatchSet 生成/投影时把 diff 写到 artifact path，填充 `diff_artifact_path`。
- `apply_patch_set_to_integration_target` 两者都支持；两者都没有时才 conflict/block。

## Critical files to modify

- `app/temporal_app/workflows.py`
  - `WorkItemPlanExecutionWorkflow.run`
  - `IntegrationArbiterWorkflow.run`
- `app/temporal_app/activities.py`
  - `load_integration_arbiter_context`
  - `prepare_integration_target`
  - `apply_patch_set_to_integration_target`
  - `mark_patch_set_applied`
  - `complete_integration_arbiter_run`
  - `_run_task_graph_for_workflow_run`
- `app/db/repository.py`
  - helpers for materialized task context / latest integration state / PatchSet diff persistence if needed
- `app/db/schema.py`
  - only if storing inline diff in DB is selected
- `app/platform_nodes/builtins/generic.py`
  - template variables for `project.base_ref` / `project.base_commit`
- `app/workflows/defaults/development_implementation_v1.yaml`
  - create worktree from `project.base_ref`
- Tests under:
  - `tests/test_temporal_activities.py`
  - `tests/test_materialized_plan_scheduler.py`
  - `tests/test_worker_runtime.py`
  - `tests/test_api_tasks.py`
  - `tests/test_platform_nodes.py`

## Verification plan

1. Unit/integration tests:
   - `python -m pytest tests/test_temporal_activities.py`
   - `python -m pytest tests/test_materialized_plan_scheduler.py`
   - `python -m pytest tests/test_worker_runtime.py`
   - `python -m pytest tests/test_api_tasks.py`
   - `python -m pytest tests/test_platform_nodes.py`
2. Add targeted tests for:
   - Batch A child tasks succeeded -> scoped Integration Arbiter starts before Batch B selection.
   - Scoped integration only applies PatchSets with `producing_task_id in selected_task_ids`.
   - Missing PatchSet blocks/fails plan execution and does not start next batch.
   - Integration failure/needs_repair blocks execution and does not start next batch.
   - Middle batch integration does not mark WorkItem completed.
   - Apply path advances `target_head_commit` after each PatchSet.
   - Next batch `git_worktree_create` uses latest integration `project.base_ref`.
   - Manual `POST /integration/start` still integrates all pending PatchSets by default.
3. End-to-end manual check:
   - Create a WorkItem with at least two dependent implementation batches.
   - Start materialized plan execution.
   - Confirm batch 0 PatchSet becomes `applied` before batch 1 starts。
   - Confirm batch 1 worktree artifact records `base_ref/base_commit` equal to batch 0 integration head。
   - Confirm final target repo/integration branch contains changes from all batches。

## Key risks

- Current `selected_task_ids` is a scheduler batch, not guaranteed to equal execution plan logical wave. This plan intentionally uses batch as integration boundary first.
- Real git apply/commit will expose existing PatchSet diff persistence gaps; diff source must be fixed before auto integration can be reliable.
- Middle integration must not update global `projects.default_branch` or prematurely set WorkItem `completed`.
- Temporal workflow code must remain deterministic; all git/DB/time operations stay inside activities.

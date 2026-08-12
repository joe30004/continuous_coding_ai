# WorkItem 全自动交付剩余修复项

## 背景

本轮已完成 WorkItem PatchSet 交付链路中的核心防线：

- agent worktree 结果优先从真实 git worktree 生成 canonical diff；
- PatchSet diff 统一规范为 `a/` / `b/` 路径协议；
- PatchSet artifact、patch queue、repository 入库前都会校验 malformed diff 和不安全路径；
- Integration Arbiter 明确使用 `git apply -p1`，避免裸 `src/...` 被错误剥离成 `features/...`；
- 存在未解决 PatchSet（如 `needs_repair`、`pending`、`rejected`、`applying`）时，WorkItem 不再被误标为 `completed`。

当前仍未完成的是完整的“冲突/验证失败后自动 repair agent 闭环”。现有系统已有 repair package 记录、retry API、PatchSet supersede 等基础能力，但还缺少从 repair package 自动生成修复任务、运行修复 agent、产出 superseding PatchSet 并重新进入 Integration Arbiter 的端到端执行链。

## 剩余目标

最终目标是：WorkItem 从创建到目标仓库最终代码落盘，全程无需人工介入。

当 Integration Arbiter 遇到以下情况时，系统应自动修复并继续集成：

1. malformed diff；
2. path strip / 路径协议不一致；
3. 正常 patch conflict；
4. targeted verification 失败；
5. full verification 失败；
6. delivery 阶段可恢复失败。

只有在自动修复次数耗尽或遇到不可恢复错误时，WorkItem 才进入 terminal failed / blocked 状态。

## 待实现项

### 1. Repair package 自动物化为修复任务

现状：

- `create_repair_work_package_for_patch()` 会创建 `work_item_repair_packages` 记录；
- repository 中已有：
  - `create_repair_work_package()`
  - `retry_repair_work_package()`
  - `mark_repair_work_package_resolved()`
  - `mark_repair_work_package_exhausted()`
- API 中已有 repair package retry 接口。

缺口：

- repair package 目前没有自动物化为 task；
- 没有自动启动 repair agent；
- 没有把 repair agent 产出的 PatchSet 关联回 repair package。

建议实现：

- 新增 activity：`materialize_repair_work_package_task`；
- 输入 repair package、失败 PatchSet、当前 integration target/head、错误上下文；
- 创建一个 materialized repair task；
- 将 `work_item_repair_packages.created_task_id` 更新为新 task id；
- repair task 的 workflow 应使用当前 integration head 作为 base。

关键文件：

- `app/db/repository.py`
- `app/temporal_app/activities.py`
- `app/temporal_app/workflows.py`
- `app/temporal_app/worker.py`

### 2. Repair task 的执行上下文

repair agent 需要拿到足够信息，才能无需人工修复：

- source PatchSet ID；
- source PatchSet diff；
- already applied PatchSet IDs；
- target head commit；
- conflict files；
- `git apply --check` stderr/stdout；
- targeted verification 命令和失败结果；
- full verification 失败结果；
- repair goal；
- max attempt / current attempt。

建议 repair task description 或 initial artifact 中包含结构化 repair context，例如：

```json
{
  "type": "REPAIR_CONTEXT",
  "sourcePatchSetIds": ["patch-..."],
  "appliedPatchSetIds": ["patch-..."],
  "targetHeadCommit": "...",
  "conflictFiles": ["src/..."],
  "failure": {
    "status": "conflict",
    "error": {"reason": "..."}
  },
  "repairGoal": "Repair PatchSet ... after integration failure"
}
```

### 3. Repair agent 产出 superseding PatchSet

repair task 成功后，需要自动生成新的 PatchSet，并 supersede 旧 PatchSet。

建议流程：

1. repair agent 在 repair worktree 上修改代码；
2. 系统从 repair worktree 生成 canonical git diff；
3. 创建新 PatchSet：
   - `supersedesPatchSetId = old_patch_set_id`；
   - `workPackageId` 可继承原 work package，或使用 repair package id；
   - `producingTaskId = repair_task_id`；
4. repository 自动将旧 PatchSet 标记为 `superseded`；
5. 调用 `mark_repair_work_package_resolved(package_id, new_patch_set_id)`；
6. 新 PatchSet 回到 pending 队列。

关键点：

- 新 PatchSet 必须经过当前已实现的 canonical diff / repository validation；
- 如果新 PatchSet 仍然 malformed，不能入队；
- repair package attempt_count 应递增。

### 4. Integration Arbiter 内置 bounded repair loop

现状：

- `IntegrationArbiterWorkflow` 遇到 apply/precheck/verification 失败后会创建 repair package；
- 默认 `stop_on_first_repair` 会返回 `needs_repair`。

缺口：

- 没有自动运行 repair task；
- 没有 retry 当前 integration run；
- 没有自动拾取 superseding PatchSet 继续 apply。

建议改为 bounded loop：

```text
for patch in ordered_patch_sets:
  for repair_attempt in range(max_repair_attempts + 1):
    precheck/apply/targeted_verify
    if success:
      mark applied
      break
    repair = create_repair_work_package_for_patch(...)
    repair_task = materialize_repair_work_package_task(repair)
    repair_result = run repair task workflow
    new_patch = resolve repair package with produced PatchSet
    patch = new_patch
  else:
    mark repair exhausted
    block/fail integration
```

注意：

- 不要无限循环；
- 每次 repair 必须记录 attempt；
- 失败原因要保留在 repair package 和 integration run error 中；
- 成功后继续当前 arbiter run 或启动新的 arbiter attempt 均可，但状态必须一致。

### 5. 区分可自动修复与不可自动修复错误

建议对失败类型做分类：

可自动修复：

- `malformed_diff`；
- `path_strip_mismatch`；
- `patch_conflict`；
- `targeted_verification_failed`；
- `full_verification_failed`。

应直接 blocked / failed 的情况：

- target repository dirty；
- integration lock 获取失败且超时；
- repo path 不存在；
- git object 不存在；
- spec drift 需要策略确认且配置为必须人工确认；
- max repair attempts exhausted。

### 6. Verification failure 自动修复

当前 targeted verification 和 full verification 失败后，应创建 repair package，并让 repair agent 基于失败结果修改代码。

需要补充：

- targeted verification 失败时，将命令、stdout、stderr、exit code 写入 repair context；
- full verification 失败时，将 full verification result 写入 repair context；
- repair task 修复后重新生成 PatchSet；
- 重新进入 Integration Arbiter。

### 7. Completion guard 继续加强

本轮已加基础 guard：只要 plan 下存在非 `applied` / `superseded` PatchSet，WorkItem 不会 completed。

后续建议进一步加强：

- 完成前确认 persisted integration state 的 `appliedPatchSetIds` 包含所有 required PatchSet；
- 确认 latest integration run 为 `passed`；
- 确认 latest full verification 为 `passed` 且 `delivery_allowed = true`；
- 确认 target repo HEAD 等于或包含 final commit；
- 确认 target repo clean；
- 确认没有 active repair package（`pending` / `materialized` / `running`）。

### 8. UI / API 状态展示

为了避免用户看到“任务成功但代码没完整落盘”，建议 UI/API 展示更细状态：

- `auto_repairing`；
- `integration_needs_repair`；
- `repair_exhausted`；
- `partially_delivered`；
- `delivery_blocked`。

Integration 页面应展示：

- 当前 repair package；
- repair attempt count；
- source PatchSet；
- produced PatchSet；
- failure reason；
- 下一步自动动作。

## 建议测试

### Unit / activity tests

- malformed diff 自动重建 / 自动进入 repair；
- path strip mismatch 自动 canonicalize 后继续；
- patch conflict 创建 repair task；
- targeted verification 失败创建 repair task；
- full verification 失败创建 repair task；
- repair package exhausted 后 integration blocked/failed；
- repair 成功后 old PatchSet superseded，新 PatchSet applied。

### Workflow tests

- Integration Arbiter repair loop 在 max attempts 内成功；
- Integration Arbiter repair attempts 耗尽后不 completed；
- WorkItemPlanExecutionWorkflow 遇到 repair 中状态不 completed；
- 所有 PatchSet applied + full verification passed 后才 completed。

### End-to-end smoke

1. 创建一个小目标仓库；
2. 创建 WorkItem，要求多 wave 修改 `src/...`；
3. 注入一个会冲突或 verification fail 的 PatchSet；
4. 确认系统自动生成 repair task；
5. 确认 repair task 产出 superseding PatchSet；
6. 确认最终目标仓库代码完整落盘；
7. 确认 WorkItem 最终才显示 `completed`。

## 优先级建议

### P0

- repair package 自动物化 task；
- repair task 产出 superseding PatchSet；
- Integration Arbiter bounded repair loop；
- repair exhausted 不 completed。

### P1

- targeted verification / full verification 自动修复；
- active repair package completion guard；
- UI 展示 repair 状态。

### P2

- 更细的 failure classification；
- repair agent prompt 优化；
- 多轮 repair 质量评估；
- 修复结果的独立 reviewer/validator。

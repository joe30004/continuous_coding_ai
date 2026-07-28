# Task Parallel Implementation Phase 09: Automated Arbiter, Repair Loop and Full Verification

## 背景

Phase 07 已验证 artifact 级 PatchSet / Arbiter report，Phase 08 已将 Patch Queue 和 apply attempts 持久化。

Phase 09 实现长期目标：Integration Arbiter 自动读取 Patch Queue、排序、应用 patch、运行 targeted tests、检测 contract drift、创建 repair WorkPackage，并在所有 patch 成功后执行 full verification。

最终链路：

```text
Spec Freeze
  -> Acceptance Test Skeleton
  -> Parallel PatchSet Production
  -> Patch Queue
  -> Integration Arbiter
  -> Repair Loop
  -> Full Verification
  -> Delivery
```

---

## 目标

1. Arbiter 自动读取 pending PatchSets。
2. Arbiter 自动计算 apply order。
3. Arbiter 自动检测 stale base commit / affected path conflict / spec drift。
4. Arbiter 在 integration worktree / branch 中自动 apply patch。
5. 每个 patch 后运行 targeted tests。
6. 冲突或测试失败时创建 repair WorkPackage。
7. repair PatchSet 可 supersede old PatchSet 并重新进入 Patch Queue。
8. 所有 patch applied 后运行 full verification。
9. full verification 成功后才允许 WorkItem 进入可交付状态。

---

## 非目标

1. 不允许无限 repair。
2. 不允许无审批改变 frozen spec。
3. 不允许 high risk patch 无 human gate 自动交付。
4. 不在主工作区直接执行破坏性 patch apply；必须使用 integration worktree / branch。
5. 不跳过最终 full verification。

---

## Arbiter Workflow

```text
1. acquire integration lock
2. load approved Spec Freeze
3. load pending PatchSets
4. validate PatchSets
5. reject/suspend invalid PatchSets
6. compute apply order
7. prepare integration worktree / branch
8. for patch in order:
     apply patch
     run targeted tests
     detect contract drift
     record PatchApplyAttempt
     if conflict/test failure/drift:
        mark needs_repair or rejected
        create repair WorkPackage
        stop or continue according to policy
9. run full verification
10. if pass:
      mark WorkItem ready/delivered
    else:
      create repair WorkPackage or rollback
11. release integration lock
```

---

## Integration Lock

Arbiter 必须持有 WorkItem/plan 级 integration lock：

```text
resourceKey: integration:{work_item_id}:{plan_id}
mode: exclusive
```

目的：

- 防止两个 Arbiter 同时 apply patch。
- 防止 worker 绕过 Arbiter 改 integration target。
- 让失败恢复可追踪。

---

## Apply Order

默认顺序：

```text
1. contract / shared types
2. DB / repository
3. API schema / routes
4. frontend / client
5. tests / docs
6. integration cleanup
```

排序输入：

- WorkPackage role。
- PatchSet declared dependencies。
- affected paths。
- risk level。
- Spec Freeze module ownership。
- previous apply attempt failures。

---

## Patch Apply Attempt

每次 patch apply 都必须记录：

```json
{
  "patchSetId": "patch-api-001",
  "integrationTaskId": "task-integration",
  "targetCommitBefore": "abc123",
  "targetCommitAfter": "def456",
  "status": "applied",
  "conflictFiles": [],
  "testCommands": ["pytest tests/test_api_work_items.py"],
  "testResult": {
    "passed": true
  },
  "error": null
}
```

失败状态：

```text
conflict
test_failed
spec_drift
stale_base
rejected
```

---

## Contract Drift Policy

Arbiter 检查：

- API endpoint 是否偏离 Spec Freeze。
- request / response schema 是否改名或同名不同义。
- DB field / table 是否未授权新增或修改。
- 状态流是否新增未批准状态。
- repository 方法签名是否偏离 contract。
- tests 是否绕过 acceptance criteria。

处理策略：

```text
No drift:
  continue apply

Declared drift:
  require human gate or spec update approval

Undeclared drift:
  reject patch or create repair WorkPackage

Reasonable drift but affects approved contract:
  pause Arbiter and require Spec Freeze update approval
```

---

## Repair WorkPackage

当 patch 无法应用或测试失败时，创建 repair WorkPackage：

```json
{
  "id": "pkg-repair-api-001",
  "role": "repair",
  "sourcePatchSetIds": ["patch-api-001"],
  "appliedPatchSetIds": ["patch-db-001"],
  "conflictFiles": ["app/api/schemas.py"],
  "failedTests": ["tests/test_api_work_items.py::test_bulk_materialization"],
  "specFreezeId": "spec-plan_xxx-v1",
  "repairGoal": "Make API patch apply cleanly after DB patch without changing frozen contract",
  "maxRepairAttempts": 2
}
```

Repair 产出的新 PatchSet：

- supersedes old PatchSet。
- 继承 original workPackageId 或使用 repair package id。
- 重新进入 Patch Queue。
- 保留 old apply attempts。

---

## Full Verification

所有 patch applied 后必须执行 full verification：

```json
{
  "workItemId": "wi_xxx",
  "planId": "plan_xxx",
  "integrationTaskId": "task_integration",
  "status": "passed",
  "commands": ["pytest"],
  "result": {},
  "finalCommit": "def456",
  "deliveryAllowed": true
}
```

规则：

```text
full verification passed:
  WorkItem 可进入 ready/delivered

full verification failed:
  创建 repair WorkPackage 或 rollback
  不允许 delivery

full verification failed but user wants delivery:
  必须 human gate
```

---

## API

建议新增：

```text
POST /projects/{project_id}/work-items/{work_item_id}/integration/start
POST /projects/{project_id}/work-items/{work_item_id}/integration/retry
POST /projects/{project_id}/work-items/{work_item_id}/integration/cancel
GET  /projects/{project_id}/work-items/{work_item_id}/integration/status
POST /projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/approve-drift
POST /projects/{project_id}/work-items/{work_item_id}/repair-work-packages/{package_id}/retry
```

---

## 关键代码触点

- `app/temporal_app/workflows.py`
  - 新增或强化 `IntegrationArbiterWorkflow`。
- `app/temporal_app/activities.py`
  - load Patch Queue。
  - apply patch。
  - run targeted tests。
  - record apply attempt。
  - create repair WorkPackage。
  - run full verification。
- `app/db/repository.py`
  - PatchSet 状态机。
  - PatchApplyAttempt 写入。
  - WorkPackage repair 创建。
  - WorkItem 状态更新。
- `app/workflows/isolation.py`
  - integration lock。
- `app/workflows/defaults/integration_merge_v1.yaml`
  - Arbiter workflow 定义。
- `app/api/schemas.py`
  - integration status / repair / drift approval schema。
- `app/api/routes.py`
  - integration start/status/retry/cancel endpoints。
- `tests/test_temporal_activities.py`
- `tests/test_worker_runtime.py`
- `tests/test_repository.py`
- `tests/test_api_tasks.py`

---

## 测试计划

### Arbiter happy path

- 两个 non-conflicting PatchSet 自动 applied。
- 每个 patch 后 targeted tests 被执行。
- full verification passed 后 WorkItem 状态更新。

### Conflict / repair tests

- 两个 conflicting PatchSet 触发 `needs_repair`。
- conflict files 被记录。
- repair WorkPackage 被创建。
- repair PatchSet supersedes old PatchSet。
- repair attempts 超限进入 human review。

### Spec drift tests

- undeclared drift 被 rejected 或 needs_repair。
- declared drift 进入 human gate。
- approved drift 更新 Spec Freeze 后可继续。

### Recovery tests

- Arbiter 中途崩溃后可根据 apply attempts 恢复。
- already applied patch 不重复 apply。
- stale base commit 被识别。
- integration lock 防止并发 Arbiter。

### Verification tests

- full verification failure 不允许 delivery。
- full verification failure 创建 repair 或 rollback。
- 用户强制 delivery 必须 human gate。

---

## 验收标准

1. Patch Queue 模式下，只有 Arbiter 能把 PatchSet 应用到 integration target。
2. 每个 PatchSet 有 apply attempt 记录。
3. 冲突不会直接导致整个 WorkItem 失败，而是进入 repair loop。
4. Spec drift 被检测，并按规则 reject / repair / human gate。
5. Full verification 是交付前强制 gate。
6. WorkItem 状态只在 full verification 成功后进入可交付状态。
7. Arbiter 可重试、可恢复、可审计。

---

## 风险与缓解

### 风险 1：自动 patch apply 破坏工作区

缓解：必须使用 isolated integration worktree / branch，并持有 integration lock。

### 风险 2：Repair Loop 无限循环

缓解：限制 repair attempts，超限进入 human review。

### 风险 3：targeted tests 不充分

缓解：targeted tests 只是 patch-level gate，最终必须 full verification。

### 风险 4：Arbiter 权限过大

缓解：高风险 drift、大量删除、verification failed delivery 都必须 human gate。

---

## 最终状态

Phase 09 完成后，系统具备完整的高安全并行开发链路：

```text
WorkItem
  -> Spec Freeze
  -> Acceptance Test Skeleton
  -> WorkPackage DAG
  -> Parallel PatchSet Production
  -> Patch Queue
  -> Integration Arbiter
  -> Repair Loop
  -> Full Verification
  -> Delivery
```

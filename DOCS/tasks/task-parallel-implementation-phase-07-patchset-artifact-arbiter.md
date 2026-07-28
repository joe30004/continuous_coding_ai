# Task Parallel Implementation Phase 07: PatchSet Artifact and Semi-automatic Integration Arbiter

> **状态：superseded / partial（2026-07-28 标注）**
>
> 本阶段的 artifact 级 PatchSet / 半自动 Arbiter 设计已被后续持久化 PatchSet、IntegrationArbiterWorkflow、drift approval 和 repair work package 机制扩展。本文保留为演进记录，当前状态以 `DOCS/tasks/README.md` 为准。

## 背景

Phase 06 已经引入 Spec Freeze 和 Acceptance Test Skeleton，解决了并行 worker 的共同规格问题。

Phase 07 开始落地 `Spec-first Patch Queue and Integration Arbiter` 的第一阶段：并行 WorkPackage 不再直接负责最终合并，而是产出结构化 `PatchSet` artifact；Integration Arbiter 先以半自动方式读取 PatchSet、排序、检测冲突和生成集成报告。

本阶段不新增 PatchSet 表，先用 artifact 验证流程和字段模型。

---

## 目标

1. code modification WorkPackage 必须产出 PatchSet artifact。
2. PatchSet 包含 base commit、diff/ref、affected paths、verification result、assumptions、risk level。
3. Integration Arbiter task 能读取 upstream PatchSet artifacts。
4. Arbiter 生成 integration report，包含 apply order、conflicts、drift、targeted verification。
5. 支持半自动 apply：先生成建议顺序和命令，人工或受控工具执行。
6. 并行 worker 不直接标记 WorkItem delivered。

---

## 非目标

1. 不新增 `work_item_patch_sets` 表。
2. 不自动 apply patch 到 integration branch。
3. 不实现 Repair Loop。
4. 不做复杂 rebase / rollback 策略。
5. 不允许 worker 绕过 Arbiter 交付最终结果。

---

## 执行链路

```text
implementation WorkPackage Task
  -> produce PatchSet artifact

integration WorkPackage Task
  -> read all upstream PatchSet artifacts
  -> validate PatchSet schema
  -> inspect affected paths / declared drift
  -> compute recommended apply order
  -> produce Integration Arbiter report

verification WorkPackage Task
  -> follow Arbiter report
  -> run targeted/full verification as configured
```

---

## PatchSet Artifact Schema

```json
{
  "schemaVersion": 1,
  "artifactType": "PATCH_SET",
  "patchSet": {
    "id": "patch-pkg-api-001",
    "workItemId": "wi_xxx",
    "planId": "plan_xxx",
    "workPackageId": "pkg-api",
    "producingTaskId": "task_xxx",
    "baseCommit": "abc123",
    "status": "pending",
    "diff": "... or artifact ref ...",
    "diffArtifactPath": null,
    "affectedPaths": ["app/api/routes.py", "app/api/schemas.py"],
    "addedTests": ["tests/test_api_work_items.py"],
    "verificationCommands": ["pytest tests/test_api_work_items.py"],
    "verificationResult": {
      "passed": true,
      "summary": "targeted tests passed"
    },
    "assumptions": [],
    "integrationNotes": "Apply after DB/repository patch.",
    "riskLevel": "medium",
    "specFreezeId": "spec-plan_xxx-v1",
    "specVersion": 1,
    "declaredSpecDrift": false,
    "declaredSpecDriftReason": null
  }
}
```

大型 diff 不建议直接塞进 JSON，可使用 `diffArtifactPath` 或 artifact ref。

---

## Integration Arbiter Report Schema

```json
{
  "schemaVersion": 1,
  "artifactType": "INTEGRATION_ARBITER_REPORT",
  "workItemId": "wi_xxx",
  "planId": "plan_xxx",
  "specFreezeId": "spec-plan_xxx-v1",
  "patchSets": [
    {
      "patchSetId": "patch-pkg-db-001",
      "workPackageId": "pkg-db",
      "status": "ready_to_apply",
      "riskLevel": "medium"
    }
  ],
  "recommendedApplyOrder": [
    "patch-pkg-contract-001",
    "patch-pkg-db-001",
    "patch-pkg-api-001",
    "patch-pkg-ui-001",
    "patch-pkg-tests-001"
  ],
  "conflicts": [],
  "specDrift": [],
  "rejections": [],
  "needsRepair": [],
  "targetedVerification": [
    {
      "afterPatchSetId": "patch-pkg-api-001",
      "commands": ["pytest tests/test_api_work_items.py"]
    }
  ],
  "manualSteps": [
    "Apply patches in recommended order inside integration worktree.",
    "Run targeted verification after each patch."
  ]
}
```

---

## Apply Order Heuristic

Arbiter 推荐顺序：

```text
1. contract / shared type patch
2. DB / repository patch
3. API schema / route patch
4. frontend / client patch
5. tests / docs patch
6. integration cleanup patch
```

如果 PatchSet 声明 dependency，应优先尊重 dependency，再结合 affected paths、risk level 和 role 排序。

---

## Contract Drift 检查

本阶段先做静态/声明式检查：

- PatchSet 是否引用 specFreezeId / specVersion。
- PatchSet 是否声明 `declaredSpecDrift`。
- affected paths 是否触碰 spec 中的 frozen contract 区域。
- verification commands 是否覆盖 acceptance skeleton。
- assumptions 是否包含需要 human gate 的 contract change。

发现 drift 时：

```text
1. 标记 specDrift。
2. 推荐 reject / needs_repair / human gate。
3. 不自动更新 Spec Freeze。
```

---

## API

MVP 可复用 artifact listing。

如果需要专用只读聚合 API：

```text
GET /projects/{project_id}/work-items/{work_item_id}/patch-queue
GET /projects/{project_id}/work-items/{work_item_id}/integration-arbiter-report
```

返回：

```json
{
  "patchSets": [],
  "pending": [],
  "readyToApply": [],
  "needsRepair": [],
  "rejected": [],
  "latestArbiterReport": {}
}
```

---

## 关键代码触点

- `app/temporal_app/activities.py`
  - task artifact 写入。
  - integration task 读取 upstream artifacts。
- `app/db/repository.py`
  - artifact 查询 / task links / upstream task 查询。
- `app/workflows/defaults/integration_merge_v1.yaml`
  - 增强为 Integration Arbiter 工作流描述。
- `app/workflows/defaults/development_implementation_v1.yaml`
  - code task 输出 PatchSet artifact 要求。
- `app/api/schemas.py`
  - PatchSet / Arbiter report schema。
- `app/api/routes.py`
  - patch queue read endpoint。
- `tests/test_repository.py`
- `tests/test_api_tasks.py`
- `tests/test_temporal_activities.py`

---

## 测试计划

### Schema tests

- PatchSet artifact 缺少 baseCommit 时 invalid。
- PatchSet 缺少 workPackageId 时 invalid。
- declared spec drift 能被识别。
- diff / diffArtifactPath 至少一个存在。

### Arbiter tests

- 多个 PatchSet artifacts 能聚合成 Patch Queue。
- affected paths overlap 能生成 conflict warning。
- apply order heuristic 正确。
- PatchSet 修改 frozen spec 但未声明 drift，被标记为 suspect。
- Arbiter report 包含 targeted verification commands。

### API tests

- patch queue endpoint 返回 pending PatchSets。
- latest Arbiter report 可读取。
- 没有 PatchSet 时返回空队列而非失败。

---

## 验收标准

1. Patch Queue 模式下，code WorkPackage 必须产出 PatchSet artifact。
2. Integration Arbiter 能读取所有 upstream PatchSet。
3. Arbiter report 至少包含：
   - patch 列表。
   - base commit。
   - affected paths。
   - apply order。
   - conflict/drift 检查结果。
   - targeted verification 建议。
4. 并行 worker 不直接交付最终结果。
5. 不新增 DB 表也能完成一次 artifact 级审计闭环。

---

## 风险与缓解

### 风险 1：diff artifact 体积过大

缓解：使用 `diffArtifactPath` / artifact ref，避免 JSON 直接保存大 diff。

### 风险 2：半自动 Arbiter 仍依赖人工

缓解：这是刻意的过渡阶段，用于验证 PatchSet schema 和治理流程。

### 风险 3：worker 仍可能直接改主工作区

缓解：workflow prompt / isolation policy 明确：Patch Queue 模式只允许输出 PatchSet，最终应用权属于 Arbiter。

---

## 下一阶段

进入 Phase 08：将 ExecutionPlan、SpecFreeze、PatchSet、PatchApplyAttempt 从 raw_plan/artifact 提升为独立持久化模型。

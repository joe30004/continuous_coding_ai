# Task Parallel Implementation Phase 08: ExecutionPlan and Patch Queue Persistence

## 背景

Phase 01-07 使用 `raw_plan.executionPlan` 和 task artifacts 验证了 WorkPackage、Spec Freeze、PatchSet、Integration Arbiter report 的模型。

当 UI、scheduler、reconciler、parent workflow 和 arbiter 都开始依赖这些状态时，raw_plan/artifact 不再适合作为唯一数据源。Phase 08 将这些结构提升为独立持久化模型，支持审计、retry、恢复和查询。

---

## 目标

1. 独立持久化 WorkPackage / dependency / conflict。
2. 独立持久化 Spec Freeze。
3. 独立持久化 PatchSet。
4. 独立持久化 PatchApplyAttempt。
5. Repository 提供 CRUD / 状态转换。
6. API 提供 execution plan / patch queue / spec freeze 查询。
7. 保持 raw_plan/artifact 兼容读取。

---

## 非目标

1. 不强制自动 apply patch。
2. 不实现完整 Repair Loop；Phase 09 处理。
3. 不要求一次迁移所有历史 artifact。
4. 不移除 raw_plan snapshot。

---

## 新增表建议

```text
work_item_execution_packages
work_item_execution_dependencies
work_item_execution_conflicts
work_item_spec_freezes
work_item_patch_sets
work_item_patch_apply_attempts
```

---

## work_item_execution_packages

```text
id TEXT PRIMARY KEY
work_item_id TEXT NOT NULL
plan_id TEXT NOT NULL
package_id TEXT NOT NULL
wave_id TEXT NOT NULL
title TEXT NOT NULL
description TEXT NOT NULL
role TEXT NOT NULL
task_type TEXT NOT NULL
source_plan_step_ids_json TEXT NOT NULL
affected_paths_json TEXT NOT NULL
required_capabilities_json TEXT NOT NULL
human_gate_required INTEGER NOT NULL DEFAULT 0
isolation_hints_json TEXT NOT NULL
status TEXT NOT NULL
materialized_task_id TEXT NULL
created_at TEXT NOT NULL
updated_at TEXT NOT NULL
```

建议索引：

```text
(plan_id, package_id)
(work_item_id, plan_id, status)
(materialized_task_id)
```

---

## work_item_execution_dependencies

```text
id TEXT PRIMARY KEY
work_item_id TEXT NOT NULL
plan_id TEXT NOT NULL
upstream_package_id TEXT NOT NULL
downstream_package_id TEXT NOT NULL
dependency_type TEXT NOT NULL
metadata_json TEXT NOT NULL
created_at TEXT NOT NULL
```

---

## work_item_execution_conflicts

```text
id TEXT PRIMARY KEY
work_item_id TEXT NOT NULL
plan_id TEXT NOT NULL
left_package_id TEXT NOT NULL
right_package_id TEXT NOT NULL
severity TEXT NOT NULL
reason TEXT NOT NULL
metadata_json TEXT NOT NULL
created_at TEXT NOT NULL
```

---

## work_item_spec_freezes

```text
id TEXT PRIMARY KEY
work_item_id TEXT NOT NULL
plan_id TEXT NOT NULL
version INTEGER NOT NULL
status TEXT NOT NULL
api_contract_json TEXT NOT NULL
db_contract_json TEXT NOT NULL
state_transitions_json TEXT NOT NULL
acceptance_criteria_json TEXT NOT NULL
shared_types_json TEXT NOT NULL
module_ownership_json TEXT NOT NULL
human_gate_required INTEGER NOT NULL DEFAULT 0
approved_at TEXT NULL
created_at TEXT NOT NULL
updated_at TEXT NOT NULL
```

状态：

```text
draft
approved
rejected
superseded
```

---

## work_item_patch_sets

```text
id TEXT PRIMARY KEY
work_item_id TEXT NOT NULL
plan_id TEXT NOT NULL
work_package_id TEXT NOT NULL
producing_task_id TEXT NOT NULL
base_commit TEXT NOT NULL
status TEXT NOT NULL
diff_artifact_path TEXT NULL
affected_paths_json TEXT NOT NULL
added_tests_json TEXT NOT NULL
verification_commands_json TEXT NOT NULL
verification_result_json TEXT NOT NULL
assumptions_json TEXT NOT NULL
integration_notes TEXT NOT NULL
risk_level TEXT NOT NULL
spec_freeze_id TEXT NULL
declared_spec_drift INTEGER NOT NULL DEFAULT 0
created_at TEXT NOT NULL
updated_at TEXT NOT NULL
```

状态：

```text
pending
applying
applied
rejected
needs_repair
superseded
```

---

## work_item_patch_apply_attempts

```text
id TEXT PRIMARY KEY
patch_set_id TEXT NOT NULL
integration_task_id TEXT NOT NULL
target_commit_before TEXT NOT NULL
target_commit_after TEXT NULL
status TEXT NOT NULL
conflict_files_json TEXT NOT NULL
test_commands_json TEXT NOT NULL
test_result_json TEXT NOT NULL
error_json TEXT NULL
created_at TEXT NOT NULL
```

状态：

```text
started
applied
conflict
test_failed
rejected
rolled_back
```

---

## Source of Truth 策略

迁移阶段：

```text
Phase 08 early:
  raw_plan.executionPlan / artifacts remain source
  DB tables are populated as projection

Phase 08 stable:
  DB tables become source of truth
  raw_plan keeps snapshot for compatibility
```

读取优先级：

```text
1. DB tables if records exist
2. raw_plan.executionPlan / artifacts fallback
3. legacy PlanStep multi_task fallback
```

---

## Repository 能力

建议新增：

```python
create_execution_plan_records(plan_id, execution_plan)
list_execution_packages(work_item_id, plan_id)
update_execution_package_status(package_id, status)

create_spec_freeze(work_item_id, plan_id, payload)
approve_spec_freeze(spec_freeze_id, approved_by)
list_spec_freezes(work_item_id, plan_id)

create_patch_set(payload)
update_patch_set_status(patch_set_id, status)
list_patch_sets(work_item_id, plan_id)
supersede_patch_set(old_patch_set_id, new_patch_set_id)

record_patch_apply_attempt(payload)
list_patch_apply_attempts(patch_set_id)
```

---

## API

新增或扩展：

```text
GET /projects/{project_id}/work-items/{work_item_id}/execution-plan
GET /projects/{project_id}/work-items/{work_item_id}/spec-freezes
GET /projects/{project_id}/work-items/{work_item_id}/patch-queue
GET /projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/apply-attempts
POST /projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/supersede
POST /projects/{project_id}/work-items/{work_item_id}/patch-sets/{patch_set_id}/retry
```

---

## 调度影响

持久化后，scheduler 可以直接查询：

- planned / materialized packages。
- ready / blocked packages。
- pending PatchSets。
- failed apply attempts。
- repair candidates。

这为 Phase 09 自动 Arbiter 和 Repair Loop 提供基础。

---

## 关键代码触点

- `app/db/schema.py`
  - 新增表定义和 indexes。
- `app/db/repository.py`
  - CRUD / 状态转换 / fallback 读取。
- `app/api/schemas.py`
  - execution package / spec freeze / patch set / apply attempt schema。
- `app/api/routes.py`
  - query / retry / supersede endpoints。
- `app/temporal_app/activities.py`
  - PatchSet artifact 转 DB record。
  - Arbiter report 转 apply attempt。
- `tests/test_repository.py`
- `tests/test_api_tasks.py`
- migration / schema tests。

---

## 测试计划

### DB tests

- 新表创建幂等。
- indexes 存在。
- JSON 字段 round-trip。
- 旧数据库升级成功。

### Repository tests

- WorkPackage create/list/update。
- dependency/conflict create/list。
- SpecFreeze approve/reject/supersede。
- PatchSet create/list/status transition。
- PatchApplyAttempt history。
- retry/supersede 状态转换。
- raw_plan/artifact fallback。

### API tests

- execution plan listing。
- spec freeze listing / approval。
- patch queue listing。
- patch apply attempts listing。
- retry/supersede 权限和状态校验。

---

## 验收标准

1. Worker / service 重启后 ExecutionPlan 和 Patch Queue 状态不丢失。
2. Integration Arbiter 可从 DB 恢复执行上下文。
3. 每个 PatchSet 有完整审计链：
   - 来源 package。
   - producing task。
   - base commit。
   - diff artifact。
   - verification result。
   - apply attempts。
4. raw_plan/artifact 兼容路径仍可读取。
5. Migration 可重复执行。

---

## 风险与缓解

### 风险 1：表结构过早固化

缓解：Phase 07 先 artifact 验证字段；Phase 08 只固化已验证字段，低频信息放 JSON。

### 风险 2：JSON 查询能力有限

缓解：高频查询字段列化，审计字段 JSON 化。

### 风险 3：raw_plan 与表双写不一致

缓解：稳定后 DB tables 作为 source of truth，raw_plan 仅保留 snapshot。

---

## 下一阶段

进入 Phase 09：实现自动 Integration Arbiter、Repair Loop 和 Full Verification 治理。

# Task Parallel Implementation Phase 06: Spec Freeze and Acceptance Test Skeleton

## 背景

前几个阶段解决了 WorkPackage 并行执行问题，但多个并行 worker 如果没有共同规格，仍会发生 API / DB / 状态流漂移。

Phase 06 引入 `Spec Freeze` 和 `Acceptance Test Skeleton`，作为并行 implementation 的串行前置步骤。

执行链路升级为：

```text
Spec Freeze
  -> Acceptance Test Skeleton
  -> Parallel WorkPackage Implementation
  -> Integration
  -> Verification
```

---

## 目标

1. 对高风险 / Patch Queue 候选需求生成 Spec Freeze。
2. 在 implementation wave 前生成 Acceptance Test Skeleton 或测试计划。
3. WorkPackage 必须引用 spec version。
4. 高风险 Spec Freeze 必须 human approval 后才能启动 implementation。
5. Preview 展示 spec、test skeleton、human gate、依赖关系。
6. 为后续 PatchSet / Arbiter 的 contract drift 检测提供基线。

---

## 非目标

1. 不持久化独立 spec 表；Phase 08 处理。
2. 不要求一次性写完所有测试。
3. 不实现 PatchSet。
4. 不自动检测真实 diff 是否 drift；Phase 09 处理。

---

## Spec Freeze 内容

Spec Freeze 应至少包含：

- API endpoint list。
- request / response schema。
- DB table / field definition。
- 状态流。
- 验收条件。
- shared type / schema 命名。
- 模块责任边界。
- 最小测试用例。
- 不允许并行 worker 擅自修改的 contract。

示例：

```json
{
  "specFreeze": {
    "schemaVersion": 1,
    "id": "spec-plan_xxx-v1",
    "version": 1,
    "status": "draft",
    "apiContract": {},
    "dbContract": {},
    "stateTransitions": {},
    "acceptanceCriteria": [],
    "sharedTypes": {},
    "moduleOwnership": {},
    "humanGateRequired": true,
    "approvedAt": null
  }
}
```

---

## Acceptance Test Skeleton

目标不是完整测试实现，而是统一并行 worker 的验收目标。

```json
{
  "acceptanceTestSkeleton": {
    "schemaVersion": 1,
    "id": "tests-plan_xxx-v1",
    "testFiles": [
      "tests/test_api_work_item_materialization.py",
      "tests/test_repository_work_item_plans.py"
    ],
    "expectedBehaviors": [],
    "verificationCommands": ["pytest tests/test_api_work_item_materialization.py"]
  }
}
```

可交付形式：

- 测试文件 skeleton。
- 测试计划 artifact。
- 验收 checklist。

MVP 可先使用 artifact / markdown 测试计划，后续再生成真实 test skeleton。

---

## ExecutionPlan 变化

新增固定前置 packages：

```text
Wave 0:
  spec-freeze

Wave 1:
  acceptance-test-skeleton

Wave 2:
  implementation packages

Wave 3:
  integration

Wave 4:
  verification
```

Implementation WorkPackage 增加：

```json
{
  "specFreezeId": "spec-plan_xxx-v1",
  "specVersion": 1,
  "allowedContractChanges": [],
  "mustNotModify": [
    "approved endpoint names",
    "approved status names",
    "approved repository method signatures"
  ]
}
```

---

## Human Gate 策略

以下 Spec Freeze 必须 human gate：

- 涉及 DB schema。
- 涉及 auth / permission。
- 涉及 deployment / release / CI config。
- 涉及 shared API contract。
- 修改状态流。
- 影响多个 package 的 shared type。

Materialization / execution gate：

```text
If requiresSpecFreeze and specFreeze.status != approved:
  allow materialize/start spec package
  allow materialize/start test skeleton package if safe
  block implementation packages
```

---

## API / Preview

Preview 展示：

```json
{
  "specFreeze": {
    "required": true,
    "status": "draft",
    "humanGateRequired": true,
    "summary": {
      "apiEndpoints": [],
      "dbTables": [],
      "stateTransitions": []
    }
  },
  "acceptanceTestSkeleton": {
    "required": true,
    "testFiles": [],
    "verificationCommands": []
  }
}
```

可新增审批 endpoint 或复用 planning approval records：

```text
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/spec-freeze/approve
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/spec-freeze/reject
```

---

## 关键代码触点

- `requirement_planning/core/types.py`
  - SpecFreeze / AcceptanceTestSkeleton 纯模型。
- `requirement_planning/core/human_gate_policy.py`
  - 高风险 spec gate。
- `requirement_planning/core/rule_plan_generator.py`
  - 插入 spec/test skeleton packages。
- `requirement_planning/agents/conversion.py`
  - agent 输出 contract / acceptance criteria。
- `app/db/repository.py`
  - raw_plan spec freeze 保存。
  - planning approval records 复用或扩展。
  - materialization precheck。
- `app/work_item_human_gate_config.py`
  - policy 配置。
- `app/api/schemas.py`
  - preview / approval schema。
- `app/api/routes.py`
  - spec freeze approval routes。
- `tests/test_requirement_planning_human_gate_policy.py`
- `tests/test_repository.py`
- `tests/test_api_tasks.py`

---

## 测试计划

### Core tests

- 高风险需求生成 Spec Freeze。
- Spec Freeze package 总是 wave 0。
- Acceptance Test Skeleton package 总是先于 implementation。
- implementation packages 引用 spec version。
- 不允许 implementation 依赖缺失 spec。

### Repository / API tests

- 未审批 spec 时 implementation package 不可启动。
- 已审批 spec 后 dependencies 可释放。
- spec rejected 后 implementation 不可启动。
- preview 展示 spec/test skeleton 摘要。
- approval record 可审计。

---

## 验收标准

1. Patch Queue 候选需求必须先有 Spec Freeze。
2. implementation package 启动前能追溯到 frozen spec。
3. 高风险 spec 未审批时 implementation 不会启动。
4. Acceptance Test Skeleton 至少以 artifact / 测试计划形式存在。
5. Preview 能展示 spec 内容、test skeleton、human gate 和依赖关系。

---

## 风险与缓解

### 风险 1：Spec Freeze 质量不稳定

缓解：高风险 spec 必须 human approval；允许 reject / revise。

### 风险 2：测试骨架过重拖慢执行

缓解：MVP 使用最小 skeleton 或测试计划，不要求完整测试实现。

### 风险 3：worker 擅自修改 spec

缓解：implementation task 描述明确 spec is frozen；Phase 07 PatchSet 声明 drift；Phase 09 Arbiter 检测 drift。

---

## 下一阶段

进入 Phase 07：让并行 WorkPackage 产出 PatchSet artifact，并由半自动 Integration Arbiter 读取和审查。

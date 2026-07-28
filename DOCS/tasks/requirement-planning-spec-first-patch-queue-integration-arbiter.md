# Requirement Planning: Spec-first Patch Queue and Integration Arbiter

> **状态：historical-snapshot / partial（2026-07-28 标注）**
>
> 本文是 Spec Freeze、Patch Queue 和 Integration Arbiter 的概念设计。PatchSet 持久化、IntegrationArbiterWorkflow、drift approval、repair work package 和 batch integration barrier 已部分落地；真实 git integration target、repair loop 和 full verification 仍需 hardening。

## 背景

在 `WorkItem -> Logical Plan DAG -> WorkPackage / ExecutionPlan -> Task` 的方案之上，还可以继续增强并行执行模型。

直接让多个并行 Task 修改各自 worktree，再在最后合并，虽然可以提高吞吐，但仍会带来：

- 接口漂移。
- 重复实现。
- patch 冲突。
- 测试边界不一致。
- 合并顺序不清晰。
- 失败恢复成本高。

更高级的方案是：**并行任务不直接负责最终合并代码，而是产出结构化 PatchSet；真正应用 patch、排序、验证、修复的权力集中在 Integration Arbiter。**

最终形态：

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

核心原则：

> 并行 agent 只负责“提出可审查、可应用、可回滚的改动包”，不直接负责最终合并。

---

## 目标

1. 在较高并行度下保持集成安全。
2. 让并行任务基于稳定规格和验收目标执行。
3. 将每个并行结果保存为可审查、可排序、可重试、可回滚的 PatchSet。
4. 由 Integration Arbiter 统一应用 patch、运行测试、检测 contract drift、生成修复任务。
5. 支持 WorkItem 级别审计：来源、base commit、diff、测试结果、假设、风险、应用结果。
6. 降低并行 worktree 最终合并时的不可控冲突。

---

## 非目标

1. 不在第一阶段替换现有 `multi_task` 物化能力。
2. 不要求所有任务都产出 PatchSet；文档、分析、验证类任务可以产出普通 artifact。
3. 不允许并行 worker 直接绕过 arbiter 合并到目标分支。
4. 不在 core 层直接实现 git patch apply、worktree 管理、DB 持久化或 Temporal 调度。
5. 不假设所有 patch 都能自动应用；冲突应显式进入 repair loop。

---

## 总体架构

```text
WorkItem
  ↓
Logical Plan DAG
  ↓
Parallelization Compiler
  ↓
ExecutionPlan / WorkPackage[]
  ↓
Spec Freeze
  - API contract
  - DB contract
  - state transitions
  - acceptance criteria
  - shared types
  - module ownership

  ↓
Acceptance Test Skeleton
  - expected API shape
  - expected DB behavior
  - expected status transition
  - expected materialization behavior

  ↓
Parallel Patch Production
  - db patch
  - api patch
  - ui patch
  - docs patch
  - tests patch

  ↓
Patch Queue
  - PatchSet[]
  - base commit
  - diff
  - affected paths
  - assumptions
  - verification result

  ↓
Integration Arbiter
  - inspect patches
  - detect conflicts
  - order patches
  - apply patches
  - run targeted tests
  - detect contract drift
  - request repair if needed

  ↓
Full Verification
  - full test suite
  - regression checks
  - final summary
```

---

## 与 WorkPackage ExecutionPlan 方案的关系

该方案不是替代 WorkPackage，而是增强 WorkPackage。

基础方案：

```text
WorkPackage -> Task -> modify code -> merge
```

增强方案：

```text
WorkPackage -> Task -> produce PatchSet
PatchSet -> Integration Arbiter -> apply / reject / repair
```

也就是说，WorkPackage 仍然负责定义执行边界：

- 做什么。
- 属于哪个 wave。
- 依赖哪些 package。
- 影响哪些路径。
- 需要哪些能力。
- 是否需要 human gate。

Patch Queue 方案进一步定义：

- 并行 worker 的交付物是什么。
- patch 如何被审查。
- patch 如何排序应用。
- patch 失败如何修复。
- patch 应用结果如何审计。

---

## 核心概念

### Spec Freeze

并行前必须先冻结规格。Spec Freeze 是串行前置步骤，输出后才能进入并行实现。

它应定义：

- API endpoint list。
- request / response schema。
- DB table / field definition。
- 状态流。
- 验收条件。
- shared type / schema 命名。
- 模块责任边界。
- 最小测试用例。
- 不允许并行 worker 擅自修改的 contract。

示例输出：

```text
Contract Freeze:
  API:
    POST /work-items/{id}/plans/{plan_id}/materialize-bulk
    response: BulkMaterializationResponse

  DB:
    work_item_task_links 增加 batch_id
    task_dependencies 保持 finish_to_start

  State:
    approved -> materializing -> materialized
    materialization_failed -> retryable

  Acceptance:
    - approved plan can create multiple tasks
    - tasks preserve plan step dependencies
    - failed task can be retried
```

如果 contract 不明确，不允许进入并行实现。

### Acceptance Test Skeleton

并行前应先生成验收测试骨架或测试计划。目标不是一次性写完所有测试，而是给并行 worker 一个共同目标。

应覆盖：

- expected API shape。
- expected DB behavior。
- expected status transition。
- expected materialization result。
- expected dependency graph。
- expected human gate behavior。

示例：

```text
tests/test_api_work_item_materialization.py
tests/test_repository_work_item_plans.py
tests/test_requirement_planning_execution_plan.py
```

### PatchSet

每个并行 WorkPackage 如果涉及代码修改，应产出一个 PatchSet。

建议模型：

```python
class PatchSet:
    id: str
    work_package_id: str
    base_commit: str
    diff: str
    affected_paths: list[str]
    added_tests: list[str]
    verification_commands: list[str]
    verification_result: str
    assumptions: list[str]
    integration_notes: str
    risk_level: str
```

PatchSet 的价值：

- 可审查。
- 可排序。
- 可冲突检测。
- 可单独回滚。
- 可重新生成。
- 可部分采纳。
- 可作为审计记录。

### Patch Queue

Patch Queue 保存待集成的 PatchSet，并跟踪状态：

```text
pending
applying
applied
rejected
needs_repair
superseded
```

每个 PatchSet 应记录：

- 来源 WorkPackage。
- base commit。
- diff 或 patch artifact path。
- affected paths。
- required capabilities。
- verification result。
- assumptions。
- integration notes。
- apply attempt history。

### Integration Arbiter

Integration Arbiter 是唯一负责把 PatchSet 应用到集成分支的执行者。

职责：

1. 读取所有 PatchSet。
2. 检查 base commit 是否过旧。
3. 检查 affected paths 是否冲突。
4. 检查 patch 是否违反 Spec Freeze。
5. 决定 patch 应用顺序。
6. 逐个应用 patch。
7. 每应用一个 patch 运行 targeted tests。
8. 检测 contract drift。
9. 冲突时创建 repair WorkPackage。
10. 全部成功后运行 full verification。

Integration Arbiter 不是普通并行 worker，而是收口控制器。

### Repair Loop

当 patch 无法应用或测试失败时，不应简单失败整个 WorkItem。

应进入 repair loop：

```text
Patch C cannot apply after Patch B:
  conflict file: app/api/schemas.py
  reason: both changed WorkItemPlanResponse
  action: create repair package for API patch
```

Repair WorkPackage 应携带：

- 失败 PatchSet。
- 已应用 PatchSet 列表。
- 当前 integrated branch 状态。
- 冲突文件。
- 失败测试。
- Spec Freeze。
- 修复目标。

---

## 推荐执行流程

```text
Wave 0: Spec Freeze
  Package A:
    - 冻结 API / DB / 状态流 / 验收标准

Wave 1: Acceptance Test Skeleton
  Package B:
    - 写最小验收测试或测试计划

Wave 2: Parallel Patch Production
  Package C: DB Patch
  Package D: API Patch
  Package E: UI Patch
  Package F: Docs / Tests Patch

Wave 3: Integration Arbiter
  Package G:
    - apply patches
    - resolve conflicts
    - run targeted tests

Wave 4: Full Verification
  Package H:
    - full test suite
    - delivery summary
```

---

## 示例

需求：为 WorkItem 增加批量物化和审批配置能力。

推荐拆法：

```text
Wave 0: Contract Freeze
  Package A:
    - 定义 bulk materialization API
    - 定义 approval config schema
    - 定义 repository 方法签名
    - 定义状态流

Wave 1: Acceptance Tests
  Package B:
    - API materialization test skeleton
    - repository materialization test skeleton
    - status transition expectations

Wave 2: Parallel Patch Production
  Package C: DB Patch
    output:
      - repository changes
      - db tests
      - PatchSet C

  Package D: API Patch
    output:
      - schemas
      - routes
      - api tests
      - PatchSet D

  Package E: Frontend / Docs Patch
    output:
      - UI preview
      - docs
      - PatchSet E

Wave 3: Integration Arbiter
  Package F:
    - apply PatchSet C
    - run repository tests
    - apply PatchSet D
    - run API tests
    - apply PatchSet E
    - run targeted tests
    - resolve conflicts

Wave 4: Full Verification
  Package G:
    - run full test suite
    - generate delivery summary
```

不要让多个 agent 直接同时改主工作区并假设可以无冲突合并。

---

## Patch 应用策略

Integration Arbiter 应采用保守策略。

推荐顺序：

1. Contract / shared type patch。
2. DB / repository patch。
3. API schema / route patch。
4. frontend / client patch。
5. tests / docs patch。
6. integration cleanup patch。

每一步后运行 targeted verification：

```text
apply DB patch -> run repository tests
apply API patch -> run API tests
apply UI patch -> run UI / client tests
apply docs patch -> run docs lint if available
apply all -> run full verification
```

如果 patch 间存在 declared dependency，应优先尊重 dependency，再结合 affected paths 和 risk level 决定顺序。

---

## Contract Drift 检测

Integration Arbiter 应检查每个 PatchSet 是否偏离 Spec Freeze。

典型 drift：

- 字段名不一致。
- API endpoint 路径不一致。
- 状态流新增未批准状态。
- repository 方法签名与 contract 不一致。
- 测试绕过验收标准。
- schema 同名不同义。

发现 drift 时应：

1. 拒绝 patch；或
2. 创建 repair package；或
3. 如果 drift 合理，要求 human gate 更新 Spec Freeze。

---

## UI / Preview

Materialization 前可以展示：

```text
这个 WorkItem 将采用 Patch Queue 模式：

Spec Freeze:
  - API contract
  - DB contract
  - 状态流
  - 验收标准

Patch Producers:
  - DB Patch: app/db/**, tests/test_repository.py
  - API Patch: app/api/**, tests/test_api_tasks.py
  - UI Patch: frontend/**
  - Docs Patch: DOCS/**

Integration Arbiter:
  - 应用顺序: DB -> API -> UI -> Docs
  - 每步 targeted tests
  - 最后 full verification

风险:
  - API Patch 与 DB Patch 共享 schema contract
  - DB migration 需要 human gate

最大并行度: 3
失败恢复: patch-level repair
```

如果发现冲突：

```text
Patch D cannot run independently:
  reason: It modifies the same shared schema as Patch C.
  recommendation: merge API and schema work into one WorkPackage or force ordering.
```

---

## 推荐数据模型

第一阶段可以将 PatchSet 作为 Task artifact 存储，避免立即新增表。长期建议独立持久化。

### PatchSetRecord

```python
class PatchSetRecord:
    id: str
    work_item_id: str
    plan_id: str
    work_package_id: str
    producing_task_id: str
    base_commit: str
    status: str
    diff_artifact_path: str
    affected_paths: list[str]
    added_tests: list[str]
    verification_commands: list[str]
    verification_result: dict
    assumptions: list[str]
    integration_notes: str
    risk_level: str
    created_at: str
    updated_at: str
```

### PatchApplyAttemptRecord

```python
class PatchApplyAttemptRecord:
    id: str
    patch_set_id: str
    integration_task_id: str
    target_commit_before: str
    target_commit_after: str | None
    status: str
    conflict_files: list[str]
    test_commands: list[str]
    test_result: dict
    error: str | None
    created_at: str
```

### SpecFreezeRecord

```python
class SpecFreezeRecord:
    id: str
    work_item_id: str
    plan_id: str
    version: int
    api_contract: dict
    db_contract: dict
    state_transitions: dict
    acceptance_criteria: list[str]
    shared_types: dict
    module_ownership: dict
    human_gate_required: bool
    approved_at: str | None
```

---

## Human Gate 策略

以下情况必须进入 human gate：

- Spec Freeze 初版涉及 DB/auth/deploy/release。
- PatchSet 修改 contract freeze 中未授权的内容。
- Integration Arbiter 判断需要更新规格。
- Patch 应用会删除或重写大量代码。
- Repair Loop 需要改变已批准验收标准。
- Full verification 失败但仍试图交付。

---

## Rollout Plan

### Phase 1: 文档和 artifact 级 PatchSet

- 保持现有 WorkPackage / ExecutionPlan 概念。
- 并行 worker 输出 patch artifact。
- PatchSet 暂时作为 Task artifact 保存。
- Integration Arbiter 可先半自动执行。

### Phase 2: Spec Freeze 和 Test Skeleton

- 增加 Spec Freeze 输出。
- 增加 Acceptance Test Skeleton 输出。
- 并行 worker 必须引用 Spec Freeze。
- PatchSet 必须声明是否偏离 Spec。

### Phase 3: Patch Queue 持久化

新增表或记录：

```text
work_item_patch_sets
work_item_patch_apply_attempts
work_item_spec_freezes
```

支持状态跟踪、审计和 retry。

### Phase 4: Integration Arbiter 自动化

- 自动读取 Patch Queue。
- 自动排序。
- 自动应用 patch。
- 自动运行 targeted tests。
- 自动标记 applied / needs_repair / rejected。

### Phase 5: Repair Loop

- Arbiter 在冲突或测试失败时创建 repair WorkPackage。
- repair patch 重新进入 Patch Queue。
- 支持 patch supersede 和 retry。

### Phase 6: Full Verification 和交付治理

- 所有 patch applied 后运行 full verification。
- verification 成功后更新 WorkItem 状态。
- verification 失败则生成 repair WorkPackage 或回滚 applied patch。

---

## 方案分层对比

### 方案 A: 直接 multi_task

```text
PlanStep -> Task
```

优点：最快落地。

缺点：粒度粗糙，容易碎片化，集成不可控。

适合：MVP、小需求。

### 方案 B: WorkPackage / ExecutionPlan

```text
PlanStep -> WorkPackage -> Task
```

优点：并行粒度合理，可解释性强。

缺点：并行任务最终仍要合并，冲突处理仍偏后置。

适合：中期架构。

### 方案 C: Spec-first + Patch Queue + Integration Arbiter

```text
Spec -> WorkPackage -> PatchSet -> Arbiter -> Integrated Branch
```

优点：最安全、最可控、最适合高并行和审计。

缺点：实现复杂度最高。

适合：长期目标、高风险 WorkItem、大型并行开发。

---

## 最终建议

推荐长期目标采用：

```text
Spec-first + Test-first + Patch Queue + Integration Arbiter
```

最终执行链路：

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

该方案将并行任务的职责从“直接合并代码”调整为“产出可审查 PatchSet”，并由 Integration Arbiter 统一应用、验证和修复。相比直接 `multi_task` 或普通 WorkPackage 并行，它更适合高并行度、高风险变更、审计和失败恢复。

# Task Parallel Implementation Phase 01: ExecutionPlan Compiler and Preview

## 背景

Phase 01 对应 `Parallel WorkPackage Execution Plan` 文档中的 MVP：先把 `PlanStep DAG` 编译成 `ExecutionPlan / WorkPackage / ExecutionWave / ConflictGraph`，让并行计划可解释、可预览、可校验。

本阶段仍不改变真实 Task 执行方式。

核心原则：

```text
PlanStep 表达“需求怎么拆”
WorkPackage 表达“任务怎么跑”
```

---

## 目标

1. 定义 `ExecutionPlan` schema v1。
2. 增加 Parallelization Compiler。
3. 将 ExecutionPlan 保存到 `work_item_plans.raw_plan.executionPlan`。
4. Preview 展示 waves、packages、dependencies、conflicts、max_parallelism、降级原因。
5. 对 L/XL WorkItem 默认尝试生成 ExecutionPlan。
6. 保持 `requirement_planning.core` 不依赖 DB / Temporal / resource lock / workflow loader。

---

## 非目标

1. 不新增 DB 表。
2. 不把 WorkPackage 物化成 Task。
3. 不自动启动 tasks。
4. 不实现 PatchSet / Patch Queue。
5. 不修改 Temporal `TaskWorkflow`。

---

## 推荐架构

```text
WorkItemPlan
  - requirement_summary
  - complexity
  - decomposition_strategy
  - steps[]

  ↓

Parallelization Compiler
  - normalize logical step DAG
  - infer candidate packages
  - build conflict graph
  - compute waves
  - inject integration / verification packages
  - compute max_parallelism

  ↓

raw_plan.executionPlan
  - waves[]
  - packages[]
  - dependencyEdges[]
  - conflictEdges[]
  - integration
  - maxParallelism
```

---

## 数据模型

短期存储在 `raw_plan.executionPlan`：

```json
{
  "schemaVersion": 1,
  "strategy": "execution_plan",
  "planId": "plan_xxx",
  "maxParallelism": 3,
  "waves": [
    {
      "id": "wave-0",
      "index": 0,
      "packageIds": ["pkg-contract"],
      "maxParallelism": 1
    }
  ],
  "packages": [
    {
      "id": "pkg-api",
      "title": "API Implementation",
      "description": "Implement API schemas, routes and tests.",
      "sourceStepIds": ["step-api", "step-api-tests"],
      "role": "implementation",
      "taskType": "code",
      "workflowId": null,
      "affectedPaths": ["app/api/**", "tests/test_api_*.py"],
      "requiredCapabilities": [],
      "humanGateRequired": false,
      "dependencies": ["pkg-contract"],
      "parallelGroup": "wave-2",
      "isolationMode": "worktree_recommended"
    }
  ],
  "dependencyEdges": [
    {
      "upstreamPackageId": "pkg-contract",
      "downstreamPackageId": "pkg-api",
      "type": "finish_to_start"
    }
  ],
  "conflictEdges": [
    {
      "leftPackageId": "pkg-api",
      "rightPackageId": "pkg-db",
      "reason": "Both packages may update shared schema contract.",
      "severity": "warning"
    }
  ],
  "integration": {
    "required": true,
    "integrationPackageId": "pkg-integration",
    "verificationPackageId": "pkg-verification"
  },
  "downgradeReasons": []
}
```

---

## Compiler 规则

### Step 1: 读取 Logical PlanStep DAG

输入字段优先来自：

- `PlanStepDraft.dependencies`
- `PlanStepDraft.metadata`
- `affected_areas`
- `verification_strategy`
- `AutomationPredictionBundle.task_split`
- agent conversion 中的 `affectedPaths` / `requiredCapabilities`

### Step 2: 生成候选 WorkPackage

默认规则：

- 同一路径模块可合并。
- 同一能力域可合并。
- 小任务可合并。
- blocking conflict 可合并。
- 路径互不重叠且验证边界清楚的 step 可拆开。

### Step 3: 构造 ConflictGraph

冲突来源：

- affected paths 重叠。
- capability lock 冲突。
- 都修改 DB schema。
- 都修改 shared API schema。
- 一个依赖另一个输出。
- high risk / human gate 需要串行。

### Step 4: 计算 ExecutionWave

按 package dependencies 做拓扑分层：

```text
wave-0: spec / contract
wave-1: test skeleton / setup
wave-2: implementation packages
wave-3: integration
wave-4: verification
```

### Step 5: 强制收口节点

只要存在两个以上并行 implementation package，就必须生成：

```text
integration package
verification package
```

---

## API / Preview

扩展 materialization preview response：

```json
{
  "strategy": "execution_plan",
  "executionPlan": {
    "waves": [],
    "packages": [],
    "dependencyEdges": [],
    "conflictEdges": [],
    "maxParallelism": 3,
    "integration": {}
  },
  "warnings": [],
  "downgradeReasons": []
}
```

Plan detail response 也可以增加只读字段：

```json
{
  "plan": {},
  "steps": [],
  "executionPlan": {}
}
```

---

## 关键代码触点

- `requirement_planning/core/types.py`
  - 增加或补充 ExecutionPlan 纯模型。
- `requirement_planning/core/predictions.py`
  - 复用 `TaskSplitHint.max_parallel_tasks`。
- `requirement_planning/core/plan_normalizer.py`
  - 确保 step dependencies / metadata 归一化。
- `requirement_planning/core/planning_policy.py`
  - L/XL 默认进入 ExecutionPlan 编译。
- `requirement_planning/core/rule_plan_generator.py`
  - L/XL 尽量生成 DAG，而不是纯链式依赖。
- `requirement_planning/agents/conversion.py`
  - 保留 agent 输出中的 affected paths / capabilities。
- `app/db/repository.py`
  - plan 生成后保存 `raw_plan.executionPlan`。
  - preview 读取并返回 execution plan。
- `app/api/schemas.py`
  - 增加 execution plan response schema。
- `app/api/routes.py`
  - preview / plan detail 返回 execution plan。

---

## 测试计划

### Core tests

- PlanStep DAG 能拓扑排序。
- L/XL 计划能生成 ExecutionPlan。
- implementation package 并行时自动注入 integration / verification。
- conflict edges 能识别 shared path / capability 冲突。
- maxParallelism 保守计算。
- schemaVersion 缺失或错误时可拒绝。

### Repository tests

- `raw_plan.executionPlan` 能 round-trip。
- 没有 executionPlan 的旧 plan 仍能读取和 materialize。
- 更新 plan 不破坏 existing raw_plan 字段。

### API tests

- preview 返回 waves / packages / conflictEdges。
- plan detail 返回 executionPlan。
- feature flag 关闭时 preview 显示 fallback / downgrade reason。

---

## 验收标准

1. L/XL WorkItemPlan 能生成 `raw_plan.executionPlan.schemaVersion = 1`。
2. Preview 能展示：
   - WorkPackage 列表。
   - ExecutionWave。
   - source PlanStep。
   - affected paths。
   - required capabilities。
   - conflict reasons。
   - maxParallelism。
   - integration / verification package。
3. 没有新增 DB 表。
4. 旧 plan / 旧 `multi_task` 不受影响。
5. core 层不依赖 app/db/Temporal/resource lock。

---

## 风险与缓解

### 风险 1：Compiler 过度依赖 LLM 输出

缓解：MVP 用规则编译，LLM hints 只作为参考。

### 风险 2：ConflictGraph 误报导致并行度降低

缓解：MVP 宁可保守，将 warning 展示给用户；后续通过 telemetry 调整。

### 风险 3：raw_plan 结构难演进

缓解：必须带 `schemaVersion`，并在读取时做向后兼容。

---

## 下一阶段

进入 Phase 02：让 `ExecutionPlan.WorkPackage` 真实物化为 Task，并将 `dependencyEdges` 写入 `task_dependencies`。

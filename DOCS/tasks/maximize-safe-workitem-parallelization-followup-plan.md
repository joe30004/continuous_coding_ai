# Maximize Safe WorkItem 并行拆分后续实现方案

> **状态：planned / follow-up（2026-07-28 标注）**
>
> 本文记录 `maximize_safe` 仍可能串行化的后续优化方向。部分能力已进入 parallelization optimizer / compiler，但 planner 源头生成 parallel-friendly plan、资源 hints 精细化和真实项目验证仍是后续工作。

## 背景

当前 WorkItem 物化预览已经支持 `parallelizationMode`，包括：

- `conservative`
- `balanced`
- `maximize_safe`

但实际调查 WorkItem `0f60871e-dfb3-4891-9e09-926381e4ce14` 时发现，即使选择 `MAXIMIZE SAFE / 最大化安全并行`，物化预览仍然是串行：

- `waveSizes: [1,1,1,1,1,1,1]`
- `maxWaveSize: 1`
- `hardDependencyCount: 30`
- `blockingConflictCount: 21`
- `criticalPathLength: 7`

这说明现有通用并行能力已经参与编译，但输入 Plan 与安全约束导致最终执行图仍然没有可并行 wave。

## 当前问题总结

### 1. `maximize_safe` 目前只提高并行容量，不会重写依赖图

当前 `maximize_safe` 的主要效果是提高 `maxParallelism`，但仍然严格遵守：

- hard dependency
- blocking conflict
- human gate
- resource lock
- manifest / lockfile ownership conflict

因此，当 Plan 本身已经形成 hard dependency chain，或多个 package 被判定共享 blocking 写资源时，`maximize_safe` 仍然会得到串行 wave。

### 2. Plan 生成阶段仍可能产生线性拆分

现有 Plan 可能按流程阶段生成类似：

1. contract
2. route shell
3. game state
4. renderer
5. desktop polish
6. tests
7. final verification

如果这些步骤之间都被写成 `finish_to_start` hard dependency，后续 execution plan compiler 只能按线性依赖打包。

### 3. manifest / lockfile ownership 推断过宽

当前案例中，多数 package 都被判定会触碰：

```text
frontend/package.json
```

因此产生大量 blocking conflict：

```text
Manifest/lockfile path requires serialized ownership: frontend/package.json.
Both packages own overlapping path: frontend/package.json.
```

这些 conflict 会转成 `conflict_serialization` hard edges，使原本可并行的实现包也被串行化。

### 4. lightweight contract 优化适用范围偏窄

当前 optimizer 只软化部分 implementation / verification 之间的 `finish_to_start` 边。若边涉及 contract/spec role、human gate、high-risk capability、blocking conflict，则会跳过。

当前案例中出现过：

```text
non_contractable_role
```

表示 lightweight contract transform 未能覆盖这些边。

## 目标

后续希望 WorkItem 尽可能拆成并行任务，同时不破坏安全边界：

1. 默认优先生成并行 work packages，而不是线性步骤。
2. 尽量减少不必要的 hard dependency。
3. 精确区分 `ownedPaths`、`readOnlyPaths`、`mustNotModify`。
4. 避免多个普通 implementation package 同时 owned manifest / lockfile。
5. `maximize_safe` 不仅提高容量，也应主动执行安全的图重写和 ownership 归一化。
6. final integration / verification 仍然保留必要 hard gate。

## 推荐实现方案

## P0：改 Plan 生成阶段，使新 Plan 默认面向并行

### 目标

Plan 生成时直接产出适合并行编译的结构，避免后续 compiler 面对已经串行化的输入。

### 方案

在 rule generator / Claude planner prompt / plan normalization 中加入并行优先约束：

1. 默认生成 `contract-first` 结构：

```text
Wave 0:
- shared contract / acceptance contract / interface sketch

Wave 1:
- route shell
- game state engine
- renderer scaffold
- desktop interaction polish
- test skeleton

Wave 2:
- integration wiring
- final verification
```

2. 对每个 step/package 输出明确的 automation hints：

```json
{
  "automationImpactHints": {
    "taskSplit": {
      "recommended": true,
      "maxParallelTasks": 4
    },
    "affectedPaths": [],
    "ownedPaths": [],
    "readOnlyPaths": [],
    "mustNotModify": [],
    "resourceLockHints": []
  }
}
```

3. 生成依赖时遵循原则：

- implementation packages 尽量只依赖 shared contract；
- implementation 之间默认不要互相 `finish_to_start`；
- 若只是接口/数据结构约定，用 contract dependency 或 soft order；
- final integration / final verification 才依赖所有 implementation packages。

### 验收标准

- 新生成的中等复杂度前端 WorkItem 至少出现两个同 wave implementation packages。
- `maximize_safe` 下 `maxWaveSize > 1`。
- diagnostics 不再因为默认步骤链生成 `linear_hard_dependency_chain`。

## P1：manifest / lockfile ownership 归一化

### 目标

避免普通 implementation package 因为共同包含 `package.json`、lockfile、`requirements.txt` 等路径而全部串行化。

### 方案

在 ownership inference / execution plan compiler 中加入 manifest normalization：

1. 检测多个 package 同时涉及同一 manifest / lockfile。
2. 如果只有一个 package 明确是 dependency/config package：
   - 该 package 保留 manifest `ownedPaths`。
   - 其他 package 将该 manifest 移到 `readOnlyPaths` 或 `mustNotModify`。
3. 如果没有明确 dependency/config package，但多个 package 都包含 manifest：
   - 自动创建一个 `dependency-config` package；
   - 该 package owned manifest / lockfile；
   - 其他 implementation package 只 read-only；
   - implementation package 可依赖 dependency-config package，但不互相串行。
4. 如果某个 package 显式声明要改 manifest，则保留 blocking conflict。

### 建议规则

- `source=explicit` 的 manifest ownership 仍然 blocking。
- `source=inferred` 的 manifest ownership 在 `maximize_safe` 下可迁移到 read-only。
- `source=broad_context` 不应直接产生 blocking ownership。

### 验收标准

- 多个 implementation package 只读 `frontend/package.json` 不产生 blocking conflict。
- 只有 dependency/config package owned manifest。
- 当前案例中类似 21 个 pairwise blocking conflict 应下降为 0 或接近 0。

## P2：增强 `maximize_safe`，让它主动做安全图重写

### 目标

`maximize_safe` 不应只是提高 `maxParallelism`，还应主动把可安全并行的实现链改写为 contract-first 并行图。

### 方案

在 `optimize_execution_plan_parallelism()` 中扩展 `maximize_safe` profile：

1. 自动插入或复用 lightweight contract package。
2. 对 implementation / verification 之间可并行的 `finish_to_start`：
   - 改为 `soft_order`；
   - 增加从 contract package 到 implementation package 的 hard dependency。
3. 保留以下 hard dependency：
   - high-risk capabilities：auth、database_schema、deployment、release、ci_config；
   - explicit same exact owned path；
   - explicit manifest / lockfile writes；
   - human gate required；
   - final integration / final verification。
4. 对 inferred blocking artifact 进行降级或归一化，而不是直接串行化全部 package。

### 目标图形

从：

```text
contract -> route -> state -> renderer -> polish -> tests -> verification
```

改为：

```text
contract
  ├─ route shell
  ├─ game state
  ├─ renderer
  ├─ desktop polish
  └─ tests
       ↓
integration
       ↓
final verification
```

### 验收标准

- `maximize_safe` 生成的 `afterOptimization.waveSizes` 应优于 `beforeOptimization.waveSizes`。
- 对普通前端 feature，`maxWaveSize >= 2`。
- diagnostics 中展示 transformed edges、skipped edges、以及未并行原因。

## P3：物化预览 UI 增强诊断与修复入口

### 目标

当用户选择 `maximize_safe` 但仍然串行时，UI 要明确说明为什么，并给出可操作修复方式。

### 方案

在物化预览面板增加：

1. 串行原因 Top N：
   - hard dependency chain；
   - manifest / lockfile shared ownership；
   - blocking path conflicts；
   - non-contractable role；
   - human gate；
   - high-risk capability。
2. 显示并行容量 vs 实际 wave 宽度：

```text
Max parallelism: 7
Actual max wave width: 1
Reason: 30 hard deps + 21 blocking conflicts
```

3. 增加 “重新并行化 Plan / Reparallelize Plan” 入口：
   - preview-only：只展示重写后的 executionPlan；
   - persist：生成新版 Plan 或更新当前 Plan 的 executionPlan。

### 验收标准

- 当 `maxParallelism > 1` 但 `maxWaveSize = 1` 时，UI 明确显示原因。
- 用户能看到哪些 package 共同 owned manifest。
- 用户能看到哪些 edges 可以被 softening，哪些不能。

## P4：为已有 Plan 增加 reparallelize 能力

### 目标

对已经生成/批准但串行化的 Plan，不必完全重新生成需求 Plan，也可以基于当前 raw plan 做并行重编译。

### API 建议

新增 endpoint：

```http
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/reparallelize
```

请求：

```json
{
  "parallelizationMode": "maximize_safe",
  "manifestNormalization": true,
  "contractTransform": true,
  "persist": false
}
```

响应：

```json
{
  "beforeOptimization": {},
  "afterOptimization": {},
  "executionPlan": {},
  "diagnostics": {},
  "changes": [
    {
      "type": "manifest_ownership_moved_to_read_only",
      "path": "frontend/package.json",
      "packageIds": []
    },
    {
      "type": "dependency_softened",
      "upstreamPackageId": "...",
      "downstreamPackageId": "..."
    }
  ]
}
```

### 验收标准

- 对已有串行 Plan 可生成 preview-only 并行 execution plan。
- persist 模式应创建新版 Plan 或带审计记录地更新 executionPlan。
- 不应静默覆盖已物化 Plan 的执行记录。

## 测试计划

新增或扩展测试：

1. `tests/test_requirement_planning_execution_plan_compiler.py`
   - `maximize_safe` 可提升 wave 宽度。
   - lightweight contract transform 会 softening implementation hard edges。
   - final verification 仍然在最后 wave。

2. `tests/test_execution_plan_parallelization_diagnostics.py`
   - 当 `maxParallelism > 1` 但 `maxWaveSize = 1` 时输出 capacity underutilized。
   - 输出 manifest ownership bottleneck。
   - 输出 transformed/skipped edge diagnostics。

3. `tests/test_requirement_planning_predictions.py`
   - Plan 生成包含 taskSplit / ownedPaths / readOnlyPaths。
   - manifest 不会默认被所有 package owned。

4. `tests/test_api_tasks.py`
   - preview-materialization 选择 `maximize_safe` 返回并行 diagnostics。
   - reparallelize endpoint 支持 preview-only。

5. `tests/test_materialized_plan_scheduler.py`
   - 同 wave 多 package 在无依赖、无资源锁冲突时可被同时 selected。
   - 有 explicit lock conflict 时仍然串行。

## 当前 WorkItem 的处理建议

对于 WorkItem `0f60871e-dfb3-4891-9e09-926381e4ce14`，仅切换 `maximize_safe` 不足以并行，因为当前 Plan 已经持久化了过多 hard dependencies 和 manifest conflicts。

短期处理：

1. 重新生成 Plan，并在需求里明确：

```text
请按最大安全并行拆分：先生成 shared contract，然后将 route shell、game state、3D renderer、desktop UI polish、tests 拆成并行 implementation packages。除非明确需要新增依赖，否则只有 dependency/config package 可以 owned frontend/package.json；其他 package 不得 owned package.json。
```

2. 或实现 P4 的 reparallelize preview，对当前 Plan 做 manifest normalization + contract transform。

## 实施优先级

1. **P0 Plan 生成并行优先**：防止新 WorkItem 继续生成线性 Plan。
2. **P1 Manifest ownership 归一化**：直接解决大量误判 blocking conflict。
3. **P2 增强 maximize_safe**：让模式名与实际行为一致。
4. **P3 UI 诊断增强**：让用户理解为什么没并行。
5. **P4 Reparallelize 既有 Plan**：用于修复已经生成的串行 Plan。

## 风险与保护

- 不得软化 high-risk capability 的 hard dependencies。
- 不得并行 explicit same exact owned path 的写操作。
- 不得把 explicit manifest / lockfile 修改降级为 read-only。
- 已物化 Plan 不应被静默重写。
- reparallelize persist 必须留下审计记录或创建新版 Plan。

## 成功标准

通用目标：

- 普通 M/L 级前端 WorkItem 默认能产生多个并行 implementation packages。
- `maximize_safe` 的 `afterOptimization.maxWaveSize` 通常大于 `beforeOptimization.maxWaveSize`。
- 同一 manifest / lockfile 不再导致所有 package pairwise blocking。
- UI 能解释仍然串行的原因。
- scheduler 在安全条件满足时能实际同时启动多个 ready materialized tasks。

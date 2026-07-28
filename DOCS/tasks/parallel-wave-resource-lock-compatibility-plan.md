# 并行 Wave 与资源锁兼容性修复方案

> **状态：partial / bugfix plan（2026-07-28 标注）**
>
> 本文来自一次具体执行中的“计划可并行但资源锁不可并行”问题。部分能力已进入 resource-aware optimizer 和 scheduler blocker；资源预测过宽、blocked UI 展示和锁解释仍需在 Resource Lock 控制面阶段继续完成。

## 背景

在 WorkItem `7a19f0fe-ba53-4d3b-9e96-7c6e456cc054`（创建一个 3D 版贪吃蛇游戏80）的执行中，计划层面 `wave-1` 包含两个可并行任务：

- `4b2d4a0a-84f8-4be0-8b31-cbec56a40f48`：实现贪吃蛇核心游戏状态与规则
- `158cc06e-6427-4a6f-9b79-6fd26212d0a4`：接入项目适配的 3D 渲染依赖

但实际运行时，第二个任务被标记为 `BLOCKED_BY_RESOURCE_LOCK`。原因是第一个任务持有了：

```text
capability:<project_id>:dependencies
```

第二个任务也需要同一把 exclusive capability lock，因此被资源锁阻塞。

这说明当前系统存在“DAG 上可并行，但资源锁上不可并行”的假并行问题。

## 问题定义

当前并行判断主要依赖 DAG / Wave / parallelGroup：

- 没有 finish-to-start 依赖的任务可以放入同一个 wave。
- 同一个 wave 代表调度器可以尝试并行启动。

但实际启动还会受以下约束：

1. 上游依赖是否满足；
2. human gate 是否通过；
3. max_parallel 是否有容量；
4. 资源锁 / capability lock 是否冲突；
5. 任务状态是否可启动。

因此，同一个 wave 只能表示“候选并行”，不能保证“实际可并行”。如果物化前没有校验资源锁兼容性，就会出现：

```text
计划显示并行 → 调度尝试并行 → 资源锁冲突 → 其中一个任务 BLOCKED_BY_RESOURCE_LOCK
```

## 根因

### 1. Wave 分组未纳入资源锁兼容性

执行计划在安排 wave 时只考虑了任务依赖，没有将预测资源锁集合纳入同 wave 兼容性判断。

### 2. capability lock 推断过宽

本次 case 中，`实现贪吃蛇核心游戏状态与规则` 任务看起来不应持有 `dependencies` capability lock。真正需要该锁的任务应主要是 `接入项目适配的 3D 渲染依赖`。

可能原因是 WorkItem 级别的 `requiredCapabilities: dependencies` 或依赖相关 hint 被传播到了所有子任务，而不是按每个 work package 的实际修改范围独立计算。

### 3. UI 未展示 blocked 状态

`/ui#/tasks` 的前端状态列表目前写死为：

```js
const STATUSES = ['CREATED', 'QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED'];
```

不包含：

```text
BLOCKED_BY_RESOURCE_LOCK
RETRY_LATER
NEEDS_HUMAN
```

因此被资源锁阻塞的任务不会出现在任务看板中，用户会误以为任务没有被创建或丢失。

## 修复目标

1. 避免把资源上不可并行的任务安排在同一个“实际并行” wave 中。
2. 避免将 WorkItem 级 capability lock 粗暴复制到所有子任务。
3. 在物化 / 调度前暴露资源冲突，让计划与实际调度一致。
4. UI 清晰展示 `BLOCKED_BY_RESOURCE_LOCK` 等非基础状态。
5. 用户能看到 blocking task、冲突资源和下一步动作。

## 方案一：每个 Work Package 独立计算资源锁

每个 work package 物化为 task 前，应独立计算：

- `affectedPaths`
- `requiredCapabilities`
- `resourceLockHints`
- `mustModify`
- `mustNotModify`
- `instructions`
- `role`
- `verificationStrategy`

不要将 WorkItem 级 capability 直接复制给所有 package。

### dependencies capability 判定规则

只有满足以下条件之一时，才给任务加 `dependencies` capability lock：

- `affectedPaths` 包含：
  - `package.json`
  - `package-lock.json`
  - `pnpm-lock.yaml`
  - `yarn.lock`
  - 其他依赖清单或 lockfile
- `instructions` / `expected_output` 明确包含：
  - 新增依赖
  - 安装依赖
  - 更新依赖
  - 修改包管理文件
- work package role 明确是 dependency / dependency-management。

例如：

```text
接入项目适配的 3D 渲染依赖
→ 应持有 dependencies lock

实现贪吃蛇核心游戏状态与规则
→ 通常不应持有 dependencies lock，除非任务文本明确要求改 package.json / lockfile
```

## 方案二：同 Wave 内做资源锁 dry-run

物化 execution plan 前，对每个 wave 执行资源锁兼容性检查。

### 输入

每个 package 的预测锁集合：

```json
{
  "workPackageId": "pkg-step-03-snake-game-engine",
  "waveId": "wave-1",
  "locks": [
    "path:<project_id>:frontend/src/games/snake3d/**"
  ]
}
```

```json
{
  "workPackageId": "pkg-step-02-rendering-dependency",
  "waveId": "wave-1",
  "locks": [
    "capability:<project_id>:dependencies",
    "path:<project_id>:frontend/package.json"
  ]
}
```

### 检查规则

同一 wave 内任意两个任务：

- 如果都申请同一 exclusive resource key，则冲突；
- 如果一个锁住父路径、另一个锁住子路径，且二者至少一个是 exclusive，则冲突；
- capability lock 与同名 capability lock exclusive 冲突；
- shared lock 可共存，但 shared 与 exclusive 冲突。

### 输出

如果无冲突：

```json
{
  "waveId": "wave-1",
  "compatible": true
}
```

如果有冲突：

```json
{
  "waveId": "wave-1",
  "compatible": false,
  "conflicts": [
    {
      "leftPackageId": "pkg-step-02-rendering-dependency",
      "rightPackageId": "pkg-step-03-snake-game-engine",
      "resourceKey": "capability:<project_id>:dependencies",
      "reason": "exact_key_exclusive_conflict"
    }
  ]
}
```

## 方案三：冲突时自动修正或拆 Wave

当同 wave 发现资源锁冲突时，按以下顺序处理。

### 1. 修正明显过宽的锁

如果某个任务的 capability lock 与任务文本 / affected paths 不匹配，则优先移除该锁。

示例：

```text
pkg-step-03-snake-game-engine
```

如果它没有修改依赖清单或 lockfile，则不应持有：

```text
capability:<project_id>:dependencies
frontend/package.json
```

### 2. 无法修正时拆分 Wave

如果两个任务确实都需要同一 exclusive lock，则不能放在同一实际并行 wave。

可自动改为：

```text
wave-1: 接入 3D 渲染依赖
wave-2: 实现贪吃蛇核心游戏状态与规则
```

或根据依赖关系反向：

```text
wave-1: 实现核心游戏状态
wave-2: 接入 3D 渲染依赖 + 后续 3D 场景
```

选择原则：

- 如果后续任务依赖新增依赖，则依赖接入应靠前；
- 如果状态逻辑可完全独立于 3D 依赖，则状态逻辑可与依赖接入保持并行，但必须确保二者锁集合不冲突。

## 方案四：调度器使用 predicted conflicts 防止假启动

调度器选择 ready batch 时，应将 predicted resource conflicts 纳入选择逻辑。

当前行为：

```text
选择同 wave ready tasks → 同时启动 → 后启动任务 acquire lock 失败 → BLOCKED_BY_RESOURCE_LOCK
```

目标行为：

```text
选择同 wave ready tasks → 预测锁冲突 → 只启动兼容子集 → 其余保持 CREATED / WAITING_FOR_RESOURCE
```

建议状态策略：

- 预测冲突但尚未真正启动：保持 `CREATED`，并在 scheduler result 中标记 `predicted_resource_conflict`；
- 已启动后遇到真实锁冲突：标记 `BLOCKED_BY_RESOURCE_LOCK`；
- 锁释放后，resource lock reconciler 或 start-ready 逻辑可自动/手动重试。

## 方案五：UI 展示 blocked / retry 状态

任务看板应包含非基础状态：

```js
const STATUSES = [
  'FAILED',
  'RETRY_LATER',
  'BLOCKED_BY_RESOURCE_LOCK',
  'NEEDS_HUMAN',
  'RUNNING',
  'QUEUED',
  'CREATED',
  'SUCCEEDED',
];
```

或者改为从后端返回状态列表 / counts，而不是前端写死。

### UI 需要展示的信息

对 `BLOCKED_BY_RESOURCE_LOCK` 任务展示：

- blocking task id；
- blocking task title；
- conflict resource key；
- conflict reason；
- lock expires at；
- 可执行动作：
  - 等待锁释放；
  - 重试失败/阻塞任务；
  - 重新运行 start-ready；
  - 重新规划 wave。

例如：

```text
Blocked by resource lock
Resource: capability:dependencies
Blocking task: 4b2d4a0a... 实现贪吃蛇核心游戏状态与规则
Action: wait for lock release, then retry/start-ready
```

## 验收标准

1. 同一个 wave 中的任务在物化前会计算各自 resource locks。
2. 同 wave 内 exclusive lock 冲突会被检测出来。
3. WorkItem 级 `dependencies` capability 不会自动传播给所有子任务。
4. 只有明确修改依赖清单 / lockfile 的任务才持有 `dependencies` lock。
5. 如果冲突无法修正，execution plan 会自动拆 wave 或标记不可并行原因。
6. `/ui#/tasks` 能展示 `BLOCKED_BY_RESOURCE_LOCK`、`RETRY_LATER`、`NEEDS_HUMAN` 等状态。
7. WorkItem 任务页和任务详情页能显示 blocking task 与冲突资源。
8. 用户不会再看到“计划并行但任务消失”的现象。

## 建议实施顺序

1. **UI 快修**：将 `BLOCKED_BY_RESOURCE_LOCK` 加入任务看板状态列表，避免任务不可见。
2. **锁推断修复**：按 package 独立计算 `dependencies` capability，避免粗粒度传播。
3. **Wave dry-run**：在 execution plan 物化前进行同 wave 资源兼容性检查。
4. **调度器优化**：ready batch 选择时排除 predicted conflict 的任务组合。
5. **观测增强**：在 WorkItem execution map / tasks 页显示 predicted conflicts 与 blocking task。

## 当前 case 的期望结果

对于 3D 贪吃蛇游戏80：

```text
wave-1:
- 接入项目适配的 3D 渲染依赖
- 实现贪吃蛇核心游戏状态与规则
```

修正后应满足以下之一：

### 情况 A：二者资源锁兼容，保持并行

```text
接入 3D 渲染依赖:
- capability:dependencies
- frontend/package.json

实现核心游戏状态:
- frontend/src/games/snake3d/**
```

二者可以同 wave 并行。

### 情况 B：二者确实都需要同一锁，自动拆 wave

```text
wave-1: 接入 3D 渲染依赖
wave-2: 实现核心游戏状态
```

不能继续把它们展示为同一实际并行 wave。

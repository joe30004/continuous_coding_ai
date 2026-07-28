# Phase 08：推荐实施顺序与依赖图

## 目的

本文汇总 Phase 00 到 Phase 07 的推荐执行顺序，作为开发排期入口。每个阶段的详细实施方案见对应文件。

## 阶段文件

1. `project-hardening-phase-00-documentation-product-alignment.md`
2. `project-hardening-phase-01-quality-baseline-and-ci.md`
3. `project-hardening-phase-02-execution-run-control-plane.md`
4. `project-hardening-phase-03-resource-lock-control-plane.md`
5. `project-hardening-phase-04-retry-cancel-recovery-protocol.md`
6. `project-hardening-phase-05-ui-api-repository-modularization.md`
7. `project-hardening-phase-06-real-agent-execution-loop.md`
8. `project-hardening-phase-07-production-readiness.md`

## 推荐顺序

```text
Phase 00 Documentation/Product Alignment
  ↓
Phase 01 Quality Baseline and CI
  ↓
Phase 02 Execution Run Control Plane
  ↓
Phase 03 Resource Lock Control Plane
  ↓
Phase 04 Retry/Cancel/Recovery Protocol
  ↓
Phase 05 UI/API/Repository Modularization
  ↓
Phase 06 Real Agent Execution Loop
  ↓
Phase 07 Production Readiness
```

## 依赖关系

### Phase 00 → Phase 01

先对齐文档和产品定义，再修质量基线，避免测试和 CI 仍按过期语义设计。

### Phase 01 → Phase 02

Execution Run 控制面会触及 API、repository、service 和 UI；必须先保证 lint/test baseline 稳定。

### Phase 02 → Phase 03

Resource Lock 的用户解释通常需要嵌入 Execution Run detail，因此先做 Execution Run 聚合视图。

### Phase 03 → Phase 04

Retry/Cancel/Recovery 依赖清晰的 blocker 和 lock 可见性，否则恢复动作不可解释。

### Phase 04 → Phase 05

完成状态机和恢复协议后，再拆模块，避免重构过程中同时改业务语义。

### Phase 05 → Phase 06

真实 Agent 执行会让 API、repository、workflow、UI 继续增长。先做模块化治理能降低后续复杂度。

### Phase 06 → Phase 07

真实执行闭环可用后，再考虑生产化治理；否则过早做权限/租户/部署会掩盖核心产品链路问题。

## 最小可交付切片

如果只做一个短周期，建议：

```text
Phase 01 + Phase 02 的最小子集
```

具体包括：

1. 修复当前 Ruff 错误。
2. 修复当前 pytest 第一个失败。
3. 新增最小 CI。
4. 新增 Execution Run detail API。
5. UI 展示 execution next action。

这个切片能立刻提升项目可信度和可用性。

## 风险提示

- 不建议跳过 Phase 01 直接开发新功能。
- 不建议在 Phase 02 前先做真实 Agent 执行。
- 不建议在 Phase 04 前大规模改 retry/cancel 逻辑。
- 不建议一次性拆完 `routes.py` 和 `repository.py`。

## 成功指标

阶段推进过程中建议持续跟踪：

- lint 是否始终绿色
- pytest 是否始终绿色
- Execution Run detail 是否能回答“卡在哪里”
- Resource Lock 是否能解释“谁锁住了谁”
- Retry/Cancel 是否有明确状态机
- routes/repository 是否停止继续膨胀
- 真实 agent 执行是否遵守锁、审批和预算

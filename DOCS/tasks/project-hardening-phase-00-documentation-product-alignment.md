# Phase 00：产品定义与文档状态对齐

## 背景

当前项目已经不只是早期 README 中描述的“Long-running Task Manager MVP”。代码已经演进出 WorkItem、需求规划、执行计划编译、并行优化、物化 DAG、Execution Run、Resource Lock、Human Gate、Patch Queue、Integration Arbiter、Project Agent 等能力。

但文档仍混合了早期设计、部分实现方案、后续计划和实验方向，缺少统一状态标识。继续开发前需要先把“当前系统到底是什么、哪些能力已实现、哪些仍是计划”讲清楚。

## 阶段目标

建立一份可信的项目当前状态说明，让后续开发不再依赖过期路线图或隐含知识。

目标包括：

- 更新项目定位：从简单 Task Manager 调整为 WorkItem Execution Orchestrator / AI coding task orchestration platform。
- 给 `DOCS/tasks` 中的阶段文档补充状态索引。
- 明确核心概念关系：WorkItem、Plan、Materialized Task、Execution Run、Resource Lock、Temporal Workflow、Human Gate、Integration Arbiter。
- 标注历史快照、已实现能力、部分实现能力、废弃/被替代设计。

## 当前证据

- `README.md` 仍描述为 Python + FastAPI + Temporal + LangGraph + SQLite 的长时间任务运行系统 MVP。
- `DOCS/current-system-gaps-and-improvement-directions.md` 已指出系统实际主链路是：

```text
WorkItem → Plan → Task DAG → Execution Run → Resource Lock → Retry/Cancel/Observe
```

- 代码中已存在：
  - `requirement_planning/core/execution_plan_compiler.py`
  - `requirement_planning/core/parallelization_optimizer.py`
  - `app/services/materialized_dag_scheduler.py`
  - `app/services/execution_run_continuation.py`
  - `app/services/patch_queue.py`
  - `app/temporal_app/workflows.py`
  - `app/api/routes.py`

## 实施范围

### 1. 更新根 README

补充新的系统定位：

```text
Long-running Task Manager MVP
  -> WorkItem planning and execution orchestration platform
  -> Materialized Task DAG scheduler
  -> Temporal-backed durable execution
  -> Human-gated and resource-lock-aware parallel coding workflow
```

README 应区分：

- 已稳定支持的能力
- 原型能力
- 实验能力
- 需要外部服务验证的能力

### 2. 新增当前架构总览

建议新增：

```text
DOCS/current-architecture-overview.md
```

内容至少覆盖：

- 系统边界
- 核心实体
- 状态流转
- API 分层
- Temporal workflow 与 activity 分工
- Resource Lock 与并行调度关系
- Human Gate 与审批流关系
- 当前缺口和下一阶段路线

### 3. 建立 DOCS/tasks 状态矩阵

建议新增：

```text
DOCS/tasks/README.md
```

表格字段：

| 文档 | 主题 | 状态 | 代码入口 | 测试入口 | 下一步 |
| --- | --- | --- | --- | --- | --- |
| xxx.md | Resource Lock | partial | app/services/... | tests/... | 补 API |

状态枚举：

- `implemented`
- `partial`
- `planned`
- `obsolete`
- `superseded`
- `historical-snapshot`

### 4. 标注过期文档

重点核对：

- `DOCS/project-status-roadmap-analysis.md`
- `requirement_planning/README.md`
- `DOCS/yaml-configured-built-in-node-platform.md`
- `DOCS/tasks/*parallel*`
- `DOCS/tasks/*human-gate*`
- `DOCS/tasks/*resource-lock*`

## 验收标准

- 根 README 能准确描述当前项目定位。
- `DOCS/current-architecture-overview.md` 能解释主链路和核心实体关系。
- `DOCS/tasks/README.md` 至少覆盖当前 `DOCS/tasks` 下主要阶段文档，并给出状态。
- 所有明显过期的文档都有“历史快照 / 已过期 / 部分已实现”的提示。
- 新开发者能通过 README + 架构总览 + 状态矩阵判断下一步应做什么。

## 非目标

本阶段不修改代码逻辑，不调整 API，不修测试。只做项目状态对齐和文档治理。

## 后续依赖

完成本阶段后，再进入 Phase 01 的质量基线修复，避免 CI 和测试修复过程中仍被过期文档误导。

# WorkItem Planning and Execution Orchestration Platform

本项目已经从早期的 **Long-running Task Manager MVP** 演进为一个面向 AI coding / 长时间软件工程任务的 **WorkItem planning and execution orchestration platform**。

当前定位可以概括为：

```text
Long-running Task Manager MVP
  -> WorkItem planning and execution orchestration platform
  -> Materialized Task DAG scheduler
  -> Temporal-backed durable execution
  -> Human-gated and resource-lock-aware parallel coding workflow
```

系统核心主链路：

```text
WorkItem
  -> Requirement Plan
  -> Execution Plan / WorkPackage DAG
  -> Materialized Task DAG
  -> Execution Run
  -> Resource Lock / Human Gate / Patch Queue
  -> Integration Arbiter
  -> Observe / Retry / Cancel / Recover
```

更详细的当前状态见：

- `DOCS/current-architecture-overview.md`：当前架构、核心实体、状态流转和缺口。
- `DOCS/tasks/README.md`：`DOCS/tasks` 主要阶段文档的状态矩阵。
- `DOCS/current-system-gaps-and-improvement-directions.md`：后续 hardening 方向。
- `DOCS/production-deployment.md`：团队内部生产试运行部署、认证、健康检查和运维说明。
- `DOCS/environment-reference.md`：环境变量完整参考。
- `DOCS/sqlite-to-postgres-migration-evaluation.md`：SQLite 到 Postgres 迁移评估。
- `DOCS/data-retention-and-cost-policy.md`：数据保留与成本治理策略。

## 能力状态

### 已稳定支持的能力

这些能力已有代码入口和测试覆盖，可作为当前开发基线：

- **Project / Task 基础管理**：创建项目、创建任务、任务列表、任务详情、事件和 artifacts。
- **Temporal-backed TaskWorkflow**：Temporal workflow 负责 durable orchestration，数据库、LangGraph、文件、网络、时间等副作用放在 API 或 activity 层。
- **SQLite 持久化与审计**：保存 projects、tasks、events、artifacts、workflow runs、work items、plans、materialized task links 等运行状态。
- **工作流 YAML / built-in node 原型平台**：支持 workflow definition 的校验、发布、查询和内置节点执行边界。
- **Requirement Planning core**：复杂度判断、规则策略、计划校验、计划归一化、agent 结果转换等纯 core 能力。
- **Execution Plan compiler / preview**：将 WorkItem plan 编译为 ExecutionPlan / WorkPackage / dependency / wave / conflict view。
- **Materialized Task DAG**：将 WorkPackage 或 PlanStep 物化为 Task，并写入 task dependencies。
- **Materialized DAG ready-task scheduler**：按依赖、状态、human gate、resource lock、capacity、max_parallel 等约束选择 ready batch。
- **Task cancel / batch start / degraded readiness**：Temporal 未启动或 worker 不可用时返回可解释的受控状态。

### 原型能力

这些能力已进入主链路，但仍以产品化、解释性、恢复语义和端到端验证为主要缺口：

- **WorkItem Plan Execution Run**：支持启动、状态查询、取消、重试以及 Temporal parent workflow 模式，但控制面仍不是独立顶层资源。
- **Execution continuation / reconciler**：支持上游完成后的续跑和 missed trigger 兜底，但失败、取消、部分批次恢复语义仍需 hardening。
- **Resource Lock runtime gate**：能阻止 path / capability / integration 等资源冲突，但锁治理、锁时间线和用户可理解解释仍需加强。
- **Human Gate policy**：支持 WorkItem planning gate 与 task workflow gate 的统一策略配置，但审批体验和自动/人工决策解释仍在完善中。
- **Project Agent**：支持项目 agent 配置、启动、唤醒、runs 和 state 查询，是持续项目自动化的雏形。

### 实验能力

这些能力已有设计或部分实现，不应被视为完全稳定交付面：

- **最大化安全并行物化**：typed dependency、lightweight contract、resource-aware wave packing 等优化已部分进入 compiler / optimizer / scheduler，但仍需要更多真实项目验证。
- **Spec Freeze / Acceptance Test Skeleton**：已作为并行 WorkPackage 的 contract 基线进入计划模型，但还不是完整规格治理系统。
- **Patch Queue / PatchSet / Integration Arbiter**：已有 patch set 持久化、integration run、drift approval、repair work package、batch integration barrier 等能力；真实 git integration target、repair loop 和 full verification 仍需继续 hardening。
- **Workflow platformization**：`DOCS/yaml-configured-built-in-node-platform.md` 描述的 YAML 编排平台方向已有部分落地，但该文档本身是历史设计，不代表完整实现。

### 需要外部服务验证的能力

这些能力依赖本地或外部 runtime，单元测试不能完全证明端到端可用：

- **Temporal dev server / worker**：完整执行需要启动 Temporal server 和 `app.temporal_app.worker`。
- **真实项目代码修改**：需要目标项目 repo、隔离 worktree、验证命令和权限边界。
- **真实 git patch integration**：需要可写 integration branch / worktree，并验证 patch apply、commit、target head 推进和回滚策略。
- **Claude CLI / agent backend**：需要本地 CLI、鉴权、profile、runtime limits 和网络环境。
- **Human approval loop**：需要 UI/API 调用审批接口或外部人审系统完成真实决策。

## 架构边界

```text
FastAPI API / Prototype UI
  -> SQLite repository and services
  -> Requirement planning integration
  -> Temporal Client

Temporal Worker
  -> TaskWorkflow: 单个 Task 的 durable pipeline orchestration
  -> WorkItemPlanExecutionWorkflow: materialized DAG parent execution
  -> IntegrationArbiterWorkflow: patch queue / integration orchestration
  -> ProjectAgentWorkflow: project-level autonomous scheduling loop
  -> Activities: SQLite persistence, worktree/git/agent execution, workflow runtime side effects

Requirement Planning Core
  -> Pure planning types, rules, compiler, optimizer, diagnostics
  -> 不直接依赖 app/db/Temporal/resource locks

Runtime Guards
  -> Human Gate
  -> Resource Lock
  -> Capacity / runtime limits
  -> Spec Freeze / Patch Queue / Integration Arbiter
```

Temporal workflow 只做确定性编排；SQLite、LangGraph / workflow runtime、文件、git、网络、时间和外部 agent 调用等副作用应放在 API、service 或 activity 层执行。

## 安装

```bash
python -m venv .venv
source .venv/Scripts/activate
pip install -e ".[dev]"
```

如果使用 `uv`：

```bash
uv sync --extra dev
```

## 运行测试

```bash
python -m pytest
python -m ruff check .
```

常用针对性测试入口：

```bash
python -m pytest tests/test_api_tasks.py tests/test_repository.py
python -m pytest tests/test_requirement_planning_execution_plan_compiler.py tests/test_execution_plan_parallelization_diagnostics.py
python -m pytest tests/test_materialized_plan_scheduler.py tests/test_worker_runtime.py tests/test_temporal_activities.py
python -m pytest tests/test_patch_queue_service.py tests/test_work_item_human_gate_config.py tests/test_project_agent_activities.py
```

## 本地运行

1. 启动 Temporal dev server：

```bash
temporal server start-dev
```

2. 启动 worker：

```bash
python -m app.temporal_app.worker
```

默认 `TEMPORAL_WORKER_MODE=all` 会在同一进程中启动 main/control 队列和 graph/agent 队列两个 poller。生产部署也可以拆成两个进程分别设置 `TEMPORAL_WORKER_MODE=main` 与 `TEMPORAL_WORKER_MODE=agent`；`TEMPORAL_TASK_QUEUE` 与 `TEMPORAL_AGENT_TASK_QUEUE` 必须非空且不同。

3. 启动 API：

```bash
uvicorn app.main:app --reload
```

## Prototype UI

启动 API 后打开：

```text
http://localhost:8000/ui
```

这是一个无构建步骤的可视化原型，直接调用现有 FastAPI 接口。它可以：

- 展示 `/health`、`/ready`、SQLite、Temporal、Worker 的运行状态。
- 创建和选择 Project，使用项目 `repo_path` 作为 worker 执行目录。
- 按项目和状态展示任务看板并筛选任务。
- 创建 WorkItem、生成 / 接受 / 物化计划，并查看 execution map / scheduling signal。
- 启动 materialized plan execution，查看 execution status、recovery actions、patch queue 和 integration status。
- 查看任务详情、events、artifacts、human gates、active locks 和 resource lock blocker。
- 调用 task start / cancel、batch start、human gate approve / request changes / reject 等控制面接口。
- 在 Temporal 未启动时显示 degraded readiness 和受控的 `503` 错误。
- 在 worker 未运行或 heartbeat 过期时提示任务可能停留在 `QUEUED`。

创建 Project、创建和查询任务只需要 SQLite；成功启动 TaskWorkflow 或 WorkItemPlanExecutionWorkflow 需要 Temporal dev server，完整执行到 `SUCCEEDED` 还需要 worker。

## Smoke test

推荐使用脚本化 smoke check：

```bash
python scripts/smoke_check.py
```

脚本会通过真实 HTTP API 检查 `/live`、`/health`、`/ready`、任务创建、任务启动，以及在 worker 可用时检查任务最终产物。启用 `API_AUTH_ENABLED=true` 时，可传入 `--api-key` 或设置 `TASK_MANAGER_SMOKE_API_KEY`。

### Temporal 未启动

只启动 API：

```bash
uvicorn app.main:app --reload
```

运行 degraded smoke check：

```bash
python scripts/smoke_check.py --expect degraded
```

预期结果：

- `/live` 返回 `200`。
- `/health` 返回 `200`。
- `/ready` 返回 `503`，其中 SQLite 为 `ok`，Temporal 为 `unavailable`，Worker 状态会单独展示。
- `POST /projects` 创建或复用 smoke check 项目成功。
- `POST /projects/{project_id}/tasks` 创建任务成功。
- `POST /tasks/{task_id}/start` 返回受控的 `503`。

### 只启动 Temporal server

启动 Temporal dev server 和 API：

```bash
temporal server start-dev
uvicorn app.main:app --reload
```

运行 Temporal smoke check：

```bash
python scripts/smoke_check.py --expect temporal
```

预期结果：

- `/ready` 返回 `200`。
- SQLite 和 Temporal 为 `ok`。
- Worker 可能为 `unavailable` 或 `stale`，表示尚未检测到可用执行器。
- Project 创建或复用成功。
- Project 下任务创建成功。
- 任务启动成功，状态进入 `QUEUED`。
- 如果 main worker 未启动，任务可能保持 `QUEUED`；如果 agent worker 未启动，graph Activity 可能在 agent 队列中等待。默认 worker 模式 `all` 会同时轮询两个队列。

### 启动完整链路

启动 Temporal dev server、worker 和 API：

```bash
temporal server start-dev
python -m app.temporal_app.worker
uvicorn app.main:app --reload
```

运行 worker smoke check：

```bash
python scripts/smoke_check.py --expect worker
```

预期最终结果：

- `/ready` 中 Worker 为 `ok`。
- task status 为 `SUCCEEDED`。
- events 包含创建、启动、graph step、成功事件。
- artifacts 包含 `INTAKE_SUMMARY`、`EXPLORE_REPORT`、`IMPLEMENT_PLAN`、`VERIFY_RESULT`、`DELIVERY_REPORT`。

仍可手动使用 curl 检查 API：

```bash
curl http://localhost:8000/live
curl http://localhost:8000/health
curl http://localhost:8000/ready
curl -X POST http://localhost:8000/projects \
  -H "Content-Type: application/json" \
  -d '{"name":"Demo project","repo_path":"D:/work/prj_task_manager","default_branch":"main"}'
curl -X POST http://localhost:8000/projects/{project_id}/tasks \
  -H "Content-Type: application/json" \
  -d '{"title":"Demo task","description":"Run the stub task graph."}'
curl -X POST http://localhost:8000/tasks/{task_id}/start
curl http://localhost:8000/tasks/{task_id}
```

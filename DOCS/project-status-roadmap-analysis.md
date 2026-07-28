# 项目现状与路线图分析

> **状态：historical-snapshot（2026-07-28 标注）**
>
> 本文记录的是早期 Long-running Task Manager MVP 时期的能力快照。当前项目已经演进为 WorkItem planning and execution orchestration platform；当前事实请优先查看 `README.md`、`DOCS/current-architecture-overview.md` 和 `DOCS/tasks/README.md`。

本文记录当前 Long-running Task Manager MVP 已经完成的能力、仍然存在的缺口，以及从当前原型继续演进的推荐路线。

## 当前实现快照

当前项目已经形成一个可运行的长任务管理 MVP：

```text
FastAPI API
  -> SQLite: tasks / events / artifacts
  -> Temporal Client: start TaskWorkflow
Temporal Worker
  -> TaskWorkflow: deterministic orchestration only
  -> Activities: SQLite persistence + LangGraph execution
LangGraph TaskGraph
  -> INTAKE -> EXPLORE -> PLAN -> VERIFY -> DELIVER
```

核心边界已经比较清楚：

- FastAPI 负责 HTTP API、健康检查、任务创建、任务启动和原型 UI。
- SQLite 负责保存任务、事件和产物。
- Temporal 负责长任务的 durable orchestration。
- Temporal workflow 只做确定性编排；数据库、LangGraph、时间、网络等副作用放在 API 或 activity 层。
- LangGraph 目前提供一个 stub 任务图，用于产出阶段性 artifacts 并验证长任务链路。

## 已经具备的能力

### API 与持久化

项目已经提供基础任务 API：

```text
GET  /health
GET  /ready
GET  /ui
POST /tasks
GET  /tasks
GET  /tasks/{task_id}
POST /tasks/{task_id}/start
```

SQLite 中已经有三类核心数据：

```text
tasks
task_events
artifacts
```

目前可以完成：

- 创建任务。
- 查看任务列表。
- 按状态过滤任务列表。
- 查看任务详情。
- 记录任务事件。
- 记录任务产物。
- 保存 workflow id 和 run id。
- 跟踪任务状态：`CREATED`、`QUEUED`、`RUNNING`、`SUCCEEDED`、`FAILED`。

### Temporal 降级处理

Temporal 不可用时，`POST /tasks/{task_id}/start` 已经不会再暴露原始 `500`，而是返回受控的 `503`。

`/ready` 也已经增强为组件级 readiness：

```json
{
  "status": "not_ready",
  "checks": {
    "sqlite": {"status": "ok"},
    "temporal": {"status": "unavailable", "detail": "..."}
  }
}
```

这让开发者和 UI 都能清楚区分：

- API 是否存活。
- SQLite 是否可用。
- Temporal 是否可用。
- 当前系统是否能够启动长任务。

### Smoke check

项目已经有脚本化 smoke check：

```bash
python scripts/smoke_check.py
python scripts/smoke_check.py --expect degraded
python scripts/smoke_check.py --expect temporal
python scripts/smoke_check.py --expect worker
```

它覆盖：

- `/health`。
- `/ready`。
- 创建任务。
- 启动任务。
- worker 可用时轮询任务最终状态。
- 验证预期 artifacts。

完整 worker 模式下预期产物包括：

```text
INTAKE_SUMMARY
EXPLORE_REPORT
IMPLEMENT_PLAN
VERIFY_RESULT
DELIVERY_REPORT
```

### 原型 UI 与 Worker 可观测性

项目已经有无构建步骤的原型 UI：

```text
GET /ui
```

它直接由 FastAPI 返回 inline HTML/CSS/JavaScript，调用现有 API，可以：

- 展示 `/health` 和 `/ready`。
- 展示 SQLite、Temporal 和 Worker 状态。
- 按状态展示任务看板。
- 创建任务。
- 查看任务详情、events 和 artifacts。
- 调用 `/tasks/{task_id}/start`。
- 在 Temporal 未启动时显示 degraded readiness 和受控 `503` 错误。
- 在 worker 未运行或 heartbeat 过期时提示任务可能停留在 `QUEUED`。

## 当前主要缺口

### 1. 完整 Temporal + Worker 链路仍需在可用环境中验证

在没有 Temporal dev server 的环境中，当前只能验证 degraded 模式。项目已经支持完整链路，但仍需要在 Temporal server 和 worker 都可用的环境中运行：

```bash
temporal server start-dev
python -m app.temporal_app.worker
uvicorn app.main:app --reload
python scripts/smoke_check.py --expect worker
```

成功标准是：

- 任务从 `CREATED` 进入 `QUEUED`。
- worker 接收 workflow。
- 任务进入 `RUNNING`。
- LangGraph stub 执行完成。
- 最终状态为 `SUCCEEDED`。
- artifacts 包含五个预期阶段产物。

### 2. 失败、重试和取消语义仍然较弱

当前有 `FAILED` 状态，但产品语义还不完整：

- UI 没有突出展示失败原因。
- 失败任务如何 retry 还没有明确 API。
- Temporal workflow id 与 retry 幂等性还需要设计。
- 尚未支持取消任务。
- 尚未支持 `CANCELLED`、`NEEDS_HUMAN` 等更完整状态。

### 3. LangGraph 仍是 stub 执行图

当前 LangGraph 流程是 MVP stub：

```text
INTAKE -> EXPLORE -> PLAN -> VERIFY -> DELIVER
```

它适合验证长任务链路，但还不是完整智能任务执行器。未来需要把每个阶段替换为更真实的实现：

- `INTAKE`: 解析用户目标、约束和成功标准。
- `EXPLORE`: 搜索代码和上下文，形成探索报告。
- `PLAN`: 生成结构化执行计划。
- `VERIFY`: 运行独立验证。
- `DELIVER`: 交付最终报告和可追踪 artifacts。

## 推荐下一步

当前最值得做的下一步是：验证完整 Temporal + Worker 链路，并围绕失败、重试和取消补齐产品语义。

原因：

- `/ui` 已经具备任务看板、状态筛选、自动刷新、事件时间线和产物卡片。
- `/ready` 已经能区分 SQLite、Temporal server 和 Worker heartbeat。
- 现在最关键的未知点是完整链路在 Temporal server + worker 都可用时是否能稳定跑到 `SUCCEEDED`。
- 任务卡住、失败、重试和取消是长任务系统进入真实使用前必须补齐的能力。

推荐近期增强范围：

1. 在可用环境中运行完整链路 smoke check：
   - `temporal server start-dev`
   - `python -m app.temporal_app.worker`
   - `uvicorn app.main:app --reload`
   - `python scripts/smoke_check.py --expect worker`
2. 增强失败原因展示：
   - 失败阶段
   - 错误类型
   - 错误信息
   - 相关 event/artifact
3. 设计 retry 语义：
   - 复用原 task 还是创建新 task
   - workflow id 如何处理
   - 失败任务能否保留历史 artifacts
4. 设计 cancel 语义：
   - 新增 `CANCELLED` 状态
   - API 取消 Temporal workflow
   - UI 显示取消原因和时间
5. 后续再考虑把 inline UI 拆分到 `app/static/`。

## 近中期路线图

### 阶段 1：稳定当前 MVP

目标是让本地开发和 demo 流程可靠：

- 完成 demo-ready `/ui` 看板。
- 保持 degraded 模式可用。
- 保持 smoke check 可重复运行。
- 扩展 UI/API 测试覆盖关键路径。
- 在 README 和 DOCS 中记录运行方式、已知限制和验证方法。

### 阶段 2：强化工作流可观测性

目标是让用户知道任务为什么卡住、正在做什么、产出了什么：

- 更细粒度的 workflow events。
- 更结构化的 artifact payload。
- UI 中突出当前阶段。
- 展示 worker 是否在消费任务。
- 区分 Temporal server 可用和 worker 可用。

### 阶段 3：补齐失败、重试和取消

目标是让长任务系统具备真实操作语义：

- 增加失败原因展示。
- 设计 retry API。
- 设计 cancel API。
- 增加 `CANCELLED` 等状态。
- 明确 Temporal workflow id、run id 与 retry 的关系。

### 阶段 4：从固定链路演进到任务图

目标是从单一固定流程演进到更通用的任务编排：

```text
EXPLORE -> PLAN -> IMPLEMENT -> VERIFY -> DELIVER
```

进一步演进为：

```text
TaskGraph
  -> Node dependencies
  -> retry policy
  -> human approval gates
  -> repair / replan loops
```

Temporal 负责 durable orchestration，LangGraph 负责 reasoning flow，SQLite 或后续数据库负责可查询状态。

### 阶段 5：引入隔离工作区与集成流程

目标是让任务执行可以安全修改代码并验证结果：

```text
ProjectAgentWorkflow
  -> TaskWorkflow
  -> LangGraph TaskGraph
  -> Git worktree / branch
  -> IntegrationWorkflow
```

关键能力包括：

- 每个任务独立 worktree。
- 产出 patch/artifact。
- 独立 verification。
- 合并前集成验证。
- 失败时保留可诊断上下文。

## 风险与约束

- 当前 UI 使用 inline HTML，适合快速原型；如果继续增长，应后续拆到 `app/static/`。
- Temporal server 不可用时只能验证 degraded 模式，完整 worker 模式需要外部运行环境。
- 当前 `FAILED` 任务虽然在状态集合中可 startable，但已有 `workflow_id` 的任务会被 `/start` 拒绝；retry 需要单独设计。
- 目前没有生产级权限、认证、多用户隔离或审计模型。
- SQLite 适合 MVP，本地 demo 足够；生产化需要重新评估数据库和迁移策略。

## 验证计划

基础代码验证：

```bash
python -m ruff check .
python -m pytest -q
```

API degraded 模式：

```bash
uvicorn app.main:app --reload
python scripts/smoke_check.py --expect degraded
```

Temporal server 可用时：

```bash
temporal server start-dev
uvicorn app.main:app --reload
python scripts/smoke_check.py --expect temporal
```

完整 worker 链路：

```bash
temporal server start-dev
python -m app.temporal_app.worker
uvicorn app.main:app --reload
python scripts/smoke_check.py --expect worker
```

UI 验证入口：

```text
http://127.0.0.1:8000/ui
```

手动检查重点：

- readiness 卡片是否准确。
- 任务看板是否按状态分组。
- 创建任务是否进入 `CREATED`。
- 启动任务是否进入 `QUEUED` 或显示受控 `503`。
- 任务详情是否显示 events 和 artifacts。
- 自动刷新是否能更新任务状态。
- Temporal 不可用时 UI 是否仍然可用。

## 结论

这个项目已经完成了长任务管理系统的核心 MVP：API、SQLite、Temporal 接入、LangGraph stub、readiness、smoke check 和原型 UI 都已经存在。

当前最值得投入的方向不是立即引入复杂前端或重构架构，而是把已有能力组织成一个可演示、可观察、可操作的任务看板。这样可以快速提升产品感，也能更清楚地暴露下一阶段应该补齐的 retry、cancel、worker observability 和真实 LangGraph 执行能力。

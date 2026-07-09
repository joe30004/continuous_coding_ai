# Long-running Task Manager MVP

一个基于 Python + FastAPI + Temporal Python SDK + LangGraph Python + SQLite 的长时间任务运行系统 MVP。

## 架构边界

```text
FastAPI API
  -> SQLite: projects / tasks / events / artifacts
  -> Temporal Client: start TaskWorkflow
Temporal Worker
  -> TaskWorkflow: deterministic orchestration only
  -> Activities: SQLite persistence + LangGraph execution
LangGraph TaskGraph
  -> INTAKE -> EXPLORE -> PLAN -> VERIFY -> DELIVER
```

Temporal workflow 只做确定性编排；SQLite、LangGraph、文件/网络/时间等副作用全部在 activity 或 API 层执行。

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

## 本地运行

1. 启动 Temporal dev server：

```bash
temporal server start-dev
```

2. 启动 worker：

```bash
python -m app.temporal_app.worker
```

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

- 展示 `/health`、`/ready`、SQLite、Temporal、Worker 的运行状态
- 创建和选择 Project，使用项目 `repo_path` 作为 worker 执行目录
- 按项目和状态展示任务看板并筛选任务
- 在选中项目下创建任务并刷新任务列表
- 查看任务详情、events 和 artifacts
- 调用 `POST /tasks/{task_id}/start` 启动任务
- 在 Temporal 未启动时显示 degraded readiness 和受控的 `503` 错误
- 在 worker 未运行或 heartbeat 过期时提示任务可能停留在 `QUEUED`

创建 Project、创建和查询任务只需要 SQLite；成功启动任务需要 Temporal dev server，完整执行到 `SUCCEEDED` 还需要 worker。
Temporal server 可用只表示任务可以被提交到 Temporal；Worker 状态来自 SQLite 中的 heartbeat，用于判断是否有执行器正在消费任务。
Worker 执行任务时会读取任务所属 Project，并把 Project 的 `repo_path` 作为验证命令的工作目录。

## Smoke test

推荐使用脚本化 smoke check：

```bash
python scripts/smoke_check.py
```

脚本会通过真实 HTTP API 检查 `/health`、`/ready`、任务创建、任务启动，以及在 worker 可用时检查任务最终产物。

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

- `/health` 返回 `200`
- `/ready` 返回 `503`，其中 SQLite 为 `ok`，Temporal 为 `unavailable`，Worker 状态会单独展示
- `POST /projects` 创建或复用 smoke check 项目成功
- `POST /projects/{project_id}/tasks` 创建任务成功
- `POST /tasks/{task_id}/start` 返回受控的 `503`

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

- `/ready` 返回 `200`
- SQLite 和 Temporal 为 `ok`
- Worker 可能为 `unavailable` 或 `stale`，表示尚未检测到可用执行器
- Project 创建或复用成功
- Project 下任务创建成功
- 任务启动成功，状态进入 `QUEUED`
- 如果 worker 未启动，任务可能保持 `QUEUED`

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

- `/ready` 中 Worker 为 `ok`
- task status 为 `SUCCEEDED`
- events 包含创建、启动、graph step、成功事件
- artifacts 包含 `INTAKE_SUMMARY`、`EXPLORE_REPORT`、`IMPLEMENT_PLAN`、`VERIFY_RESULT`、`DELIVERY_REPORT`

仍可手动使用 curl 检查 API：

```bash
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

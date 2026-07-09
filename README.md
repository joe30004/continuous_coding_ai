# Long-running Task Manager MVP

一个基于 Python + FastAPI + Temporal Python SDK + LangGraph Python + SQLite 的长时间任务运行系统 MVP。

## 架构边界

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

## Smoke test

创建任务：

```bash
curl -X POST http://localhost:8000/tasks \
  -H "Content-Type: application/json" \
  -d '{"title":"Demo task","description":"Run the stub task graph."}'
```

启动任务：

```bash
curl -X POST http://localhost:8000/tasks/{task_id}/start
```

查看任务详情：

```bash
curl http://localhost:8000/tasks/{task_id}
```

预期最终结果：

- task status 为 `SUCCEEDED`
- events 包含创建、启动、graph step、成功事件
- artifacts 包含 `INTAKE_SUMMARY`、`EXPLORE_REPORT`、`IMPLEMENT_PLAN`、`VERIFY_RESULT`、`DELIVERY_REPORT`

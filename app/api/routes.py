from inspect import isawaitable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse
from temporalio.exceptions import WorkflowAlreadyStartedError

from app.api.schemas import (
    ArtifactResponse,
    CreateTaskRequest,
    StartTaskResponse,
    TaskDetailResponse,
    TaskEventResponse,
    TaskResponse,
    TaskSummary,
)
from app.config import Settings, get_settings
from app.db.connection import check_connection
from app.db.repository import STARTABLE_STATUSES, TASK_STATUS_QUEUED, TaskRepository
from app.temporal_app.client import get_temporal_client
from app.temporal_app.workflows import TaskWorkflow

router = APIRouter()


def get_repository() -> TaskRepository:
    return TaskRepository()


RepositoryDep = Annotated[TaskRepository, Depends(get_repository)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
TemporalClientDep = Annotated[object, Depends(get_temporal_client)]


def to_task_response(task) -> TaskResponse:
    return TaskResponse(**task.__dict__)


def to_task_summary(task) -> TaskSummary:
    return TaskSummary(
        id=task.id,
        title=task.title,
        status=task.status,
        workflow_id=task.workflow_id,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


async def resolve_temporal_client_for_ready(request: Request) -> object:
    dependency = request.app.dependency_overrides.get(get_temporal_client, get_temporal_client)
    result = dependency()
    if isawaitable(result):
        return await result
    return result


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    request: Request,
    response: Response,
    settings: SettingsDep,
) -> dict[str, Any]:
    checks: dict[str, dict[str, str]] = {}

    try:
        check_connection(settings.sqlite_path)
        checks["sqlite"] = {"status": "ok"}
    except Exception as exc:
        checks["sqlite"] = {"status": "unavailable", "detail": str(exc)}

    try:
        await resolve_temporal_client_for_ready(request)
        checks["temporal"] = {"status": "ok"}
    except HTTPException as exc:
        checks["temporal"] = {"status": "unavailable", "detail": str(exc.detail)}
    except Exception as exc:
        checks["temporal"] = {"status": "unavailable", "detail": str(exc)}

    is_ready = all(check["status"] == "ok" for check in checks.values())
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ready" if is_ready else "not_ready",
        "checks": checks,
    }


@router.get("/ui", response_class=HTMLResponse)
def ui() -> str:
    return """
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Task Manager</title>
  <link rel="icon" href="data:,">
  <style>
    :root {
      color-scheme: light;
      --bg: #f6f8fb;
      --panel: #ffffff;
      --text: #162033;
      --muted: #65758b;
      --border: #d9e1ec;
      --primary: #2563eb;
      --ok: #15803d;
      --warn: #b45309;
      --bad: #b91c1c;
      --soft-ok: #dcfce7;
      --soft-warn: #fef3c7;
      --soft-bad: #fee2e2;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
        "Segoe UI", sans-serif;
    }
    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
      padding: 1.5rem 2rem;
      background: #0f172a;
      color: white;
    }
    h1, h2, h3 { margin: 0; }
    header p { margin: 0.35rem 0 0; color: #cbd5e1; }
    main { padding: 1.5rem 2rem 2rem; }
    button {
      border: 0;
      border-radius: 0.6rem;
      background: var(--primary);
      color: white;
      cursor: pointer;
      font-weight: 700;
      padding: 0.7rem 1rem;
    }
    button:disabled { cursor: wait; opacity: 0.65; }
    input, textarea {
      width: 100%;
      border: 1px solid var(--border);
      border-radius: 0.6rem;
      font: inherit;
      padding: 0.7rem 0.8rem;
    }
    textarea { min-height: 7rem; resize: vertical; }
    label { display: grid; gap: 0.4rem; font-weight: 700; }
    .grid { display: grid; grid-template-columns: 360px 1fr; gap: 1rem; }
    .panel {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 1rem;
      box-shadow: 0 10px 30px rgb(15 23 42 / 0.06);
      padding: 1rem;
    }
    .status-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 0.75rem;
      margin-bottom: 1rem;
    }
    .status-card { display: grid; gap: 0.3rem; }
    .muted { color: var(--muted); }
    .stack { display: grid; gap: 1rem; }
    .task-list { display: grid; gap: 0.6rem; margin-top: 0.8rem; }
    .task-item {
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      cursor: pointer;
      padding: 0.75rem;
    }
    .task-item:hover, .task-item.selected { border-color: var(--primary); }
    .row { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; }
    .badge {
      border-radius: 999px;
      display: inline-flex;
      font-size: 0.78rem;
      font-weight: 800;
      padding: 0.2rem 0.55rem;
    }
    .ok { background: var(--soft-ok); color: var(--ok); }
    .warn { background: var(--soft-warn); color: var(--warn); }
    .bad { background: var(--soft-bad); color: var(--bad); }
    .neutral { background: #e2e8f0; color: #334155; }
    .message {
      border-radius: 0.75rem;
      margin-bottom: 1rem;
      padding: 0.8rem 1rem;
    }
    .hidden { display: none; }
    .timeline, .artifact-list { display: grid; gap: 0.6rem; margin-top: 0.75rem; }
    .event, .artifact {
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      padding: 0.75rem;
    }
    pre {
      background: #0f172a;
      border-radius: 0.6rem;
      color: #dbeafe;
      overflow: auto;
      padding: 0.75rem;
      white-space: pre-wrap;
    }
    @media (max-width: 900px) {
      header { align-items: flex-start; flex-direction: column; }
      main { padding: 1rem; }
      .grid, .status-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Task Manager</h1>
      <p>可视化原型：通过当前 FastAPI 接口管理长时间任务。</p>
    </div>
    <button id="refresh-button" type="button">刷新</button>
  </header>
  <main>
    <div id="message-area" class="message hidden"></div>
    <section id="readiness-panel" class="status-grid"></section>
    <div class="grid">
      <aside class="stack">
        <section class="panel">
          <h2>创建任务</h2>
          <form id="task-form" class="stack">
            <label>标题
              <input id="task-title" maxlength="200" required placeholder="例如：整理需求">
            </label>
            <label>描述
              <textarea id="task-description" required
                placeholder="描述这次长任务需要完成什么"></textarea>
            </label>
            <button type="submit">创建任务</button>
          </form>
        </section>
        <section class="panel">
          <div class="row">
            <h2>任务列表</h2>
            <span id="task-count" class="muted">0</span>
          </div>
          <div id="task-list" class="task-list"></div>
        </section>
      </aside>
      <section id="task-detail" class="panel">
        <h2>任务详情</h2>
        <p class="muted">选择或创建一个任务后查看事件、产物和启动状态。</p>
      </section>
    </div>
  </main>
  <script>
    const state = { tasks: [], selectedTaskId: null };
    const messageArea = document.querySelector('#message-area');

    function badgeClass(status) {
      if (['ok', 'ready', 'SUCCEEDED'].includes(status)) return 'ok';
      if (['unavailable', 'not_ready', 'FAILED'].includes(status)) return 'bad';
      if (['QUEUED', 'RUNNING', 'CREATED'].includes(status)) return 'warn';
      return 'neutral';
    }

    function showMessage(text, kind = 'neutral') {
      messageArea.textContent = text;
      messageArea.className = `message ${kind}`;
    }

    function clearMessage() {
      messageArea.textContent = '';
      messageArea.className = 'message hidden';
    }

    function formatPayload(value) {
      if (value === null || value === undefined) return '';
      return JSON.stringify(value, null, 2);
    }

    async function api(path, options = {}) {
      const response = await fetch(path, {
        headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
        ...options,
      });
      const text = await response.text();
      let body = text;
      try { body = text ? JSON.parse(text) : null; } catch (_) {}
      if (!response.ok) {
        const detail = body && body.detail ? body.detail : body;
        const error = new Error(typeof detail === 'string' ? detail : formatPayload(detail));
        error.status = response.status;
        error.body = body;
        throw error;
      }
      return body;
    }

    async function requestAllowingError(path) {
      const response = await fetch(path);
      const text = await response.text();
      let body = text;
      try { body = text ? JSON.parse(text) : null; } catch (_) {}
      return { status: response.status, body };
    }

    function renderReadinessCard(name, status, detail = '') {
      const label = status || 'unknown';
      return `
        <article class="panel status-card">
          <span class="muted">${name}</span>
          <strong class="badge ${badgeClass(label)}">${label}</strong>
          ${detail ? `<small class="muted">${detail}</small>` : ''}
        </article>
      `;
    }

    async function loadReadiness() {
      const health = await requestAllowingError('/health');
      const ready = await requestAllowingError('/ready');
      const readyBody = ready.body || {};
      const checks = readyBody.checks || {};
      const cards = [
        renderReadinessCard('/health', health.body?.status || health.status),
        renderReadinessCard('/ready', readyBody.status || ready.status),
        renderReadinessCard('SQLite', checks.sqlite?.status, checks.sqlite?.detail),
        renderReadinessCard('Temporal', checks.temporal?.status, checks.temporal?.detail),
      ];
      document.querySelector('#readiness-panel').innerHTML = cards.join('');
    }

    function renderTaskList() {
      const list = document.querySelector('#task-list');
      document.querySelector('#task-count').textContent = `${state.tasks.length} 个任务`;
      if (!state.tasks.length) {
        list.innerHTML = '<p class="muted">暂无任务。先创建一个任务。</p>';
        return;
      }
      list.innerHTML = state.tasks.map((task) => `
        <article class="task-item ${task.id === state.selectedTaskId ? 'selected' : ''}"
          data-task-id="${task.id}">
          <div class="row">
            <strong>${task.title}</strong>
            <span class="badge ${badgeClass(task.status)}">${task.status}</span>
          </div>
          <small class="muted">${task.created_at}</small>
          <br>
          <small class="muted">${task.workflow_id ? 'workflow 已创建' : '尚未启动'}</small>
        </article>
      `).join('');
      list.querySelectorAll('[data-task-id]').forEach((item) => {
        item.addEventListener('click', () => selectTask(item.dataset.taskId));
      });
    }

    async function loadTasks() {
      state.tasks = await api('/tasks?limit=50');
      renderTaskList();
    }

    function renderDetail(detail) {
      const task = detail.task;
      const events = detail.events || [];
      const artifacts = detail.artifacts || [];
      document.querySelector('#task-detail').innerHTML = `
        <div class="row">
          <div>
            <h2>${task.title}</h2>
            <p class="muted">${task.id}</p>
          </div>
          <span class="badge ${badgeClass(task.status)}">${task.status}</span>
        </div>
        <p>${task.description}</p>
        <div class="row">
          <small class="muted">更新于 ${task.updated_at}</small>
          <button id="start-task-button" type="button">启动任务</button>
        </div>
        <h3>事件</h3>
        <div class="timeline">
          ${events.length ? events.map((event) => `
            <article class="event">
              <strong>${event.type}</strong>
              <p>${event.message}</p>
              <small class="muted">${event.created_at}</small>
              ${event.payload ? `<pre>${formatPayload(event.payload)}</pre>` : ''}
            </article>
          `).join('') : '<p class="muted">暂无事件。</p>'}
        </div>
        <h3>产物</h3>
        <div class="artifact-list">
          ${artifacts.length ? artifacts.map((artifact) => `
            <article class="artifact">
              <strong>${artifact.type}</strong>
              <p>${artifact.name}</p>
              <small class="muted">${artifact.created_at}</small>
              <pre>${formatPayload(artifact.payload)}</pre>
            </article>
          `).join('') : '<p class="muted">暂无产物。</p>'}
        </div>
      `;
      document.querySelector('#start-task-button').addEventListener('click', startSelectedTask);
    }

    async function selectTask(taskId) {
      state.selectedTaskId = taskId;
      renderTaskList();
      const detail = await api(`/tasks/${taskId}`);
      renderDetail(detail);
    }

    async function createTask(event) {
      event.preventDefault();
      clearMessage();
      const title = document.querySelector('#task-title').value.trim();
      const description = document.querySelector('#task-description').value.trim();
      try {
        const task = await api('/tasks', {
          method: 'POST',
          body: JSON.stringify({ title, description }),
        });
        event.target.reset();
        showMessage(`已创建任务：${task.title}`, 'ok');
        await loadTasks();
        await selectTask(task.id);
      } catch (error) {
        showMessage(`创建失败：${error.message}`, 'bad');
      }
    }

    async function startSelectedTask() {
      if (!state.selectedTaskId) return;
      clearMessage();
      const button = document.querySelector('#start-task-button');
      button.disabled = true;
      try {
        const result = await api(`/tasks/${state.selectedTaskId}/start`, { method: 'POST' });
        showMessage(`任务已启动：${result.workflow_id}`, 'ok');
        await loadTasks();
        await selectTask(state.selectedTaskId);
      } catch (error) {
        showMessage(`启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        button.disabled = false;
      }
    }

    async function refreshAll() {
      clearMessage();
      try {
        await loadReadiness();
        await loadTasks();
        if (state.selectedTaskId) await selectTask(state.selectedTaskId);
      } catch (error) {
        showMessage(`刷新失败：${error.message}`, 'bad');
      }
    }

    document.querySelector('#task-form').addEventListener('submit', createTask);
    document.querySelector('#refresh-button').addEventListener('click', refreshAll);
    refreshAll();
  </script>
</body>
</html>
"""


@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(request: CreateTaskRequest, repository: RepositoryDep) -> TaskResponse:
    task = repository.create_task(request.title, request.description)
    return to_task_response(task)


@router.get("/tasks", response_model=list[TaskSummary])
def list_tasks(
    repository: RepositoryDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[TaskSummary]:
    return [
        to_task_summary(task)
        for task in repository.list_tasks(status=status_filter, limit=limit)
    ]


@router.get("/tasks/{task_id}", response_model=TaskDetailResponse)
def get_task(task_id: str, repository: RepositoryDep) -> TaskDetailResponse:
    detail = repository.get_task_detail(task_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return TaskDetailResponse(
        task=to_task_response(detail.task),
        events=[TaskEventResponse(**event.__dict__) for event in detail.events],
        artifacts=[ArtifactResponse(**artifact.__dict__) for artifact in detail.artifacts],
    )


@router.post("/tasks/{task_id}/start", response_model=StartTaskResponse)
async def start_task(
    task_id: str,
    repository: RepositoryDep,
    settings: SettingsDep,
    temporal_client: TemporalClientDep,
) -> StartTaskResponse:
    task = repository.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    if task.status not in STARTABLE_STATUSES or task.workflow_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Task is already started")

    workflow_id = f"task-{task_id}"
    try:
        handle = await temporal_client.start_workflow(
            TaskWorkflow.run,
            task_id,
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except WorkflowAlreadyStartedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workflow is already started",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to start Temporal workflow: {exc}",
        ) from exc

    run_id = getattr(handle, "result_run_id", None) or getattr(handle, "run_id", None)
    updated = repository.set_workflow_metadata(
        task_id,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
        status=TASK_STATUS_QUEUED,
    )
    repository.append_event(
        task_id,
        "WORKFLOW_STARTED",
        "Temporal workflow started",
        {"workflow_id": workflow_id, "workflow_run_id": run_id},
    )
    return StartTaskResponse(
        task_id=task_id,
        workflow_id=workflow_id,
        status=updated.status if updated else TASK_STATUS_QUEUED,
    )

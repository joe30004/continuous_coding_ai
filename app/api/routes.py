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
from app.db.repository import (
    STARTABLE_STATUSES,
    TASK_STATUS_QUEUED,
    RuntimeComponentHealth,
    TaskRepository,
)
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


def runtime_health_to_check(health: RuntimeComponentHealth) -> dict[str, Any]:
    check: dict[str, Any] = {
        "status": health.status,
        "detail": health.detail,
        "name": health.name,
    }
    if health.last_seen_at is not None:
        check["last_seen_at"] = health.last_seen_at
    if health.age_seconds is not None:
        check["age_seconds"] = round(health.age_seconds, 3)
    if health.reported_status is not None:
        check["reported_status"] = health.reported_status
    if health.metadata is not None:
        check["metadata"] = health.metadata
    return check


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    request: Request,
    response: Response,
    settings: SettingsDep,
    repository: RepositoryDep,
) -> dict[str, Any]:
    checks: dict[str, dict[str, Any]] = {}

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

    try:
        worker_health = repository.get_runtime_component_health(
            settings.worker_runtime_component_name,
            stale_after_seconds=settings.worker_heartbeat_stale_after_seconds,
        )
        checks["worker"] = runtime_health_to_check(worker_health)
    except Exception as exc:
        checks["worker"] = {"status": "unavailable", "detail": str(exc)}

    hard_checks_ok = all(
        checks[name]["status"] == "ok"
        for name in ("sqlite", "temporal")
        if name in checks
    )
    if not hard_checks_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ready" if hard_checks_ok else "not_ready",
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
      --soft-primary: #dbeafe;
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
    button:disabled { cursor: not-allowed; opacity: 0.55; }
    button.secondary {
      background: #e2e8f0;
      color: #334155;
    }
    button:focus-visible, input:focus-visible, textarea:focus-visible {
      outline: 3px solid #93c5fd;
      outline-offset: 2px;
    }
    input, textarea {
      width: 100%;
      border: 1px solid var(--border);
      border-radius: 0.6rem;
      font: inherit;
      padding: 0.7rem 0.8rem;
    }
    input[type="checkbox"] { width: auto; }
    textarea { min-height: 7rem; resize: vertical; }
    label { display: grid; gap: 0.4rem; font-weight: 700; }
    .toolbar {
      align-items: center;
      display: flex;
      flex-wrap: wrap;
      gap: 0.75rem;
      justify-content: flex-end;
    }
    .auto-refresh {
      align-items: center;
      color: #cbd5e1;
      display: inline-flex;
      font-weight: 700;
      gap: 0.45rem;
    }
    .grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 420px;
      gap: 1rem;
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 1rem;
      box-shadow: 0 10px 30px rgb(15 23 42 / 0.06);
      padding: 1rem;
    }
    .status-grid, .summary-grid {
      display: grid;
      gap: 0.75rem;
      margin-bottom: 1rem;
    }
    .status-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); }
    .summary-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); }
    .status-card, .summary-card { display: grid; gap: 0.3rem; }
    .summary-card strong { font-size: 1.6rem; }
    .muted { color: var(--muted); }
    .stack { display: grid; gap: 1rem; }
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
    .primary-soft { background: var(--soft-primary); color: #1d4ed8; }
    .message {
      border-radius: 0.75rem;
      margin-bottom: 1rem;
      padding: 0.8rem 1rem;
    }
    .hidden { display: none; }
    .status-filter {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
      margin-bottom: 1rem;
    }
    .filter-button {
      background: #e2e8f0;
      color: #334155;
      padding: 0.5rem 0.8rem;
    }
    .filter-button.active {
      background: var(--primary);
      color: white;
    }
    .task-board {
      display: grid;
      gap: 0.75rem;
      grid-template-columns: repeat(5, minmax(180px, 1fr));
      overflow-x: auto;
      padding-bottom: 0.25rem;
    }
    .lane {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 1rem;
      min-width: 180px;
      padding: 0.75rem;
    }
    .lane-header { margin-bottom: 0.7rem; }
    .task-stack { display: grid; gap: 0.6rem; }
    .task-card {
      background: white;
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      cursor: pointer;
      padding: 0.75rem;
      text-align: left;
      width: 100%;
    }
    .task-card:hover, .task-card.selected { border-color: var(--primary); }
    .task-card strong { display: block; margin-bottom: 0.4rem; }
    .task-meta { display: grid; gap: 0.2rem; margin-top: 0.55rem; }
    .detail-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0.6rem;
      margin: 0.75rem 0;
    }
    .detail-item {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 0.65rem;
      padding: 0.6rem;
      word-break: break-word;
    }
    .timeline, .artifact-list { display: grid; gap: 0.6rem; margin-top: 0.75rem; }
    .event, .artifact {
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      padding: 0.75rem;
    }
    .event { border-left: 4px solid var(--primary); }
    details { margin-top: 0.5rem; }
    pre {
      background: #0f172a;
      border-radius: 0.6rem;
      color: #dbeafe;
      overflow: auto;
      padding: 0.75rem;
      white-space: pre-wrap;
    }
    @media (max-width: 1100px) {
      .grid { grid-template-columns: 1fr; }
      .task-board { grid-template-columns: repeat(5, minmax(220px, 1fr)); }
    }
    @media (max-width: 900px) {
      header { align-items: flex-start; flex-direction: column; }
      main { padding: 1rem; }
      .status-grid, .summary-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Task Manager</h1>
      <p>可视化任务看板：观察 readiness、任务状态、事件和产物。</p>
    </div>
    <div class="toolbar">
      <label class="auto-refresh">
        <input id="auto-refresh" type="checkbox">
        自动刷新 5s
      </label>
      <button id="refresh-button" type="button">刷新</button>
    </div>
  </header>
  <main>
    <div id="message-area" class="message hidden" aria-live="polite"></div>
    <section id="readiness-panel" class="status-grid"></section>
    <section id="summary-panel" class="summary-grid"></section>
    <div class="grid">
      <section class="stack">
        <section class="panel">
          <div class="row">
            <div>
              <h2>任务看板</h2>
              <p class="muted">按状态分组展示任务；点击卡片查看详情。</p>
            </div>
            <span id="last-refresh" class="muted">尚未刷新</span>
          </div>
          <div id="status-filter" class="status-filter"></div>
          <div id="task-board" class="task-board"></div>
        </section>
      </section>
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
        <section id="task-detail" class="panel">
          <h2>任务详情</h2>
          <p class="muted">选择或创建一个任务后查看事件、产物和启动状态。</p>
        </section>
      </aside>
    </div>
  </main>
  <script>
    const STATUSES = ['CREATED', 'QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED'];
    const FILTERS = ['ALL', ...STATUSES];
    const ARTIFACT_STAGE_BY_TYPE = {
      INTAKE_SUMMARY: 'INTAKE',
      EXPLORE_REPORT: 'EXPLORE',
      IMPLEMENT_PLAN: 'PLAN',
      VERIFY_RESULT: 'VERIFY',
      DELIVERY_REPORT: 'DELIVER',
    };
    const state = {
      tasksByStatus: Object.fromEntries(STATUSES.map((status) => [status, []])),
      selectedTaskId: null,
      selectedFilter: 'ALL',
      workerStatus: 'unknown',
      autoRefreshTimer: null,
    };
    const messageArea = document.querySelector('#message-area');

    function escapeHtml(value) {
      return String(value ?? '').replace(/[&<>"']/g, (char) => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;',
      }[char]));
    }

    function badgeClass(status) {
      if (['ok', 'ready', 'SUCCEEDED'].includes(status)) return 'ok';
      if (['unavailable', 'not_ready', 'failed', 'FAILED'].includes(status)) return 'bad';
      if (['stale', 'QUEUED', 'RUNNING', 'CREATED'].includes(status)) return 'warn';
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

    function allTasks() {
      return STATUSES.flatMap((status) => state.tasksByStatus[status] || []);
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
          <span class="muted">${escapeHtml(name)}</span>
          <strong class="badge ${badgeClass(label)}">${escapeHtml(label)}</strong>
          ${detail ? `<small class="muted">${escapeHtml(detail)}</small>` : ''}
        </article>
      `;
    }

    async function loadReadiness() {
      const health = await requestAllowingError('/health');
      const ready = await requestAllowingError('/ready');
      const readyBody = ready.body || {};
      const checks = readyBody.checks || {};
      const temporal = checks.temporal || {};
      const worker = checks.worker || {};
      state.workerStatus = worker.status || 'unknown';
      const temporalHint = temporal.status === 'unavailable'
        ? 'Temporal 不可用：可创建/查看任务，启动任务会返回受控 503。'
        : temporal.detail;
      const workerHint = worker.status === 'ok'
        ? 'Worker heartbeat 正常，任务应会被消费。'
        : worker.detail || '未检测到 worker，QUEUED 任务可能不会继续执行。';
      const cards = [
        renderReadinessCard('/health', health.body?.status || health.status),
        renderReadinessCard('/ready', readyBody.status || ready.status),
        renderReadinessCard('SQLite', checks.sqlite?.status, checks.sqlite?.detail),
        renderReadinessCard('Temporal', temporal.status, temporalHint),
        renderReadinessCard('Worker', worker.status, workerHint),
      ];
      document.querySelector('#readiness-panel').innerHTML = cards.join('');
    }

    function renderSummary() {
      const counts = Object.fromEntries(
        STATUSES.map((status) => [status, state.tasksByStatus[status].length])
      );
      const total = allTasks().length;
      const items = [
        ['Total', total, '全部任务'],
        ['Created', counts.CREATED, '尚未启动'],
        ['In progress', counts.QUEUED + counts.RUNNING, '排队或运行中'],
        ['Succeeded', counts.SUCCEEDED, '已完成'],
        ['Failed', counts.FAILED, '失败'],
      ];
      document.querySelector('#summary-panel').innerHTML = items.map(([label, value, note]) => `
        <article class="panel summary-card">
          <span class="muted">${escapeHtml(label)}</span>
          <strong>${escapeHtml(value)}</strong>
          <small class="muted">${escapeHtml(note)}</small>
        </article>
      `).join('');
    }

    function renderFilters() {
      document.querySelector('#status-filter').innerHTML = FILTERS.map((filter) => {
        const active = filter === state.selectedFilter ? 'active' : '';
        return `
          <button type="button" class="filter-button ${active}"
            data-filter="${escapeHtml(filter)}">
            ${escapeHtml(filter)}
          </button>
        `;
      }).join('');
      document.querySelectorAll('[data-filter]').forEach((button) => {
        button.addEventListener('click', () => {
          state.selectedFilter = button.dataset.filter;
          renderFilters();
          renderBoard();
        });
      });
    }

    function taskCard(task) {
      const selected = task.id === state.selectedTaskId ? 'selected' : '';
      const workflowText = task.workflow_id ? 'workflow 已创建' : '尚未启动';
      return `
        <button type="button" class="task-card ${selected}" data-task-id="${escapeHtml(task.id)}">
          <strong>${escapeHtml(task.title)}</strong>
          <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status)}</span>
          <div class="task-meta">
            <small class="muted">创建：${escapeHtml(task.created_at)}</small>
            <small class="muted">更新：${escapeHtml(task.updated_at)}</small>
            <small class="muted">${escapeHtml(workflowText)}</small>
            <small class="muted">${escapeHtml(task.id.slice(0, 8))}</small>
          </div>
        </button>
      `;
    }

    function renderLane(status) {
      const tasks = state.tasksByStatus[status] || [];
      const visible = state.selectedFilter === 'ALL' || state.selectedFilter === status;
      if (!visible) return '';
      const empty = `<p class="muted">暂无 ${escapeHtml(status)} 任务。</p>`;
      const content = tasks.length ? tasks.map(taskCard).join('') : empty;
      return `
        <section class="lane" aria-label="${escapeHtml(status)} tasks">
          <div class="row lane-header">
            <h3>${escapeHtml(status)}</h3>
            <span class="badge ${badgeClass(status)}">${tasks.length}</span>
          </div>
          <div class="task-stack">
            ${content}
          </div>
        </section>
      `;
    }

    function renderBoard() {
      document.querySelector('#task-board').innerHTML = STATUSES.map(renderLane).join('');
      document.querySelectorAll('[data-task-id]').forEach((item) => {
        item.addEventListener('click', () => selectTask(item.dataset.taskId));
      });
    }

    async function loadBoard() {
      const entries = await Promise.all(STATUSES.map(async (status) => {
        const tasks = await api(`/tasks?status=${status}&limit=50`);
        return [status, tasks];
      }));
      state.tasksByStatus = Object.fromEntries(entries);
      renderSummary();
      renderFilters();
      renderBoard();
      const refreshTime = new Date().toLocaleTimeString();
      document.querySelector('#last-refresh').textContent = `刷新于 ${refreshTime}`;
    }

    function previewValue(value) {
      if (Array.isArray(value)) return value.join(', ');
      if (value && typeof value === 'object') return JSON.stringify(value);
      return value;
    }

    function previewRowsFromFields(fields) {
      if (!Array.isArray(fields)) return [];
      return fields.map((field) => `
        <div class="detail-item">
          <small class="muted">${escapeHtml(field.label || field.key || 'value')}</small>
          <div>${escapeHtml(previewValue(field.value))}</div>
        </div>
      `);
    }

    function payloadPreview(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const uiRows = previewRowsFromFields(payload.ui?.preview_fields);
      if (uiRows.length) return `<div class="detail-grid">${uiRows.join('')}</div>`;
      const keys = [
        'summary',
        'normalized_request',
        'title',
        'risks',
        'steps',
        'passed',
        'checks',
        'notes',
        'status',
      ];
      const rows = keys.filter((key) => key in payload).map((key) => {
        const value = previewValue(payload[key]);
        return `
          <div class="detail-item">
            <small class="muted">${escapeHtml(key)}</small>
            <div>${escapeHtml(value)}</div>
          </div>
        `;
      });
      return rows.length ? `<div class="detail-grid">${rows.join('')}</div>` : '';
    }

    function artifactStage(artifact) {
      return artifact.payload?.stage || ARTIFACT_STAGE_BY_TYPE[artifact.type] || 'UNKNOWN';
    }

    function artifactStageStatus(artifact) {
      return artifact.payload?.stage_status || 'COMPLETED';
    }

    function stageSummary(payload) {
      if (!payload || typeof payload !== 'object' || !payload.stage) return '';
      const status = payload.stage_status ? ` · ${payload.stage_status}` : '';
      return `<p><span class="badge ${badgeClass(payload.stage_status || payload.stage)}">${escapeHtml(payload.stage)}${escapeHtml(status)}</span></p>`;
    }

    function renderEvent(event) {
      const payload = event.payload ? formatPayload(event.payload) : '';
      return `
        <article class="event">
          <div class="row">
            <strong>${escapeHtml(event.type)}</strong>
            <small class="muted">${escapeHtml(event.created_at)}</small>
          </div>
          ${stageSummary(event.payload)}
          <p>${escapeHtml(event.message)}</p>
          ${payload ? `
            <details>
              <summary>Payload</summary>
              <pre>${escapeHtml(payload)}</pre>
            </details>
          ` : ''}
        </article>
      `;
    }

    function renderArtifact(artifact) {
      const payload = formatPayload(artifact.payload);
      const stage = artifactStage(artifact);
      const stageStatus = artifactStageStatus(artifact);
      return `
        <article class="artifact">
          <div class="row">
            <div>
              <strong>${escapeHtml(stage)} · ${escapeHtml(stageStatus)}</strong>
              <p class="muted">${escapeHtml(artifact.type)} · ${escapeHtml(artifact.name)}</p>
            </div>
            <small class="muted">${escapeHtml(artifact.created_at)}</small>
          </div>
          ${payloadPreview(artifact.payload)}
          <details>
            <summary>Raw artifact JSON</summary>
            <pre>${escapeHtml(payload)}</pre>
          </details>
        </article>
      `;
    }

    function renderDetail(detail) {
      const task = detail.task;
      const events = detail.events || [];
      const artifacts = detail.artifacts || [];
      const canStart = task.status === 'CREATED' && !task.workflow_id;
      const workerBlocked = task.status === 'QUEUED' && state.workerStatus !== 'ok';
      const helper = workerBlocked
        ? '任务已排队，但未检测到可用 worker，可能会停留在 QUEUED。'
        : canStart
          ? '该任务可以启动 Temporal workflow。'
          : '只有 CREATED 且没有 workflow metadata 的任务可以启动。';
      const startDisabled = canStart ? '' : 'disabled';
      const eventsHtml = events.length
        ? events.map(renderEvent).join('')
        : '<p class="muted">暂无事件。</p>';
      const artifactsHtml = artifacts.length
        ? artifacts.map(renderArtifact).join('')
        : '<p class="muted">暂无产物。</p>';
      document.querySelector('#task-detail').innerHTML = `
        <div class="row">
          <div>
            <h2>${escapeHtml(task.title)}</h2>
            <p class="muted">${escapeHtml(task.id)}</p>
          </div>
          <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status)}</span>
        </div>
        <p>${escapeHtml(task.description)}</p>
        <div class="detail-grid">
          <div class="detail-item">
            <small class="muted">Created</small>
            <div>${escapeHtml(task.created_at)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Updated</small>
            <div>${escapeHtml(task.updated_at)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Workflow ID</small>
            <div>${escapeHtml(task.workflow_id || '未创建')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Run ID</small>
            <div>${escapeHtml(task.workflow_run_id || '未创建')}</div>
          </div>
        </div>
        <div class="row">
          <small class="muted">${escapeHtml(helper)}</small>
          <button id="start-task-button" type="button" ${startDisabled}>启动任务</button>
        </div>
        <h3>事件时间线</h3>
        <div class="timeline">
          ${eventsHtml}
        </div>
        <h3>产物</h3>
        <div class="artifact-list">
          ${artifactsHtml}
        </div>
      `;
      document.querySelector('#start-task-button').addEventListener('click', startSelectedTask);
    }

    async function selectTask(taskId) {
      state.selectedTaskId = taskId;
      renderBoard();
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
        await loadBoard();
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
        await loadBoard();
        await selectTask(state.selectedTaskId);
      } catch (error) {
        showMessage(`启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        button.disabled = false;
      }
    }

    async function refreshAll({ keepMessage = false } = {}) {
      if (!keepMessage) clearMessage();
      try {
        await loadReadiness();
        await loadBoard();
        if (state.selectedTaskId) await selectTask(state.selectedTaskId);
      } catch (error) {
        showMessage(`刷新失败：${error.message}`, 'bad');
      }
    }

    function setAutoRefresh(enabled) {
      if (state.autoRefreshTimer) {
        clearInterval(state.autoRefreshTimer);
        state.autoRefreshTimer = null;
      }
      if (enabled) {
        state.autoRefreshTimer = setInterval(() => refreshAll({ keepMessage: true }), 5000);
      }
    }

    document.querySelector('#task-form').addEventListener('submit', createTask);
    document.querySelector('#refresh-button').addEventListener('click', () => refreshAll());
    document.querySelector('#auto-refresh').addEventListener('change', (event) => {
      setAutoRefresh(event.target.checked);
    });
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

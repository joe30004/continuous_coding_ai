    const STATUSES = ['FAILED', 'RETRY_LATER', 'BLOCKED_BY_RESOURCE_LOCK', 'NEEDS_HUMAN', 'RUNNING', 'QUEUED', 'CREATED', 'SUCCEEDED'];
    const TASK_STATUS_GROUPS = [
      { key: 'failed', label: 'Failed', note: '失败', statuses: ['FAILED'] },
      { key: 'blocked_retry', label: 'Blocked / retry', note: '资源锁、人工或稍后重试', statuses: ['BLOCKED_BY_RESOURCE_LOCK', 'NEEDS_HUMAN', 'RETRY_LATER'] },
      { key: 'active', label: 'In progress', note: '排队或运行中', statuses: ['RUNNING', 'QUEUED'] },
      { key: 'created', label: 'Created', note: '尚未启动', statuses: ['CREATED'] },
      { key: 'succeeded', label: 'Succeeded', note: '已完成', statuses: ['SUCCEEDED'] },
    ];
    const FILTERS = [{ key: 'ALL', label: 'All', note: '全部任务', statuses: STATUSES }, ...TASK_STATUS_GROUPS];
    const ARTIFACT_STAGE_BY_TYPE = {
      INTAKE_SUMMARY: 'INTAKE',
      EXPLORE_REPORT: 'EXPLORE',
      IMPLEMENT_PLAN: 'PLAN',
      IMPLEMENTATION_PLAN: 'PLAN',
      REQUIREMENT_PACKAGE: 'PLAN',
      DIFF_PREVIEW: 'IMPLEMENT',
      DIFF_SUMMARY: 'IMPLEMENT',
      IMPLEMENT_RESULT: 'IMPLEMENT',
      NOOP_RESULT: 'PLAN',
      SWITCH_RESULT: 'PLAN',
      JOIN_RESULT: 'PLAN',
      MAP_RESULT: 'PLAN',
      SUSPEND_REQUEST: 'PLAN',
      MANUAL_APPROVAL_REQUEST: 'PLAN',
      HTTP_RESPONSE: 'IMPLEMENT',
      GIT_CHECKOUT_RESULT: 'IMPLEMENT',
      ARTIFACT_UPLOAD_RESULT: 'IMPLEMENT',
      ARTIFACT_DOWNLOAD_RESULT: 'IMPLEMENT',
      COMMAND_OUTPUT: 'VERIFY',
      VERIFY_RESULT: 'VERIFY',
      TEST_RESULT: 'VERIFY',
      LINT_RESULT: 'VERIFY',
      TYPECHECK_RESULT: 'VERIFY',
      FAILURE_ANALYSIS: 'VERIFY',
      FIX_ATTEMPT_LOG: 'VERIFY',
      AGENT_REVIEW_RESULT: 'VERIFY',
      DEBUG_INFO: 'VERIFY',
      DIFF_REVIEW_PACKAGE: 'VERIFY',
      HUMAN_GATE_REQUEST: 'PLAN',
      DELIVERY_REPORT: 'DELIVER',
    };
    const STAGE_ORDER = ['INTAKE', 'EXPLORE', 'PLAN', 'IMPLEMENT', 'VERIFY', 'DELIVER'];
    const STAGE_ARTIFACT_TYPE_BY_STAGE = Object.fromEntries(
      Object.entries(ARTIFACT_STAGE_BY_TYPE).map(([type, stage]) => [stage, type])
    );
    const PIPELINE_STAGE_WORKFLOW_IDS_BY_ORDER = [
      'requirement_breakdown',
      'implementation_planning',
      'development_implementation',
      'diff_review_with_human_gate',
      'pr_delivery',
      'delivery_report',
    ];
    const PIPELINE_STAGE_WORKFLOW_IDS = new Set(PIPELINE_STAGE_WORKFLOW_IDS_BY_ORDER);
    const DEFAULT_TABLE_PAGE_SIZE = 20;
    const WORK_ITEM_SUBVIEWS = ['overview', 'pipeline', 'plan', 'packages', 'tasks', 'integration', 'diagnostics'];
    const MATERIALIZATION_MODES = ['multi_task', 'single_pipeline_task', 'execution_plan'];
    const PARALLELIZATION_MODES = ['conservative', 'balanced', 'maximize_safe'];
    const WORK_ITEM_SUBVIEW_LABELS = {
      overview: 'Overview',
      pipeline: 'Pipeline',
      plan: 'Plan',
      packages: '执行包',
      tasks: '物化任务',
      integration: '集成',
      diagnostics: 'Diagnostics',
    };
    const state = {
      route: 'overview',
      projects: [],
      selectedProjectId: null,
      workflows: [],
      taskTemplates: [],
      selectedTaskTemplateId: null,
      selectedWorkflowKey: null,
      workflowSearch: '',
      workflowCategoryFilter: '',
      workflowPinnedFilter: 'all',
      workflowPage: 1,
      workflowDetailsByKey: {},
      workflowGroupKey: null,
      builtins: [],
      selectedBuiltinKey: null,
      builtinPage: 1,
      backends: [],
      backendProfiles: null,
      runtimeLimits: null,
      humanGatePolicy: null,
      editableWorkflow: null,
      draftValidation: null,
      selectedWorkflowNodeId: null,
      dagNodePositions: {},
      dagConnectionSourceId: null,
      dagDraggingNodeId: null,
      dagDragOffset: null,
      dagLibraryFilter: '',
      tasksByStatus: Object.fromEntries(STATUSES.map((status) => [status, []])),
      projectAgent: null,
      projectAgentRuns: [],
      projectAgentState: [],
      projectAgentBacklog: [],
      projectResourceLocks: [],
      projectStaleResourceLocks: [],
      selectedTaskId: null,
      selectedTaskWorkItemId: 'ALL',
      selectedTaskIds: new Set(),
      selectedTaskDetail: null,
      selectedTaskWorkflowDefinition: null,
      selectedTaskHumanGates: [],
      selectedTaskBlockers: [],
      taskExecutionEventSource: null,
      taskExecutionEvents: [],
      taskExecutionLastEventId: null,
      taskExecutionConnectionState: 'closed',
      taskExecutionStreamTaskId: null,
      taskExecutionStartedAt: null,
      taskExecutionLastHeartbeatAt: null,
      taskExecutionRefreshPending: false,
      taskExecutionRefreshQueued: false,
      batchStarting: false,
      batchDeleting: false,
      selectedDeliveryReport: null,
      workItems: [],
      workItemSearch: '',
      workItemStatusFilter: 'ALL',
      workItemPlanFilter: 'ALL',
      selectedWorkItemIds: new Set(),
      workItemBatchDeleting: false,
      selectedWorkItemId: null,
      selectedWorkItemSubview: 'overview',
      selectedWorkItemOverview: null,
      selectedWorkItemPlanDetail: null,
      selectedWorkItemApprovals: [],
      selectedWorkItemMaterializationPreview: null,
      selectedWorkItemMaterializationPreviewError: null,
      selectedWorkItemReparallelizationPreview: null,
      selectedWorkItemAutoStartError: null,
      selectedWorkItemStructure: null,
      selectedWorkItemExecutionPlan: null,
      selectedWorkItemExecutionMap: null,
      selectedWorkItemExecutionRun: null,
      selectedWorkItemExecutionDetail: null,
      selectedWorkItemPatchQueue: null,
      selectedWorkItemIntegrationStatus: null,
      selectedWorkItemDeliveryReport: null,
      selectedWorkItemLatestPlanGenerationAttempt: null,
      selectedWorkItemMaterializationMode: 'multi_task',
      selectedWorkItemParallelizationMode: localStorage.getItem('workItemParallelizationMode') || 'balanced',
      workItemActionPending: false,
      planningJob: null,
      planningEvents: [],
      planningEventSource: null,
      planningStartedAt: null,
      humanParticipation: [],
      humanParticipationCounts: {},
      humanParticipationFilter: 'ALL',
      humanParticipationStatusFilter: 'ALL',
      humanParticipationSearch: '',
      selectedFilter: 'ALL',
      taskBoardView: localStorage.getItem('taskBoardView') || 'status',
      workerStatus: 'unknown',
      autoRefreshTimer: null,
      sidebarCollapsed: localStorage.getItem('sidebarCollapsed') === 'true',
      loadedEditableWorkflowId: null,
      workflowEditFocus: null,
      workflowEditDefinition: null,
      logs: [],
      selectedLogName: null,
      selectedLog: null,
      logTailChars: 4000,
    };
    const messageArea = document.querySelector('#message-area');

    function requiredElement(selector) {
      const element = document.querySelector(selector);
      if (!element) {
        throw new Error(`UI initialization failed: missing required element ${selector}`);
      }
      return element;
    }

    function bindRequired(selector, eventName, handler, options) {
      requiredElement(selector).addEventListener(eventName, handler, options);
    }

    function escapeHtml(value) {
      return String(value ?? '').replace(/[&<>"']/g, (char) => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;',
      }[char]));
    }

    function sanitizeUrl(url) {
      const value = String(url ?? '').trim();
      if (!value) return null;
      try {
        const parsed = new URL(value, window.location.origin);
        if (['http:', 'https:', 'mailto:'].includes(parsed.protocol)) return parsed.href;
      } catch (error) {
        if (value.startsWith('/') || value.startsWith('#') || value.startsWith('./') || value.startsWith('../')) return value;
      }
      return null;
    }

    function renderMarkdownInline(text) {
      const tokens = [];
      const store = (html) => {
        const token = `%%WORK_ITEM_INLINE_${tokens.length}%%`;
        tokens.push(html);
        return token;
      };
      let html = escapeHtml(text);
      html = html.replace(/`([^`]+)`/g, (_, code) => store(`<code>${code}</code>`));
      html = html.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
        const safeUrl = sanitizeUrl(url);
        if (!safeUrl) return label;
        return store(`<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noreferrer noopener">${label}</a>`);
      });
      html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      html = html.replace(/__([^_]+)__/g, '<strong>$1</strong>');
      html = html.replace(/\n/g, '<br>');
      return html.replace(/%%WORK_ITEM_INLINE_(\d+)%%/g, (_, index) => tokens[Number(index)] || '');
    }

    function renderRichText(value) {
      if (value === null || value === undefined || value === '') return '<span class="muted">-</span>';
      const text = String(value).replace(/\r\n?/g, '\n');
      const blocks = text.split(/\n{2,}/);
      const html = blocks.map((block) => {
        const trimmed = block.trim();
        const lines = block.split('\n').filter((line) => line.trim() !== '');
        if (!trimmed) return '';
        if (/^#{1,6}\s+/.test(trimmed) && lines.length === 1) {
          const level = Math.min(trimmed.match(/^#{1,6}/)[0].length, 4);
          return `<h${level}>${renderMarkdownInline(trimmed.replace(/^#{1,6}\s+/, ''))}</h${level}>`;
        }
        if (lines.length && lines.every((line) => /^\s*[-*+]\s+/.test(line))) {
          return `<ul>${lines.map((line) => `<li>${renderMarkdownInline(line.replace(/^\s*[-*+]\s+/, ''))}</li>`).join('')}</ul>`;
        }
        if (lines.length && lines.every((line) => /^\s*\d+\.\s+/.test(line))) {
          return `<ol>${lines.map((line) => `<li>${renderMarkdownInline(line.replace(/^\s*\d+\.\s+/, ''))}</li>`).join('')}</ol>`;
        }
        if (/^>\s?/.test(trimmed)) {
          return `<blockquote>${renderMarkdownInline(lines.map((line) => line.replace(/^>\s?/, '')).join('\n'))}</blockquote>`;
        }
        return `<p>${renderMarkdownInline(block)}</p>`;
      }).filter(Boolean);
      return html.join('') || '<span class="muted">-</span>';
    }

    function renderDisplayText(value) {
      if (value === null || value === undefined || value === '') return '<span class="muted">-</span>';
      if (typeof value === 'string') return renderRichText(value);
      if (typeof value === 'number' || typeof value === 'boolean') return escapeHtml(value);
      return `<pre class="log-content">${escapeHtml(formatPayload(value))}</pre>`;
    }

    function renderRichListItems(items) {
      if (!Array.isArray(items) || !items.length) return '<p class="muted">无。</p>';
      return `<ul>${items.map((item) => `<li><div class="work-item-rich-text">${renderDisplayText(item)}</div></li>`).join('')}</ul>`;
    }

    function badgeClass(status) {
      if (['ok', 'ready', 'SUCCEEDED', 'COMPLETED', 'APPROVED', 'approved', 'materialized', 'succeeded'].includes(status)) return 'ok';
      if (['unavailable', 'not_ready', 'failed', 'FAILED', 'REJECTED', 'rejected', 'EXPIRED'].includes(status)) return 'bad';
      if (['CANCELLED', 'cancelled'].includes(status)) return 'neutral';
      if ([
        'stale', 'QUEUED', 'RUNNING', 'CREATED', 'STARTED', 'SKIPPED',
        'WAITING_FOR_APPROVAL', 'NEEDS_HUMAN', 'BLOCKED_BY_RESOURCE_LOCK', 'RETRY_LATER', 'CHANGES_REQUESTED',
        'awaiting_approval', 'proposed', 'superseded', 'queued', 'running',
      ].includes(status)) return 'warn';
      if (['PENDING', 'draft'].includes(status)) return 'neutral';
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

    function openTaskCreateDialog() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const dialog = document.querySelector('#task-create-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      document.querySelector('#task-title').focus();
    }

    function closeTaskCreateDialog() {
      const dialog = document.querySelector('#task-create-dialog');
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function openTaskTemplateQuickDialog() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      renderTaskTemplateQuickCreate();
      const dialog = document.querySelector('#task-template-quick-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      const select = document.querySelector('#task-template-quick-select');
      const description = document.querySelector('#task-template-quick-description');
      if (select && !select.disabled) {
        select.focus();
      } else if (description) {
        description.focus();
      }
    }

    function closeTaskTemplateQuickDialog() {
      const dialog = document.querySelector('#task-template-quick-dialog');
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function openWorkItemCreateDialog() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const dialog = document.querySelector('#work-item-create-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      document.querySelector('#work-item-title').focus();
    }

    function closeWorkItemCreateDialog() {
      const dialog = document.querySelector('#work-item-create-dialog');
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function closeWorkflowGroupDialog() {
      const dialog = document.querySelector('#workflow-group-dialog');
      state.workflowGroupKey = null;
      document.querySelector('#workflow-group-result').textContent = '';
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }

    function routePartsFromHash() {
      const raw = location.hash.replace(/^#\/?/, '') || 'overview';
      const [route, ...parts] = raw.split('/').filter(Boolean);
      return { route, parts };
    }

    function workflowKeyFromRouteParts(parts) {
      if (!parts.length) return null;
      const [id, version] = parts.map((part) => decodeURIComponent(part));
      return id && version ? workflowKey(id, version) : null;
    }

    function builtinKeyFromRouteParts(parts) {
      if (!parts.length) return null;
      return decodeURIComponent(parts[0]);
    }

    function taskIdFromRouteParts(parts) {
      if (!parts.length) return null;
      return decodeURIComponent(parts[0]);
    }

    function getRouteFromHash() {
      const { route, parts } = routePartsFromHash();
      const allowedRoutes = [
        'overview', 'projects', 'project-agent', 'workflows', 'workflow-view', 'workflow-edit',
        'builtins', 'builtin-detail', 'backends', 'backend-profiles', 'human-gate-policy', 'tasks', 'work-items', 'task-templates',
        'task-detail', 'task-delivery-report', 'human-participation', 'logs',
      ];
      if (!allowedRoutes.includes(route)) return 'overview';
      if (['workflow-view', 'workflow-edit'].includes(route)) {
        const key = workflowKeyFromRouteParts(parts);
        if (key) state.selectedWorkflowKey = key;
      }
      if (route === 'builtin-detail') {
        state.selectedBuiltinKey = builtinKeyFromRouteParts(parts);
      }
      if (['task-detail', 'task-delivery-report'].includes(route)) {
        const taskId = taskIdFromRouteParts(parts);
        if (taskId) state.selectedTaskId = taskId;
      }
      if (route === 'work-items' && parts.length) {
        state.selectedWorkItemId = decodeURIComponent(parts[0]);
        state.selectedWorkItemSubview = normalizeWorkItemSubview(parts[1]);
      } else if (route === 'work-items') {
        state.selectedWorkItemId = null;
        state.selectedWorkItemSubview = 'overview';
        state.selectedWorkItemOverview = null;
        resetSelectedWorkItemPlanningState();
      }
      return route;
    }

    function workflowRouteHash(route, key) {
      if (!key) return `#/${route}`;
      const workflow = parseWorkflowKey(key);
      if (!workflow.id || !workflow.version) return `#/${route}`;
      return [
        `#/${route}`,
        encodeURIComponent(workflow.id),
        encodeURIComponent(workflow.version),
      ].join('/');
    }

    function navigate(route) {
      const nextHash = `#/${route}`;
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateWorkflowView(key = state.selectedWorkflowKey) {
      if (key) state.selectedWorkflowKey = key;
      const nextHash = workflowRouteHash('workflow-view', state.selectedWorkflowKey);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateWorkflowEdit(key = state.selectedWorkflowKey, focus = null) {
      if (key) state.selectedWorkflowKey = key;
      state.workflowEditFocus = focus;
      const nextHash = workflowRouteHash('workflow-edit', state.selectedWorkflowKey);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function builtinRouteHash(key) {
      if (!key) return '#/builtins';
      return `#/builtin-detail/${encodeURIComponent(key)}`;
    }

    function taskDetailRouteHash(taskId) {
      return taskId ? `#/task-detail/${encodeURIComponent(taskId)}` : '#/task-detail';
    }

    function taskDeliveryReportRouteHash(taskId) {
      return taskId ? `#/task-delivery-report/${encodeURIComponent(taskId)}` : '#/tasks';
    }

    function normalizeWorkItemSubview(subview) {
      return WORK_ITEM_SUBVIEWS.includes(subview) ? subview : 'overview';
    }

    function workItemRouteHash(workItemId = state.selectedWorkItemId, subview = state.selectedWorkItemSubview) {
      if (!workItemId) return '#/work-items';
      return `#/work-items/${encodeURIComponent(workItemId)}/${normalizeWorkItemSubview(subview)}`;
    }

    function navigateWorkItemSubview(subview, workItemId = state.selectedWorkItemId) {
      state.selectedWorkItemSubview = normalizeWorkItemSubview(subview);
      if (!workItemId) {
        renderWorkItemDetail();
        return;
      }
      const nextHash = workItemRouteHash(workItemId, state.selectedWorkItemSubview);
      if (location.hash === nextHash) {
        renderWorkItemDetail();
        return;
      }
      location.hash = nextHash;
    }

    function navigateTaskDetail(taskId = state.selectedTaskId) {
      if (taskId) state.selectedTaskId = taskId;
      const nextHash = taskDetailRouteHash(state.selectedTaskId);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateTaskDeliveryReport(taskId = state.selectedTaskId) {
      if (taskId) state.selectedTaskId = taskId;
      const nextHash = taskDeliveryReportRouteHash(state.selectedTaskId);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function navigateBuiltinDetail(key = state.selectedBuiltinKey) {
      if (key) state.selectedBuiltinKey = key;
      const nextHash = builtinRouteHash(state.selectedBuiltinKey);
      if (location.hash === nextHash) {
        renderRoute();
        return;
      }
      location.hash = nextHash;
    }

    function renderEmptyTaskDetail() {
      resetTaskExecutionStream();
      document.querySelector('#task-detail').innerHTML = `
        <h2>任务详情</h2>
        <p class="muted">请先在任务页选择或创建一个任务。</p>
      `;
    }

    function renderEmptyDeliveryReport(message = '请先从任务详情页打开交付报告。') {
      document.querySelector('#delivery-report-back-link').href = state.selectedTaskId
        ? taskDetailRouteHash(state.selectedTaskId)
        : '#/tasks';
      document.querySelector('#delivery-report-summary').innerHTML = `
        <h2>交付报告</h2>
        <p class="muted">${escapeHtml(message)}</p>
      `;
      document.querySelector('#delivery-report-raw').textContent = '';
    }

    function applySidebarState() {
      const shell = document.querySelector('.app-shell');
      const toggle = document.querySelector('#sidebar-toggle');
      shell.classList.toggle('sidebar-collapsed', state.sidebarCollapsed);
      toggle.setAttribute('aria-expanded', String(!state.sidebarCollapsed));
      toggle.setAttribute('aria-label', state.sidebarCollapsed ? '展开左侧菜单' : '收起左侧菜单');
      toggle.textContent = state.sidebarCollapsed ? '☰' : '‹';
    }

    function toggleSidebar() {
      state.sidebarCollapsed = !state.sidebarCollapsed;
      localStorage.setItem('sidebarCollapsed', String(state.sidebarCollapsed));
      applySidebarState();
    }

    async function renderRoute({ refresh = true } = {}) {
      state.route = getRouteFromHash();
      document.querySelectorAll('[data-page]').forEach((section) => {
        section.hidden = section.dataset.page !== state.route;
      });
      document.querySelectorAll('.sidebar [data-route]').forEach((link) => {
        const activeRoute = state.route.startsWith('workflow-')
          ? 'workflows'
          : state.route === 'builtin-detail'
            ? 'builtins'
            : ['task-detail', 'task-delivery-report'].includes(state.route)
              ? 'tasks'
              : state.route;
        link.classList.toggle('active', link.dataset.route === activeRoute);
      });
      if (state.route === 'task-detail' && !state.selectedTaskId) {
        renderEmptyTaskDetail();
      }
      if (state.route === 'task-delivery-report' && !state.selectedTaskId) {
        renderEmptyDeliveryReport();
      }
      if (refresh) await refreshCurrentPage({ keepMessage: true });
    }

    function formatPayload(value) {
      if (value === null || value === undefined) return '';
      return JSON.stringify(value, null, 2);
    }

    function formatBytes(value) {
      const bytes = Number(value || 0);
      if (bytes < 1024) return `${bytes} B`;
      if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
      return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
    }

    function formatDateTime(value) {
      if (!value) return '-';
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return value;
      return date.toLocaleString();
    }

    function allTasks() {
      return STATUSES.flatMap((status) => state.tasksByStatus[status] || []);
    }

    function selectedProject() {
      return state.projects.find((project) => project.id === state.selectedProjectId) || null;
    }

    function workflowKey(id, version) {
      return `${id}@${version}`;
    }

    function parseWorkflowKey(key) {
      const index = key.lastIndexOf('@');
      if (index < 0) return { id: key, version: '' };
      return { id: key.slice(0, index), version: key.slice(index + 1) };
    }

    function workflowCategory(workflow) {
      const category = String(workflow?.category || '').trim();
      return category || 'default';
    }

    function workflowPinned(workflow) {
      return Boolean(workflow?.pinned);
    }

    function workflowLabel(workflow) {
      const active = workflow.is_active ? ' · active' : '';
      const pinned = workflowPinned(workflow) ? '★ ' : '';
      const category = workflowCategory(workflow);
      const identity = `${workflow.name} (${workflow.id}@${workflow.version})`;
      return `${pinned}${identity} · ${category}${active}`;
    }

    function compareWorkflows(a, b) {
      if (workflowPinned(a) !== workflowPinned(b)) return workflowPinned(a) ? -1 : 1;
      const categoryCompare = workflowCategory(a).localeCompare(workflowCategory(b));
      if (categoryCompare) return categoryCompare;
      const nameCompare = String(a.name || '').localeCompare(String(b.name || ''));
      if (nameCompare) return nameCompare;
      const idCompare = String(a.id || '').localeCompare(String(b.id || ''));
      if (idCompare) return idCompare;
      return String(a.version || '').localeCompare(
        String(b.version || ''),
        undefined,
        { numeric: true },
      );
    }

    function sortedWorkflows(workflows = state.workflows) {
      return [...workflows].sort(compareWorkflows);
    }

    function workflowExecutionMode(workflow) {
      return PIPELINE_STAGE_WORKFLOW_IDS.has(workflow?.id) ? 'pipeline' : 'single';
    }

    function workflowExecutionModeLabel(mode) {
      return mode === 'pipeline' ? '多 Workflow' : '单 Workflow';
    }

    function taskWorkflowOptionsForMode(mode) {
      return sortedWorkflows().filter((workflow) => workflowExecutionMode(workflow) === mode);
    }

    function pipelineStageWorkflows() {
      const workflowsById = new Map();
      sortedWorkflows().forEach((workflow) => {
        if (!PIPELINE_STAGE_WORKFLOW_IDS.has(workflow.id) || workflowsById.has(workflow.id)) return;
        workflowsById.set(workflow.id, workflow);
      });
      return PIPELINE_STAGE_WORKFLOW_IDS_BY_ORDER
        .map((workflowId) => workflowsById.get(workflowId))
        .filter(Boolean);
    }

    function workflowMatchesFilters(workflow) {
      const search = state.workflowSearch.trim().toLowerCase();
      const category = workflowCategory(workflow);
      if (state.workflowCategoryFilter && category !== state.workflowCategoryFilter) return false;
      if (state.workflowPinnedFilter === 'pinned' && !workflowPinned(workflow)) return false;
      if (state.workflowPinnedFilter === 'unpinned' && workflowPinned(workflow)) return false;
      if (!search) return true;
      return [workflow.id, workflow.name, workflow.description, category]
        .some((value) => String(value || '').toLowerCase().includes(search));
    }

    function filteredWorkflows() {
      return sortedWorkflows(state.workflows).filter(workflowMatchesFilters);
    }

    function totalPagesFor(totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      if (!totalRows) return 1;
      return Math.max(1, Math.ceil(totalRows / pageSize));
    }

    function clampPage(page, totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      const numericPage = Number.parseInt(page, 10);
      const safePage = Number.isFinite(numericPage) && numericPage > 0 ? numericPage : 1;
      return Math.min(safePage, totalPagesFor(totalRows, pageSize));
    }

    function pageSlice(rows, page, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      const start = (clampPage(page, rows.length, pageSize) - 1) * pageSize;
      return rows.slice(start, start + pageSize);
    }

    function paginationRangeLabel(page, totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      if (!totalRows) return '0 / 0';
      const safePage = clampPage(page, totalRows, pageSize);
      const start = (safePage - 1) * pageSize + 1;
      const end = Math.min(start + pageSize - 1, totalRows);
      return `${start}-${end} / ${totalRows}`;
    }

    function renderPaginationControls(kind, page, totalRows, pageSize = DEFAULT_TABLE_PAGE_SIZE) {
      const safePage = clampPage(page, totalRows, pageSize);
      const totalPages = totalPagesFor(totalRows, pageSize);
      const previousDisabled = safePage <= 1 ? 'disabled' : '';
      const nextDisabled = safePage >= totalPages ? 'disabled' : '';
      return `
        <div class="table-pagination" aria-label="${escapeHtml(kind)} pagination">
          <span class="table-pagination-summary">
            ${escapeHtml(paginationRangeLabel(safePage, totalRows, pageSize))}
            · 第 ${escapeHtml(safePage)} / ${escapeHtml(totalPages)} 页
          </span>
          <button type="button" class="secondary" data-${escapeHtml(kind)}-page="previous" ${previousDisabled}>上一页</button>
          <button type="button" class="secondary" data-${escapeHtml(kind)}-page="next" ${nextDisabled}>下一页</button>
        </div>
      `;
    }

    function workflowCategories() {
      return [...new Set(state.workflows.map(workflowCategory))].sort((a, b) => a.localeCompare(b));
    }

    function renderWorkflowFilters() {
      const categorySelect = document.querySelector('#workflow-category-filter');
      const searchInput = document.querySelector('#workflow-search');
      const pinnedSelect = document.querySelector('#workflow-pinned-filter');
      if (!categorySelect || !searchInput || !pinnedSelect) return;
      searchInput.value = state.workflowSearch;
      pinnedSelect.value = state.workflowPinnedFilter;
      const categories = workflowCategories();
      categorySelect.innerHTML = `
        <option value="">全部分类</option>
        ${categories.map((category) => `
          <option value="${escapeHtml(category)}"
            ${category === state.workflowCategoryFilter ? 'selected' : ''}>
            ${escapeHtml(category)}
          </option>
        `).join('')}
      `;
    }

    function workflowSummaryByKey(key) {
      return state.workflows.find((workflow) => workflowKey(workflow.id, workflow.version) === key) || null;
    }

    function renderWorkflowGroupCategoryOptions() {
      const options = document.querySelector('#workflow-group-category-options');
      if (!options) return;
      options.innerHTML = workflowCategories().map((category) => `
        <option value="${escapeHtml(category)}"></option>
      `).join('');
    }

    function openWorkflowGroupDialog(key) {
      const workflow = workflowSummaryByKey(key);
      if (!workflow) {
        showMessage('未找到要分组的 Workflow。', 'bad');
        return;
      }
      state.workflowGroupKey = key;
      renderWorkflowGroupCategoryOptions();
      document.querySelector('#workflow-group-title').textContent = [
        workflow.name,
        `(${workflow.id}@${workflow.version})`,
      ].join(' ');
      document.querySelector('#workflow-group-category').value = workflowCategory(workflow);
      document.querySelector('#workflow-group-result').textContent = '';
      const dialog = document.querySelector('#workflow-group-dialog');
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      document.querySelector('#workflow-group-category').focus();
    }

    async function saveWorkflowGroup(event) {
      event.preventDefault();
      const key = state.workflowGroupKey;
      const workflow = workflowSummaryByKey(key);
      if (!workflow) {
        showMessage('未找到要分组的 Workflow。', 'bad');
        closeWorkflowGroupDialog();
        return;
      }
      const button = document.querySelector('#save-workflow-group-button');
      const result = document.querySelector('#workflow-group-result');
      const categoryInput = document.querySelector('#workflow-group-category');
      const category = categoryInput.value.trim() || 'default';
      button.disabled = true;
      result.textContent = '正在保存 Workflow 分组...';
      try {
        const updated = await updateWorkflowDisplay(key, { category });
        closeWorkflowGroupDialog();
        showMessage(`Workflow 分组已更新为 ${workflowCategory(updated)}。`, 'ok');
      } catch (error) {
        result.textContent = `更新 Workflow 分组失败：${error.message}`;
        showMessage(`更新 Workflow 分组失败：${error.message}`, 'bad');
      } finally {
        button.disabled = false;
      }
    }

    function selectedWorkflowSummary() {
      const existing = state.workflows.find(
        (workflow) => workflowKey(workflow.id, workflow.version) === state.selectedWorkflowKey
      );
      if (existing) return existing;
      const routeWorkflow = parseWorkflowKey(state.selectedWorkflowKey || '');
      if (routeWorkflow.id && routeWorkflow.version) {
        return {
          id: routeWorkflow.id,
          version: routeWorkflow.version,
          name: routeWorkflow.id,
          description: null,
          sha256: '',
          is_active: false,
          created_at: '',
          updated_at: '',
        };
      }
      return null;
    }

    function selectedBuiltin() {
      if (!state.selectedBuiltinKey) return null;
      return state.builtins.find((node) => node.key === state.selectedBuiltinKey) || null;
    }

    function nodeConfig(node) {
      return node?.with || node?.config || {};
    }

    const PERMISSION_HINTS_BY_CAPABILITY = {
      'process.exec': 'commands.allow',
      'filesystem.read': 'filesystem.read',
      'filesystem.write': 'filesystem.write',
      'llm.call': 'llm.allow',
      'network.http': 'network.http.allow',
    };

    function permissionHintsForNode(selectedNode, builtin) {
      if (!selectedNode || !builtin) return [];
      const capabilities = Array.isArray(builtin.capabilities) ? builtin.capabilities : [];
      return capabilities
        .filter((capability) => PERMISSION_HINTS_BY_CAPABILITY[capability])
        .map((capability) => ({
          capability,
          permission: PERMISSION_HINTS_BY_CAPABILITY[capability],
        }));
    }

    function agentCliCommandHint(selectedNode) {
      if (selectedNode?.uses !== 'builtin:agent_implement_cli') return '';
      const command = nodeConfig(selectedNode)?.backend?.command;
      if (!Array.isArray(command) || command[0] !== 'claude') return '';
      return '当前需要允许命令：claude';
    }

    function renderPermissionHints(selectedNode, builtin) {
      const hints = permissionHintsForNode(selectedNode, builtin);
      const commandHint = agentCliCommandHint(selectedNode);
      const hintHtml = hints.length
        ? `<div class="workflow-permission-hints">
            ${hints.map((hint) => `
              <span class="workflow-permission-hint">
                ${escapeHtml(hint.capability)} → ${escapeHtml(hint.permission)}
              </span>
            `).join('')}
          </div>`
        : '<span class="muted">无额外权限提示</span>';
      return `
        ${hintHtml}
        ${commandHint
          ? `<div class="workflow-permission-command">${escapeHtml(commandHint)}</div>`
          : ''}
      `;
    }

    function setNodeConfig(node, config) {
      if (!node || typeof node !== 'object') return;
      if (config && Object.keys(config).length) {
        node.with = config;
      } else {
        delete node.with;
      }
      delete node.config;
    }

    function isObject(value) {
      return value !== null && typeof value === 'object' && !Array.isArray(value);
    }

    function parseDraftDocument() {
      const yamlText = document.querySelector('#workflow-draft-text').value.trim();
      if (!yamlText) return null;
      try {
        return JSON.parse(yamlText);
      } catch (_) {
        return null;
      }
    }

    function writeDraftDocument(documentValue) {
      document.querySelector('#workflow-draft-text').value = JSON.stringify(documentValue, null, 2);
    }

    function yamlStringScalar(value) {
      return JSON.stringify(String(value));
    }

    function readYamlScalar(value) {
      const withoutComment = String(value || '').replace(/\s+#.*$/, '').trim();
      if (!withoutComment) return '';
      if (withoutComment.startsWith('"')) {
        try {
          return JSON.parse(withoutComment);
        } catch (_) {
          return withoutComment.slice(1, withoutComment.endsWith('"') ? -1 : undefined);
        }
      }
      if (withoutComment.startsWith("'")) {
        const body = withoutComment.endsWith("'")
          ? withoutComment.slice(1, -1)
          : withoutComment.slice(1);
        return body.replace(/''/g, "'");
      }
      return withoutComment;
    }

    function readDraftYamlMetadataName(yamlText) {
      const lines = String(yamlText || '').split(/\r?\n/);
      let metadataIndent = null;
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const indent = line.match(/^\s*/)[0].length;
        if (metadataIndent === null) {
          if (/^metadata\s*:\s*(?:#.*)?$/.test(trimmed)) metadataIndent = indent;
          continue;
        }
        if (indent <= metadataIndent) break;
        const nameMatch = line.match(/^\s*name\s*:\s*(.*)$/);
        if (nameMatch) return readYamlScalar(nameMatch[1]);
      }
      return null;
    }

    function writeDraftYamlMetadataName(yamlText, nextName) {
      const source = String(yamlText || '');
      const newline = source.includes('\r\n') ? '\r\n' : '\n';
      const lines = source.split(/\r?\n/);
      let metadataLineIndex = -1;
      let metadataIndent = 0;
      let insertIndex = -1;
      let childIndent = null;
      let nameLineIndex = -1;
      for (let index = 0; index < lines.length; index += 1) {
        const line = lines[index];
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const indent = line.match(/^\s*/)[0].length;
        if (metadataLineIndex < 0) {
          if (/^metadata\s*:\s*(?:#.*)?$/.test(trimmed)) {
            metadataLineIndex = index;
            metadataIndent = indent;
            insertIndex = index + 1;
          }
          continue;
        }
        if (indent <= metadataIndent) break;
        if (childIndent === null) childIndent = line.match(/^\s*/)[0];
        insertIndex = index + 1;
        if (/^\s*name\s*:/.test(line)) {
          nameLineIndex = index;
          childIndent = line.match(/^\s*/)[0];
          break;
        }
      }
      if (metadataLineIndex < 0) return null;
      const indentText = childIndent || `${' '.repeat(metadataIndent)}  `;
      const nameLine = `${indentText}name: ${yamlStringScalar(nextName)}`;
      if (nameLineIndex >= 0) {
        lines[nameLineIndex] = nameLine;
      } else {
        lines.splice(insertIndex, 0, nameLine);
      }
      return lines.join(newline);
    }

    function draftWorkflowTitle(fallbackDefinition = null) {
      const documentValue = parseDraftDocument();
      const yamlText = document.querySelector('#workflow-draft-text').value;
      return documentValue?.metadata?.name
        || readDraftYamlMetadataName(yamlText)
        || fallbackDefinition?.name
        || 'Workflow Draft';
    }

    function updateDraftWorkflowTitle(nextName) {
      const documentValue = parseDraftDocument();
      const title = String(nextName || '').trim();
      if (!title) return false;
      if (documentValue) {
        if (!isObject(documentValue.metadata)) documentValue.metadata = {};
        documentValue.metadata.name = title;
        writeDraftDocument(documentValue);
        renderDraftValidation('#workflow-draft-result', null);
        return true;
      }
      const textarea = document.querySelector('#workflow-draft-text');
      const updatedYaml = writeDraftYamlMetadataName(textarea.value, title);
      if (updatedYaml === null) return false;
      textarea.value = updatedYaml;
      renderDraftValidation('#workflow-draft-result', null);
      return true;
    }

    function renderWorkflowTitleEditor(fallbackDefinition = null) {
      const target = document.querySelector('#workflow-edit-summary');
      if (!target) return;
      const selected = selectedWorkflowSummary();
      const title = draftWorkflowTitle(fallbackDefinition);
      const id = fallbackDefinition?.id || selected?.id || '-';
      const version = fallbackDefinition?.version || selected?.version || '-';
      target.innerHTML = `
        <label class="workflow-title-editor" for="workflow-title-input">
          <span>Workflow 标题</span>
          <input id="workflow-title-input" value="${escapeHtml(title)}"
            placeholder="Workflow title">
          <small class="muted">
            正在编辑 ${escapeHtml(id)}@${escapeHtml(version)}；标题会写入 draft metadata.name。
          </small>
        </label>
      `;
      const input = target.querySelector('#workflow-title-input');
      input.addEventListener('change', () => {
        if (!updateDraftWorkflowTitle(input.value)) {
          input.value = draftWorkflowTitle(fallbackDefinition);
          showMessage('无法更新当前草稿的 metadata.name；请检查 Workflow YAML/JSON。', 'warn');
          return;
        }
        renderWorkflowTitleEditor(fallbackDefinition);
      });
    }

    function workflowPhases(documentValue) {
      return Array.isArray(documentValue?.spec?.phases) ? documentValue.spec.phases : [];
    }

    function sortedWorkflowPhases(documentValue) {
      return workflowPhases(documentValue)
        .map((phase, index) => ({ phase, index }))
        .sort((a, b) => {
          const aOrder = Number.isFinite(Number(a.phase.order)) ? Number(a.phase.order) : null;
          const bOrder = Number.isFinite(Number(b.phase.order)) ? Number(b.phase.order) : null;
          if (aOrder !== null && bOrder !== null && aOrder !== bOrder) return aOrder - bOrder;
          if (aOrder !== null && bOrder === null) return -1;
          if (aOrder === null && bOrder !== null) return 1;
          return a.index - b.index;
        })
        .map(({ phase }) => phase);
    }

    function phaseLabel(phase) {
      if (!phase) return '未分配';
      return phase.name ? `${phase.name} (${phase.id})` : phase.id;
    }

    function phaseById(documentValue) {
      return Object.fromEntries(workflowPhases(documentValue).map((phase) => [phase.id, phase]));
    }

    function nodePhaseLabel(documentValue, node) {
      const phases = phaseById(documentValue);
      return node?.phase && phases[node.phase] ? phaseLabel(phases[node.phase]) : '未分配';
    }

    function phaseBadgeHtml(documentValue, node) {
      const phaseId = node?.phase || '';
      const label = nodePhaseLabel(documentValue, node);
      const badge = phaseId ? 'primary-soft' : 'neutral';
      return `<span class="badge ${badge}">${escapeHtml(label)}</span>`;
    }

    function nodesByPhase(documentValue, nodes = null) {
      const workflowNodes = nodes || (Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : []);
      const phases = sortedWorkflowPhases(documentValue);
      const groups = phases.map((phase) => ({ phase, nodes: [] }));
      const groupById = Object.fromEntries(groups.map((group) => [group.phase.id, group]));
      const unassigned = { phase: null, nodes: [] };
      workflowNodes.forEach((node) => {
        if (node.phase && groupById[node.phase]) {
          groupById[node.phase].nodes.push(node);
        } else {
          unassigned.nodes.push(node);
        }
      });
      if (unassigned.nodes.length || !groups.length) groups.push(unassigned);
      return groups;
    }

    function renderPhaseSummary(documentValue) {
      const groups = nodesByPhase(documentValue);
      if (!groups.length) return '<p class="muted">该 Workflow 未定义阶段。</p>';
      return `
        <div class="workflow-phase-groups">
          ${groups.map((group) => `
            <article class="workflow-phase-card ${group.phase ? 'referenced' : 'unassigned'}">
              <div class="row">
                <div>
                  <strong>${escapeHtml(group.phase ? phaseLabel(group.phase) : '未分配')}</strong>
                  ${group.phase?.description ? `<p class="muted">${escapeHtml(group.phase.description)}</p>` : ''}
                </div>
                <span class="badge primary-soft">${escapeHtml(group.nodes.length)} nodes</span>
              </div>
              ${group.phase ? `
                <small class="muted">
                  id: ${escapeHtml(group.phase.id)} · order: ${escapeHtml(group.phase.order ?? '-')}
                </small>
              ` : '<small class="muted">未设置 node.phase 或引用了不存在的 phase。</small>'}
            </article>
          `).join('')}
        </div>
      `;
    }

    function phaseOptionsHtml(documentValue, selectedPhaseId = '') {
      return `
        <option value="" ${selectedPhaseId ? '' : 'selected'}>未分配</option>
        ${sortedWorkflowPhases(documentValue).map((phase) => `
          <option value="${escapeHtml(phase.id)}" ${phase.id === selectedPhaseId ? 'selected' : ''}>
            ${escapeHtml(phaseLabel(phase))}
          </option>
        `).join('')}
      `;
    }

    function ensureWorkflowPermissions(documentValue) {
      if (!isObject(documentValue.spec)) documentValue.spec = {};
      if (!isObject(documentValue.spec.permissions)) documentValue.spec.permissions = {};
      return documentValue.spec.permissions;
    }

    function linesToArray(value) {
      return String(value || '')
        .split('\n')
        .map((item) => item.trim())
        .filter(Boolean);
    }

    function arrayToLines(value) {
      return Array.isArray(value) ? value.map((item) => String(item)).join('\n') : '';
    }

    function commandAllowsToLines(value) {
      if (!Array.isArray(value)) return '';
      return value
        .map((entry) => (Array.isArray(entry?.argv) ? entry.argv[0] : ''))
        .filter(Boolean)
        .map((command) => String(command))
        .join('\n');
    }

    function linesToCommandAllows(value) {
      return linesToArray(value).map((command) => ({ argv: [command] }));
    }

    function deleteEmptyBranch(target, path) {
      const parent = valueAtPath(target, path.slice(0, -1));
      if (!isObject(parent)) return;
      const key = path[path.length - 1];
      if (isObject(parent[key]) && !Object.keys(parent[key]).length) delete parent[key];
    }

    function setOrDeleteKnownPermission(permissions, path, value) {
      const shouldDelete = Array.isArray(value) ? !value.length : value === undefined;
      if (!shouldDelete) {
        setValueAtPath(permissions, path, value);
        return;
      }
      const parent = valueAtPath(permissions, path.slice(0, -1));
      if (isObject(parent)) delete parent[path[path.length - 1]];
      for (let index = path.length - 1; index > 0; index -= 1) {
        deleteEmptyBranch(permissions, path.slice(0, index));
      }
    }

    function readWorkflowPermissionsFromForm() {
      const llmAllow = document.querySelector('#workflow-permissions-llm-allow')?.checked || false;
      const filesystemRead = document.querySelector(
        '#workflow-permissions-filesystem-read',
      )?.value;
      const filesystemWrite = document.querySelector(
        '#workflow-permissions-filesystem-write',
      )?.value;
      return {
        llmAllow,
        filesystemRead: linesToArray(filesystemRead),
        filesystemWrite: linesToArray(filesystemWrite),
        commandsAllow: linesToCommandAllows(
          document.querySelector('#workflow-permissions-commands-allow')?.value,
        ),
        networkHttpAllow: linesToArray(
          document.querySelector('#workflow-permissions-network-http-allow')?.value,
        ),
      };
    }

    function writeWorkflowPermissionsToDraft(documentValue, formPermissions) {
      const current = ensureWorkflowPermissions(documentValue);
      const permissions = JSON.parse(JSON.stringify(current));
      setOrDeleteKnownPermission(
        permissions,
        ['llm', 'allow'],
        formPermissions.llmAllow ? true : undefined,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['filesystem', 'read'],
        formPermissions.filesystemRead,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['filesystem', 'write'],
        formPermissions.filesystemWrite,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['commands', 'allow'],
        formPermissions.commandsAllow,
      );
      setOrDeleteKnownPermission(
        permissions,
        ['network', 'http', 'allow'],
        formPermissions.networkHttpAllow,
      );
      documentValue.spec.permissions = permissions;
    }

    function selectedWorkflowNode(documentValue) {
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      return nodes.find((node) => node.id === state.selectedWorkflowNodeId) || nodes[0] || null;
    }

    function addCommandAllow(permissions, command) {
      if (!command) return;
      const existing = valueAtPath(permissions, ['commands', 'allow']);
      const allows = Array.isArray(existing) ? existing : [];
      const hasCommand = allows.some(
        (entry) => Array.isArray(entry?.argv) && entry.argv[0] === command,
      );
      if (!hasCommand) {
        setValueAtPath(permissions, ['commands', 'allow'], [...allows, { argv: [command] }]);
      }
    }

    function applySelectedNodePermissionHints() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const selectedNode = selectedWorkflowNode(documentValue);
      const builtin = selectedBuiltin(selectedNode?.uses);
      if (!selectedNode || !builtin) return;
      const permissions = ensureWorkflowPermissions(documentValue);
      const capabilities = Array.isArray(builtin.capabilities) ? builtin.capabilities : [];
      if (capabilities.includes('llm.call')) setValueAtPath(permissions, ['llm', 'allow'], true);
      if (capabilities.includes('filesystem.read')) {
        const current = valueAtPath(permissions, ['filesystem', 'read']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['filesystem', 'read'], []);
      }
      if (capabilities.includes('filesystem.write')) {
        const current = valueAtPath(permissions, ['filesystem', 'write']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['filesystem', 'write'], []);
      }
      if (capabilities.includes('network.http')) {
        const current = valueAtPath(permissions, ['network', 'http', 'allow']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['network', 'http', 'allow'], []);
      }
      if (capabilities.includes('process.exec')) {
        const command = nodeConfig(selectedNode)?.backend?.command;
        if (Array.isArray(command) && command[0]) addCommandAllow(permissions, String(command[0]));
        const current = valueAtPath(permissions, ['commands', 'allow']);
        if (!Array.isArray(current)) setValueAtPath(permissions, ['commands', 'allow'], []);
      }
      writeDraftDocument(documentValue);
      renderWorkflowPermissionsEditor();
      renderDagInspector(documentValue, selectedNode);
      renderDraftValidation('#workflow-draft-result', null);
    }

    function dagLayoutKey() {
      return selectedEditableWorkflowId() || state.selectedWorkflowKey || 'workflow-draft';
    }

    function currentDagPositions() {
      const key = dagLayoutKey();
      if (!state.dagNodePositions[key]) state.dagNodePositions[key] = {};
      return state.dagNodePositions[key];
    }

    function graphEdgesFromNeeds(nodes) {
      const nodeIds = new Set(nodes.map((node) => node.id));
      return nodes.flatMap((node) => (node.needs || []).map((need) => ({
        from: need,
        to: node.id,
        dangling: !nodeIds.has(need),
      })));
    }

    function draftToGraph(documentValue) {
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      return {
        nodes,
        edges: graphEdgesFromNeeds(nodes),
        entrypoint: documentValue?.spec?.entrypoint || '',
      };
    }

    function dependentsByNode(nodes) {
      const dependents = Object.fromEntries(nodes.map((node) => [node.id, []]));
      nodes.forEach((node) => {
        (node.needs || []).forEach((need) => {
          if (!dependents[need]) dependents[need] = [];
          dependents[need].push(node.id);
        });
      });
      return dependents;
    }

    function graphShapeWarnings(nodes) {
      const dependents = dependentsByNode(nodes);
      const branching = Object.entries(dependents)
        .filter(([, values]) => values.length > 1)
        .map(([nodeId]) => nodeId);
      const fanIn = nodes.filter((node) => (node.needs || []).length > 1).map((node) => node.id);
      return { branching, fanIn };
    }

    function setNodeNeeds(documentValue, nodeId, needs) {
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const node = nodes.find((item) => item.id === nodeId);
      if (!node) return false;
      node.needs = [...new Set((needs || []).filter((need) => need && need !== nodeId))];
      return true;
    }

    function wouldCreateCycle(nodes, fromId, toId) {
      const dependents = dependentsByNode(nodes);
      const stack = [toId];
      const seen = new Set();
      while (stack.length) {
        const current = stack.pop();
        if (current === fromId) return true;
        if (seen.has(current)) continue;
        seen.add(current);
        stack.push(...(dependents[current] || []));
      }
      return false;
    }

    function addGraphEdge(fromId, toId) {
      const documentValue = parseDraftDocument();
      if (!documentValue || !fromId || !toId) return;
      if (fromId === toId) {
        showMessage('不能连接节点到自身。', 'warn');
        return;
      }
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const target = nodes.find((node) => node.id === toId);
      if (!nodes.some((node) => node.id === fromId) || !target) return;
      if ((target.needs || []).includes(fromId)) {
        showMessage('该连线已存在。', 'warn');
        return;
      }
      if (wouldCreateCycle(nodes, fromId, toId)) {
        showMessage('该连线会形成环，已取消。', 'warn');
        return;
      }
      setNodeNeeds(documentValue, toId, [...(target.needs || []), fromId]);
      writeDraftDocument(documentValue);
      state.dagConnectionSourceId = null;
      state.selectedWorkflowNodeId = toId;
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function removeGraphEdge(fromId, toId) {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const target = nodes.find((node) => node.id === toId);
      if (!target) return;
      setNodeNeeds(documentValue, toId, (target.needs || []).filter((need) => need !== fromId));
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function deleteWorkflowNode(nodeId) {
      const documentValue = parseDraftDocument();
      if (!documentValue?.spec || !nodeId) return;
      const nodes = Array.isArray(documentValue.spec.nodes) ? documentValue.spec.nodes : [];
      const removedIndex = nodes.findIndex((node) => node.id === nodeId);
      if (removedIndex === -1) return;
      const dependents = dependentsByNode(nodes)[nodeId] || [];
      const message = dependents.length
        ? `删除节点 ${nodeId}？这也会移除 ${dependents.length} 条依赖引用。`
        : `删除节点 ${nodeId}？`;
      if (!window.confirm(message)) return;
      const remainingNodes = nodes.filter((node) => node.id !== nodeId);
      documentValue.spec.nodes = remainingNodes;
      remainingNodes.forEach((node) => {
        setNodeNeeds(documentValue, node.id, (node.needs || []).filter((need) => need !== nodeId));
      });
      if (documentValue.spec.entrypoint === nodeId) {
        if (remainingNodes.length) {
          documentValue.spec.entrypoint = remainingNodes[0].id;
        } else {
          delete documentValue.spec.entrypoint;
        }
      }
      delete currentDagPositions()[nodeId];
      if (state.dagConnectionSourceId === nodeId) state.dagConnectionSourceId = null;
      if (state.dagDraggingNodeId === nodeId) {
        state.dagDraggingNodeId = null;
        state.dagDragOffset = null;
      }
      if (state.selectedWorkflowNodeId === nodeId) {
        const nextNode = remainingNodes[Math.min(removedIndex, remainingNodes.length - 1)];
        state.selectedWorkflowNodeId = nextNode?.id || null;
      }
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function uniqueNodeId(baseId, nodes) {
      const existing = new Set(nodes.map((node) => node.id));
      let candidate = baseId || 'node';
      let index = 2;
      while (existing.has(candidate)) {
        candidate = `${baseId || 'node'}_${index}`;
        index += 1;
      }
      return candidate;
    }

    function createWorkflowNodeFromBuiltin(builtinKey, position = null) {
      const documentValue = parseDraftDocument();
      if (!documentValue || !builtinKey) return;
      if (!documentValue.spec || typeof documentValue.spec !== 'object') documentValue.spec = {};
      if (!Array.isArray(documentValue.spec.nodes)) documentValue.spec.nodes = [];
      const nodes = documentValue.spec.nodes;
      const baseId = builtinKey.replace(/^builtin:/, '').replace(/[^a-zA-Z0-9_-]+/g, '_') || 'node';
      const id = uniqueNodeId(baseId, nodes);
      nodes.push({ id, uses: builtinKey, needs: [] });
      if (!documentValue.spec.entrypoint) documentValue.spec.entrypoint = id;
      if (position) currentDagPositions()[id] = position;
      state.selectedWorkflowNodeId = id;
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function setWorkflowEntrypoint(nodeId) {
      const documentValue = parseDraftDocument();
      if (!documentValue?.spec || !nodeId) return;
      documentValue.spec.entrypoint = nodeId;
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
    }

    function editableDraftNodes() {
      const documentValue = parseDraftDocument();
      return Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
    }

    function selectedBuiltin(key) {
      return state.builtins.find((node) => node.key === key) || null;
    }

    function schemaProperties(schema) {
      if (!schema || typeof schema !== 'object') return {};
      return schema.properties && typeof schema.properties === 'object' ? schema.properties : {};
    }

    function schemaRequired(schema) {
      return Array.isArray(schema?.required) ? schema.required : [];
    }

    async function ensureBuiltinsLoaded() {
      if (state.builtins.length) return;
      state.builtins = await api('/builtins');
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

    function renderReadinessCard(name, status, detail = '', detailsHtml = '', extraClass = '') {
      const label = status || 'unknown';
      const className = ['panel status-card', extraClass].filter(Boolean).join(' ');
      return `
        <article class="${escapeHtml(className)}">
          <span class="muted">${escapeHtml(name)}</span>
          <strong class="badge ${badgeClass(label)}">${escapeHtml(label)}</strong>
          ${detail ? `<small class="muted">${escapeHtml(detail)}</small>` : ''}
          ${detailsHtml}
        </article>
      `;
    }

    function renderWorkerReadinessCard(worker) {
      const metadata = worker.metadata && typeof worker.metadata === 'object'
        ? worker.metadata
        : {};
      const rows = [
        ['Runtime', worker.name],
        ['Last heartbeat', worker.last_seen_at],
        ['Heartbeat age', worker.age_seconds === undefined ? undefined : `${worker.age_seconds}s`],
        ['Reported status', worker.reported_status],
      ].filter(([, value]) => value !== undefined && value !== null && value !== '');
      const details = rows.length ? `
        <div class="heartbeat-details">
          ${rows.map(([label, value]) => `
            <small><span class="muted">${escapeHtml(label)}:</span> ${escapeHtml(value)}</small>
          `).join('')}
        </div>
      ` : '';
      const stale = worker.status === 'stale' ? `
        <div class="callout bad"><strong>Worker heartbeat 已过期：</strong>后台自动执行可能已停摆，QUEUED / CREATED 的物化任务可能不会被消费。请检查或重启 worker/reconciler。</div>
      ` : '';
      const error = metadata.error ? `
        <div class="callout bad"><strong>Worker error:</strong> ${escapeHtml(metadata.error)}</div>
      ` : '';
      const metadataJson = Object.keys(metadata).length ? `
        <details>
          <summary>Worker metadata</summary>
          <pre>${escapeHtml(formatPayload(metadata))}</pre>
        </details>
      ` : '';
      return renderReadinessCard(
        'Worker',
        worker.status,
        worker.detail,
        `${details}${stale}${error}${metadataJson}`,
        worker.status === 'stale' ? 'degraded' : '',
      );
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
        : worker.status === 'stale'
          ? `${worker.detail || 'Worker heartbeat 已过期'}：后台自动执行可能已停摆。`
          : worker.detail || '未检测到 worker，QUEUED 任务可能不会继续执行。';
      const cards = [
        renderReadinessCard('/health', health.body?.status || health.status),
        renderReadinessCard('/ready', readyBody.status || ready.status),
        renderReadinessCard('SQLite', checks.sqlite?.status, checks.sqlite?.detail),
        renderReadinessCard('Temporal', temporal.status, temporalHint),
        renderWorkerReadinessCard({ ...worker, detail: workerHint }),
      ];
      document.querySelector('#readiness-panel').innerHTML = cards.join('');
    }

    function renderProjects() {
      const options = state.projects.length
        ? state.projects.map((project) => `
          <option
            value="${escapeHtml(project.id)}"
            ${project.id === state.selectedProjectId ? 'selected' : ''}
          >
            ${escapeHtml(project.name)} · ${escapeHtml(project.repo_path)}
          </option>
        `).join('')
        : '<option value="">暂无项目</option>';
      document.querySelectorAll('#project-select, #task-project-select, #work-item-project-select, #task-template-project-select').forEach((select) => {
        select.innerHTML = options;
        select.disabled = !state.projects.length;
      });
      renderHumanParticipationProjectScope();
      renderWorkItemProjectScope();
      const taskSubmitButton = document.querySelector('#task-form button[type="submit"]');
      if (taskSubmitButton) taskSubmitButton.disabled = !state.selectedProjectId;
      const taskCreateButton = document.querySelector('#open-task-create-dialog');
      if (taskCreateButton) taskCreateButton.disabled = !state.selectedProjectId;
    }

    function renderProjectConfig() {
      const target = document.querySelector('#project-config');
      const project = selectedProject();
      if (!project) {
        target.innerHTML = '<p class="muted">暂无项目配置。请先创建项目。</p>';
        return;
      }
      const rows = [
        ['Project ID', project.id],
        ['名称', project.name],
        ['Repo Path', project.repo_path],
        ['默认分支', project.default_branch],
        ['描述', project.description || '未设置'],
      ];
      target.innerHTML = rows.map(([label, value]) => `
        <div class="detail-item">
          <small class="muted">${escapeHtml(label)}</small>
          <div>${escapeHtml(value)}</div>
        </div>
      `).join('');
    }

    function renderProjectResourceLocks() {
      const target = document.querySelector('#project-resource-locks');
      if (!target) return;
      if (!selectedProject()) {
        target.innerHTML = '';
        return;
      }
      const activeLocks = state.projectResourceLocks || [];
      const staleLocks = state.projectStaleResourceLocks || [];
      target.innerHTML = `
        <section class="panel stack">
          <div class="row">
            <div>
              <h3>Active Locks panel</h3>
              <p class="muted">Resource Lock 控制面：查看谁持有锁、holder task link、heartbeat 与过期时间。</p>
            </div>
            <span class="badge ${staleLocks.length ? 'warn' : 'primary-soft'}">${escapeHtml(activeLocks.length)} active · ${escapeHtml(staleLocks.length)} stale</span>
          </div>
          ${staleLocks.length ? renderResourceLocks(staleLocks, { title: 'Stale lock warning', staleWarning: true }) : '<p class="muted">暂无 stale locks。</p>'}
          ${activeLocks.length ? renderResourceLocks(activeLocks, { title: 'Active Locks' }) : '<p class="muted">当前项目暂无 active resource locks。</p>'}
        </section>
      `;
    }

    async function loadProjectResourceLocks() {
      if (!state.selectedProjectId) {
        state.projectResourceLocks = [];
        state.projectStaleResourceLocks = [];
        renderProjectResourceLocks();
        return;
      }
      const projectId = encodeURIComponent(state.selectedProjectId);
      const [activeLocks, staleLocks] = await Promise.all([
        api(`/projects/${projectId}/resource-locks/active`),
        api(`/projects/${projectId}/resource-locks/stale`),
      ]);
      state.projectResourceLocks = activeLocks || [];
      state.projectStaleResourceLocks = staleLocks || [];
      renderProjectResourceLocks();
    }

    function renderTaskProjectScope() {
      const target = document.querySelector('#task-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `当前项目：${project.name}` : '未选择项目';
    }

    function renderWorkItemProjectScope() {
      const target = document.querySelector('#work-item-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `当前项目：${project.name}` : '未选择项目';
    }

    function renderHumanParticipationProjectScope() {
      const target = document.querySelector('#human-participation-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `当前项目：${project.name}` : '未选择项目';
    }

    function renderProjectAgentPanel() {
      const statusTarget = document.querySelector('#project-agent-status');
      const configTarget = document.querySelector('#project-agent-config');
      const runsTarget = document.querySelector('#project-agent-runs');
      const stateTarget = document.querySelector('#project-agent-state');
      const backlogTarget = document.querySelector('#project-agent-backlog');
      const wakeupInput = document.querySelector('#project-agent-wakeup-seconds');
      const agent = state.projectAgent;
      if (!selectedProject()) {
        statusTarget.textContent = '未选择项目';
        configTarget.innerHTML = '<p class="muted">请先创建或选择项目。</p>';
        runsTarget.innerHTML = '';
        stateTarget.innerHTML = '';
        backlogTarget.innerHTML = '';
        if (wakeupInput) wakeupInput.value = '';
        return;
      }
      if (!agent) {
        statusTarget.textContent = '未创建';
        configTarget.innerHTML = '<p class="muted">当前项目还没有 Project Agent。点击“创建/获取 Agent”创建默认 assisted supervisor。</p>';
        if (wakeupInput) wakeupInput.value = '';
      } else {
        statusTarget.textContent = `${agent.mode} · ${agent.enabled ? 'enabled' : 'disabled'} · ${agent.state}`;
        const settings = agent.settings || {};
        const wakeupSeconds = settings.wakeup_seconds ?? 900;
        if (wakeupInput) wakeupInput.value = wakeupSeconds;
        const rows = [
          ['Agent ID', agent.id],
          ['Mode', agent.mode],
          ['Enabled', agent.enabled ? 'true' : 'false'],
          ['State', agent.state],
          ['Max concurrency', agent.max_concurrent_tasks],
          ['Daily budget', agent.daily_budget ?? '未设置'],
          ['Wake interval', `${wakeupSeconds} seconds`],
          ['Last observed', agent.last_observed_at || '未观察'],
          ['Next wakeup', agent.next_wakeup_at || '未设置'],
          ['Wake mechanism', 'signal or timer wake'],
          ['Settings', formatPayload(settings)],
        ];
        configTarget.innerHTML = rows.map(([label, value]) => `
          <div class="detail-item">
            <small class="muted">${escapeHtml(label)}</small>
            <div>${escapeHtml(value)}</div>
          </div>
        `).join('');
      }
      runsTarget.innerHTML = state.projectAgentRuns.length
        ? state.projectAgentRuns.map((run) => `
          <article class="artifact-card">
            <div class="row">
              <strong>${escapeHtml(run.trigger_type)}</strong>
              <span class="badge ${badgeClass(run.status)}">${escapeHtml(run.status)}</span>
            </div>
            <small class="muted">created ${escapeHtml(run.created_at)} · proposals ${run.proposals_created} · tasks ${run.tasks_started}</small>
            ${run.error ? `<pre>${escapeHtml(formatPayload(run.error))}</pre>` : ''}
          </article>
        `).join('')
        : '<p class="muted">暂无 project agent runs。</p>';
      stateTarget.innerHTML = state.projectAgentState.length
        ? state.projectAgentState.map((item) => `
          <article class="artifact-card">
            <strong>${escapeHtml(item.key)}</strong>
            <small class="muted">source run ${escapeHtml(item.source_run_id || '-')} · ${escapeHtml(item.updated_at)}</small>
            <pre>${escapeHtml(formatPayload(item.value || {}))}</pre>
          </article>
        `).join('')
        : '<p class="muted">暂无 durable project state。</p>';
      backlogTarget.innerHTML = state.projectAgentBacklog.length
        ? state.projectAgentBacklog.map((item) => `
          <article class="artifact-card">
            <div class="row">
              <strong>${escapeHtml(item.title)}</strong>
              <span class="badge ${badgeClass(item.status)}">${escapeHtml(item.status)}</span>
            </div>
            <small class="muted">${escapeHtml(item.source_type)} · risk ${escapeHtml(item.risk_level)} · ${escapeHtml(item.created_at)}</small>
            <p>${escapeHtml(item.description)}</p>
          </article>
        `).join('')
        : '<p class="muted">暂无 backlog proposals。</p>';
    }

    async function loadProjectAgent() {
      if (!state.selectedProjectId) {
        state.projectAgent = null;
        state.projectAgentRuns = [];
        state.projectAgentState = [];
        state.projectAgentBacklog = [];
        renderProjectAgentPanel();
        return;
      }
      try {
        state.projectAgent = await api(`/projects/${state.selectedProjectId}/agent`);
      } catch (error) {
        if (error.status !== 404) throw error;
        state.projectAgent = null;
      }
      state.projectAgentRuns = state.projectAgent
        ? await api(`/projects/${state.selectedProjectId}/agent/runs?limit=10`)
        : [];
      state.projectAgentState = state.projectAgent
        ? await api(`/projects/${state.selectedProjectId}/agent/state?limit=20`)
        : [];
      state.projectAgentBacklog = await api(`/projects/${state.selectedProjectId}/backlog-items?limit=10`);
      renderProjectAgentPanel();
    }

    async function createOrGetProjectAgent() {
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        state.projectAgent = await api(`/projects/${state.selectedProjectId}/agent`, {
          method: 'POST',
          body: JSON.stringify({
            mode: 'ASSISTED',
            enabled: true,
            max_concurrent_tasks: 1,
            settings: { wakeup_seconds: 900 },
          }),
        });
        showMessage('Project Agent 已就绪（assisted mode）。', 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 创建失败：${error.message}`, 'bad');
      }
    }

    async function startProjectAgent() {
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        const result = await api(`/projects/${state.selectedProjectId}/agent/start`, { method: 'POST' });
        const startMessage = result.status === 'ALREADY_RUNNING'
          ? `ProjectAgentWorkflow 已在运行：${result.workflow_id}`
          : `ProjectAgentWorkflow 已启动：${result.workflow_id}`;
        showMessage(startMessage, 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      }
    }

    async function wakeProjectAgent() {
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        const result = await api(`/projects/${state.selectedProjectId}/agent/wake`, {
          method: 'POST',
          body: JSON.stringify({ trigger: { type: 'manual', source: 'ui-wake' } }),
        });
        showMessage(`Project Agent 已唤醒：${result.workflow_id}`, 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent wake 失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      }
    }

    async function setProjectAgentEnabled(enabled) {
      if (!state.selectedProjectId || !state.projectAgent) return showMessage('请先创建 Project Agent。', 'warn');
      try {
        await api(`/projects/${state.selectedProjectId}/agent`, {
          method: 'PATCH',
          body: JSON.stringify({ enabled }),
        });
        showMessage(enabled ? 'Project Agent 已启用。' : 'Project Agent 已禁用。', 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 更新失败：${error.message}`, 'bad');
      }
    }

    async function updateProjectAgentWakeupSeconds(event) {
      event.preventDefault();
      if (!state.selectedProjectId || !state.projectAgent) return showMessage('请先创建 Project Agent。', 'warn');
      const input = document.querySelector('#project-agent-wakeup-seconds');
      const wakeupSeconds = Number.parseInt(input.value, 10);
      if (!Number.isFinite(wakeupSeconds) || wakeupSeconds < 60 || wakeupSeconds > 86400) {
        return showMessage('唤醒间隔必须在 60 到 86400 秒之间。', 'warn');
      }
      try {
        const settings = { ...(state.projectAgent.settings || {}), wakeup_seconds: wakeupSeconds };
        await api(`/projects/${state.selectedProjectId}/agent`, {
          method: 'PATCH',
          body: JSON.stringify({ settings }),
        });
        showMessage('Project Agent 唤醒间隔已保存。', 'ok');
        await loadProjectAgent();
      } catch (error) {
        showMessage(`Project Agent 唤醒间隔保存失败：${error.message}`, 'bad');
      }
    }

    async function loadProjects() {
      state.projects = await api('/projects');
      const selectedProjectExists = state.projects.some(
        (project) => project.id === state.selectedProjectId
      );
      if (!state.selectedProjectId || !selectedProjectExists) {
        state.selectedProjectId = state.projects[0]?.id || null;
        state.selectedTaskId = null;
        state.selectedTaskWorkItemId = 'ALL';
      }
      renderProjects();
      renderProjectConfig();
      renderProjectResourceLocks();
      renderTaskProjectScope();
    }

    function renderWorkflowSelectOptions(workflows, emptyText, { selectedKey = null, groupByMode = false } = {}) {
      if (!workflows.length) return `<option value="">${escapeHtml(emptyText)}</option>`;
      const groupedOptions = (groupLabel, groupWorkflows) => {
        const optionHtml = groupWorkflows.map((workflow) => {
          const key = workflowKey(workflow.id, workflow.version);
          const selected = key === selectedKey ? 'selected' : '';
          return `
            <option value="${escapeHtml(key)}" ${selected}>
              ${escapeHtml(workflowLabel(workflow))}
            </option>
          `;
        }).join('');
        return `<optgroup label="${escapeHtml(groupLabel)}">${optionHtml}</optgroup>`;
      };
      if (groupByMode) {
        return ['single', 'pipeline'].map((mode) => {
          const modeWorkflows = workflows.filter((workflow) => workflowExecutionMode(workflow) === mode);
          return modeWorkflows.length
            ? groupedOptions(workflowExecutionModeLabel(mode), modeWorkflows)
            : '';
        }).join('');
      }
      return [...new Set(workflows.map(workflowCategory))]
        .sort((a, b) => a.localeCompare(b))
        .map((category) => {
          const categoryWorkflows = workflows.filter((workflow) => workflowCategory(workflow) === category);
          return groupedOptions(category, categoryWorkflows);
        }).join('');
    }

    function renderTaskWorkflowSelectors() {
      const singleSelect = document.querySelector('#task-workflow-select');
      if (singleSelect) {
        singleSelect.innerHTML = renderWorkflowSelectOptions(
          taskWorkflowOptionsForMode('single'),
          '暂无单 Workflow',
        );
      }
      const pipelineOptions = renderWorkflowSelectOptions(
        taskWorkflowOptionsForMode('pipeline'),
        '暂无多 Workflow',
      );
      document.querySelectorAll('[data-task-pipeline-stage]').forEach((select) => {
        select.innerHTML = pipelineOptions;
      });
      const pipelineDefaults = pipelineStageWorkflows();
      document.querySelectorAll('[data-task-pipeline-stage]').forEach((select, index) => {
        const defaultWorkflow = pipelineDefaults[index];
        if (defaultWorkflow) select.value = workflowKey(defaultWorkflow.id, defaultWorkflow.version);
      });
    }

    function selectedTaskTemplate() {
      return state.taskTemplates.find((template) => template.id === state.selectedTaskTemplateId) || null;
    }

    function renderTaskTemplateWorkflowSelectors() {
      const singleSelect = document.querySelector('#task-template-workflow-select');
      if (singleSelect) {
        singleSelect.innerHTML = renderWorkflowSelectOptions(
          taskWorkflowOptionsForMode('single'),
          '暂无单 Workflow',
        );
      }
      const pipelineOptions = renderWorkflowSelectOptions(
        taskWorkflowOptionsForMode('pipeline'),
        '暂无多 Workflow',
      );
      document.querySelectorAll('[data-task-template-pipeline-stage]').forEach((select) => {
        select.innerHTML = pipelineOptions;
      });
      const pipelineDefaults = pipelineStageWorkflows();
      document.querySelectorAll('[data-task-template-pipeline-stage]').forEach((select, index) => {
        const defaultWorkflow = pipelineDefaults[index];
        if (defaultWorkflow) select.value = workflowKey(defaultWorkflow.id, defaultWorkflow.version);
      });
    }

    function renderTaskTemplateQuickCreate() {
      const select = document.querySelector('#task-template-quick-select');
      const hint = document.querySelector('#task-template-quick-hint');
      if (!select || !hint) return;
      const enabledTemplates = state.taskTemplates.filter((template) => template.enabled);
      select.innerHTML = enabledTemplates.length
        ? enabledTemplates.map((template) => `
          <option value="${escapeHtml(template.id)}">
            ${escapeHtml(template.name)} · ${escapeHtml(template.execution_mode)}
          </option>
        `).join('')
        : '<option value="">暂无可用模板</option>';
      select.disabled = !enabledTemplates.length;
      hint.textContent = enabledTemplates.length
        ? `已加载 ${enabledTemplates.length} 个启用模板`
        : '当前项目暂无启用模板';
      const submitButton = document.querySelector('#task-template-quick-form button[type="submit"]');
      if (submitButton) submitButton.disabled = !enabledTemplates.length;
    }

    function renderTaskTemplateProjectScope() {
      const target = document.querySelector('#task-template-project-scope');
      if (!target) return;
      const project = selectedProject();
      target.textContent = project ? `${project.name} · ${project.repo_path}` : '未选择项目';
    }

    function renderTaskTemplateList() {
      renderTaskTemplateProjectScope();
      renderTaskTemplateQuickCreate();
      const target = document.querySelector('#task-template-list');
      if (!target) return;
      target.innerHTML = state.taskTemplates.length
        ? state.taskTemplates.map((template) => `
          <article class="artifact-card ${template.id === state.selectedTaskTemplateId ? 'selected' : ''}">
            <div class="row">
              <strong>${escapeHtml(template.name)}</strong>
              <span class="badge ${template.enabled ? 'ok' : 'neutral'}">${template.enabled ? 'ENABLED' : 'DISABLED'}</span>
            </div>
            <small class="muted">${escapeHtml(template.execution_mode)} · ${escapeHtml(template.workflow_id || `${template.pipeline_steps?.length || 0} steps`)}</small>
            ${template.description ? `<p>${escapeHtml(template.description)}</p>` : ''}
            <button type="button" class="secondary" data-task-template-select="${escapeHtml(template.id)}">编辑</button>
          </article>
        `).join('')
        : '<p class="muted">当前项目暂无任务模板。</p>';
      target.querySelectorAll('[data-task-template-select]').forEach((button) => {
        button.addEventListener('click', () => selectTaskTemplate(button.dataset.taskTemplateSelect));
      });
    }

    function resetTaskTemplateForm() {
      state.selectedTaskTemplateId = null;
      const form = document.querySelector('#task-template-form');
      if (form) form.reset();
      const title = document.querySelector('#task-template-form-title');
      if (title) title.textContent = '创建模板';
      const titleTemplate = document.querySelector('#task-template-title-template');
      if (titleTemplate) titleTemplate.value = '{description_first_line}';
      const enabled = document.querySelector('#task-template-enabled');
      if (enabled) enabled.checked = true;
      const deleteButton = document.querySelector('#delete-task-template-button');
      if (deleteButton) deleteButton.disabled = true;
      renderTaskTemplateExecutionMode();
      renderTaskTemplateList();
    }

    function selectTaskTemplate(templateId) {
      const template = state.taskTemplates.find((item) => item.id === templateId);
      if (!template) return;
      state.selectedTaskTemplateId = template.id;
      document.querySelector('#task-template-form-title').textContent = `编辑模板：${template.name}`;
      document.querySelector('#task-template-name').value = template.name || '';
      document.querySelector('#task-template-description').value = template.description || '';
      document.querySelector('#task-template-title-template').value = template.title_template || '{description_first_line}';
      document.querySelector('#task-template-enabled').checked = Boolean(template.enabled);
      const mode = template.execution_mode === 'pipeline' ? 'pipeline' : 'single';
      document.querySelector('#task-template-execution-mode').value = mode;
      renderTaskTemplateExecutionMode();
      if (mode === 'single' && template.workflow_id) {
        const version = template.workflow_version || (state.workflows.find((workflow) => workflow.id === template.workflow_id)?.version);
        document.querySelector('#task-template-workflow-select').value = workflowKey(template.workflow_id, version);
      }
      if (mode === 'pipeline') {
        const steps = template.pipeline_steps || [];
        document.querySelectorAll('[data-task-template-pipeline-stage]').forEach((select, index) => {
          const step = steps[index];
          if (step) select.value = workflowKey(step.workflow_id, step.workflow_version);
        });
      }
      const deleteButton = document.querySelector('#delete-task-template-button');
      if (deleteButton) deleteButton.disabled = false;
      renderTaskTemplateList();
    }

    function renderTaskTemplateExecutionMode() {
      const mode = document.querySelector('#task-template-execution-mode')?.value || 'single';
      const singleFields = document.querySelector('#task-template-single-workflow-fields');
      const pipelineFields = document.querySelector('#task-template-pipeline-workflow-fields');
      if (singleFields) singleFields.hidden = mode !== 'single';
      if (pipelineFields) pipelineFields.hidden = mode !== 'pipeline';
    }

    function renderWorkflowSelectors() {
      const workflows = sortedWorkflows();
      const options = renderWorkflowSelectOptions(
        workflows,
        '暂无 Workflow',
        { selectedKey: state.selectedWorkflowKey },
      );
      document.querySelector('#workflow-select').innerHTML = options;
      renderTaskWorkflowSelectors();
      renderTaskTemplateWorkflowSelectors();
    }

    function workflowVersionSummary(workflow) {
      const versions = state.workflows.filter((item) => item.id === workflow.id);
      const active = versions.find((item) => item.is_active);
      return {
        count: versions.length,
        activeLabel: active ? `${active.id}@${active.version}` : '无 active 版本',
      };
    }

    function renderWorkflowList() {
      const countTarget = document.querySelector('#workflow-count');
      const listTarget = document.querySelector('#workflow-list');
      renderWorkflowFilters();
      const workflows = filteredWorkflows();
      countTarget.textContent = `${workflows.length}/${state.workflows.length} workflows`;
      if (!state.workflows.length) {
        listTarget.innerHTML = '<p class="muted">暂无 Workflow。</p>';
        return;
      }
      if (!workflows.length) {
        listTarget.innerHTML = '<p class="muted">没有匹配当前筛选条件的 Workflow。</p>';
        return;
      }
      state.workflowPage = clampPage(state.workflowPage, workflows.length);
      const pageWorkflows = pageSlice(workflows, state.workflowPage);
      const rows = pageWorkflows.map((workflow) => {
        const key = workflowKey(workflow.id, workflow.version);
        const selected = key === state.selectedWorkflowKey ? 'selected' : '';
        const activeStatus = workflow.is_active ? 'SUCCEEDED' : 'PENDING';
        const activeLabel = workflow.is_active ? 'active' : 'inactive';
        const pinned = workflowPinned(workflow);
        const versionSummary = workflowVersionSummary(workflow);
        return `
          <tr class="${selected}" data-workflow-card-key="${escapeHtml(key)}">
            <td class="workflow-table-main">
              <strong class="workflow-table-title">${escapeHtml(workflow.name)}</strong>
              <div class="workflow-table-key">${escapeHtml(workflow.id)}@${escapeHtml(workflow.version)}</div>
            </td>
            <td class="workflow-table-compact"><span class="badge neutral">${escapeHtml(workflowCategory(workflow))}</span></td>
            <td class="workflow-table-pin">
              <button type="button" class="secondary" data-workflow-pin="${escapeHtml(key)}"
                aria-label="${pinned ? '取消置顶' : '置顶'} ${escapeHtml(workflow.name)}">
                ${pinned ? '★ 已置顶' : '☆ 置顶'}
              </button>
            </td>
            <td class="workflow-table-description"><span class="workflow-table-clamp">${escapeHtml(workflow.description || '未设置描述')}</span></td>
            <td class="workflow-table-compact">
              <span class="badge ${badgeClass(activeStatus)}">${escapeHtml(activeLabel)}</span>
            </td>
            <td class="workflow-table-tiny">${escapeHtml(versionSummary.count)}</td>
            <td class="workflow-table-compact"><span class="workflow-table-key">${escapeHtml(versionSummary.activeLabel)}</span></td>
            <td class="workflow-table-time">${escapeHtml(workflow.updated_at)}</td>
            <td class="workflow-table-actions-cell">
              <div class="workflow-definition-actions">
                <button type="button" data-workflow-view="${escapeHtml(key)}">查看</button>
                <button type="button" class="secondary"
                  data-workflow-edit="${escapeHtml(key)}">编辑</button>
                <button type="button" class="secondary"
                  data-workflow-group="${escapeHtml(key)}">工作流分组</button>
                <button type="button" class="secondary"
                  data-workflow-copy="${escapeHtml(key)}">复制</button>
                ${workflow.can_delete ? `
                  <button type="button" class="secondary danger"
                    data-workflow-delete="${escapeHtml(workflow.id)}">删除</button>
                ` : ''}
              </div>
            </td>
          </tr>
        `;
      }).join('');
      listTarget.innerHTML = `
        <table class="workflow-definition-table workflow-definition-table--workflows">
          <thead>
            <tr>
              <th class="workflow-table-main">Workflow</th>
              <th class="workflow-table-compact">Category</th>
              <th class="workflow-table-pin">Pinned</th>
              <th class="workflow-table-description">Description</th>
              <th class="workflow-table-compact">Status</th>
              <th class="workflow-table-tiny">Versions</th>
              <th class="workflow-table-compact">Active</th>
              <th class="workflow-table-time">Updated</th>
              <th class="workflow-table-actions-cell">Actions</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
        ${renderPaginationControls('workflow', state.workflowPage, workflows.length)}
      `;
      listTarget.querySelectorAll('[data-workflow-pin]').forEach((button) => {
        button.addEventListener('click', () => toggleWorkflowPinned(button.dataset.workflowPin));
      });
      listTarget.querySelectorAll('[data-workflow-view]').forEach((button) => {
        button.addEventListener('click', () => navigateWorkflowView(button.dataset.workflowView));
      });
      listTarget.querySelectorAll('[data-workflow-edit]').forEach((button) => {
        button.addEventListener('click', () => navigateWorkflowEdit(button.dataset.workflowEdit));
      });
      listTarget.querySelectorAll('[data-workflow-group]').forEach((button) => {
        button.addEventListener('click', () => openWorkflowGroupDialog(button.dataset.workflowGroup));
      });
      listTarget.querySelectorAll('[data-workflow-copy]').forEach((button) => {
        button.addEventListener('click', () => copyWorkflow(button.dataset.workflowCopy));
      });
      listTarget.querySelectorAll('[data-workflow-delete]').forEach((button) => {
        button.addEventListener('click', () => deleteWorkflow(button.dataset.workflowDelete));
      });
      listTarget.querySelectorAll('[data-workflow-page]').forEach((button) => {
        button.addEventListener('click', () => {
          const totalPages = totalPagesFor(workflows.length);
          if (button.dataset.workflowPage === 'previous') {
            state.workflowPage = clampPage(state.workflowPage - 1, workflows.length);
          } else if (button.dataset.workflowPage === 'next') {
            state.workflowPage = Math.min(state.workflowPage + 1, totalPages);
          }
          renderWorkflowList();
        });
      });
    }

    async function updateWorkflowDisplay(key, payload) {
      const workflow = workflowSummaryByKey(key);
      if (!workflow) throw new Error('Workflow not found');
      const updated = await api(
        `/workflows/${encodeURIComponent(workflow.id)}/versions/${encodeURIComponent(workflow.version)}/display`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      );
      const index = state.workflows.findIndex(
        (item) => workflowKey(item.id, item.version) === key
      );
      if (index >= 0) state.workflows[index] = updated;
      state.workflowDetailsByKey[key] = updated;
      renderWorkflowSelectors();
      renderWorkflowList();
      return updated;
    }

    async function toggleWorkflowPinned(key) {
      const workflow = workflowSummaryByKey(key);
      if (!workflow) return;
      try {
        const updated = await updateWorkflowDisplay(key, { pinned: !workflowPinned(workflow) });
        showMessage(updated.pinned ? 'Workflow 已置顶。' : 'Workflow 已取消置顶。', 'ok');
      } catch (error) {
        showMessage(`更新置顶状态失败：${error.message}`, 'bad');
      }
    }

    async function getWorkflowDetail(id, version, { force = false } = {}) {
      const key = workflowKey(id, version);
      if (force || !state.workflowDetailsByKey[key]) {
        state.workflowDetailsByKey[key] = await api(
          `/workflows/${encodeURIComponent(id)}/versions/${encodeURIComponent(version)}`
        );
      }
      return state.workflowDetailsByKey[key];
    }

    function invalidateWorkflowDetails(workflowId = null) {
      Object.keys(state.workflowDetailsByKey).forEach((key) => {
        if (!workflowId || parseWorkflowKey(key).id === workflowId) {
          delete state.workflowDetailsByKey[key];
        }
      });
    }

    function setWorkflowEditorLoading(isLoading, message = '') {
      const textarea = document.querySelector('#workflow-draft-text');
      const result = document.querySelector('#workflow-draft-result');
      const controls = [
        document.querySelector('#save-draft-button'),
        document.querySelector('#validate-draft-button'),
        document.querySelector('#publish-draft-button'),
      ];
      textarea.disabled = isLoading;
      controls.forEach((control) => { control.disabled = isLoading; });
      if (isLoading) {
        state.loadedEditableWorkflowId = null;
        textarea.value = '';
        result.innerHTML = message ? `<p class="muted">${escapeHtml(message)}</p>` : '';
      }
    }

    async function getEditableWorkflow(id) {
      state.editableWorkflow = await api(`/workflows/${encodeURIComponent(id)}`);
      return state.editableWorkflow;
    }

    function renderWorkflowNodeList(definition) {
      const documentValue = definition?.normalized_json || {};
      const nodes = documentValue?.spec?.nodes || [];
      if (!nodes.length) return '<p class="muted">该 Workflow 没有节点。</p>';
      return `
        <div class="workflow-phase-groups">
          ${nodesByPhase(documentValue, nodes).map((group) => `
            <section class="workflow-phase-node-group ${group.phase ? '' : 'unassigned'}">
              <div class="row">
                <div>
                  <h4>${escapeHtml(group.phase ? phaseLabel(group.phase) : '未分配')}</h4>
                  ${group.phase?.description ? `<p class="muted">${escapeHtml(group.phase.description)}</p>` : ''}
                </div>
                <span class="badge primary-soft">${escapeHtml(group.nodes.length)} nodes</span>
              </div>
              <div class="workflow-node-list">
                ${group.nodes.map((node) => `
                  <article class="node-card">
                    <div class="row">
                      <strong>${escapeHtml(node.id)}</strong>
                      <span class="badge primary-soft">${escapeHtml(node.uses)}</span>
                      ${phaseBadgeHtml(documentValue, node)}
                    </div>
                    <small class="muted">
                      needs: ${escapeHtml((node.needs || []).join(', ') || '-')}
                    </small>
                    <details>
                      <summary>节点配置</summary>
                      <pre>${escapeHtml(formatPayload(nodeConfig(node)))}</pre>
                    </details>
                  </article>
                `).join('')}
              </div>
            </section>
          `).join('')}
        </div>
      `;
    }

    function renderDraftValidation(targetSelector, result) {
      const target = document.querySelector(targetSelector);
      if (!result) {
        target.innerHTML = '';
        return;
      }
      if (result.valid) {
        target.innerHTML = `
          <div class="callout ok">
            <strong>Workflow 有效</strong>
            <div class="detail-grid">
              <div class="detail-item">
                <small class="muted">Workflow ID</small><div>${escapeHtml(result.workflow_id)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Version</small>
                <div>${escapeHtml(result.workflow_version)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Name</small><div>${escapeHtml(result.name)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">SHA256</small><div>${escapeHtml(result.sha256)}</div>
              </div>
            </div>
          </div>
        `;
        return;
      }
      const errors = result.errors || ['Workflow 校验失败。'];
      target.innerHTML = `
        <div class="callout bad">
          <strong>Workflow 无效</strong>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        </div>
      `;
    }

    function renderWorkflowDraftEditor(editable, fallbackDefinition) {
      const textarea = document.querySelector('#workflow-draft-text');
      const draft = editable?.draft;
      const fallbackJson = fallbackDefinition?.normalized_json
        ? JSON.stringify(fallbackDefinition.normalized_json, null, 2)
        : '';
      textarea.value = draft?.yaml_text || fallbackJson || fallbackDefinition?.yaml_text || '';
      state.loadedEditableWorkflowId = editable?.id || fallbackDefinition?.id || null;
      state.workflowEditDefinition = fallbackDefinition || null;
      setWorkflowEditorLoading(false);
      const statusText = draft
        ? `Draft updated: ${draft.updated_at}`
        : '未保存 draft；编辑器加载当前 active/version JSON，保存时仍走 YAML/JSON draft API。';
      document.querySelector('#workflow-draft-result').innerHTML = `
        <div class="callout">
          <strong>Draft 状态</strong>
          <p>${escapeHtml(statusText)}</p>
        </div>
      `;
      renderWorkflowTitleEditor(fallbackDefinition);
      renderWorkflowNodeConfigEditor();
      renderWorkflowPhasesEditor();
      renderWorkflowPermissionsEditor();
      renderWorkflowDagEditor();
    }

    function resolveSchemaReference(schema, rootSchema) {
      if (!schema || typeof schema !== 'object' || !schema.$ref) return schema;
      const prefix = '#/$defs/';
      if (!schema.$ref.startsWith(prefix)) return schema;
      return rootSchema?.$defs?.[schema.$ref.slice(prefix.length)] || schema;
    }

    function normalizeFieldSchema(schema, rootSchema) {
      const resolved = resolveSchemaReference(schema, rootSchema);
      if (!resolved || typeof resolved !== 'object') return {};
      const nullable = Array.isArray(resolved.anyOf)
        ? resolved.anyOf.find((item) => item && item.type !== 'null')
        : null;
      if (!nullable) return resolved;
      return {
        ...resolveSchemaReference(nullable, rootSchema),
        title: resolved.title || nullable.title,
        description: resolved.description || nullable.description,
        default: resolved.default,
      };
    }

    function valueAtPath(value, path) {
      return path.reduce((current, part) => (isObject(current) ? current[part] : undefined), value);
    }

    function setValueAtPath(target, path, value) {
      let cursor = target;
      path.slice(0, -1).forEach((part) => {
        if (!isObject(cursor[part])) cursor[part] = {};
        cursor = cursor[part];
      });
      cursor[path[path.length - 1]] = value;
    }

    function defaultValueForSchema(schema, rootSchema) {
      const normalized = normalizeFieldSchema(schema, rootSchema);
      if ('default' in normalized) return normalized.default;
      if ('const' in normalized) return normalized.const;
      if (normalized.type === 'object') return {};
      if (normalized.type === 'array') return [];
      if (normalized.type === 'boolean') return false;
      return '';
    }

    function fieldDomId(path) {
      return `node-config-${path.join('-').replace(/[^a-zA-Z0-9_-]/g, '-')}`;
    }

    function renderSchemaField(name, schema, rootSchema, path, value, requiredFields) {
      const normalized = normalizeFieldSchema(schema, rootSchema);
      const label = normalized.title || name;
      const description = normalized.description || '';
      const required = requiredFields.includes(name);
      const currentValue = value === undefined
        ? defaultValueForSchema(normalized, rootSchema)
        : value;
      const domId = fieldDomId(path);
      const pathValue = escapeHtml(path.join('.'));
      const requiredMark = required ? '<span class="node-config-required">*</span>' : '';
      const help = description ? `<small class="muted">${escapeHtml(description)}</small>` : '';
      const common = `data-config-path="${pathValue}" data-config-required="${required}"`;

      if (normalized.type === 'object' || normalized.properties) {
        const properties = schemaProperties(normalized);
        const nestedRequired = schemaRequired(normalized);
        const nestedValue = isObject(currentValue) ? currentValue : {};
        const fields = Object.entries(properties).map(([childName, childSchema]) => (
          renderSchemaField(
            childName,
            childSchema,
            rootSchema,
            [...path, childName],
            nestedValue[childName],
            nestedRequired,
          )
        )).join('');
        return `
          <fieldset class="node-config-nested">
            <legend>${escapeHtml(label)} ${requiredMark}</legend>
            ${help}
            ${fields || '<p class="muted">该对象没有可配置字段。</p>'}
          </fieldset>
        `;
      }

      if (Array.isArray(normalized.enum)) {
        const blank = required ? '' : '<option value="">未设置</option>';
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <select id="${domId}" ${common} data-config-kind="string">
              ${blank}
              ${normalized.enum.map((item) => `
                <option value="${escapeHtml(item)}" ${item === currentValue ? 'selected' : ''}>
                  ${escapeHtml(item)}
                </option>
              `).join('')}
            </select>
            ${help}
          </label>
        `;
      }

      if ('const' in normalized) {
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <input id="${domId}" value="${escapeHtml(normalized.const)}" ${common}
              data-config-kind="const" readonly>
            ${help}
          </label>
        `;
      }

      if (normalized.type === 'boolean') {
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <input id="${domId}" type="checkbox" ${common} data-config-kind="boolean"
              ${currentValue === true ? 'checked' : ''}>
            ${help}
          </label>
        `;
      }

      if (normalized.type === 'integer' || normalized.type === 'number') {
        const step = normalized.type === 'integer' ? '1' : 'any';
        const numberAttrs = [];
        if (normalized.minimum !== undefined) numberAttrs.push(`min="${escapeHtml(normalized.minimum)}"`);
        if (normalized.maximum !== undefined) numberAttrs.push(`max="${escapeHtml(normalized.maximum)}"`);
        if (normalized.exclusiveMinimum !== undefined && normalized.minimum === undefined) {
          const minValue = normalized.type === 'integer'
            ? Number(normalized.exclusiveMinimum) + 1
            : normalized.exclusiveMinimum;
          numberAttrs.push(`min="${escapeHtml(minValue)}"`);
        }
        if (normalized.exclusiveMaximum !== undefined && normalized.maximum === undefined) {
          const maxValue = normalized.type === 'integer'
            ? Number(normalized.exclusiveMaximum) - 1
            : normalized.exclusiveMaximum;
          numberAttrs.push(`max="${escapeHtml(maxValue)}"`);
        }
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            <input id="${domId}" type="number" step="${step}" ${numberAttrs.join(' ')} value="${escapeHtml(currentValue)}"
              ${common} data-config-kind="${escapeHtml(normalized.type)}">
            ${help}
          </label>
        `;
      }

      if (normalized.type === 'array') {
        const itemSchema = normalizeFieldSchema(normalized.items || {}, rootSchema);
        const complexItems = (
          itemSchema.type === 'object' || itemSchema.properties || itemSchema.$ref
        );
        const serialized = complexItems
          ? JSON.stringify(currentValue || [], null, 2)
          : (Array.isArray(currentValue) ? currentValue.join('\n') : '');
        const hint = complexItems ? '请输入 JSON 数组。' : '每行一个数组元素。';
        const arrayControl = [
          `<textarea id="${domId}" ${common}`,
          ` data-config-kind="${complexItems ? 'json' : 'array'}">`,
          escapeHtml(serialized),
          '</textarea>',
        ].join('');
        return `
          <label class="node-config-field" for="${domId}">
            <span>${escapeHtml(label)} ${requiredMark}</span>
            ${arrayControl}
            <small class="muted">${escapeHtml(hint)}</small>
            ${help}
          </label>
        `;
      }

      const longText = String(currentValue || '').length > 80;
      const control = longText
        ? [
          `<textarea id="${domId}" ${common} data-config-kind="string">`,
          escapeHtml(currentValue),
          '</textarea>',
        ].join('')
        : `<input id="${domId}" value="${escapeHtml(currentValue)}" ${common}
            data-config-kind="string">`;
      return `
        <label class="node-config-field" for="${domId}">
          <span>${escapeHtml(label)} ${requiredMark}</span>
          ${control}
          ${help}
        </label>
      `;
    }

    function readConfigValue(control) {
      const kind = control.dataset.configKind;
      if (kind === 'boolean') return control.checked;
      if (kind === 'integer') {
        return control.value.trim() ? Number.parseInt(control.value, 10) : undefined;
      }
      if (kind === 'number') {
        return control.value.trim() ? Number.parseFloat(control.value) : undefined;
      }
      if (kind === 'array') {
        return control.value.split('\n').map((item) => item.trim()).filter(Boolean);
      }
      if (kind === 'json') return control.value.trim() ? JSON.parse(control.value) : undefined;
      if (kind === 'const') return control.value;
      return control.value.trim() ? control.value : undefined;
    }

    function readConfigFromForm(container) {
      const config = {};
      const errors = [];
      container.querySelectorAll('[data-config-path]').forEach((control) => {
        try {
          const value = readConfigValue(control);
          const required = control.dataset.configRequired === 'true';
          if (value === undefined || (Array.isArray(value) && !value.length && !required)) return;
          if (value === undefined && required) return;
          setValueAtPath(config, control.dataset.configPath.split('.'), value);
        } catch (error) {
          errors.push(`${control.dataset.configPath}: ${error.message}`);
        }
      });
      return { config, errors };
    }

    function dagLayout(nodes, entrypoint) {
      const nodeIds = new Set(nodes.map((node) => node.id));
      const dependents = dependentsByNode(nodes);
      const indegree = Object.fromEntries(nodes.map((node) => [node.id, 0]));
      nodes.forEach((node) => {
        (node.needs || []).forEach((need) => {
          if (nodeIds.has(need)) indegree[node.id] += 1;
        });
      });
      const roots = nodes.filter((node) => indegree[node.id] === 0).map((node) => node.id);
      const orderedRoots = [entrypoint, ...roots].filter((id, index, values) => (
        id && nodeIds.has(id) && values.indexOf(id) === index
      ));
      const layerById = {};
      const queue = orderedRoots.map((id) => [id, 0]);
      nodes.forEach((node) => {
        if (!orderedRoots.includes(node.id)) queue.push([node.id, 0]);
      });
      while (queue.length) {
        const [nodeId, layer] = queue.shift();
        if (layerById[nodeId] !== undefined && layerById[nodeId] >= layer) continue;
        layerById[nodeId] = layer;
        (dependents[nodeId] || []).forEach((dependent) => queue.push([dependent, layer + 1]));
      }
      const layers = {};
      nodes.forEach((node, index) => {
        const layer = layerById[node.id] ?? index;
        if (!layers[layer]) layers[layer] = [];
        layers[layer].push(node.id);
      });
      const positions = {};
      Object.entries(layers).forEach(([layerText, ids]) => {
        const layer = Number.parseInt(layerText, 10);
        ids.forEach((id, index) => {
          positions[id] = { x: 36 + layer * 300, y: 36 + index * 150 };
        });
      });
      return positions;
    }

    function ensureDagNodePositions(documentValue) {
      const { nodes, entrypoint } = draftToGraph(documentValue);
      const stored = currentDagPositions();
      const defaults = dagLayout(nodes, entrypoint);
      const nodeIds = new Set(nodes.map((node) => node.id));
      Object.keys(stored).forEach((nodeId) => {
        if (!nodeIds.has(nodeId)) delete stored[nodeId];
      });
      nodes.forEach((node) => {
        if (!stored[node.id]) stored[node.id] = defaults[node.id] || { x: 36, y: 36 };
      });
      return stored;
    }

    function renderWorkflowNodeLibrary() {
      const target = document.querySelector('#workflow-node-library');
      if (!target) return;
      const filter = state.dagLibraryFilter.trim().toLowerCase();
      const nodes = state.builtins.filter((builtin) => [
        builtin.key,
        builtin.title,
        builtin.description,
        builtin.category,
        builtin.stage,
      ].filter(Boolean).join(' ').toLowerCase().includes(filter));
      target.innerHTML = nodes.length ? nodes.map((builtin) => `
        <button type="button" class="workflow-library-card" draggable="true"
          data-builtin-key="${escapeHtml(builtin.key)}">
          <strong>${escapeHtml(builtin.title || builtin.key)}</strong>
          <span class="badge primary-soft">${escapeHtml(builtin.stage)}</span>
          <small class="muted">${escapeHtml(builtin.key)}</small>
          <small class="muted">${escapeHtml(builtin.description || 'No description')}</small>
          <span>Add</span>
        </button>
      `).join('') : '<p class="muted">没有匹配的 builtin 节点。</p>';
      target.querySelectorAll('[data-builtin-key]').forEach((card) => {
        card.addEventListener('dragstart', (event) => {
          event.dataTransfer.setData('application/x-builtin-node-key', card.dataset.builtinKey);
          event.dataTransfer.effectAllowed = 'copy';
        });
        card.addEventListener('click', () => {
          createWorkflowNodeFromBuiltin(card.dataset.builtinKey, nextNodeDropPosition());
        });
      });
    }

    function nextNodeDropPosition() {
      const documentValue = parseDraftDocument();
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      return { x: 36 + Math.max(0, nodes.length) * 36, y: 36 + Math.max(0, nodes.length) * 24 };
    }

    function canvasPointFromEvent(event) {
      const canvas = document.querySelector('#workflow-dag-canvas');
      const rect = canvas.getBoundingClientRect();
      return {
        x: Math.max(12, event.clientX - rect.left + canvas.scrollLeft - 95),
        y: Math.max(12, event.clientY - rect.top + canvas.scrollTop - 43),
      };
    }

    function renderDagInspector(documentValue, selectedNode) {
      const target = document.querySelector('#workflow-node-dag-inspector');
      if (!target) return;
      if (!documentValue || !selectedNode) {
        target.innerHTML = '<p class="muted">请选择一个 DAG 节点。</p>';
        return;
      }
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const dependents = dependentsByNode(nodes)[selectedNode.id] || [];
      const needs = selectedNode.needs || [];
      const builtin = selectedBuiltin(selectedNode.uses);
      target.innerHTML = `
        <div class="detail-item">
          <small class="muted">Node ID</small>
          <div>${escapeHtml(selectedNode.id)}</div>
        </div>
        <div class="detail-item">
          <small class="muted">Entrypoint</small>
          <div>
            ${documentValue.spec?.entrypoint === selectedNode.id
              ? '<span class="badge ok">entrypoint</span>'
              : `<button type="button" class="secondary workflow-dependency-button"
                  data-entrypoint-node="${escapeHtml(selectedNode.id)}">Set as entrypoint</button>`}
          </div>
        </div>
        <div class="detail-item">
          <small class="muted">Phase</small>
          <div>
            <select data-node-phase-select="${escapeHtml(selectedNode.id)}">
              ${phaseOptionsHtml(documentValue, selectedNode.phase || '')}
            </select>
          </div>
        </div>
        <div class="detail-item">
          <small class="muted">Incoming needs</small>
          <div class="node-dependency-list">
            ${needs.length ? needs.map((need) => `
              <button type="button" class="secondary workflow-dependency-button"
                data-remove-need-from="${escapeHtml(need)}"
                data-remove-need-to="${escapeHtml(selectedNode.id)}">${escapeHtml(need)} ×</button>
            `).join('') : '<span class="muted">无</span>'}
          </div>
        </div>
        <div class="detail-item">
          <small class="muted">Outgoing dependents</small>
          <div>${escapeHtml(dependents.join(', ') || '无')}</div>
        </div>
        <div class="detail-item">
          <small class="muted">Permissions</small>
          <div>${renderPermissionHints(selectedNode, builtin)}</div>
        </div>
        <div class="detail-item">
          <small class="muted">Danger zone</small>
          <button type="button" class="secondary danger workflow-dependency-button"
            data-delete-dag-node="${escapeHtml(selectedNode.id)}">Delete node</button>
        </div>
      `;
      target.querySelectorAll('[data-node-phase-select]').forEach((select) => {
        select.addEventListener('change', () => {
          setWorkflowNodePhase(select.dataset.nodePhaseSelect, select.value);
        });
      });
      target.querySelectorAll('[data-entrypoint-node]').forEach((button) => {
        button.addEventListener('click', () => {
          setWorkflowEntrypoint(button.dataset.entrypointNode);
        });
      });
      target.querySelectorAll('[data-remove-need-from]').forEach((button) => {
        button.addEventListener('click', () => {
          removeGraphEdge(button.dataset.removeNeedFrom, button.dataset.removeNeedTo);
        });
      });
      target.querySelectorAll('[data-delete-dag-node]').forEach((button) => {
        button.addEventListener('click', () => {
          deleteWorkflowNode(button.dataset.deleteDagNode);
        });
      });
    }

    function renderWorkflowDagEditor() {
      renderWorkflowNodeLibrary();
      const canvas = document.querySelector('#workflow-dag-canvas');
      const nodesTarget = document.querySelector('#workflow-dag-nodes');
      const edgesTarget = document.querySelector('#workflow-dag-edges');
      const status = document.querySelector('#workflow-dag-status');
      const message = document.querySelector('#workflow-dag-message');
      if (!canvas || !nodesTarget || !edgesTarget) return;
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        status.textContent = 'JSON required';
        message.innerHTML = [
          '<span class="workflow-dag-warning">',
          '当前草稿不是 JSON，无法进行可视化 DAG 编辑。',
          '</span>',
        ].join('');
        nodesTarget.innerHTML = '<p class="muted">请先加载或保存 JSON draft。</p>';
        edgesTarget.innerHTML = '';
        return;
      }
      const { nodes, edges, entrypoint } = draftToGraph(documentValue);
      const positions = ensureDagNodePositions(documentValue);
      const warnings = graphShapeWarnings(nodes);
      const hasSerialWarning = warnings.branching.length || warnings.fanIn.length;
      status.textContent = `${nodes.length} nodes · ${edges.length} edges`;
      const serialWarningHtml = `
        <span class="workflow-dag-warning">
          当前后端 MVP publish validation only supports serial node chains；
          branching: ${escapeHtml(warnings.branching.join(', ') || '-')}；
          fan-in: ${escapeHtml(warnings.fanIn.join(', ') || '-')}
        </span>
      `;
      const readyHintHtml = [
        '<span class="muted">',
        '拖拽节点调整位置；点击 Connect 后选择目标节点创建 needs 连线。',
        '</span>',
      ].join('');
      message.innerHTML = hasSerialWarning ? serialWarningHtml : readyHintHtml;
      const maxX = Math.max(720, ...nodes.map((node) => (positions[node.id]?.x || 0) + 240));
      const maxY = Math.max(560, ...nodes.map((node) => (positions[node.id]?.y || 0) + 140));
      nodesTarget.style.width = `${maxX}px`;
      nodesTarget.style.height = `${maxY}px`;
      edgesTarget.setAttribute('viewBox', `0 0 ${maxX} ${maxY}`);
      edgesTarget.style.width = `${maxX}px`;
      edgesTarget.style.height = `${maxY}px`;
      const nodeIds = new Set(nodes.map((node) => node.id));
      const visibleEdges = edges.filter((edge) => nodeIds.has(edge.from) && nodeIds.has(edge.to));
      const edgePaths = visibleEdges.map((edge) => {
        const from = positions[edge.from];
        const to = positions[edge.to];
        const startX = from.x + 190;
        const startY = from.y + 43;
        const endX = to.x;
        const endY = to.y + 43;
        const mid = Math.max(40, (endX - startX) / 2);
        const path = [
          `M ${startX} ${startY}`,
          `C ${startX + mid} ${startY},`,
          `${endX - mid} ${endY},`,
          `${endX} ${endY}`,
        ].join(' ');
        return `<path class="workflow-dag-edge-path ${edge.dangling ? 'warn' : ''}"
          d="${path}" />`;
      });
      edgesTarget.innerHTML = edgePaths.join('');
      const removeButtons = visibleEdges.map((edge) => {
        const from = positions[edge.from];
        const to = positions[edge.to];
        const left = (from.x + 190 + to.x) / 2;
        const top = (from.y + to.y) / 2 + 34;
        return `<button type="button" class="secondary workflow-edge-remove"
          style="left: ${left}px; top: ${top}px;"
          data-remove-edge-from="${escapeHtml(edge.from)}"
          data-remove-edge-to="${escapeHtml(edge.to)}">×</button>`;
      }).join('');
      nodesTarget.innerHTML = nodes.map((node) => {
        const builtin = selectedBuiltin(node.uses);
        const position = positions[node.id] || { x: 36, y: 36 };
        const selected = node.id === state.selectedWorkflowNodeId ? 'selected' : '';
        const connecting = node.id === state.dagConnectionSourceId ? 'connecting' : '';
        const entrypointClass = node.id === entrypoint ? 'entrypoint' : '';
        return `
          <article class="workflow-dag-node ${selected} ${connecting} ${entrypointClass}"
            style="left: ${position.x}px; top: ${position.y}px;"
            data-dag-node-id="${escapeHtml(node.id)}">
            <div class="row">
              <strong>${escapeHtml(node.id)}</strong>
              ${node.id === entrypoint ? '<span class="badge ok">entry</span>' : ''}
              ${phaseBadgeHtml(documentValue, node)}
            </div>
            <small class="muted">${escapeHtml(builtin?.title || node.uses)}</small>
            <small class="muted">needs: ${escapeHtml((node.needs || []).join(', ') || '-')}</small>
            <div class="workflow-dag-node-actions">
              <button type="button" class="secondary"
                data-connect-from="${escapeHtml(node.id)}">Connect</button>
              <button type="button" class="secondary danger"
                data-delete-dag-node="${escapeHtml(node.id)}">Delete</button>
            </div>
          </article>
        `;
      }).join('') + removeButtons;
      nodesTarget.querySelectorAll('[data-dag-node-id]').forEach((card) => {
        card.addEventListener('click', (event) => {
          if (event.target.closest('button')) return;
          if (
            state.dagConnectionSourceId
            && state.dagConnectionSourceId !== card.dataset.dagNodeId
          ) {
            addGraphEdge(state.dagConnectionSourceId, card.dataset.dagNodeId);
            return;
          }
          selectWorkflowNode(card.dataset.dagNodeId);
        });
        card.addEventListener('pointerdown', handleDagNodePointerDown);
      });
      nodesTarget.querySelectorAll('[data-connect-from]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          state.dagConnectionSourceId = button.dataset.connectFrom;
          renderWorkflowDagEditor();
        });
      });
      nodesTarget.querySelectorAll('[data-delete-dag-node]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          deleteWorkflowNode(button.dataset.deleteDagNode);
        });
      });
      nodesTarget.querySelectorAll('[data-remove-edge-from]').forEach((button) => {
        button.addEventListener('click', () => {
          removeGraphEdge(button.dataset.removeEdgeFrom, button.dataset.removeEdgeTo);
        });
      });
    }

    function handleDagNodePointerDown(event) {
      if (event.target.closest('button, input, select, textarea')) return;
      const card = event.currentTarget;
      const position = currentDagPositions()[card.dataset.dagNodeId] || { x: 0, y: 0 };
      const canvas = document.querySelector('#workflow-dag-canvas');
      const rect = canvas.getBoundingClientRect();
      state.dagDraggingNodeId = card.dataset.dagNodeId;
      state.dagDragOffset = {
        x: event.clientX - rect.left + canvas.scrollLeft - position.x,
        y: event.clientY - rect.top + canvas.scrollTop - position.y,
      };
      card.setPointerCapture(event.pointerId);
      state.selectedWorkflowNodeId = card.dataset.dagNodeId;
      renderWorkflowNodeConfigEditor();
    }

    function handleDagCanvasPointerMove(event) {
      if (!state.dagDraggingNodeId || !state.dagDragOffset) return;
      const canvas = document.querySelector('#workflow-dag-canvas');
      const rect = canvas.getBoundingClientRect();
      currentDagPositions()[state.dagDraggingNodeId] = {
        x: Math.max(
          12,
          event.clientX - rect.left + canvas.scrollLeft - state.dagDragOffset.x,
        ),
        y: Math.max(
          12,
          event.clientY - rect.top + canvas.scrollTop - state.dagDragOffset.y,
        ),
      };
      renderWorkflowDagEditor();
    }

    function handleDagCanvasPointerUp() {
      state.dagDraggingNodeId = null;
      state.dagDragOffset = null;
    }

    function handleDagCanvasDragOver(event) {
      event.preventDefault();
      event.dataTransfer.dropEffect = 'copy';
    }

    function handleDagCanvasDrop(event) {
      event.preventDefault();
      const builtinKey = event.dataTransfer.getData('application/x-builtin-node-key');
      if (!builtinKey) return;
      createWorkflowNodeFromBuiltin(builtinKey, canvasPointFromEvent(event));
    }

    function renderWorkflowPhasesEditor() {
      const target = document.querySelector('#workflow-phases-list');
      const status = document.querySelector('#workflow-phases-status');
      const errors = document.querySelector('#workflow-phases-errors');
      const addButton = document.querySelector('#workflow-add-phase-button');
      if (!target || !status) return;
      if (errors) errors.textContent = '';
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        status.textContent = 'JSON required';
        target.innerHTML = `
          <p class="muted">
            当前草稿不是 JSON。请先保存/加载 JSON draft，再配置 spec.phases。
          </p>
        `;
        if (addButton) addButton.disabled = true;
        return;
      }
      if (addButton) addButton.disabled = false;
      const phases = workflowPhases(documentValue);
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const counts = Object.fromEntries(phases.map((phase) => [phase.id, 0]));
      let unassignedCount = 0;
      nodes.forEach((node) => {
        if (node.phase && counts[node.phase] !== undefined) counts[node.phase] += 1;
        else unassignedCount += 1;
      });
      status.textContent = `${phases.length} phases · ${nodes.length} nodes`;
      target.innerHTML = phases.length ? phases.map((phase, index) => `
        <article class="workflow-phase-card" data-phase-row="${index}">
          <div class="row">
            <strong>${escapeHtml(phaseLabel(phase))}</strong>
            <div class="workflow-definition-actions">
              <span class="badge primary-soft">${escapeHtml(counts[phase.id] || 0)} nodes</span>
              <button type="button" class="secondary danger" data-delete-phase-index="${index}">删除</button>
            </div>
          </div>
          <div class="workflow-phase-fields">
            <label>Phase ID
              <input data-phase-field="id" value="${escapeHtml(phase.id)}" required>
            </label>
            <label>Name
              <input data-phase-field="name" value="${escapeHtml(phase.name || '')}" required>
            </label>
            <label>Order
              <input data-phase-field="order" type="number" step="1" value="${escapeHtml(phase.order ?? '')}">
            </label>
          </div>
          <label>Description
            <textarea data-phase-field="description">${escapeHtml(phase.description || '')}</textarea>
          </label>
        </article>
      `).join('') : '<p class="muted">尚未定义阶段。点击“添加阶段”创建 spec.phases。</p>';
      if (unassignedCount) {
        target.innerHTML += `
          <article class="workflow-phase-card unassigned">
            <strong>未分配</strong>
            <p class="muted">${escapeHtml(unassignedCount)} 个节点未设置 node.phase 或引用了不存在的 phase。</p>
          </article>
        `;
      }
      target.querySelectorAll('[data-phase-field]').forEach((control) => {
        control.addEventListener('change', () => {
          if (syncWorkflowPhasesFromForm()) {
            renderWorkflowDagEditor();
            renderWorkflowNodeConfigEditor();
          }
        });
      });
      target.querySelectorAll('[data-delete-phase-index]').forEach((button) => {
        button.addEventListener('click', () => deleteWorkflowPhase(Number.parseInt(button.dataset.deletePhaseIndex, 10)));
      });
    }

    function readWorkflowPhasesFromForm() {
      const rows = [...document.querySelectorAll('[data-phase-row]')];
      return rows.map((row) => {
        const value = (field) => row.querySelector(`[data-phase-field="${field}"]`)?.value.trim() || '';
        const phase = {
          id: value('id'),
          name: value('name'),
        };
        const description = value('description');
        const order = value('order');
        if (description) phase.description = description;
        if (order) phase.order = Number.parseInt(order, 10);
        return phase;
      });
    }

    function phaseSyncError(message) {
      const errors = document.querySelector('#workflow-phases-errors');
      if (errors) errors.textContent = message;
      renderDraftValidation('#workflow-draft-result', { valid: false, errors: [message] });
      return false;
    }

    function syncWorkflowPhasesFromForm() {
      if (!document.querySelector('#workflow-phases-list')) return true;
      const documentValue = parseDraftDocument();
      if (!documentValue) return true;
      const rows = document.querySelectorAll('[data-phase-row]');
      if (!rows.length && !workflowPhases(documentValue).length) return true;
      const phases = readWorkflowPhasesFromForm();
      const ids = phases.map((phase) => phase.id).filter(Boolean);
      if (ids.length !== phases.length) return phaseSyncError('阶段 ID 不能为空。');
      const duplicate = ids.find((id, index) => ids.indexOf(id) !== index);
      if (duplicate) return phaseSyncError(`阶段 ID 重复：${duplicate}`);
      const idSet = new Set(ids);
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const missing = [...new Set(nodes.map((node) => node.phase).filter((phase) => phase && !idSet.has(phase)))];
      if (missing.length) {
        return phaseSyncError(`仍有节点引用不存在的阶段：${missing.join(', ')}。请先在节点配置面板调整 node.phase。`);
      }
      if (!isObject(documentValue.spec)) documentValue.spec = {};
      if (phases.length) documentValue.spec.phases = phases;
      else delete documentValue.spec.phases;
      writeDraftDocument(documentValue);
      const errors = document.querySelector('#workflow-phases-errors');
      if (errors) errors.textContent = '';
      return true;
    }

    function addWorkflowPhase() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      if (!isObject(documentValue.spec)) documentValue.spec = {};
      if (!Array.isArray(documentValue.spec.phases)) documentValue.spec.phases = [];
      const existing = new Set(documentValue.spec.phases.map((phase) => phase.id));
      let index = documentValue.spec.phases.length + 1;
      let id = `phase_${index}`;
      while (existing.has(id)) {
        index += 1;
        id = `phase_${index}`;
      }
      documentValue.spec.phases.push({ id, name: `阶段 ${index}`, order: index });
      writeDraftDocument(documentValue);
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderDraftValidation('#workflow-draft-result', null);
    }

    function deleteWorkflowPhase(index) {
      const documentValue = parseDraftDocument();
      const phases = workflowPhases(documentValue);
      const phase = phases[index];
      if (!phase) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const referenced = nodes.filter((node) => node.phase === phase.id).map((node) => node.id);
      if (referenced.length) {
        phaseSyncError(`阶段 ${phase.id} 仍被节点引用：${referenced.join(', ')}。请先调整节点阶段。`);
        return;
      }
      documentValue.spec.phases = phases.filter((_, phaseIndex) => phaseIndex !== index);
      if (!documentValue.spec.phases.length) delete documentValue.spec.phases;
      writeDraftDocument(documentValue);
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderDraftValidation('#workflow-draft-result', null);
    }

    function setWorkflowNodePhase(nodeId, phaseId) {
      const documentValue = parseDraftDocument();
      if (!documentValue || !nodeId) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const node = nodes.find((item) => item.id === nodeId);
      if (!node) return;
      if (phaseId) node.phase = phaseId;
      else delete node.phase;
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      renderWorkflowNodeConfigEditor();
      renderWorkflowPermissionsEditor();
    }

    function renderWorkflowPermissionsEditor() {
      const target = document.querySelector('#workflow-permissions-form');
      const status = document.querySelector('#workflow-permissions-status');
      const errors = document.querySelector('#workflow-permissions-errors');
      if (!target || !status) return;
      if (errors) errors.textContent = '';
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        status.textContent = 'JSON required';
        target.innerHTML = `
          <p class="muted">
            当前草稿不是 JSON。请先保存/加载 JSON draft，再设置 spec.permissions。
          </p>
        `;
        return;
      }
      const permissions = isObject(documentValue?.spec?.permissions)
        ? documentValue.spec.permissions
        : {};
      const filesystem = isObject(permissions.filesystem) ? permissions.filesystem : {};
      const commands = isObject(permissions.commands) ? permissions.commands : {};
      const llm = isObject(permissions.llm) ? permissions.llm : {};
      const network = isObject(permissions.network) ? permissions.network : {};
      const networkHttp = isObject(network.http) ? network.http : {};
      const selectedNode = selectedWorkflowNode(documentValue);
      status.textContent = selectedNode ? `selected: ${selectedNode.id}` : 'permissions';
      target.innerHTML = `
        <div class="callout">
          <strong>spec.permissions</strong>
          <p class="muted">
            按行填写 pattern 或命令；修改会同步写回 draft JSON 的 spec.permissions。
          </p>
          <button id="workflow-permissions-apply-selected-node" type="button" class="secondary">
            应用选中节点提示
          </button>
        </div>
        <label class="node-config-field" for="workflow-permissions-llm-allow">
          <span>permissions.llm.allow</span>
          <input id="workflow-permissions-llm-allow" type="checkbox"
            ${llm.allow === true ? 'checked' : ''}>
          <small class="muted">允许 llm.call 节点调用模型。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-filesystem-read">
          <span>permissions.filesystem.read</span>
          <textarea id="workflow-permissions-filesystem-read"
            placeholder="app/**&#10;tests/**">${escapeHtml(arrayToLines(filesystem.read))}</textarea>
          <small class="muted">一行一个可读路径 pattern。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-filesystem-write">
          <span>permissions.filesystem.write</span>
          <textarea id="workflow-permissions-filesystem-write"
            placeholder="app/**&#10;tests/**">${escapeHtml(arrayToLines(filesystem.write))}</textarea>
          <small class="muted">一行一个可写路径 pattern；不会自动授予 **/*。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-commands-allow">
          <span>permissions.commands.allow</span>
          <textarea id="workflow-permissions-commands-allow"
            placeholder="python&#10;claude">${escapeHtml(commandAllowsToLines(commands.allow))}</textarea>
          <small class="muted">一行一个允许的命令可执行文件，会保存为 { argv: [command] }。</small>
        </label>
        <label class="node-config-field" for="workflow-permissions-network-http-allow">
          <span>permissions.network.http.allow</span>
          <textarea id="workflow-permissions-network-http-allow"
            placeholder="example.com&#10;*.example.org">${escapeHtml(arrayToLines(networkHttp.allow))}</textarea>
          <small class="muted">一行一个允许访问的 HTTP host pattern。</small>
        </label>
      `;
      target.querySelectorAll('input, textarea').forEach((control) => {
        control.addEventListener('input', syncWorkflowPermissionsFromForm);
        control.addEventListener('change', syncWorkflowPermissionsFromForm);
      });
      target.querySelector('#workflow-permissions-apply-selected-node')
        ?.addEventListener('click', applySelectedNodePermissionHints);
    }

    function syncWorkflowPermissionsFromForm() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      if (!document.querySelector('#workflow-permissions-llm-allow')) return;
      writeWorkflowPermissionsToDraft(documentValue, readWorkflowPermissionsFromForm());
      writeDraftDocument(documentValue);
      renderDraftValidation('#workflow-draft-result', null);
    }

    function renderWorkflowNodeConfigEditor() {
      const nodeSelect = document.querySelector('#workflow-node-select');
      const builtinSelect = document.querySelector('#workflow-node-builtin-select');
      const target = document.querySelector('#workflow-node-config-form');
      const status = document.querySelector('#workflow-node-form-status');
      const documentValue = parseDraftDocument();
      if (!documentValue) {
        renderDagInspector(null, null);
        nodeSelect.innerHTML = '<option value="">需要 JSON draft</option>';
        nodeSelect.disabled = true;
        builtinSelect.innerHTML = '<option value="">需要 JSON draft</option>';
        builtinSelect.disabled = true;
        status.textContent = 'JSON required';
        target.innerHTML = `
          <p class="muted">
            当前草稿不是 JSON。请先保存/加载 JSON draft，再使用 schema 表单编辑 node.with。
          </p>
        `;
        return;
      }
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      if (!nodes.length) {
        renderDagInspector(documentValue, null);
        nodeSelect.innerHTML = '<option value="">暂无节点</option>';
        nodeSelect.disabled = true;
        builtinSelect.innerHTML = '<option value="">暂无节点</option>';
        builtinSelect.disabled = true;
        status.textContent = '0 nodes';
        target.innerHTML = '<p class="muted">spec.nodes 为空，暂无节点配置表单。</p>';
        return;
      }
      if (!nodes.some((node) => node.id === state.selectedWorkflowNodeId)) {
        state.selectedWorkflowNodeId = nodes[0].id;
      }
      const selectedNode = (
        nodes.find((node) => node.id === state.selectedWorkflowNodeId) || nodes[0]
      );
      nodeSelect.disabled = false;
      nodeSelect.innerHTML = nodes.map((node) => `
        <option value="${escapeHtml(node.id)}" ${node.id === selectedNode.id ? 'selected' : ''}>
          ${escapeHtml(node.id)} · ${escapeHtml(node.uses)}
        </option>
      `).join('');
      builtinSelect.disabled = !state.builtins.length;
      builtinSelect.innerHTML = state.builtins.length
        ? state.builtins.map((builtin) => `
          <option
            value="${escapeHtml(builtin.key)}"
            ${builtin.key === selectedNode.uses ? 'selected' : ''}
          >
            ${escapeHtml(builtin.title || builtin.key)} · ${escapeHtml(builtin.key)}
          </option>
        `).join('')
        : '<option value="">正在加载 builtin...</option>';
      const builtin = selectedBuiltin(selectedNode.uses);
      renderDagInspector(documentValue, selectedNode);
      status.textContent = builtin ? builtin.key : 'unknown builtin';
      if (!builtin) {
        target.innerHTML = `
          <p class="node-config-error">未知 builtin：${escapeHtml(selectedNode.uses)}</p>
        `;
        return;
      }
      const schema = builtin.config_schema || {};
      const properties = schemaProperties(schema);
      const propertyEntries = Object.entries(properties);
      if (!propertyEntries.length) {
        target.innerHTML = `
          <div class="callout">
            <strong>${escapeHtml(builtin.title || builtin.key)}</strong>
            <p>该 builtin 的 config_schema 为空，不需要 node.with 配置。</p>
          </div>
        `;
        return;
      }
      const config = nodeConfig(selectedNode);
      const required = schemaRequired(schema);
      target.innerHTML = `
        <div class="callout">
          <strong>${escapeHtml(selectedNode.id)} uses ${escapeHtml(builtin.key)}</strong>
          <p class="muted">
            表单字段来自 builtin.config_schema；修改会同步写回 draft JSON 的 node.with。
          </p>
        </div>
        ${propertyEntries.map(([name, fieldSchema]) => renderSchemaField(
          name,
          fieldSchema,
          schema,
          [name],
          config[name],
          required,
        )).join('')}
        <div class="node-config-error" id="workflow-node-config-errors"></div>
      `;
      target.querySelectorAll('[data-config-path]').forEach((control) => {
        control.addEventListener('input', syncWorkflowNodeConfigFromForm);
        control.addEventListener('change', syncWorkflowNodeConfigFromForm);
      });
    }

    function syncWorkflowNodeConfigFromForm() {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const selectedNode = nodes.find((node) => node.id === state.selectedWorkflowNodeId);
      if (!selectedNode) return;
      const target = document.querySelector('#workflow-node-config-form');
      const { config, errors } = readConfigFromForm(target);
      const errorTarget = document.querySelector('#workflow-node-config-errors');
      if (errorTarget) {
        errorTarget.textContent = errors.length ? `配置解析失败：${errors.join('; ')}` : '';
      }
      if (errors.length) return;
      setNodeConfig(selectedNode, config);
      writeDraftDocument(documentValue);
      renderDagInspector(documentValue, selectedNode);
      renderWorkflowDagEditor();
    }

    function selectWorkflowNode(nodeId) {
      state.selectedWorkflowNodeId = nodeId || null;
      renderWorkflowNodeConfigEditor();
      renderWorkflowPermissionsEditor();
      renderWorkflowDagEditor();
    }

    function replaceSelectedWorkflowNodeBuiltin(nextBuiltinKey) {
      const documentValue = parseDraftDocument();
      if (!documentValue) return;
      const nodes = Array.isArray(documentValue?.spec?.nodes) ? documentValue.spec.nodes : [];
      const selectedNode = nodes.find((node) => node.id === state.selectedWorkflowNodeId);
      if (!selectedNode || !nextBuiltinKey) return;
      selectedNode.uses = nextBuiltinKey;
      setNodeConfig(selectedNode, {});
      writeDraftDocument(documentValue);
      renderWorkflowNodeConfigEditor();
      renderWorkflowPermissionsEditor();
      renderWorkflowDagEditor();
      renderDraftValidation('#workflow-draft-result', null);
    }

    function renderWorkflowDetail(definition) {
      const target = document.querySelector('#workflow-detail');
      if (!definition) {
        target.innerHTML = '<p class="muted">请选择 Workflow。</p>';
        return;
      }
      const activeStatus = definition.is_active ? 'SUCCEEDED' : 'PENDING';
      const activeLabel = definition.is_active ? 'active' : 'inactive';
      target.innerHTML = `
        <div class="detail-grid">
          <div class="detail-item">
            <small class="muted">ID</small><div>${escapeHtml(definition.id)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Version</small><div>${escapeHtml(definition.version)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Name</small><div>${escapeHtml(definition.name)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Category</small>
            <div>${escapeHtml(workflowCategory(definition))}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Pinned</small>
            <div>${workflowPinned(definition) ? '★ 已置顶' : '未置顶'}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Active</small>
            <div>
              <span class="badge ${badgeClass(activeStatus)}">${escapeHtml(activeLabel)}</span>
            </div>
          </div>
          <div class="detail-item">
            <small class="muted">SHA256</small><div>${escapeHtml(definition.sha256)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Description</small>
            <div>${escapeHtml(definition.description || '未设置')}</div>
          </div>
        </div>
        <h3>Workflow 阶段</h3>
        ${renderPhaseSummary(definition.normalized_json || {})}
        <h3>节点 DAG</h3>
        ${renderWorkflowNodeList(definition)}
        <details class="yaml-box">
          <summary>Workflow YAML</summary>
          <pre>${escapeHtml(definition.yaml_text)}</pre>
        </details>
      `;
    }

    async function loadSelectedWorkflowView() {
      const selected = selectedWorkflowSummary();
      if (!selected) {
        renderWorkflowDetail(null);
        return null;
      }
      const definition = await getWorkflowDetail(selected.id, selected.version, { force: true });
      renderWorkflowDetail(definition);
      return definition;
    }

    async function loadSelectedWorkflowEdit() {
      const selected = selectedWorkflowSummary();
      setWorkflowEditorLoading(
        true,
        selected ? '正在加载 Workflow draft...' : '请先选择 Workflow。',
      );
      if (!selected) {
        renderWorkflowNodeConfigEditor();
        renderWorkflowDagEditor();
        return null;
      }
      const [definition, editable] = await Promise.all([
        getWorkflowDetail(selected.id, selected.version, { force: true }),
        getEditableWorkflow(selected.id),
        ensureBuiltinsLoaded(),
      ]);
      renderWorkflowDraftEditor(editable, definition);
      if (state.workflowEditFocus === 'phases') {
        const panel = document.querySelector('#workflow-phases-panel');
        if (panel) {
          panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
          panel.classList.add('workflow-phase-panel-focus');
          setTimeout(() => panel.classList.remove('workflow-phase-panel-focus'), 1600);
        }
        state.workflowEditFocus = null;
      }
      return definition;
    }

    async function loadWorkflows({ mode = 'list' } = {}) {
      state.workflows = await api('/workflows?limit=200');
      const selectedExists = state.workflows.some(
        (workflow) => workflowKey(workflow.id, workflow.version) === state.selectedWorkflowKey
      );
      const routeWorkflow = parseWorkflowKey(state.selectedWorkflowKey || '');
      const explicitWorkflowSelection = Boolean(routeWorkflow.id && routeWorkflow.version);
      if (!state.selectedWorkflowKey || (!selectedExists && !explicitWorkflowSelection)) {
        const active = (
          state.workflows.find((workflow) => workflow.is_active) || state.workflows[0]
        );
        state.selectedWorkflowKey = active ? workflowKey(active.id, active.version) : null;
      }
      renderWorkflowSelectors();
      if (mode === 'view') {
        await loadSelectedWorkflowView();
      } else if (mode === 'edit') {
        await loadSelectedWorkflowEdit();
      } else {
        renderWorkflowList();
      }
    }

    function renderBuiltinDetail(node) {
      const target = document.querySelector('#builtin-detail');
      if (!node) {
        target.innerHTML = '<p class="muted">请先从 Builtins 列表选择一项查看。</p>';
        return;
      }
      target.innerHTML = `
        <div class="row">
          <div>
            <h3>${escapeHtml(node.title || node.key)}</h3>
            <p class="muted">${escapeHtml(node.description || 'No description')}</p>
          </div>
          <span class="badge primary-soft">${escapeHtml(node.key)}</span>
        </div>
        <div class="detail-grid">
          <div class="detail-item">
            <small class="muted">Category</small><div>${escapeHtml(node.category || '-')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Stage</small><div>${escapeHtml(node.stage)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Artifact</small><div>${escapeHtml(node.artifact_type)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Side effects</small>
            <div>${escapeHtml(node.side_effect_level)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Capabilities</small>
            <div>${escapeHtml((node.capabilities || []).join(', ') || '-')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Output artifacts</small>
            <div>${escapeHtml((node.output_artifacts || []).join(', ') || '-')}</div>
          </div>
        </div>
        <details open>
          <summary>Config schema</summary>
          <pre>${escapeHtml(formatPayload(node.config_schema))}</pre>
        </details>
      `;
    }

    function renderEmptyBuiltinDetail(message = '请先从 Builtins 列表选择一项查看。') {
      document.querySelector('#builtin-detail').innerHTML = `
        <p class="muted">${escapeHtml(message)}</p>
        <a class="nav-link" data-route="builtins" href="#/builtins">返回 Builtins 列表</a>
      `;
    }

    function renderBuiltins() {
      const listTarget = document.querySelector('#builtins-list');
      document.querySelector('#builtins-count').textContent = `${state.builtins.length} nodes`;
      if (!state.builtins.length) {
        listTarget.innerHTML = '<p class="muted">暂无 builtin 节点。</p>';
        return;
      }
      state.builtinPage = clampPage(state.builtinPage, state.builtins.length);
      const pageBuiltins = pageSlice(state.builtins, state.builtinPage);
      const rows = pageBuiltins.map((node) => {
        const selected = node.key === state.selectedBuiltinKey ? 'selected' : '';
        return `
          <tr class="${selected}" data-builtin-key="${escapeHtml(node.key)}">
            <td class="workflow-table-main">
              <strong class="workflow-table-title">${escapeHtml(node.title || node.key)}</strong>
              <div class="workflow-table-key">${escapeHtml(node.key)}</div>
            </td>
            <td class="workflow-table-description"><span class="workflow-table-clamp">${escapeHtml(node.description || 'No description')}</span></td>
            <td class="workflow-table-compact"><span class="badge neutral">${escapeHtml(node.category || '-')}</span></td>
            <td class="workflow-table-compact">${escapeHtml(node.stage)}</td>
            <td class="workflow-table-list workflow-table-mono">${escapeHtml(node.artifact_type)}</td>
            <td class="workflow-table-compact">${escapeHtml(node.side_effect_level)}</td>
            <td class="workflow-table-list workflow-table-mono">${escapeHtml((node.capabilities || []).join(', ') || '-')}</td>
            <td class="workflow-table-list workflow-table-mono">${escapeHtml((node.output_artifacts || []).join(', ') || '-')}</td>
            <td class="workflow-table-actions-cell">
              <div class="workflow-definition-actions">
                <button type="button" data-builtin-view="${escapeHtml(node.key)}">查看</button>
              </div>
            </td>
          </tr>
        `;
      }).join('');
      listTarget.innerHTML = `
        <table class="workflow-definition-table workflow-definition-table--builtins">
          <thead>
            <tr>
              <th class="workflow-table-main">Builtin</th>
              <th class="workflow-table-description">Description</th>
              <th class="workflow-table-compact">Category</th>
              <th class="workflow-table-compact">Stage</th>
              <th class="workflow-table-list">Artifact</th>
              <th class="workflow-table-compact">Side effects</th>
              <th class="workflow-table-list">Capabilities</th>
              <th class="workflow-table-list">Output artifacts</th>
              <th class="workflow-table-actions-cell">Actions</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
        ${renderPaginationControls('builtin', state.builtinPage, state.builtins.length)}
      `;
      listTarget.querySelectorAll('[data-builtin-key]').forEach((row) => {
        row.addEventListener('click', () => navigateBuiltinDetail(row.dataset.builtinKey));
      });
      listTarget.querySelectorAll('[data-builtin-view]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          navigateBuiltinDetail(button.dataset.builtinView);
        });
      });
      listTarget.querySelectorAll('[data-builtin-page]').forEach((button) => {
        button.addEventListener('click', () => {
          const totalPages = totalPagesFor(state.builtins.length);
          if (button.dataset.builtinPage === 'previous') {
            state.builtinPage = clampPage(state.builtinPage - 1, state.builtins.length);
          } else if (button.dataset.builtinPage === 'next') {
            state.builtinPage = Math.min(state.builtinPage + 1, totalPages);
          }
          renderBuiltins();
        });
      });
    }

    async function loadBuiltins() {
      state.builtins = await api('/builtins');
      state.builtinPage = 1;
      renderBuiltins();
      if (state.route === 'builtin-detail') renderBuiltinDetail(selectedBuiltin());
    }

    async function loadSelectedBuiltinDetail() {
      if (!state.selectedBuiltinKey) {
        renderEmptyBuiltinDetail();
        return null;
      }
      if (!state.builtins.length) await loadBuiltins();
      const node = selectedBuiltin();
      if (!node) {
        renderEmptyBuiltinDetail(`未找到 Builtin：${state.selectedBuiltinKey}`);
        return null;
      }
      renderBuiltinDetail(node);
      renderBuiltins();
      return node;
    }

    function renderBackendCard(backend) {
      return `
        <article class="node-card">
          <div class="row">
            <strong>${escapeHtml(backend.title || backend.type)}</strong>
            <span class="badge primary-soft">${escapeHtml(backend.type)}</span>
          </div>
          <p class="muted">${escapeHtml(backend.description || 'No description')}</p>
          ${backend.type === 'local_cli' ? `
            <p><a class="nav-link" data-route="backend-profiles" href="#/backend-profiles">编辑 Local CLI Backend Profiles</a></p>
          ` : ''}
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">Builtin node</small>
              <div>${escapeHtml(backend.builtin_node_key)}</div>
            </div>
            <div class="detail-item">
              <small class="muted">Capabilities</small>
              <div>${escapeHtml((backend.capabilities || []).join(', ') || '-')}</div>
            </div>
          </div>
          <details>
            <summary>Example config</summary>
            <pre>${escapeHtml(formatPayload(backend.example_config))}</pre>
          </details>
          <details>
            <summary>Config schema</summary>
            <pre>${escapeHtml(formatPayload(backend.config_schema))}</pre>
          </details>
          <details>
            <summary>Workflow YAML example</summary>
            <pre>${escapeHtml(backend.workflow_example || '')}</pre>
          </details>
        </article>
      `;
    }

    function renderBackends() {
      document.querySelector('#backends-count').textContent = `${state.backends.length} backends`;
      document.querySelector('#backends-list').innerHTML = state.backends.length
        ? state.backends.map(renderBackendCard).join('')
        : '<p class="muted">暂无 Agent Backend。</p>';
    }

    async function loadBackends() {
      document.querySelector('#backends-list').innerHTML = [
        '<p class="muted">正在加载 Agent Backend...</p>',
      ].join('');
      state.backends = await api('/backends');
      renderBackends();
    }

    function runtimeLimitsResultHtml(result) {
      if (!result) return '<p class="muted">加载后可保存 Task execution 并发与运行时长配置。</p>';
      const errors = result.errors || [];
      if (errors.length) {
        return `
          <div class="message bad">Runtime limits 配置无效，运行时将使用默认值。</div>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        `;
      }
      const limits = result.limits || {};
      const legacyConcurrency = limits.code_task_isolation?.concurrency || {};
      const concurrency = limits.task_execution?.concurrency || legacyConcurrency || {};
      const autoExecution = limits.task_execution?.auto_execution || {};
      const planning = limits.work_item_planning || {};
      return `
        <div class="message ok">Runtime limits 配置有效</div>
        <p class="muted">
          Claude backend: ${escapeHtml(limits.agent_backend_timeout_seconds || '-')}s ·
          Task graph activity: ${escapeHtml(limits.task_graph_activity_timeout_seconds || '-')}s ·
          Running Tasks/project: ${escapeHtml(concurrency.max_running_tasks_per_project || '-')} ·
          Running Tasks/WorkItem: ${escapeHtml(concurrency.max_running_tasks_per_work_item || '-')} ·
          Code Tasks/project: ${escapeHtml(concurrency.max_code_tasks_per_project || '-')} ·
          Docs/tests Tasks/project: ${escapeHtml(concurrency.max_doc_test_tasks_per_project || '-')}
        </p>
        <p class="muted">
          WorkItem planning total: ${escapeHtml(planning.total_timeout_seconds ?? '-')}s ·
          Complexity: ${escapeHtml(planning.complexity_judge_timeout_seconds ?? '-')}s ·
          Generator: ${escapeHtml(planning.plan_generator_timeout_seconds ?? '-')}s ·
          Repair: ${escapeHtml(planning.invalid_output_repair_timeout_seconds ?? '-')}s ·
          Max repairs: ${escapeHtml(planning.max_invalid_output_repairs ?? '-')}
        </p>
        <p class="muted">
          任务自动执行：${autoExecution.enabled === false ? '关闭' : '开启'} ·
          scope: ${escapeHtml(autoExecution.scope || 'materialized_work_items')}
        </p>
      `;
    }

    function renderRuntimeLimits() {
      const data = state.runtimeLimits;
      const limits = data?.limits || {};
      document.querySelector('#runtime-limits-path').textContent = data?.path || '-';
      document.querySelector('#runtime-limits-status').textContent = data
        ? (data.exists ? '已保存' : '使用默认值')
        : '未加载';
      document.querySelector('#runtime-limits-status').className = `badge ${data?.errors?.length ? 'bad' : 'primary-soft'}`;
      const legacyConcurrency = limits.code_task_isolation?.concurrency || {};
      const concurrency = limits.task_execution?.concurrency || legacyConcurrency || {};
      const autoExecution = limits.task_execution?.auto_execution || {};
      const planning = limits.work_item_planning || {};
      document.querySelector('#runtime-limit-agent-backend-timeout').value = limits.agent_backend_timeout_seconds || '';
      document.querySelector('#runtime-limit-task-graph-timeout').value = limits.task_graph_activity_timeout_seconds || '';
      document.querySelector('#runtime-limit-max-running-tasks-per-project').value = concurrency.max_running_tasks_per_project || 3;
      document.querySelector('#runtime-limit-max-running-tasks-per-work-item').value = concurrency.max_running_tasks_per_work_item || 2;
      document.querySelector('#runtime-limit-max-code-tasks-per-project').value = concurrency.max_code_tasks_per_project || 1;
      document.querySelector('#runtime-limit-max-doc-test-tasks-per-project').value = concurrency.max_doc_test_tasks_per_project || 2;
      document.querySelector('#runtime-limit-work-item-planning-total-timeout').value = planning.total_timeout_seconds ?? 240;
      document.querySelector('#runtime-limit-work-item-planning-complexity-timeout').value = planning.complexity_judge_timeout_seconds ?? 45;
      document.querySelector('#runtime-limit-work-item-planning-generator-timeout').value = planning.plan_generator_timeout_seconds ?? 150;
      document.querySelector('#runtime-limit-work-item-planning-repair-timeout').value = planning.invalid_output_repair_timeout_seconds ?? 45;
      document.querySelector('#runtime-limit-work-item-planning-terminate-grace').value = planning.terminate_grace_seconds ?? 5;
      document.querySelector('#runtime-limit-work-item-planning-kill-grace').value = planning.kill_grace_seconds ?? 5;
      document.querySelector('#runtime-limit-work-item-planning-pipe-drain-grace').value = planning.pipe_drain_grace_seconds ?? 3;
      document.querySelector('#runtime-limit-work-item-planning-max-repairs').value = planning.max_invalid_output_repairs ?? 1;
      document.querySelector('#runtime-limit-auto-execution-enabled').checked = autoExecution.enabled !== false;
      document.querySelector('#runtime-limit-auto-execution-scope').value = autoExecution.scope || 'materialized_work_items';
      document.querySelector('#runtime-limits-result').innerHTML = runtimeLimitsResultHtml(data);
    }

    async function loadRuntimeLimits() {
      document.querySelector('#runtime-limits-result').innerHTML = '<p class="muted">正在加载 runtime limits...</p>';
      state.runtimeLimits = await api('/runtime-limits');
      renderRuntimeLimits();
    }

    async function saveRuntimeLimits() {
      const agentBackendTimeout = Number(document.querySelector('#runtime-limit-agent-backend-timeout').value);
      const taskGraphTimeout = Number(document.querySelector('#runtime-limit-task-graph-timeout').value);
      const maxRunningTasksPerProject = Number(document.querySelector('#runtime-limit-max-running-tasks-per-project').value);
      const maxRunningTasksPerWorkItem = Number(document.querySelector('#runtime-limit-max-running-tasks-per-work-item').value);
      const maxCodeTasks = Number(document.querySelector('#runtime-limit-max-code-tasks-per-project').value);
      const maxDocTestTasks = Number(document.querySelector('#runtime-limit-max-doc-test-tasks-per-project').value);
      const autoExecutionEnabled = document.querySelector('#runtime-limit-auto-execution-enabled').checked;
      const autoExecutionScope = document.querySelector('#runtime-limit-auto-execution-scope').value || 'materialized_work_items';
      const planningTotalTimeout = Number(document.querySelector('#runtime-limit-work-item-planning-total-timeout').value);
      const planningComplexityTimeout = Number(document.querySelector('#runtime-limit-work-item-planning-complexity-timeout').value);
      const planningGeneratorTimeout = Number(document.querySelector('#runtime-limit-work-item-planning-generator-timeout').value);
      const planningRepairTimeout = Number(document.querySelector('#runtime-limit-work-item-planning-repair-timeout').value);
      const planningTerminateGrace = Number(document.querySelector('#runtime-limit-work-item-planning-terminate-grace').value);
      const planningKillGrace = Number(document.querySelector('#runtime-limit-work-item-planning-kill-grace').value);
      const planningPipeDrainGrace = Number(document.querySelector('#runtime-limit-work-item-planning-pipe-drain-grace').value);
      const planningMaxRepairs = Number(document.querySelector('#runtime-limit-work-item-planning-max-repairs').value);
      const currentPlanning = state.runtimeLimits?.limits?.work_item_planning || {};
      const currentTaskExecution = state.runtimeLimits?.limits?.task_execution || {};
      const currentTaskExecutionConcurrency = currentTaskExecution.concurrency || {};
      const currentIsolation = state.runtimeLimits?.limits?.code_task_isolation || {};
      const currentConcurrency = currentIsolation.concurrency || {};
      state.runtimeLimits = await api('/runtime-limits', {
        method: 'PUT',
        body: JSON.stringify({
          agent_backend_timeout_seconds: agentBackendTimeout,
          task_graph_activity_timeout_seconds: taskGraphTimeout,
          work_item_planning: {
            ...currentPlanning,
            total_timeout_seconds: planningTotalTimeout,
            complexity_judge_timeout_seconds: planningComplexityTimeout,
            plan_generator_timeout_seconds: planningGeneratorTimeout,
            invalid_output_repair_timeout_seconds: planningRepairTimeout,
            terminate_grace_seconds: planningTerminateGrace,
            kill_grace_seconds: planningKillGrace,
            pipe_drain_grace_seconds: planningPipeDrainGrace,
            max_invalid_output_repairs: planningMaxRepairs,
          },
          task_execution: {
            ...currentTaskExecution,
            concurrency: {
              ...currentTaskExecutionConcurrency,
              max_running_tasks_per_project: maxRunningTasksPerProject,
              max_running_tasks_per_work_item: maxRunningTasksPerWorkItem,
              max_code_tasks_per_project: maxCodeTasks,
              max_doc_test_tasks_per_project: maxDocTestTasks,
            },
            auto_execution: {
              ...(currentTaskExecution.auto_execution || {}),
              enabled: autoExecutionEnabled,
              scope: autoExecutionScope,
            },
          },
          code_task_isolation: {
            ...currentIsolation,
            concurrency: {
              ...currentConcurrency,
              max_code_tasks_per_project: maxCodeTasks,
              max_doc_test_tasks_per_project: maxDocTestTasks,
            },
          },
        }),
      });
      renderRuntimeLimits();
      showMessage('Runtime limits 已保存。', 'ok');
    }

    function humanGatePolicyModeLabel(mode, scope = 'planning') {
      const labels = scope === 'task_workflow'
        ? {
            always_skip: '自动通过 Task workflow Human Gates',
            policy_based: '按 gate type / 风险策略判断',
            always_require: '所有 Task workflow Human Gates 都需要人工审批',
          }
        : {
            always_skip: '全局跳过 WorkItem planning Human Gates',
            policy_based: '按风险策略判断',
            always_require: '所有 WorkItem Plan 都需要 planning Human Gates',
          };
      return labels[mode] || mode || '-';
    }

    function defaultTaskWorkflowGateTypes() {
      return {
        requirement_confirmation: 'always_skip',
        requirement_analysis_review: 'always_skip',
        diff_review: 'always_require',
        patch_review: 'always_require',
      };
    }

    function humanGatePolicyResultHtml(result) {
      if (!result) return '<p class="muted">加载后可保存 Human Gate 策略。</p>';
      const errors = result.errors || [];
      if (errors.length) {
        return `
          <div class="message bad">Human Gate policy 配置无效，运行时将使用默认值。</div>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        `;
      }
      const planningMode = result.config?.work_item_planning?.human_gate_mode || 'policy_based';
      const taskWorkflowMode = result.config?.task_workflow?.human_gate_mode || 'policy_based';
      return `
        <div class="message ok">Human Gate policy 配置有效</div>
        <p class="muted">Planning：${escapeHtml(planningMode)} · ${escapeHtml(humanGatePolicyModeLabel(planningMode))}</p>
        <p class="muted">Task workflow：${escapeHtml(taskWorkflowMode)} · ${escapeHtml(humanGatePolicyModeLabel(taskWorkflowMode, 'task_workflow'))}</p>
      `;
    }

    function renderHumanGatePolicy() {
      const data = state.humanGatePolicy;
      const mode = data?.config?.work_item_planning?.human_gate_mode || 'policy_based';
      const taskWorkflow = data?.config?.task_workflow || {};
      const taskWorkflowMode = taskWorkflow.human_gate_mode || 'policy_based';
      const gateTypes = taskWorkflow.gate_types || defaultTaskWorkflowGateTypes();
      document.querySelector('#human-gate-policy-path').textContent = data?.path || '-';
      document.querySelector('#human-gate-policy-status').textContent = data
        ? (data.exists ? '已保存' : '使用默认值')
        : '未加载';
      document.querySelector('#human-gate-policy-status').className = `badge ${data?.errors?.length ? 'bad' : 'primary-soft'}`;
      document.querySelector('#planning-human-gate-mode').value = mode;
      document.querySelector('#task-workflow-human-gate-mode').value = taskWorkflowMode;
      document.querySelector('#task-workflow-auto-decided-by').value = taskWorkflow.auto_decided_by || 'human_gate_policy';
      document.querySelector('#task-workflow-auto-decision-reason').value = taskWorkflow.auto_decision_reason || 'Skipped by Human Gate policy.';
      document.querySelector('#task-workflow-gate-types').value = JSON.stringify(gateTypes, null, 2);
      document.querySelector('#human-gate-policy-result').innerHTML = humanGatePolicyResultHtml(data);
    }

    async function loadHumanGatePolicy() {
      document.querySelector('#human-gate-policy-result').innerHTML = '<p class="muted">正在加载 Human Gate policy...</p>';
      state.humanGatePolicy = await api('/human-gate-policy');
      renderHumanGatePolicy();
      renderWorkItemApprovals();
    }

    async function saveHumanGatePolicy() {
      const mode = document.querySelector('#planning-human-gate-mode').value || 'policy_based';
      const taskWorkflowMode = document.querySelector('#task-workflow-human-gate-mode').value || 'policy_based';
      const autoDecidedBy = document.querySelector('#task-workflow-auto-decided-by').value.trim() || 'human_gate_policy';
      const autoDecisionReason = document.querySelector('#task-workflow-auto-decision-reason').value.trim() || 'Skipped by Human Gate policy.';
      let gateTypes = defaultTaskWorkflowGateTypes();
      try {
        gateTypes = JSON.parse(document.querySelector('#task-workflow-gate-types').value || '{}');
      } catch (error) {
        showMessage(`Gate type overrides JSON 无效：${error.message}`, 'bad');
        return;
      }
      state.humanGatePolicy = await api('/human-gate-policy', {
        method: 'PUT',
        body: JSON.stringify({
          work_item_planning: { human_gate_mode: mode },
          task_workflow: {
            human_gate_mode: taskWorkflowMode,
            auto_decided_by: autoDecidedBy,
            auto_decision_reason: autoDecisionReason,
            gate_types: gateTypes,
          },
        }),
      });
      renderHumanGatePolicy();
      renderWorkItemApprovals();
      showMessage('Human Gate policy 已保存。', 'ok');
    }

    function backendProfilesResultHtml(result) {
      if (!result) return '<p class="muted">加载后可校验或保存配置。</p>';
      const errors = result.errors || [];
      if (errors.length) {
        return `
          <div class="message bad">Backend profiles 配置无效</div>
          <ul>${errors.map((error) => `<li>${escapeHtml(error)}</li>`).join('')}</ul>
        `;
      }
      const profileNames = Object.keys(result.profiles || {});
      return `
        <div class="message ok">Backend profiles 配置有效</div>
        <p class="muted">Profiles: ${escapeHtml(profileNames.join(', ') || '无')}</p>
      `;
    }

    function renderBackendProfiles() {
      const data = state.backendProfiles;
      document.querySelector('#backend-profiles-path').textContent = data?.path || '-';
      document.querySelector('#backend-profiles-status').textContent = data
        ? (data.exists ? '已保存' : '使用默认模板')
        : '未加载';
      document.querySelector('#backend-profiles-status').className = `badge ${data?.errors?.length ? 'bad' : 'primary-soft'}`;
      document.querySelector('#backend-profiles-text').value = data?.yaml_text || '';
      document.querySelector('#backend-profiles-result').innerHTML = backendProfilesResultHtml(data);
    }

    async function loadBackendProfiles() {
      document.querySelector('#backend-profiles-result').innerHTML = '<p class="muted">正在加载 backend profiles...</p>';
      state.backendProfiles = await api('/backend-profiles');
      renderBackendProfiles();
    }

    async function validateBackendProfiles() {
      const yamlText = document.querySelector('#backend-profiles-text').value;
      const result = await api('/backend-profiles/validate', {
        method: 'POST',
        body: JSON.stringify({ yaml_text: yamlText }),
      });
      state.backendProfiles = {
        ...(state.backendProfiles || {}),
        yaml_text: yamlText,
        profiles: result.profiles || {},
        errors: result.errors || [],
      };
      renderBackendProfiles();
      showMessage(result.valid ? 'Backend profiles 校验通过。' : 'Backend profiles 校验失败。', result.valid ? 'ok' : 'bad');
    }

    async function saveBackendProfiles() {
      const yamlText = document.querySelector('#backend-profiles-text').value;
      state.backendProfiles = await api('/backend-profiles', {
        method: 'PUT',
        body: JSON.stringify({ yaml_text: yamlText }),
      });
      renderBackendProfiles();
      showMessage('Backend profiles 已保存。', 'ok');
    }

    function renderSummary() {
      const counts = Object.fromEntries(
        STATUSES.map((status) => [status, state.tasksByStatus[status].length])
      );
      const total = allTasks().length;
      const blocked = (counts.BLOCKED_BY_RESOURCE_LOCK || 0) + (counts.NEEDS_HUMAN || 0) + (counts.RETRY_LATER || 0);
      const items = [
        ['Total', total, '全部任务'],
        ['Created', counts.CREATED || 0, '尚未启动'],
        ['In progress', (counts.QUEUED || 0) + (counts.RUNNING || 0), '排队或运行中'],
        ['Blocked / retry', blocked, '资源锁、人工或稍后重试'],
        ['Succeeded', counts.SUCCEEDED || 0, '已完成'],
        ['Failed', counts.FAILED || 0, '失败'],
      ];
      document.querySelector('#summary-panel').innerHTML = items.map(([label, value, note]) => `
        <article class="panel summary-card">
          <span class="muted">${escapeHtml(label)}</span>
          <strong>${escapeHtml(value)}</strong>
          <small class="muted">${escapeHtml(note)}</small>
        </article>
      `).join('');
    }

    function renderTaskBoardViewToggle() {
      const views = [
        ['status', '按状态'],
        ['workItem', '按 WorkItem'],
      ];
      document.querySelector('#task-view-toggle').innerHTML = `
        <span class="muted">任务视图</span>
        ${views.map(([view, label]) => `
          <button type="button" class="filter-button ${state.taskBoardView === view ? 'active' : ''}"
            data-task-board-view="${escapeHtml(view)}">
            ${escapeHtml(label)}
          </button>
        `).join('')}
      `;
      document.querySelectorAll('[data-task-board-view]').forEach((button) => {
        button.addEventListener('click', () => {
          state.taskBoardView = button.dataset.taskBoardView || 'status';
          localStorage.setItem('taskBoardView', state.taskBoardView);
          renderTaskBoardViewToggle();
          renderBoard();
        });
      });
    }

    function renderFilters() {
      document.querySelector('#status-filter').innerHTML = FILTERS.map((filter) => {
        const active = filter.key === state.selectedFilter ? 'active' : '';
        const title = filter.note || filter.statuses.join(', ');
        return `
          <button type="button" class="filter-button ${active}"
            data-filter="${escapeHtml(filter.key)}"
            title="${escapeHtml(title)}">
            ${escapeHtml(filter.label)}
          </button>
        `;
      }).join('');
      document.querySelectorAll('[data-filter]').forEach((button) => {
        button.addEventListener('click', () => {
          state.selectedFilter = button.dataset.filter || 'ALL';
          renderFilters();
          renderBoard();
        });
      });
      renderTaskWorkItemFilter();
    }

    function taskWorkItemFilterOptions() {
      return [
        '<option value="ALL">全部 WorkItems</option>',
        ...state.workItems.map((item) => {
          const selected = item.id === state.selectedTaskWorkItemId ? 'selected' : '';
          return `<option value="${escapeHtml(item.id)}" ${selected}>${escapeHtml(item.title)} · ${escapeHtml(shortId(item.id))}</option>`;
        }),
      ].join('');
    }

    function renderTaskWorkItemFilter() {
      const select = document.querySelector('#task-work-item-filter');
      if (!select) return;
      if (state.selectedTaskWorkItemId !== 'ALL' && !state.workItems.some((item) => item.id === state.selectedTaskWorkItemId)) {
        state.selectedTaskWorkItemId = 'ALL';
      }
      select.innerHTML = taskWorkItemFilterOptions();
      select.disabled = !state.workItems.length;
      select.value = state.selectedTaskWorkItemId;
      select.onchange = async () => {
        state.selectedTaskWorkItemId = select.value || 'ALL';
        state.selectedTaskIds.clear();
        await loadBoard();
      };
    }

    function executionWaitingCategory(reason) {
      const text = String(reason || '').toLowerCase();
      if (!text) return 'scheduled';
      if (text === 'unsatisfied_dependency') return 'dependencies';
      if (text === 'upstream_integration_pending' || text === 'batch_integration_required') return 'dependencies';
      if (text.includes('human_gate') || text.includes('approval')) return 'human';
      if (text.includes('resource_lock') || text.includes('resource_conflict')) return 'resource';
      if (text.includes('capacity') || text === 'parallelism_limit_reached') return 'capacity';
      return 'other';
    }

    function executionWaitingLabel(reason) {
      const text = String(reason || '').toLowerCase();
      if (text === 'upstream_integration_pending') return '等待集成基线';
      if (text === 'batch_integration_required') return '等待批次集成';
      const category = executionWaitingCategory(reason);
      if (category === 'dependencies') return '等待依赖';
      if (category === 'human') return '等待 human gate';
      if (category === 'resource') return '等待资源锁';
      if (category === 'capacity') return '等待并发槽位';
      if (category === 'scheduled') return '等待调度';
      return materializedStartReasonLabel(reason);
    }

    function executionTaskIdList(value) {
      return Array.isArray(value) ? value.filter(Boolean) : [];
    }

    function executionRunTaskState(taskId) {
      const execution = state.selectedWorkItemExecutionRun;
      if (!execution || !taskId) return null;
      const selectedTaskIds = new Set(executionTaskIdList(execution.selectedTaskIds || execution.selected_task_ids));
      if (!selectedTaskIds.has(taskId)) return null;
      const blockedDetails = executionTaskIdList(execution.blockedTaskDetails || execution.blocked_task_details);
      const blocked = blockedDetails.find((item) => (item.taskId || item.task_id) === taskId) || null;
      return {
        included: true,
        executionRunId: execution.executionRunId || execution.execution_run_id || execution.workflowId || execution.workflow_id || null,
        status: execution.status || null,
        blocked,
        blockedReason: blocked?.reason || null,
      };
    }

    function renderTaskParallelStatus(task) {
      const parallelStatus = task.parallelStatus || task.parallel_status;
      if (!parallelStatus) return '';
      const packageText = parallelStatus.packageTitle || parallelStatus.workPackageId || 'WorkPackage';
      const laneText = parallelStatus.parallelGroup || 'ungrouped';
      const laneSize = parallelStatus.laneSize || 1;
      const includedInExecution = Boolean(parallelStatus.includedInExecution || parallelStatus.included_in_execution);
      const blockedReason = parallelStatus.blockedReason || parallelStatus.blocked_reason || null;
      const executionRunId = parallelStatus.executionRunId || parallelStatus.execution_run_id || null;
      const executionBadges = includedInExecution ? `
            <span class="badge primary-soft">已纳入执行</span>
            <span class="badge ${blockedReason ? 'warn' : 'neutral'}">${escapeHtml(blockedReason ? executionWaitingLabel(blockedReason) : (parallelStatus.ready ? 'Ready 可启动' : '等待调度'))}</span>` : '';
      const executionLine = includedInExecution && executionRunId
        ? ` · execution ${escapeHtml(shortId(executionRunId))}`
        : '';
      return `
        <div class="task-parallel-meta" title="同一 Wave/Lane 仅表示候选并行分组；实际启动仍受依赖、human gate、资源锁和最大并行数限制。">
          <div class="task-parallel-badges">
            ${parallelStatus.waveId ? `<span class="badge neutral">Wave ${escapeHtml(parallelStatus.waveId)}</span>` : ''}
            <span class="badge neutral">Group ${escapeHtml(laneText)}</span>
            ${parallelStatus.role ? `<span class="badge neutral">role ${escapeHtml(parallelStatus.role)}</span>` : ''}
            ${parallelStatus.isParallelCandidate ? '<span class="badge ok">parallel candidate</span>' : ''}
            ${executionBadges}
          </div>
          <small class="muted task-parallel-line">${escapeHtml(packageText)}${laneSize > 1 ? ` · lane ${escapeHtml(laneSize)} tasks` : ''}${executionLine}</small>
        </div>
      `;
    }

    function isTaskBatchStartable(task) {
      return task.status === 'CREATED' && !task.workflow_id;
    }

    function isTaskDeletable(task) {
      return task.status === 'CREATED' && !task.workflow_id && !task.workflow_run_id;
    }

    function taskCard(task) {
      const selected = task.id === state.selectedTaskId ? 'selected' : '';
      const runtimeText = task.workflow_id ? 'Temporal 已创建' : '尚未启动';
      const definitionText = task.workflow_definition_id
        ? `${task.workflow_definition_id}@${task.workflow_definition_version}`
        : '默认 Workflow';
      const canBatchStart = isTaskBatchStartable(task);
      const canDelete = isTaskDeletable(task);
      const canBatchSelect = canBatchStart || canDelete;
      const checked = state.selectedTaskIds.has(task.id) ? 'checked' : '';
      const selectControl = canBatchSelect
        ? `<label class="task-select-control" title="选择用于批量启动或删除" data-task-select-wrapper>
             <input type="checkbox" data-task-select data-task-select-id="${escapeHtml(task.id)}" ${checked} />
             <span class="sr-only">选择任务</span>
           </label>`
        : '';
      const deleteControl = canDelete
        ? `<button type="button" class="secondary danger" data-task-delete data-task-delete-id="${escapeHtml(task.id)}" title="删除任务">删除</button>`
        : '';
      return `
        <article class="task-card ${selected}" data-task-id="${escapeHtml(task.id)}" role="button" tabindex="0">
          <div class="task-card-head">
            <div class="task-card-head-main">
              ${selectControl}
              <strong title="${escapeHtml(task.title)}">${escapeHtml(task.title)}</strong>
            </div>
            <div class="row">
              ${deleteControl}
              <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status)}</span>
            </div>
          </div>
          <div class="task-meta">
            <small class="muted task-meta-line"><span>更新</span><span>${escapeHtml(task.updated_at)}</span></small>
            <small class="muted task-meta-line"><span>Workflow</span><span>${escapeHtml(definitionText)}</span></small>
            <small class="muted task-meta-line"><span>${escapeHtml(runtimeText)}</span><span>${escapeHtml(task.id.slice(0, 8))}</span></small>
          </div>
          ${renderTaskParallelStatus(task)}
        </article>
      `;
    }

    function statusGroupByKey(key) {
      return FILTERS.find((filter) => filter.key === key) || FILTERS[0];
    }

    function selectedStatusFilter() {
      return statusGroupByKey(state.selectedFilter).statuses;
    }

    function tasksForStatusGroup(group) {
      return group.statuses.flatMap((status) => state.tasksByStatus[status] || []);
    }

    function renderLaneStatusBreakdown(counts, statuses) {
      const badges = statuses.filter((status) => counts[status]).map((status) => `
        <span class="badge ${badgeClass(status)}">${escapeHtml(status)} ${escapeHtml(counts[status])}</span>
      `).join('');
      return badges ? `<div class="lane-status-breakdown">${badges}</div>` : '';
    }

    function renderStatusGroupLane(group) {
      const visible = state.selectedFilter === 'ALL' || state.selectedFilter === group.key;
      if (!visible) return '';
      const tasks = tasksForStatusGroup(group);
      const counts = statusCountsForTasks(tasks);
      const empty = `<p class="muted">暂无 ${escapeHtml(group.label)} 任务。</p>`;
      const content = tasks.length ? tasks.map(taskCard).join('') : empty;
      return `
        <section class="lane" aria-label="${escapeHtml(group.label)} tasks">
          <div class="row lane-header">
            <div class="lane-title">
              <h3>${escapeHtml(group.label)}</h3>
              <small class="muted">${escapeHtml(group.note)}</small>
            </div>
            <span class="badge ${badgeClass(group.statuses[0])}">${tasks.length}</span>
          </div>
          ${renderLaneStatusBreakdown(counts, group.statuses)}
          <div class="task-stack">
            ${content}
          </div>
        </section>
      `;
    }

    function taskParallelStatus(task) {
      return task.parallelStatus || task.parallel_status || null;
    }

    function taskWorkItemId(task) {
      const memberships = task.workItems || task.work_items || [];
      const firstMembership = Array.isArray(memberships) ? memberships[0] : null;
      const membershipWorkItem = firstMembership?.work_item || firstMembership?.workItem || null;
      const membershipLink = firstMembership?.link || null;
      const parallelStatus = taskParallelStatus(task);
      return membershipWorkItem?.id
        || membershipLink?.work_item_id
        || membershipLink?.workItemId
        || firstMembership?.work_item_id
        || firstMembership?.workItemId
        || parallelStatus?.workItemId
        || parallelStatus?.work_item_id
        || null;
    }

    function taskPlanId(task) {
      const memberships = task.workItems || task.work_items || [];
      const firstMembership = Array.isArray(memberships) ? memberships[0] : null;
      const membershipLink = firstMembership?.link || null;
      const parallelStatus = taskParallelStatus(task);
      return parallelStatus?.planId
        || parallelStatus?.plan_id
        || membershipLink?.plan_id
        || membershipLink?.planId
        || firstMembership?.plan_id
        || firstMembership?.planId
        || null;
    }

    function workItemLookup() {
      return new Map(state.workItems.map((item) => [item.id, item]));
    }

    function statusCountsForTasks(tasks) {
      return tasks.reduce((counts, task) => {
        counts[task.status] = (counts[task.status] || 0) + 1;
        return counts;
      }, {});
    }

    function taskStatusPriority(status) {
      const order = STATUSES;
      const index = order.indexOf(status);
      return index === -1 ? order.length : index;
    }

    function visibleTasksForBoard() {
      const statuses = selectedStatusFilter();
      return allTasks().filter((task) => statuses.includes(task.status));
    }

    function groupTasksByWorkItem(tasks = visibleTasksForBoard()) {
      const lookup = workItemLookup();
      const groupsById = new Map();
      const standaloneTasks = [];
      tasks.forEach((task) => {
        const workItemId = taskWorkItemId(task);
        if (!workItemId) {
          standaloneTasks.push(task);
          return;
        }
        if (!groupsById.has(workItemId)) {
          groupsById.set(workItemId, {
            id: workItemId,
            workItem: lookup.get(workItemId) || null,
            tasks: [],
            countsByStatus: {},
            isStandalone: false,
          });
        }
        groupsById.get(workItemId).tasks.push(task);
      });
      const sortTasks = (items) => [...items].sort((left, right) => {
        const statusDelta = taskStatusPriority(left.status) - taskStatusPriority(right.status);
        if (statusDelta !== 0) return statusDelta;
        return String(right.updated_at || '').localeCompare(String(left.updated_at || ''));
      });
      const groups = Array.from(groupsById.values()).map((group) => ({
        ...group,
        tasks: sortTasks(group.tasks),
        countsByStatus: statusCountsForTasks(group.tasks),
      })).sort((left, right) => {
        const leftKnown = left.workItem ? 0 : 1;
        const rightKnown = right.workItem ? 0 : 1;
        if (leftKnown !== rightKnown) return leftKnown - rightKnown;
        const leftTime = left.workItem?.updated_at || left.workItem?.created_at || '';
        const rightTime = right.workItem?.updated_at || right.workItem?.created_at || '';
        const timeDelta = String(rightTime).localeCompare(String(leftTime));
        if (timeDelta !== 0) return timeDelta;
        return String(left.workItem?.title || left.id).localeCompare(String(right.workItem?.title || right.id));
      });
      if (standaloneTasks.length) {
        groups.push({
          id: 'standalone',
          workItem: null,
          tasks: sortTasks(standaloneTasks),
          countsByStatus: statusCountsForTasks(standaloneTasks),
          isStandalone: true,
        });
      }
      return groups;
    }

    function renderWorkItemTaskGroupCounts(group) {
      const statuses = STATUSES;
      return `
        <span class="badge primary-soft">${escapeHtml(group.tasks.length)} tasks</span>
        ${statuses.filter((status) => group.countsByStatus[status]).map((status) => `
          <span class="badge ${badgeClass(status)}">${escapeHtml(status)} ${escapeHtml(group.countsByStatus[status])}</span>
        `).join('')}
      `;
    }

    function renderWorkItemGroupedBoard() {
      const groups = groupTasksByWorkItem();
      if (!groups.length) return '<p class="muted">当前筛选条件下暂无任务。</p>';
      return groups.map((group) => {
        const workItem = group.workItem;
        const currentPlanId = workItem?.current_plan_id || workItem?.list_summary?.current_plan?.id || null;
        const title = group.isStandalone
          ? '独立任务 / 未关联 WorkItem'
          : (workItem?.title || `WorkItem ${shortId(group.id)}`);
        const subtitle = group.isStandalone
          ? '没有关联 WorkItem 的任务'
          : `${shortId(group.id)}${currentPlanId ? ` · Plan ${shortId(currentPlanId)}` : ''}`;
        const linkHtml = group.isStandalone ? '' : `
          <a class="secondary-link" href="${escapeHtml(workItemRouteHash(group.id, 'tasks'))}">查看 WorkItem</a>
        `;
        return `
          <section class="work-item-task-group ${group.isStandalone ? 'work-item-task-group--standalone' : ''}">
            <div class="work-item-task-group-header">
              <div class="work-item-task-group-title">
                <div class="row">
                  <h3>${escapeHtml(title)}</h3>
                  ${workItem?.status ? `<span class="badge ${badgeClass(workItem.status)}">${escapeHtml(workItem.status)}</span>` : ''}
                </div>
                <div class="work-item-task-group-meta">
                  <span class="muted">${escapeHtml(subtitle)}</span>
                  ${linkHtml}
                </div>
              </div>
              <div class="work-item-task-group-counts">
                ${renderWorkItemTaskGroupCounts(group)}
              </div>
            </div>
            <div class="work-item-task-group-body">
              ${group.tasks.map(taskCard).join('')}
            </div>
          </section>
        `;
      }).join('');
    }

    function visibleCreatedTaskIds() {
      if (!selectedStatusFilter().includes('CREATED')) return [];
      return (state.tasksByStatus.CREATED || []).filter(isTaskBatchStartable).map((task) => task.id);
    }

    function selectedTaskObjects() {
      const selectedIds = new Set(state.selectedTaskIds);
      return allTasks().filter((task) => selectedIds.has(task.id));
    }

    function currentWorkItemDagCreatedTaskIds() {
      if (!state.selectedTaskWorkItemId || state.selectedTaskWorkItemId === 'ALL') return [];
      const candidates = allTasks().filter((task) => (
        isTaskBatchStartable(task)
        && taskWorkItemId(task) === state.selectedTaskWorkItemId
        && taskPlanId(task)
      ));
      const planIds = [...new Set(candidates.map(taskPlanId))];
      if (planIds.length !== 1) return [];
      return candidates.map((task) => task.id);
    }

    function selectedDagExecutionContext() {
      const tasks = selectedTaskObjects();
      if (!tasks.length) {
        return { ok: false, message: '请先选择要作为 DAG 执行的 CREATED 任务。' };
      }
      if (state.selectedTaskIds.size !== tasks.length) {
        return { ok: false, message: '部分所选任务不在当前看板数据中，请刷新后重试。' };
      }
      const notStartable = tasks.filter((task) => !isTaskBatchStartable(task));
      if (notStartable.length) {
        return { ok: false, message: '只能选择尚未启动的 CREATED 任务作为 DAG 执行。' };
      }
      const contexts = tasks.map((task) => ({
        task,
        taskId: task.id,
        workItemId: taskWorkItemId(task),
        planId: taskPlanId(task),
      }));
      if (contexts.some((item) => !item.workItemId || !item.planId)) {
        return { ok: false, message: '所选任务中包含非物化 WorkItem Plan 任务，无法作为 DAG 执行启动。' };
      }
      const workItemIds = [...new Set(contexts.map((item) => item.workItemId))];
      const planIds = [...new Set(contexts.map((item) => item.planId))];
      if (workItemIds.length !== 1 || planIds.length !== 1) {
        return { ok: false, message: '请只选择同一个已物化 WorkItem Plan 下的 CREATED 任务后再按 DAG 启动。' };
      }
      return {
        ok: true,
        workItemId: workItemIds[0],
        planId: planIds[0],
        taskIds: contexts.map((item) => item.taskId),
        workItem: state.workItems.find((item) => item.id === workItemIds[0]) || null,
      };
    }

    function pruneSelectedTaskIds() {
      const selectableIds = new Set(
        (state.tasksByStatus.CREATED || [])
          .filter((task) => isTaskBatchStartable(task) || isTaskDeletable(task))
          .map((task) => task.id)
      );
      Array.from(state.selectedTaskIds).forEach((taskId) => {
        if (!selectableIds.has(taskId)) state.selectedTaskIds.delete(taskId);
      });
    }

    function renderTaskBatchBar() {
      const selectedCount = state.selectedTaskIds.size;
      const batchBusy = state.batchStarting || state.batchDeleting;
      const label = document.querySelector('#task-batch-selection-label');
      if (label) label.textContent = `已选择 ${selectedCount} 个 CREATED 任务`;
      const startButton = document.querySelector('#batch-start-selected-tasks');
      const dagStartButton = document.querySelector('#batch-start-selected-tasks-as-dag');
      const deleteButton = document.querySelector('#batch-delete-selected-tasks');
      const clearButton = document.querySelector('#clear-selected-tasks');
      const selectVisibleButton = document.querySelector('#select-visible-created-tasks');
      const selectWorkItemDagButton = document.querySelector('#select-current-work-item-dag-tasks');
      const dagContext = selectedCount ? selectedDagExecutionContext() : { ok: false, message: '请选择同一个已物化 WorkItem Plan 下的 CREATED 任务' };
      if (startButton) startButton.disabled = selectedCount === 0 || batchBusy;
      if (dagStartButton) {
        dagStartButton.disabled = selectedCount === 0 || batchBusy || !dagContext.ok;
        dagStartButton.title = dagContext.ok ? '将所选任务作为同一个 WorkItem Plan 的 DAG execution run 启动' : dagContext.message;
      }
      if (deleteButton) deleteButton.disabled = selectedCount === 0 || batchBusy;
      if (clearButton) clearButton.disabled = selectedCount === 0 || batchBusy;
      if (selectVisibleButton) selectVisibleButton.disabled = batchBusy || visibleCreatedTaskIds().length === 0;
      if (selectWorkItemDagButton) {
        selectWorkItemDagButton.disabled = batchBusy || currentWorkItemDagCreatedTaskIds().length === 0;
      }
    }

    function renderBoard() {
      pruneSelectedTaskIds();
      const board = document.querySelector('#task-board');
      const groupedView = state.taskBoardView === 'workItem';
      board.className = groupedView ? 'task-board task-board--work-items' : 'task-board';
      board.innerHTML = groupedView ? renderWorkItemGroupedBoard() : TASK_STATUS_GROUPS.map(renderStatusGroupLane).join('');
      document.querySelectorAll('[data-task-id]').forEach((item) => {
        item.addEventListener('click', () => selectTask(item.dataset.taskId));
        item.addEventListener('keydown', (event) => {
          if (!['Enter', ' '].includes(event.key)) return;
          event.preventDefault();
          selectTask(item.dataset.taskId);
        });
      });
      document.querySelectorAll('[data-task-select]').forEach((input) => {
        input.addEventListener('click', (event) => event.stopPropagation());
        input.addEventListener('change', (event) => {
          event.stopPropagation();
          toggleTaskSelection(input.dataset.taskSelectId, input.checked);
        });
      });
      document.querySelectorAll('[data-task-delete]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          deleteTaskById(button.dataset.taskDeleteId);
        });
      });
      renderTaskBatchBar();
    }

    async function loadBoard() {
      if (!state.selectedProjectId) {
        state.tasksByStatus = Object.fromEntries(STATUSES.map((status) => [status, []]));
        state.workItems = [];
        state.selectedTaskWorkItemId = 'ALL';
        state.selectedTaskIds.clear();
        renderSummary();
        renderTaskBoardViewToggle();
        renderFilters();
        renderBoard();
        document.querySelector('#last-refresh').textContent = '请先创建或选择项目';
        return;
      }
      state.workItems = await fetchWorkItemSummariesForSelectedProject();
      if (state.selectedTaskWorkItemId !== 'ALL' && !state.workItems.some((item) => item.id === state.selectedTaskWorkItemId)) {
        state.selectedTaskWorkItemId = 'ALL';
      }
      const entries = await Promise.all(STATUSES.map(async (status) => {
        let path = `/projects/${state.selectedProjectId}/tasks?status=${encodeURIComponent(status)}&limit=200`;
        if (state.selectedTaskWorkItemId !== 'ALL') {
          path += `&work_item_id=${encodeURIComponent(state.selectedTaskWorkItemId)}`;
        }
        const tasks = await api(path);
        return [status, tasks];
      }));
      state.tasksByStatus = Object.fromEntries(entries);
      renderSummary();
      renderTaskBoardViewToggle();
      renderFilters();
      renderBoard();
      const refreshTime = new Date().toLocaleTimeString();
      document.querySelector('#last-refresh').textContent = `刷新于 ${refreshTime}`;
    }

    function shortId(value) {
      const text = String(value || '');
      return text.length > 12 ? `${text.slice(0, 8)}…${text.slice(-4)}` : text;
    }

    function workItemPlanState(item) {
      return item?.current_plan_id ? 'WITH_PLAN' : 'NO_PLAN';
    }

    function workItemSearchText(item) {
      return [item.title, item.description, item.id, item.status, item.current_plan_id]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
    }

    function filteredWorkItems() {
      const search = state.workItemSearch.trim().toLowerCase();
      return state.workItems.filter((item) => {
        if (state.workItemStatusFilter !== 'ALL' && item.status !== state.workItemStatusFilter) return false;
        if (state.workItemPlanFilter !== 'ALL' && workItemPlanState(item) !== state.workItemPlanFilter) return false;
        return !search || workItemSearchText(item).includes(search);
      });
    }

    function workItemStatusOptions() {
      return [...new Set(state.workItems.map((item) => item.status).filter(Boolean))].sort();
    }

    function workItemListSummary(item) {
      return item?.list_summary || null;
    }

    function workItemProgress(item) {
      return workItemListSummary(item)?.progress || null;
    }

    function isWorkItemDone(item) {
      const progress = workItemProgress(item);
      if (progress && progress.total_steps > 0 && progress.completed_steps >= progress.total_steps) return true;
      return ['approved', 'materialized', 'completed', 'COMPLETED'].includes(item.status);
    }

    function isWorkItemFailed(item) {
      const progress = workItemProgress(item);
      if (progress && (progress.failed_steps || 0) > 0) return true;
      return ['failed', 'FAILED', 'rejected', 'REJECTED', 'partially_failed'].includes(item.status);
    }

    function workItemSummaryCounts() {
      const total = state.workItems.length;
      const withPlan = state.workItems.filter((item) => workItemPlanState(item) === 'WITH_PLAN').length;
      const done = state.workItems.filter(isWorkItemDone).length;
      const failed = state.workItems.filter(isWorkItemFailed).length;
      const blocked = state.workItems.filter((item) => (workItemProgress(item)?.blocked_steps || 0) > 0).length;
      return {
        total,
        withPlan,
        noPlan: total - withPlan,
        active: Math.max(total - done - failed, 0),
        done,
        blocked,
      };
    }

    function selectedWorkItem() {
      return state.workItems.find((item) => item.id === state.selectedWorkItemId) || null;
    }

    function isWorkItemDeletable(workItem) {
      if (!workItem) return false;
      return !['materializing', 'running', 'waiting'].includes(String(workItem.status || '').toLowerCase());
    }

    function pruneSelectedWorkItemIds() {
      const selectableIds = new Set(state.workItems.filter(isWorkItemDeletable).map((item) => item.id));
      Array.from(state.selectedWorkItemIds).forEach((workItemId) => {
        if (!selectableIds.has(workItemId)) state.selectedWorkItemIds.delete(workItemId);
      });
    }

    function renderWorkItemBatchBar() {
      const selectedCount = state.selectedWorkItemIds.size;
      if (!selectedCount) return '';
      return `
        <div class="task-batch-bar work-item-batch-bar">
          <span class="muted">已选择 ${escapeHtml(selectedCount)} 个可删除 WorkItem</span>
          <div class="task-batch-actions">
            <button type="button" class="secondary danger" data-work-item-batch-delete ${state.workItemBatchDeleting ? 'disabled' : ''}>删除选中</button>
            <button type="button" class="secondary" data-work-item-clear-selection ${state.workItemBatchDeleting ? 'disabled' : ''}>取消选择</button>
          </div>
        </div>
      `;
    }

    function selectedWorkItemPlanId() {
      return state.selectedWorkItemPlanDetail?.plan?.id
        || state.selectedWorkItemOverview?.current_plan?.id
        || selectedWorkItem()?.current_plan_id
        || null;
    }

    function workItemBasePath() {
      if (!state.selectedProjectId || !state.selectedWorkItemId) return null;
      return `/projects/${state.selectedProjectId}/work-items/${encodeURIComponent(state.selectedWorkItemId)}`;
    }

    function workItemMaterializationMode() {
      const value = document.querySelector('#work-item-materialization-mode')?.value || state.selectedWorkItemMaterializationMode || 'multi_task';
      return MATERIALIZATION_MODES.includes(value) ? value : 'multi_task';
    }

    function rememberWorkItemMaterializationMode(mode) {
      state.selectedWorkItemMaterializationMode = MATERIALIZATION_MODES.includes(mode) ? mode : 'multi_task';
    }

    function workItemParallelizationMode() {
      const value = document.querySelector('#work-item-parallelization-mode')?.value || state.selectedWorkItemParallelizationMode || 'balanced';
      return PARALLELIZATION_MODES.includes(value) ? value : 'balanced';
    }

    function parallelizationModeLabel(mode) {
      const labels = {
        conservative: 'Conservative / 保守',
        balanced: 'Balanced / 均衡',
        maximize_safe: 'Maximize safe / 最大安全并行',
      };
      return labels[mode] || mode || 'balanced';
    }

    function parallelizationModeDescription(mode) {
      const descriptions = {
        conservative: '保留旧式严格依赖和优化前 waves，用于回退或排查。',
        balanced: '默认安全优化：typed deps、诊断和轻量 contract 转换。',
        maximize_safe: '尽可能增加安全并行度，同时继续遵守 hard deps、资源锁和 human gate。',
      };
      return descriptions[mode] || descriptions.balanced;
    }

    function rememberWorkItemParallelizationMode(mode) {
      state.selectedWorkItemParallelizationMode = PARALLELIZATION_MODES.includes(mode) ? mode : 'balanced';
      localStorage.setItem('workItemParallelizationMode', state.selectedWorkItemParallelizationMode);
    }

    function workItemMaterializationAutoStart() {
      return Boolean(document.querySelector('#work-item-materialization-auto-start')?.checked);
    }

    function workItemMaterializationMaxParallel() {
      const value = document.querySelector('#work-item-materialization-max-parallel')?.value;
      const parsed = Number.parseInt(value || '', 10);
      return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
    }

    function updateWorkItemMaterializationAutoStartFields() {
      const checkbox = document.querySelector('#work-item-materialization-auto-start');
      const maxParallel = document.querySelector('#work-item-materialization-max-parallel');
      if (!checkbox || !maxParallel) return;
      maxParallel.disabled = checkbox.disabled || !checkbox.checked;
    }

    function closePlanningEventSource() {
      if (state.planningEventSource) {
        state.planningEventSource.close();
        state.planningEventSource = null;
      }
    }

    function resetWorkItemPlanGenerationStream() {
      closePlanningEventSource();
      state.planningJob = null;
      state.planningEvents = [];
      state.planningStartedAt = null;
    }

    function closeTaskExecutionEventSource() {
      if (state.taskExecutionEventSource) {
        state.taskExecutionEventSource.close();
        state.taskExecutionEventSource = null;
      }
      state.taskExecutionConnectionState = 'closed';
    }

    function resetTaskExecutionStream() {
      closeTaskExecutionEventSource();
      state.taskExecutionEvents = [];
      state.taskExecutionLastEventId = null;
      state.taskExecutionConnectionState = 'closed';
      state.taskExecutionStreamTaskId = null;
      state.taskExecutionStartedAt = null;
      state.taskExecutionLastHeartbeatAt = null;
      state.taskExecutionRefreshPending = false;
      state.taskExecutionRefreshQueued = false;
    }

    function isTaskExecutionActive(status) {
      return ['QUEUED', 'RUNNING', 'WAITING_FOR_APPROVAL', 'NEEDS_HUMAN', 'BLOCKED_BY_RESOURCE_LOCK'].includes(status);
    }

    function isTaskExecutionTerminal(status) {
      return ['SUCCEEDED', 'FAILED', 'CANCELLED', 'DEAD_LETTER'].includes(status);
    }

    function renderSelectedTaskDetail() {
      if (!state.selectedTaskDetail) return;
      renderDetail(state.selectedTaskDetail, state.selectedTaskWorkflowDefinition || null);
    }

    function resetSelectedWorkItemPlanningState() {
      state.selectedWorkItemPlanDetail = null;
      state.selectedWorkItemApprovals = [];
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemReparallelizationPreview = null;
      state.selectedWorkItemAutoStartError = null;
      state.selectedWorkItemStructure = null;
      state.selectedWorkItemExecutionPlan = null;
      state.selectedWorkItemExecutionMap = null;
      state.selectedWorkItemExecutionRun = null;
      state.selectedWorkItemExecutionDetail = null;
      state.selectedWorkItemPatchQueue = null;
      state.selectedWorkItemIntegrationStatus = null;
      state.selectedWorkItemDeliveryReport = null;
      state.selectedWorkItemLatestPlanGenerationAttempt = null;
      state.workItemActionPending = false;
      resetWorkItemPlanGenerationStream();
    }

    async function optionalApi(path) {
      try {
        return await api(path);
      } catch (error) {
        if (error.status === 404) return null;
        throw error;
      }
    }

    function setWorkItemActionPending(isPending) {
      state.workItemActionPending = isPending;
      renderWorkItemActions();
      renderWorkItemPlanDetail();
      renderWorkItemApprovals();
      renderWorkItemMaterializedTasks();
      renderWorkItemIntegration();
    }

    function renderWorkItemPlanGenerationStream() {
      renderWorkItemActions();
    }

    function workItemPlanGenerationEventMessage(event) {
      return event?.message || event?.data?.message || event?.type || 'Plan 生成状态已更新。';
    }

    function workItemPlanGenerationElapsedLabel(event) {
      const elapsed = event?.data?.elapsed_seconds;
      if (Number.isFinite(elapsed)) return `已等待 ${elapsed} 秒`;
      if (event?.created_at) return formatDateTime(event.created_at);
      return '-';
    }

    async function refreshSelectedWorkItemPlanGenerationAttempt() {
      const base = workItemBasePath();
      if (!base) return;
      state.selectedWorkItemLatestPlanGenerationAttempt = await optionalApi(`${base}/plans/generation-attempts/latest`);
      renderWorkItemPlanGenerationStream();
    }

    function renderLatestWorkItemPlanGenerationFailure() {
      if (state.planningJob) return '';
      const attempt = state.selectedWorkItemLatestPlanGenerationAttempt;
      if (!attempt || attempt.status !== 'failed') return '';
      const error = attempt.error || {};
      const message = error.message || '未知错误';
      const stage = error.stage || '-';
      const retryable = error.retryable ? '可重试' : '不可自动判断';
      const completedAt = attempt.completed_at || attempt.completedAt || attempt.updated_at || attempt.updatedAt;
      return `
        <section class="callout bad stack work-item-plan-generation-last-failure">
          <div class="row">
            <div>
              <h4>上次 Plan 生成失败</h4>
              <p class="muted">${escapeHtml(message)}</p>
            </div>
            <span class="badge bad">failed</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">阶段</small><div>${escapeHtml(stage)}</div></div>
            <div class="detail-item"><small class="muted">类型</small><div>${escapeHtml(error.exception_type || '-')}</div></div>
            <div class="detail-item"><small class="muted">重试提示</small><div>${escapeHtml(retryable)}</div></div>
            <div class="detail-item"><small class="muted">完成时间</small><div>${escapeHtml(completedAt ? formatDateTime(completedAt) : '-')}</div></div>
          </div>
        </section>
      `;
    }

    function workItemMutationMessageKind(error) {
      return error.status === 400 || error.status === 409 ? 'warn' : 'bad';
    }

    async function refreshSelectedWorkItemAfterMutation() {
      const workItemId = state.selectedWorkItemId;
      await loadWorkItems();
      if (workItemId && state.workItems.some((item) => item.id === workItemId)) {
        await selectWorkItem(workItemId, { navigateToDetail: false });
      }
    }

    function renderWorkItemPageMode() {
      const listView = document.querySelector('#work-item-list-view');
      const detailView = document.querySelector('#work-item-detail-view');
      const showingDetail = Boolean(state.selectedWorkItemId);
      if (listView) listView.hidden = showingDetail;
      if (detailView) detailView.hidden = !showingDetail;
    }

    function renderWorkItemList() {
      renderWorkItemPageMode();
      pruneSelectedWorkItemIds();
      const target = document.querySelector('#work-item-list');
      const summaryTarget = document.querySelector('#work-item-summary');
      const filterSummary = document.querySelector('#work-item-filter-summary');
      const searchInput = document.querySelector('#work-item-search');
      const statusFilter = document.querySelector('#work-item-status-filter');
      const planFilter = document.querySelector('#work-item-plan-filter');
      if (!target) return;
      if (searchInput && searchInput.value !== state.workItemSearch) searchInput.value = state.workItemSearch;
      if (statusFilter) {
        const options = ['ALL', ...workItemStatusOptions()];
        statusFilter.innerHTML = options.map((status) => `
          <option value="${escapeHtml(status)}" ${status === state.workItemStatusFilter ? 'selected' : ''}>${escapeHtml(status === 'ALL' ? '全部状态' : status)}</option>
        `).join('');
      }
      if (planFilter) planFilter.value = state.workItemPlanFilter;
      const counts = workItemSummaryCounts();
      if (summaryTarget) {
        summaryTarget.innerHTML = `
          <article class="panel summary-card"><span class="muted">Total</span><strong>${escapeHtml(counts.total)}</strong><small class="muted">全部 WorkItems</small></article>
          <article class="panel summary-card"><span class="muted">Active</span><strong>${escapeHtml(counts.active)}</strong><small class="muted">待推进</small></article>
          <article class="panel summary-card"><span class="muted">With Plan</span><strong>${escapeHtml(counts.withPlan)}</strong><small class="muted">已生成 Plan</small></article>
          <article class="panel summary-card"><span class="muted">No Plan</span><strong>${escapeHtml(counts.noPlan)}</strong><small class="muted">待拆分</small></article>
          <article class="panel summary-card"><span class="muted">Done</span><strong>${escapeHtml(counts.done)}</strong><small class="muted">已完成/批准</small></article>
          <article class="panel summary-card"><span class="muted">Blocked</span><strong>${escapeHtml(counts.blocked)}</strong><small class="muted">存在阻塞步骤</small></article>
        `;
      }
      if (!state.selectedProjectId) {
        if (filterSummary) filterSummary.innerHTML = '<span class="muted">请先创建或选择项目。</span>';
        target.innerHTML = '<p class="muted">请先创建或选择项目。</p>';
        return;
      }
      const items = filteredWorkItems();
      const selectedHidden = state.selectedWorkItemId && !items.some((item) => item.id === state.selectedWorkItemId);
      if (filterSummary) {
        filterSummary.innerHTML = `
          <span class="muted">显示 ${escapeHtml(items.length)} / ${escapeHtml(state.workItems.length)} 个 WorkItems</span>
          ${selectedHidden ? '<span class="badge warn">当前选中项被筛选隐藏</span>' : ''}
        `;
      }
      if (!state.workItems.length) {
        target.innerHTML = '<p class="muted">当前项目暂无 WorkItem。</p>';
        return;
      }
      if (!items.length) {
        target.innerHTML = '<p class="muted">没有符合筛选条件的 WorkItem。</p>';
        return;
      }
      target.innerHTML = `
        ${renderWorkItemBatchBar()}
        <table class="workflow-definition-table workflow-definition-table--work-items">
          <thead>
            <tr>
              <th class="work-item-title-cell">WorkItem</th>
              <th class="work-item-status-cell">状态</th>
              <th class="work-item-plan-cell">Plan</th>
              <th class="work-item-progress-cell">完成度</th>
              <th class="work-item-signal-cell">当前推进</th>
              <th class="work-item-time-cell">更新时间</th>
              <th class="work-item-id-cell">ID</th>
              <th class="work-item-actions-cell">操作</th>
            </tr>
          </thead>
          <tbody>
            ${items.map((item) => {
              const summary = workItemListSummary(item) || {};
              const progress = summary.progress || {};
              const blockingReason = (progress.blocking_reasons || [])[0] || '';
              const progressLabel = summary.progress
                ? `${progress.progress_percent || 0}% · ${progress.completed_steps || 0}/${progress.total_steps || 0}`
                : '暂无执行进度';
              const canDelete = isWorkItemDeletable(item);
              const checked = state.selectedWorkItemIds.has(item.id) ? 'checked' : '';
              const selectControl = canDelete
                ? `<label class="task-select-control work-item-select-control" title="选择用于批量删除" data-work-item-select-wrapper>
                     <input type="checkbox" data-work-item-select data-work-item-select-id="${escapeHtml(item.id)}" ${checked} />
                     <span class="sr-only">选择 WorkItem</span>
                   </label>`
                : '';
              return `
                <tr class="work-item-row ${item.id === state.selectedWorkItemId ? 'selected' : ''}" data-work-item-id="${escapeHtml(item.id)}">
                  <td class="work-item-title-cell">
                    <div class="row">
                      ${selectControl}
                      <strong class="workflow-table-title">${escapeHtml(item.title)}</strong>
                    </div>
                    <div class="workflow-table-description workflow-table-clamp work-item-rich-text">${renderDisplayText(item.description || '无描述')}</div>
                  </td>
                  <td class="work-item-status-cell">
                    <span class="badge ${badgeClass(item.status)}">${escapeHtml(item.status)}</span>
                  </td>
                  <td class="work-item-plan-cell">
                    <span class="badge ${item.current_plan_id ? 'primary-soft' : 'neutral'}">${escapeHtml(item.current_plan_id ? '已生成 Plan' : '未生成 Plan')}</span>
                  </td>
                  <td class="work-item-progress-cell">
                    <strong>${escapeHtml(progressLabel)}</strong>
                    <div class="work-item-card-meta muted">
                      <span>运行 ${escapeHtml(progress.running_steps || 0)}</span>
                      <span>阻塞 ${escapeHtml(progress.blocked_steps || 0)}</span>
                      <span>失败 ${escapeHtml(summary.failed_task_count || progress.failed_steps || 0)}</span>
                    </div>
                  </td>
                  <td class="work-item-signal-cell">
                    <div class="workflow-table-clamp">${escapeHtml(summary.next_action || '暂无下一步')}</div>
                    <small class="muted">${escapeHtml(progress.current_step || progress.current_delivery_phase || progress.current_process_phase || '-')}</small>
                    ${blockingReason ? `<div><span class="badge warn">${escapeHtml(blockingReason)}</span></div>` : ''}
                  </td>
                  <td class="work-item-time-cell workflow-table-time">${escapeHtml(formatDateTime(item.updated_at || item.created_at))}</td>
                  <td class="work-item-id-cell"><span class="badge neutral" title="${escapeHtml(item.id)}">${escapeHtml(shortId(item.id))}</span></td>
                  <td class="work-item-actions-cell">
                    ${canDelete ? `<button type="button" class="secondary danger" data-work-item-delete data-work-item-delete-id="${escapeHtml(item.id)}" title="删除 WorkItem">删除</button>` : '<span class="muted">不可删除</span>'}
                  </td>
                </tr>
              `;
            }).join('')}
          </tbody>
        </table>
      `;
      target.querySelectorAll('[data-work-item-id]').forEach((row) => {
        row.addEventListener('click', () => {
          location.hash = workItemRouteHash(row.dataset.workItemId, 'overview');
        });
      });
      target.querySelectorAll('[data-work-item-select]').forEach((input) => {
        input.addEventListener('click', (event) => event.stopPropagation());
        input.addEventListener('change', (event) => {
          event.stopPropagation();
          toggleWorkItemSelection(input.dataset.workItemSelectId, input.checked);
        });
      });
      target.querySelectorAll('[data-work-item-delete]').forEach((button) => {
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          deleteWorkItemById(button.dataset.workItemDeleteId);
        });
      });
      target.querySelector('[data-work-item-batch-delete]')?.addEventListener('click', deleteSelectedWorkItems);
      target.querySelector('[data-work-item-clear-selection]')?.addEventListener('click', clearSelectedWorkItems);
    }

    function renderEmptyWorkItemDetail(message = '请选择 WorkItem。') {
      const header = document.querySelector('#work-item-detail-header');
      const subnav = document.querySelector('#work-item-subnav');
      const overview = document.querySelector('#work-item-overview');
      const actions = document.querySelector('#work-item-actions');
      const planDetail = document.querySelector('#work-item-plan-detail');
      const approvals = document.querySelector('#work-item-plan-approvals');
      const packages = document.querySelector('#work-item-packages');
      const preview = document.querySelector('#work-item-materialization-preview');
      const materializedTasks = document.querySelector('#work-item-materialized-tasks');
      const structure = document.querySelector('#work-item-plan-structure');
      const executionMap = document.querySelector('#work-item-execution-map');
      const integration = document.querySelector('#work-item-integration');
      const report = document.querySelector('#work-item-delivery-report');
      if (header) header.innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Workspace</span>
            <h3>选中项工作区</h3>
            <p class="muted">${escapeHtml(message)} 从左侧选择 WorkItem 后，这里会拆分展示 Overview、Pipeline、Plan、执行包、物化任务和诊断信息。</p>
          </div>
        </div>
      `;
      if (subnav) subnav.innerHTML = '';
      document.querySelectorAll('.work-item-subview').forEach((view) => {
        view.hidden = view.id !== 'work-item-view-overview';
      });
      if (overview) overview.innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Overview</span>
            <h3>Overview / 当前状态</h3>
            <p class="muted">${escapeHtml(message)} 从左侧选择 WorkItem 后，这里会展示 Plan、审批、物化和执行信息。</p>
          </div>
        </div>
      `;
      if (actions) actions.innerHTML = '';
      if (planDetail) planDetail.innerHTML = '';
      if (approvals) approvals.innerHTML = '';
      if (packages) packages.innerHTML = '';
      if (preview) preview.innerHTML = '';
      if (materializedTasks) materializedTasks.innerHTML = '';
      if (integration) integration.innerHTML = '';
      if (structure) structure.innerHTML = '';
      if (executionMap) executionMap.innerHTML = '';
      if (report) report.innerHTML = '';
    }

    function renderWorkItemDetailHeader() {
      const target = document.querySelector('#work-item-detail-header');
      if (!target) return;
      const overview = state.selectedWorkItemOverview;
      const item = selectedWorkItem();
      if (!overview && !item) {
        target.innerHTML = '';
        return;
      }
      const workItem = overview?.work_item || item || {};
      const currentPlanId = overview?.current_plan?.id || selectedWorkItemPlanId();
      const canDelete = isWorkItemDeletable(workItem);
      target.innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Workspace</span>
            <h3>${escapeHtml(workItem.title || '选中项工作区')}</h3>
            <p class="muted">${escapeHtml(workItem.id || state.selectedWorkItemId || '-')} · Plan ${escapeHtml(currentPlanId || '未生成')}</p>
          </div>
          <div class="row">
            <span class="badge ${badgeClass(workItem.status)}">${escapeHtml(workItem.status || '-')}</span>
            <span class="badge primary-soft">${escapeHtml(WORK_ITEM_SUBVIEW_LABELS[state.selectedWorkItemSubview] || state.selectedWorkItemSubview)}</span>
            ${canDelete ? `<button type="button" class="secondary danger" data-work-item-delete-detail data-work-item-delete-id="${escapeHtml(workItem.id || state.selectedWorkItemId)}">删除 WorkItem</button>` : '<span class="muted">不可删除</span>'}
          </div>
        </div>
      `;
      target.querySelector('[data-work-item-delete-detail]')?.addEventListener('click', (event) => {
        event.stopPropagation();
        deleteWorkItemById(event.currentTarget.dataset.workItemDeleteId, {
          workItemLabel: workItem.title || workItem.id || state.selectedWorkItemId,
        });
      });
    }

    function renderWorkItemSubviewNav() {
      const target = document.querySelector('#work-item-subnav');
      if (!target) return;
      const workItemId = state.selectedWorkItemId;
      if (!workItemId) {
        target.innerHTML = '';
        return;
      }
      target.innerHTML = WORK_ITEM_SUBVIEWS.map((subview) => `
        <a class="work-item-subnav-link ${subview === state.selectedWorkItemSubview ? 'active' : ''}" href="${workItemRouteHash(workItemId, subview)}" data-work-item-subview="${escapeHtml(subview)}">${escapeHtml(WORK_ITEM_SUBVIEW_LABELS[subview] || subview)}</a>
      `).join('');
    }

    function workItemIntegrationStatus() {
      return state.selectedWorkItemIntegrationStatus || {};
    }

    function workItemIntegrationBlocker() {
      return workItemIntegrationStatus().deliveryBlocker
        || state.selectedWorkItemDeliveryReport?.integration?.blockedDetail
        || null;
    }

    function workItemIntegrationPatchSets() {
      return workItemIntegrationStatus().patchSets || [];
    }

    function workItemIntegrationPendingPatchSets() {
      return workItemIntegrationPatchSets().filter((patchSet) => ['pending', 'ready_to_apply'].includes(patchSet.status));
    }

    function isIntegrationRunActive(run) {
      return ['pending', 'running', 'paused_for_drift', 'verifying'].includes(run?.status);
    }

    function patchSetLabel(patchSet) {
      return patchSet.workPackageId || patchSet.work_package_id || patchSet.id || '-';
    }

    function renderPatchSetCards(patchSets, emptyText = '暂无 PatchSet。') {
      if (!patchSets.length) return `<p class="muted">${escapeHtml(emptyText)}</p>`;
      return patchSets.map((patchSet) => {
        const paths = patchSet.affectedPaths || patchSet.affected_paths || [];
        return `
          <article class="artifact stage-card">
            <div class="row spread">
              <div>
                <strong>${escapeHtml(patchSetLabel(patchSet))}</strong>
                <div class="workflow-table-mono muted">${escapeHtml(patchSet.id)}</div>
              </div>
              <span class="badge ${badgeClass(patchSet.status)}">${escapeHtml(patchSet.status || '-')}</span>
            </div>
            <div class="detail-grid">
              <div class="detail-item"><small class="muted">Producing task</small><div class="workflow-table-mono">${escapeHtml(shortId(patchSet.producingTaskId || patchSet.producing_task_id || '-'))}</div></div>
              <div class="detail-item"><small class="muted">Base commit</small><div class="workflow-table-mono">${escapeHtml(shortId(patchSet.baseCommit || patchSet.base_commit || '-'))}</div></div>
              <div class="detail-item"><small class="muted">Risk</small><div>${escapeHtml(patchSet.riskLevel || patchSet.risk_level || '-')}</div></div>
              <div class="detail-item"><small class="muted">Affected paths</small><div>${escapeHtml(paths.length)}</div></div>
            </div>
            ${paths.length ? `<div class="work-item-rich-text muted">${renderDisplayText(paths.slice(0, 6).join('\n'))}</div>` : ''}
          </article>
        `;
      }).join('');
    }

    function renderIntegrationBlockerCallout({ compact = false } = {}) {
      const blocker = workItemIntegrationBlocker();
      if (!blocker) return '';
      const kind = blocker.code === 'pending_integration' ? 'warn' : (blocker.code === 'integration_running' ? '' : 'bad');
      return `
        <div class="callout ${escapeHtml(kind)} stack">
          <div class="row spread">
            <div>
              <strong>${escapeHtml(blocker.label || '集成状态')}</strong>
              <p class="muted">${escapeHtml(blocker.message || blocker.code || '当前 WorkItem 仍有集成阻塞。')}</p>
            </div>
            <span class="badge ${badgeClass(blocker.code)}">${escapeHtml(blocker.code || '-')}</span>
          </div>
          ${compact ? `
            <div class="work-item-action-bar">
              <a class="button secondary" href="${workItemRouteHash(state.selectedWorkItemId, 'integration')}">查看集成</a>
              <button type="button" data-work-item-integration-start ${state.workItemActionPending ? 'disabled' : ''}>启动集成 / Apply PatchSet</button>
            </div>
          ` : ''}
        </div>
      `;
    }

    function renderWorkItemOverview() {
      const overview = state.selectedWorkItemOverview;
      if (!overview) return renderEmptyWorkItemDetail();
      const progress = overview.progress || {};
      const signal = overview.scheduling_signal || {};
      const parallelizationDiagnostics = overview.parallelization?.diagnostics || overview.parallelization?.parallelizationDiagnostics || null;
      const activeLocksHtml = renderResourceLocks(overview.activeLocks || overview.active_locks || []);
      document.querySelector('#work-item-overview').innerHTML = `
        <div class="work-item-module-header">
          <div>
            <span class="work-item-module-kicker">Step 1</span>
            <h3>Overview / 当前状态</h3>
            <p class="muted">${escapeHtml(overview.work_item.id)} · ${escapeHtml(overview.current_plan?.id || '未生成 Plan')}</p>
          </div>
          <span class="badge ${badgeClass(overview.work_item.status)}">${escapeHtml(overview.work_item.status)}</span>
        </div>
        ${renderIntegrationBlockerCallout({ compact: true })}
        <div>
          <strong>${escapeHtml(overview.work_item.title)}</strong>
          <div class="work-item-rich-text muted">${renderRichText(overview.work_item.description || '无描述')}</div>
          <p class="muted">下一步：${escapeHtml(overview.next_action)}</p>
        </div>
        <div class="summary-grid">
          <article class="panel summary-card"><span class="muted">Progress</span><strong>${escapeHtml(progress.progress_percent || 0)}%</strong><small class="muted">${escapeHtml(progress.completed_steps || 0)} / ${escapeHtml(progress.total_steps || 0)} steps</small></article>
          <article class="panel summary-card"><span class="muted">Running</span><strong>${escapeHtml(progress.running_steps || 0)}</strong><small class="muted">当前步骤：${escapeHtml(progress.current_step || '-')}</small></article>
          <article class="panel summary-card"><span class="muted">Blocked</span><strong>${escapeHtml(progress.blocked_steps || 0)}</strong><small class="muted">${escapeHtml((progress.blocking_reasons || [])[0] || '无阻塞')}</small></article>
          <article class="panel summary-card"><span class="muted">Next Action</span><strong>${escapeHtml(overview.next_action)}</strong><small class="muted">Concurrency ${escapeHtml(signal.recommended_concurrency || '-')}</small></article>
        </div>
        <div class="detail-grid">
          <div class="detail-item"><small class="muted">Delivery Phase</small><div>${escapeHtml(progress.current_delivery_phase || '-')}</div></div>
          <div class="detail-item"><small class="muted">Process Phase</small><div>${escapeHtml(progress.current_process_phase || '-')}</div></div>
          <div class="detail-item"><small class="muted">Ready Steps</small><div>${escapeHtml((signal.ready_step_ids || []).length)}</div></div>
          <div class="detail-item"><small class="muted">Failed Tasks</small><div>${escapeHtml((overview.failed_tasks || []).length)}</div></div>
          <div class="detail-item"><small class="muted">Active Locks</small><div>${escapeHtml((overview.activeLocks || overview.active_locks || []).length)}</div></div>
        </div>
        ${renderParallelizationDiagnostics(parallelizationDiagnostics)}
        ${activeLocksHtml}
        <div class="callout row spread">
          <div>
            <strong>拆分任务列表</strong>
            <p class="muted">完整拆分任务列表在“物化任务”视图中展示。</p>
          </div>
          <a class="button secondary" href="${workItemRouteHash(overview.work_item.id, 'tasks')}">查看物化任务</a>
        </div>
        ${(progress.blocking_reasons || []).length ? `<div class="callout"><strong>Blocking reasons</strong>${renderListItems(progress.blocking_reasons)}</div>` : ''}
      `;
    }

    function renderWorkItemIntegration() {
      const target = document.querySelector('#work-item-integration');
      if (!target) return;
      const planId = selectedWorkItemPlanId();
      const status = workItemIntegrationStatus();
      const patchQueue = state.selectedWorkItemPatchQueue || {};
      const patchSets = workItemIntegrationPatchSets();
      const attempts = status.applyAttempts || [];
      const run = status.integrationRun || null;
      const verification = status.fullVerification || null;
      const blocker = workItemIntegrationBlocker();
      const pendingPatchSets = workItemIntegrationPendingPatchSets();
      const activeRun = isIntegrationRunActive(run);
      const disableStart = !planId || !pendingPatchSets.length || activeRun || state.workItemActionPending;
      const patchSetCounts = patchSets.reduce((counts, patchSet) => {
        const key = patchSet.status || 'unknown';
        counts[key] = (counts[key] || 0) + 1;
        return counts;
      }, {});
      target.innerHTML = `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Integration</span>
              <h3>PatchSet 集成 / Integration Arbiter</h3>
              <p class="muted">将隔离 worktree 产出的 PatchSet 应用到目标仓库，并在全量验证通过后允许交付。</p>
            </div>
            <div class="row">
              <span class="badge ${badgeClass(status.deliveryAllowed ? 'ok' : blocker?.code || 'pending')}">${status.deliveryAllowed ? '可交付' : escapeHtml(blocker?.label || '未交付')}</span>
              <span class="badge neutral">${escapeHtml(patchSets.length)} PatchSet</span>
            </div>
          </div>
          ${renderIntegrationBlockerCallout()}
          <div class="work-item-action-bar">
            <button type="button" data-work-item-integration-start ${disableStart ? 'disabled' : ''}>启动集成 / Apply PatchSet</button>
            <button type="button" class="secondary" data-work-item-integration-force ${(!planId || state.workItemActionPending) ? 'disabled' : ''}>强制重新集成</button>
            <a class="button secondary" href="${workItemRouteHash(state.selectedWorkItemId, 'diagnostics')}">查看诊断</a>
          </div>
          <div class="summary-grid">
            <article class="panel summary-card"><span class="muted">Pending</span><strong>${escapeHtml(pendingPatchSets.length)}</strong><small class="muted">待 Integration Arbiter 应用</small></article>
            <article class="panel summary-card"><span class="muted">Applied</span><strong>${escapeHtml(patchSetCounts.applied || 0)}</strong><small class="muted">已应用 PatchSet</small></article>
            <article class="panel summary-card"><span class="muted">Apply attempts</span><strong>${escapeHtml(attempts.length)}</strong><small class="muted">应用尝试记录</small></article>
            <article class="panel summary-card"><span class="muted">Verification</span><strong>${escapeHtml(verification?.status || '-')}</strong><small class="muted">deliveryAllowed=${escapeHtml(status.deliveryAllowed || false)}</small></article>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Latest run</small><div class="workflow-table-mono">${escapeHtml(run?.id || '-')}</div></div>
            <div class="detail-item"><small class="muted">Run status</small><div><span class="badge ${badgeClass(run?.status)}">${escapeHtml(run?.status || '-')}</span></div></div>
            <div class="detail-item"><small class="muted">Attempt</small><div>${escapeHtml(run?.attempt || '-')}</div></div>
            <div class="detail-item"><small class="muted">Current PatchSet</small><div class="workflow-table-mono">${escapeHtml(shortId(run?.currentPatchSetId || '-'))}</div></div>
          </div>
          <details open>
            <summary>PatchSet 队列</summary>
            <div class="detail-grid">
              <div class="detail-item"><small class="muted">Queue source</small><div>${escapeHtml(patchQueue.source || '-')}</div></div>
              <div class="detail-item"><small class="muted">Ready to apply</small><div>${escapeHtml((patchQueue.readyToApply || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Pending/Applying</small><div>${escapeHtml((patchQueue.pending || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Needs repair</small><div>${escapeHtml((patchQueue.needsRepair || []).length)}</div></div>
            </div>
            <div class="artifact-list">${renderPatchSetCards(patchSets)}</div>
          </details>
          <details>
            <summary>Apply attempts / 应用尝试</summary>
            <div class="artifact-list">
              ${attempts.length ? attempts.map((attempt) => `
                <article class="artifact stage-card">
                  <div class="row spread">
                    <strong>${escapeHtml(attempt.patchSetId || attempt.patch_set_id || '-')}</strong>
                    <span class="badge ${badgeClass(attempt.status)}">${escapeHtml(attempt.status || '-')}</span>
                  </div>
                  <div class="detail-grid">
                    <div class="detail-item"><small class="muted">Before</small><div class="workflow-table-mono">${escapeHtml(shortId(attempt.targetCommitBefore || '-'))}</div></div>
                    <div class="detail-item"><small class="muted">After</small><div class="workflow-table-mono">${escapeHtml(shortId(attempt.targetCommitAfter || '-'))}</div></div>
                    <div class="detail-item"><small class="muted">Conflicts</small><div>${escapeHtml((attempt.conflictFiles || []).length)}</div></div>
                    <div class="detail-item"><small class="muted">Created</small><div>${escapeHtml(formatDateTime(attempt.createdAt || attempt.created_at))}</div></div>
                  </div>
                  ${attempt.error ? `<pre class="log-content">${escapeHtml(formatPayload(attempt.error))}</pre>` : ''}
                </article>
              `).join('') : '<p class="muted">暂无 apply attempt；PatchSet 还没有进入真实集成应用流程。</p>'}
            </div>
          </details>
          <details>
            <summary>Raw integration status</summary>
            <pre class="log-content">${escapeHtml(formatPayload(status))}</pre>
          </details>
        </section>
      `;
    }

    function workItemPlanGenerationStatus(detail = state.selectedWorkItemPlanDetail) {
      return detail?.generationStatus || detail?.generation_status || null;
    }

    function workItemPlanActionEligibility(action, detail = state.selectedWorkItemPlanDetail) {
      const status = workItemPlanGenerationStatus(detail);
      const policy = status?.[action];
      return policy && typeof policy.allowed === 'boolean'
        ? policy
        : { allowed: Boolean(detail?.plan?.id), reason: null };
    }

    function workItemPlanBooleanLabel(value) {
      if (value === true) return 'Yes';
      if (value === false) return 'No';
      return 'Unknown';
    }

    function workItemPlanStatusLabel(value) {
      if (value === null || value === undefined || value === '') return 'Unknown';
      if (value === 'not_applicable') return 'Not applicable';
      return String(value);
    }

    function workItemPlanDurationLabel(durationMs) {
      if (durationMs === null || durationMs === undefined) return 'Unknown';
      return `${(Number(durationMs) / 1000).toFixed(3)} s`;
    }

    function renderWorkItemPlanGenerationStatus(detail) {
      const status = workItemPlanGenerationStatus(detail);
      if (!status) return '';
      const agentStatus = status.agentStatus ?? status.agent_status;
      const failureStage = status.failureStage ?? status.failure_stage;
      const failureCode = status.failureCode ?? status.failure_code;
      const failureReason = status.failureReason ?? status.failure_reason;
      const fallbackPersisted = status.fallbackPersisted ?? status.fallback_persisted;
      const semanticQuality = status.semanticQualityStatus ?? status.semantic_quality_status;
      const executionStatus = status.executionPlanStatus ?? status.execution_plan_status;
      const executionCompiled = status.executionPlanCompiled ?? status.execution_plan_compiled;
      const planGeneratorInvoked = status.planGeneratorInvoked ?? status.plan_generator_invoked;
      const configuredTimeout = status.configuredTimeoutSeconds ?? status.configured_timeout_seconds;
      const actualDuration = status.actualDurationMs ?? status.actual_duration_ms;
      const traces = status.traces || [];
      const degradedWarning = status.degraded ? `
        <div class="callout bad stack work-item-plan-degraded-warning">
          <strong>当前 Plan 是降级结果，暂不可批准或执行</strong>
          <p>${escapeHtml(
            failureStage
              ? `Claude 规划在 ${failureStage} 阶段${agentStatus === 'timed_out' ? '超时' : '失败'}。`
              : 'Claude 规划未成功完成。'
          )}</p>
          <p>当前内容是 ${escapeHtml(status.source || 'rule_only')} 持久化 fallback，不是完整的 Claude 生成 Plan。请重新生成 Plan 后继续。</p>
        </div>
      ` : '';
      return `
        ${degradedWarning}
        <div class="callout stack work-item-plan-status-card">
          <div class="row spread">
            <div><strong>Plan generation status / 生成状态</strong><p class="muted">Schema、语义质量和执行计划编译状态分别展示。</p></div>
            <span class="badge ${badgeClass(status.degraded ? 'failed' : status.outcome || agentStatus)}">${escapeHtml(status.degraded ? 'degraded' : status.outcome || 'available')}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Plan source</small><div>${escapeHtml(workItemPlanStatusLabel(status.source))}</div></div>
            <div class="detail-item"><small class="muted">Agent generation</small><div>${escapeHtml(workItemPlanStatusLabel(agentStatus))}</div></div>
            <div class="detail-item"><small class="muted">Failure stage / code</small><div>${escapeHtml(`${workItemPlanStatusLabel(failureStage)} / ${workItemPlanStatusLabel(failureCode)}`)}</div></div>
            <div class="detail-item"><small class="muted">Configured timeout</small><div>${escapeHtml(configuredTimeout === null || configuredTimeout === undefined ? 'Unknown' : `${configuredTimeout} s`)}</div></div>
            <div class="detail-item"><small class="muted">Actual duration</small><div>${escapeHtml(workItemPlanDurationLabel(actualDuration))}</div></div>
            <div class="detail-item"><small class="muted">Fallback persisted</small><div>${escapeHtml(workItemPlanBooleanLabel(fallbackPersisted))}</div></div>
            <div class="detail-item"><small class="muted">Semantic quality</small><div>${escapeHtml(workItemPlanStatusLabel(semanticQuality))}</div></div>
            <div class="detail-item"><small class="muted">Execution plan</small><div>${escapeHtml(`${workItemPlanStatusLabel(executionStatus)} / compiled ${workItemPlanBooleanLabel(executionCompiled)}`)}</div></div>
            <div class="detail-item"><small class="muted">Plan generator invoked</small><div>${escapeHtml(workItemPlanBooleanLabel(planGeneratorInvoked))}</div></div>
          </div>
          ${(failureReason || status.fallbackUsed || status.fallback_used) ? `
            <details>
              <summary>Fallback details</summary>
              <pre class="log-content">${escapeHtml(formatPayload({
                stage: failureStage,
                code: failureCode,
                reason: failureReason,
                persisted: fallbackPersisted,
                timeoutPhase: status.timeoutPhase ?? status.timeout_phase,
                terminationStatus: status.terminationStatus ?? status.termination_status,
              }))}</pre>
            </details>
          ` : ''}
          ${traces.length ? `
            <details>
              <summary>Agent trace summary (${escapeHtml(traces.length)})</summary>
              <div class="artifact-list">${traces.map((trace) => `
                <article class="artifact stage-card">
                  <div class="row spread"><strong>${escapeHtml(trace.role)}</strong><span class="badge ${badgeClass(trace.attemptOutcome || trace.attempt_outcome || trace.parseStatus || trace.parse_status)}">${escapeHtml(trace.attemptOutcome || trace.attempt_outcome || trace.parseStatus || trace.parse_status)}</span></div>
                  <div class="detail-grid">
                    <div class="detail-item"><small class="muted">Provider</small><div>${escapeHtml(trace.provider)}</div></div>
                    <div class="detail-item"><small class="muted">Duration</small><div>${escapeHtml(workItemPlanDurationLabel(trace.attemptDurationMs ?? trace.attempt_duration_ms ?? trace.durationMs ?? trace.duration_ms))}</div></div>
                    <div class="detail-item"><small class="muted">Parse / schema</small><div>${escapeHtml(`${trace.parseStatus || trace.parse_status} / ${trace.schemaValidationStatus || trace.schema_validation_status}`)}</div></div>
                    <div class="detail-item"><small class="muted">Termination</small><div>${escapeHtml(workItemPlanStatusLabel(trace.terminationStatus ?? trace.termination_status))}</div></div>
                  </div>
                  ${(trace.errorSummary || trace.error_summary) ? `<p class="muted">${escapeHtml(trace.errorSummary || trace.error_summary)}</p>` : ''}
                </article>
              `).join('')}</div>
            </details>
          ` : ''}
        </div>
      `;
    }

    function renderWorkItemActions() {
      const target = document.querySelector('#work-item-actions');
      if (!target) return;
      const item = selectedWorkItem();
      if (!state.selectedProjectId || !item) {
        target.innerHTML = '';
        return;
      }
      const planId = selectedWorkItemPlanId();
      const isGeneratingPlan = Boolean(state.planningJob) && !['succeeded', 'failed'].includes(state.planningJob.status);
      const disabled = state.workItemActionPending ? 'disabled' : '';
      const approveEligibility = workItemPlanActionEligibility('approve');
      const materializeEligibility = workItemPlanActionEligibility('materialize');
      const generationStatus = workItemPlanGenerationStatus();
      const reparallelizeAllowed = Boolean(planId)
        && !generationStatus?.degraded
        && !state.selectedWorkItemPlanDetail?.plan?.open_questions?.length;
      const approveDisabled = !planId || state.workItemActionPending || !approveEligibility.allowed ? 'disabled' : '';
      const rejectDisabled = !planId || state.workItemActionPending ? 'disabled' : '';
      const materializeDisabled = !planId || state.workItemActionPending || !materializeEligibility.allowed ? 'disabled' : '';
      const reparallelizeDisabled = state.workItemActionPending || !reparallelizeAllowed ? 'disabled' : '';
      const latestPlanningEvent = state.planningEvents[state.planningEvents.length - 1] || null;
      const planningStatus = state.planningJob?.status || latestPlanningEvent?.data?.status || 'queued';
      const planningPanel = state.planningJob ? `
        <section class="callout stack work-item-plan-progress">
          <div class="row">
            <div>
              <h4>Plan 生成动态</h4>
              <p class="muted">${escapeHtml(workItemPlanGenerationEventMessage(latestPlanningEvent))}</p>
            </div>
            <span class="badge ${badgeClass(planningStatus)}">${escapeHtml(planningStatus)}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Job</small><div class="workflow-table-mono">${escapeHtml(shortId(state.planningJob.job_id))}</div></div>
            <div class="detail-item"><small class="muted">事件数</small><div>${escapeHtml(state.planningEvents.length)}</div></div>
            <div class="detail-item"><small class="muted">最新更新</small><div>${escapeHtml(workItemPlanGenerationElapsedLabel(latestPlanningEvent))}</div></div>
          </div>
          <ul class="work-item-plan-progress-events">
            ${(state.planningEvents.slice(-8)).map((event) => `
              <li class="work-item-plan-progress-event">
                <span class="badge ${badgeClass(event.data?.status || event.type)}">${escapeHtml(event.type)}</span>
                <span>${escapeHtml(workItemPlanGenerationEventMessage(event))}</span>
              </li>
            `).join('') || '<li class="muted">等待后台任务返回进度...</li>'}
          </ul>
        </section>
      ` : '';
      const latestFailurePanel = renderLatestWorkItemPlanGenerationFailure();
      target.innerHTML = `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Step 2</span>
              <h3>Plan Pipeline / 拆分 → 审批 → 物化</h3>
              <p class="muted">按阶段生成 Plan、完成审批，并物化为可执行 Task。</p>
            </div>
            <div class="row">
              <span class="badge ${badgeClass(item.status)}">WorkItem ${escapeHtml(item.status)}</span>
              <span class="badge ${badgeClass(state.selectedWorkItemPlanDetail?.plan?.status || 'draft')}">Plan ${escapeHtml(state.selectedWorkItemPlanDetail?.plan?.status || '未生成')}</span>
            </div>
          </div>
          <div class="work-item-section-grid">
            <div class="work-item-action-group">
              <div>
                <h4>1. 拆分</h4>
                <p class="muted">从需求生成可审批、可物化的 Plan。</p>
              </div>
              <button type="button" data-work-item-action="generate-plan" ${disabled}>${isGeneratingPlan ? '生成中...' : '生成拆分 Plan'}</button>
            </div>
            <div class="work-item-action-group">
              <div>
                <h4>2. 审批</h4>
                <p class="muted">批准或拒绝当前 Plan。</p>
              </div>
              <div class="work-item-action-bar">
                <button type="button" data-work-item-action="approve-plan" ${approveDisabled}>批准 Plan</button>
                <button type="button" class="secondary" data-work-item-action="reject-plan" ${rejectDisabled}>拒绝 Plan</button>
              </div>
              ${approveEligibility.reason ? `<small class="muted">${escapeHtml(approveEligibility.reason)}</small>` : ''}
              <label>拒绝原因
                <input id="work-item-reject-reason" placeholder="拒绝 Plan 时填写（可选）">
              </label>
            </div>
            <div class="work-item-action-group">
              <div>
                <h4>3. 物化</h4>
                <p class="muted">预览并创建实际任务。</p>
              </div>
              <label>物化模式
                <select id="work-item-materialization-mode" ${materializeDisabled}>
                  ${MATERIALIZATION_MODES.map((mode) => `<option value="${escapeHtml(mode)}" ${mode === state.selectedWorkItemMaterializationMode ? 'selected' : ''}>${escapeHtml(mode)}</option>`).join('')}
                </select>
              </label>
              <label>并行化策略
                <select id="work-item-parallelization-mode" ${materializeDisabled}>
                  ${PARALLELIZATION_MODES.map((mode) => `<option value="${escapeHtml(mode)}" ${mode === state.selectedWorkItemParallelizationMode ? 'selected' : ''}>${escapeHtml(parallelizationModeLabel(mode))}</option>`).join('')}
                </select>
                <small class="muted">${escapeHtml(parallelizationModeDescription(state.selectedWorkItemParallelizationMode))}</small>
              </label>
              <details class="stack">
                <summary>高级：物化后立即启动执行工作流</summary>
                <label class="checkbox-label">
                  <input id="work-item-materialization-auto-start" type="checkbox" ${materializeDisabled}>
                  <span>物化后立即启动 WorkItem 执行工作流</span>
                </label>
                <label>并行数
                  <input id="work-item-materialization-max-parallel" type="number" min="1" step="1" placeholder="留空则使用默认限制，例如：2" ${materializeDisabled} disabled>
                </label>
              </details>
              <p class="muted">自动启动会创建 WorkItem 执行工作流：按依赖选择可执行批次，每批完成后先集成 PatchSet，再启动下游批次。</p>
              ${materializeEligibility.reason ? `<small class="muted">${escapeHtml(materializeEligibility.reason)}</small>` : ''}
              <div class="work-item-action-bar">
                <button type="button" class="secondary" data-work-item-action="preview-materialization" ${materializeDisabled}>预览物化</button>
                <button type="button" class="secondary" data-work-item-action="reparallelize-plan" ${reparallelizeDisabled}>重新并行化 Plan / Reparallelize Plan</button>
                <button type="button" data-work-item-action="materialize-plan" ${materializeDisabled}>物化为任务</button>
              </div>
            </div>
          </div>
          ${planningPanel || latestFailurePanel}
          ${planId ? '' : '<p class="muted">请先生成 Plan，再进行审批或物化。</p>'}
        </section>
      `;
      updateWorkItemMaterializationAutoStartFields();
    }

    function renderWorkItemOpenQuestions(plan) {
      const openQuestions = plan.open_questions || [];
      if (!openQuestions.length) return '';
      const disabled = state.workItemActionPending ? 'disabled' : '';
      return `
        <div class="callout stack">
          <div>
            <strong>Open questions / 待补全问题</strong>
            <p class="muted">补全所有问题后会保存到当前 WorkItem，并在同一会话中重新生成新版 Plan。</p>
          </div>
          <div class="artifact-list">
            ${openQuestions.map((question, index) => `
              <label class="detail-item">
                <small class="muted">Question ${escapeHtml(index + 1)}</small>
                <div class="work-item-rich-text">${renderDisplayText(question)}</div>
                <textarea data-open-question-answer-index="${escapeHtml(index)}" rows="3" placeholder="填写补充信息..." ${disabled}></textarea>
              </label>
            `).join('')}
          </div>
          <button type="button" data-work-item-plan-clarify-submit ${disabled}>提交补充信息并重新生成 Plan</button>
        </div>
      `;
    }

    function workItemPlanExecutionPlan(detail) {
      return detail?.executionPlan || detail?.execution_plan || detail?.plan?.raw_plan?.executionPlan || detail?.plan?.raw_plan?.execution_plan || null;
    }

    function renderWorkItemPlanParallelization(detail) {
      const plan = detail?.plan || {};
      const openQuestions = plan.open_questions || [];
      const executionPlan = workItemPlanExecutionPlan(detail);
      if (!executionPlan) {
        const generationStatus = workItemPlanGenerationStatus(detail);
        const executionStatus = generationStatus?.executionPlanStatus ?? generationStatus?.execution_plan_status ?? plan.execution_plan_status ?? 'unknown';
        let message;
        let kind = '';
        if (openQuestions.length) {
          message = '当前 PLAN 仍有待澄清问题；提交答案后会重新生成最终 PLAN，并在最终 PLAN 中持久化并行执行 DAG。';
          kind = 'warn';
        } else if (generationStatus?.degraded) {
          message = '当前内容是降级 fallback，不具备执行资格。请重新生成 Plan。';
          kind = 'bad';
        } else if (executionStatus === 'not_eligible') {
          message = '当前 Plan 按 compiler policy 无需编译 Execution DAG；支持的物化模式可使用既有 fallback 路径。';
        } else if (executionStatus === 'failed') {
          message = 'Execution plan compiler 执行失败；请查看编译诊断并重新生成 Plan。';
          kind = 'bad';
        } else {
          message = '历史数据无法确认是否编译过 Execution DAG；不会把缺失状态推断为成功。';
          kind = 'warn';
        }
        return `<div class="callout ${kind}"><strong>PLAN 并行化 / Execution DAG</strong><p class="muted">${escapeHtml(message)}</p></div>`;
      }
      const packages = diagnosticList(executionPlan.packages);
      const waves = diagnosticList(executionPlan.waves);
      const dependencyEdges = diagnosticList(executionPlan.dependencyEdges || executionPlan.dependency_edges);
      const conflictEdges = diagnosticList(executionPlan.conflictEdges || executionPlan.conflict_edges);
      const metadata = diagnosticObject(executionPlan.metadata);
      const diagnostics = executionPlan.parallelizationDiagnostics || metadata.parallelizationDiagnostics || metadata.parallelization_diagnostics || null;
      const parallelizationMode = executionPlan.parallelizationMode || metadata.parallelizationMode || metadata.parallelization_mode || 'balanced';
      const beforeOptimization = executionPlan.beforeOptimization || metadata.beforeOptimization || metadata.before_optimization || null;
      const afterOptimization = executionPlan.afterOptimization || metadata.afterOptimization || metadata.after_optimization || null;
      const waveSizes = waves.map((wave) => diagnosticList(wave.packageIds || wave.package_ids).length).filter((size) => size > 0);
      return `
        <div class="callout stack">
          <div>
            <strong>PLAN 并行化 / Execution DAG</strong>
            <p class="muted">最终 PLAN 已持久化并行执行结构；物化阶段会消费这里的 packages、dependency edges 和 waves。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Parallelization mode</small><div>${escapeHtml(parallelizationModeLabel(parallelizationMode))}</div></div>
            <div class="detail-item"><small class="muted">Max parallelism</small><div>${escapeHtml(executionPlan.maxParallelism || executionPlan.max_parallelism || '-')}</div></div>
            <div class="detail-item"><small class="muted">Packages</small><div>${escapeHtml(packages.length)}</div></div>
            <div class="detail-item"><small class="muted">Waves</small><div>${escapeHtml(waves.length)}</div></div>
            <div class="detail-item"><small class="muted">Wave sizes</small><div>${escapeHtml(waveSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Dependency / conflict edges</small><div>${escapeHtml(`${dependencyEdges.length} / ${conflictEdges.length}`)}</div></div>
          </div>
          ${renderParallelCapacityCallout(parallelizationMode, diagnostics)}
          ${renderParallelizationOptimizationComparison(beforeOptimization, afterOptimization)}
          ${renderParallelizationDiagnostics(diagnostics)}
          ${renderOptimizationEdgeDiagnostics(diagnostics)}
          ${renderPreviewConflictEdges({ executionPlan })}
        </div>
      `;
    }

    function renderWorkItemPlanDetail() {
      const target = document.querySelector('#work-item-plan-detail');
      if (!target) return;
      const detail = state.selectedWorkItemPlanDetail;
      if (!detail) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">Step 3</span>
                <h3>Plan & Human Gates / Plan 详情与审批</h3>
                <p class="muted">暂无 Plan 详情。先在 Plan Pipeline 中生成拆分 Plan。</p>
              </div>
            </div>
          </section>
        `;
        return;
      }
      const plan = detail.plan || {};
      const groups = detail.grouped_steps || [];
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId() || plan.id;
      const exportHref = base && planId
        ? `${base}/plans/${encodeURIComponent(planId)}/export.md`
        : null;
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Step 3</span>
              <h3>Plan & Human Gates / Plan 详情与审批</h3>
              <p class="muted">Plan v${escapeHtml(plan.version)} · ${escapeHtml(plan.id)}</p>
            </div>
            <div class="row">
              ${exportHref ? `<a class="button secondary" href="${escapeHtml(exportHref)}" download>导出 Markdown</a>` : ''}
              <span class="badge ${badgeClass(plan.status)}">${escapeHtml(plan.status)}</span>
            </div>
          </div>
          ${renderWorkItemPlanGenerationStatus(detail)}
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Complexity</small><div>${escapeHtml(plan.complexity_size)} / ${escapeHtml(plan.complexity_score)}</div></div>
            <div class="detail-item"><small class="muted">Strategy</small><div>${escapeHtml(plan.decomposition_strategy)}</div></div>
            <div class="detail-item"><small class="muted">Validation</small><div>${escapeHtml(plan.validation_status)}</div></div>
            <div class="detail-item"><small class="muted">Steps</small><div>${escapeHtml((detail.steps || []).length)}</div></div>
          </div>
          <div class="callout"><strong>Requirement summary</strong><div class="work-item-rich-text">${renderRichText(plan.requirement_summary)}</div></div>
          ${renderWorkItemOpenQuestions(plan)}
          ${renderWorkItemPlanParallelization(detail)}
          ${(plan.risks || []).length ? `<div class="callout"><strong>Risks</strong>${renderRichListItems(plan.risks)}</div>` : ''}
          ${(plan.human_gates || []).length ? `<div class="callout"><strong>Human gates</strong>${renderRichListItems(plan.human_gates)}</div>` : ''}
          ${(plan.validation_errors || []).length ? `<div class="callout"><strong>Validation errors</strong>${renderRichListItems(plan.validation_errors)}</div>` : ''}
          <div class="artifact-list">
            ${groups.length ? groups.map((group) => `
              <article class="artifact stage-card">
                <div class="row">
                  <strong>${escapeHtml(group.delivery_phase_name || group.delivery_phase_id || 'Delivery phase')} / ${escapeHtml(group.process_phase_name || group.process_phase_id || 'Process phase')}</strong>
                  <span class="badge neutral">${escapeHtml((group.steps || []).length)} steps</span>
                </div>
                ${(group.steps || []).map((step) => `
                  <div class="detail-item">
                    <small class="muted">${escapeHtml(step.step_key)} · ${escapeHtml(step.risk_level)}${step.human_gate_required ? ' · Human gate' : ''}</small>
                    <div>${escapeHtml(step.title)}</div>
                    <div class="work-item-rich-text">${renderDisplayText(step.description)}</div>
                  </div>
                `).join('')}
              </article>
            `).join('') : '<p class="muted">暂无拆分步骤。</p>'}
          </div>
          <details>
            <summary>Raw plan JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(plan.raw_plan || plan))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemApprovals() {
      const target = document.querySelector('#work-item-plan-approvals');
      if (!target) return;
      if (!selectedWorkItemPlanId()) {
        target.innerHTML = '';
        return;
      }
      const approvals = state.selectedWorkItemApprovals || [];
      const planningGateMode = state.humanGatePolicy?.config?.work_item_planning?.human_gate_mode || null;
      const planGates = state.selectedWorkItemPlanDetail?.plan?.human_gates || [];
      const emptyApprovalMessage = planningGateMode === 'always_skip'
        ? 'WorkItem planning Human Gates 已全局跳过；pending planning gate 不会阻塞物化。'
        : (planGates.length ? '暂无审批记录。' : '当前 Plan 不需要 planning Human Gate。');
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Gate Review</span>
              <h3>审批记录 / Human Gates</h3>
              <p class="muted">${escapeHtml(planningGateMode === 'always_skip' ? emptyApprovalMessage : '批准 pending gate 后才能继续物化。')}</p>
            </div>
            <span class="badge neutral">${escapeHtml(approvals.length)} records</span>
          </div>
          <div class="artifact-list">
            ${approvals.length ? approvals.map((record) => `
              <article class="artifact stage-card ${escapeHtml(record.approval_status)}">
                <div class="row">
                  <div>
                    <strong>${escapeHtml(record.gate_stage)}</strong>
                    <div class="work-item-rich-text muted">${renderDisplayText(record.required_reason)}</div>
                  </div>
                  <span class="badge ${badgeClass(record.approval_status)}">${escapeHtml(record.approval_status)}</span>
                </div>
                <div class="detail-grid">
                  <div class="detail-item"><small class="muted">Approver</small><div>${escapeHtml(record.approver || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Comment</small><div class="work-item-rich-text">${renderDisplayText(record.comment || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Requested</small><div>${escapeHtml(formatDateTime(record.requested_at))}</div></div>
                  <div class="detail-item"><small class="muted">Decided</small><div>${escapeHtml(formatDateTime(record.decided_at))}</div></div>
                </div>
              ${(record.related_step_ids || []).length ? `<div class="work-item-rich-text muted">Related steps: ${escapeHtml(record.related_step_ids.join(', '))}</div>` : ''}
                ${record.approval_status === 'PENDING' ? `<button type="button" data-work-item-gate-stage="${escapeHtml(record.gate_stage)}" ${state.workItemActionPending ? 'disabled' : ''}>批准 Gate</button>` : ''}
              </article>
            `).join('') : `<p class="muted">${escapeHtml(emptyApprovalMessage)}</p>`}
          </div>
        </section>
      `;
    }

    function diagnosticList(value) {
      return Array.isArray(value) ? value : [];
    }

    function diagnosticObject(value) {
      return value && typeof value === 'object' ? value : {};
    }

    function parallelizationWaveSizes(diagnostics) {
      return diagnosticList(diagnostics?.waveSizes || diagnostics?.wave_sizes);
    }

    function parallelizationMaxWaveSize(diagnostics, waveSizes = null) {
      const explicit = diagnostics?.maxWaveSize ?? diagnostics?.max_wave_size;
      if (Number.isFinite(Number(explicit))) return Number(explicit);
      const sizes = waveSizes || parallelizationWaveSizes(diagnostics);
      return sizes.length ? Math.max(...sizes.map((size) => Number(size) || 0)) : 0;
    }

    function isParallelCapacityUnderutilized(mode, diagnostics) {
      if (!diagnostics || mode !== 'maximize_safe') return false;
      const maxParallelism = Number(diagnostics.maxParallelism ?? diagnostics.max_parallelism ?? 0);
      return maxParallelism > 1 && parallelizationMaxWaveSize(diagnostics) <= 1;
    }

    function normalizedSerializationReasonLabel(reason) {
      const labels = {
        linear_hard_dependency_chain: 'Hard dependency chain',
        capacity_underutilized: 'Capacity underutilized',
        broad_path_overlap: 'Broad path overlap',
        blocking_conflict: 'Blocking path/resource conflict',
        human_gate: 'Human gate',
        human_gate_required: 'Human gate required',
        human_gate_pending: 'Human gate pending',
        non_contractable_role: 'Role cannot be safely contract-softened',
        high_risk_package: 'High-risk package',
        high_risk_capability: 'High-risk capability',
        blocking_artifact: 'Blocking artifact ownership',
        same_exact_path: 'Same exact owned path',
        explicit_manifest_write: 'Explicit manifest/lockfile write',
        final_gate_required: 'Final integration/verification gate',
        inferred_manifest_artifact: 'Inferred manifest/lockfile ownership',
        broad_context_owned_artifact: 'Broad context owned artifact',
        broad_or_inferred_artifact: 'Broad or inferred artifact ownership',
      };
      return labels[reason] || String(reason || 'Other serialization reason').replace(/_/g, ' ');
    }

    function diagnosticPackageIds(item) {
      return diagnosticList(item?.packageIds || item?.package_ids || [item?.packageId || item?.package_id].filter(Boolean));
    }

    function diagnosticEdgeCount(item) {
      const explicit = item?.count;
      if (Number.isFinite(Number(explicit))) return Number(explicit);
      const packageIds = diagnosticPackageIds(item);
      return packageIds.length || 1;
    }

    function renderParallelCapacityCallout(mode, diagnostics) {
      if (!diagnostics) return '';
      const waveSizes = parallelizationWaveSizes(diagnostics);
      const maxParallelism = diagnostics.maxParallelism ?? diagnostics.max_parallelism ?? '-';
      const maxWaveSize = parallelizationMaxWaveSize(diagnostics, waveSizes) || '-';
      const underutilized = isParallelCapacityUnderutilized(mode, diagnostics);
      return `
        <div class="callout stack ${underutilized ? 'warn' : ''}">
          <div>
            <strong>Parallel capacity vs actual wave width / 并行容量与实际宽度</strong>
            <p class="muted">${underutilized
              ? 'Maximize Safe 有并行容量，但当前 Plan 仍被 hard dependencies、blocking conflicts、human gate 或资源约束串行化。'
              : '展示编译后的最大并行容量与实际 wave 宽度。'}</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Max parallelism</small><div>${escapeHtml(maxParallelism)}</div></div>
            <div class="detail-item"><small class="muted">Actual max wave width</small><div>${escapeHtml(maxWaveSize)}</div></div>
            <div class="detail-item"><small class="muted">Wave sizes</small><div>${escapeHtml(waveSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Hard dependencies</small><div>${escapeHtml(diagnostics.hardDependencyCount ?? diagnostics.hard_dependency_count ?? 0)}</div></div>
            <div class="detail-item"><small class="muted">Blocking conflicts</small><div>${escapeHtml(diagnostics.blockingConflictCount ?? diagnostics.blocking_conflict_count ?? 0)}</div></div>
            <div class="detail-item"><small class="muted">Critical path</small><div>${escapeHtml(diagnostics.criticalPathLength ?? diagnostics.critical_path_length ?? '-')}</div></div>
          </div>
          ${underutilized ? `<p class="muted">Reason: ${escapeHtml(diagnostics.hardDependencyCount ?? 0)} hard deps + ${escapeHtml(diagnostics.blockingConflictCount ?? 0)} blocking conflicts.</p>` : ''}
        </div>
      `;
    }

    function collectOptimizerReasonItems(diagnostics) {
      const lightweight = diagnosticObject(diagnostics?.lightweightContract || diagnostics?.lightweight_contract);
      const rewrite = diagnosticObject(diagnostics?.maximizeSafeRewrite || diagnostics?.maximize_safe_rewrite);
      const skippedEdges = diagnosticList(lightweight.skippedEdges || lightweight.skipped_edges);
      const preservedHardBlockers = diagnosticList(rewrite.preservedHardBlockers || rewrite.preserved_hard_blockers);
      return [
        ...skippedEdges.map((edge) => ({
          type: edge.reason || edge.skipReason || edge.skip_reason || 'skipped_edge',
          message: edge.message || edge.reasonMessage || edge.reason_message || '',
          packageIds: [edge.upstreamPackageId || edge.upstream_package_id, edge.downstreamPackageId || edge.downstream_package_id].filter(Boolean),
          count: 1,
        })),
        ...preservedHardBlockers.map((blocker) => ({
          type: blocker.preservationReason || blocker.preservation_reason || blocker.reason || 'preserved_hard_blocker',
          message: blocker.message || blocker.reason || '',
          packageIds: [blocker.leftPackageId || blocker.left_package_id, blocker.rightPackageId || blocker.right_package_id].filter(Boolean),
          count: 1,
        })),
      ];
    }

    function renderTopSerializationReasons(diagnostics) {
      if (!diagnostics) return '';
      const reasonMap = new Map();
      const addReason = (item) => {
        const type = item.type || item.reason || item.message || 'serialization_reason';
        const existing = reasonMap.get(type) || { type, count: 0, messages: [], packageIds: new Set(), path: item.path || null };
        existing.count += diagnosticEdgeCount(item);
        const message = item.message || item.reason || '';
        if (message && existing.messages.length < 3) existing.messages.push(message);
        diagnosticPackageIds(item).forEach((packageId) => existing.packageIds.add(packageId));
        if (!existing.path && item.path) existing.path = item.path;
        reasonMap.set(type, existing);
      };
      diagnosticList(diagnostics.bottlenecks).forEach(addReason);
      collectOptimizerReasonItems(diagnostics).forEach(addReason);
      const reasons = [...reasonMap.values()].sort((left, right) => right.count - left.count).slice(0, 5);
      if (!reasons.length) return '';
      return `
        <details open>
          <summary>Top serialization reasons / 串行原因 Top ${escapeHtml(reasons.length)}</summary>
          <div class="artifact-list">
            ${reasons.map((reason) => `
              <article class="artifact stage-card">
                <div class="row spread">
                  <strong>${escapeHtml(normalizedSerializationReasonLabel(reason.type))}</strong>
                  <span class="badge neutral">${escapeHtml(reason.count)} hit${reason.count === 1 ? '' : 's'}</span>
                </div>
                ${reason.messages.length ? `<div class="work-item-rich-text muted">${renderDisplayText(reason.messages[0])}</div>` : ''}
                ${reason.path ? `<div class="workflow-table-mono muted">${escapeHtml(reason.path)}</div>` : ''}
                ${reason.packageIds.size ? `<div class="muted">Packages: ${escapeHtml([...reason.packageIds].slice(0, 8).join(', '))}</div>` : ''}
              </article>
            `).join('')}
          </div>
        </details>
      `;
    }

    function renderDiagnosticEdge(edge) {
      const upstream = edge.upstreamPackageId || edge.upstream_package_id || edge.leftPackageId || edge.left_package_id || '-';
      const downstream = edge.downstreamPackageId || edge.downstream_package_id || edge.rightPackageId || edge.right_package_id || '-';
      const reason = edge.reason || edge.preservationReason || edge.preservation_reason || edge.message || '';
      return `<li><span class="workflow-table-mono">${escapeHtml(upstream)} → ${escapeHtml(downstream)}</span>${reason ? ` <span class="muted">${escapeHtml(normalizedSerializationReasonLabel(reason))}</span>` : ''}</li>`;
    }

    function renderOptimizationEdgeDiagnostics(diagnostics) {
      if (!diagnostics) return '';
      const lightweight = diagnosticObject(diagnostics.lightweightContract || diagnostics.lightweight_contract);
      const rewrite = diagnosticObject(diagnostics.maximizeSafeRewrite || diagnostics.maximize_safe_rewrite);
      const transformedEdges = diagnosticList(lightweight.transformedEdges || lightweight.transformed_edges);
      const skippedEdges = diagnosticList(lightweight.skippedEdges || lightweight.skipped_edges);
      const downgradedConflicts = diagnosticList(rewrite.downgradedConflicts || rewrite.downgraded_conflicts);
      const preservedHardBlockers = diagnosticList(rewrite.preservedHardBlockers || rewrite.preserved_hard_blockers);
      const total = transformedEdges.length + skippedEdges.length + downgradedConflicts.length + preservedHardBlockers.length;
      if (!total) return '';
      return `
        <div class="callout stack">
          <div>
            <strong>Edge optimization diagnostics / Edge softening 诊断</strong>
            <p class="muted">展示哪些 dependency/conflict 已被安全 softening 或 downgrade，以及哪些仍必须保持 hard。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Edges softened</small><div>${escapeHtml(transformedEdges.length)}</div></div>
            <div class="detail-item"><small class="muted">Edges skipped</small><div>${escapeHtml(skippedEdges.length)}</div></div>
            <div class="detail-item"><small class="muted">Conflicts downgraded</small><div>${escapeHtml(downgradedConflicts.length)}</div></div>
            <div class="detail-item"><small class="muted">Hard blockers kept</small><div>${escapeHtml(preservedHardBlockers.length)}</div></div>
          </div>
          ${transformedEdges.length ? `<details><summary>Softened edges</summary><ul>${transformedEdges.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
          ${skippedEdges.length ? `<details open><summary>Skipped edges / cannot soften</summary><ul>${skippedEdges.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
          ${downgradedConflicts.length ? `<details><summary>Downgraded conflicts</summary><ul>${downgradedConflicts.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
          ${preservedHardBlockers.length ? `<details open><summary>Preserved hard blockers</summary><ul>${preservedHardBlockers.slice(0, 20).map(renderDiagnosticEdge).join('')}</ul></details>` : ''}
        </div>
      `;
    }

    function renderParallelizationDiagnostics(diagnostics) {
      if (!diagnostics) return '';
      const waveSizes = parallelizationWaveSizes(diagnostics);
      const bottlenecks = diagnosticList(diagnostics.bottlenecks);
      const suggestions = diagnosticList(diagnostics.suggestions);
      return `
        <div class="callout stack">
          <div>
            <strong>Plan parallelization diagnostics / 并行诊断</strong>
            <p class="muted">解释编译后的 Wave 宽度、利用率，以及哪些依赖/资源/人工门禁限制了并行。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Max parallelism</small><div>${escapeHtml(diagnostics.maxParallelism ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Actual max wave width</small><div>${escapeHtml(parallelizationMaxWaveSize(diagnostics, waveSizes) || '-')}</div></div>
            <div class="detail-item"><small class="muted">Wave sizes</small><div>${escapeHtml(waveSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Average wave size</small><div>${escapeHtml(diagnostics.averageWaveSize ?? diagnostics.average_wave_size ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Utilization</small><div>${escapeHtml(diagnostics.parallelismUtilization ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Critical path</small><div>${escapeHtml(diagnostics.criticalPathLength ?? '-')}</div></div>
            <div class="detail-item"><small class="muted">Hard / Soft deps</small><div>${escapeHtml(`${diagnostics.hardDependencyCount ?? 0} / ${diagnostics.softDependencyCount ?? 0}`)}</div></div>
            <div class="detail-item"><small class="muted">Blocking / warning conflicts</small><div>${escapeHtml(`${diagnostics.blockingConflictCount ?? 0} / ${diagnostics.warningConflictCount ?? 0}`)}</div></div>
          </div>
          ${renderTopSerializationReasons(diagnostics)}
          ${bottlenecks.length ? `<details><summary>Raw bottlenecks / 原始瓶颈</summary>${renderRichListItems(bottlenecks.map((item) => `${normalizedSerializationReasonLabel(item.type || item.reason)}: ${item.message || item.reason || ''}`))}</details>` : ''}
          ${suggestions.length ? `<details open><summary>Suggestions / 优化建议</summary>${renderRichListItems(suggestions.map((item) => `${item.type || 'suggestion'}: ${item.message || ''}`))}</details>` : ''}
        </div>
      `;
    }

    function optimizationWaveSizes(optimization) {
      return optimization?.waveSizes || optimization?.wave_sizes || (optimization?.waves || []).map((wave) => wave.size ?? (wave.packageIds || wave.package_ids || []).length);
    }

    function renderParallelizationOptimizationComparison(before, after) {
      if (!before && !after) return '';
      const beforeSizes = optimizationWaveSizes(before);
      const afterSizes = optimizationWaveSizes(after);
      const beforeCount = before?.waveCount ?? before?.wave_count ?? beforeSizes.length;
      const afterCount = after?.waveCount ?? after?.wave_count ?? afterSizes.length;
      const beforeMax = before?.maxWaveSize ?? before?.max_wave_size ?? (beforeSizes.length ? Math.max(...beforeSizes) : 0);
      const afterMax = after?.maxWaveSize ?? after?.max_wave_size ?? (afterSizes.length ? Math.max(...afterSizes) : 0);
      return `
        <div class="callout stack">
          <div>
            <strong>Before / After optimization waves</strong>
            <p class="muted">对比优化前后的 wave 数量和实际 wave 宽度；运行时仍会继续遵守 hard deps、human gate、资源锁和 maxParallel。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Before waves</small><div>${escapeHtml(beforeCount || '-')}</div></div>
            <div class="detail-item"><small class="muted">Before sizes</small><div>${escapeHtml(beforeSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">Before max width</small><div>${escapeHtml(beforeMax || '-')}</div></div>
            <div class="detail-item"><small class="muted">After waves</small><div>${escapeHtml(afterCount || '-')}</div></div>
            <div class="detail-item"><small class="muted">After sizes</small><div>${escapeHtml(afterSizes.join(', ') || '-')}</div></div>
            <div class="detail-item"><small class="muted">After max width</small><div>${escapeHtml(afterMax || '-')}</div></div>
          </div>
        </div>
      `;
    }

    function previewExecutionPlan(preview) {
      return preview?.executionPlan || preview?.execution_plan || null;
    }

    function executionPlanPackages(preview) {
      const plan = previewExecutionPlan(preview);
      return diagnosticList(plan?.packages);
    }

    function packageIdentity(packageItem) {
      return packageItem?.id || packageItem?.packageId || packageItem?.package_id || packageItem?.workPackageId || packageItem?.work_package_id || '-';
    }

    function packageDisplayName(packageItem) {
      return packageItem?.title || packageItem?.name || packageIdentity(packageItem);
    }

    function uniqueStrings(values) {
      return [...new Set(diagnosticList(values).filter(Boolean).map((value) => String(value)))];
    }

    function packageOwnershipPaths(packageItem) {
      const metadata = diagnosticObject(packageItem?.metadata);
      const hints = diagnosticObject(packageItem?.isolationHints || packageItem?.isolation_hints);
      const hintMetadata = diagnosticObject(hints.metadata);
      const executionPlanHints = diagnosticObject(hints.executionPlan || hints.execution_plan);
      const sources = [packageItem, metadata, hintMetadata, executionPlanHints];
      const pick = (key, snakeKey) => uniqueStrings(sources.flatMap((source) => diagnosticList(source?.[key] || source?.[snakeKey])));
      return {
        ownedPaths: pick('ownedPaths', 'owned_paths'),
        readOnlyPaths: pick('readOnlyPaths', 'read_only_paths'),
        mustNotModify: pick('mustNotModify', 'must_not_modify'),
      };
    }

    function isManifestLikePath(path) {
      const normalized = String(path || '').replaceAll('\\', '/').toLowerCase();
      return /(^|\/)(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb|requirements\.txt|pyproject\.toml|poetry\.lock|cargo\.toml|cargo\.lock|go\.mod|go\.sum|gemfile|gemfile\.lock)$/.test(normalized);
    }

    function conflictPathFromReason(reason) {
      const text = String(reason || '');
      const markers = [
        'Manifest/lockfile path requires serialized ownership:',
        'Both packages own overlapping path:',
        'Shared broad affected path:',
        'shared path:',
      ];
      for (const marker of markers) {
        const index = text.toLowerCase().indexOf(marker.toLowerCase());
        if (index >= 0) return text.slice(index + marker.length).trim().replace(/[.。]$/, '');
      }
      return null;
    }

    function deriveSharedManifestOwnership(preview) {
      const groups = new Map();
      const ensureGroup = (path) => {
        if (!groups.has(path)) groups.set(path, { path, ownedBy: new Set(), readOnlyBy: new Set(), mustNotModifyBy: new Set(), conflictPackages: new Set() });
        return groups.get(path);
      };
      executionPlanPackages(preview).forEach((packageItem) => {
        const label = `${packageIdentity(packageItem)} · ${packageDisplayName(packageItem)}`;
        const paths = packageOwnershipPaths(packageItem);
        paths.ownedPaths.filter(isManifestLikePath).forEach((path) => ensureGroup(path).ownedBy.add(label));
        paths.readOnlyPaths.filter(isManifestLikePath).forEach((path) => ensureGroup(path).readOnlyBy.add(label));
        paths.mustNotModify.filter(isManifestLikePath).forEach((path) => ensureGroup(path).mustNotModifyBy.add(label));
      });
      diagnosticList(previewExecutionPlan(preview)?.conflictEdges || previewExecutionPlan(preview)?.conflict_edges).forEach((conflict) => {
        const path = conflictPathFromReason(conflict.reason);
        if (!path || !isManifestLikePath(path)) return;
        const group = ensureGroup(path);
        [conflict.leftPackageId || conflict.left_package_id, conflict.rightPackageId || conflict.right_package_id].filter(Boolean).forEach((packageId) => {
          group.conflictPackages.add(packageId);
          if (!group.ownedBy.size) group.ownedBy.add(packageId);
        });
      });
      return [...groups.values()].filter((group) => group.ownedBy.size > 1 || group.conflictPackages.size > 1);
    }

    function renderSharedManifestOwnership(preview) {
      const groups = deriveSharedManifestOwnership(preview);
      if (!groups.length) return '';
      return `
        <div class="callout stack warn">
          <div>
            <strong>Shared manifest / lockfile ownership</strong>
            <p class="muted">这些 dependency/config 文件被多个 package 共同 owned，可能导致 maximize_safe 仍然串行。</p>
          </div>
          <div class="artifact-list">
            ${groups.map((group) => `
              <article class="artifact stage-card">
                <div class="row spread">
                  <strong class="workflow-table-mono">${escapeHtml(group.path)}</strong>
                  <span class="badge warn">shared owned</span>
                </div>
                <div class="detail-grid">
                  <div class="detail-item"><small class="muted">Owned by</small><div>${escapeHtml([...group.ownedBy].join(', ') || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Read-only by</small><div>${escapeHtml([...group.readOnlyBy].join(', ') || '-')}</div></div>
                  <div class="detail-item"><small class="muted">Must not modify by</small><div>${escapeHtml([...group.mustNotModifyBy].join(', ') || '-')}</div></div>
                </div>
              </article>
            `).join('')}
          </div>
        </div>
      `;
    }

    function renderPreviewConflictEdges(preview) {
      const conflicts = diagnosticList(previewExecutionPlan(preview)?.conflictEdges || previewExecutionPlan(preview)?.conflict_edges);
      if (!conflicts.length) return '';
      return `
        <details open class="callout stack">
          <summary>Execution plan conflict edges / 冲突边</summary>
          <div class="artifact-list">
            ${conflicts.slice(0, 30).map((conflict) => `
              <article class="artifact stage-card">
                <div class="row spread">
                  <strong>${escapeHtml(conflict.leftPackageId || conflict.left_package_id || '-')} ↔ ${escapeHtml(conflict.rightPackageId || conflict.right_package_id || '-')}</strong>
                  <span class="badge ${badgeClass(conflict.severity || 'warning')}">${escapeHtml(conflict.severity || 'warning')}</span>
                </div>
                <small class="muted">${escapeHtml(conflict.conflictType || conflict.conflict_type || 'conflict')}</small>
                <div class="work-item-rich-text">${renderDisplayText(conflict.reason || '')}</div>
              </article>
            `).join('')}
          </div>
          ${conflicts.length > 30 ? `<p class="muted">Only first 30 conflict edges are shown. Full payload remains in Preview JSON.</p>` : ''}
        </details>
      `;
    }

    function renderWorkItemReparallelizationPreview() {
      const preview = state.selectedWorkItemReparallelizationPreview;
      if (!preview) return '';
      const executionPlan = preview.executionPlan || preview.execution_plan || null;
      const diagnostics = preview.diagnostics || executionPlan?.parallelizationDiagnostics || executionPlan?.parallelization_diagnostics || null;
      const parallelizationMode = executionPlan?.parallelizationMode || executionPlan?.parallelization_mode || diagnostics?.parallelizationMode || 'maximize_safe';
      const changes = diagnosticList(preview.changes);
      return `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">PLAN reparallelization</span>
              <h3>重新并行化 Plan 预览</h3>
              <p class="muted">调用 /reparallelize 重新编译当前 Plan 的 execution DAG；preview-only 不会创建任务或新 Plan 版本。</p>
            </div>
            <span class="badge ${badgeClass(preview.persisted ? 'persisted' : 'preview')}">${preview.persisted ? 'persisted' : 'preview-only'}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Source plan</small><div class="workflow-table-mono">${escapeHtml(shortId(preview.sourcePlanId || preview.source_plan_id || '-'))}</div></div>
            <div class="detail-item"><small class="muted">Result plan</small><div class="workflow-table-mono">${escapeHtml(shortId(preview.planId || preview.plan_id || '-'))}</div></div>
            <div class="detail-item"><small class="muted">Mode</small><div>${escapeHtml(parallelizationModeLabel(parallelizationMode))}</div></div>
            <div class="detail-item"><small class="muted">Changes</small><div>${escapeHtml(changes.length)}</div></div>
          </div>
          ${renderParallelCapacityCallout(parallelizationMode, diagnostics)}
          ${renderParallelizationOptimizationComparison(preview.beforeOptimization || preview.before_optimization, preview.afterOptimization || preview.after_optimization)}
          ${renderParallelizationDiagnostics(diagnostics)}
          ${renderOptimizationEdgeDiagnostics(diagnostics)}
          ${renderPreviewConflictEdges({ executionPlan })}
          ${changes.length ? `<details open><summary>Plan changes / 变更摘要</summary>${renderRichListItems(changes.map((change) => `${change.type || change.kind || 'change'}: ${change.message || change.summary || formatPayload(change)}`))}</details>` : ''}
          <details>
            <summary>Reparallelize JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(preview))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemMaterializationPreview() {
      const target = document.querySelector('#work-item-materialization-preview');
      if (!target) return;
      const preview = state.selectedWorkItemMaterializationPreview;
      const previewError = state.selectedWorkItemMaterializationPreviewError;
      if (previewError) {
        target.innerHTML = `
          ${renderWorkItemReparallelizationPreview()}
          <section class="work-item-module danger">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">Step 4</span>
                <h3>Execution & Delivery / 物化与执行</h3>
                <p class="muted">物化预览未写入任何任务。请处理以下问题后重试。</p>
              </div>
            </div>
            <p>${escapeHtml(previewError)}</p>
          </section>
        `;
        return;
      }
      if (!preview) {
        target.innerHTML = renderWorkItemReparallelizationPreview();
        return;
      }
      const taskSpecs = preview.task_specs || [];
      const dependencies = preview.dependencies || [];
      const warnings = preview.warnings || [];
      const diagnostics = preview.parallelizationDiagnostics || preview.parallelization_diagnostics || preview.parallelization_policy?.parallelizationDiagnostics || null;
      const parallelizationMode = preview.parallelizationMode || preview.parallelization_mode || preview.parallelization_policy?.parallelizationMode || 'balanced';
      const beforeOptimization = preview.beforeOptimization || preview.before_optimization || preview.executionPlan?.beforeOptimization || preview.execution_plan?.beforeOptimization || null;
      const afterOptimization = preview.afterOptimization || preview.after_optimization || preview.executionPlan?.afterOptimization || preview.execution_plan?.afterOptimization || null;
      target.innerHTML = `
        ${renderWorkItemReparallelizationPreview()}
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Step 4</span>
              <h3>Execution & Delivery / 物化预览</h3>
              <p class="muted">仅预览即将创建的任务规格和依赖关系，不会写入 Task 或关联记录。</p>
            </div>
            <span class="badge neutral">${escapeHtml(taskSpecs.length)} tasks</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Parallelization mode</small><div>${escapeHtml(parallelizationModeLabel(parallelizationMode))}</div></div>
            <div class="detail-item"><small class="muted">Task Specs</small><div>${escapeHtml(taskSpecs.length)}</div></div>
            <div class="detail-item"><small class="muted">Dependencies</small><div>${escapeHtml(dependencies.length)}</div></div>
            <div class="detail-item"><small class="muted">Warnings</small><div>${escapeHtml(warnings.length)}</div></div>
          </div>
          <p class="muted">${escapeHtml(parallelizationModeDescription(parallelizationMode))}</p>
          ${renderParallelCapacityCallout(parallelizationMode, diagnostics)}
          ${renderParallelizationOptimizationComparison(beforeOptimization, afterOptimization)}
          ${renderParallelizationDiagnostics(diagnostics)}
          ${renderOptimizationEdgeDiagnostics(diagnostics)}
          ${renderSharedManifestOwnership(preview)}
          ${renderPreviewConflictEdges(preview)}
          ${renderMaterializationPreviewParallelBoard(taskSpecs)}
          ${dependencies.length ? `<div><strong>Dependencies</strong><ul>${dependencies.map((dependency) => `
            <li>${escapeHtml(dependency.upstream_task_key || dependency.source_upstream_plan_step_id || '-')} → ${escapeHtml(dependency.downstream_task_key || dependency.source_downstream_plan_step_id || '-')} <span class="muted">${escapeHtml(dependency.dependency_type || '')}</span></li>
          `).join('')}</ul></div>` : '<p class="muted">无任务依赖。</p>'}
          ${warnings.length ? `<div><strong>Warnings</strong>${renderRichListItems(warnings)}</div>` : ''}
          <details>
            <summary>Preview JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(preview))}</pre>
          </details>
        </section>
      `;
    }

    function renderExecutionRunProgressSummary(execution) {
      if (!execution) return '';
      const selectedTaskIds = executionTaskIdList(execution.selectedTaskIds || execution.selected_task_ids);
      if (!selectedTaskIds.length) return '';
      const blockedDetails = executionTaskIdList(execution.blockedTaskDetails || execution.blocked_task_details);
      const waiting = { dependencies: 0, human: 0, resource: 0, capacity: 0, other: 0 };
      blockedDetails.forEach((item) => {
        const category = executionWaitingCategory(item.reason);
        waiting[category] = (waiting[category] || 0) + 1;
      });
      const running = executionTaskIdList(execution.runningTaskIds || execution.running_task_ids).length;
      const succeeded = executionTaskIdList(execution.succeededTaskIds || execution.succeeded_task_ids).length;
      const failed = executionTaskIdList(execution.failedTaskIds || execution.failed_task_ids).length;
      const total = selectedTaskIds.length;
      const statusText = execution.status ? ` · ${execution.status}` : '';
      return `
        <div class="callout stack">
          <div>
            <strong>执行计划进度${escapeHtml(statusText)}</strong>
            <p class="muted">已纳入执行的任务会保持原主状态；未 ready 的 CREATED 任务按依赖和调度条件自动续跑。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">已完成</small><div>${escapeHtml(succeeded)} / ${escapeHtml(total)}</div></div>
            <div class="detail-item"><small class="muted">执行中</small><div>${escapeHtml(running)}</div></div>
            <div class="detail-item"><small class="muted">失败</small><div>${escapeHtml(failed)}</div></div>
            <div class="detail-item"><small class="muted">等待依赖</small><div>${escapeHtml(waiting.dependencies || 0)}</div></div>
            <div class="detail-item"><small class="muted">等待 human gate</small><div>${escapeHtml(waiting.human || 0)}</div></div>
            <div class="detail-item"><small class="muted">等待资源锁</small><div>${escapeHtml(waiting.resource || 0)}</div></div>
            <div class="detail-item"><small class="muted">等待并发槽位</small><div>${escapeHtml(waiting.capacity || 0)}</div></div>
          </div>
        </div>
      `;
    }

    function executionRunActionLabel(action) {
      const labels = {
        wait_running_tasks: '等待运行任务',
        continue_ready_tasks: '继续执行批次',
        resolve_human_gate: '处理 human gate',
        release_or_wait_resource_lock: '等待/释放资源锁',
        retry_failed_tasks: '重试失败任务',
        cancel_available: '可取消执行',
        completed: '已完成',
        failed_terminal: '失败终态',
        no_action_available: '暂无可用操作',
      };
      return labels[action] || action || '-';
    }

    function blockedCategoryLabel(category) {
      const labels = {
        dependency: '依赖',
        resource: '资源锁',
        capacity: '并发容量',
        human: 'Human gate',
        hard_failed: '上游失败',
        unknown: '未知',
      };
      return labels[category] || category || '未知';
    }

    function renderExecutionRunTaskList(title, tasks) {
      const list = Array.isArray(tasks) ? tasks : [];
      if (!list.length) return '';
      return `
        <div>
          <strong>${escapeHtml(title)}</strong>
          <ul>${list.slice(0, 5).map((task) => `<li>${escapeHtml(task.title || task.id)} <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status || '-')}</span></li>`).join('')}</ul>
          ${list.length > 5 ? `<p class="muted">另有 ${escapeHtml(list.length - 5)} 个任务。</p>` : ''}
        </div>
      `;
    }

    function renderExecutionRunDetailPanel(detail) {
      if (!detail?.execution) return renderExecutionRunProgressSummary(state.selectedWorkItemExecutionRun);
      const execution = detail.execution;
      const nextAction = detail.nextAction || detail.next_action || {};
      const blockedDetails = detail.blockedDetails || detail.blocked_details || [];
      const humanGates = detail.humanGates || detail.human_gates || [];
      const resourceLocks = detail.resourceLocks || detail.resource_locks || [];
      const retryableTaskIds = detail.retryableTaskIds || detail.retryable_task_ids || [];
      const total = (detail.tasks || []).length || executionTaskIdList(execution.selectedTaskIds || execution.selected_task_ids).length;
      const runId = execution.executionRunId || execution.execution_run_id || execution.workflowId || execution.workflow_id || '-';
      const nextActionTargetType = nextAction.targetType || nextAction.target_type || null;
      const nextActionTargetIds = Array.isArray(nextAction.targetIds || nextAction.target_ids)
        ? nextAction.targetIds || nextAction.target_ids
        : [];
      const nextActionEnabled = Boolean(nextAction.enabled);
      const nextActionRequiresHumanApproval = Boolean(nextAction.requiresHumanApproval || nextAction.requires_human_approval);
      const nextActionMeta = [
        nextActionTargetType ? `Target: ${nextActionTargetType}` : null,
        nextActionTargetIds.length ? `IDs: ${nextActionTargetIds.slice(0, 3).map((id) => shortId(id)).join(', ')}${nextActionTargetIds.length > 3 ? ` +${nextActionTargetIds.length - 3}` : ''}` : null,
        nextActionEnabled ? 'Enabled' : 'Blocked',
        nextActionRequiresHumanApproval ? 'Requires human approval' : null,
      ].filter(Boolean);
      const canContinue = Boolean(detail.continuable) && !state.workItemActionPending;
      const canCancel = Boolean(detail.cancellable) && !state.workItemActionPending;
      const canRetry = retryableTaskIds.length > 0 && !state.workItemActionPending;
      const categoryBadges = blockedDetails.length
        ? `<div class="task-parallel-badges">${blockedDetails.slice(0, 8).map((item) => `<span class="badge ${item.category === 'resource' || item.category === 'human' ? 'warn' : 'neutral'}">${escapeHtml(blockedCategoryLabel(item.category))}: ${escapeHtml(shortId(item.taskId || item.task_id || '-'))}</span>`).join('')}</div>`
        : '<p class="muted">当前没有 blocked detail。</p>';
      return `
        <section class="work-item-module work-item-module--soft">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Execution Run</span>
              <h3>Execution Run 控制面</h3>
              <p class="muted">后端聚合当前 run 状态、阻塞原因和下一步动作，UI 不再自行拼接多组底层接口。</p>
            </div>
            <span class="badge ${badgeClass(execution.status)}">${escapeHtml(execution.status || '-')}</span>
          </div>
          <div class="callout stack">
            <div>
              <strong>Next action：${escapeHtml(executionRunActionLabel(nextAction.action))}</strong>
              <p class="muted">${escapeHtml(nextAction.reason || nextAction.label || '暂无下一步说明。')}</p>
              ${nextActionMeta.length ? `<p class="muted">${escapeHtml(nextActionMeta.join(' · '))}</p>` : ''}
            </div>
            <div class="work-item-action-bar">
              <button type="button" data-work-item-execution-continue ${canContinue ? '' : 'disabled'}>Continue</button>
              <button type="button" class="secondary" data-work-item-execution-retry ${canRetry ? '' : 'disabled'}>Retry failed</button>
              <button type="button" class="secondary" data-work-item-execution-cancel ${canCancel ? '' : 'disabled'}>Cancel</button>
            </div>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Run</small><div>${escapeHtml(shortId(runId))}</div></div>
            <div class="detail-item"><small class="muted">Tasks</small><div>${escapeHtml(total)}</div></div>
            <div class="detail-item"><small class="muted">Running</small><div>${escapeHtml((detail.running || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Succeeded</small><div>${escapeHtml((detail.succeeded || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Failed</small><div>${escapeHtml((detail.failed || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Blocked</small><div>${escapeHtml((detail.blocked || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Human gates</small><div>${escapeHtml(humanGates.length)}</div></div>
            <div class="detail-item"><small class="muted">Resource locks</small><div>${escapeHtml(resourceLocks.length)}</div></div>
          </div>
          ${categoryBadges}
          ${renderExecutionRunTaskList('Running tasks', detail.running)}
          ${renderExecutionRunTaskList('Blocked tasks', detail.blocked)}
          ${humanGates.length ? `<details><summary>Related human gates</summary><ul>${humanGates.map((gate) => `<li>${escapeHtml(gate.id)} <span class="badge ${badgeClass(gate.status)}">${escapeHtml(gate.status)}</span> ${escapeHtml(gate.risk_reason || '')}</li>`).join('')}</ul></details>` : ''}
          ${renderResourceLocks(resourceLocks, { title: 'Related resource locks' })}
        </section>
      `;
    }

    function renderWorkItemExecutionRunPanel() {
      return renderExecutionRunDetailPanel(state.selectedWorkItemExecutionDetail);
    }

    function renderWorkItemMaterializedTasks() {
      const target = document.querySelector('#work-item-materialized-tasks');
      if (!target) return;
      const map = state.selectedWorkItemExecutionMap;
      const entries = map?.entries || [];
      if (!selectedWorkItemPlanId()) {
        target.innerHTML = '';
        return;
      }
      const materializedEntries = entries.filter((entry) => entry.task || (entry.pipeline_steps || []).length);
      const autoStartError = state.selectedWorkItemAutoStartError;
      const autoStartErrorCallout = autoStartError ? `
        <div class="callout bad"><strong>自动执行启动失败：</strong>${escapeHtml(autoStartError.reason || '未知错误')}<br><span>Plan 已物化，但自动启动执行工作流失败。请检查 Temporal / worker 状态后手动启动执行。</span></div>
      ` : '';
      if (!materializedEntries.length) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">Execution</span>
                <h3>分拆任务详情</h3>
                <p class="muted">Plan 尚未物化为 Task。物化后这里会显示拆分任务详情。</p>
              </div>
            </div>
            ${autoStartErrorCallout}
          </section>
        `;
        return;
      }
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">Execution</span>
              <h3>分拆任务详情</h3>
              <p class="muted">直接查看当前 WorkItem 物化出的 Task、Pipeline Step、指令和执行状态。</p>
            </div>
            <span class="badge neutral">${escapeHtml(materializedEntries.length)} tasks</span>
          </div>
          ${autoStartErrorCallout}
          ${renderWorkItemExecutionRunPanel()}
          <div class="callout stack">
            <div>
              <strong>WorkItem 执行工作流</strong>
              <p class="muted">执行工作流会按依赖选择可执行批次，每批任务完成后先集成 PatchSet，再启动下游批次。预检只展示当前可执行批次，不会启动任务。</p>
            </div>
            <div class="work-item-action-bar">
              <button type="button" class="secondary" data-work-item-plan-start-ready-dry-run ${state.workItemActionPending ? 'disabled' : ''}>预检可执行批次</button>
              <button type="button" data-work-item-plan-start-ready ${state.workItemActionPending ? 'disabled' : ''}>启动执行工作流</button>
            </div>
          </div>
          ${renderMaterializedDependencyOverview(materializedEntries)}
          ${renderMaterializedTaskParallelBoard(materializedEntries, state.selectedWorkItemExecutionPlan)}
        </section>
      `;
    }

    function packageDisplayId(packageItem) {
      return packageItem?.packageId || packageItem?.id || '-';
    }

    function packageTitle(packageItem) {
      const hints = packageItem?.isolationHints || {};
      const metadata = hints.metadata || packageItem?.metadata || {};
      return packageItem?.title || metadata.title || metadata.stepTitle || packageDisplayId(packageItem);
    }

    function packageLookup(plan) {
      return new Map((plan?.packages || []).map((packageItem) => [packageDisplayId(packageItem), packageItem]));
    }

    function packageWaveId(packageItem) {
      return packageItem?.waveId || packageItem?.executionWaveId || packageItem?.execution_wave_id || packageItem?.isolationHints?.waveId || packageItem?.isolationHints?.executionPlan?.waveId || 'unassigned';
    }

    function packageParallelGroup(packageItem) {
      const executionHints = packageItem?.isolationHints?.executionPlan || packageItem?.isolation_hints?.executionPlan || {};
      return packageItem?.parallelGroup || packageItem?.parallel_group || executionHints.parallelGroup || executionHints.parallel_group || 'ungrouped';
    }

    function parallelGroupLabel(groupId) {
      if (!groupId || groupId === 'ungrouped' || groupId === 'unassigned') return 'Ungrouped / serial';
      return `Group ${groupId}`;
    }

    function groupItemsByParallelGroup(items, groupAccessor) {
      const groups = new Map();
      (items || []).forEach((item) => {
        const groupId = groupAccessor(item) || 'ungrouped';
        if (!groups.has(groupId)) groups.set(groupId, []);
        groups.get(groupId).push(item);
      });
      return [...groups.entries()].map(([groupId, groupItems]) => ({
        groupId,
        items: groupItems,
        isParallel: groupItems.length > 1 && groupId !== 'ungrouped',
      }));
    }

    function executionPlanWaves(plan) {
      const packages = plan?.packages || [];
      const packageMap = new Map(packages.map((packageItem) => [packageDisplayId(packageItem), packageItem]));
      const waves = [];
      const seenPackages = new Set();
      (plan?.waves || []).forEach((wave, index) => {
        const waveId = wave.id || wave.waveId || `wave-${index}`;
        const packageIds = wave.packageIds || wave.package_ids || [];
        const wavePackages = packageIds.map((packageId) => packageMap.get(packageId)).filter(Boolean);
        wavePackages.forEach((packageItem) => seenPackages.add(packageDisplayId(packageItem)));
        waves.push({
          waveId,
          index: Number.isFinite(Number(wave.index)) ? Number(wave.index) : index,
          maxParallelism: wave.maxParallelism || wave.max_parallelism || null,
          packages: wavePackages,
          groups: groupItemsByParallelGroup(wavePackages, packageParallelGroup),
        });
      });
      const fallbackGroups = new Map();
      packages.forEach((packageItem) => {
        const packageId = packageDisplayId(packageItem);
        if (seenPackages.has(packageId)) return;
        const waveId = packageWaveId(packageItem);
        if (!fallbackGroups.has(waveId)) fallbackGroups.set(waveId, []);
        fallbackGroups.get(waveId).push(packageItem);
      });
      fallbackGroups.forEach((wavePackages, waveId) => {
        waves.push({
          waveId,
          index: waves.length,
          maxParallelism: null,
          packages: wavePackages,
          groups: groupItemsByParallelGroup(wavePackages, packageParallelGroup),
        });
      });
      return waves.sort((left, right) => left.index - right.index || String(left.waveId).localeCompare(String(right.waveId)));
    }

    function groupTaskSpecsByWaveAndParallelGroup(taskSpecs) {
      const waveGroups = new Map();
      (taskSpecs || []).forEach((spec) => {
        const waveId = spec.executionWaveId || spec.execution_wave_id || 'unassigned';
        if (!waveGroups.has(waveId)) waveGroups.set(waveId, []);
        waveGroups.get(waveId).push(spec);
      });
      return [...waveGroups.entries()].map(([waveId, specs], index) => ({
        waveId,
        index,
        specs,
        groups: groupItemsByParallelGroup(specs, (spec) => spec.parallelGroup || spec.parallel_group || 'ungrouped'),
      }));
    }

    function enrichMaterializedEntriesWithExecutionPackage(entries, plan) {
      const packages = plan?.packages || [];
      const byPackageId = packageLookup(plan);
      const byTaskId = new Map(packages.filter((packageItem) => packageItem.materializedTaskId).map((packageItem) => [packageItem.materializedTaskId, packageItem]));
      return (entries || []).map((entry) => {
        const task = entry.task || {};
        const packageId = entry.link?.workPackageId || entry.link?.work_package_id || '';
        const packageItem = byPackageId.get(packageId) || byTaskId.get(task.id) || null;
        return {
          ...entry,
          executionPackage: packageItem,
          executionPackageId: packageDisplayId(packageItem) !== '-' ? packageDisplayId(packageItem) : packageId,
          executionPackageTitle: packageItem ? packageTitle(packageItem) : (entry.plan_step?.title || task.title || '未映射任务'),
          executionWaveId: packageItem ? packageWaveId(packageItem) : 'legacy',
          executionParallelGroup: packageItem ? packageParallelGroup(packageItem) : 'ungrouped',
          executionRole: packageItem?.role || entry.link?.role || '',
        };
      });
    }

    function materializedEntryDependencySummary(entry) {
      return entry.dependencySummary || entry.dependency_summary || {};
    }

    function materializedEntryUpstreamDependencies(entry) {
      return entry.upstreamDependencies || entry.upstream_dependencies || [];
    }

    function materializedEntryDownstreamDependencies(entry) {
      return entry.downstreamDependencies || entry.downstream_dependencies || [];
    }

    function dependencyRelatedTask(dependency) {
      return dependency.relatedTask || dependency.related_task || null;
    }

    function dependencyTaskLabel(taskId, task) {
      if (!task) return shortId(taskId || '-');
      return `${task.title || '未命名任务'} (${shortId(task.id || taskId)})`;
    }

    function materializedDependencyState(entry) {
      const task = entry.task || {};
      const status = task.status || entry.step_status || 'UNKNOWN';
      const summary = materializedEntryDependencySummary(entry);
      const upstreamTotal = Number(summary.upstreamTotal ?? summary.upstream_total ?? 0);
      const upstreamSatisfied = Number(summary.upstreamSatisfied ?? summary.upstream_satisfied ?? 0);
      const upstreamUnsatisfied = Number(summary.upstreamUnsatisfied ?? summary.upstream_unsatisfied ?? 0);
      const blockingReasons = entry.blocking_reasons || entry.blockingReasons || [];
      const executionState = executionRunTaskState(task.id);
      if (status === 'SUCCEEDED') return { key: 'succeeded', label: '已完成', badge: 'ok', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'BLOCKED_BY_RESOURCE_LOCK' || (entry.locks || []).length) return { key: 'resource_blocked', label: '等待资源锁', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'NEEDS_HUMAN' || status === 'WAITING_FOR_APPROVAL') return { key: 'gate_blocked', label: '等待人工审批', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'RETRY_LATER') return { key: 'retry_later', label: '稍后重试', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'RUNNING' || status === 'QUEUED') return { key: 'running', label: '执行中', badge: 'primary-soft', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (executionState?.blockedReason) return { key: `execution_${executionWaitingCategory(executionState.blockedReason)}`, label: `已纳入执行 · ${executionWaitingLabel(executionState.blockedReason)}`, badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (executionState?.included && status === 'CREATED') return { key: 'execution_scheduled', label: '已纳入执行 · 等待调度', badge: 'primary-soft', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (upstreamUnsatisfied > 0) return { key: 'dependency_blocked', label: `等待依赖 ${upstreamSatisfied}/${upstreamTotal}`, badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (blockingReasons.some((reason) => String(reason).toLowerCase().includes('human'))) return { key: 'gate_blocked', label: '等待人工审批', badge: 'warn', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      if (status === 'CREATED') return { key: 'ready', label: upstreamTotal ? `Ready ${upstreamSatisfied}/${upstreamTotal}` : 'Ready 可启动', badge: 'ok', upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
      return { key: 'other', label: status, badge: badgeClass(status), upstreamTotal, upstreamSatisfied, upstreamUnsatisfied };
    }

    function materializedDependencyCounts(entries) {
      const counts = { ready: 0, dependency_blocked: 0, gate_blocked: 0, resource_blocked: 0, retry_later: 0, running: 0, succeeded: 0, execution_dependencies: 0, execution_human: 0, execution_resource: 0, execution_capacity: 0, execution_scheduled: 0, other: 0 };
      (entries || []).forEach((entry) => {
        const key = materializedDependencyState(entry).key;
        counts[key] = (counts[key] || 0) + 1;
      });
      return counts;
    }

    function renderMaterializedDependencyOverview(entries) {
      const counts = materializedDependencyCounts(entries);
      return `
        <div class="callout stack">
          <div>
            <strong>依赖关系概览</strong>
            <p class="muted">Ready 表示当前可由执行工作流纳入下一批次；等待依赖的任务会显示还缺哪些上游任务。</p>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Ready 可启动</small><div>${escapeHtml(counts.ready)}</div></div>
            <div class="detail-item"><small class="muted">依赖阻塞</small><div>${escapeHtml(counts.dependency_blocked)}</div></div>
            <div class="detail-item"><small class="muted">等待资源锁</small><div>${escapeHtml(counts.resource_blocked + counts.execution_resource)}</div></div>
            <div class="detail-item"><small class="muted">等待人工</small><div>${escapeHtml(counts.gate_blocked + counts.execution_human)}</div></div>
            <div class="detail-item"><small class="muted">稍后重试</small><div>${escapeHtml(counts.retry_later)}</div></div>
            <div class="detail-item"><small class="muted">执行中</small><div>${escapeHtml(counts.running)}</div></div>
            <div class="detail-item"><small class="muted">已完成</small><div>${escapeHtml(counts.succeeded)}</div></div>
          </div>
        </div>
      `;
    }

    function renderMaterializedTaskDependencies(entry) {
      const upstreamDependencies = materializedEntryUpstreamDependencies(entry);
      const downstreamDependencies = materializedEntryDownstreamDependencies(entry);
      const state = materializedDependencyState(entry);
      if (!upstreamDependencies.length && !downstreamDependencies.length) {
        return '<p class="muted">无任务依赖，可作为根任务启动。</p>';
      }
      const upstreamItems = upstreamDependencies.map((dependency) => {
        const taskId = dependency.upstreamTaskId || dependency.upstream_task_id;
        const relatedTask = dependencyRelatedTask(dependency);
        const done = relatedTask?.status === 'SUCCEEDED';
        return `<li><span class="badge ${done ? 'ok' : 'warn'}">${done ? '✅ 已完成' : '⏳ 未完成'}</span> ${escapeHtml(dependencyTaskLabel(taskId, relatedTask))}</li>`;
      }).join('');
      const downstreamItems = downstreamDependencies.map((dependency) => {
        const taskId = dependency.downstreamTaskId || dependency.downstream_task_id;
        const relatedTask = dependencyRelatedTask(dependency);
        return `<li><span class="badge neutral">下游</span> ${escapeHtml(dependencyTaskLabel(taskId, relatedTask))}</li>`;
      }).join('');
      return `
        <div class="work-item-dependency-panel">
          <div class="work-item-package-meta">
            <span class="badge ${state.badge}">${escapeHtml(state.label)}</span>
            <span class="badge neutral">上游 ${escapeHtml(state.upstreamSatisfied)}/${escapeHtml(state.upstreamTotal)}</span>
            <span class="badge neutral">下游 ${escapeHtml(downstreamDependencies.length)}</span>
          </div>
          ${upstreamItems ? `<details ${state.key === 'dependency_blocked' ? 'open' : ''}><summary>上游依赖</summary><ul>${upstreamItems}</ul></details>` : ''}
          ${downstreamItems ? `<details><summary>下游任务</summary><ul>${downstreamItems}</ul></details>` : ''}
        </div>
      `;
    }

    function renderMaterializationPreviewParallelBoard(taskSpecs) {
      const waves = groupTaskSpecsByWaveAndParallelGroup(taskSpecs);
      if (!waves.length) return '<p class="muted">暂无任务规格。</p>';
      return `
        <div class="callout">
          <strong>并行执行提示</strong>
          <p class="muted">同一 Wave 表示同一依赖层；同一并行 Lane/Group 中的任务是候选并行执行项。实际启动还会受 human gate、资源锁和最大并行数限制。</p>
        </div>
        <div class="work-item-package-board">
          ${waves.map((wave) => `
            <section class="work-item-wave-column" data-preview-wave="${escapeHtml(wave.waveId)}">
              <div class="work-item-wave-header">
                <div>
                  <h4>Wave ${escapeHtml(wave.index + 1)}</h4>
                  <p class="muted">${escapeHtml(wave.waveId)}</p>
                </div>
                <span class="badge primary-soft">${escapeHtml(wave.specs.length)} tasks</span>
              </div>
              ${wave.groups.map((group) => `
                <div class="work-item-parallel-lane" data-preview-parallel-group="${escapeHtml(group.groupId)}">
                  <div class="work-item-parallel-lane-header">
                    <div>
                      <h5>${escapeHtml(parallelGroupLabel(group.groupId))}</h5>
                      <p class="muted">${group.isParallel ? 'Can run in parallel / 候选并行执行' : 'Single package lane / 单任务 Lane'}</p>
                    </div>
                    <span class="badge ${group.isParallel ? 'ok' : 'neutral'}">${group.isParallel ? 'parallel candidate' : 'single'}</span>
                  </div>
                  <div class="work-item-parallel-lane-grid">
                    ${group.items.map((spec) => `
                      <article class="artifact stage-card work-item-package-card ${group.isParallel ? 'work-item-package-card--parallel' : ''}">
                        <div class="row">
                          <div>
                            <strong>${escapeHtml(spec.title || '未命名任务')}</strong>
                            <p class="muted">${escapeHtml(spec.linkType || '-')} · Plan steps: ${escapeHtml((spec.sourcePlanStepIds || []).join(', ') || spec.planStepId || '-')}</p>
                          </div>
                          <span class="badge ${spec.humanGateRequired ? 'warn' : 'neutral'}">${spec.humanGateRequired ? 'Human gate' : 'No gate'}</span>
                        </div>
                        <div class="work-item-rich-text">${renderDisplayText(spec.description || '')}</div>
                        <div class="work-item-package-meta">
                          <span class="badge neutral">Wave ${escapeHtml(spec.executionWaveId || '-')}</span>
                          <span class="badge neutral">Group ${escapeHtml(spec.parallelGroup || 'ungrouped')}</span>
                          ${group.isParallel ? '<span class="badge ok">Can run in parallel</span>' : ''}
                          ${spec.integrationRequired ? '<span class="badge warn">Integration</span>' : ''}
                        </div>
                        <div class="detail-grid">
                          <div class="detail-item"><small class="muted">WorkPackage</small><div class="workflow-table-mono">${escapeHtml(spec.workPackageId || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Execution Wave</small><div>${escapeHtml(spec.executionWaveId || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Role / Group</small><div>${escapeHtml([spec.role, spec.parallelGroup].filter(Boolean).join(' / ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Integration</small><div>${escapeHtml(spec.integrationRequired ? 'required' : 'not required')}</div></div>
                          <div class="detail-item"><small class="muted">Affected Paths</small><div>${escapeHtml((spec.affectedPaths || []).join(', ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Required Capabilities</small><div>${escapeHtml((spec.requiredCapabilities || []).join(', ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Verification Strategy</small><div>${escapeHtml((spec.verificationStrategy || []).join(' / ') || '-')}</div></div>
                          <div class="detail-item"><small class="muted">Idempotency Key</small><div class="workflow-table-mono">${escapeHtml(spec.idempotencyKey || '-')}</div></div>
                        </div>
                      </article>
                    `).join('')}
                  </div>
                </div>
              `).join('')}
            </section>
          `).join('')}
        </div>
      `;
    }

    function renderMaterializedTaskCard(entry) {
      const task = entry.task || {};
      const pipelineSteps = entry.pipeline_steps || [];
      return `
        <article class="artifact stage-card ${escapeHtml(entry.step_status)}">
          <div class="row">
            <div>
              <strong>${escapeHtml(entry.plan_step?.step_key || '-')} · ${escapeHtml(entry.plan_step?.title || '未命名步骤')}</strong>
              <p class="muted">Task ${escapeHtml(task.id || '未创建')} · ${escapeHtml(task.title || '未命名任务')}</p>
            </div>
            <span class="badge ${badgeClass(task.status || entry.step_status)}">${escapeHtml(task.status || entry.step_status)}</span>
          </div>
          <div class="work-item-package-meta">
            <span class="badge neutral">Wave ${escapeHtml(entry.executionWaveId || 'legacy')}</span>
            <span class="badge neutral">Group ${escapeHtml(entry.executionParallelGroup || 'ungrouped')}</span>
            ${entry.executionRole ? `<span class="badge neutral">role ${escapeHtml(entry.executionRole)}</span>` : ''}
            <span class="badge ${materializedDependencyState(entry).badge}">${escapeHtml(materializedDependencyState(entry).label)}</span>
          </div>
          ${renderMaterializedTaskDependencies(entry)}
          ${renderResourceLocks(entry.locks || [])}
          <div class="work-item-rich-text muted">${renderDisplayText(entry.plan_step?.description || '')}</div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">WorkPackage</small><div class="workflow-table-mono">${escapeHtml(entry.executionPackageId || '-')}</div></div>
            <div class="detail-item"><small class="muted">Package title</small><div>${escapeHtml(entry.executionPackageTitle || '-')}</div></div>
            <div class="detail-item"><small class="muted">Step status</small><div>${escapeHtml(entry.step_status || '-')}</div></div>
            <div class="detail-item"><small class="muted">Task status</small><div>${escapeHtml(task.status || '未创建')}</div></div>
            <div class="detail-item"><small class="muted">Workflow Runs</small><div>${escapeHtml((entry.workflow_runs || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Artifacts</small><div>${escapeHtml((entry.artifacts || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Created</small><div>${escapeHtml(task.created_at || '-')}</div></div>
            <div class="detail-item"><small class="muted">Updated</small><div>${escapeHtml(task.updated_at || '-')}</div></div>
          </div>
          ${pipelineSteps.length ? `
            <details open>
              <summary>Pipeline Steps</summary>
              <div class="artifact-list">
                ${pipelineSteps.map((step) => `
                  <article class="artifact stage-card">
                    <div class="row">
                      <div>
                        <strong>${escapeHtml(step.step_order)}. ${escapeHtml(step.step_name)}</strong>
                        <p class="muted">${escapeHtml(step.workflow_id)}@${escapeHtml(step.workflow_version)} · ${escapeHtml(step.step_key)}</p>
                      </div>
                      <span class="badge ${badgeClass(step.status || 'PENDING')}">${escapeHtml(step.status || 'PENDING')}</span>
                    </div>
                    <div class="detail-grid">
                      <div class="detail-item"><small class="muted">Expected output</small><div class="work-item-rich-text">${renderDisplayText(step.expected_output || '-')}</div></div>
                      <div class="detail-item"><small class="muted">Needs</small><div>${escapeHtml((step.needs || []).join(', ') || '无')}</div></div>
                      <div class="detail-item"><small class="muted">Risk</small><div>${escapeHtml(step.metadata?.riskLevel || '-')}</div></div>
                      <div class="detail-item"><small class="muted">Affected areas</small><div>${escapeHtml((step.metadata?.affectedAreas || []).join(', ') || '-')}</div></div>
                    </div>
                    ${step.instructions ? `<div class="callout"><strong>Instructions</strong><div class="work-item-rich-text">${renderDisplayText(step.instructions)}</div></div>` : ''}
                    ${(step.metadata?.acceptanceCriteria || []).length ? `<div class="callout"><strong>Acceptance criteria</strong>${renderRichListItems(step.metadata.acceptanceCriteria)}</div>` : ''}
                    ${(step.metadata?.verificationStrategy || []).length ? `<div class="callout"><strong>Verification strategy</strong>${renderRichListItems(step.metadata.verificationStrategy)}</div>` : ''}
                  </article>
                `).join('')}
              </div>
            </details>
          ` : '<p class="muted">该任务暂无 Pipeline Step。</p>'}
          <div class="row">
            ${task.id ? `<button type="button" class="secondary" data-work-item-task-view="${escapeHtml(task.id)}">查看完整 Task</button>` : ''}
            ${task.id && task.status === 'FAILED' ? `<button type="button" data-work-item-task-retry="${escapeHtml(task.id)}" ${state.workItemActionPending ? 'disabled' : ''}>重试失败任务</button>` : ''}
            ${task.id && task.status === 'CREATED' ? '<span class="muted">由执行工作流按依赖调度</span>' : ''}
          </div>
        </article>
      `;
    }

    function renderMaterializedTaskParallelBoard(entries, plan) {
      const enrichedEntries = enrichMaterializedEntriesWithExecutionPackage(entries, plan);
      const waveGroups = new Map();
      enrichedEntries.forEach((entry) => {
        const waveId = entry.executionWaveId || 'legacy';
        if (!waveGroups.has(waveId)) waveGroups.set(waveId, []);
        waveGroups.get(waveId).push(entry);
      });
      const planWaveOrder = new Map(executionPlanWaves(plan).map((wave, index) => [wave.waveId, index]));
      const waves = [...waveGroups.entries()].map(([waveId, waveEntries], index) => ({
        waveId,
        index: planWaveOrder.has(waveId) ? planWaveOrder.get(waveId) : 1000 + index,
        entries: waveEntries,
        groups: groupItemsByParallelGroup(waveEntries, (entry) => entry.executionParallelGroup || 'ungrouped'),
      })).sort((left, right) => left.index - right.index || String(left.waveId).localeCompare(String(right.waveId)));
      if (!waves.length) return '<p class="muted">暂无物化任务。</p>';
      return `
        <div class="callout">
          <strong>物化任务并行视图</strong>
          <p class="muted">这里按执行计划的 Wave 和并行 Lane 展示已物化 Task。同一 Lane 中的多个 CREATED 任务是候选并行启动项；实际启动仍以依赖、human gate、资源锁和最大并行数为准。</p>
        </div>
        <div class="work-item-package-board">
          ${waves.map((wave) => {
            const statuses = wave.entries.map((entry) => entry.task?.status || entry.step_status || 'UNKNOWN');
            const running = statuses.filter((status) => status === 'RUNNING' || status === 'QUEUED').length;
            const created = statuses.filter((status) => status === 'CREATED').length;
            const succeeded = statuses.filter((status) => status === 'SUCCEEDED').length;
            return `
              <section class="work-item-wave-column" data-materialized-wave="${escapeHtml(wave.waveId)}">
                <div class="work-item-wave-header">
                  <div>
                    <h4>${wave.waveId === 'legacy' ? 'Legacy / ungrouped tasks' : `Wave ${escapeHtml(wave.index + 1)}`}</h4>
                    <p class="muted">${escapeHtml(wave.waveId)} · ${escapeHtml(wave.groups.length)} lanes</p>
                  </div>
                  <span class="badge primary-soft">${escapeHtml(wave.entries.length)} tasks</span>
                </div>
                <div class="work-item-package-meta">
                  <span class="badge neutral">created ${escapeHtml(created)}</span>
                  <span class="badge neutral">running ${escapeHtml(running)}</span>
                  <span class="badge ok">succeeded ${escapeHtml(succeeded)}</span>
                </div>
                ${wave.groups.map((group) => `
                  <div class="work-item-parallel-lane" data-materialized-parallel-group="${escapeHtml(group.groupId)}">
                    <div class="work-item-parallel-lane-header">
                      <div>
                        <h5>${escapeHtml(parallelGroupLabel(group.groupId))}</h5>
                        <p class="muted">${group.isParallel ? 'Can run in parallel / 候选并行启动' : 'Single package lane / 单任务 Lane'}</p>
                      </div>
                      <span class="badge ${group.isParallel ? 'ok' : 'neutral'}">${group.isParallel ? 'parallel candidate' : 'single'}</span>
                    </div>
                    <div class="work-item-parallel-lane-grid">
                      ${group.items.map(renderMaterializedTaskCard).join('')}
                    </div>
                  </div>
                `).join('')}
              </section>
            `;
          }).join('')}
        </div>
      `;
    }

    function packageReadableLabel(packageItem, fallbackId) {
      if (!packageItem) return fallbackId || '-';
      const id = packageDisplayId(packageItem);
      const title = packageTitle(packageItem);
      return title && title !== id ? `${title} (${id})` : id;
    }

    function renderExecutionPlanWaveBoard(plan) {
      const waves = executionPlanWaves(plan);
      if (!waves.length) return '<p class="muted">暂无 WorkPackage。生成支持 execution_plan 的 Plan 后，这里会显示按 Wave 分组的执行包。</p>';
      return `
        <div class="callout">
          <strong>Wave / Lane 并行说明</strong>
          <p class="muted">同一 Wave 表示同一依赖层；同一 Lane 中的多个 WorkPackage 是 parallel candidate / 候选并行执行项。实际启动仍以依赖、human gate、资源锁和最大并行数为准。</p>
        </div>
        <div class="work-item-package-board" id="work-item-execution-plan-visual">
          ${waves.map((wave) => `
            <section class="work-item-wave-column" data-execution-plan-wave="${escapeHtml(wave.waveId)}">
              <div class="work-item-wave-header">
                <div>
                  <h4>Wave ${escapeHtml(wave.index + 1)}</h4>
                  <p class="muted">${escapeHtml(wave.waveId)}${wave.maxParallelism ? ` · max ${escapeHtml(wave.maxParallelism)}` : ''}</p>
                </div>
                <span class="badge primary-soft">${escapeHtml(wave.packages.length)} packages</span>
              </div>
              ${wave.groups.map((group) => `
                <div class="work-item-parallel-lane" data-execution-plan-parallel-group="${escapeHtml(group.groupId)}">
                  <div class="work-item-parallel-lane-header">
                    <div>
                      <h5>${escapeHtml(parallelGroupLabel(group.groupId))}</h5>
                      <p class="muted">${group.isParallel ? 'Can run in parallel / 候选并行执行' : 'Single package lane / 单包 Lane'}</p>
                    </div>
                    <span class="badge ${group.isParallel ? 'ok' : 'neutral'}">${group.isParallel ? 'parallel candidate' : 'single'}</span>
                  </div>
                  <div class="work-item-parallel-lane-grid">
                    ${group.items.map((packageItem) => {
                      const packageId = packageDisplayId(packageItem);
                      const affectedPaths = packageItem.affectedPaths || [];
                      const capabilities = packageItem.requiredCapabilities || [];
                      const cardClasses = [
                        'work-item-package-card',
                        group.isParallel ? 'work-item-package-card--parallel' : '',
                        packageItem.humanGateRequired ? 'work-item-package-card--gate' : '',
                        packageItem.materializedTaskId ? 'work-item-package-card--materialized' : '',
                      ].filter(Boolean).join(' ');
                      return `
                        <article class="${cardClasses}" data-execution-plan-package="${escapeHtml(packageId)}">
                          <div class="row">
                            <div>
                              <strong>${escapeHtml(packageTitle(packageItem))}</strong>
                              <p class="muted workflow-table-mono">${escapeHtml(packageId)}</p>
                            </div>
                            <span class="badge ${badgeClass(packageItem.status || 'pending')}">${escapeHtml(packageItem.status || 'pending')}</span>
                          </div>
                          <div class="work-item-package-meta">
                            <span class="badge neutral">Wave ${escapeHtml(wave.waveId)}</span>
                            <span class="badge neutral">Group ${escapeHtml(packageParallelGroup(packageItem))}</span>
                            ${group.isParallel ? '<span class="badge ok">Can run in parallel</span>' : ''}
                            <span class="badge neutral">role ${escapeHtml(packageItem.role || '-')}</span>
                            <span class="badge neutral">type ${escapeHtml(packageItem.taskType || '-')}</span>
                            <span class="badge ${packageItem.humanGateRequired ? 'warn' : 'neutral'}">${packageItem.humanGateRequired ? 'Human gate' : 'No gate'}</span>
                            ${packageItem.materializedTaskId ? `<span class="badge ok">Task ${escapeHtml(shortId(packageItem.materializedTaskId))}</span>` : '<span class="badge neutral">planned, not materialized</span>'}
                          </div>
                          <div class="detail-grid">
                            <div class="detail-item"><small class="muted">Affected Paths</small><div>${escapeHtml(affectedPaths.length)}</div></div>
                            <div class="detail-item"><small class="muted">Capabilities</small><div>${escapeHtml(capabilities.length ? capabilities.join(', ') : '-')}</div></div>
                            <div class="detail-item"><small class="muted">Source Steps</small><div>${escapeHtml((packageItem.sourcePlanStepIds || []).join(', ') || '-')}</div></div>
                          </div>
                          ${affectedPaths.length ? `<details><summary>Affected paths</summary><div class="work-item-rich-text muted">${renderRichListItems(affectedPaths)}</div></details>` : ''}
                        </article>
                      `;
                    }).join('')}
                  </div>
                </div>
              `).join('')}
            </section>
          `).join('')}
        </div>
      `;
    }

    function renderExecutionPlanEdges(plan) {
      const dependencies = plan?.dependencies || [];
      const lookup = packageLookup(plan);
      if (!dependencies.length) return '<p class="muted">无包级依赖。</p>';
      return `
        <div class="work-item-edge-list">
          ${dependencies.map((dependency) => {
            const upstreamId = dependency.upstreamPackageId || dependency.upstream_package_id;
            const downstreamId = dependency.downstreamPackageId || dependency.downstream_package_id;
            return `
              <article class="work-item-edge-card" data-execution-plan-edge="${escapeHtml(upstreamId || '-')}-${escapeHtml(downstreamId || '-')}">
                <div class="row">
                  <strong>${escapeHtml(packageReadableLabel(lookup.get(upstreamId), upstreamId))} → ${escapeHtml(packageReadableLabel(lookup.get(downstreamId), downstreamId))}</strong>
                  <span class="badge neutral">${escapeHtml(dependency.dependencyType || dependency.type || 'dependency')}</span>
                </div>
                ${dependency.metadata ? `<pre class="log-content">${escapeHtml(formatPayload(dependency.metadata))}</pre>` : ''}
              </article>
            `;
          }).join('')}
        </div>
      `;
    }

    function renderExecutionPlanConflicts(plan) {
      const conflicts = plan?.conflicts || [];
      const lookup = packageLookup(plan);
      if (!conflicts.length) return '<p class="muted">未发现包级冲突。</p>';
      return `
        <div class="work-item-edge-list">
          ${conflicts.map((conflict) => {
            const leftId = conflict.leftPackageId || conflict.left_package_id;
            const rightId = conflict.rightPackageId || conflict.right_package_id;
            const severity = String(conflict.severity || 'warning').toLowerCase();
            return `
              <article class="work-item-conflict-card work-item-conflict-card--${escapeHtml(severity)}" data-execution-plan-conflict="${escapeHtml(leftId || '-')}-${escapeHtml(rightId || '-')}">
                <div class="row">
                  <strong>${escapeHtml(packageReadableLabel(lookup.get(leftId), leftId))} ↔ ${escapeHtml(packageReadableLabel(lookup.get(rightId), rightId))}</strong>
                  <span class="badge ${badgeClass(severity)}">${escapeHtml(severity)}</span>
                </div>
                <p class="muted">${escapeHtml(conflict.reason || '无冲突说明')}</p>
                ${conflict.metadata ? `<pre class="log-content">${escapeHtml(formatPayload(conflict.metadata))}</pre>` : ''}
              </article>
            `;
          }).join('')}
        </div>
      `;
    }

    function renderWorkItemPackages() {
      const target = document.querySelector('#work-item-packages');
      if (!target) return;
      const plan = state.selectedWorkItemExecutionPlan;
      if (!selectedWorkItemPlanId()) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">WorkPackages</span>
                <h3>执行包 / Wave Board</h3>
                <p class="muted">暂无 Plan。先生成拆分 Plan 后，这里会显示 WorkPackage 波次看板。</p>
              </div>
            </div>
          </section>
        `;
        return;
      }
      if (!plan) {
        target.innerHTML = `
          <section class="work-item-module">
            <div class="work-item-module-header">
              <div>
                <span class="work-item-module-kicker">WorkPackages</span>
                <h3>执行包 / Wave Board</h3>
                <p class="muted">暂无可视化执行计划。当前 Plan 可能还未编译 execution_plan，或仍是 legacy 步骤拆分。</p>
              </div>
            </div>
          </section>
        `;
        return;
      }
      const packages = plan.packages || [];
      const waves = executionPlanWaves(plan);
      const dependencies = plan.dependencies || [];
      const conflicts = plan.conflicts || [];
      target.innerHTML = `
        <section class="work-item-module">
          <div class="work-item-module-header">
            <div>
              <span class="work-item-module-kicker">WorkPackages</span>
              <h3>执行包 / Wave Board</h3>
              <p class="muted">按 Wave 展示可并行推进的 WorkPackage，并把依赖、冲突和物化状态放到同一个视图。</p>
            </div>
            <span class="badge primary-soft">${escapeHtml(plan.source || 'unknown')}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">WorkPackages</small><div>${escapeHtml(packages.length)}</div></div>
            <div class="detail-item"><small class="muted">Waves</small><div>${escapeHtml(waves.length)}</div></div>
            <div class="detail-item"><small class="muted">Dependencies</small><div>${escapeHtml(dependencies.length)}</div></div>
            <div class="detail-item"><small class="muted">Conflicts</small><div>${escapeHtml(conflicts.length)}</div></div>
          </div>
          ${renderExecutionPlanWaveBoard(plan)}
          <details open>
            <summary>Dependency edges / 包依赖</summary>
            ${renderExecutionPlanEdges(plan)}
          </details>
          <details ${conflicts.length ? 'open' : ''}>
            <summary>Conflict edges / 包冲突</summary>
            ${renderExecutionPlanConflicts(plan)}
          </details>
          <details>
            <summary>Execution plan JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(plan))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemStructure() {
      const structure = state.selectedWorkItemStructure;
      const target = document.querySelector('#work-item-plan-structure');
      if (!target) return;
      if (!structure) {
        target.innerHTML = '<p class="muted">暂无 Plan structure。</p>';
        return;
      }
      target.innerHTML = `
        <h3>Plan Structure</h3>
        <div class="artifact-list">
          ${(structure.delivery_phases || []).map((delivery) => `
            <article class="artifact stage-card ${escapeHtml(delivery.status)}">
              <div class="row"><strong>${escapeHtml(delivery.name || delivery.phase_key)}</strong><span class="badge ${badgeClass(delivery.status)}">${escapeHtml(delivery.status)}</span></div>
              ${(delivery.process_phases || []).map((phase) => `
                <div class="callout">
                  <div class="row"><strong>${escapeHtml(phase.name || phase.phase_key)}</strong><span class="badge ${badgeClass(phase.status)}">${escapeHtml(phase.status)}</span></div>
                  ${(phase.steps || []).map((entry) => `
                    <div class="detail-item">
                      <small class="muted">${escapeHtml(entry.step.step_key)} · ${escapeHtml(entry.status)}</small>
                      <div>${escapeHtml(entry.step.title)}</div>
                    </div>
                  `).join('')}
                </div>
              `).join('')}
            </article>
          `).join('')}
        </div>
      `;
    }

    function renderWorkItemExecutionMap() {
      const map = state.selectedWorkItemExecutionMap;
      const target = document.querySelector('#work-item-execution-map');
      if (!target) return;
      if (!map) {
        target.innerHTML = '<p class="muted">暂无执行映射。</p>';
        return;
      }
      target.innerHTML = (map.entries || []).length
        ? map.entries.map((entry) => `
          <article class="artifact stage-card ${escapeHtml(entry.step_status)}">
            <div class="row">
              <div>
                <strong>${escapeHtml(entry.plan_step.title)}</strong>
                <p class="muted">${escapeHtml(entry.plan_step.step_key)} → Task ${escapeHtml(entry.task?.id || '未映射')}</p>
              </div>
              <span class="badge ${badgeClass(entry.step_status)}">${escapeHtml(entry.step_status)}</span>
            </div>
            <div class="detail-grid">
              <div class="detail-item"><small class="muted">Pipeline Steps</small><div>${escapeHtml((entry.pipeline_steps || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Workflow Runs</small><div>${escapeHtml((entry.workflow_runs || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Artifacts</small><div>${escapeHtml((entry.artifacts || []).length)}</div></div>
              <div class="detail-item"><small class="muted">Locks</small><div>${escapeHtml((entry.locks || []).length)}</div></div>
            </div>
            ${(entry.blocking_reasons || []).length ? `<div class="work-item-rich-text">${renderRichListItems(entry.blocking_reasons)}</div>` : ''}
            ${renderResourceLocks(entry.locks || [])}
          </article>
        `).join('')
        : '<p class="muted">暂无执行映射。</p>';
    }

    function renderWorkItemDeliveryReport() {
      const target = document.querySelector('#work-item-delivery-report');
      if (!target) return;
      const report = state.selectedWorkItemDeliveryReport;
      if (!report) {
        target.innerHTML = '<p class="muted">暂无交付报告。</p>';
        return;
      }
      const progress = report.progress || {};
      const recommendations = report.follow_up_recommendations || [];
      target.innerHTML = `
        <section class="stack">
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Progress</small><div>${escapeHtml(progress.progress_percent || 0)}%</div></div>
            <div class="detail-item"><small class="muted">Tasks</small><div>${escapeHtml((report.task_summaries || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Completed Steps</small><div>${escapeHtml((report.completed_steps || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Failed Steps</small><div>${escapeHtml((report.failed_steps || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Blocked Steps</small><div>${escapeHtml((report.blocked_steps || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Artifacts</small><div>${escapeHtml((report.delivery_artifacts || []).length)}</div></div>
          </div>
          ${(report.failed_steps || []).length ? `<div class="callout bad"><strong>Failed steps</strong>${renderListItems((report.failed_steps || []).map((step) => `${step.step_key || '-'} · ${step.title || '-'}`))}</div>` : ''}
          ${(report.blocked_steps || []).length ? `<div class="callout"><strong>Blocked steps</strong>${renderListItems((report.blocked_steps || []).map((step) => `${step.step_key || '-'} · ${step.title || '-'}`))}</div>` : ''}
          ${recommendations.length ? `<div class="callout"><strong>后续建议</strong>${renderListItems(recommendations)}</div>` : ''}
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Verification Results</small><div>${escapeHtml((report.verification_results || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Approvals</small><div>${escapeHtml((report.approvals || []).length)}</div></div>
            <div class="detail-item"><small class="muted">Fallback Records</small><div>${escapeHtml((report.fallback_records || []).length)}</div></div>
          </div>
          <details class="work-item-raw-json">
            <summary>Delivery Report JSON</summary>
            <pre class="log-content">${escapeHtml(formatPayload(report))}</pre>
          </details>
        </section>
      `;
    }

    function renderWorkItemDetail() {
      renderWorkItemPageMode();
      renderWorkItemDetailHeader();
      renderWorkItemSubviewNav();
      document.querySelectorAll('.work-item-subview').forEach((view) => {
        view.hidden = view.id !== `work-item-view-${state.selectedWorkItemSubview}`;
      });
      if (state.selectedWorkItemSubview === 'overview') {
        renderWorkItemOverview();
      } else if (state.selectedWorkItemSubview === 'pipeline') {
        renderWorkItemActions();
        renderWorkItemApprovals();
      } else if (state.selectedWorkItemSubview === 'plan') {
        renderWorkItemPlanDetail();
      } else if (state.selectedWorkItemSubview === 'packages') {
        renderWorkItemPackages();
      } else if (state.selectedWorkItemSubview === 'tasks') {
        renderWorkItemMaterializationPreview();
        renderWorkItemMaterializedTasks();
      } else if (state.selectedWorkItemSubview === 'integration') {
        renderWorkItemIntegration();
      } else if (state.selectedWorkItemSubview === 'diagnostics') {
        renderWorkItemStructure();
        renderWorkItemExecutionMap();
        renderWorkItemDeliveryReport();
      }
    }

    async function fetchWorkItemSummariesForSelectedProject() {
      if (!state.selectedProjectId) return [];
      const summaries = await api(`/projects/${state.selectedProjectId}/work-items/summaries?limit=200`);
      return summaries.map((summary) => ({
        ...summary.work_item,
        list_summary: summary,
      }));
    }

    async function loadWorkItems() {
      renderWorkItemProjectScope();
      if (!state.selectedProjectId) {
        state.workItems = [];
        state.selectedWorkItemIds.clear();
        resetSelectedWorkItemPlanningState();
        renderWorkItemList();
        renderWorkItemPageMode();
        renderEmptyWorkItemDetail('请先创建或选择项目。');
        return;
      }
      state.workItems = await fetchWorkItemSummariesForSelectedProject();
      pruneSelectedWorkItemIds();
      if (state.selectedWorkItemId && !state.workItems.some((item) => item.id === state.selectedWorkItemId)) {
        state.selectedWorkItemId = null;
        resetSelectedWorkItemPlanningState();
      }
      renderWorkItemList();
      if (state.selectedWorkItemId) await selectWorkItem(state.selectedWorkItemId, { navigateToDetail: false });
      else renderEmptyWorkItemDetail();
    }

    async function selectWorkItem(workItemId, { navigateToDetail = true } = {}) {
      if (!state.selectedProjectId || !workItemId) return;
      if (state.selectedWorkItemId !== workItemId) resetWorkItemPlanGenerationStream();
      state.selectedWorkItemId = workItemId;
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemAutoStartError = null;
      renderWorkItemList();
      renderEmptyWorkItemDetail('正在加载 WorkItem 详情...');
      const base = `/projects/${state.selectedProjectId}/work-items/${encodeURIComponent(workItemId)}`;
      const [overview, latestPlanGenerationAttempt] = await Promise.all([
        api(`${base}/overview`),
        optionalApi(`${base}/plans/generation-attempts/latest`),
      ]);
      state.selectedWorkItemOverview = overview;
      state.selectedWorkItemLatestPlanGenerationAttempt = latestPlanGenerationAttempt;
      const planId = state.selectedWorkItemOverview.current_plan?.id;
      if (planId) {
        const encodedPlanId = encodeURIComponent(planId);
        const detail = await api(`${base}/plans/${encodedPlanId}`);
        state.selectedWorkItemPlanDetail = detail;
        const executionPlan = workItemPlanExecutionPlan(detail);
        const executionStatus = workItemPlanGenerationStatus(detail)?.executionPlanStatus
          ?? workItemPlanGenerationStatus(detail)?.execution_plan_status
          ?? detail?.plan?.execution_plan_status
          ?? 'unknown';
        const executionRunMarker = detail?.plan?.raw_plan?.executionRun || detail?.plan?.raw_plan?.execution_run || null;
        const [approvals, structure, patchQueue, integrationStatus] = await Promise.all([
          api(`${base}/plans/${encodedPlanId}/approvals`),
          api(`${base}/plans/${encodedPlanId}/structure`),
          optionalApi(`${base}/patch-queue?plan_id=${encodedPlanId}`),
          optionalApi(`${base}/integration/status?plan_id=${encodedPlanId}`),
        ]);
        let executionDetail = null;
        let executionRunFallback = null;
        if (executionRunMarker) {
          executionDetail = await optionalApi(`${base}/plans/${encodedPlanId}/execution/detail`);
          if (!executionDetail) {
            executionRunFallback = await optionalApi(`${base}/plans/${encodedPlanId}/execution/status`);
          }
        }
        state.selectedWorkItemApprovals = approvals;
        state.selectedWorkItemStructure = structure;
        state.selectedWorkItemExecutionPlan = executionPlan;
        if (!executionPlan && !['not_eligible', 'failed', 'unknown'].includes(executionStatus)) {
          state.selectedWorkItemExecutionPlan = await optionalApi(`${base}/execution-plan?plan_id=${encodedPlanId}`);
        }
        state.selectedWorkItemExecutionDetail = executionDetail;
        state.selectedWorkItemExecutionRun = executionDetail?.execution || executionRunFallback;
        state.selectedWorkItemPatchQueue = patchQueue;
        state.selectedWorkItemIntegrationStatus = integrationStatus;
      } else {
        state.selectedWorkItemPlanDetail = null;
        state.selectedWorkItemApprovals = [];
        state.selectedWorkItemStructure = null;
        state.selectedWorkItemExecutionPlan = null;
        state.selectedWorkItemExecutionRun = null;
        state.selectedWorkItemExecutionDetail = null;
        state.selectedWorkItemPatchQueue = null;
        state.selectedWorkItemIntegrationStatus = null;
      }
      const executionMapPath = planId ? `${base}/execution-map?plan_id=${encodeURIComponent(planId)}` : `${base}/execution-map`;
      state.selectedWorkItemExecutionMap = await optionalApi(executionMapPath);
      state.selectedWorkItemDeliveryReport = await optionalApi(`${base}/delivery-report`);
      renderWorkItemDetail();
      if (navigateToDetail) location.hash = workItemRouteHash(workItemId, state.selectedWorkItemSubview);
    }

    async function createWorkItem(event) {
      event.preventDefault();
      clearMessage();
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const titleInput = document.querySelector('#work-item-title');
      const descriptionInput = document.querySelector('#work-item-description');
      const title = titleInput.value.trim();
      if (!title) {
        showMessage('请输入需求标题。', 'warn');
        titleInput.focus();
        return;
      }
      try {
        const workItem = await api(`/projects/${state.selectedProjectId}/work-items`, {
          method: 'POST',
          body: JSON.stringify({
            title,
            description: descriptionInput.value.trim() || null,
            source: 'manual',
            requester: 'ui',
            metadata: {},
          }),
        });
        titleInput.value = '';
        descriptionInput.value = '';
        closeWorkItemCreateDialog();
        state.selectedWorkItemId = workItem.id;
        showMessage(`WorkItem 已创建：${workItem.id}`, 'ok');
        location.hash = workItemRouteHash(workItem.id, 'overview');
      } catch (error) {
        showMessage(`创建 WorkItem 失败：${error.message}`, workItemMutationMessageKind(error));
      }
    }

    function updateTaskExecutionFromEvent(event) {
      if (!event) return;
      if (event.type === 'heartbeat') {
        state.taskExecutionLastHeartbeatAt = event.created_at || new Date().toISOString();
      } else {
        state.taskExecutionLastEventId = event.id ?? state.taskExecutionLastEventId;
        state.taskExecutionEvents = [...state.taskExecutionEvents, event].slice(-80);
      }
      if (state.taskExecutionConnectionState !== 'closed') {
        state.taskExecutionConnectionState = 'live';
      }
      renderSelectedTaskDetail();
    }

    async function refreshSelectedTaskDetailFromStream() {
      const taskId = state.taskExecutionStreamTaskId;
      if (!taskId || taskId !== state.selectedTaskId) return;
      if (state.taskExecutionRefreshPending) {
        state.taskExecutionRefreshQueued = true;
        return;
      }
      state.taskExecutionRefreshPending = true;
      try {
        const detail = await api(`/tasks/${encodeURIComponent(taskId)}?include_delivery_report_payload=false`);
        if (taskId !== state.selectedTaskId) return;
        state.selectedTaskDetail = detail;
        renderSelectedTaskDetail();
        if (isTaskExecutionTerminal(detail.task?.status)) {
          closeTaskExecutionEventSource();
          state.taskExecutionConnectionState = 'closed';
          renderSelectedTaskDetail();
        }
      } catch (error) {
        showMessage(`Task 实时详情刷新失败：${error.message}`, 'warn');
      } finally {
        state.taskExecutionRefreshPending = false;
        if (state.taskExecutionRefreshQueued) {
          state.taskExecutionRefreshQueued = false;
          void refreshSelectedTaskDetailFromStream();
        }
      }
    }

    async function handleTaskExecutionStreamEvent(streamEvent) {
      let event;
      try {
        event = JSON.parse(streamEvent.data);
      } catch (error) {
        return;
      }
      updateTaskExecutionFromEvent(event);
      if (event.type !== 'heartbeat') {
        await refreshSelectedTaskDetailFromStream();
      }
    }

    function startTaskExecutionStream(taskId) {
      if (!taskId || typeof EventSource !== 'function') {
        state.taskExecutionConnectionState = typeof EventSource === 'function' ? 'closed' : 'unavailable';
        renderSelectedTaskDetail();
        return;
      }
      if (state.taskExecutionEventSource && state.taskExecutionStreamTaskId === taskId) return;
      resetTaskExecutionStream();
      state.taskExecutionStreamTaskId = taskId;
      state.taskExecutionConnectionState = 'connecting';
      state.taskExecutionStartedAt = new Date().toISOString();
      renderSelectedTaskDetail();
      const source = new EventSource(`/tasks/${encodeURIComponent(taskId)}/events`);
      state.taskExecutionEventSource = source;
      [
        'TASK_CREATED',
        'TASK_QUEUED',
        'TASK_RUNNING',
        'TASK_SUCCEEDED',
        'TASK_FAILED',
        'TASK_CANCELLED',
        'TASK_BLOCKED_BY_RESOURCE_LOCK',
        'TASK_WAITING_FOR_HUMAN_GATE',
        'TASK_HUMAN_GATE_AUTO_APPROVED',
        'TASK_HUMAN_GATE_ALREADY_DECIDED',
        'TASK_RETRY_REQUESTED',
        'WORKFLOW_START_REQUESTED',
        'WORKFLOW_START_FAILED',
        'WORKFLOW_ALREADY_STARTED',
        'WORKFLOW_RUN_RETRY_REQUESTED',
        'GRAPH_STEP_STARTED',
        'GRAPH_STEP_COMPLETED',
        'GRAPH_STEP_FAILED',
        'ARTIFACT_CREATED',
        'VERIFY_COMPLETED',
        'VERIFY_FAILED',
        'PIPELINE_STEP_STARTED',
        'PIPELINE_STEP_SUCCEEDED',
        'PIPELINE_STEP_FAILED',
        'PIPELINE_STEP_WAITING_FOR_HUMAN_GATE',
        'PIPELINE_STEP_HUMAN_GATE_AUTO_APPROVED',
        'PIPELINE_STEP_HUMAN_GATE_ALREADY_DECIDED',
        'RESOURCE_LOCK_ACQUIRED',
        'RESOURCE_LOCK_CONFLICT',
        'RESOURCE_LOCK_RENEWED',
        'RESOURCE_LOCK_RELEASED',
        'HUMAN_GATE_APPROVED',
        'HUMAN_GATE_NEEDS_HUMAN',
        'MATERIALIZED_PLAN_CONTINUATION_ENQUEUED',
        'heartbeat',
      ].forEach((eventType) => {
        source.addEventListener(eventType, (event) => {
          handleTaskExecutionStreamEvent(event);
        });
      });
      source.onopen = () => {
        state.taskExecutionConnectionState = 'live';
        renderSelectedTaskDetail();
      };
      source.onerror = () => {
        if (state.selectedTaskDetail && isTaskExecutionTerminal(state.selectedTaskDetail.task?.status)) {
          closeTaskExecutionEventSource();
          state.taskExecutionConnectionState = 'closed';
        } else {
          state.taskExecutionConnectionState = 'reconnecting';
        }
        renderSelectedTaskDetail();
      };
    }

    function updatePlanningJobFromEvent(event) {
      const status = event?.data?.status;
      if (state.planningJob && status) {
        state.planningJob = { ...state.planningJob, status };
      }
      state.planningEvents = [...state.planningEvents, event].slice(-30);
      renderWorkItemPlanGenerationStream();
    }

    async function handlePlanningStreamEvent(streamEvent) {
      let event;
      try {
        event = JSON.parse(streamEvent.data);
      } catch (error) {
        return;
      }
      updatePlanningJobFromEvent(event);
      if (event.type === 'plan_completed' || event.type === 'plan_degraded') {
        closePlanningEventSource();
        const degraded = event.type === 'plan_degraded';
        const outcome = event.data?.outcome || event.data?.generation_outcome || (degraded ? 'degraded_fallback' : state.planningJob?.outcome);
        state.planningJob = { ...state.planningJob, status: 'succeeded', outcome };
        const detail = event.data?.detail;
        if (detail) state.selectedWorkItemPlanDetail = detail;
        if (degraded) {
          showMessage('Plan 已保存为降级 fallback；请查看原因并重新生成，当前结果不可批准或执行。', 'warn');
        } else {
          showMessage(`Plan 已生成：${event.data?.plan_id || detail?.plan?.id || '-'}`, 'ok');
        }
        await refreshSelectedWorkItemAfterMutation();
        await refreshSelectedWorkItemPlanGenerationAttempt();
        setWorkItemActionPending(false);
      } else if (event.type === 'job_failed') {
        closePlanningEventSource();
        state.planningJob = { ...state.planningJob, status: 'failed' };
        setWorkItemActionPending(false);
        await refreshSelectedWorkItemAfterMutation();
        await refreshSelectedWorkItemPlanGenerationAttempt();
        renderWorkItemPlanGenerationStream();
        showMessage(`Plan 生成失败：${event.data?.error || event.message || '未知错误'}`, 'bad');
      }
    }

    async function startWorkItemPlanGenerationStream(base) {
      if (typeof EventSource !== 'function') {
        throw new Error('当前浏览器不支持 EventSource，无法实时接收 Plan 生成动态。');
      }
      resetWorkItemPlanGenerationStream();
      const job = await api(`${base}/plans/generate-jobs`, { method: 'POST' });
      state.planningJob = job;
      state.planningEvents = [];
      state.planningStartedAt = new Date().toISOString();
      renderWorkItemPlanGenerationStream();
      const source = new EventSource(job.stream_url);
      state.planningEventSource = source;
      [
        'job_started',
        'work_item_loaded',
        'status_updated',
        'context_started',
        'context_completed',
        'rule_analysis_started',
        'rule_analysis_completed',
        'complexity_started',
        'complexity_completed',
        'complexity_failed',
        'plan_generation_started',
        'plan_generation_completed',
        'plan_generation_failed',
        'validation_started',
        'validation_completed',
        'persistence_started',
        'persistence_completed',
        'heartbeat',
        'plan_completed',
        'plan_degraded',
        'job_failed',
      ].forEach((eventType) => {
        source.addEventListener(eventType, (event) => {
          handlePlanningStreamEvent(event);
        });
      });
      source.onerror = () => {
        if (!state.planningJob || ['succeeded', 'failed'].includes(state.planningJob.status)) return;
        updatePlanningJobFromEvent({
          type: 'stream_reconnecting',
          message: '进度连接暂时中断，浏览器正在自动重连。',
          data: { status: state.planningJob.status || 'running' },
          created_at: new Date().toISOString(),
        });
      };
    }

    async function previewSelectedWorkItemMaterialization(base, encodedPlanId, materializationMode, parallelizationMode) {
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemReparallelizationPreview = null;
      state.selectedWorkItemAutoStartError = null;
      renderWorkItemMaterializationPreview();
      renderWorkItemMaterializedTasks();
      state.selectedWorkItemMaterializationPreview = await api(`${base}/plans/${encodedPlanId}/preview-materialization`, {
        method: 'POST',
        body: JSON.stringify({ mode: materializationMode, parallelizationMode, require_preview_accepted: false }),
      });
      renderWorkItemMaterializationPreview();
      return state.selectedWorkItemMaterializationPreview;
    }

    async function runWorkItemAction(action) {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      if (!state.selectedWorkItemId) {
        showMessage('请先选择 WorkItem。', 'warn');
        return;
      }
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      const rejectReason = document.querySelector('#work-item-reject-reason')?.value.trim() || null;
      const materializationMode = workItemMaterializationMode();
      const parallelizationMode = workItemParallelizationMode();
      rememberWorkItemMaterializationMode(materializationMode);
      clearMessage();
      setWorkItemActionPending(true);
      try {
        if (action === 'generate-plan') {
          await startWorkItemPlanGenerationStream(base);
          showMessage('Plan 生成任务已提交，正在接收实时动态。', 'ok');
          return;
        }
        if (!planId) {
          showMessage('请先生成 Plan。', 'warn');
          return;
        }
        const encodedPlanId = encodeURIComponent(planId);
        if (action === 'approve-plan') {
          await api(`${base}/plans/${encodedPlanId}/approve`, {
            method: 'POST',
            body: JSON.stringify({ decided_by: 'ui', comment: 'Approved from UI' }),
          });
          showMessage('Plan 已批准。', 'ok');
          await refreshSelectedWorkItemAfterMutation();
        } else if (action === 'reject-plan') {
          await api(`${base}/plans/${encodedPlanId}/reject`, {
            method: 'POST',
            body: JSON.stringify({ decided_by: 'ui', reason: rejectReason }),
          });
          showMessage('Plan 已拒绝。', 'ok');
          await refreshSelectedWorkItemAfterMutation();
        } else if (action === 'preview-materialization') {
          try {
            await previewSelectedWorkItemMaterialization(base, encodedPlanId, materializationMode, parallelizationMode);
            showMessage('物化预览已生成。', 'ok');
          } catch (error) {
            state.selectedWorkItemMaterializationPreview = null;
            state.selectedWorkItemMaterializationPreviewError = error.message;
            renderWorkItemMaterializationPreview();
            showMessage(`物化预览失败：${error.message}`, workItemMutationMessageKind(error));
          }
        } else if (action === 'reparallelize-plan') {
          const previewMode = 'maximize_safe';
          if (parallelizationMode !== previewMode) {
            rememberWorkItemParallelizationMode(previewMode);
            renderWorkItemActions();
          }
          try {
            state.selectedWorkItemReparallelizationPreview = null;
            state.selectedWorkItemMaterializationPreviewError = null;
            renderWorkItemMaterializationPreview();
            const preview = await api(`${base}/plans/${encodedPlanId}/reparallelize`, {
              method: 'POST',
              body: JSON.stringify({
                parallelizationMode: previewMode,
                manifestNormalization: true,
                contractTransform: true,
                persist: false,
              }),
            });
            state.selectedWorkItemReparallelizationPreview = preview;
            renderWorkItemMaterializationPreview();
            const diagnostics = preview.diagnostics || preview.executionPlan?.parallelizationDiagnostics || null;
            if (isParallelCapacityUnderutilized(previewMode, diagnostics)) {
              showMessage('已调用 /reparallelize 重新编译 Maximize Safe 预览，但 Plan 仍被 hard deps / conflicts 串行化。请查看下方诊断。', 'warn');
            } else {
              showMessage('已调用 /reparallelize 重新编译当前 Plan（仅预览，未持久化）。', 'ok');
            }
          } catch (error) {
            state.selectedWorkItemReparallelizationPreview = null;
            state.selectedWorkItemMaterializationPreviewError = error.message;
            renderWorkItemMaterializationPreview();
            showMessage(`重新并行化预览失败：${error.message}`, workItemMutationMessageKind(error));
          }
        } else if (action === 'materialize-plan') {
          const autoStart = workItemMaterializationAutoStart();
          const maxParallel = workItemMaterializationMaxParallel();
          if (!window.confirm('确认要将当前 Plan 物化为任务吗？该操作会写入任务和关联关系。')) return;
          const payload = {
            mode: materializationMode,
            parallelizationMode,
            require_preview_accepted: false,
            autoStart,
          };
          if (autoStart) payload.maxParallel = maxParallel;
          const result = await api(`${base}/plans/${encodedPlanId}/materialize`, {
            method: 'POST',
            body: JSON.stringify(payload),
          });
          const taskLabel = (result.task_ids || []).join(', ') || 'none';
          const autoStartError = result.autoStartError || null;
          const execution = result.execution || null;
          if (autoStartError) {
            showMessage(`${result.message} Tasks: ${taskLabel}。Plan 已物化，但自动启动执行工作流失败：${autoStartError.reason || '未知错误'}。请检查 Temporal / worker 状态后手动启动执行工作流。`, 'bad');
          } else if (execution) {
            state.selectedWorkItemAutoStartError = null;
            const executionId = execution.executionRunId || execution.execution_run_id || execution.workflowId || execution.workflow_id || '-';
            showMessage(`${result.message} Tasks: ${taskLabel}。已启动 WorkItem 执行工作流（${executionId}，状态 ${execution.status || '-'}，并行数 ${execution.maxParallel || execution.max_parallel || '-'}）。`, 'ok');
          } else {
            state.selectedWorkItemAutoStartError = null;
            showMessage(`${result.message} Tasks: ${taskLabel}`, 'ok');
          }
          await refreshSelectedWorkItemAfterMutation();
          if (autoStartError) {
            state.selectedWorkItemAutoStartError = autoStartError;
            renderWorkItemMaterializedTasks();
          }
        }
      } catch (error) {
        if (action === 'materialize-plan') {
          state.selectedWorkItemMaterializationPreview = null;
          state.selectedWorkItemMaterializationPreviewError = error.message;
          state.selectedWorkItemAutoStartError = null;
          renderWorkItemMaterializationPreview();
          renderWorkItemMaterializedTasks();
        }
        showMessage(`WorkItem 操作失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        if (action !== 'generate-plan' || !state.planningJob || ['succeeded', 'failed'].includes(state.planningJob.status)) {
          setWorkItemActionPending(false);
        }
      }
    }

    async function approveSelectedWorkItemGate(gateStage) {
      if (!gateStage) return;
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已生成 Plan 的 WorkItem。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/human-gates/${encodeURIComponent(gateStage)}/approve`, {
          method: 'POST',
          body: JSON.stringify({ decided_by: 'ui', reason: 'Approved from UI' }),
        });
        showMessage(`Gate 已批准：${gateStage}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`批准 Gate 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function submitWorkItemPlanClarifications() {
      if (!state.selectedProjectId || !state.selectedWorkItemId) {
        showMessage('请先选择 WorkItem。', 'warn');
        return;
      }
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      const openQuestions = state.selectedWorkItemPlanDetail?.plan?.open_questions || [];
      if (!base || !planId || !openQuestions.length) {
        showMessage('当前 Plan 没有待补全问题。', 'warn');
        return;
      }
      const fields = [...document.querySelectorAll('[data-open-question-answer-index]')];
      const answers = fields.map((field) => ({
        question_index: Number.parseInt(field.dataset.openQuestionAnswerIndex, 10),
        answer: field.value.trim(),
      })).sort((left, right) => left.question_index - right.question_index);
      if (answers.length !== openQuestions.length || answers.some((answer) => !answer.answer || Number.isNaN(answer.question_index))) {
        showMessage('请补全所有 Open questions 后再提交。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      state.selectedWorkItemMaterializationPreview = null;
      state.selectedWorkItemMaterializationPreviewError = null;
      state.selectedWorkItemAutoStartError = null;
      renderWorkItemMaterializationPreview();
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/clarifications`, {
          method: 'POST',
          body: JSON.stringify({ answers, answered_by: 'ui' }),
        });
        showMessage('补充信息已保存，正在重新生成 Plan。', 'ok');
        await startWorkItemPlanGenerationStream(base);
      } catch (error) {
        showMessage(`提交补充信息失败：${error.message}`, workItemMutationMessageKind(error));
        setWorkItemActionPending(false);
      }
    }

    function handleWorkItemPlanDetailClick(event) {
      const button = event.target.closest('[data-work-item-plan-clarify-submit]');
      if (!button) return;
      event.preventDefault();
      event.stopPropagation();
      submitWorkItemPlanClarifications();
    }

    async function startSelectedWorkItemIntegration({ forceRestart = false } = {}) {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已生成 Plan 的 WorkItem。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        const run = await api(`${base}/integration/start`, {
          method: 'POST',
          body: JSON.stringify({ planId, forceRestart }),
        });
        showMessage(`Integration Arbiter 已启动：${run.workflowId || run.workflow_id || run.id}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`启动集成失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    function handleWorkItemIntegrationClick(event) {
      const startButton = event.target.closest('[data-work-item-integration-start]');
      if (startButton) {
        event.preventDefault();
        event.stopPropagation();
        startSelectedWorkItemIntegration({ forceRestart: false });
        return;
      }
      const forceButton = event.target.closest('[data-work-item-integration-force]');
      if (forceButton) {
        event.preventDefault();
        event.stopPropagation();
        if (!window.confirm('确认要强制重新启动 Integration Arbiter 吗？已有活动集成可能会被新 attempt 替代。')) return;
        startSelectedWorkItemIntegration({ forceRestart: true });
      }
    }

    function handleWorkItemActionsClick(event) {
      const button = event.target.closest('[data-work-item-action]');
      if (!button) return;
      event.preventDefault();
      event.stopPropagation();
      runWorkItemAction(button.dataset.workItemAction);
    }

    function handleWorkItemActionsChange(event) {
      if (event.target.matches('#work-item-materialization-auto-start')) {
        updateWorkItemMaterializationAutoStartFields();
      }
      if (event.target.matches('#work-item-materialization-mode')) {
        rememberWorkItemMaterializationMode(event.target.value);
      }
      if (event.target.matches('#work-item-parallelization-mode')) {
        rememberWorkItemParallelizationMode(event.target.value);
        renderWorkItemActions();
      }
    }

    function materializedStartReasonLabel(reason) {
      const labels = {
        unsatisfied_dependency: '依赖未完成',
        upstream_integration_pending: '等待集成基线',
        batch_integration_required: '等待批次集成',
        human_gate_pending: '等待人工审批',
        human_gate_required: '需要人工介入',
        resource_lock_conflict: '资源锁冲突',
        predicted_resource_conflict: '预计资源冲突',
        parallelism_limit_reached: '达到最大并行数',
        already_running: '已在运行',
        already_succeeded: '已完成',
        not_startable_status: '状态不可启动',
        blocked_by_resource_lock: '被资源锁阻塞',
        project_task_capacity_full: '项目并发已满',
        work_item_task_capacity_full: 'WorkItem 并发已满',
        code_capacity_full: '代码任务并发已满',
        doc_test_capacity_full: '文档/测试任务并发已满',
        dry_run: '预检可执行',
      };
      return labels[reason] || reason || '未知原因';
    }

    function startReadyTaskId(item) {
      return item.taskId || item.task_id || item.task_id || '-';
    }

    function readyTaskIdsFromDryRun(result) {
      const explicit = result.selectedTaskIds || result.selected_task_ids || [];
      if (explicit.length) return explicit;
      return (result.skipped || [])
        .filter((item) => item.reason === 'dry_run')
        .map(startReadyTaskId)
        .filter(Boolean);
    }

    function startReadyBlockedPreview(blocked) {
      if (!blocked.length) return '';
      const preview = blocked.slice(0, 3).map((item) => {
        const hint = item.parallelizationHint || item.parallelization_hint || '';
        return `${startReadyTaskId(item)}: ${materializedStartReasonLabel(item.reason)}${hint ? `（${hint}` : ''}${hint ? '）' : ''}`;
      }).join('；');
      const suffix = blocked.length > 3 ? `；另有 ${blocked.length - 3} 个暂不可启动` : '';
      return `${preview}${suffix}`;
    }

    function startReadyDiagnosticsSummary(result) {
      const diagnostics = result.parallelizationDiagnostics || result.parallelization_diagnostics || null;
      if (!diagnostics) return '';
      const runtime = diagnostics.runtimeSelection || diagnostics.runtime_selection || {};
      const suggestions = diagnostics.suggestions || [];
      const fields = [];
      const effective = runtime.effectiveMaxParallel ?? runtime.effective_max_parallel ?? diagnostics.maxParallelism;
      const remaining = runtime.remainingReadyCount ?? runtime.remaining_ready_count;
      if (effective !== undefined && effective !== null) fields.push(`effectiveMaxParallel=${effective}`);
      if (remaining !== undefined && remaining !== null) fields.push(`remainingReady=${remaining}`);
      if (suggestions.length) fields.push(`建议：${suggestions.slice(0, 2).map((item) => item.message || item.type || '').filter(Boolean).join('；')}`);
      return fields.length ? ` 并行诊断：${fields.join('，')}。` : '';
    }

    function summarizeStartReadyResult(result, { dryRun = false } = {}) {
      const startedIds = result.startedTaskIds || result.started_task_ids || [];
      const readyIds = dryRun ? readyTaskIdsFromDryRun(result) : startedIds;
      const blocked = result.blocked || [];
      const skipped = (result.skipped || []).filter((item) => !dryRun || item.reason !== 'dry_run');
      const prefix = dryRun ? `预检完成：${readyIds.length} 个 ready 任务可启动` : `已启动 ${startedIds.length} 个 ready 任务`;
      const blockedText = blocked.length ? `，${blocked.length} 个暂不可启动` : '';
      const skippedText = skipped.length ? `，${skipped.length} 个已跳过` : '';
      const preview = startReadyBlockedPreview(blocked);
      const diagnostics = dryRun ? startReadyDiagnosticsSummary(result) : '';
      return `${prefix}${blockedText}${skippedText}。${preview}${diagnostics}`;
    }

    async function startSelectedWorkItemPlanReadyTasks({ dryRun = false } = {}) {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已物化的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        if (dryRun) {
          const result = await api(`${base}/plans/${encodeURIComponent(planId)}/execution/start-ready`, {
            method: 'POST',
            body: JSON.stringify({ dryRun: true }),
          });
          showMessage(summarizeStartReadyResult(result, { dryRun: true }), readyTaskIdsFromDryRun(result).length ? 'ok' : 'warn');
          return;
        }
        const maxParallel = workItemMaterializationMaxParallel();
        const body = { mode: 'temporal_parent_workflow' };
        if (maxParallel) body.maxParallel = maxParallel;
        const result = await api(`${base}/plans/${encodeURIComponent(planId)}/execution/start`, {
          method: 'POST',
          body: JSON.stringify(body),
        });
        const executionId = result.executionRunId || result.execution_run_id || result.workflowId || result.workflow_id || '-';
        showMessage(`已启动 WorkItem 执行工作流（${executionId}，状态 ${result.status || '-'}，并行数 ${result.maxParallel || result.max_parallel || '-'}）。`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`启动执行工作流失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function retrySelectedWorkItemMaterializedTask(taskId) {
      const base = workItemBasePath();
      if (!base || !taskId) {
        showMessage('请先选择 WorkItem 和失败任务。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        const result = await api(`${base}/tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' });
        const executionId = result.executionRunId || result.execution_run_id || result.workflowId || result.workflow_id || taskId;
        showMessage(`已启动 WorkItem 执行工作流重试失败任务：${executionId}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`重试失败任务失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function continueSelectedWorkItemPlanExecution() {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已启动 execution run 的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        const detail = await api(`${base}/plans/${encodeURIComponent(planId)}/execution/continue`, { method: 'POST' });
        state.selectedWorkItemExecutionDetail = detail;
        state.selectedWorkItemExecutionRun = detail.execution;
        showMessage(`已继续执行：${executionRunActionLabel(detail.nextAction?.action || detail.next_action?.action)}`, 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`继续 Execution Run 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function cancelSelectedWorkItemPlanExecution() {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已启动 execution run 的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/execution/cancel`, { method: 'POST' });
        showMessage('已取消 Execution Run。', 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`取消 Execution Run 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    async function retrySelectedWorkItemPlanExecution() {
      const base = workItemBasePath();
      const planId = selectedWorkItemPlanId();
      if (!base || !planId) {
        showMessage('请先选择已启动 execution run 的 WorkItem Plan。', 'warn');
        return;
      }
      clearMessage();
      setWorkItemActionPending(true);
      try {
        await api(`${base}/plans/${encodeURIComponent(planId)}/execution/retry`, {
          method: 'POST',
          body: JSON.stringify({ failedOnly: true }),
        });
        showMessage('已重试 Execution Run 的失败任务。', 'ok');
        await refreshSelectedWorkItemAfterMutation();
      } catch (error) {
        showMessage(`重试 Execution Run 失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        setWorkItemActionPending(false);
      }
    }

    function handleWorkItemApprovalsClick(event) {
      const button = event.target.closest('[data-work-item-gate-stage]');
      if (!button) return;
      approveSelectedWorkItemGate(button.dataset.workItemGateStage);
    }

    function handleWorkItemMaterializedTasksClick(event) {
      const continueExecutionButton = event.target.closest('[data-work-item-execution-continue]');
      if (continueExecutionButton) {
        continueSelectedWorkItemPlanExecution();
        return;
      }
      const retryExecutionButton = event.target.closest('[data-work-item-execution-retry]');
      if (retryExecutionButton) {
        retrySelectedWorkItemPlanExecution();
        return;
      }
      const cancelExecutionButton = event.target.closest('[data-work-item-execution-cancel]');
      if (cancelExecutionButton) {
        cancelSelectedWorkItemPlanExecution();
        return;
      }
      const dryRunButton = event.target.closest('[data-work-item-plan-start-ready-dry-run]');
      if (dryRunButton) {
        startSelectedWorkItemPlanReadyTasks({ dryRun: true });
        return;
      }
      const startReadyButton = event.target.closest('[data-work-item-plan-start-ready]');
      if (startReadyButton) {
        startSelectedWorkItemPlanReadyTasks({ dryRun: false });
        return;
      }
      const retryButton = event.target.closest('[data-work-item-task-retry]');
      if (retryButton) {
        retrySelectedWorkItemMaterializedTask(retryButton.dataset.workItemTaskRetry);
        return;
      }
      const viewButton = event.target.closest('[data-work-item-task-view]');
      if (viewButton) {
        selectTask(viewButton.dataset.workItemTaskView);
        return;
      }
    }

    function humanParticipationStatusGroup(item) {
      return item?.human_gate?.status === 'PENDING' ? 'PENDING' : 'HANDLED';
    }

    function filteredHumanParticipationItems() {
      const search = state.humanParticipationSearch.trim().toLowerCase();
      return [...state.humanParticipation]
        .filter((item) => {
          const gate = item.human_gate || {};
          const task = item.task || {};
          const metadata = gate.metadata || {};
          if (state.humanParticipationFilter !== 'ALL'
            && humanParticipationStatusGroup(item) !== state.humanParticipationFilter) {
            return false;
          }
          if (state.humanParticipationStatusFilter !== 'ALL'
            && gate.status !== state.humanParticipationStatusFilter) {
            return false;
          }
          if (!search) return true;
          return [
            task.title,
            task.id,
            gate.id,
            gate.status,
            gate.risk_reason,
            gate.decision_reason,
            metadata.gate_type,
            metadata.node_id,
          ].some((value) => String(value || '').toLowerCase().includes(search));
        })
        .sort((left, right) => {
          const leftPending = left.human_gate?.status === 'PENDING' ? 0 : 1;
          const rightPending = right.human_gate?.status === 'PENDING' ? 0 : 1;
          if (leftPending !== rightPending) return leftPending - rightPending;
          return String(right.human_gate?.requested_at || '').localeCompare(String(left.human_gate?.requested_at || ''));
        });
    }

    function renderHumanParticipationSummary(counts = state.humanParticipationCounts) {
      const summary = [
        ['Total', counts.TOTAL || state.humanParticipation.length, '全部人工参与记录'],
        ['Pending', counts.PENDING || 0, '等待人工处理'],
        ['Approved', counts.APPROVED || 0, '已确认继续'],
        ['Changes', counts.CHANGES_REQUESTED || 0, '要求修改'],
        ['Rejected/Expired', (counts.REJECTED || 0) + (counts.EXPIRED || 0), '拒绝或过期'],
      ];
      document.querySelector('#human-participation-summary').innerHTML = summary.map(([label, value, note]) => `
        <article class="panel summary-card">
          <span class="muted">${escapeHtml(label)}</span>
          <strong>${escapeHtml(value)}</strong>
          <small class="muted">${escapeHtml(note)}</small>
        </article>
      `).join('');
    }

    function renderHumanParticipationItem(item) {
      const gate = item.human_gate || {};
      const task = item.task || {};
      const metadata = gate.metadata || {};
      const isPending = gate.status === 'PENDING';
      const isAutoDecided = metadata.auto_decided === true;
      const gateType = metadata.gate_type || 'human_gate';
      const actions = isPending ? `
        <div class="row">
          <button type="button" data-human-gate-action="approve" data-human-gate-id="${escapeHtml(gate.id)}">确认</button>
          <button class="secondary" type="button" data-human-gate-action="request-changes" data-human-gate-id="${escapeHtml(gate.id)}">要求修改</button>
          <button class="secondary" type="button" data-human-gate-action="reject" data-human-gate-id="${escapeHtml(gate.id)}">拒绝</button>
        </div>
      ` : '';
      return `
        <article class="artifact stage-card ${isPending ? 'pending' : 'completed'}">
          <div class="row">
            <div>
              <strong title="${escapeHtml(task.id || '')}">${escapeHtml(task.title || task.id || '未知任务')}</strong>
              <p class="muted">Gate Type：${escapeHtml(gateType)} · ${escapeHtml(gate.id || '')}</p>
            </div>
            <div class="row">
              ${isAutoDecided ? '<span class="badge ok">AUTO APPROVED</span>' : ''}
              <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status || 'UNKNOWN')}</span>
              <span class="badge ${badgeClass(gate.status)}">${escapeHtml(gate.status || 'UNKNOWN')}</span>
            </div>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">风险等级</small>
              <div>${escapeHtml(gate.risk_level || metadata.risk_level || 'medium')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">请求时间</small>
              <div>${escapeHtml(formatDateTime(gate.requested_at))}</div>
            </div>
            <div class="detail-item">
              <small class="muted">处理时间</small>
              <div>${escapeHtml(formatDateTime(gate.decided_at))}</div>
            </div>
            <div class="detail-item">
              <small class="muted">原因</small>
              <div>${escapeHtml(gate.decision_reason || gate.risk_reason || '')}</div>
            </div>
          </div>
          <div class="row">
            <button class="secondary" type="button" data-human-participation-task-id="${escapeHtml(task.id || '')}">查看任务</button>
          </div>
          ${actions}
        </article>
      `;
    }

    function renderHumanParticipation(counts = state.humanParticipationCounts) {
      renderHumanParticipationProjectScope();
      renderHumanParticipationSummary(counts);
      const groupFilter = document.querySelector('#human-participation-filter');
      const statusFilter = document.querySelector('#human-participation-status-filter');
      const searchInput = document.querySelector('#human-participation-search');
      if (groupFilter) groupFilter.value = state.humanParticipationFilter;
      if (statusFilter) statusFilter.value = state.humanParticipationStatusFilter;
      if (searchInput) searchInput.value = state.humanParticipationSearch;
      const items = filteredHumanParticipationItems();
      document.querySelector('#human-participation-list').innerHTML = items.length
        ? items.map(renderHumanParticipationItem).join('')
        : '<p class="muted">暂无需要人工参与或已处理的任务。</p>';
      document.querySelectorAll('[data-human-participation-task-id]').forEach((button) => {
        button.addEventListener('click', () => selectTask(button.dataset.humanParticipationTaskId));
      });
      bindHumanGateActions();
    }

    async function loadHumanParticipation() {
      renderHumanParticipationProjectScope();
      if (!state.selectedProjectId) {
        state.humanParticipation = [];
        state.humanParticipationCounts = {};
        renderHumanParticipation();
        document.querySelector('#human-participation-last-refresh').textContent = '请先创建或选择项目';
        return;
      }
      const response = await api(`/projects/${state.selectedProjectId}/human-participation?limit=200`);
      state.humanParticipation = response.items || [];
      state.humanParticipationCounts = response.counts || {};
      renderHumanParticipation(state.humanParticipationCounts);
      const refreshTime = new Date().toLocaleTimeString();
      document.querySelector('#human-participation-last-refresh').textContent = `刷新于 ${refreshTime}`;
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

    function eventStage(event) {
      return event.payload?.stage || event.payload?.graph_stage || event.payload?.step || null;
    }

    function artifactForStage(stage, artifacts) {
      return artifacts.find((artifact) => artifactStage(artifact) === stage) || null;
    }

    function latestArtifactOfType(artifacts, type) {
      return [...(artifacts || [])].reverse().find((artifact) => artifact.type === type) || null;
    }

    function eventsForStage(stage, events) {
      return events.filter((event) => eventStage(event) === stage);
    }

    function stageStatusFromDetail(stage, artifacts, events) {
      const artifact = artifactForStage(stage, artifacts);
      if (artifact) return artifactStageStatus(artifact);
      const stageEvents = eventsForStage(stage, events);
      if (stageEvents.some((event) => event.type === 'GRAPH_STEP_FAILED')) return 'FAILED';
      if (stageEvents.some((event) => event.type === 'GRAPH_STEP_COMPLETED')) return 'COMPLETED';
      if (stageEvents.some((event) => event.type === 'GRAPH_STEP_STARTED')) return 'STARTED';
      return 'PENDING';
    }

    function errorReason(error) {
      if (!error || typeof error !== 'object') return '';
      if (typeof error.reason === 'string' && error.reason.trim()) return error.reason.trim();
      if (typeof error.error === 'string' && error.error.trim()) {
        const prefix = typeof error.error_type === 'string' && error.error_type.trim() ? `${error.error_type.trim()}: ` : '';
        return `${prefix}${error.error.trim()}`;
      }
      return '';
    }

    function isGenericTemporalFailureReason(reason) {
      return ['activity task failed', 'task failed: activity task failed'].includes(
        String(reason || '').trim().toLowerCase().replace(/\s+/g, ' '),
      );
    }

    function graphStepFailureReason(event) {
      const payload = event.payload || {};
      const message = payload.error || event.message;
      if (!message) return '';
      const prefix = payload.error_type ? `${payload.error_type}: ` : '';
      return `${eventStage(event) || 'Graph step'} failed: ${prefix}${message}`;
    }

    function verificationFailureReason(event) {
      const payload = event.payload || {};
      if (payload.accepted || payload.allowed_exit_code || payload.stage_status === 'SKIPPED') {
        return '';
      }
      const command = payload.command || 'verify command';
      const exitCode = payload.exit_code ?? 'unknown';
      return `Verification failed: ${command} exited with ${exitCode}`;
    }

    function isGenericWorkflowNodeFailureReason(reason) {
      const normalized = String(reason || '').trim().toLowerCase().replace(/\s+/g, ' ');
      return normalized === 'workflow node returned failed status'
        || normalized.endsWith(': workflow node returned failed status');
    }

    function failureReasonFromDetail(detail) {
      const taskStatus = String(detail.task?.status || '').toUpperCase();
      if (['SUCCEEDED', 'CANCELLED'].includes(taskStatus)) return '';

      const workflowRuns = [...(detail.workflow_runs || [])];
      const activeWorkflowRun = latestRunFrom(workflowRuns);
      const activeWorkflowRunId = activeWorkflowRun?.id || null;
      const allowUnscoped = workflowRuns.length <= 1;
      const belongsToActiveRun = (value) => (
        !activeWorkflowRunId || value === activeWorkflowRunId || (value == null && allowUnscoped)
      );

      const events = [...(detail.events || [])].reverse();
      let taskFailureFallback = '';
      let genericTaskFailureFallback = '';
      let genericGraphFailureFallback = '';
      for (const event of events) {
        const payload = event.payload || {};
        if (!belongsToActiveRun(payload.workflow_run_id)) continue;
        if (event.type === 'VERIFY_FAILED') {
          const reason = verificationFailureReason(event);
          if (reason) return reason;
        }
        if (event.type === 'GRAPH_STEP_FAILED') {
          const reason = graphStepFailureReason(event);
          if (reason && isGenericWorkflowNodeFailureReason(payload.error)) {
            genericGraphFailureFallback = genericGraphFailureFallback || reason;
          } else if (reason) {
            return reason;
          }
        }
        if (event.type === 'TASK_FAILED' && payload.reason) {
          const reason = `Task failed: ${payload.reason}`;
          if (isGenericTemporalFailureReason(payload.reason)) {
            genericTaskFailureFallback = genericTaskFailureFallback || reason;
          } else {
            taskFailureFallback = taskFailureFallback || reason;
          }
        }
      }
      const failedNodeRuns = [...(detail.workflow_node_runs || [])].reverse();
      for (const run of failedNodeRuns) {
        if (!belongsToActiveRun(run.workflow_run_id) || run.status !== 'FAILED') continue;
        const reason = errorReason(run.error);
        if (reason && !isGenericWorkflowNodeFailureReason(reason)) {
          return `${run.node_id || 'Workflow node'} failed: ${reason}`;
        }
      }
      if (activeWorkflowRun?.status === 'FAILED') {
        const reason = errorReason(activeWorkflowRun.error);
        if (reason && !isGenericTemporalFailureReason(reason)) return `Workflow failed: ${reason}`;
      }
      return taskFailureFallback || genericGraphFailureFallback || genericTaskFailureFallback;
    }

    function resourceLockValue(lock, camelKey, snakeKey) {
      return lock?.[camelKey] ?? lock?.[snakeKey] ?? null;
    }

    function renderTaskLink(taskId) {
      if (!taskId || taskId === '-') return escapeHtml(taskId || '-');
      return `<a href="${taskDetailRouteHash(taskId)}" data-task-id="${escapeHtml(taskId)}">${escapeHtml(shortId(taskId))}</a>`;
    }

    function isStaleResourceLock(lock) {
      const status = String(lock?.status || '').toUpperCase();
      const expiresAt = resourceLockValue(lock, 'expiresAt', 'expires_at');
      if (status !== 'ACTIVE' || !expiresAt) return false;
      const parsed = Date.parse(expiresAt);
      return Number.isFinite(parsed) && parsed <= Date.now();
    }

    function renderResourceLocks(locks, { title = 'Resource locks', staleWarning = false } = {}) {
      if (!Array.isArray(locks) || !locks.length) return '';
      const hasStale = staleWarning || locks.some(isStaleResourceLock);
      return `
        <div class="callout ${hasStale ? 'warn' : ''} stack">
          <strong>${escapeHtml(title)}</strong>
          ${hasStale ? '<p class="muted">Stale lock warning：部分 active locks 的 TTL 已过期但尚未被 reconciler 回收。</p>' : ''}
          <div class="artifact-list">
            ${locks.map((lock) => {
              const resourceKey = resourceLockValue(lock, 'resourceKey', 'resource_key') || '-';
              const holderType = resourceLockValue(lock, 'holderType', 'holder_type') || '-';
              const holderId = resourceLockValue(lock, 'holderId', 'holder_id') || '-';
              const taskId = resourceLockValue(lock, 'taskId', 'task_id') || '-';
              const workflowRunId = resourceLockValue(lock, 'workflowRunId', 'workflow_run_id') || '-';
              const acquiredAt = resourceLockValue(lock, 'acquiredAt', 'acquired_at') || '-';
              const heartbeatAt = resourceLockValue(lock, 'heartbeatAt', 'heartbeat_at') || '-';
              const expiresAt = resourceLockValue(lock, 'expiresAt', 'expires_at') || '-';
              const stale = isStaleResourceLock(lock);
              return `
                <article class="artifact stage-card ${stale ? 'warn' : ''}">
                  <div class="row">
                    <strong class="workflow-table-mono">${escapeHtml(resourceKey)}</strong>
                    <span class="badge ${stale ? 'warn' : badgeClass(lock.status || 'active')}">${escapeHtml(lock.mode || '-')} · ${escapeHtml(lock.status || '-')}${stale ? ' · stale' : ''}</span>
                  </div>
                  <div class="detail-grid">
                    <div class="detail-item"><small class="muted">Holder</small><div>${escapeHtml(holderType)} · ${escapeHtml(shortId(holderId))}</div></div>
                    <div class="detail-item"><small class="muted">Holder task link</small><div>${renderTaskLink(taskId)}</div></div>
                    <div class="detail-item"><small class="muted">Workflow Run</small><div>${escapeHtml(shortId(workflowRunId))}</div></div>
                    <div class="detail-item"><small class="muted">Acquired</small><div>${escapeHtml(acquiredAt)}</div></div>
                    <div class="detail-item"><small class="muted">Heartbeat</small><div>${escapeHtml(heartbeatAt)}</div></div>
                    <div class="detail-item"><small class="muted">Expires</small><div>${escapeHtml(expiresAt)}</div></div>
                  </div>
                  ${lock.metadata ? `<pre class="log-content">${escapeHtml(formatPayload(lock.metadata))}</pre>` : ''}
                </article>
              `;
            }).join('')}
          </div>
        </div>
      `;
    }

    function renderResourceLockBlocking(detail) {
      const task = detail.task || {};
      const blocking = detail.resourceLockBlocking || detail.resource_lock_blocking || null;
      if (task.status !== 'BLOCKED_BY_RESOURCE_LOCK' && !blocking) return '';
      const resourceKey = blocking?.resource_key || blocking?.resourceKey || blocking?.requested_resource_key || blocking?.requestedResourceKey || '-';
      const requestedMode = blocking?.requested_mode || blocking?.requestedMode || '-';
      const blockingResourceKey = blocking?.blocking_resource_key || blocking?.blockingResourceKey || resourceKey;
      const blockingMode = blocking?.blocking_mode || blocking?.blockingMode || '-';
      const blockingHolderId = blocking?.blocking_holder_id || blocking?.blockingHolderId || blocking?.holder_id || blocking?.holderId || '-';
      const blockingTaskId = blocking?.blocking_task_id || blocking?.blockingTaskId || blocking?.conflicting_task_id || blocking?.conflictingTaskId || '-';
      const conflictReason = blocking?.conflict_reason || blocking?.conflictReason || blocking?.reason || blocking?.message || 'resource_lock_conflict';
      const heartbeatAt = blocking?.blocking_lock_heartbeat_at || blocking?.blockingLockHeartbeatAt || blocking?.lock_heartbeat_at || blocking?.lockHeartbeatAt || blocking?.heartbeat_at || blocking?.heartbeatAt || '-';
      const expiresAt = blocking?.blocking_lock_expires_at || blocking?.blockingLockExpiresAt || blocking?.expires_at || blocking?.expiresAt || blocking?.lock_expires_at || blocking?.lockExpiresAt || '-';
      return `
        <div class="callout warn stack">
          <strong>Blocked by resource lock</strong>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Requested resource</small><div class="workflow-table-mono">${escapeHtml(resourceKey)} · ${escapeHtml(requestedMode)}</div></div>
            <div class="detail-item"><small class="muted">Blocking resource</small><div class="workflow-table-mono">${escapeHtml(blockingResourceKey)} · ${escapeHtml(blockingMode)}</div></div>
            <div class="detail-item"><small class="muted">Blocking holder</small><div>${escapeHtml(shortId(blockingHolderId))}</div></div>
            <div class="detail-item"><small class="muted">Blocking task</small><div>${renderTaskLink(blockingTaskId)}</div></div>
            <div class="detail-item"><small class="muted">Conflict reason</small><div>${escapeHtml(conflictReason)}</div></div>
            <div class="detail-item"><small class="muted">Heartbeat</small><div>${escapeHtml(heartbeatAt)}</div></div>
            <div class="detail-item"><small class="muted">Lock expires</small><div>${escapeHtml(expiresAt)}</div></div>
          </div>
          <p class="muted">下一步：等待锁释放后重试该任务，或重新运行 start-ready 调度。</p>
          ${blocking ? `<details><summary>Resource lock payload</summary><pre class="log-content">${escapeHtml(formatPayload(blocking))}</pre></details>` : ''}
        </div>
      `;
    }

    function blockerValue(blocker, camelKey, snakeKey) {
      return blocker?.[camelKey] ?? blocker?.[snakeKey] ?? null;
    }

    function renderTaskBlockers(blockers) {
      if (!Array.isArray(blockers) || !blockers.length) return '';
      return `
        <div class="callout warn stack">
          <strong>Task Blockers</strong>
          <div class="artifact-list">
            ${blockers.map((blocker) => {
              const kind = blocker.kind || 'workflow_state';
              const resourceKey = blockerValue(blocker, 'resourceKey', 'resource_key');
              const blockingResourceKey = blockerValue(blocker, 'blockingResourceKey', 'blocking_resource_key');
              const blockingTaskId = blockerValue(blocker, 'blockingTaskId', 'blocking_task_id');
              const heartbeatAt = blockerValue(blocker, 'blockingLockHeartbeatAt', 'blocking_lock_heartbeat_at');
              const expiresAt = blockerValue(blocker, 'blockingLockExpiresAt', 'blocking_lock_expires_at');
              const upstreamTaskIds = blockerValue(blocker, 'upstreamTaskIds', 'upstream_task_ids') || [];
              return `
                <article class="artifact stage-card">
                  <div class="row">
                    <strong>${escapeHtml(kind)}</strong>
                    <span class="badge warn">${escapeHtml(blocker.reason || '-')}</span>
                  </div>
                  <p class="muted">${escapeHtml(blocker.message || '')}</p>
                  <div class="detail-grid">
                    ${resourceKey ? `<div class="detail-item"><small class="muted">Requested resource</small><div class="workflow-table-mono">${escapeHtml(resourceKey)} · ${escapeHtml(blockerValue(blocker, 'requestedMode', 'requested_mode') || '-')}</div></div>` : ''}
                    ${blockingResourceKey ? `<div class="detail-item"><small class="muted">Blocking resource</small><div class="workflow-table-mono">${escapeHtml(blockingResourceKey)} · ${escapeHtml(blockerValue(blocker, 'blockingMode', 'blocking_mode') || '-')}</div></div>` : ''}
                    ${blockerValue(blocker, 'blockingHolderId', 'blocking_holder_id') ? `<div class="detail-item"><small class="muted">Blocking holder</small><div>${escapeHtml(shortId(blockerValue(blocker, 'blockingHolderId', 'blocking_holder_id')))}</div></div>` : ''}
                    ${blockingTaskId ? `<div class="detail-item"><small class="muted">Blocking task</small><div>${renderTaskLink(blockingTaskId)}</div></div>` : ''}
                    ${heartbeatAt ? `<div class="detail-item"><small class="muted">Heartbeat</small><div>${escapeHtml(heartbeatAt)}</div></div>` : ''}
                    ${expiresAt ? `<div class="detail-item"><small class="muted">Expires</small><div>${escapeHtml(expiresAt)}</div></div>` : ''}
                    ${upstreamTaskIds.length ? `<div class="detail-item"><small class="muted">Upstream tasks</small><div>${upstreamTaskIds.map(renderTaskLink).join(', ')}</div></div>` : ''}
                    ${blockerValue(blocker, 'nextAction', 'next_action') ? `<div class="detail-item"><small class="muted">Next action</small><div>${escapeHtml(blockerValue(blocker, 'nextAction', 'next_action'))}</div></div>` : ''}
                  </div>
                </article>
              `;
            }).join('')}
          </div>
        </div>
      `;
    }

    function eventSummary(event) {
      const payload = event.payload || {};
      if (event.type === 'TASK_FAILED' && payload.reason) {
        return `
          <div class="event-summary">
            <strong>Failure reason:</strong> ${escapeHtml(payload.reason)}
          </div>
        `;
      }
      if (event.type === 'GRAPH_STEP_FAILED') {
        const error = [payload.error_type, payload.error || event.message]
          .filter(Boolean)
          .join(': ');
        const stage = eventStage(event) || 'UNKNOWN';
        return `
          <div class="event-summary">
            <strong>Step failure:</strong> ${escapeHtml(stage)} · ${escapeHtml(error)}
          </div>
        `;
      }
      if (event.type === 'VERIFY_COMPLETED' && (payload.stage_status === 'SKIPPED' || (payload.accepted && payload.passed === false) || payload.allowed_exit_code)) {
        const command = payload.command || 'verify command';
        const exitCode = payload.exit_code ?? 'unknown';
        const summary = payload.summary || 'Verification accepted.';
        return `
          <div class="event-summary">
            <strong>Verify accepted:</strong> ${escapeHtml(command)} · exit ${escapeHtml(exitCode)} · ${escapeHtml(summary)}
          </div>
        `;
      }
      if (event.type === 'VERIFY_FAILED') {
        const command = payload.command || 'verify command';
        const exitCode = payload.exit_code ?? 'unknown';
        if (payload.accepted || payload.allowed_exit_code || payload.stage_status === 'SKIPPED') {
          const summary = payload.summary || 'Verification accepted.';
          return `
            <div class="event-summary">
              <strong>Verify accepted:</strong> ${escapeHtml(command)} · exit ${escapeHtml(exitCode)} · ${escapeHtml(summary)}
            </div>
          `;
        }
        return `
          <div class="event-summary">
            <strong>Verify failed:</strong> ${escapeHtml(command)} · exit ${escapeHtml(exitCode)}
          </div>
        `;
      }
      return '';
    }

    function stageSummary(payload) {
      if (!payload || typeof payload !== 'object' || !payload.stage) return '';
      const status = payload.stage_status ? ` · ${payload.stage_status}` : '';
      const badge = badgeClass(payload.stage_status || payload.stage);
      return `
        <p>
          <span class="badge ${badge}">
            ${escapeHtml(payload.stage)}${escapeHtml(status)}
          </span>
        </p>
      `;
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
          ${eventSummary(event)}
          ${payload ? `
            <details>
              <summary>Payload</summary>
              <pre>${escapeHtml(payload)}</pre>
            </details>
          ` : ''}
        </article>
      `;
    }

    function renderOutputBlock(label, output, open = false) {
      if (!output) return '';
      return `
        <details class="output-block" ${open ? 'open' : ''}>
          <summary>${escapeHtml(label)}</summary>
          <pre>${escapeHtml(output)}</pre>
        </details>
      `;
    }

    function renderVerifyOutput(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const rows = [
        ['Passed', payload.passed],
        ['Exit code', payload.exit_code],
        ['Command', payload.command],
        ['CWD', payload.cwd],
        [
          'Duration',
          payload.duration_ms === undefined ? undefined : `${payload.duration_ms}ms`,
        ],
        ['Timed out', payload.timed_out],
      ].filter(([, value]) => value !== undefined && value !== null && value !== '');
      const output = [
        renderOutputBlock('stdout', payload.stdout),
        renderOutputBlock('stderr', payload.stderr, Boolean(payload.stderr)),
      ].join('');
      return `
        <section class="verify-output" aria-label="Verification output">
          <h4>验证输出</h4>
          ${rows.length ? `<div class="detail-grid">${rows.map(([label, value]) => `
            <div class="detail-item">
              <small class="muted">${escapeHtml(label)}</small>
              <div>${escapeHtml(previewValue(value))}</div>
            </div>
          `).join('')}</div>` : ''}
          ${output || '<p class="muted">无验证输出。</p>'}
        </section>
      `;
    }

    function renderPatchPreview(payload) {
      if (!payload || typeof payload !== 'object' || !payload.diff) return '';
      const applied = payload.applied === true ? '已应用' : '未应用 / patch proposal only';
      return `
        <section class="patch-preview" aria-label="Patch proposal">
          <h4>Patch 提案</h4>
          <p><span class="badge ${payload.applied === true ? 'ok' : 'warn'}">${applied}</span></p>
          <pre>${escapeHtml(payload.diff)}</pre>
        </section>
      `;
    }

    function renderListItems(items) {
      if (!Array.isArray(items) || !items.length) return '<p class="muted">无。</p>';
      return `<ul>${items.map((item) => `<li>${escapeHtml(previewValue(item))}</li>`).join('')}</ul>`;
    }

    function renderDiffReviewPackage(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const commands = payload.test_results?.commands || [];
      return `
        <section class="diff-review-package" aria-label="Diff review package">
          <h4>变更审核包</h4>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">测试状态</small>
              <div>${escapeHtml(payload.test_results?.status || 'UNKNOWN')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">建议</small>
              <div>${escapeHtml(payload.recommendation || 'manual_review')}</div>
            </div>
          </div>
          <h5>变更摘要</h5>
          <p>${escapeHtml(payload.summary || '')}</p>
          <h5>修改文件列表</h5>
          ${renderListItems(payload.changed_files)}
          <h5>关键 diff</h5>
          ${renderListItems(payload.notable_diffs)}
          ${payload.diff_preview ? `<details><summary>Diff preview</summary><pre>${escapeHtml(payload.diff_preview)}</pre></details>` : ''}
          <h5>测试结果</h5>
          ${commands.length ? `<div class="detail-grid">${commands.map((command) => `
            <div class="detail-item">
              <small class="muted">${escapeHtml(command.artifact_type || 'command')}</small>
              <div>${escapeHtml(command.command || (command.argv || []).join(' ') || 'unknown')}</div>
              <small class="muted">${escapeHtml(command.stage_status || command.exit_code || '')}</small>
            </div>
          `).join('')}</div>` : '<p class="muted">无测试结果。</p>'}
          <h5>风险点</h5>
          ${renderListItems(payload.risk_notes)}
          <h5>未解决问题</h5>
          ${renderListItems(payload.unresolved_issues)}
        </section>
      `;
    }

    function renderDeliveryReport(payload) {
      if (!payload || typeof payload !== 'object') return '';
      const commands = payload.test_results?.commands || [];
      const decisions = Array.isArray(payload.human_gate_decisions) ? payload.human_gate_decisions : [];
      return `
        <section class="delivery-report" aria-label="Delivery report">
          <h3>交付总结</h3>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">任务状态</small>
              <div>${escapeHtml(payload.task_status || payload.status || 'UNKNOWN')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">验证结果</small>
              <div>${escapeHtml(payload.test_results?.status || 'UNKNOWN')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">PR 链接</small>
              <div>${payload.pr_link ? `<a href="${escapeHtml(payload.pr_link)}" target="_blank" rel="noreferrer">${escapeHtml(payload.pr_link)}</a>` : '无'}</div>
            </div>
          </div>
          <h4>需求摘要</h4>
          <p>${escapeHtml(payload.requirement_summary || '无。')}</p>
          <h4>实现摘要</h4>
          <p>${escapeHtml(payload.implementation_summary || payload.task_summary || '无。')}</p>
          <h4>修改文件</h4>
          ${renderListItems(payload.changed_files)}
          <h4>验证结果</h4>
          ${commands.length ? `<div class="detail-grid">${commands.map((command) => `
            <div class="detail-item">
              <small class="muted">${escapeHtml(command.artifact_type || 'command')}</small>
              <div>${escapeHtml(command.command || (command.argv || []).join(' ') || 'unknown')}</div>
              <small class="muted">${escapeHtml(command.stage_status || command.exit_code || '')}</small>
            </div>
          `).join('')}</div>` : '<p class="muted">无验证命令记录。</p>'}
          <h4>人工审批记录</h4>
          ${decisions.length ? `<ul>${decisions.map((decision) => `
            <li>
              ${escapeHtml(decision.gate_type || 'human_gate')}：${escapeHtml(decision.decision || decision.status || 'UNKNOWN')}
              by ${escapeHtml(decision.decided_by || 'unknown')}
              ${decision.decision_reason ? `，${escapeHtml(decision.decision_reason)}` : ''}
            </li>
          `).join('')}</ul>` : '<p class="muted">无人工审批记录。</p>'}
          <h4>PR / 发布结果</h4>
          <pre>${escapeHtml(formatPayload({ pr_result: payload.pr_result, merge_result: payload.merge_result, deployment_result: payload.deployment_result }))}</pre>
          <h4>遗留问题</h4>
          ${renderListItems(payload.known_issues)}
          <h4>后续建议</h4>
          ${renderListItems(payload.follow_up_recommendations)}
        </section>
      `;
    }

    function renderDeliveryReportLink(taskId, artifact = null) {
      if (!taskId || !artifact) return '';
      const href = taskDeliveryReportRouteHash(taskId);
      return `
        <article class="artifact">
          <div class="row">
            <div>
              <strong>交付报告已生成</strong>
              <p class="muted">${escapeHtml(artifact.type || 'DELIVERY_REPORT')} · ${escapeHtml(artifact.name || `Artifact ${artifact.id}`)}</p>
              <small class="muted">${escapeHtml(artifact.created_at || '')}</small>
            </div>
            <a class="nav-link" href="${escapeHtml(href)}">查看交付报告</a>
          </div>
          <p class="muted">报告可能较大，将在独立页面按需加载完整内容。</p>
        </article>
      `;
    }

    function renderArtifact(artifact) {
      if (artifact.type === 'DELIVERY_REPORT') {
        return renderDeliveryReportLink(state.selectedTaskId, artifact);
      }
      const payload = formatPayload(artifact.payload);
      const stage = artifactStage(artifact);
      const stageStatus = artifactStageStatus(artifact);
      const linkage = [
        artifact.workflow_run_id ? `workflow_run_id: ${artifact.workflow_run_id}` : '',
        artifact.node_run_id ? `node_run_id: ${artifact.node_run_id}` : '',
      ].filter(Boolean).join(' · ');
      return `
        <article class="artifact">
          <div class="row">
            <div>
              <strong>${escapeHtml(stage)} · ${escapeHtml(stageStatus)}</strong>
              <p class="muted">${escapeHtml(artifact.type)} · ${escapeHtml(artifact.name)}</p>
              ${linkage ? `<small class="muted">${escapeHtml(linkage)}</small>` : ''}
            </div>
            <small class="muted">${escapeHtml(artifact.created_at)}</small>
          </div>
          ${payloadPreview(artifact.payload)}
          ${artifact.type === 'DIFF_PREVIEW' ? renderPatchPreview(artifact.payload) : ''}
          ${artifact.type === 'DIFF_REVIEW_PACKAGE' ? renderDiffReviewPackage(artifact.payload) : ''}
          ${artifact.type === 'DELIVERY_REPORT' ? renderDeliveryReport(artifact.payload) : ''}
          ${['VERIFY_RESULT', 'COMMAND_OUTPUT'].includes(artifact.type)
            ? renderVerifyOutput(artifact.payload)
            : ''}
          <details>
            <summary>Raw artifact JSON</summary>
            <pre>${escapeHtml(payload)}</pre>
          </details>
        </article>
      `;
    }

    function eventsForNode(nodeId, events) {
      return events.filter((event) => event.payload?.node_id === nodeId);
    }

    function artifactsForNode(nodeId, artifacts) {
      return artifacts.filter((artifact) => artifact.payload?.node_id === nodeId);
    }

    function nodeRunsForWorkflowRun(workflowRunId, detail) {
      if (!workflowRunId) return [];
      return (detail.workflow_node_runs || []).filter(
        (nodeRun) => nodeRun.workflow_run_id === workflowRunId,
      );
    }

    function nodeRunsForNode(nodeId, workflowRunId, detail) {
      return nodeRunsForWorkflowRun(workflowRunId, detail).filter(
        (nodeRun) => nodeRun.node_id === nodeId,
      );
    }

    function latestNodeRunForNode(nodeId, workflowRunId, detail) {
      return [...nodeRunsForNode(nodeId, workflowRunId, detail)].reverse()[0] || null;
    }

    function artifactsForNodeRun(nodeRun, artifacts) {
      if (!nodeRun) return [];
      return artifacts.filter((artifact) => (
        artifact.node_run_id === nodeRun.id || (
          !artifact.node_run_id &&
          artifact.workflow_run_id === nodeRun.workflow_run_id &&
          artifact.payload?.node_id === nodeRun.node_id
        )
      ));
    }

    function renderNodeRunPayloadBlocks(nodeRun, linkedArtifacts) {
      const blocks = [
        renderOutputBlock('Node input JSON', formatPayload(nodeRun.input)),
        renderOutputBlock('Node output JSON', formatPayload(nodeRun.output), Boolean(nodeRun.output)),
        renderOutputBlock('Node error JSON', formatPayload(nodeRun.error), Boolean(nodeRun.error)),
      ];
      if (linkedArtifacts.length) {
        blocks.push(`
          <details>
            <summary>Linked artifacts (${escapeHtml(linkedArtifacts.length)})</summary>
            <div class="artifact-list">${linkedArtifacts.map(renderArtifact).join('')}</div>
          </details>
        `);
      }
      const rendered = blocks.filter(Boolean).join('');
      return rendered || '<p class="muted">暂无节点输出。</p>';
    }

    function renderNodeRunDetails(nodeRun, artifacts) {
      const linkedArtifacts = artifactsForNodeRun(nodeRun, artifacts);
      return `
        <article class="artifact stage-card ${String(nodeRun.status || '').toLowerCase()}">
          <div class="row">
            <div>
              <strong>${escapeHtml(nodeRun.node_id)}</strong>
              <p class="muted">${escapeHtml(nodeRun.node_type)} · attempt ${escapeHtml(nodeRun.attempt)}</p>
              <small class="muted">node_run_id: ${escapeHtml(nodeRun.id)}</small>
            </div>
            <span class="badge ${badgeClass(nodeRun.status)}">${escapeHtml(nodeRun.status)}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">Started</small>
              <div>${escapeHtml(nodeRun.started_at || '未开始')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">Completed</small>
              <div>${escapeHtml(nodeRun.completed_at || '未完成')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">Artifacts</small>
              <div>${escapeHtml(linkedArtifacts.length)}</div>
            </div>
          </div>
          ${renderNodeRunPayloadBlocks(nodeRun, linkedArtifacts)}
        </article>
      `;
    }

    function taskExecutionConnectionLabel() {
      const labels = {
        connecting: 'Connecting',
        live: 'Live',
        reconnecting: 'Reconnecting',
        closed: 'Closed',
        unavailable: 'Unavailable',
      };
      return labels[state.taskExecutionConnectionState] || state.taskExecutionConnectionState || 'Closed';
    }

    function taskExecutionConnectionBadge() {
      const badge = state.taskExecutionConnectionState === 'live'
        ? 'ok'
        : state.taskExecutionConnectionState === 'reconnecting'
          ? 'warn'
          : state.taskExecutionConnectionState === 'connecting'
            ? 'primary-soft'
            : 'neutral';
      return `<span class="badge ${badge}">${escapeHtml(taskExecutionConnectionLabel())}</span>`;
    }

    function latestTaskExecutionEvent(detail, types = null) {
      const streamEvents = state.taskExecutionStreamTaskId === detail.task?.id ? state.taskExecutionEvents : [];
      const allEvents = [...(detail.events || []), ...streamEvents];
      return [...allEvents].reverse().find((event) => !types || types.includes(event.type)) || null;
    }

    function latestTaskExecutionNodeRun(detail, nodeId = null) {
      const runs = detail.workflow_node_runs || [];
      const candidates = nodeId ? runs.filter((run) => run.node_id === nodeId) : runs;
      return [...candidates].reverse()[0] || null;
    }

    function latestTaskExecutionArtifact(detail, nodeRun = null) {
      const artifacts = detail.artifacts || [];
      const candidates = nodeRun ? artifactsForNodeRun(nodeRun, artifacts) : artifacts;
      return [...candidates].reverse().find((artifact) => artifact.type !== 'DELIVERY_REPORT') || null;
    }

    function boundedOutput(value, maxChars = 6000) {
      if (!value) return '';
      const text = String(value);
      return text.length <= maxChars ? text : `... [truncated] ${text.slice(-maxChars)}`;
    }

    function renderTaskExecutionLiveEvent(event) {
      const payload = event.payload || {};
      const meta = [
        payload.stage,
        payload.stage_status,
        payload.node_id,
        payload.node_type,
        payload.artifact_type,
      ].filter(Boolean).join(' · ');
      return `
        <article class="event">
          <div class="row">
            <strong>${escapeHtml(event.type)}</strong>
            <small class="muted">${escapeHtml(event.created_at || '')}</small>
          </div>
          ${meta ? `<small class="muted">${escapeHtml(meta)}</small>` : ''}
          <p>${escapeHtml(event.message || '')}</p>
        </article>
      `;
    }

    function renderTaskExecutionOutput(detail, nodeRun, artifact) {
      const artifactPayload = artifact?.payload || null;
      const stdout = boundedOutput(artifactPayload?.stdout);
      const stderr = boundedOutput(artifactPayload?.stderr);
      const blocks = [
        nodeRun ? renderOutputBlock('Latest node output JSON', formatPayload(nodeRun.output), Boolean(nodeRun.output)) : '',
        nodeRun ? renderOutputBlock('Latest node error JSON', formatPayload(nodeRun.error), Boolean(nodeRun.error)) : '',
        artifact ? renderOutputBlock(`Latest artifact JSON · ${artifact.type}`, formatPayload(artifactPayload)) : '',
        stdout ? renderOutputBlock('stdout tail', stdout, true) : '',
        stderr ? renderOutputBlock('stderr tail', stderr, true) : '',
      ].filter(Boolean).join('');
      return blocks || '<p class="muted">暂未产生节点输出或 artifact；请观察实时事件和 heartbeat。</p>';
    }

    function renderTaskExecutionLivePanel(detail) {
      const task = detail.task || {};
      const isSelectedStream = state.taskExecutionStreamTaskId === task.id;
      const streamEvents = isSelectedStream ? state.taskExecutionEvents : [];
      const latestNodeEvent = latestTaskExecutionEvent(detail, ['GRAPH_STEP_STARTED', 'GRAPH_STEP_COMPLETED', 'GRAPH_STEP_FAILED']);
      const nodeId = latestNodeEvent?.payload?.node_id || null;
      const nodeRun = latestTaskExecutionNodeRun(detail, nodeId);
      const artifact = latestTaskExecutionArtifact(detail, nodeRun);
      const nodePayload = latestNodeEvent?.payload || {};
      const stageValue = nodePayload.stage || (artifact ? artifactStage(artifact) : '-');
      const visibleEvents = streamEvents.length ? [...streamEvents].slice(-10).reverse() : [...(detail.events || [])].slice(-10).reverse();
      const streamHint = isTaskExecutionActive(task.status)
        ? '正在通过 SSE 接收该 Task 的执行事件；节点输出会随事件刷新。'
        : 'Task 未处于运行态，显示最近的执行记录。';
      const heartbeat = state.taskExecutionLastHeartbeatAt ? ` · heartbeat ${formatDateTime(state.taskExecutionLastHeartbeatAt)}` : '';
      return `
        <section class="panel stack" aria-label="Running task live process">
          <div class="row">
            <div>
              <h3>实时执行过程</h3>
              <p class="muted">${escapeHtml(streamHint)}${escapeHtml(heartbeat)}</p>
            </div>
            <div class="row">
              ${taskExecutionConnectionBadge()}
              <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status || '-')}</span>
            </div>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><small class="muted">Current stage</small><div>${escapeHtml(stageValue)}</div></div>
            <div class="detail-item"><small class="muted">Node</small><div>${escapeHtml(nodePayload.node_id || nodeRun?.node_id || '-')}</div></div>
            <div class="detail-item"><small class="muted">Node type</small><div>${escapeHtml(nodePayload.node_type || nodeRun?.node_type || '-')}</div></div>
            <div class="detail-item"><small class="muted">Node status</small><div>${escapeHtml(nodeRun?.status || nodePayload.stage_status || '-')}</div></div>
            <div class="detail-item"><small class="muted">Workflow run</small><div>${escapeHtml(shortId(nodePayload.workflow_run_id || nodeRun?.workflow_run_id || '-'))}</div></div>
            <div class="detail-item"><small class="muted">Latest event id</small><div>${escapeHtml(state.taskExecutionLastEventId || latestTaskExecutionEvent(detail)?.id || '-')}</div></div>
          </div>
          <details open>
            <summary>最新输出 / Artifact</summary>
            ${renderTaskExecutionOutput(detail, nodeRun, artifact)}
          </details>
          <details open>
            <summary>实时事件流 (${escapeHtml(visibleEvents.length)})</summary>
            <div class="timeline">${visibleEvents.length ? visibleEvents.map(renderTaskExecutionLiveEvent).join('') : '<p class="muted">等待事件。</p>'}</div>
          </details>
        </section>
      `;
    }

    function latestRunFrom(runs) {
      return [...(runs || [])].pop() || null;
    }

    function primaryWorkflowRun(detail) {
      const runs = detail.workflow_runs || [];
      const nonPipelineRuns = runs.filter((run) => run.pipeline_step_order === null || run.pipeline_step_order === undefined);
      return latestRunFrom(nonPipelineRuns) || latestRunFrom(runs);
    }

    function nodeStatus(nodeId, events, artifacts) {
      const nodeEvents = eventsForNode(nodeId, events);
      if (nodeEvents.some((event) => event.type === 'GRAPH_STEP_FAILED')) return 'FAILED';
      const completed = [...nodeEvents].reverse().find(
        (event) => event.type === 'GRAPH_STEP_COMPLETED'
      );
      if (completed) return completed.payload?.stage_status === 'FAILED' ? 'FAILED' : 'SUCCEEDED';
      if (nodeEvents.some((event) => event.type === 'GRAPH_STEP_STARTED')) return 'RUNNING';
      const nodeArtifacts = artifactsForNode(nodeId, artifacts);
      if (nodeArtifacts.length) {
        return nodeArtifacts.some((artifact) => artifact.payload?.stage_status === 'FAILED')
          ? 'FAILED'
          : 'SUCCEEDED';
      }
      return 'PENDING';
    }

    function latestNodeEvent(nodeId, events) {
      return [...eventsForNode(nodeId, events)].reverse()[0] || null;
    }

    function nodeFailureMessage(nodeId, events) {
      const failed = [...eventsForNode(nodeId, events)].reverse().find(
        (event) => event.type === 'GRAPH_STEP_FAILED'
      );
      if (!failed) return '';
      const payload = failed.payload || {};
      return [payload.error_type, payload.error || failed.message].filter(Boolean).join(': ');
    }

    function renderExecutionGraph(detail, workflowDefinition) {
      const documentValue = workflowDefinition?.normalized_json || {};
      const nodes = documentValue?.spec?.nodes || [];
      if (!nodes.length) {
        return `
          <div id="execution-graph" class="execution-graph">
            <p class="muted">暂无 Workflow 节点信息。</p>
          </div>
        `;
      }
      const workflowRun = primaryWorkflowRun(detail);
      const events = detail.events || [];
      const artifacts = detail.artifacts || [];
      return `
        <div id="execution-graph" class="workflow-phase-groups">
          ${nodesByPhase(documentValue, nodes).map((group) => `
            <section class="workflow-phase-node-group ${group.phase ? '' : 'unassigned'}">
              <div class="row">
                <div>
                  <h4>${escapeHtml(group.phase ? phaseLabel(group.phase) : '未分配')}</h4>
                  ${group.phase?.description ? `<p class="muted">${escapeHtml(group.phase.description)}</p>` : ''}
                </div>
                <span class="badge primary-soft">${escapeHtml(group.nodes.length)} nodes</span>
              </div>
              <div class="execution-graph">
                ${group.nodes.map((node) => {
                  const latestRun = latestNodeRunForNode(node.id, workflowRun?.id, detail);
                  const nodeRuns = nodeRunsForNode(node.id, workflowRun?.id, detail);
                  const status = latestRun?.status || nodeStatus(node.id, events, artifacts);
                  const latestEvent = latestNodeEvent(node.id, events);
                  const failure = latestRun?.error
                    ? formatPayload(latestRun.error)
                    : nodeFailureMessage(node.id, events);
                  const nodeArtifacts = latestRun
                    ? artifactsForNodeRun(latestRun, artifacts)
                    : artifactsForNode(node.id, artifacts);
                  return `
                    <article class="node-card ${String(status).toLowerCase()}">
                      <div class="row">
                        <strong>${escapeHtml(node.id)}</strong>
                        <span class="badge ${badgeClass(status)}">${escapeHtml(status)}</span>
                        ${phaseBadgeHtml(documentValue, node)}
                      </div>
                      <small class="muted">uses: ${escapeHtml(node.uses)}</small>
                      <small class="muted">
                        needs: ${escapeHtml((node.needs || []).join(', ') || '-')}
                      </small>
                      ${latestRun ? `
                        <small class="muted">
                          node_run_id: ${escapeHtml(latestRun.id)} · attempt ${escapeHtml(latestRun.attempt)}
                        </small>
                        <small class="muted">
                          started: ${escapeHtml(latestRun.started_at || '未开始')} ·
                          completed: ${escapeHtml(latestRun.completed_at || '未完成')}
                        </small>
                      ` : '<small class="muted">暂无 node run 记录。</small>'}
                      ${latestEvent ? `
                        <small class="muted">
                          最近事件：${escapeHtml(latestEvent.type)} ·
                          ${escapeHtml(latestEvent.created_at)}
                        </small>
                      ` : ''}
                      ${nodeArtifacts.length ? `
                        <small class="muted">
                          Artifacts：${escapeHtml(
                            nodeArtifacts.map((artifact) => artifact.type).join(', ')
                          )}
                        </small>
                      ` : ''}
                      ${failure ? `
                        <div class="callout bad"><strong>失败：</strong><pre>${escapeHtml(failure)}</pre></div>
                      ` : ''}
                      ${nodeRuns.length ? `
                        <details open>
                          <summary>节点输出 (${escapeHtml(nodeRuns.length)} run${nodeRuns.length > 1 ? 's' : ''})</summary>
                          <div class="artifact-list">
                            ${nodeRuns.map((nodeRun) => renderNodeRunDetails(nodeRun, artifacts)).join('')}
                          </div>
                        </details>
                      ` : '<p class="muted">暂无节点输出。</p>'}
                      <details>
                        <summary>节点配置</summary>
                        <pre>${escapeHtml(formatPayload(nodeConfig(node)))}</pre>
                      </details>
                    </article>
                  `;
                }).join('')}
              </div>
            </section>
          `).join('')}
        </div>
      `;
    }

    async function workflowDefinitionForTask(task) {
      if (!task.workflow_definition_id || !task.workflow_definition_version) return null;
      return getWorkflowDetail(task.workflow_definition_id, task.workflow_definition_version);
    }

    function renderPipelineStages(detail) {
      const steps = detail.pipeline_steps || [];
      if (!steps.length) return '';
      const runs = detail.workflow_runs || [];
      const artifacts = detail.artifacts || [];
      const events = detail.events || [];
      const stageCards = steps.map((step) => {
        const run = latestRunFrom(runs.filter((item) => item.pipeline_step_order === step.step_order));
        const runArtifacts = run
          ? artifacts.filter((artifact) => artifact.workflow_run_id === run.id)
          : [];
        const runEvents = run
          ? events.filter((event) => event.payload?.workflow_run_id === run.id)
          : [];
        const runNodeRuns = run ? nodeRunsForWorkflowRun(run.id, detail) : [];
        const status = run?.status || 'PENDING';
        return `
          <article class="artifact stage-card ${status.toLowerCase()}">
            <div class="row">
              <div>
                <strong>${escapeHtml(step.step_order)}. ${escapeHtml(step.step_name)}</strong>
                <p class="muted">
                  ${escapeHtml(step.workflow_id)}@${escapeHtml(step.workflow_version)}
                </p>
                <small class="muted">sha256: ${escapeHtml(step.workflow_sha256)}</small>
              </div>
              <span class="badge ${badgeClass(status)}">${escapeHtml(status)}</span>
            </div>
            <div class="detail-grid">
              <div class="detail-item">
                <small class="muted">Workflow Run</small>
                <div>${escapeHtml(run?.id || '未创建')}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Started</small>
                <div>${escapeHtml(run?.started_at || '未开始')}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Completed</small>
                <div>${escapeHtml(run?.completed_at || '未完成')}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Artifacts</small>
                <div>${escapeHtml(runArtifacts.length)}</div>
              </div>
              <div class="detail-item">
                <small class="muted">Node runs</small>
                <div>${escapeHtml(runNodeRuns.length)}</div>
              </div>
            </div>
            ${run?.error ? `<div class="callout bad"><pre>${escapeHtml(formatPayload(run.error))}</pre></div>` : ''}
            ${runNodeRuns.length ? `
              <details open>
                <summary>Node runs</summary>
                <div class="artifact-list">
                  ${runNodeRuns.map((nodeRun) => renderNodeRunDetails(nodeRun, artifacts)).join('')}
                </div>
              </details>
            ` : '<p class="muted">该阶段暂无 node run 输出。</p>'}
            ${runArtifacts.length ? `
              <details>
                <summary>Stage artifacts</summary>
                <div class="artifact-list">${runArtifacts.map(renderArtifact).join('')}</div>
              </details>
            ` : '<p class="muted">该阶段暂无产物。</p>'}
            ${runEvents.length ? `
              <details>
                <summary>Stage events</summary>
                <div class="timeline">${runEvents.map(renderEvent).join('')}</div>
              </details>
            ` : ''}
          </article>
        `;
      }).join('');
      return `
        <h3>Pipeline 执行阶段</h3>
        <div id="pipeline-stage-list" class="artifact-list pipeline-stage-list">
          ${stageCards}
        </div>
      `;
    }

    function renderStageArtifact(stage, artifact, artifacts, events) {
      const status = stageStatusFromDetail(stage, artifacts, events);
      if (!artifact) {
        return `
          <article class="artifact stage-card pending">
            <div class="row">
              <div>
                <strong>${escapeHtml(stage)} · ${escapeHtml(status)}</strong>
                <p class="muted">
                  ${escapeHtml(STAGE_ARTIFACT_TYPE_BY_STAGE[stage] || 'artifact')} 尚未生成。
                </p>
              </div>
              <span class="badge ${badgeClass(status)}">${escapeHtml(status)}</span>
            </div>
          </article>
        `;
      }
      return renderArtifact(artifact).replace('class="artifact"', 'class="artifact stage-card"');
    }

    function renderHumanGateCard(gate) {
      const metadata = gate.metadata || {};
      const isPending = gate.status === 'PENDING';
      const gateType = metadata.gate_type || 'human_gate';
      const title = gateType === 'diff_review' ? 'HUMAN_GATE：确认代码变更' : `HUMAN_GATE：${gateType}`;
      const actions = isPending ? `
        <div class="row">
          <button type="button" data-human-gate-action="approve" data-human-gate-id="${escapeHtml(gate.id)}">确认并创建 PR</button>
          <button class="secondary" type="button" data-human-gate-action="request-changes" data-human-gate-id="${escapeHtml(gate.id)}">要求修改</button>
          <button class="secondary" type="button" data-human-gate-action="reject" data-human-gate-id="${escapeHtml(gate.id)}">拒绝</button>
        </div>
      ` : '';
      return `
        <article class="artifact stage-card ${isPending ? 'pending' : 'completed'}">
          <div class="row">
            <div>
              <strong>${escapeHtml(title)}</strong>
              <p class="muted">Gate Type：${escapeHtml(gateType)}</p>
            </div>
            <span class="badge ${badgeClass(gate.status)}">${escapeHtml(gate.status)}</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item">
              <small class="muted">风险等级</small>
              <div>${escapeHtml(gate.risk_level || metadata.risk_level || 'medium')}</div>
            </div>
            <div class="detail-item">
              <small class="muted">显示产物</small>
              <div>${escapeHtml(previewValue(metadata.display_artifacts || []))}</div>
            </div>
            <div class="detail-item">
              <small class="muted">原因</small>
              <div>${escapeHtml(gate.risk_reason || '')}</div>
            </div>
          </div>
          ${actions}
        </article>
      `;
    }

    function renderHumanGates(gates) {
      if (!Array.isArray(gates) || !gates.length) return '';
      return `
        <h3>Human Gates</h3>
        <div class="artifact-list human-gate-list">
          ${gates.map(renderHumanGateCard).join('')}
        </div>
      `;
    }

    function renderTaskWorkItems(detail) {
      const memberships = detail.work_items || [];
      if (!Array.isArray(memberships) || !memberships.length) return '';
      return `
        <section class="callout stack">
          <div>
            <strong>所属 WorkItem</strong>
            <p class="muted">该任务由以下 WorkItem / Plan 物化生成。</p>
          </div>
          <div class="artifact-list">
            ${memberships.map((membership) => {
              const workItem = membership.work_item || {};
              const link = membership.link || {};
              const workItemHref = workItem.id ? workItemRouteHash(workItem.id, 'tasks') : '#/work-items';
              const packageText = link.workPackageId ? ` · Package ${escapeHtml(link.workPackageId)}` : '';
              const roleText = link.role || link.link_type || '-';
              return `
                <article class="artifact">
                  <div class="row">
                    <div>
                      <strong>${escapeHtml(workItem.title || workItem.id || '-')}</strong>
                      <p class="muted">
                        ${escapeHtml(workItem.id || '-')}
                        · Plan ${escapeHtml(link.plan_id || '-')}${packageText}
                      </p>
                    </div>
                    <span class="badge ${badgeClass(workItem.status)}">${escapeHtml(workItem.status || '-')}</span>
                  </div>
                  <div class="row">
                    <span class="badge neutral">${escapeHtml(roleText)}</span>
                    <a class="secondary-link" href="${escapeHtml(workItemHref)}">查看 WorkItem</a>
                  </div>
                </article>
              `;
            }).join('')}
          </div>
        </section>
      `;
    }

    async function decideHumanGate(approvalRequestId, action) {
      const reason = action === 'approve' ? null : window.prompt('请输入原因（可选）') || null;
      await api(`/human-gates/${approvalRequestId}/${action}`, {
        method: 'POST',
        body: JSON.stringify({ decided_by: 'ui', reason }),
      });
      showMessage('Human gate decision submitted.', 'ok');
      if (state.route === 'human-participation') await loadHumanParticipation();
      if (state.selectedTaskId) await selectTask(state.selectedTaskId, { navigateToDetail: false });
    }

    function bindHumanGateActions() {
      document.querySelectorAll('[data-human-gate-action]').forEach((button) => {
        button.addEventListener('click', async () => {
          try {
            await decideHumanGate(button.dataset.humanGateId, button.dataset.humanGateAction);
          } catch (error) {
            showMessage(`Human gate decision failed: ${error.message}`, 'bad');
          }
        });
      });
    }

    function taskStartEligibility(detail) {
      const task = detail?.task || {};
      if (task.status !== 'CREATED' || task.workflow_id) {
        return {
          allowed: false,
          reason: '只有 CREATED 且没有 workflow metadata 的任务可以启动。',
        };
      }
      if (Array.isArray(detail?.work_items) && detail.work_items.length) {
        return {
          allowed: false,
          reason: '该任务由 WorkItem 执行工作流管理，请从所属 WorkItem 启动或重试执行。',
        };
      }
      return {
        allowed: true,
        reason: '该任务可以启动 Temporal workflow。',
      };
    }

    function renderDetail(detail, workflowDefinition = null) {
      const task = detail.task;
      const events = detail.events || [];
      const artifacts = detail.artifacts || [];
      const startEligibility = taskStartEligibility(detail);
      const canStart = startEligibility.allowed;
      const canDelete = task.status === 'CREATED' && !task.workflow_id && !task.workflow_run_id;
      const cancellableStatuses = new Set(['QUEUED', 'RUNNING', 'WAITING_FOR_APPROVAL', 'BLOCKED_BY_RESOURCE_LOCK']);
      const canCancel = cancellableStatuses.has(task.status) && Boolean(task.workflow_id || task.workflow_run_id);
      const workerBlocked = task.status === 'QUEUED' && state.workerStatus !== 'ok';
      const helper = workerBlocked
        ? '任务已排队，但未检测到可用 worker，可能会停留在 QUEUED。'
        : startEligibility.reason;
      const deleteHelper = canDelete
        ? '未启动任务可删除，删除后不可恢复。'
        : '只有 CREATED 且没有 workflow metadata 的任务可以删除。';
      const cancelHelper = canCancel
        ? '该任务正在执行或等待执行，可以请求终止 Temporal workflow。'
        : '只有已启动且未结束的任务可以终止。';
      const startDisabled = canStart ? '' : 'disabled';
      const deleteDisabled = canDelete ? '' : 'disabled';
      const cancelDisabled = canCancel ? '' : 'disabled';
      const failureReason = failureReasonFromDetail(detail);
      const failureHtml = failureReason ? `
        <div class="callout bad"><strong>失败原因：</strong>${escapeHtml(failureReason)}</div>
      ` : '';
      const resourceLockBlockingHtml = renderResourceLockBlocking(detail);
      const taskBlockersHtml = renderTaskBlockers(state.selectedTaskBlockers);
      const resourceLocksHtml = renderResourceLocks(detail.activeLocks || detail.active_locks || [], { title: 'Task active locks' });
      const eventsHtml = events.length
        ? events.map(renderEvent).join('')
        : '<p class="muted">暂无事件。</p>';
      const artifactsHtml = STAGE_ORDER.map((stage) => (
        renderStageArtifact(stage, artifactForStage(stage, artifacts), artifacts, events)
      )).join('');
      const humanGatesHtml = renderHumanGates(state.selectedTaskHumanGates);
      const deliveryReport = latestArtifactOfType(artifacts, 'DELIVERY_REPORT');
      const deliveryReportHtml = renderDeliveryReportLink(task.id, deliveryReport);
      const workItemsHtml = renderTaskWorkItems(detail);
      const liveProcessHtml = renderTaskExecutionLivePanel(detail);
      const pipelineStagesHtml = renderPipelineStages(detail);
      const workflowDefinitionText = (detail.pipeline_steps || []).length
        ? 'Human Gate Pipeline'
        : task.workflow_definition_id
          ? `${task.workflow_definition_id}@${task.workflow_definition_version}`
          : '未设置';
      document.querySelector('#task-detail').innerHTML = `
        <div class="row">
          <div>
            <h2>${escapeHtml(task.title)}</h2>
            <p class="muted">${escapeHtml(task.id)}</p>
          </div>
          <span class="badge ${badgeClass(task.status)}">${escapeHtml(task.status)}</span>
        </div>
        <p>${escapeHtml(task.description)}</p>
        ${failureHtml}
        ${resourceLockBlockingHtml}
        ${taskBlockersHtml}
        ${resourceLocksHtml}
        ${humanGatesHtml}
        ${deliveryReportHtml}
        ${workItemsHtml}
        <div class="detail-grid">
          <div class="detail-item">
            <small class="muted">Project</small>
            <div>${escapeHtml(selectedProject()?.name || task.project_id || '未设置')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Created</small>
            <div>${escapeHtml(task.created_at)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Updated</small>
            <div>${escapeHtml(task.updated_at)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Workflow Definition</small>
            <div>${escapeHtml(workflowDefinitionText)}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Definition SHA256</small>
            <div>${escapeHtml(task.workflow_definition_sha256 || '未设置')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Temporal Workflow ID</small>
            <div>${escapeHtml(task.workflow_id || '未创建')}</div>
          </div>
          <div class="detail-item">
            <small class="muted">Temporal Run ID</small>
            <div>${escapeHtml(task.workflow_run_id || '未创建')}</div>
          </div>
        </div>
        <div class="row">
          <small class="muted">${escapeHtml(helper)}</small>
          <button id="start-task-button" type="button" ${startDisabled}>启动任务</button>
        </div>
        <div class="row">
          <small class="muted">${escapeHtml(deleteHelper)}</small>
          <button id="delete-task-button" type="button" class="secondary danger" ${deleteDisabled}>删除任务</button>
        </div>
        <div class="row">
          <small class="muted">${escapeHtml(cancelHelper)}</small>
          <button id="cancel-task-button" type="button" class="secondary danger" ${cancelDisabled}>终止任务</button>
        </div>
        ${liveProcessHtml}
        ${pipelineStagesHtml}
        <h3>执行图</h3>
        ${pipelineStagesHtml ? '<p class="muted">Pipeline 任务的节点执行图按各阶段 Workflow Run 记录在上方阶段卡片中。</p>' : renderExecutionGraph(detail, workflowDefinition)}
        <h3>事件时间线</h3>
        <div class="timeline">
          ${eventsHtml}
        </div>
        <h3>步骤产物</h3>
        <div class="artifact-list">
          ${artifactsHtml}
        </div>
      `;
      document.querySelector('#start-task-button').addEventListener('click', startSelectedTask);
      document.querySelector('#delete-task-button').addEventListener('click', deleteSelectedTask);
      document.querySelector('#cancel-task-button').addEventListener('click', cancelSelectedTask);
      bindHumanGateActions();
    }

    async function selectTask(taskId, { navigateToDetail = true } = {}) {
      if (state.selectedTaskId !== taskId) {
        resetTaskExecutionStream();
        state.selectedTaskWorkflowDefinition = null;
      }
      state.selectedTaskId = taskId;
      renderBoard();
      const detail = await api(`/tasks/${encodeURIComponent(taskId)}?include_delivery_report_payload=false`);
      state.selectedTaskDetail = detail;
      try {
        state.selectedTaskHumanGates = await api(`/tasks/${taskId}/human-gates`);
      } catch (error) {
        state.selectedTaskHumanGates = [];
        showMessage(`Human gates 加载失败：${error.message}`, 'warn');
      }
      try {
        state.selectedTaskBlockers = await api(`/tasks/${taskId}/blockers`);
      } catch (error) {
        state.selectedTaskBlockers = [];
        showMessage(`Task Blockers 加载失败：${error.message}`, 'warn');
      }
      let workflowDefinition = null;
      try {
        workflowDefinition = await workflowDefinitionForTask(detail.task);
      } catch (error) {
        showMessage(`Workflow 详情加载失败：${error.message}`, 'warn');
      }
      state.selectedTaskWorkflowDefinition = workflowDefinition;
      renderDetail(detail, workflowDefinition);
      if (isTaskExecutionActive(detail.task?.status)) {
        startTaskExecutionStream(taskId);
      } else {
        closeTaskExecutionEventSource();
        state.taskExecutionConnectionState = isTaskExecutionTerminal(detail.task?.status) ? 'closed' : state.taskExecutionConnectionState;
        renderSelectedTaskDetail();
      }
      if (navigateToDetail) navigateTaskDetail(taskId);
    }

    async function loadTaskDeliveryReport() {
      const taskId = state.selectedTaskId;
      if (!taskId) {
        renderEmptyDeliveryReport('缺少任务 ID。请从任务详情页进入交付报告。');
        return;
      }
      const backLink = document.querySelector('#delivery-report-back-link');
      const summaryTarget = document.querySelector('#delivery-report-summary');
      const rawTarget = document.querySelector('#delivery-report-raw');
      backLink.href = taskDetailRouteHash(taskId);
      summaryTarget.innerHTML = '<p class="muted">正在加载交付报告...</p>';
      rawTarget.textContent = '';
      const artifact = await api(`/tasks/${encodeURIComponent(taskId)}/delivery-report`);
      state.selectedDeliveryReport = artifact;
      summaryTarget.innerHTML = `
        <div class="row">
          <div>
            <h2>${escapeHtml(artifact.name || 'Delivery report')}</h2>
            <p class="muted">${escapeHtml(artifact.type)} · Artifact ${escapeHtml(artifact.id)} · ${escapeHtml(artifact.created_at || '')}</p>
          </div>
          <span class="badge primary-soft">${escapeHtml(artifact.type || 'DELIVERY_REPORT')}</span>
        </div>
        ${renderDeliveryReport(artifact.payload)}
      `;
      rawTarget.textContent = formatPayload(artifact.payload);
    }

    function updateTaskExecutionMode() {
      const mode = document.querySelector('#task-execution-mode')?.value || 'single';
      const singleFields = document.querySelector('#task-single-workflow-fields');
      const pipelineFields = document.querySelector('#task-pipeline-workflow-fields');
      if (singleFields) singleFields.hidden = mode !== 'single';
      if (pipelineFields) pipelineFields.hidden = mode !== 'pipeline';
      renderTaskWorkflowSelectors();
    }

    async function loadTaskTemplates() {
      if (!state.selectedProjectId) {
        state.taskTemplates = [];
        state.selectedTaskTemplateId = null;
        renderTaskTemplateList();
        return;
      }
      state.taskTemplates = await api(`/projects/${state.selectedProjectId}/task-templates?limit=200`);
      if (!state.taskTemplates.some((template) => template.id === state.selectedTaskTemplateId)) {
        state.selectedTaskTemplateId = null;
      }
      renderTaskTemplateList();
    }

    function taskTemplatePayloadFromForm() {
      const payload = {
        name: document.querySelector('#task-template-name').value.trim(),
        description: document.querySelector('#task-template-description').value.trim() || null,
        title_template: document.querySelector('#task-template-title-template').value.trim() || '{description_first_line}',
        enabled: document.querySelector('#task-template-enabled').checked,
      };
      const mode = document.querySelector('#task-template-execution-mode').value;
      if (mode === 'pipeline') {
        const stageSelectors = Array.from(document.querySelectorAll('[data-task-template-pipeline-stage]'));
        const steps = stageSelectors.map((select, index) => {
          const workflow = parseWorkflowKey(select.value);
          return {
            step_key: `workflow_${index + 1}`,
            step_name: `Workflow ${index + 1}`,
            workflow_id: workflow.id,
            workflow_version: workflow.version,
          };
        });
        if (steps.some((step) => !step.workflow_id)) {
          throw new Error('请选择三个模板 Pipeline Stage Workflow。');
        }
        payload.pipeline = { steps };
      } else {
        const selectedWorkflowKey = document.querySelector('#task-template-workflow-select').value;
        const workflow = parseWorkflowKey(selectedWorkflowKey);
        if (!workflow.id) throw new Error('请选择模板 Workflow。');
        payload.workflow_id = workflow.id;
        payload.workflow_version = workflow.version;
      }
      return payload;
    }

    async function saveTaskTemplate(event) {
      event.preventDefault();
      clearMessage();
      if (!state.selectedProjectId) return showMessage('请先选择项目。', 'warn');
      try {
        const payload = taskTemplatePayloadFromForm();
        if (state.selectedTaskTemplateId) {
          await api(`/task-templates/${state.selectedTaskTemplateId}`, {
            method: 'PATCH',
            body: JSON.stringify(payload),
          });
          showMessage('任务模板已更新。', 'ok');
        } else {
          await api(`/projects/${state.selectedProjectId}/task-templates`, {
            method: 'POST',
            body: JSON.stringify(payload),
          });
          showMessage('任务模板已创建。', 'ok');
        }
        resetTaskTemplateForm();
        await loadTaskTemplates();
      } catch (error) {
        showMessage(`模板保存失败：${error.message}`, 'bad');
      }
    }

    async function deleteSelectedTaskTemplate() {
      if (!state.selectedTaskTemplateId) return;
      const template = selectedTaskTemplate();
      if (!window.confirm(`删除任务模板「${template?.name || state.selectedTaskTemplateId}」？`)) return;
      try {
        await api(`/task-templates/${state.selectedTaskTemplateId}`, { method: 'DELETE' });
        showMessage('任务模板已删除。', 'ok');
        resetTaskTemplateForm();
        await loadTaskTemplates();
      } catch (error) {
        showMessage(`模板删除失败：${error.message}`, 'bad');
      }
    }

    async function createTaskFromTemplate(event) {
      event.preventDefault();
      clearMessage();
      const templateId = document.querySelector('#task-template-quick-select').value;
      const description = document.querySelector('#task-template-quick-description').value.trim();
      if (!templateId) return showMessage('请选择任务模板。', 'warn');
      if (!description) return showMessage('请填写任务说明。', 'warn');
      try {
        const result = await api(`/task-templates/${templateId}/tasks`, {
          method: 'POST',
          body: JSON.stringify({ description }),
        });
        document.querySelector('#task-template-quick-description').value = '';
        closeTaskTemplateQuickDialog();
        const startStatus = result.start?.status || result.task.status;
        showMessage(`已按模板创建任务并进入流程：${result.task.title}（${startStatus}）`, startStatus === 'START_RETRY_LATER' ? 'warn' : 'ok');
        await loadBoard();
        await selectTask(result.task.id);
      } catch (error) {
        showMessage(`按模板创建失败：${error.message}`, 'bad');
      }
    }

    async function createTask(event) {
      event.preventDefault();
      clearMessage();
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const title = document.querySelector('#task-title').value.trim();
      const description = document.querySelector('#task-description').value.trim();
      const executionMode = document.querySelector('#task-execution-mode').value;
      const autoStart = Boolean(document.querySelector('#task-auto-start')?.checked);
      const payload = { title, description, autoStart };
      if (executionMode === 'pipeline') {
        const stageSelectors = Array.from(document.querySelectorAll('[data-task-pipeline-stage]'));
        const steps = stageSelectors.map((select, index) => {
          const workflow = parseWorkflowKey(select.value);
          return {
            step_key: `workflow_${index + 1}`,
            step_name: `Workflow ${index + 1}`,
            workflow_id: workflow.id,
            workflow_version: workflow.version,
          };
        });
        if (steps.some((step) => !step.workflow_id)) {
          showMessage('请选择三个 Pipeline Stage Workflow。', 'warn');
          return;
        }
        payload.pipeline = { steps };
      } else {
        const selectedTaskWorkflowKey = document.querySelector('#task-workflow-select').value;
        if (selectedTaskWorkflowKey) {
          const workflow = parseWorkflowKey(selectedTaskWorkflowKey);
          payload.workflow_id = workflow.id;
          payload.workflow_version = workflow.version;
        }
      }
      try {
        const task = await api(`/projects/${state.selectedProjectId}/tasks`, {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        event.target.reset();
        closeTaskCreateDialog();
        const started = autoStart && task.status !== 'CREATED';
        showMessage(started ? `已创建并启动任务：${task.title}（${task.status}）` : `已创建任务：${task.title}`, 'ok');
        await loadBoard();
        await selectTask(task.id);
      } catch (error) {
        showMessage(`创建失败：${error.message}`, 'bad');
      }
    }

    function workflowCopyBaseId(workflowId) {
      return `${workflowId}_copy`.replace(/[^a-zA-Z0-9_-]+/g, '_');
    }

    async function workflowIdExists(workflowId) {
      const definitions = await api(
        `/workflows?workflow_id=${encodeURIComponent(workflowId)}&limit=1`
      );
      return definitions.length > 0;
    }

    async function uniqueWorkflowCopyId(workflowId) {
      const baseId = workflowCopyBaseId(workflowId);
      let candidate = baseId;
      let index = 2;
      while (await workflowIdExists(candidate)) {
        candidate = `${baseId}_${index}`;
        index += 1;
      }
      return candidate;
    }

    async function copyWorkflow(key) {
      clearMessage();
      const selected = key
        ? parseWorkflowKey(key)
        : parseWorkflowKey(state.selectedWorkflowKey || '');
      if (!selected.id || !selected.version) {
        showMessage('请选择要复制的 Workflow。', 'warn');
        return;
      }
      try {
        const definition = await getWorkflowDetail(selected.id, selected.version);
        const documentValue = JSON.parse(JSON.stringify(definition.normalized_json || {}));
        if (!documentValue.metadata || typeof documentValue.metadata !== 'object') {
          documentValue.metadata = {};
        }
        documentValue.metadata.id = await uniqueWorkflowCopyId(definition.id);
        documentValue.metadata.name = `${definition.name} COPY`;
        documentValue.metadata.category = workflowCategory(definition);
        documentValue.metadata.pinned = false;
        const copied = await api('/workflows', {
          method: 'POST',
          body: JSON.stringify({
            yaml_text: JSON.stringify(documentValue, null, 2),
            is_active: true,
          }),
        });
        const copiedKey = workflowKey(copied.id, copied.version);
        state.workflowDetailsByKey[copiedKey] = copied;
        state.selectedWorkflowKey = copiedKey;
        showMessage(`已复制 Workflow：${copied.name}`, 'ok');
        await loadWorkflows({ mode: 'list' });
      } catch (error) {
        showMessage(`复制失败：${error.message}`, 'bad');
      }
    }

    async function deleteWorkflow(workflowId) {
      clearMessage();
      if (!workflowId) {
        showMessage('请选择要删除的 Workflow。', 'warn');
        return;
      }
      const confirmed = window.confirm(
        `确定删除 Workflow ${workflowId} 吗？将删除该 Workflow 的所有版本和草稿，该操作不可恢复。`
      );
      if (!confirmed) return;
      try {
        await api(`/workflows/${encodeURIComponent(workflowId)}`, { method: 'DELETE' });
        invalidateWorkflowDetails(workflowId);
        const selected = parseWorkflowKey(state.selectedWorkflowKey || '');
        if (selected.id === workflowId) {
          state.selectedWorkflowKey = null;
        }
        showMessage(`已删除 Workflow：${workflowId}`, 'ok');
        await loadWorkflows({ mode: 'list' });
      } catch (error) {
        showMessage(`删除失败：${error.message}`, 'bad');
      }
    }

    function selectedEditableWorkflowId() {
      const selected = selectedWorkflowSummary();
      return selected?.id || state.editableWorkflow?.id || null;
    }

    function editorMatchesSelectedWorkflow() {
      const workflowId = selectedEditableWorkflowId();
      return Boolean(workflowId && state.loadedEditableWorkflowId === workflowId);
    }

    async function saveWorkflowDraft(event) {
      event.preventDefault();
      if (!syncWorkflowPhasesFromForm()) return;
      syncWorkflowNodeConfigFromForm();
      syncWorkflowPermissionsFromForm();
      clearMessage();
      const workflowId = selectedEditableWorkflowId();
      const yamlText = document.querySelector('#workflow-draft-text').value.trim();
      if (!workflowId || !yamlText || !editorMatchesSelectedWorkflow()) {
        renderDraftValidation('#workflow-draft-result', {
          valid: false,
          errors: ['请选择 workflow，等待草稿加载完成，并输入 YAML/JSON 内容。'],
        });
        return;
      }
      try {
        const draft = await api(`/workflows/${encodeURIComponent(workflowId)}/draft`, {
          method: 'PUT',
          body: JSON.stringify({ yaml_text: yamlText }),
        });
        state.editableWorkflow = { ...(state.editableWorkflow || { id: workflowId }), draft };
        showMessage(`Draft 已保存：${workflowId}`, 'ok');
        document.querySelector('#workflow-draft-result').innerHTML = `
          <div class="callout ok">
            <strong>Draft 已保存</strong>
            <p>${escapeHtml(draft.updated_at)}</p>
          </div>
        `;
      } catch (error) {
        renderDraftValidation('#workflow-draft-result', { valid: false, errors: [error.message] });
      }
    }

    async function validateWorkflowDraft() {
      if (!syncWorkflowPhasesFromForm()) return null;
      syncWorkflowNodeConfigFromForm();
      syncWorkflowPermissionsFromForm();
      clearMessage();
      const workflowId = selectedEditableWorkflowId();
      const yamlText = document.querySelector('#workflow-draft-text').value.trim();
      if (!workflowId || !yamlText || !editorMatchesSelectedWorkflow()) {
        renderDraftValidation('#workflow-draft-result', {
          valid: false,
          errors: ['请选择 workflow，等待草稿加载完成，并输入 YAML/JSON 内容。'],
        });
        return null;
      }
      try {
        const result = await api(`/workflows/${encodeURIComponent(workflowId)}/validate`, {
          method: 'POST',
          body: JSON.stringify({ yaml_text: yamlText }),
        });
        renderDraftValidation('#workflow-draft-result', result);
        renderWorkflowPhasesEditor();
        renderWorkflowDagEditor();
        return result;
      } catch (error) {
        renderDraftValidation('#workflow-draft-result', { valid: false, errors: [error.message] });
        renderWorkflowPhasesEditor();
        renderWorkflowDagEditor();
        return null;
      }
    }

    async function publishWorkflowDraft() {
      clearMessage();
      const workflowId = selectedEditableWorkflowId();
      if (!workflowId) return;
      const validation = await validateWorkflowDraft();
      renderWorkflowPhasesEditor();
      renderWorkflowDagEditor();
      if (!validation?.valid) return;
      try {
        const draftYamlText = document.querySelector('#workflow-draft-text').value.trim();
        await api(`/workflows/${encodeURIComponent(workflowId)}/draft`, {
          method: 'PUT',
          body: JSON.stringify({ yaml_text: draftYamlText }),
        });
        const published = await api(`/workflows/${encodeURIComponent(workflowId)}/publish`, {
          method: 'POST',
        });
        invalidateWorkflowDetails(published.id);
        state.workflowDetailsByKey[workflowKey(published.id, published.version)] = published;
        state.selectedWorkflowKey = workflowKey(published.id, published.version);
        showMessage(`已发布 Workflow：${published.id}@${published.version}`, 'ok');
        await loadWorkflows({ mode: 'edit' });
      } catch (error) {
        renderDraftValidation('#workflow-draft-result', { valid: false, errors: [error.message] });
      }
    }

    function preferredLogName(logs) {
      const names = logs.map((log) => log.name);
      if (names.includes(state.selectedLogName)) return state.selectedLogName;
      if (names.includes('temporal-worker.log')) return 'temporal-worker.log';
      if (names.includes('api.log')) return 'api.log';
      return names[0] || null;
    }

    function renderLogs() {
      document.querySelector('#logs-count').textContent = `${state.logs.length} files`;
      const list = document.querySelector('#logs-list');
      if (!state.logs.length) {
        list.innerHTML = '<p class="muted">暂无可查看日志。请确认 diagnostics 已启用且日志目录存在。</p>';
      } else {
        list.innerHTML = state.logs.map((log) => `
          <button class="log-file-button ${log.name === state.selectedLogName ? 'active' : ''}"
            type="button" data-log-name="${escapeHtml(log.name)}">
            <strong>${escapeHtml(log.name)}</strong>
            <small class="muted">${formatBytes(log.size_bytes)} · ${formatDateTime(log.modified_at)}</small>
          </button>
        `).join('');
      }

      const selected = state.selectedLog;
      document.querySelector('#logs-selected-title').textContent = selected?.name || '未选择日志';
      document.querySelector('#logs-selected-meta').textContent = selected
        ? `${formatBytes(selected.size_bytes)} · modified ${formatDateTime(selected.modified_at)} · tail ${selected.tail_chars} chars`
        : '选择左侧日志文件查看尾部内容。';
      const truncated = document.querySelector('#logs-truncated');
      truncated.textContent = selected ? (selected.truncated ? '已截断' : '完整') : '-';
      truncated.className = selected?.truncated ? 'badge warn' : 'badge primary-soft';
      document.querySelector('#logs-content').textContent = selected?.content || '暂无日志内容。';
    }

    async function loadLogs() {
      state.logTailChars = Math.min(
        200000,
        Math.max(1, Number(document.querySelector('#logs-tail-chars').value || state.logTailChars || 4000)),
      );
      const logs = await api('/diagnostics/logs');
      state.logs = logs;
      state.selectedLogName = preferredLogName(logs);
      state.selectedLog = null;
      if (state.selectedLogName) {
        state.selectedLog = await api(
          `/diagnostics/logs/${encodeURIComponent(state.selectedLogName)}?tail_chars=${state.logTailChars}`,
        );
      }
      renderLogs();
    }

    async function selectLog(logName) {
      state.selectedLogName = logName;
      await loadLogs();
    }

    async function createProject(event) {
      event.preventDefault();
      clearMessage();
      const name = document.querySelector('#project-name').value.trim();
      const repoPath = document.querySelector('#project-repo-path').value.trim();
      const description = document.querySelector('#project-description').value.trim() || null;
      const defaultBranch = (
        document.querySelector('#project-default-branch').value.trim() || 'main'
      );
      try {
        const project = await api('/projects', {
          method: 'POST',
          body: JSON.stringify({
            name,
            repo_path: repoPath,
            description,
            default_branch: defaultBranch,
          }),
        });
        event.target.reset();
        document.querySelector('#project-default-branch').value = 'main';
        state.selectedProjectId = project.id;
        state.selectedTaskWorkItemId = 'ALL';
        showMessage(`已创建项目：${project.name}`, 'ok');
        await loadProjects();
        await loadBoard();
      } catch (error) {
        showMessage(`项目创建失败：${error.message}`, 'bad');
      }
    }

    function toggleTaskSelection(taskId, selected) {
      if (!taskId) return;
      if (selected) {
        state.selectedTaskIds.add(taskId);
      } else {
        state.selectedTaskIds.delete(taskId);
      }
      renderTaskBatchBar();
    }

    function selectVisibleCreatedTasks() {
      visibleCreatedTaskIds().forEach((taskId) => state.selectedTaskIds.add(taskId));
      renderBoard();
    }

    function selectCurrentWorkItemDagTasks() {
      if (!state.selectedTaskWorkItemId || state.selectedTaskWorkItemId === 'ALL') {
        showMessage('请先在 TASK WorkItem 过滤器中选择一个具体 WorkItem。', 'warn');
        return;
      }
      const taskIds = currentWorkItemDagCreatedTaskIds();
      if (!taskIds.length) {
        showMessage('当前 WorkItem 没有可选择的 CREATED DAG 任务。', 'warn');
        return;
      }
      taskIds.forEach((taskId) => state.selectedTaskIds.add(taskId));
      renderBoard();
    }

    function clearSelectedTasks() {
      state.selectedTaskIds.clear();
      renderBoard();
    }

    function toggleWorkItemSelection(workItemId, selected) {
      if (!workItemId) return;
      if (selected) {
        state.selectedWorkItemIds.add(workItemId);
      } else {
        state.selectedWorkItemIds.delete(workItemId);
      }
      renderWorkItemList();
    }

    function clearSelectedWorkItems() {
      state.selectedWorkItemIds.clear();
      renderWorkItemList();
    }

    function batchStartedTaskIds(result) {
      return result.startedTaskIds
        || result.started_task_ids
        || (result.started || []).map((item) => item.taskId || item.task_id).filter(Boolean);
    }

    function batchHasDependencyFailures(failed) {
      return failed.some((item) => String(item.message || '').includes('Task dependencies are not satisfied'));
    }

    function batchFailurePreview(failed) {
      const preview = failed.slice(0, 3).map((item) => `${item.taskId || item.task_id}: ${item.message}`).join('；');
      const suffix = failed.length > 3 ? `；另有 ${failed.length - 3} 个失败` : '';
      const guidance = batchHasDependencyFailures(failed) ? '。依赖未满足的 DAG 任务请到对应 WorkItem 使用“启动执行工作流”按批次启动。' : '';
      return `${preview}${suffix}${guidance}`;
    }

    function batchDeletedTaskIds(result) {
      return result.deletedTaskIds || result.deleted_task_ids || [];
    }

    function batchDeleteFailurePreview(failed) {
      const preview = failed.slice(0, 3).map((item) => `${item.taskId || item.task_id}: ${item.message}`).join('；');
      const suffix = failed.length > 3 ? `；另有 ${failed.length - 3} 个失败` : '';
      return `${preview}${suffix}`;
    }

    function batchDeletedWorkItemIds(result) {
      return result.deletedWorkItemIds || result.deleted_work_item_ids || [];
    }

    function batchDeleteWorkItemFailurePreview(failed) {
      const preview = failed.slice(0, 3).map((item) => `${item.workItemId || item.work_item_id}: ${item.message}`).join('；');
      const suffix = failed.length > 3 ? `；另有 ${failed.length - 3} 个失败` : '';
      return `${preview}${suffix}`;
    }

    function executionRunStartResult(result) {
      return result.startResult || result.start_result || {};
    }

    function executionRunSelectedTaskIds(result) {
      const execution = result.execution || {};
      return execution.selectedTaskIds || execution.selected_task_ids || [];
    }

    function summarizeDagExecutionRunStart(result, selectedCount) {
      const startResult = executionRunStartResult(result);
      const startedIds = startResult.startedTaskIds || startResult.started_task_ids || [];
      const blocked = startResult.blocked || [];
      const skipped = startResult.skipped || [];
      const execution = result.execution || {};
      const executionId = execution.executionRunId || execution.execution_run_id || '';
      const executionText = executionId ? ` execution ${shortId(executionId)}` : '';
      const blockedText = blocked.length ? `，${blocked.length} 个等待依赖/调度条件` : '';
      const skippedText = skipped.length ? `，${skipped.length} 个已跳过` : '';
      return `已创建 DAG 执行${executionText}：纳入 ${selectedCount} 个所选任务，已启动 ${startedIds.length} 个 ready 任务${blockedText}${skippedText}。`;
    }

    async function startSelectedTasks() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const taskIds = Array.from(state.selectedTaskIds);
      if (!taskIds.length) {
        showMessage('请先选择要启动的 CREATED 任务。', 'warn');
        return;
      }
      clearMessage();
      state.batchStarting = true;
      renderTaskBatchBar();
      try {
        const preflight = await api(`/projects/${state.selectedProjectId}/tasks/start`, {
          method: 'POST',
          body: JSON.stringify({ taskIds, dryRun: true }),
        });
        const readyTaskIds = batchStartedTaskIds(preflight);
        const preflightFailed = preflight.failed || [];
        if (!readyTaskIds.length) {
          showMessage(`所选 ${taskIds.length} 个任务当前都不能启动。${batchFailurePreview(preflightFailed)}`, 'bad');
          return;
        }
        const blockedText = preflightFailed.length ? `；将跳过 ${preflightFailed.length} 个暂不可启动任务` : '';
        if (!window.confirm(`将启动 ${readyTaskIds.length} 个可启动任务${blockedText}。继续？`)) return;
        const result = await api(`/projects/${state.selectedProjectId}/tasks/start`, {
          method: 'POST',
          body: JSON.stringify({ taskIds: readyTaskIds }),
        });
        const startedIds = batchStartedTaskIds(result);
        const failed = [...preflightFailed, ...(result.failed || [])];
        startedIds.forEach((taskId) => state.selectedTaskIds.delete(taskId));
        if (failed.length) {
          showMessage(`批量启动完成：已启动 ${startedIds.length} 个，跳过/失败 ${failed.length} 个。${batchFailurePreview(failed)}`, startedIds.length ? 'warn' : 'bad');
        } else {
          showMessage(`已批量启动 ${startedIds.length} 个任务。`, 'ok');
        }
        await loadBoard();
        if (state.selectedTaskId && taskIds.includes(state.selectedTaskId)) {
          await selectTask(state.selectedTaskId, { navigateToDetail: false });
        }
      } catch (error) {
        showMessage(`批量启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        state.batchStarting = false;
        renderTaskBatchBar();
      }
    }

    async function startSelectedTasksAsDagExecutionRun() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const context = selectedDagExecutionContext();
      if (!context.ok) {
        showMessage(context.message, 'warn');
        return;
      }
      const workItemLabel = context.workItem?.title
        ? `${context.workItem.title} (${shortId(context.workItemId)})`
        : shortId(context.workItemId);
      if (!window.confirm(`将把 ${context.taskIds.length} 个所选 CREATED 任务作为 WorkItem「${workItemLabel}」Plan ${shortId(context.planId)} 的 DAG 执行启动。调度器会立即启动 ready 任务，并在依赖满足后继续启动所选下游任务。继续？`)) return;
      clearMessage();
      state.batchStarting = true;
      renderTaskBatchBar();
      try {
        const result = await api(`/projects/${state.selectedProjectId}/work-items/${encodeURIComponent(context.workItemId)}/plans/${encodeURIComponent(context.planId)}/execution-runs`, {
          method: 'POST',
          body: JSON.stringify({ taskIds: context.taskIds, startMode: 'enqueue' }),
        });
        const selectedIds = executionRunSelectedTaskIds(result);
        selectedIds.forEach((taskId) => state.selectedTaskIds.delete(taskId));
        showMessage(
          summarizeDagExecutionRunStart(result, selectedIds.length || context.taskIds.length),
          (executionRunStartResult(result).startedTaskIds || executionRunStartResult(result).started_task_ids || []).length ? 'ok' : 'warn',
        );
        await loadBoard();
        if (state.selectedTaskId && context.taskIds.includes(state.selectedTaskId)) {
          await selectTask(state.selectedTaskId, { navigateToDetail: false });
        }
      } catch (error) {
        showMessage(`DAG 执行启动失败：${error.message}`, workItemMutationMessageKind(error));
      } finally {
        state.batchStarting = false;
        renderTaskBatchBar();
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
        await selectTask(state.selectedTaskId, { navigateToDetail: false });
      } catch (error) {
        showMessage(`启动失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        button.disabled = !taskStartEligibility(state.selectedTaskDetail).allowed;
      }
    }

    async function cancelSelectedTask() {
      if (!state.selectedTaskId) return;
      const task = state.selectedTaskDetail?.task;
      const taskLabel = task?.title || state.selectedTaskId;
      if (!window.confirm(`终止运行中的任务「${taskLabel}」？`)) return;
      clearMessage();
      const button = document.querySelector('#cancel-task-button');
      button.disabled = true;
      try {
        const result = await api(`/tasks/${encodeURIComponent(state.selectedTaskId)}/cancel`, {
          method: 'POST',
          body: JSON.stringify({ reason: 'cancelled from UI' }),
        });
        showMessage(`任务已终止：${result.status}`, 'ok');
        await loadBoard();
        await selectTask(state.selectedTaskId, { navigateToDetail: false });
      } catch (error) {
        showMessage(`终止失败：${error.message}`, error.status === 503 ? 'bad' : 'warn');
      } finally {
        button.disabled = false;
      }
    }

    function clearSelectedTaskDetailIfNeeded(taskId) {
      if (state.selectedTaskId !== taskId) return;
      state.selectedTaskId = null;
      state.selectedTaskDetail = null;
      state.selectedTaskWorkflowDefinition = null;
      state.selectedTaskHumanGates = [];
      resetTaskExecutionStream();
      renderEmptyTaskDetail();
      if (state.route === 'task-detail') location.hash = '#/tasks';
    }

    async function refreshSelectedTaskDetailAfterBatch(taskIds, deletedIds) {
      if (!state.selectedTaskId || !taskIds.includes(state.selectedTaskId)) return;
      if (deletedIds.includes(state.selectedTaskId)) {
        clearSelectedTaskDetailIfNeeded(state.selectedTaskId);
        return;
      }
      try {
        await selectTask(state.selectedTaskId, { navigateToDetail: false });
      } catch (refreshError) {
        clearSelectedTaskDetailIfNeeded(state.selectedTaskId);
      }
    }

    async function deleteTaskById(taskId, { taskLabel = taskId, detailButton = null } = {}) {
      if (!taskId) return;
      if (!window.confirm(`删除任务「${taskLabel}」？该操作不可恢复。`)) return;
      clearMessage();
      if (detailButton) detailButton.disabled = true;
      try {
        await api(`/tasks/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
        state.selectedTaskIds.delete(taskId);
        clearSelectedTaskDetailIfNeeded(taskId);
        showMessage('任务已删除。', 'ok');
        await loadBoard();
      } catch (error) {
        showMessage(`任务删除失败：${error.message}`, error.status === 409 ? 'warn' : 'bad');
        await loadBoard();
        if (state.selectedTaskId === taskId) {
          try {
            await selectTask(taskId, { navigateToDetail: false });
          } catch (refreshError) {
            clearSelectedTaskDetailIfNeeded(taskId);
          }
        }
      } finally {
        if (detailButton) detailButton.disabled = false;
      }
    }

    async function deleteSelectedTask() {
      if (!state.selectedTaskId) return;
      const task = state.selectedTaskDetail?.task;
      const taskLabel = task?.title || state.selectedTaskId;
      await deleteTaskById(state.selectedTaskId, {
        taskLabel,
        detailButton: document.querySelector('#delete-task-button'),
      });
    }

    async function deleteSelectedTasks() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const taskIds = Array.from(state.selectedTaskIds);
      if (!taskIds.length) {
        showMessage('请先选择要删除的 CREATED 任务。', 'warn');
        return;
      }
      if (!window.confirm(`将删除 ${taskIds.length} 个所选任务；不能删除的任务将保留。继续？`)) return;
      clearMessage();
      state.batchDeleting = true;
      renderTaskBatchBar();
      try {
        const result = await api(`/projects/${state.selectedProjectId}/tasks/delete`, {
          method: 'POST',
          body: JSON.stringify({ taskIds }),
        });
        const deletedIds = batchDeletedTaskIds(result);
        const failed = result.failed || [];
        deletedIds.forEach((taskId) => state.selectedTaskIds.delete(taskId));
        if (failed.length) {
          const preview = batchDeleteFailurePreview(failed);
          showMessage(`批量删除完成：已删除 ${deletedIds.length} 个，失败 ${failed.length} 个。${preview}`, deletedIds.length ? 'warn' : 'bad');
        } else {
          showMessage(`已批量删除 ${deletedIds.length} 个任务。`, 'ok');
        }
        await loadBoard();
        await refreshSelectedTaskDetailAfterBatch(taskIds, deletedIds);
      } catch (error) {
        showMessage(`批量删除失败：${error.message}`, error.status === 409 ? 'warn' : 'bad');
      } finally {
        state.batchDeleting = false;
        renderTaskBatchBar();
      }
    }

    async function deleteWorkItemById(workItemId, { workItemLabel = workItemId } = {}) {
      if (!state.selectedProjectId || !workItemId) return;
      if (!window.confirm(`删除 WorkItem「${workItemLabel}」？该操作不可恢复；已物化任务的 WorkItem 将由后端拒绝删除。`)) return;
      clearMessage();
      try {
        await api(`/projects/${state.selectedProjectId}/work-items/${encodeURIComponent(workItemId)}`, { method: 'DELETE' });
        state.selectedWorkItemIds.delete(workItemId);
        const wasSelected = state.selectedWorkItemId === workItemId;
        if (wasSelected) {
          state.selectedWorkItemId = null;
          resetSelectedWorkItemPlanningState();
          location.hash = workItemRouteHash(null);
        }
        showMessage('WorkItem 已删除。', 'ok');
        await loadWorkItems();
      } catch (error) {
        showMessage(`WorkItem 删除失败：${error.message}`, error.status === 409 ? 'warn' : 'bad');
        await loadWorkItems();
      }
    }

    async function deleteSelectedWorkItems() {
      if (!state.selectedProjectId) {
        showMessage('请先创建或选择项目。', 'warn');
        return;
      }
      const workItemIds = Array.from(state.selectedWorkItemIds);
      if (!workItemIds.length) {
        showMessage('请先选择要删除的 WorkItem。', 'warn');
        return;
      }
      if (!window.confirm(`将删除 ${workItemIds.length} 个所选 WorkItem；不能删除的 WorkItem 将保留。继续？`)) return;
      clearMessage();
      state.workItemBatchDeleting = true;
      renderWorkItemList();
      try {
        const result = await api(`/projects/${state.selectedProjectId}/work-items/delete`, {
          method: 'POST',
          body: JSON.stringify({ workItemIds }),
        });
        const deletedIds = batchDeletedWorkItemIds(result);
        const failed = result.failed || [];
        deletedIds.forEach((workItemId) => state.selectedWorkItemIds.delete(workItemId));
        if (deletedIds.includes(state.selectedWorkItemId)) {
          state.selectedWorkItemId = null;
          resetSelectedWorkItemPlanningState();
          location.hash = workItemRouteHash(null);
        }
        if (failed.length) {
          const preview = batchDeleteWorkItemFailurePreview(failed);
          showMessage(`批量删除 WorkItem 完成：已删除 ${deletedIds.length} 个，失败 ${failed.length} 个。${preview}`, deletedIds.length ? 'warn' : 'bad');
        } else {
          showMessage(`已批量删除 ${deletedIds.length} 个 WorkItem。`, 'ok');
        }
        await loadWorkItems();
      } catch (error) {
        showMessage(`批量删除 WorkItem 失败：${error.message}`, error.status === 409 ? 'warn' : 'bad');
      } finally {
        state.workItemBatchDeleting = false;
        renderWorkItemList();
      }
    }

    async function refreshCurrentPage({ keepMessage = false } = {}) {
      if (!keepMessage) clearMessage();
      try {
        if (state.route === 'overview') {
          await loadReadiness();
          await loadProjects();
          await loadBoard();
        } else if (state.route === 'projects') {
          await loadProjects();
          await loadProjectResourceLocks();
        } else if (state.route === 'project-agent') {
          await loadProjects();
          await loadProjectAgent();
        } else if (state.route === 'workflows') {
          await loadWorkflows({ mode: 'list' });
        } else if (state.route === 'workflow-view') {
          await loadWorkflows({ mode: 'view' });
        } else if (state.route === 'workflow-edit') {
          await loadWorkflows({ mode: 'edit' });
        } else if (state.route === 'builtins') {
          await loadBuiltins();
        } else if (state.route === 'builtin-detail') {
          await loadSelectedBuiltinDetail();
        } else if (state.route === 'backends') {
          await loadBackends();
        } else if (state.route === 'backend-profiles') {
          await loadRuntimeLimits();
          await loadBackendProfiles();
        } else if (state.route === 'human-gate-policy') {
          await loadHumanGatePolicy();
        } else if (state.route === 'tasks') {
          await loadProjects();
          await loadWorkflows({ mode: 'list' });
          await loadTaskTemplates();
          await loadBoard();
        } else if (state.route === 'work-items') {
          await loadProjects();
          await loadWorkItems();
        } else if (state.route === 'task-templates') {
          await loadProjects();
          await loadWorkflows({ mode: 'list' });
          await loadTaskTemplates();
        } else if (state.route === 'human-participation') {
          await loadProjects();
          await loadHumanParticipation();
        } else if (state.route === 'task-detail') {
          await loadReadiness();
          if (state.selectedTaskId) {
            await selectTask(state.selectedTaskId, { navigateToDetail: false });
          } else {
            renderEmptyTaskDetail();
          }
        } else if (state.route === 'task-delivery-report') {
          if (state.selectedTaskId) {
            await loadTaskDeliveryReport();
          } else {
            renderEmptyDeliveryReport('缺少任务 ID。请从任务详情页进入交付报告。');
          }
        } else if (state.route === 'logs') {
          await loadLogs();
        }
      } catch (error) {
        showMessage(`刷新失败：${error.message}`, 'bad');
      }
    }

    async function refreshAll(options = {}) {
      await refreshCurrentPage(options);
    }

    function setAutoRefresh(enabled) {
      if (state.autoRefreshTimer) {
        clearInterval(state.autoRefreshTimer);
        state.autoRefreshTimer = null;
      }
      if (enabled) {
        state.autoRefreshTimer = setInterval(() => refreshCurrentPage({ keepMessage: true }), 5000);
      }
    }

    async function changeSelectedProject(projectId) {
      resetWorkItemPlanGenerationStream();
      resetTaskExecutionStream();
      state.selectedProjectId = projectId || null;
      state.selectedTaskId = null;
      state.selectedTaskBlockers = [];
      state.selectedTaskWorkItemId = 'ALL';
      state.selectedWorkItemId = null;
      state.selectedWorkItemIds.clear();
      state.workItemSearch = '';
      state.workItemStatusFilter = 'ALL';
      state.workItemPlanFilter = 'ALL';
      state.selectedWorkItemOverview = null;
      resetSelectedWorkItemPlanningState();
      state.projectAgent = null;
      state.projectAgentRuns = [];
      state.projectAgentState = [];
      state.projectAgentBacklog = [];
      renderProjects();
      renderProjectConfig();
      renderTaskProjectScope();
      renderWorkItemProjectScope();
      renderHumanParticipationProjectScope();
      renderTaskTemplateProjectScope();
      renderProjectAgentPanel();
      if (state.route === 'project-agent') await loadProjectAgent();
      if (state.route === 'human-participation') await loadHumanParticipation();
      if (state.route === 'work-items') await loadWorkItems();
      if (state.route === 'task-templates' || state.route === 'tasks') await loadTaskTemplates();
      await loadBoard();
      renderEmptyTaskDetail();
      renderEmptyWorkItemDetail();
    }

    async function initUi() {
      window.addEventListener('hashchange', () => renderRoute());
      window.addEventListener('beforeunload', () => {
        closePlanningEventSource();
        closeTaskExecutionEventSource();
      });

      requiredElement('.sidebar-nav').addEventListener('click', (event) => {
        const link = event.target.closest('[data-route]');
        if (!link) return;
        event.preventDefault();
        navigate(link.dataset.route);
      });
      bindRequired('#sidebar-toggle', 'click', toggleSidebar);
      applySidebarState();

      bindRequired('#project-form', 'submit', createProject);
      bindRequired('#project-agent-create-button', 'click', createOrGetProjectAgent);
      bindRequired('#project-agent-start-button', 'click', startProjectAgent);
      bindRequired('#project-agent-wake-button', 'click', wakeProjectAgent);
      bindRequired('#project-agent-wakeup-form', 'submit', updateProjectAgentWakeupSeconds);
      bindRequired('#project-agent-enable-button', 'click', () => setProjectAgentEnabled(true));
      bindRequired('#project-agent-disable-button', 'click', () => setProjectAgentEnabled(false));
      document.querySelectorAll('#project-select, #task-project-select, #work-item-project-select, #task-template-project-select').forEach((select) => {
        select.addEventListener('change', async (event) => {
          await changeSelectedProject(event.target.value);
        });
      });
      bindRequired('#open-task-create-dialog', 'click', openTaskCreateDialog);
      bindRequired('#close-task-create-dialog', 'click', closeTaskCreateDialog);
      bindRequired('#cancel-task-create-dialog', 'click', closeTaskCreateDialog);
      bindRequired('#task-create-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeTaskCreateDialog();
      });
      bindRequired('#task-form', 'submit', createTask);
      bindRequired('#open-task-template-quick-dialog', 'click', openTaskTemplateQuickDialog);
      bindRequired('#close-task-template-quick-dialog', 'click', closeTaskTemplateQuickDialog);
      bindRequired('#cancel-task-template-quick-dialog', 'click', closeTaskTemplateQuickDialog);
      bindRequired('#task-template-quick-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeTaskTemplateQuickDialog();
      });
      bindRequired('#task-template-quick-form', 'submit', createTaskFromTemplate);
      bindRequired('#select-visible-created-tasks', 'click', selectVisibleCreatedTasks);
      bindRequired('#select-current-work-item-dag-tasks', 'click', selectCurrentWorkItemDagTasks);
      bindRequired('#batch-start-selected-tasks', 'click', startSelectedTasks);
      bindRequired('#batch-start-selected-tasks-as-dag', 'click', startSelectedTasksAsDagExecutionRun);
      bindRequired('#batch-delete-selected-tasks', 'click', deleteSelectedTasks);
      bindRequired('#clear-selected-tasks', 'click', clearSelectedTasks);
      bindRequired('#task-template-form', 'submit', saveTaskTemplate);
      bindRequired('#reset-task-template-form', 'click', resetTaskTemplateForm);
      bindRequired('#delete-task-template-button', 'click', deleteSelectedTaskTemplate);
      bindRequired('#refresh-task-templates-button', 'click', () => loadTaskTemplates());
      bindRequired('#open-work-item-create-dialog', 'click', openWorkItemCreateDialog);
      bindRequired('#close-work-item-create-dialog', 'click', closeWorkItemCreateDialog);
      bindRequired('#cancel-work-item-create-dialog', 'click', closeWorkItemCreateDialog);
      bindRequired('#work-item-create-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeWorkItemCreateDialog();
      });
      bindRequired('#work-item-create-form', 'submit', createWorkItem);
      bindRequired('#work-item-search', 'input', (event) => {
        state.workItemSearch = event.target.value;
        renderWorkItemList();
      });
      bindRequired('#work-item-status-filter', 'change', (event) => {
        state.workItemStatusFilter = event.target.value || 'ALL';
        renderWorkItemList();
      });
      bindRequired('#work-item-plan-filter', 'change', (event) => {
        state.workItemPlanFilter = event.target.value || 'ALL';
        renderWorkItemList();
      });
      bindRequired('#clear-work-item-filters', 'click', () => {
        state.workItemSearch = '';
        state.workItemStatusFilter = 'ALL';
        state.workItemPlanFilter = 'ALL';
        renderWorkItemList();
      });
      bindRequired('#work-item-subnav', 'click', (event) => {
        const link = event.target.closest('[data-work-item-subview]');
        if (!link) return;
        event.preventDefault();
        navigateWorkItemSubview(link.dataset.workItemSubview);
      });
      bindRequired('#work-item-actions', 'click', handleWorkItemActionsClick);
      bindRequired('#work-item-actions', 'change', handleWorkItemActionsChange);
      bindRequired('#work-item-plan-detail', 'click', handleWorkItemPlanDetailClick);
      bindRequired('#work-item-plan-approvals', 'click', handleWorkItemApprovalsClick);
      bindRequired('#work-item-materialized-tasks', 'click', handleWorkItemMaterializedTasksClick);
      bindRequired('#work-item-integration', 'click', handleWorkItemIntegrationClick);
      bindRequired('#work-item-overview', 'click', handleWorkItemIntegrationClick);
      bindRequired('#refresh-work-items-button', 'click', () => loadWorkItems());
      bindRequired('#task-template-execution-mode', 'change', renderTaskTemplateExecutionMode);
      bindRequired('#close-workflow-group-dialog', 'click', closeWorkflowGroupDialog);
      bindRequired('#cancel-workflow-group-dialog', 'click', closeWorkflowGroupDialog);
      bindRequired('#workflow-group-dialog', 'click', (event) => {
        if (event.target === event.currentTarget) closeWorkflowGroupDialog();
      });
      bindRequired('#workflow-group-form', 'submit', saveWorkflowGroup);
      bindRequired('#task-execution-mode', 'change', updateTaskExecutionMode);
      bindRequired('#workflow-search', 'input', (event) => {
        state.workflowSearch = event.target.value;
        state.workflowPage = 1;
        renderWorkflowList();
      });
      bindRequired('#workflow-category-filter', 'change', (event) => {
        state.workflowCategoryFilter = event.target.value;
        state.workflowPage = 1;
        renderWorkflowList();
      });
      bindRequired('#workflow-pinned-filter', 'change', (event) => {
        state.workflowPinnedFilter = event.target.value || 'all';
        state.workflowPage = 1;
        renderWorkflowList();
      });
      bindRequired('#workflow-select', 'change', async (event) => {
        state.selectedWorkflowKey = event.target.value || null;
        state.selectedWorkflowNodeId = null;
        document.querySelector('#task-workflow-select').value = state.selectedWorkflowKey || '';
        try {
          if (state.route === 'workflow-view') {
            await loadSelectedWorkflowView();
          } else {
            await loadSelectedWorkflowEdit();
          }
        } catch (error) {
          showMessage(`Workflow 加载失败：${error.message}`, 'bad');
        }
      });
      bindRequired('#task-workflow-select', 'change', (event) => {
        state.selectedWorkflowKey = event.target.value || null;
        document.querySelector('#workflow-select').value = state.selectedWorkflowKey || '';
      });
      document.querySelectorAll('[data-task-pipeline-stage]').forEach((select) => {
        select.addEventListener('change', () => {});
      });
      bindRequired('#workflow-view-edit-button', 'click', () => navigateWorkflowEdit());
      bindRequired('#workflow-edit-view-button', 'click', () => navigateWorkflowView());
      bindRequired('#workflow-draft-form', 'submit', saveWorkflowDraft);
      bindRequired('#workflow-draft-text', 'change', () => {
        renderWorkflowTitleEditor(state.workflowEditDefinition);
        renderWorkflowNodeConfigEditor();
        renderWorkflowPhasesEditor();
        renderWorkflowPermissionsEditor();
        renderWorkflowDagEditor();
      });
      bindRequired('#workflow-add-phase-button', 'click', addWorkflowPhase);
      bindRequired('#workflow-node-library-filter', 'input', (event) => {
        state.dagLibraryFilter = event.target.value;
        renderWorkflowNodeLibrary();
      });
      bindRequired('#workflow-dag-canvas', 'dragover', handleDagCanvasDragOver);
      bindRequired('#workflow-dag-canvas', 'drop', handleDagCanvasDrop);
      bindRequired('#workflow-dag-canvas', 'pointermove', handleDagCanvasPointerMove);
      bindRequired('#workflow-dag-canvas', 'pointerup', handleDagCanvasPointerUp);
      bindRequired('#workflow-dag-canvas', 'pointerleave', handleDagCanvasPointerUp);
      bindRequired('#workflow-node-select', 'change', (event) => {
        selectWorkflowNode(event.target.value);
      });
      bindRequired('#workflow-node-builtin-select', 'change', (event) => {
        replaceSelectedWorkflowNodeBuiltin(event.target.value);
      });
      bindRequired('#validate-draft-button', 'click', validateWorkflowDraft);
      bindRequired('#publish-draft-button', 'click', publishWorkflowDraft);
      bindRequired('#validate-backend-profiles-button', 'click', validateBackendProfiles);
      bindRequired('#save-backend-profiles-button', 'click', saveBackendProfiles);
      bindRequired('#reload-backend-profiles-button', 'click', loadBackendProfiles);
      bindRequired('#save-runtime-limits-button', 'click', saveRuntimeLimits);
      bindRequired('#reload-runtime-limits-button', 'click', loadRuntimeLimits);
      bindRequired('#save-human-gate-policy-button', 'click', saveHumanGatePolicy);
      bindRequired('#reload-human-gate-policy-button', 'click', loadHumanGatePolicy);
      bindRequired('#human-participation-refresh-button', 'click', () => loadHumanParticipation());
      bindRequired('#human-participation-filter', 'change', (event) => {
        state.humanParticipationFilter = event.target.value || 'ALL';
        renderHumanParticipation();
      });
      bindRequired('#human-participation-status-filter', 'change', (event) => {
        state.humanParticipationStatusFilter = event.target.value || 'ALL';
        renderHumanParticipation();
      });
      bindRequired('#human-participation-search', 'input', (event) => {
        state.humanParticipationSearch = event.target.value;
        renderHumanParticipation();
      });
      bindRequired('#logs-refresh-button', 'click', () => loadLogs());
      bindRequired('#logs-tail-chars', 'change', () => loadLogs());
      requiredElement('#logs-list').addEventListener('click', async (event) => {
        const button = event.target.closest('[data-log-name]');
        if (!button) return;
        await selectLog(button.dataset.logName);
      });
      bindRequired('#refresh-button', 'click', () => refreshCurrentPage());
      bindRequired('#auto-refresh', 'change', (event) => {
        setAutoRefresh(event.target.checked);
      });

      if (!location.hash) {
        location.hash = '#/overview';
      } else {
        await renderRoute();
      }
    }

    initUi().catch((error) => {
      console.error(error);
      showMessage(error.message || 'UI 初始化失败', 'bad');
    });
  

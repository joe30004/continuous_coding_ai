# Phase 05：UI / API / Repository 模块化治理

## 背景

当前项目核心功能快速增长，`app/api/routes.py` 和 `app/db/repository.py` 已经成为复杂度集中点。

观察到的问题：

- `app/api/routes.py` 同时包含 API routes、inline UI、CSS、JS、schema conversion、workflow starter helper。
- `app/db/repository.py` 同时承担 DAO、row mapping、domain state transition、scheduler query、lock operation、approval、integration、execution run 等职责。
- 测试大量集中在 `tests/test_api_tasks.py` 和 `tests/test_repository.py`。

这会让后续 Execution Run、Resource Lock、Recovery、UI 控制台开发的改动风险持续升高。

## 阶段目标

在不进行一次性大重构的前提下，逐步拆分 UI、API router 和 repository，使代码结构能够承载后续复杂流程。

## 实施原则

- 小步迁移，保持 API 行为兼容。
- 先拆低风险边界，再拆核心逻辑。
- 每次迁移必须有测试保护。
- 保留 facade，避免一次性修改所有调用点。

## 实施步骤

### Step 1：拆 inline UI

当前 `/ui` 由 `app/api/routes.py` 返回 inline HTML/CSS/JS。

建议迁移到：

```text
app/static/ui/index.html
app/static/ui/styles.css
app/static/ui/app.js
```

API 仍保留：

```http
GET /ui
```

只改变实现方式，不改变访问入口。

测试：

- `/ui` 返回 HTML。
- JS 文件能被加载。
- Node `--check` 检查 `app.js`。

### Step 2：拆 API routers

建议目录：

```text
app/api/routes/
  __init__.py
  health.py
  projects.py
  tasks.py
  work_items.py
  plans.py
  execution_runs.py
  approvals.py
  resource_locks.py
  project_agents.py
  integrations.py
  workflows.py
  diagnostics.py
```

迁移顺序建议：

1. `health.py` / `diagnostics.py`
2. `runtime_limits.py` / `human_gate_policy.py`
3. `approvals.py`
4. `execution_runs.py`
5. `resource_locks.py`
6. `work_items.py`
7. `tasks.py`
8. `workflows.py`

### Step 3：抽 shared conversion helpers

将 response conversion 迁到：

```text
app/api/presenters.py
```

例如：

- `to_task_response`
- `to_task_summary`
- `to_resource_lock_response`
- `to_work_item_plan_execution_response`
- `to_approval_request_response`

### Step 4：拆 repository facade

先引入领域 repository，但保留原 `TaskRepository` facade。

建议：

```text
app/db/repositories/
  tasks.py
  work_items.py
  plans.py
  execution_runs.py
  resource_locks.py
  approvals.py
  integrations.py
```

迁移策略：

- 新 repository 接收 `sqlite_path` 和 `settings`。
- `TaskRepository` 内部委托新 repository。
- 旧方法保留，逐步替换调用点。
- 每迁移一个领域，补对应测试文件。

### Step 5：拆测试文件

建议从巨型测试中拆出：

```text
tests/test_api_execution_runs.py
tests/test_api_resource_locks.py
tests/test_api_approvals.py
tests/test_api_work_items.py
tests/test_api_tasks_core.py
tests/test_repository_execution_runs.py
tests/test_repository_resource_locks.py
```

## 验收标准

- `/ui` 行为保持兼容，但 HTML/CSS/JS 不再全部塞在 routes.py。
- 至少拆出 health/diagnostics/approvals/execution_runs/resource_locks routers。
- `app/api/routes.py` 不再继续增长，并逐步缩小。
- 至少一个 repository 领域完成 facade 委托迁移。
- 测试文件按领域拆分，新增失败更容易定位。
- Ruff 和 pytest 保持绿色。

## 非目标

本阶段不改变业务语义，不重写数据库 schema，不引入完整前端工程。目标是降低维护成本。

## 后续依赖

本阶段依赖 Phase 01 的 CI 保护，以及 Phase 02/03/04 中新增 API 的稳定边界。完成后进入 Phase 06：真实 Agent 执行闭环。

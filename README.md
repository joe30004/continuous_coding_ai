# WorkItem Planning and Execution Orchestrator

面向 AI coding 和长期软件工程任务的任务规划、并行执行与集成编排平台。项目已经从早期的 Long-running Task Manager MVP 演进为以 **WorkItem** 为业务根、以 **Materialized Task DAG** 为执行骨架、以 **Temporal** 为 durable runtime 的内部试运行系统。

> 当前定位：具备规划、物化、调度、审批、锁和集成骨架的内部平台。部分控制面、真实代码执行、Git 集成和生产化能力仍处于 `partial` 或实验阶段，不应按多租户 SaaS 或无人值守生产系统理解。

## 核心链路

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

这条链路分别回答：要做什么、如何拆分、如何安全并行、当前执行到哪里、为什么被阻塞，以及如何审批、集成或恢复。

## 当前能力状态

状态定义与阶段文档见 [`DOCS/tasks/README.md`](DOCS/tasks/README.md)。根 README、代码、测试和 [`DOCS/current-architecture-overview.md`](DOCS/current-architecture-overview.md) 是当前事实基线；历史路线图只作背景。

### 已实现基线

- Project / Task 基础管理：项目、任务、事件、artifacts 和任务详情。
- SQLite 持久化与审计：projects、tasks、events、artifacts、WorkItems、Plans、workflow runs、execution runs、resource locks、PatchSets 等运行状态。
- Requirement Planning core：复杂度判断、规则策略、计划校验、归一化和 agent 结果转换。
- Execution Plan compiler / preview：将 PlanStep 编译为 WorkPackage、依赖边、执行 wave、冲突视图及相关诊断。
- WorkPackage / PlanStep 到 Task 的物化，以及物化 Task dependency DAG。
- Ready-task scheduler：综合依赖、任务状态、capacity、`max_parallel`、Human Gate、Spec Freeze 和 resource lock 选择可启动批次。
- Temporal-backed TaskWorkflow，以及 WorkItem 级 parent execution workflow 的基本路径。
- YAML workflow definition 和 built-in node 的校验、发布、查询及执行边界。
- 受控的 task cancel、批量启动和 Temporal 不可用时的 degraded readiness 响应。

### 部分实现，仍需 hardening

- **Execution Run 控制面**：已有 start/status/cancel/retry、续跑和 reconciler，但 timeline、blocked reason、部分批次恢复和统一状态语义仍需完善。
- **Resource Lock runtime gate**：已保护 path、capability、integration 等资源冲突，但 active lock 治理、时间线、过期锁解释和类型化 resource key 仍需加强。
- **Human Gate policy**：支持 planning gate 和 task workflow gate 的统一策略、人工决策及策略自动通过；审批来源和用户解释仍在产品化。
- **Project Agent**：支持项目级配置、启动、唤醒、runs 和 state 查询，是持续自动化的雏形。
- **真实 agent 执行闭环**：本地 Claude CLI/backend 适配器、超时和诊断边界已有实现，但需要真实 CLI、鉴权、profile、权限和网络环境验证。
- **生产化准备**：已有 token auth、健康检查、诊断日志、SQLite 备份约定和 smoke check，但仍缺 OIDC/SSO、细粒度 RBAC、自动 retention cleanup 和 Postgres 双栈。

### 实验或未完成方向

- 最大化安全并行：typed dependency、lightweight contract、owned paths 和 resource-aware wave packing 已部分进入 compiler/optimizer/scheduler，仍需真实 WorkItem 验证。
- Spec Freeze 和 acceptance-test skeleton：作为并行 WorkPackage 的 contract 基线存在，不是完整的规格治理系统。
- Patch Queue / PatchSet / Integration Arbiter：已有持久化、drift approval、batch integration barrier、repair work package 等结构；真实 Git integration target、apply/commit、repair loop、回滚和 full verification 仍需 hardening。
- Workflow platformization：YAML 编排方向已有部分内置定义和 validator，不代表完整通用平台。
- 多租户、Postgres、OIDC/SSO 和浏览器端到端测试：当前不是已交付能力。

## 架构边界

```text
FastAPI API / Prototype UI
  -> 请求校验、控制面、presenter、SQLite repository、services、Temporal Client

Temporal Worker
  -> TaskWorkflow
  -> WorkItemPlanExecutionWorkflow
  -> IntegrationArbiterWorkflow
  -> ProjectAgentWorkflow
  -> Activities（数据库、文件、git/worktree、网络、agent/backend 等副作用）

Requirement Planning Core
  -> 纯 Python 类型、规则、compiler、optimizer、diagnostics
  -> 不依赖 app、FastAPI、SQLite、Temporal、subprocess 或 Anthropic

Runtime Guards
  -> Human Gate
  -> Resource Lock
  -> Capacity / runtime limits
  -> Spec Freeze / Patch Queue / Integration Arbiter
```

Temporal workflow 只负责确定性编排。数据库、时间、文件、git、网络、LangGraph/workflow runtime 和外部 agent 调用放在 API、service 或 activity 层；文件修改和 agent 调用的 graph activity 保持单次尝试边界，因为 replay 不适合重复这些副作用。

详细实体、状态流转和缺口见 [`DOCS/current-architecture-overview.md`](DOCS/current-architecture-overview.md)。

## 安装

要求 Python 3.11 或更高版本。

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell
.\.venv\Scripts\Activate.ps1

python -m pip install -e ".[dev]"
```

也可以使用 uv：

```bash
uv sync --extra dev
```

默认配置会使用项目根目录下的 `task_manager.db`、`localhost:7233` 的 Temporal、`task-manager` 和 `task-manager-agent` 两个队列，以及根目录下的 YAML 配置文件。可复制 [`.env.example`](.env.example) 后按环境调整。

## 本地启动

完整执行链路需要 Temporal server、Temporal worker 和 FastAPI API 三个长期运行组件。建议按以下顺序启动：

### 1. Temporal dev server

```bash
temporal server start-dev
```

### 2. Worker

```bash
python -m app.temporal_app.worker
```

默认 `TEMPORAL_WORKER_MODE=all`（`both` 也兼容）在同一进程启动 main/control 与 graph/agent 两个 poller。需要拆分部署时使用：

```bash
TEMPORAL_WORKER_MODE=main python -m app.temporal_app.worker
TEMPORAL_WORKER_MODE=agent python -m app.temporal_app.worker
```

拆分时必须保证 `TEMPORAL_TASK_QUEUE` 与 `TEMPORAL_AGENT_TASK_QUEUE` 非空且不同，并让 API 和 worker 共享相同的 SQLite、Temporal namespace 和队列配置。

### 3. API

开发环境：

```bash
uvicorn app.main:app --reload
```

内部部署可使用：

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

实际产品 UI 位于 **<http://localhost:8000/ui>**。根路径 `/` 当前只是 Hello World 页面；健康检查和 API 仍可直接使用。

Windows 本地也可以使用 [`restart-services.ps1`](restart-services.ps1) 一次启动 Temporal、worker 和 API。脚本支持显式指定持久化 `SQLITE_PATH` 和诊断日志目录。

## Prototype UI

`/ui` 是无构建步骤的静态 SPA，直接调用 FastAPI API。当前可用于：

- 查看 `/live`、`/health`、`/ready`、SQLite、Temporal 和 worker heartbeat。
- 创建和选择 Project，配置项目 `repo_path`、分支和 agent 运行参数。
- 创建 WorkItem，生成、澄清、批准或拒绝计划，预览 Execution Plan，物化 Task DAG。
- 查看 execution map、scheduler signal、Execution Run 状态、recovery actions 和 delivery report。
- 查看任务看板、依赖、events、artifacts、Human Gates、active locks 和 resource lock blocker。
- 启动、取消或批量启动任务，处理 approve、request changes、reject 等人工决策。
- 查看 Patch Queue 并启动或检查 Integration Arbiter。
- 管理 workflow definitions、built-ins、task templates、backend profiles、runtime limits 和 Human Gate policy。
- 查看受限大小的 diagnostics 日志。

API-only 模式可以创建项目、WorkItem 和任务并使用 SQLite 持久化；没有 Temporal 时，启动 workflow 会返回受控的 `503`。有 Temporal 但没有 worker 时，任务可能保持 `QUEUED`，或因 worker heartbeat 过期显示 `stale`。

## API 与健康检查

常用入口包括：

- `GET /live`：进程存活检查，返回 `200`。
- `GET /health`：基础兼容健康检查，返回 `200`。
- `GET /ready`：依赖就绪检查。SQLite 和 Temporal 是硬检查；worker 状态单独报告为 `ok`、`stale` 或 `unavailable`。
- `GET /ui`：原型 UI。
- `/projects`、`/tasks`、`/work-items`、`/plans`、`/execution-runs`：项目、任务、规划和执行控制面。
- `/approval-requests`、`/human-gates`、`/human-participation`：人工参与和审批。
- `/resource-locks`、`/patch-queue`、`/integration`：资源锁、补丁队列和集成状态。
- `/workflows`、`/builtins`、`/runtime-limits`、`/human-gate-policy`：流程和运行配置。
- `/diagnostics/logs`：受限诊断日志读取。

`/ready` 的依赖详情可能包含内部运行信息。生产试运行时建议仅在可信网络暴露它；`/live` 可供编排系统使用。

## Smoke check

脚本通过真实 HTTP API 检查健康状态、项目/任务创建和任务启动：

```bash
# 自动判断当前是 degraded 还是 Temporal-ready
python scripts/smoke_check.py

# 仅 API，预期 Temporal 不可用
python scripts/smoke_check.py --expect degraded

# Temporal server 已启动，worker 未必启动
python scripts/smoke_check.py --expect temporal

# Temporal server、API、worker 都已启动，等待任务完成和预期 artifacts
python scripts/smoke_check.py --expect worker
```

启用 `API_AUTH_ENABLED=true` 时，使用 `--api-key` 或设置 `TASK_MANAGER_SMOKE_API_KEY`。`--expect worker` 是条件性端到端检查：它依赖 worker、目标项目目录、验证命令和 agent/backend runtime；任务可能因外部 runtime、权限、验证命令或执行时间而失败或超时，不能仅凭启动三个进程推断必然成功。

## Docker Compose

```bash
docker compose up --build
```

Compose 只启动 API 和 worker，不包含 Temporal server。默认通过 `host.docker.internal:7233` 访问宿主机上的 Temporal；Linux 或远程 Temporal 部署需要显式设置 `TEMPORAL_ADDRESS`。API 和 worker 共享 `task-manager-data`、`task-manager-logs` 两个 volume。

## 配置

完整变量说明见 [`DOCS/environment-reference.md`](DOCS/environment-reference.md)。最常用配置：

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `SQLITE_PATH` | `./task_manager.db` | SQLite 数据库路径；生产试运行应使用持久化卷。 |
| `TEMPORAL_ADDRESS` | `localhost:7233` | Temporal frontend 地址。 |
| `TEMPORAL_NAMESPACE` | `default` | Temporal namespace。 |
| `TEMPORAL_TASK_QUEUE` | `task-manager` | main/control 队列。 |
| `TEMPORAL_AGENT_TASK_QUEUE` | `task-manager-agent` | graph/agent 队列，必须与主队列不同。 |
| `TEMPORAL_WORKER_MODE` | `all` | `all`/`both`、`main` 或 `agent`。 |
| `VERIFY_COMMAND` | `python -m pytest` | verification 节点使用的命令。 |
| `VERIFY_TIMEOUT_SECONDS` | `600` | verification 超时。 |
| `CLAUDE_MODEL` | `claude-opus-4-8` | agent backend 默认模型。 |
| `CLAUDE_MAX_TOKENS` | `64000` | Claude 调用 token 上限。 |
| `CLAUDE_EFFORT` | `high` | Claude-capable backend 的 effort。 |
| `TASK_GRAPH_RUNNER_MODE` | `real` | `real` 或模拟 graph runner。 |
| `API_AUTH_ENABLED` | `false` | 是否启用 API 身份认证。 |
| `API_DEV_TOKEN` | 空 | 内部试运行 bearer/API token；不要提交真实值。 |
| `DIAGNOSTICS_LOG_DIR` | `./.claude/run-logs` | 诊断日志目录。 |

认证默认关闭，适合本机开发，不适合直接暴露网络。启用后支持：

```env
API_AUTH_ENABLED=true
API_DEV_TOKEN=replace-with-secret
API_BOOTSTRAP_ADMIN_USER_ID=admin
API_BOOTSTRAP_ADMIN_DISPLAY_NAME=API Admin
```

请求可使用 `Authorization: Bearer <token>` 或 `X-API-Key: <token>`。可信反向代理身份头只有在 `API_TRUSTED_IDENTITY_HEADERS_ENABLED=true` 时才接受，并且必须确保代理剥离客户端伪造的同名 header。

运行时还会读取：

- `agent_backend_profiles.yaml`：本地 CLI/backend profile。
- `runtime_limits.yaml`：并发、锁 TTL、规划和 agent 运行上限。
- `human_gate_policy.yaml`：人工 gate 策略。

## 测试与质量检查

完整测试和 lint：

```bash
python -m pytest -q
python -m ruff check app tests requirement_planning scripts
python -m compileall app tests requirement_planning
```

常用 focused tests：

```bash
python -m pytest tests/test_api_tasks.py tests/test_repository.py
python -m pytest tests/test_requirement_planning_execution_plan_compiler.py tests/test_execution_plan_parallelization_diagnostics.py
python -m pytest tests/test_materialized_plan_scheduler.py tests/test_worker_runtime.py tests/test_temporal_activities.py
python -m pytest tests/test_patch_queue_service.py tests/test_work_item_human_gate_config.py tests/test_project_agent_activities.py
```

UI 相关验证还包括：

```bash
node --check app/static/ui/app.js
python -m pytest tests/test_api_ui_static.py
```

Temporal 相关改动应在 Temporal server、worker 和 API 都可用时，再通过 HTTP 路径进行验证。真实 Claude CLI、真实 Git integration、目标项目代码修改和人工审批闭环不能由纯单元测试完全证明。

## 部署与运行限制

本项目当前定位为团队内部生产试运行服务，不是多租户 SaaS。部署时请阅读 [`DOCS/production-deployment.md`](DOCS/production-deployment.md)：

- 使用持久化 SQLite volume，并按策略备份；当前没有 Postgres backend。
- API、Temporal 和 worker 必须使用一致的 namespace、队列和数据库配置。
- 生产试运行至少启用 token auth；当前没有 OIDC/SSO，项目角色也较粗粒度。
- 诊断日志可能包含任务标题、路径、错误和摘要，应按内部运行数据保护。
- 生产拓扑优先保持单 API writer，除非已经验证 SQLite 写竞争和备份策略。
- 数据保留默认值见 [`DOCS/data-retention-and-cost-policy.md`](DOCS/data-retention-and-cost-policy.md)。
- 真实代码执行需要目标仓库、隔离 worktree、文件权限和验证命令；真实 Git 集成需要可写 integration target、apply/commit、回滚与恢复策略。

## 代码结构

- `app/main.py`：FastAPI app 创建、SQLite 初始化、内置 workflow 初始化。
- `app/api/`：路由、schema、认证和 presenter。
- `app/db/`：SQLite schema、连接和 `TaskRepository`。
- `app/services/`：调度、续跑、patch queue、observability 和 execution run。
- `app/temporal_app/`：Temporal workflows、activities 和 worker。
- `app/workflows/`：workflow YAML、validator 和执行 scope。
- `requirement_planning/core/`：纯 planning model、rules、compiler、optimizer 和 diagnostics。
- `requirement_planning/adapters/claude_cli/`：本地 Claude CLI adapter、运行时和诊断。
- `app/static/ui/`：无构建步骤的原型 UI。
- `scripts/`：smoke check 和 Claude CLI self-check。
- `DOCS/`：架构、环境、部署、保留策略和阶段状态。

## 相关文档

- [`DOCS/current-architecture-overview.md`](DOCS/current-architecture-overview.md)：当前架构、实体、状态流转和缺口。
- [`DOCS/tasks/README.md`](DOCS/tasks/README.md)：阶段文档状态矩阵。
- [`DOCS/current-system-gaps-and-improvement-directions.md`](DOCS/current-system-gaps-and-improvement-directions.md)：hardening 方向。
- [`DOCS/environment-reference.md`](DOCS/environment-reference.md)：环境变量完整参考。
- [`DOCS/production-deployment.md`](DOCS/production-deployment.md)：内部生产试运行部署、认证和运维。
- [`DOCS/data-retention-and-cost-policy.md`](DOCS/data-retention-and-cost-policy.md)：数据保留和成本治理。
- [`DOCS/sqlite-to-postgres-migration-evaluation.md`](DOCS/sqlite-to-postgres-migration-evaluation.md)：SQLite 到 Postgres 的迁移评估。

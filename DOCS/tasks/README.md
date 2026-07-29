# DOCS/tasks 状态矩阵

日期：2026-07-29

本目录混合了已落地阶段、后续 hardening 计划、一次性问题分析、历史设计快照和实验方向。后续开发应优先以根 `README.md`、`DOCS/current-architecture-overview.md` 和本状态矩阵为入口，不要直接把单篇历史阶段文档当作当前事实。

## 状态枚举

| 状态 | 含义 |
| --- | --- |
| `implemented` | 主要目标已有代码入口和测试覆盖，可作为当前基线。 |
| `partial` | 已部分落地，但控制面、恢复语义、端到端验证或产品化仍有缺口。 |
| `planned` | 主要是后续实施计划，不能当作当前能力。 |
| `obsolete` | 设计已明显过期，不建议继续按该方案实现。 |
| `superseded` | 已被后续设计或实现路径替代。 |
| `historical-snapshot` | 记录某一时点判断或事故分析，可作背景，不代表当前完整状态。 |

## 当前主线阶段

| 文档 | 主题 | 状态 | 代码入口 | 测试入口 | 下一步 |
| --- | --- | --- | --- | --- | --- |
| `project-hardening-phase-00-documentation-product-alignment.md` | 产品定义与文档状态对齐 | `implemented` | `README.md`; `DOCS/current-architecture-overview.md`; `DOCS/tasks/README.md` | 文档 review | 进入 Phase 01 质量基线。 |
| `project-hardening-phase-01-quality-baseline-and-ci.md` | 测试 / lint / CI 基线 | `implemented` | `.github/workflows/ci.yml`; `pyproject.toml`; `tests/conftest.py` | `python -m ruff check app tests requirement_planning scripts`; `python -m pytest -q` | 继续监控 full suite 时长，避免 focused re-export tests 在默认收集时重复执行。 |
| `project-hardening-phase-02-execution-run-control-plane.md` | Execution Run 一等控制面 | `implemented` | `app/services/execution_run_detail.py`; `app/services/execution_run_continuation.py`; `app/api/routes_legacy.py`; `app/api/routes/execution_runs.py`; `app/static/ui/app.js` | `tests/test_api_execution_runs.py`; `tests/test_api_tasks.py`; `tests/test_execution_run_retry_cancel.py` | 后续在 Phase 03/04 中继续补 scheduler decision timeline 和 recovery 解释。 |
| `project-hardening-phase-03-resource-lock-control-plane.md` | Resource Lock 治理与解释 | `partial` | `app/db/repositories/resource_locks.py`; `app/db/repository.py`; `app/services/materialized_dag_scheduler.py`; `app/temporal_app/activities.py`; `app/api/routes_legacy.py`; `app/api/routes/resource_locks.py` | `tests/test_api_resource_locks.py`; `tests/test_repository_resource_locks.py`; `tests/test_resource_lock_recovery.py`; `tests/test_temporal_activities.py` | 统一 predicted/runtime blocker payload，补 audited reclaim 策略。 |
| `project-hardening-phase-04-retry-cancel-recovery-protocol.md` | 失败、取消、重试、恢复协议 | `partial` | `app/services/execution_run_continuation.py`; `app/services/task_starter.py`; `app/temporal_app/activities.py`; `app/api/routes.py` | `tests/test_reconciler.py`; `tests/test_worker_runtime.py`; `tests/test_api_tasks.py` | 明确 Task / WorkflowRun / ExecutionRun / ResourceLock 状态机。 |
| `project-hardening-phase-05-ui-api-repository-modularization.md` | UI/API/repository 模块化 | `planned` | `app/api/routes.py`; `app/db/repository.py` | `tests/test_api_tasks.py`; `tests/test_repository.py` | 拆分大文件和服务边界。 |
| `project-hardening-phase-06-real-agent-execution-loop.md` | 真实 agent 执行闭环 | `partial` | `requirement_planning/adapters/claude_cli/runtime.py`; `app/temporal_app/project_agent_activities.py`; `app/services/project_agent_starter.py` | `tests/test_requirement_planning_claude_cli.py`; `tests/test_project_agent_activities.py`; `tests/test_worker_runtime.py` | 验证真实 CLI/backend、权限、限流和恢复。 |
| `project-hardening-phase-07-production-readiness.md` | 生产化准备 | `partial` | `app/api/auth.py`; `app/db/schema.py`; `app/db/repository.py`; `app/api/routes_legacy.py`; `scripts/smoke_check.py`; `Dockerfile`; `docker-compose.yml`; `DOCS/production-deployment.md` | `tests/test_api_auth.py`; `tests/test_repository_auth_audit.py`; `tests/test_api_health_diagnostics.py`; `scripts/smoke_check.py --expect degraded` | 继续扩展 OIDC、细粒度 RBAC、自动 retention cleanup、Postgres 双栈和 browser E2E。 |
| `project-hardening-phase-08-implementation-sequence.md` | hardening 执行顺序 | `planned` | N/A | N/A | 随各 phase 完成持续更新。 |

## Requirement Planning 阶段

| 文档 | 主题 | 状态 | 代码入口 | 测试入口 | 下一步 |
| --- | --- | --- | --- | --- | --- |
| `requirement-planning-phase-00-architecture-boundary.md` | requirement_planning 包边界 | `implemented` | `requirement_planning/core`; `requirement_planning/agents`; `requirement_planning/adapters` | `tests/test_requirement_planning_boundaries.py` | 保持 core 不依赖 app/db/Temporal。 |
| `requirement-planning-architecture-contract.md` | 架构契约 | `implemented` | `requirement_planning/core`; `app/integrations/requirement_planning` | `tests/test_requirement_planning_boundaries.py` | 新增功能先校验边界。 |
| `requirement-planning-phase-01-core-model-and-rules.md` | core model / rules | `implemented` | `requirement_planning/core/types.py`; `requirement_planning/core/plan_requirement.py` | `tests/test_requirement_planning_complexity.py`; `tests/test_requirement_planning_policy.py`; `tests/test_requirement_planning_rule_only.py` | 继续补规则覆盖和 fixture。 |
| `requirement-planning-phase-02-agent-runtime-claude-cli.md` | agent runtime / Claude CLI adapter | `partial` | `requirement_planning/agents/runtime.py`; `requirement_planning/adapters/claude_cli/runtime.py` | `tests/test_requirement_planning_agents.py`; `tests/test_requirement_planning_claude_cli.py` | 需要真实 CLI 环境端到端验证。 |
| `requirement-planning-phase-03-workitem-plan-persistence-api.md` | WorkItem plan 持久化与 API | `implemented` | `app/services/work_item_plan_generation.py`; `app/api/routes.py`; `app/db/repository.py` | `tests/test_api_tasks.py`; `tests/test_repository.py` | 保持 API 响应和 observability 一致。 |
| `requirement-planning-phase-04-materialization-to-task.md` | plan materialization to Task | `implemented` | `app/db/repository.py`; `app/api/routes.py` | `tests/test_repository.py`; `tests/test_api_tasks.py` | 继续保留旧 fallback。 |
| `requirement-planning-phase-05-approval-audit-fallback.md` | planning approval / audit / fallback | `partial` | `app/work_item_human_gate_config.py`; `requirement_planning/core/human_gate_policy.py`; `app/api/routes.py` | `tests/test_requirement_planning_human_gate_policy.py`; `tests/test_work_item_human_gate_config.py`; `tests/test_api_tasks.py` | 审批解释和自动决策审计继续产品化。 |
| `requirement-planning-phase-06-multi-task-materialization.md` | multi-task 物化 | `implemented` | `app/db/repository.py`; `app/services/materialized_dag_scheduler.py` | `tests/test_materialized_plan_scheduler.py`; `tests/test_repository.py` | 作为 ExecutionPlan 物化 fallback 保留。 |
| `requirement-planning-phase-07-automation-impact-lock-prediction.md` | impact / lock prediction | `partial` | `requirement_planning/core/execution_plan_compiler.py`; `app/services/materialized_dag_scheduler.py` | `tests/test_requirement_planning_predictions.py`; `tests/test_materialized_plan_scheduler.py` | 提升 resource key 类型化和预测解释。 |
| `requirement-planning-phase-08-observability-scheduling-phase-lifecycle.md` | observability / scheduling lifecycle | `partial` | `app/services/work_item_observability.py`; `app/api/routes.py`; `app/services/execution_run_continuation.py` | `tests/test_work_item_observability.py`; `tests/test_api_tasks.py` | 补 execution timeline 和 blocked reason 持久化。 |
| `task-decomposition-model.md` | 任务拆分模型 | `historical-snapshot` | `requirement_planning/core/types.py`; `requirement_planning/core/execution_plan_compiler.py` | `tests/test_requirement_planning_execution_plan_compiler.py` | 仅作模型背景，当前以 ExecutionPlan schema 为准。 |

## 并行执行与 WorkPackage 阶段

| 文档 | 主题 | 状态 | 代码入口 | 测试入口 | 下一步 |
| --- | --- | --- | --- | --- | --- |
| `requirement-planning-parallel-workpackage-execution-plan.md` | WorkPackage 并行执行总体设计 | `partial` | `requirement_planning/core/execution_plan_compiler.py`; `requirement_planning/core/parallelization_optimizer.py`; `app/services/materialized_dag_scheduler.py` | `tests/test_requirement_planning_execution_plan_compiler.py`; `tests/test_execution_plan_parallelization_diagnostics.py`; `tests/test_materialized_plan_scheduler.py` | 继续补端到端 parallel execution 和 integration 验证。 |
| `requirement-planning-spec-first-patch-queue-integration-arbiter.md` | Spec-first Patch Queue / Arbiter 设计 | `partial` | `app/services/patch_queue.py`; `app/temporal_app/workflows.py`; `app/temporal_app/activities.py` | `tests/test_patch_queue_service.py`; `tests/test_temporal_activities.py`; `tests/test_worker_runtime.py` | 真实 git integration target、repair loop、full verification 继续 hardening。 |
| `task-parallel-implementation-phase-00-baseline-policy.md` | 并行策略基线 | `implemented` | policy 已进入 compiler/materializer/scheduler 路径 | `tests/test_materialized_plan_scheduler.py`; `tests/test_api_tasks.py` | 保留兼容策略并更新状态说明。 |
| `task-parallel-implementation-phase-01-execution-plan-compiler-preview.md` | ExecutionPlan compiler / preview | `implemented` | `requirement_planning/core/execution_plan_compiler.py`; `app/api/routes.py` | `tests/test_requirement_planning_execution_plan_compiler.py` | 继续完善 preview explainability。 |
| `task-parallel-implementation-phase-02-workpackage-materialization.md` | WorkPackage -> Task 物化 | `implemented` | `app/db/repository.py`; `app/api/routes.py` | `tests/test_repository.py`; `tests/test_api_tasks.py` | 保持 PlanStep fallback。 |
| `task-parallel-implementation-phase-03-materialized-dag-scheduler.md` | Materialized DAG scheduler | `implemented` | `app/services/materialized_dag_scheduler.py`; `app/api/routes.py` | `tests/test_materialized_plan_scheduler.py`; `tests/test_api_tasks.py` | 补更细 scheduler decision event。 |
| `task-parallel-implementation-phase-04-auto-continuation-isolation-gates.md` | 自动续跑与 isolation gates | `partial` | `app/services/execution_run_continuation.py`; `app/services/materialized_dag_scheduler.py`; `app/temporal_app/activities.py` | `tests/test_reconciler.py`; `tests/test_temporal_activities.py`; `tests/test_materialized_plan_scheduler.py` | 明确 missed trigger、retry/cancel 后续跑语义。 |
| `task-parallel-implementation-phase-05-temporal-parent-workflow.md` | WorkItemPlan parent workflow | `implemented` | `WorkItemPlanExecutionWorkflow` in `app/temporal_app/workflows.py`; `app/temporal_app/activities.py` | `tests/test_worker_runtime.py`; `tests/test_temporal_activities.py`; `tests/test_api_tasks.py` | 继续补 continue-independent、blocked explanation。 |
| `task-parallel-implementation-phase-06-spec-freeze-test-skeleton.md` | Spec Freeze / acceptance skeleton | `partial` | `requirement_planning/core/execution_plan_compiler.py`; `app/db/repository.py`; `app/api/routes.py` | `tests/test_requirement_planning_execution_plan_compiler.py`; `tests/test_api_tasks.py` | 规格治理和 drift 检测继续完善。 |
| `task-parallel-implementation-phase-07-patchset-artifact-arbiter.md` | PatchSet artifact / semi-auto arbiter | `superseded` | `app/services/patch_queue.py`; `app/db/repository.py`; `app/temporal_app/workflows.py` | `tests/test_patch_queue_service.py`; `tests/test_temporal_activities.py` | 已被持久化 PatchSet 和 IntegrationArbiterWorkflow 扩展替代。 |
| `task-parallel-implementation-phase-08-persistence-model.md` | ExecutionPlan / Patch Queue 持久化 | `partial` | `app/db/schema.py`; `app/db/repository.py`; `app/api/routes.py` | `tests/test_repository.py`; `tests/test_api_tasks.py`; `tests/test_patch_queue_service.py` | 查漏补缺持久化查询和迁移说明。 |
| `task-parallel-implementation-phase-09-automated-arbiter-repair-verification.md` | 自动 arbiter / repair / full verification | `partial` | `IntegrationArbiterWorkflow`; `app/temporal_app/activities.py`; `app/services/patch_queue.py` | `tests/test_temporal_activities.py`; `tests/test_patch_queue_service.py`; `tests/test_worker_runtime.py` | 真实 git apply、repair loop 上限、full verification 生产化。 |

## 最大化并行与资源锁相关计划

| 文档 | 主题 | 状态 | 代码入口 | 测试入口 | 下一步 |
| --- | --- | --- | --- | --- | --- |
| `generic-maximized-parallel-materialization-overview.md` | 最大化安全并行总览 | `partial` | `requirement_planning/core/parallelization_optimizer.py`; `requirement_planning/core/parallelization_diagnostics.py`; `app/services/materialized_dag_scheduler.py` | `tests/test_execution_plan_parallelization_diagnostics.py`; `tests/test_requirement_planning_execution_plan_compiler.py`; `tests/test_materialized_plan_scheduler.py` | 用真实 WorkItem 验证优化收益和安全边界。 |
| `generic-maximized-parallel-materialization-technical-plan.md` | 最大化并行技术计划 | `partial` | 同上 | 同上 | 与 overview 合并或持续拆分为实施 issue。 |
| `generic-maximized-parallel-materialization-phase-01-diagnostics.md` | 并行诊断 | `implemented` | `requirement_planning/core/parallelization_diagnostics.py` | `tests/test_execution_plan_parallelization_diagnostics.py` | 补更多诊断 case。 |
| `generic-maximized-parallel-materialization-phase-02-typed-dependency.md` | typed dependency | `partial` | `requirement_planning/core/types.py`; `requirement_planning/core/execution_plan_compiler.py` | `tests/test_requirement_planning_execution_plan_compiler.py` | 强化 planner 源头输出。 |
| `generic-maximized-parallel-materialization-phase-03-lightweight-contract.md` | lightweight contract package | `partial` | `requirement_planning/core/parallelization_optimizer.py` | `tests/test_execution_plan_parallelization_diagnostics.py` | 验证 contract 注入不会制造无效工作。 |
| `generic-maximized-parallel-materialization-phase-04-owned-paths-resource-hints.md` | owned paths / resource hints | `partial` | `requirement_planning/core/execution_plan_compiler.py`; `app/services/materialized_dag_scheduler.py` | `tests/test_requirement_planning_predictions.py`; `tests/test_materialized_plan_scheduler.py` | 避免 WorkItem 级 capability 过宽传播。 |
| `generic-maximized-parallel-materialization-phase-05-resource-aware-wave-packing.md` | resource-aware wave packing | `partial` | `requirement_planning/core/parallelization_optimizer.py`; `app/services/materialized_dag_scheduler.py` | `tests/test_execution_plan_parallelization_diagnostics.py`; `tests/test_materialized_plan_scheduler.py` | 让 plan wave 与 runtime lock 更一致。 |
| `generic-maximized-parallel-materialization-phase-06-api-ui-modes.md` | API/UI 并行模式 | `partial` | `app/api/routes.py`; prototype UI in API static/HTML route | `tests/test_api_tasks.py` | UI 显示 blocked / capacity / lock reason。 |
| `generic-maximized-parallel-materialization-phase-07-scheduler-explanations.md` | scheduler explanations | `planned` | `app/services/materialized_dag_scheduler.py`; `app/services/work_item_observability.py` | `tests/test_materialized_plan_scheduler.py`; `tests/test_work_item_observability.py` | 持久化 scheduler decision event。 |
| `generic-maximized-parallel-materialization-mvp-rollout.md` | MVP rollout | `planned` | N/A | N/A | 依赖 Phase 01-07 验证后执行。 |
| `maximize-safe-workitem-parallelization-followup-plan.md` | follow-up plan | `planned` | 同最大化并行模块 | 同上 | 并入 hardening roadmap。 |
| `parallel-wave-resource-lock-compatibility-plan.md` | wave 与 resource lock 兼容问题 | `partial` | `requirement_planning/core/parallelization_optimizer.py`; `app/services/materialized_dag_scheduler.py`; `app/api/routes.py` | `tests/test_materialized_plan_scheduler.py`; `tests/test_execution_plan_parallelization_diagnostics.py` | 修正资源预测过宽和 UI blocked 状态。 |
| `workitem-unlimited-task-execution-concurrency-plan.md` | WorkItem 任务并发上限 | `superseded` | `app/services/materialized_dag_scheduler.py`; runtime limits / capacity in services | `tests/test_materialized_plan_scheduler.py`; `tests/test_api_tasks.py` | 以 resource-aware scheduler 和 capacity 策略为准。 |

## Human Gate / Execution / Integration 专项

| 文档 | 主题 | 状态 | 代码入口 | 测试入口 | 下一步 |
| --- | --- | --- | --- | --- | --- |
| `unified-human-gate-policy.md` | 统一 Human Gate 策略 | `partial` | `app/work_item_human_gate_config.py`; `requirement_planning/core/human_gate_policy.py`; `app/api/routes.py`; `app/temporal_app/workflows.py` | `tests/test_work_item_human_gate_config.py`; `tests/test_requirement_planning_human_gate_policy.py`; `tests/test_temporal_activities.py` | 产品化展示自动/人工决策来源。 |
| `bulk-start-created-tasks-execution-run-plan.md` | 批量启动 created tasks / execution run | `partial` | `app/api/routes.py`; `app/services/materialized_dag_scheduler.py`; `app/services/execution_run_continuation.py` | `tests/test_api_tasks.py`; `tests/test_materialized_plan_scheduler.py` | 合并到 Execution Run 一等控制面。 |
| `per-wave-batch-patchset-auto-integration-plan.md` | 每个 wave/batch 后自动集成 PatchSet | `partial` | `WorkItemPlanExecutionWorkflow`; `IntegrationArbiterWorkflow`; `app/temporal_app/activities.py` | `tests/test_worker_runtime.py`; `tests/test_temporal_activities.py`; `tests/test_patch_queue_service.py` | 真实 git target、target head 注入和恢复继续验证。 |

## 历史、被替代或一次性分析文档

| 文档 | 主题 | 状态 | 代码入口 | 测试入口 | 下一步 |
| --- | --- | --- | --- | --- | --- |
| `docs-tasks-requirement-planning-phase-0-ancient-pine.md` | 早期 requirement planning phase 0 快照 | `historical-snapshot` | N/A | N/A | 仅作背景。 |
| `effervescent-mixing-gray.md` | 一次性阶段记录 / 草稿 | `historical-snapshot` | N/A | N/A | 如无引用可后续归档。 |
| `modular-napping-lemur.md` | 一次性阶段记录 / 草稿 | `historical-snapshot` | N/A | N/A | 如无引用可后续归档。 |
| `requirement-analysis-agent-isolation-design.md` | requirement analysis agent isolation 设计 | `partial` | `requirement_planning/agents`; `requirement_planning/adapters/claude_cli` | `tests/test_requirement_planning_agents.py`; `tests/test_requirement_planning_claude_cli.py` | 与真实 agent execution loop 对齐。 |

## 维护规则

1. 新增 `DOCS/tasks/*.md` 时必须在本矩阵补一行。
2. 状态从 `planned` 变为 `partial` 或 `implemented` 时，必须填入代码入口和测试入口。
3. 如果一篇文档被后续实现替代，优先标 `superseded`，并在文档开头加状态提示。
4. 历史事故分析或一次性问题定位标 `historical-snapshot`，不要作为当前实现承诺。
5. 当前系统事实以代码、测试、根 README 和 `DOCS/current-architecture-overview.md` 为准；旧路线图只作背景。

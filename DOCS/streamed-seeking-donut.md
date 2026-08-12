# Context

任务规划已经能为 materialized WorkItem 生成 `affectedPaths`、`ownedPaths`、`readOnlyPaths`、`integrationOnlyPaths` 和 `mustNotModify`，并用其中的 owned paths 申请资源锁；但图执行仍直接使用工作流 YAML 中固定的 `app/**`、`src/**`、`tests/**`、`DOCS/**`。因此 `frontend/**`、`web/**`、`packages/**` 等其他正常仓库目录无法通过实现节点的路径检查。目标是把静态工作流路径改为“最大安全边界”，在每次 materialized task 执行前从已持久化的 work package 计算最小有效范围，并在启动 Agent 前完成覆盖校验；工作流定义本身、Temporal 确定性、锁、人审门、Spec Freeze 和 Patch Queue 语义保持不变。

# Implementation plan

## 1. 建立统一、纯函数化的执行路径策略

在 `app/workflows/isolation.py` 中复用 `normalize_repo_path()`、`normalize_declared_paths()` 和现有 exact/subtree 语义，增加一组可同时被活动、编译器和节点使用的 execution-scope helper：

- 正向范围优先取 `owned_paths`，为空时才回退到 `affected_paths`。
- 负向范围合并 `read_only_paths`、`integration_only_paths` 以及其中可识别为仓库路径的 `must_not_modify`；`mustNotModify` 中诸如“approved endpoint names”之类的自然语言约束继续保留给 Spec Freeze，但不误当文件路径。
- 支持 exact path 和 `dir/**`；正向 exact path 被负向覆盖时移除，正向 subtree 与较窄负向 subtree 相交时保留 allow 并生成 deny。
- 拒绝绝对路径、盘符、URL、`..`、`.git/**`、`.task-manager/**`、仓库根级 `**/*` 任务范围，以及最终为空的可写范围。
- 增加明确的 pattern containment 检查，区分“相交”和“完全包含”；所有有效正向路径必须落在工作流静态 `filesystem.write` 最大边界内。
- 返回 JSON-compatible 的 `execution_scope`（source、write allow、write deny、read/review scope），使用稳定的 `Task execution scope preflight failed: ...` 错误前缀。
- 让 `resource_locks_for_isolation_plan()` 优先使用同一份有效正向 write scope，确保“能写的路径”和“被锁的路径”一致，负向路径不申请写锁；现有 capability/resource locks 保持叠加。

## 2. 将开发工作流的静态路径改为安全上限，同时保留非 materialized 回退

更新 `app/workflows/defaults/development_implementation_v1.yaml`：

- `filesystem.read` / `filesystem.write` 使用受保护路径检查约束下的仓库级最大边界 `**/*`，使任意正常项目目录可被 work package 选择。
- `implement_in_worktree.allowed_paths` 继续保留当前 `app/src/tests/DOCS` 作为**没有 materialized execution scope 时的回退范围**；有 materialized scope 时由运行时最小范围替代，而不是与该回退白名单求交。
- review 也保留现有 include paths 作为非 materialized 回退；materialized 执行时改用运行时 review scope。
- 不改变 Agent backend、worktree、verify、review、PatchSet、命令权限和超时配置。

在 `app/workflows/validator.py` 增加静态最大边界验证：

- 允许且仅特殊处理 `**/*` 作为静态最大边界，仍拒绝其他不受支持的通配符、遍历和受保护目录。
- 验证节点的静态 fallback `allowed_paths` 完全包含于 workflow `filesystem.write`。
- 保留现有 filesystem/command/LLM/network/isolation 校验和原有错误行为。

## 3. 在 Activity 边界做启动前预检并对齐锁

在 `app/temporal_app/activities.py` 中抽取复用 helper，以“materialized hints + 当前 hash-pinned workflow definition”计算 scope：

- `plan_task_execution()` 在返回计划和获取资源锁之前，为每个含写实现节点的 pipeline step（或 single workflow）加载已持久化定义、解析节点配置、计算并验证 execution scope；将每步 scope 和合并后的 task scope 放入 activity 结果及 `task_isolation`，再据此生成锁。
- 缺失/非法/超出最大边界的 materialized scope 在此处直接失败，因此不会获取锁、创建 worktree 或调用 Agent。
- `_run_task_graph_for_workflow_run()` 根据该 workflow run 的 id/version/hash 再计算一次相同 scope并传入图运行，防止定义或恢复路径绕过预检。
- `resume_task_graph_after_human_gate()` 已复用 `_run_task_graph_for_workflow_run()`，因此恢复时自然重新校验，无需在 `app/temporal_app/workflows.py` 中加入数据库或文件操作。
- 非 materialized task 不创建 execution scope，继续使用节点现有静态 fallback 范围。

## 4. 通过独立 runtime context 传递范围，不修改持久化工作流

扩展 `app/graph/task_graph.py` 的 `build_task_graph()` / `run_task_graph()` 和 `app/workflows/compiler.py` 的 `compile_workflow()`，增加可选 `runtime_context`：

- 始终先验证原始静态 `WorkflowDefinition`，不动态修改 model、YAML、版本或 SHA。
- runtime 中分别保留 `workflow_permissions`（静态最大边界）、现有 `permissions` 和规范化的 `execution_scope`。
- 真实图 runner 从 activity 接收 runtime context；模拟 runner 保持无副作用，但调用签名兼容。
- 不把执行范围塞入 `TaskGraphState`，避免它成为工作流 artifact/state 的隐式持久化字段。

## 5. 在 Agent 调用前后实施最小权限

在 `app/platform_nodes/builtins/agent.py` 和 `generic.py` 中统一执行：

- `agent_implement_in_worktree()` 在预算检查、backend 构建和 `_generate_extractable_patch()` 之前解析有效范围；materialized task 必须有合法 execution scope，非 materialized task 使用 `config.allowed_paths` 回退。
- materialized scope 必须被静态 workflow write maximum 覆盖；预检失败时 backend 调用次数为零。
- `_build_patch_prompt()` 展示有效 allow/deny，而不是仓库级 `**/*`，减少 Agent 尝试越界文件。
- patch 返回后，每个 touched file 仍需通过有效 allow、deny、静态 maximum、`_resolve_project_path()` 和 `.git/.task-manager` 保护；先验证全部文件，再写任何文件，维持原子式“全通过才应用”。
- `_ensure_write_allowed()` 支持 runtime deny-first 检查，使其他通用写节点也不能绕过 materialized scope。
- `agent_review()` / `_read_review_files()` 在 materialized task 中使用 runtime review scope并排除 deny；非 materialized task继续使用 YAML 的 include paths。
- implementation/review artifacts 记录有效范围及来源，便于任务详情诊断，但不包含文件内容以外的新敏感数据。

## 6. 保证内置工作流刷新后现有失败任务可重试

本项目会用同一 id/version 刷新 builtin YAML（`TaskRepository.ensure_builtin_workflow_definitions()`），而失败任务的 `task_pipeline_steps.workflow_sha256` 仍可能固定为旧 SHA。为避免本次任务修好后重试立即遭遇 hash mismatch：

- 在 `app/db/repository.py` 的 `reset_materialized_work_item_task_for_retry()` 中，仅对准备重试的 terminal materialized task，刷新其引用的**同 id/version 且仍为 builtin**的 pipeline-step SHA 到当前 definition SHA；历史 `workflow_runs` 不改写。
- 把刷新结果写入已有 `TASK_RETRY_REQUESTED` 事件 payload，保持行为可审计。
- 非 builtin、自定义工作流或版本不存在时继续保持原冲突/失败语义，不静默改绑。

## 7. 增加聚焦回归测试

- `tests/test_workflow_yaml.py`：更新后的 builtin workflow 可验证；`**/*` 仅作为静态 maximum；fallback paths 必须被 maximum 覆盖；遍历、受保护路径和非法 wildcard 被拒绝。
- `tests/test_temporal_activities.py`：任意目录（如 `frontend/**`、`packages/foo/**`）成功预检；owned 优先于 affected；read-only/integration-only/path-like must-not-modify 正确减除；锁只覆盖有效 write scope；空范围、root-wide、越界和非法路径在锁/graph 前失败；原 capability locks、human gate 元数据不变。
- `tests/test_agent_nodes.py`：frontend patch 成功；deny 或未声明路径在写文件前失败；preflight 失败不构建/调用 backend；prompt 和 review 使用有效范围；`.git`、`.task-manager`、遍历和仓库逃逸继续被拒绝。
- `tests/test_repository.py` 及必要的 retry API 测试：builtin 同版本 SHA 刷新后，failed materialized task retry 更新 pipeline-step SHA，但历史 run 和自定义 workflow 不被改写。
- 保留并运行现有 resource-lock、graph resume、Patch Queue 和 worker runtime 测试，确认没有改变 Temporal retry、锁释放或 human-gate 流程。

# Verification

1. 聚焦测试：
   - `python -m pytest -q tests/test_workflow_yaml.py tests/test_agent_nodes.py tests/test_temporal_activities.py tests/test_repository.py`
2. 相关边界测试：
   - `python -m pytest -q tests/test_repository_resource_locks.py tests/test_graph_stub.py tests/test_worker_runtime.py tests/test_api_tasks.py`
3. 项目验证门：
   - `python -m pytest -q`
   - `python -m ruff check app tests requirement_planning scripts`
   - `python -m compileall app tests requirement_planning`
   - `python scripts/smoke_check.py --expect degraded`
4. 若本地 Temporal、worker 和 API 已运行，重新同步 builtin definitions 后，对失败任务执行 retry，验证路径预检、锁、worktree、Agent、verify/review 和 PatchSet 流程；若没有 live Temporal，则明确记录未执行该项。
5. 最后检查 `git diff --check` 和 `git status --short`，确保不包含数据库/WAL/SHM、日志、图片或其他既有无关改动；更新 `HANDOFF.md` 记录修改、验证结果与剩余风险。

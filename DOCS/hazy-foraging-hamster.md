# Context

WorkItem Plan 生成目前把通用 `agent_backend_timeout_seconds` 同时用于 complexity judge、Plan generator 和 invalid-output repair；每次 repair 又会获得一份新 timeout，异步 service 也没有独立的 whole-job deadline。因此，一个配置为数分钟的请求可能在多个 role/retry 上累计运行，并且 `asyncio.to_thread` 超时后仍可能继续执行、写入 Plan 或覆盖任务状态。Phase 2 的目标是在不改变 Phase 3 fallback/业务状态语义的前提下，引入 WorkItem-planning 专用配置、单一共享预算和可协作取消，使正常 Claude CLI 路径的总耗时被 `total timeout + terminate/kill/pipe-drain grace + 小量调度容差` 约束，并确保迟到结果不能落库。

## Recommended implementation

### 1. 增加 WorkItem planning 专用 runtime limits

- 在 `app/platform_nodes/runtime_limits.py` 增加嵌套的 `WorkItemPlanningRuntimeLimits`，默认值采用文档建议：total 240s、complexity 45s、generator 150s、repair 45s、terminate/kill/pipe-drain 5/5/3s、最多 1 次 invalid-output repair。
- 使用 Pydantic 校验所有秒数/次数范围，并校验三个 role/repair timeout 均不大于 total timeout；把该模型加入 `RuntimeLimitsConfig`，从而让旧 YAML 缺少该段时自动获得安全默认值。
- 保留现有 `agent_backend_timeout_seconds` 及其所有非 WorkItem 消费者不变；更新默认 YAML 和仓库根 `runtime_limits.yaml` 时先重新读取并只增补 `work_item_planning`，不覆盖已有用户配置。
- 在 `app/api/schemas.py` 增加对应嵌套 API model/validator，使 GET/PUT round-trip 新配置且在请求边界拒绝 role timeout 大于 total；复用 `app/api/routes_legacy.py` 当前 model-driven merge，确保旧/部分 payload 不会删除现有嵌套配置。
- 在 `app/static/ui/index.html` 与 `app/static/ui/app.js` 增加 total、两个 role、repair、三个 cleanup grace 和 repair-count 控件；`renderRuntimeLimits`/`saveRuntimeLimits` 读写同一个嵌套对象，并明确提示通用 backend timeout 不再控制 WorkItem planning。

### 2. 建立单一、可取消的 execution budget，同时保持 runtime protocol 兼容

- 在 `requirement_planning/agents/runtime.py` 增加 `PlanningExecutionBudget`：持有绝对 `time.monotonic()` deadline、线程安全取消信号/原因，并提供 `remaining_seconds()`、`timeout_for(requested)`、deadline/cancellation 检查方法。
- 增加可明确区分 whole-job deadline 与显式取消的技术异常（继承现有 planning error 层级），并从 `requirement_planning/agents/__init__.py` 导出。
- 将可选 budget 作为现有 role input dataclass 的末尾默认字段传递；不改变 `PlanningAgentRuntime` 的单参数方法签名，因此 `MockAgentRuntime`、`RuleOnlyAgentRuntime`、测试内联 runtime 和外部结构化实现继续兼容。
- 在 `requirement_planning/agents/planner.py::plan_work_item_with_runtime` 把同一 budget 对象放入 complexity 和 Plan role input，并在 role 前后、validation 前检查预算。普通 role 错误仍按现有规则 fallback；whole-job exhaustion/cancellation 必须单独重抛，不能被解释成普通 agent fallback，也不能继续启动下一 role。进度事件携带 stage 和 remaining budget。

### 3. 按 role/repair 计算每次 Claude CLI attempt 的有效 timeout

- 扩展 `requirement_planning/adapters/claude_cli/config.py::ClaudeCliAgentConfig`，支持 complexity、Plan generator、invalid-output repair timeout 及 `max_invalid_output_repairs`；保留原 `timeout_seconds`/`max_retries` 作为旧调用与其他 role 的兼容默认。
- 在 `requirement_planning/adapters/claude_cli/runtime.py::_invoke_role`：
  - 首次调用按 role 选择 timeout，repair 使用专用短 timeout；
  - 每个逻辑 attempt 前重新读取共享 budget，有效 timeout 为 `min(role timeout, remaining budget)`；预算为零/已取消时不调用 runner；
  - 同一个 budget 跨 complexity、generator 和 repair 复用，绝不重置；trace 文本记录 role attempt、有效 timeout 和 consumed/remaining；
  - 只对 `PlanningAgentParseError` 和 `PlanningAgentSchemaValidationError` repair；execution timeout、unavailable、termination failure、nonzero exit、显式取消以及 converter/domain 错误均直接退出，不 repair。
- 调整 `requirement_planning/adapters/claude_cli/output_parser.py`：空文本/非法 JSON 统一为 parse error，合法 JSON 但顶层或 schema 形状错误统一为 schema-validation error。runner 对零退出的空 stdout 交给 parser 分类，确保其可按“parse-invalid”且仅在剩余预算允许时 repair。

### 4. 让 Phase 1 runner 同时观察 attempt deadline 与 whole-job cancellation

- 扩展 `requirement_planning/adapters/claude_cli/runner.py::run_claude_cli` 的可选参数以接收共享 budget；不另写 subprocess 路径，继续复用 `spawn_owned_process`、`OwnedProcess.request_termination/force_kill/tree_has_exited` 和现有 pipe worker。
- 在每个 executable candidate 启动前再次检查 budget；等待进程时同时观察本 attempt 的有效 deadline、whole-job deadline 和取消信号。任一截止触发后仍严格执行现有 terminate → kill → bounded pipe drain 流程；cleanup/termination timeout 的错误优先于最初的 deadline/cancellation 原因。
- 保留 logical role / candidate / physical attempt 编号。`AgentRunAttemptEvidence` 填入 candidate 启动时的 whole-job remaining、实际有效 timeout/deadline和对应 outcome/timeout phase；有 budget 时移除 `whole_job_budget_not_available` limitation，旧调用仍保留该 limitation。

### 5. 在 repository 中防止 deadline 后的迟到写入

- 在 `app/db/repository.py::generate_work_item_plan` 接收可选 budget：service 传入时按对象身份复用；正常 agent-backed 直接调用未传入时，从新 WorkItem limits 创建一次；明确注入的 runtime 继续被尊重；`generate_rule_only_work_item_plan` 保持现有行为。
- `_default_work_item_planning_runtime` 将嵌套 limits 映射到 Claude config，通用 600s 不再进入 WorkItem role。
- 将 budget 继续传给 `_generate_work_item_plan`/`plan_work_item_with_runtime`，在 context/planning/validation/persistence 边界检查；attempt metadata 记录 wall-clock deadline、total timeout 和原状态信息，monotonic deadline 只在进程内用于执行。
- 将 attempt 成功/失败更新改成 compare-and-set：只允许 `status='running'` 的行转换。Plan、step、trace、approval 插入与 success CAS 保持在同一个事务中；若 CAS 丢失则抛出专用冲突并回滚全部新 Plan side effects。failure 仅在 failure CAS 成功时恢复原 WorkItem 状态。
- 增加按 `generation_job_id` 的幂等失败终结方法，供 service timeout/cancellation 使用；继续使用公开的 `failed` attempt 状态并在 `error_json` 写结构化 code/stage/reason，避免提前引入 Phase 3 的新业务 outcome/status。
- 增加启动恢复方法：API 启动时在事务中把前一进程遗留的 `running` generation attempts 标为结构化的 interrupted/failed，并仅在安全 CAS 条件下恢复仍为 `planning` 的 WorkItem。复用已有 `metadata_json` 的 previous status/plan，无需 schema migration；在 `app/main.py::create_app` 初始化后调用一次，避免服务重启后永久卡在 running。

### 6. 为异步 service 增加 watchdog、可观测进度和单一终态

- 扩展 `app/services/work_item_plan_generation.py` 的 job context，使 service 在 `start_job` 时创建唯一 budget，并将其传给 route runner；job 跟踪 current stage、deadline、elapsed/remaining 及 worker task。
- route `app/api/routes_legacy.py::start_project_work_item_plan_generation_job` 从 runtime limits 传入 total/cleanup 配置，runner 把 context budget传给 repository，并提供按 job ID 的 durable abort finalizer。
- `_run_job` 保留 `asyncio.to_thread` worker，但 watchdog 到期或 service task 被取消时只把它视为“发出共享 cooperative cancellation”的入口：先 signal budget，再最多等待 terminate + kill + pipe-drain grace，随后幂等终结 durable attempt。
- 增加一个 compare-and-set 风格的内存 job terminal helper，只有第一次终态可设置 `result/error` 和发出 `plan_completed`/`job_failed`；terminal 后忽略 progress 与迟到 worker 结果。SSE 事件名称与现有客户端保持兼容，timeout/cancel 通过 `job_failed.data.code`（如 `total_deadline_exceeded`）表达。
- heartbeat 同时报告 current stage、elapsed_seconds、remaining_seconds/deadline；清理 heartbeat/active-work-item 映射时保持幂等。

## Critical files

- 配置/API/UI：`app/platform_nodes/runtime_limits.py`, `runtime_limits.yaml`, `app/api/schemas.py`, `app/api/routes_legacy.py`, `app/static/ui/index.html`, `app/static/ui/app.js`
- Budget/planner：`requirement_planning/agents/runtime.py`, `requirement_planning/agents/__init__.py`, `requirement_planning/agents/planner.py`
- Claude CLI：`requirement_planning/adapters/claude_cli/config.py`, `runtime.py`, `runner.py`, `output_parser.py`（复用 `process_control.py`）
- 持久化/service：`app/db/repository.py`, `app/services/work_item_plan_generation.py`, `app/main.py`
- 主要测试：`tests/test_requirement_planning_claude_cli.py`, `tests/test_claude_cli_runner_phase1.py`, `tests/test_requirement_planning_agents.py`, `tests/test_repository.py`, `tests/test_api_tasks.py`，并新增聚焦 race/watchdog 的 `tests/test_work_item_plan_generation_service.py`

## Verification

1. 配置/API：测试旧 YAML 缺少新段时采用默认值、新段 round-trip、role > total 被拒绝、部分 PUT 保留未提交字段、generic timeout 的其他消费者不变。
2. Runtime/runner：使用 fake CLI 与 `tests/helpers/claude_cli_blocking_fixture.py` 验证 role timeout、repair timeout、剩余预算 clamp、预算耗尽不启动下一 logical/candidate attempt、仅 parse/schema repair、timeout/unavailable/cleanup/converter 错误不 retry，以及 trace 的 attempt/budget evidence。
3. Planner/repository：验证同一 budget 对象贯穿调用链，exhaustion 不进入下一 role/validation/persistence；验证 success/failure CAS、service abort 与迟到 success 竞争、重复 finalization 幂等且不会残留 Plan/step/trace；验证 startup recovery 清理 stale running attempt。
4. Service/API：用 `threading.Event`/`asyncio.Event` 控制 worker，不依赖脆弱 sleep；验证 heartbeat stage/remaining、deadline cooperative cancel、cleanup allowance、单一 terminal SSE、late result 不覆盖 timeout。
5. 运行一个真实 blocking subprocess wall-clock 测试，断言总耗时不超过 `total + terminate grace + kill grace + pipe-drain grace + 明确的小容差`，并确认子进程树/管道按 Phase 1 规则收敛。
6. 执行 targeted suite：`python -m pytest -q tests/test_requirement_planning_claude_cli.py tests/test_claude_cli_runner_phase1.py tests/test_requirement_planning_agents.py tests/test_repository.py tests/test_api_tasks.py tests/test_work_item_plan_generation_service.py`。
7. 执行全量检查：`python -m ruff check app tests requirement_planning scripts` 与 `python -m pytest -q`。
8. 用 disposable SQLite 和临时 runtime-limits 文件启动真实 API/UI，通过 Playwright/Chrome DevTools 检查 `/ui` 新控件加载、保存到临时配置、无 console/API 错误；不触碰持久化 `task_manager.db`。如进行完整运行路径，日志保存到 `.claude/run-logs/`。

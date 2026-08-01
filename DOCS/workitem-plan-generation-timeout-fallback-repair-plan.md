# WorkItem Plan 生成超时与低质量 Fallback 修复方案

## 1. 背景

WorkItem `451980e1-1111-48b2-9347-f8986af266a5` 的 Plan 生成暴露了当前规划链路中的几个关联问题：

- Claude CLI 在 `complexity_judge` 阶段没有返回有效结果；
- 配置的 600 秒超时实际耗时约 630 秒，历史上的 300 秒超时甚至实际耗时约 650 秒；
- `complexity_judge` 失败后，`plan_generator` 没有执行；
- 系统自动生成并持久化了一个只有单条泛化步骤的 `rule_only` fallback Plan；
- fallback Plan 通过结构校验后，生成 attempt 被标记为 `succeeded`，WorkItem 被推进到 `awaiting_approval`；
- fallback Plan 没有编译出 execution plan，但 UI 仍容易让用户认为“真正的 Plan 已生成”。

本方案目标不是单纯增加超时时间，而是同时修复：

1. Claude CLI 超时后无法及时、确定性退出的问题；
2. 不同 planning role 共享过长 timeout 的问题；
3. 缺少整个 Plan 生成任务 wall-clock deadline 的问题；
4. Claude 失败后低质量 fallback 被当成成功 Plan 的状态语义问题；
5. 规则复杂度错误地把明显复杂的中文需求判定为 `XS / 0` 的问题；
6. UI 没有清晰区分 Claude Plan、rule-only fallback 和 executable plan 的问题。

## 2. 已确认的故障事实

### 2.1 最新生成尝试

当前 Plan：

- WorkItem ID：`451980e1-1111-48b2-9347-f8986af266a5`
- Plan ID：`931f9bc5-700c-423b-b3a2-e189f8ffd0d5`
- Plan version：`2`
- 生成 attempt：`ca40b7d8-7add-47b6-85f4-78fc9b9b4bbb`
- 开始时间：`2026-08-01T23:22:47+08:00`
- 完成时间：`2026-08-01T23:33:17+08:00`
- 外层耗时：约 `630` 秒
- 外层状态：`succeeded`

对应 Claude trace：

- Role：`complexity_judge`
- 命令：`claude -p --input-format text --output-format json`
- 配置 timeout：`600` 秒
- 实际 trace duration：`630328 ms`
- 错误：`Claude CLI timed out after 600 seconds`
- Exit code：`NULL`
- Parse/schema status：`failed / failed`
- Claude output：不存在
- Fallback：`rule_only`

### 2.2 持久化 Plan

Plan metadata 明确表明它不是 Claude 生成结果：

```text
provider: rule_only
plan_source: rule_only
fallback_used: rule_only
fallback_stage: complexity_judge
fallback_reason_code: agent_timeout
fallback_reason_summary: Claude CLI timed out after 600 seconds
original_agent_provider: ClaudeCliAgentRuntime
original_agent_status: failed
```

规则复杂度结果：

```text
size: XS
score: 0
strategy: direct_task
```

唯一 Plan step：

```text
标题：完成需求
描述：创建一个3D版贪吃蛇游戏1
预期输出：已实现并验证需求结果。
验收标准：已实现并验证请求的需求。
```

该 Plan 满足基础领域 schema，因此 `validation = ok`，但没有编译出 execution plan：

```text
executionPlan: null
```

### 2.3 历史尝试

Plan v1 的情况基本相同：

- 配置 timeout：`300` 秒；
- 实际 trace duration：约 `650328 ms`；
- 命令包含 `--permission-mode plan`；
- 同样在 `complexity_judge` 超时；
- 同样没有 Claude output；
- 同样持久化为 `rule_only` fallback。

由此可见：

- 去掉 `--permission-mode plan` 是合理的模式修正，但没有单独解决 CLI 卡住问题；
- 把有效 timeout 从 300 秒提高到 600 秒，只是延长等待上限，没有修复规划链路；
- 实际 wall-clock duration 明显可能超过 timeout 配置值，必须单独处理子进程终止和清理。

## 3. 当前代码路径与根因

### 3.1 WorkItem planning runtime 的 timeout 来源

`requirement_planning/adapters/claude_cli/config.py` 中适配器默认值仍是 300 秒：

```python
timeout_seconds: int = 300
```

但 WorkItem 正常生成路径通过 `app/db/repository.py` 读取 runtime limits：

```python
def _default_work_item_planning_runtime(self) -> PlanningAgentRuntime:
    limits = resolve_runtime_limits(self.settings)
    return ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            timeout_seconds=limits.agent_backend_timeout_seconds
        )
    )
```

当前 `runtime_limits.yaml` 的 `agent_backend_timeout_seconds` 为 600，因此 WorkItem planning 的实际单次 CLI timeout 是 600 秒。

问题在于，该配置本来是通用 agent backend timeout，却被原样用于轻量级 `complexity_judge`。

### 3.2 Role 串行执行与提前 fallback

`requirement_planning/agents/planner.py` 中 WorkItem planning 的关键顺序是：

```text
rule analysis
  -> complexity_judge
  -> plan_generator
  -> normalize/validate
  -> persist
```

`complexity_judge` 抛出 `PlanningAgentTimeoutError` 后，当前函数直接返回 `_work_item_rule_fallback(...)`，并记录：

```text
fallback_stage = complexity_judge
fallback_reason_code = agent_timeout
```

因此 `plan_generator` 不会执行。

### 3.3 CLI timeout 终止不确定

`requirement_planning/adapters/claude_cli/runner.py` 当前使用：

```python
subprocess.run(
    ...,
    capture_output=True,
    timeout=timeout_seconds,
)
```

这种实现不能提供足够的进程生命周期控制。Windows 上通过 `claude.cmd` 启动时，可能存在包装进程、Node 子进程以及 stdout/stderr pipe 的多层关系。仅依赖 `subprocess.run(timeout=...)` 无法证明整个子进程树会在 timeout 后立即退出。

历史记录中 timeout 与实际耗时差异很大，说明需要增加进程终止阶段的细粒度观测，并实现有上限的进程树终止。进程树问题是当前最强假设，但在加入 instrumentation 前，不应把多出的全部时间武断归因于某一个操作系统行为。

### 3.4 没有 whole-job deadline

`app/services/work_item_plan_generation.py` 使用 `asyncio.to_thread(...)` 等待整个 repository 调用完成，并通过 heartbeat 报告仍在运行。

当前没有独立的 Plan-generation 总预算，因此：

- 每个 role 可以分别消耗完整 timeout；
- invalid output repair 可以再次获得完整 timeout；
- complexity 和 plan generation 串行累积；
- 外层服务无法在总预算耗尽时主动取消底层 CLI 进程。

### 3.5 Fallback 状态语义不正确

当前链路把两个不同概念混在了一起：

1. Plan 对象结构有效；
2. Claude 成功生成了有意义的 Plan。

rule-only fallback 通过 `validate_plan(...)` 后会被正常持久化，generation attempt 标记为 `succeeded`，WorkItem 进入 `awaiting_approval`。

因此用户看到的是“Plan 已生成”，但实际只是结构有效的降级对象。

## 4. 修复目标与原则

### 4.1 目标

修复后应满足：

1. timeout 后 CLI 及其子进程树在短时间内确定性退出；
2. `complexity_judge` 不得占用数百秒；
3. 整个 Plan generation 有统一总预算；
4. retry 只能消耗剩余预算，不能为每次尝试重置完整预算；
5. Claude 失败与 fallback 持久化必须具有独立状态；
6. 低质量 fallback 不得自动进入普通审批流程；
7. UI 必须显示 Plan 来源、agent 状态、fallback 原因和 execution plan 状态；
8. 中文短需求不能仅因文本短就默认归类为 `XS`；
9. 所有状态转换都必须可审计且兼容已有 Plan 数据。

### 4.2 原则

- 不再通过简单增大 timeout 解决稳定性问题；
- timeout 必须分层：role timeout、attempt timeout、whole-job deadline；
- fallback 可以保存，但不能伪装成 Claude 成功；
- schema validation 与 semantic quality gate 必须分离；
- 修复不能破坏显式传入测试 runtime 或 rule-only 专用路径；
- 先建立真实 CLI 集成测试和观测，再调整默认时间参数。

## 5. 分阶段实施方案

## Phase 0：补齐观测与真实复现

### 5.1 扩展 CLI trace

修改：

- `requirement_planning/adapters/claude_cli/runner.py`
- `requirement_planning/adapters/claude_cli/runtime.py`
- 必要时扩展 `requirement_planning/agents/runtime.py` 的 `AgentRunTrace`
- `app/db/repository.py` 的 trace persistence/mapping

为每次 CLI attempt 记录：

- resolved executable；
- argv；
- process ID；
- process group/job identifier；
- configured timeout；
- attempt deadline；
- whole-job remaining budget；
- process started timestamp；
- first stdout/stderr activity timestamp；
- timeout fired timestamp；
- graceful terminate started/finished timestamp；
- force kill started/finished timestamp；
- pipe drain started/finished timestamp；
- process exit code；
- timeout phase；
- total duration；
- stdout/stderr bounded summary。

新增明确事件：

```text
cli_started
cli_timeout_fired
cli_terminate_started
cli_terminate_completed
cli_force_kill_started
cli_force_kill_completed
cli_pipe_drain_completed
cli_completed
```

### 5.2 增加 CLI 自检

增加一个内部诊断入口或脚本，运行最小结构化 prompt：

```text
只返回满足指定 schema 的复杂度判断 JSON，不读取仓库，不调用工具。
```

应输出：

- CLI 是否可启动；
- CLI 版本；
- 是否能在短 timeout 内返回；
- stdout 是否为预期 JSON wrapper；
- 是否存在认证、插件、MCP、hook、配置加载或会话初始化卡住；
- 超时时能否在终止宽限期内完全退出。

该检查必须使用临时目录和非持久数据库，不修改用户 WorkItem。

### 5.3 真实复现测试

新增 opt-in integration test：

- 通过环境变量显式启用，例如 `RUN_REAL_CLAUDE_CLI_TESTS=1`；
- 使用 10–30 秒测试 timeout；
- 验证正常 JSON 返回；
- 验证故意阻塞时实际 wall time 不超过 `timeout + termination_grace + tolerance`；
- Windows 环境额外验证不存在遗留 `claude.cmd`/Node 子进程。

Phase 0 验收标准：能够明确区分“模型/API 未返回”“CLI wrapper 未退出”“子进程未退出”“pipe drain 阻塞”和“输出解析失败”。

## Phase 1：重写可取消的 CLI runner

### 5.4 从 `subprocess.run` 改为受控 `Popen`

修改 `requirement_planning/adapters/claude_cli/runner.py`：

- 使用 `subprocess.Popen` 管理生命周期；
- 显式写入 stdin 并关闭；
- 并发、安全地消费 stdout/stderr，防止 pipe buffer 阻塞；
- 使用 monotonic deadline；
- 到期后进入 bounded termination sequence；
- 无论退出路径如何都关闭句柄并回收进程。

建议抽象：

```python
@dataclass(frozen=True)
class ClaudeCliTimeoutPolicy:
    execution_timeout_seconds: float
    terminate_grace_seconds: float
    kill_grace_seconds: float
    pipe_drain_grace_seconds: float
```

### 5.5 Windows 进程树终止

Windows 实现优先使用可验证的进程树机制：

1. 启动时创建新进程组；
2. 条件允许时使用 Windows Job Object，并配置父进程关闭时终止全部成员；
3. timeout 后先尝试受控终止；
4. 超过短宽限期后强制终止整个 Job/process tree；
5. pipe drain 必须也有独立上限；
6. 不允许因子进程持有 stdout/stderr handle 而无限等待。

如果首版不引入 Job Object，可暂时封装 Windows tree-kill 实现，但必须：

- 不影响其他 Claude CLI 进程；
- 只能终止本次调用创建的进程树；
- 记录终止对象和结果；
- 有自动化测试证明不会误杀无关进程。

### 5.6 统一异常类型

区分：

- `PlanningAgentExecutionTimeoutError`：模型/CLI 执行达到 role deadline；
- `PlanningAgentTerminationTimeoutError`：执行 timeout 后进程树未在清理预算内退出；
- `PlanningAgentUnavailableError`：CLI 不存在或无法启动；
- `PlanningAgentParseError`：stdout 不是可解析 JSON；
- `PlanningAgentSchemaValidationError`：JSON 不满足 schema；
- `PlanningAgentError`：其他非零退出或执行错误。

如不希望扩大公开异常层级，至少在 trace/error metadata 中保存 `timeout_phase` 和 `termination_status`。

Phase 1 验收标准：任何 timeout 的实际返回时间应被限制在：

```text
execution timeout
+ terminate grace
+ kill grace
+ pipe drain grace
+ 小量调度容差
```

不得再出现配置 300 秒、实际约 650 秒的情况。

## Phase 2：引入分 role timeout 与 whole-job deadline

### 5.7 配置结构

不要继续仅使用单一 `agent_backend_timeout_seconds` 控制全部 planning role。建议在 `runtime_limits.yaml` 中增加：

```yaml
version: 1
agent_backend_timeout_seconds: 600
work_item_planning:
  total_timeout_seconds: 240
  complexity_judge_timeout_seconds: 45
  plan_generator_timeout_seconds: 150
  invalid_output_repair_timeout_seconds: 45
  termination_grace_seconds: 5
  kill_grace_seconds: 5
  pipe_drain_grace_seconds: 3
  max_invalid_output_repairs: 1
```

兼容规则：

- 新字段缺失时生成安全默认值；
- 旧的 `agent_backend_timeout_seconds` 继续供其他 backend/activity 使用；
- WorkItem planning 不再直接把通用 600 秒值用于所有 role；
- 配置校验保证各 role timeout 不大于 total timeout；
- 配置 API/UI 可以继续读取和编辑新增字段。

初始建议值需要通过 Phase 0 的真实 CLI 数据校准，不能只依赖单元测试。

### 5.8 Deadline 传播

新增 planning execution budget，例如：

```python
@dataclass
class PlanningExecutionBudget:
    deadline_monotonic: float

    def remaining_seconds(self) -> float: ...
    def timeout_for(self, requested_seconds: float) -> float: ...
```

从以下路径传播：

```text
WorkItemPlanGenerationService
  -> Repository.generate_work_item_plan
  -> plan_work_item_with_runtime
  -> ClaudeCliAgentRuntime role methods
  -> run_claude_cli
```

每个 attempt 的有效 timeout：

```text
min(role timeout, whole-job remaining budget)
```

如果剩余预算不足，不启动新的 CLI attempt，直接返回明确的 total-deadline failure。

### 5.9 Retry 预算

当前 invalid output 可进行一次 repair retry。修复后：

- timeout 不自动 retry；
- unavailable/termination failure 不自动 retry；
- 仅 parse/schema invalid output 可以 repair retry；
- repair retry 使用专用较短 timeout；
- repair retry 只能使用 whole-job 剩余预算；
- 首次输出已经消耗大部分预算时，不允许重新获得完整 role timeout；
- trace 明确记录 `attempt=1/2` 和 budget consumed/remaining。

Phase 2 验收标准：不论 role 数量和 retry 次数如何，整个生成操作都不能超过配置的 total timeout 加进程清理宽限期。

## Phase 3：修正 Plan 生成状态与 fallback 语义

### 5.10 增加 generation outcome

建议为 Plan 生成 attempt 增加独立 outcome，而不是只用 `running/succeeded/failed`：

```text
running
succeeded_agent
succeeded_rule_only
degraded_fallback
failed
cancelled
timed_out
```

如果不修改 status 枚举，可保留现有 status，并在 metadata 中新增强类型字段：

```json
{
  "generationOutcome": "degraded_fallback",
  "agentGenerationSucceeded": false,
  "fallbackPersisted": true,
  "fallbackReasonCode": "agent_timeout",
  "fallbackStage": "complexity_judge"
}
```

推荐最终采用显式状态，避免所有调用者继续把 `succeeded` 理解为 Claude 成功。

### 5.11 区分三个验证维度

API 和持久化模型中应区分：

1. `schemaValidation`：领域对象/schema 是否有效；
2. `semanticQuality`：是否满足最小计划质量；
3. `executionPlanCompilation`：是否生成可执行 DAG。

示例：

```json
{
  "schemaValidation": "passed",
  "semanticQuality": "failed",
  "executionPlanCompilation": "not_eligible",
  "agentGeneration": "timed_out"
}
```

### 5.12 Fallback quality gate

新增 `validate_fallback_plan_quality(...)`，至少检查：

- 是否只有一个泛化 step；
- step title 是否为“完成需求”等模板标题；
- acceptance criterion 是否只是重复原需求；
- 是否没有 affected areas；
- 是否没有依赖、风险和具体产物；
- 规则复杂度与需求语义是否明显冲突；
- 是否由 timeout/unavailable 等 agent failure 触发。

建议 outcome：

- 高质量 rule-only Plan：允许保存并进入正常审批；
- 低质量 fallback：允许保存用于诊断，但标记 `degraded_fallback`；
- 不自动进入普通 `awaiting_approval`；
- WorkItem 保持可重试状态，例如 `planning_failed` 或新增 `plan_degraded`；
- UI 提供“重新生成”而不是“批准并物化”。

### 5.13 不丢失 fallback 诊断数据

即便不把 fallback 当成成功，也应持久化：

- rule analysis；
- rule complexity；
- fallback Plan；
- Claude trace；
- failure stage/code；
- configured/actual duration；
- retry eligibility；
- previous plan ID。

这样既不会丢失排障证据，也不会误导下游执行。

Phase 3 验收标准：Claude timeout 后，API/UI 不得把结果表达为普通成功 Plan，且低质量 fallback 不得自动进入可批准、可物化路径。

## Phase 4：改进规则复杂度与 fallback Plan

### 5.14 中文需求复杂度规则

修改 requirement analysis/complexity scoring 相关模块，为以下语义增加最低复杂度或不确定性规则：

- “创建/开发/实现一个应用、系统、平台、游戏”；
- `3D`、渲染、物理、动画、音频、实时交互；
- 新 UI、输入系统、游戏循环、状态管理、资源管理；
- 跨前端、后端、数据库、部署的组合需求；
- 极短但范围很大的中文需求。

“创建一个3D版贪吃蛇游戏”不应因为文本短而得到 `XS / 0`。建议至少满足以下之一：

- size 下限为 `M`；
- 标记 `insufficient_context` 并要求 clarification；
- 规则无法可靠判断时使用保守复杂度，而不是 `XS`。

### 5.15 不确定性优先 clarification

短描述若缺少技术上下文，应生成开放问题，例如：

- 目标平台是 Web、桌面还是移动端？
- 使用现有项目技术栈还是创建新项目？
- 3D 引擎/渲染方案是什么？
- 是否需要关卡、计分、碰撞、音效、菜单和持久化？
- 验证方式和交付产物是什么？

在关键上下文不足时，fallback 应优先输出 clarification，而不是宣称可以直接完成。

### 5.16 改善 rule-only decomposition

即使 Claude 不可用，规则 fallback 也应提供最低限度的可执行分解。对于 3D Snake 示例，至少应覆盖：

1. 检查目标仓库和现有技术栈；
2. 明确运行平台、渲染技术和产品范围；
3. 搭建 3D 场景、相机、光照和基础资源；
4. 实现蛇的移动、转向、增长和碰撞；
5. 实现食物生成、计分、失败与重启流程；
6. 增加 UI、输入和基本可用性；
7. 添加自动化检查与手工运行验证；
8. 编写运行和交付说明。

fallback 仍需明确标记为 rule-only，不能伪装成 agent plan。

Phase 4 验收标准：复杂中文产品需求不会再得到 `XS / 0 + 完成需求` 的单步结果。

## Phase 5：UI/API 清晰展示真实状态

### 5.17 Plan 页面状态卡

修改：

- `app/static/ui/app.js`
- `app/api/schemas.py`
- `app/api/routes_legacy.py`
- repository response mapping

Plan 页面至少展示：

```text
Plan source: Claude CLI / rule_only
Agent generation: succeeded / timed_out / failed
Failure stage: complexity_judge / plan_generator
Failure code: agent_timeout
Configured timeout: 600 s
Actual duration: 630.328 s
Fallback persisted: yes/no
Semantic quality: passed/failed
Execution plan compiled: yes/no
Plan generator invoked: yes/no
```

### 5.18 明确的用户提示

对于当前这类结果，页面顶部应显示强提示：

```text
Claude 规划在 complexity_judge 阶段超时。
当前内容是 rule-only 降级结果，不是 Claude 生成的完整计划，暂不可执行。
```

按钮策略：

- 允许“重新生成 Plan”；
- 允许查看 trace/fallback；
- 低质量 fallback 禁用“批准并物化”；
- 如支持，允许用户选择“仍接受降级 Plan”，但必须是显式确认，并记录审计信息。

### 5.19 避免无意义 execution 404

当 `executionPlan = null` 且没有 materialized execution 时：

- UI 不应自动请求不存在的 execution detail/status；
- 或 API 返回明确的未物化状态，而不是让控制台产生预期内 404；
- 页面应解释 compiler eligibility 与 materialization fallback 的区别。

Phase 5 验收标准：用户无需打开数据库或 trace，也能立即判断当前 Plan 是否为 Claude 生成、是否降级、为什么降级以及是否可执行。

## 6. 数据模型与兼容性建议

### 6.1 Plan metadata

保留现有字段，并补充：

```json
{
  "plan_source": "rule_only",
  "agent_generation_status": "timed_out",
  "generation_outcome": "degraded_fallback",
  "fallback_stage": "complexity_judge",
  "fallback_reason_code": "agent_timeout",
  "configured_timeout_seconds": 45,
  "actual_duration_ms": 50320,
  "termination_status": "process_tree_killed",
  "plan_generator_invoked": false,
  "semantic_quality_status": "failed",
  "execution_plan_status": "not_compiled"
}
```

### 6.2 Generation attempt

建议增加或规范以下字段：

- `status`：执行生命周期状态；
- `outcome`：业务结果；
- `degraded`：是否为降级结果；
- `agent_succeeded`；
- `fallback_persisted`；
- `deadline_at`；
- `duration_ms`；
- `failure_stage`；
- `failure_code`；
- `retryable`。

### 6.3 旧数据兼容

读取旧 Plan 时按以下规则推断：

- `plan_source == rule_only` 且存在 `fallback_reason_code`：视为 `degraded_fallback`；
- `original_agent_status == failed`：视为 `agent_generation_status=failed`；
- 缺少 semantic quality 字段：显示 `unknown`，不伪造 `passed`；
- 不要求一次性回填全部历史数据，优先在 response mapping 中提供兼容推断。

如后续决定执行数据库迁移，必须先备份持久数据库并单独确认，不能在本修复中隐式修改历史数据。

## 7. 关键文件

### CLI 运行与输出

- `requirement_planning/adapters/claude_cli/runner.py`
  - 改为受控 `Popen`；
  - 实现 deadline、进程树终止和 bounded pipe drain。

- `requirement_planning/adapters/claude_cli/runtime.py`
  - 分 role timeout；
  - 传播 whole-job budget；
  - 记录 attempt 和终止 trace；
  - retry 使用剩余预算。

- `requirement_planning/adapters/claude_cli/config.py`
  - 增加 timeout/termination policy；
  - 保持默认命令不包含 `--permission-mode plan`。

- `requirement_planning/adapters/claude_cli/output_parser.py`
  - 保持 parse/schema 错误分类；
  - 为 repair retry 提供可审计错误摘要。

### Planning orchestration

- `requirement_planning/agents/planner.py`
  - 传播 budget；
  - 区分 agent failure 和 fallback outcome；
  - 增加 fallback semantic quality gate；
  - 避免低质量 fallback 被当成正常成功。

- `requirement_planning/agents/runtime.py`
  - 必要时扩展 runtime protocol、trace 和异常类型。

- requirement analysis/complexity scoring 相关模块
  - 改进中文产品需求识别；
  - 增加 conservative floor 和 clarification 策略。

### Runtime config 与持久化

- `app/platform_nodes/runtime_limits.py`
  - 增加 WorkItem planning 分 role timeout 配置与校验。

- `runtime_limits.yaml`
  - 提供明确的 total/role/termination 配置。

- `app/db/repository.py`
  - 构建 planning runtime；
  - 持久化 outcome、trace 和 quality status；
  - 修正 WorkItem 状态转换。

- `app/db/schema.py`
  - 仅在最终采用新增列/状态时调整 schema。

- `app/services/work_item_plan_generation.py`
  - 建立 whole-job deadline/cancellation；
  - heartbeat 显示当前 stage 和剩余预算。

### API 与 UI

- `app/api/schemas.py`
  - 暴露 agent generation、fallback、quality 和 compiler 状态。

- `app/api/routes_legacy.py`
  - 返回清晰的 generation attempt/outcome；
  - 避免把 degraded fallback 表达成普通成功。

- `app/static/ui/app.js`
  - 显示 Plan 来源和失败原因；
  - 对低质量 fallback 禁用正常批准/物化；
  - 避免无 execution 时请求不存在的 detail/status。

## 8. 测试方案

### 8.1 CLI runner 单元测试

更新 `tests/test_requirement_planning_claude_cli.py`，覆盖：

1. 默认命令不含 `--permission-mode plan`；
2. 正常 JSON 输出；
3. 非零退出；
4. executable 不存在；
5. 执行 timeout；
6. timeout 后 graceful termination 成功；
7. graceful termination 失败后 force kill；
8. 子进程持有 stdout/stderr pipe 时仍能在 bounded 时间返回；
9. timeout 不触发 repair retry；
10. parse/schema invalid output 最多执行配置的 repair 次数；
11. repair attempt 使用剩余 total budget；
12. trace 包含 timeout 和 termination 各阶段。

Windows 专项测试应创建一个会派生子进程并保持 pipe 打开的辅助程序，验证整个进程树被回收。

### 8.2 Planner 单元测试

更新 `tests/test_requirement_planning_agents.py`：

1. complexity timeout 后不调用 plan generator；
2. timeout 保留 `agent_timeout`；
3. fallback outcome 为 `degraded_fallback`；
4. 低质量 fallback semantic quality 失败；
5. 低质量 fallback 不进入普通 approval-ready 状态；
6. plan-generator timeout 与 complexity timeout 正确区分；
7. total deadline 耗尽后不再启动新 attempt；
8. 高质量 rule-only Plan 可按策略进入正常流程；
9. 中文“创建一个3D版贪吃蛇游戏”不再被判为 `XS / 0`；
10. 信息不足时生成 clarification。

### 8.3 Repository/API 测试

更新 `tests/test_repository.py` 和 `tests/test_api_tasks.py`：

1. WorkItem planning 使用分 role runtime limits；
2. degraded fallback attempt 不被表达为普通 agent success；
3. trace、failure stage、duration 和 outcome 正确持久化；
4. WorkItem 状态不会因低质量 fallback 自动进入正常 `awaiting_approval`；
5. 旧 Plan metadata 能被兼容映射；
6. API 返回 schema/semantic/compiler 三层状态；
7. 无 execution 时 UI/API 不产生误导性的执行状态。

### 8.4 Service deadline 测试

为 `app/services/work_item_plan_generation.py` 增加：

1. heartbeat 包含当前 stage 和 elapsed/remaining；
2. total deadline 到期后取消底层运行；
3. 取消后 generation job/attempt 状态一致；
4. late result 不得覆盖已经标记 timeout/cancelled 的 attempt；
5. 服务重启后，持久化 attempt 不会永久停留在 `running`。

### 8.5 真实路径 smoke

使用 disposable SQLite 文件，不能修改 `task_manager.db`：

1. 启动 Temporal dev server、worker 和 API；
2. 创建测试项目和 WorkItem；
3. 生成一个简单 Plan，验证 Claude 能正常返回；
4. 用可控阻塞 CLI 模拟 complexity timeout；
5. 验证实际时长满足总预算；
6. 验证没有遗留进程；
7. 验证 UI 显示 timeout + rule-only fallback；
8. 验证低质量 fallback 不能直接批准/物化；
9. 刷新页面后状态仍一致；
10. 检查浏览器 console 和相关 API 请求。

## 9. 验收标准

### 9.1 时间边界

- complexity judge 的默认 timeout 不超过经真实数据验证后的短预算，初始目标 45–60 秒；
- whole-job 默认总预算建议 180–240 秒；
- timeout 后进程清理应在配置的短宽限期内结束；
- 测试环境中实际 wall time 不得超过：

```text
total timeout + termination grace + kill grace + pipe drain grace + tolerance
```

### 9.2 状态正确性

- Claude timeout 后 `agent_generation_status != succeeded`；
- fallback 可以持久化，但必须标记 `degraded_fallback`；
- schema valid 不得自动推导 semantic quality passed；
- 低质量 fallback 不得自动进入普通 approval/materialization 路径；
- API、数据库和 UI 对状态的表达一致。

### 9.3 Plan 质量

- “创建一个3D版贪吃蛇游戏”不再得到 `XS / 0`；
- fallback 至少提供具体分解或 clarification；
- 泛化单步“完成需求”不能通过 semantic quality gate；
- execution plan 是否编译成功必须单独展示。

### 9.4 运维可诊断性

一次失败运行应能直接回答：

- 哪个 role 失败；
- 是否调用过 plan generator；
- 配置 timeout 和实际 duration；
- timeout 后进程是否成功终止；
- 是否发生 parse/schema retry；
- fallback 是否持久化；
- Plan 是否通过 schema、semantic quality 和 compiler 三类检查。

## 10. 实施优先级

### P0

1. CLI runner 进程树终止与 bounded cleanup；
2. CLI timeout/termination instrumentation；
3. complexity judge 短 timeout；
4. whole-job deadline；
5. timeout 后结果标记为 degraded，而不是普通成功。

### P1

1. fallback semantic quality gate；
2. WorkItem 状态转换修正；
3. UI 展示 Plan 来源、agent failure 和 execution-plan 状态；
4. 中文复杂度规则改进；
5. retry 使用剩余预算。

### P2

1. 更完善的 rule-only decomposition；
2. 配置 UI；
3. 历史 Plan outcome 兼容推断/可选回填；
4. 运行指标、告警和 timeout 分位数统计。

## 11. 推荐实施顺序

建议按以下顺序拆分提交，避免同时改变过多行为：

1. **Observability commit**：只增加 CLI lifecycle trace 和真实复现测试；
2. **Runner commit**：受控 `Popen`、Windows process-tree termination、bounded cleanup；
3. **Budget commit**：分 role timeout、whole-job deadline、retry 剩余预算；
4. **Outcome commit**：degraded fallback 状态、semantic quality gate、WorkItem 状态修正；
5. **Rule quality commit**：中文 complexity floor、clarification、fallback decomposition；
6. **UI/API commit**：展示真实来源和失败状态，限制低质量 fallback 的操作；
7. **End-to-end verification commit**：真实 CLI smoke、服务 deadline、浏览器验证。

每个阶段都应先运行 targeted tests，再运行：

```powershell
python -m ruff check app tests requirement_planning scripts
python -m pytest -q
```

涉及真实 WorkItem/Temporal 状态的阶段还应执行完整本地链路验证，并把日志保存到 `.claude/run-logs/`。

## 12. 非目标

本修复不包含：

- 删除或覆盖现有 Plan/WorkItem 历史数据；
- 修改持久数据库中的当前 WorkItem；
- 用无限 timeout 换取更高成功率；
- 在 Claude 失败时自动批准低质量 fallback；
- 把 task graph 中独立的 stub `plan(state)` 节点当作 WorkItem Plan 生成器；
- 在没有备份和显式确认的情况下执行数据库迁移或历史数据回填。

# Task Parallel Implementation Phase 03: Materialized DAG Scheduler

## 背景

Phase 02 已能把 WorkPackage 物化为 Task，并把 package dependencies 写入 `task_dependencies`。

但当前项目的 materialization 只创建 tasks，不负责执行 DAG；Task 启动仍主要依赖用户手动调用 start。Phase 03 要实现应用层的 ready-task scheduler：启动一个 WorkItemPlan 下当前可运行的 tasks。

本阶段先不引入 Temporal parent workflow，降低落地风险。

---

## 目标

1. 新增 WorkItemPlan 级 ready task 查询能力。
2. 新增服务：启动 materialized DAG 中当前 ready 的 tasks。
3. 支持 root tasks 启动。
4. 支持指定 `max_parallel` / `limit`。
5. 保持 `start_existing_task_workflow` 的 dependency check 作为最后防线。
6. API 返回 started / blocked / skipped 的任务列表和原因。

---

## 非目标

1. 不在 task 完成后自动续跑下游 tasks；该能力放到 Phase 04。
2. 不引入 Temporal parent workflow；该能力放到 Phase 05。
3. 不实现 PatchSet / Arbiter。
4. 不改变单个 TaskWorkflow 内部串行 pipeline。

---

## 调度模型

ready task 定义：

```text
task belongs to materialized plan
AND task status is startable
AND all upstream task_dependencies are satisfied
AND task is not already running / succeeded
AND human gate does not block plan-level start
```

启动流程：

```text
POST start materialized plan execution
  -> load materialized tasks for plan
  -> compute unsatisfied dependencies
  -> pick ready tasks
  -> apply max_parallel / limit
  -> call start_existing_task_workflow for each ready task
  -> return started / blocked / skipped
```

---

## 推荐 Service

新增服务函数：

```python
start_ready_materialized_work_item_tasks(
    *,
    project_id: str,
    work_item_id: str,
    plan_id: str,
    requested_by: str | None,
    max_parallel: int | None = None,
    dry_run: bool = False,
) -> StartMaterializedPlanResult
```

返回模型：

```python
class StartMaterializedPlanResult:
    work_item_id: str
    plan_id: str
    started_task_ids: list[str]
    blocked: list[BlockedTask]
    skipped: list[SkippedTask]
    max_parallel: int
    remaining_ready_count: int
```

blocked reason 示例：

```text
unsatisfied_dependency
human_gate_pending
not_startable_status
parallelism_limit_reached
already_running
already_succeeded
```

---

## Repository 能力

建议新增查询：

```python
list_materialized_plan_tasks(work_item_id, plan_id)
list_ready_materialized_plan_tasks(work_item_id, plan_id)
list_blocked_materialized_plan_tasks(work_item_id, plan_id)
get_materialized_plan_execution_summary(work_item_id, plan_id)
```

MVP 可以先在 service 中组合现有方法：

- plan task links。
- task records。
- `list_unsatisfied_task_dependencies(task_id)`。
- task status。

长期可优化为 SQL 聚合查询。

---

## API

新增 endpoint 示例：

```text
POST /projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start-ready
```

Request：

```json
{
  "maxParallel": 3,
  "dryRun": false
}
```

Response：

```json
{
  "workItemId": "wi_xxx",
  "planId": "plan_xxx",
  "startedTaskIds": ["task_contract"],
  "blocked": [
    {
      "taskId": "task_api",
      "reason": "unsatisfied_dependency",
      "upstreamTaskIds": ["task_contract"]
    }
  ],
  "skipped": [],
  "remainingReadyCount": 0,
  "maxParallel": 3
}
```

---

## 状态聚合

本阶段不一定新增状态，但 API 应能表达 WorkItemPlan DAG 当前状态：

```text
not_started
partially_running
blocked
partially_succeeded
succeeded
failed
```

MVP 可以在 response 中计算，不写表。

---

## 关键代码触点

- `app/db/repository.py`
  - list plan task links。
  - list task dependencies。
  - `list_unsatisfied_task_dependencies`。
  - task status 查询。
- `app/services/task_starter.py`
  - 复用 `start_existing_task_workflow`。
- `app/api/routes.py`
  - 新增 start-ready route。
- `app/api/schemas.py`
  - 新增 request / response schema。
- `app/services/reconciler.py`
  - 本阶段可不改，Phase 04 做兜底续跑。
- `tests/test_repository.py`
- `tests/test_api_tasks.py`

---

## 测试计划

### Repository / Service tests

- 无依赖 root tasks 被识别为 ready。
- 下游 tasks 因 upstream 未完成被 blocked。
- upstream succeeded 后下游变 ready。
- running / succeeded tasks 不重复启动。
- `max_parallel` 限制启动数量。
- dry run 不实际启动 workflow。

### API tests

- start-ready 能启动 root tasks。
- 返回 blocked reason。
- plan 未 materialized 返回错误。
- work item / plan 不匹配返回错误。
- human gate pending 时不启动。

---

## 验收标准

1. 一个 materialized ExecutionPlan 可以通过 API 启动第一批 ready tasks。
2. 不满足 dependencies 的 tasks 不会启动。
3. `start_existing_task_workflow` 的依赖校验仍作为最终保护。
4. 用户能看到哪些 task started、哪些 blocked、为什么 blocked。
5. 不需要 Temporal parent workflow 即可完成第一批并行启动。

---

## 风险与缓解

### 风险 1：重复启动同一 Task

缓解：复用 `start_existing_task_workflow` 中对 workflow_id / task status 的校验；service 层也过滤 running / succeeded。

### 风险 2：API 同时调用产生竞态

缓解：repository 层 start preparation 必须幂等；必要时在后续 Phase 引入 plan execution lock。

### 风险 3：仅启动 root tasks，用户仍需手动启动下一批

缓解：Phase 04 增加 task completion 后的自动续跑和 reconciler 兜底。

---

## 下一阶段

进入 Phase 04：在上游 Task 完成后自动发现并启动下游 ready tasks，同时接入 max_parallel、resource lock hints 和动态降级。

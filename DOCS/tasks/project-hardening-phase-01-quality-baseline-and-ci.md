# Phase 01：质量基线与 CI 建立

## 背景

当前项目测试数量不少；本阶段已将基础检查固定为可重复、可阻断、可在 CI 中运行的绿色基线。继续开发 Execution Run、Resource Lock 或真实 Agent 执行时，应先保持这些检查通过。

当前基线信号（2026-07-29）：

- `python -m ruff check app tests requirement_planning scripts` 通过。
- `python -m pytest --collect-only -q` 收集 764 个默认测试；focused re-export 测试文件只在显式指定时收集，避免默认 full suite 重复执行同一批 API 测试。
- `python -m pytest -q` 通过：763 passed, 1 skipped。
- `.github/workflows/ci.yml` 已覆盖 push / pull_request、Python 3.12、Node 22、Ruff、pytest 和 degraded API smoke。
- 未发现 coverage 门禁。
- 未发现 mypy / pyright 类型检查配置。

## 阶段目标

建立最小稳定质量基线：

```bash
python -m ruff check app tests requirement_planning scripts
python -m pytest -q
```

并将其纳入 CI。

## 当前失败点

### 1. Project Agent resource-aware scheduler 测试语义

历史失败测试：

```text
tests/test_project_agent_activities.py::test_resource_aware_scheduler_caps_code_items
```

测试期望只选择第一个 code backlog item：

```python
assert runnable == [{"backlog_item_id": first.id, "title": "Code one"}]
```

实际返回两个 item：

```text
Code one
Code two
```

相关代码：

- `tests/test_project_agent_activities.py:338`
- `app/temporal_app/project_agent_activities.py:663`
- `app/temporal_app/project_agent_activities.py:186`
- `runtime_limits.yaml:11`

当前语义决策：

- `tests/test_project_agent_activities.py` 已通过，Project Agent assisted backlog selection 的容量语义由测试 fixture 隔离，不依赖开发者本地 `runtime_limits.yaml`。
- 当前 full suite 中该测试不再是阻断失败点；后续如果调整 `max_code_tasks_per_project`，应继续在测试中显式指定 runtime limits。

### 2. Ruff 错误

当前主要类别：

- import 未排序：`I001`
- pyupgrade：`UP017`、`UP035`、`UP041`
- 重复字典 key：`F601`
- 未使用变量/import：`F401`、`F841`
- module import 位置：`E402`
- 不必要 `getattr`：`B009`

其中需要人工确认的高优先级项：

- `requirement_planning/agents/conversion.py:73` 重复 key `requiresHumanReview`
- `requirement_planning/core/parallelization_optimizer.py:126` 未使用 `explicit_must_not_modify`

## 实施步骤

### Step 1：修复 Ruff 可自动修项

运行：

```bash
python -m ruff check app tests requirement_planning scripts --fix
```

然后人工检查 diff，尤其是 import 分组变化。

### Step 2：修复 Ruff 需人工确认项

重点检查：

- `requirement_planning/agents/conversion.py`
  - 重复 `requiresHumanReview` 是冗余字段还是覆盖 bug。
- `requirement_planning/core/parallelization_optimizer.py`
  - `explicit_must_not_modify` 是否应参与 ownership / conflict 推断。
- `app/workflows/models.py`
  - `E402` 是否来自刻意的 Literal 定义后导入；如果不是，调整到文件顶部。

### Step 3：修复 pytest 第一个失败

调查 `select_runnable_project_backlog` 对 code bucket 的容量语义。

涉及代码：

- `_selection_block_reason(...)`
- `_backlog_isolation_bucket(...)`
- `resolve_task_execution_concurrency(...)`
- `runtime_limits.yaml`

修复策略必须明确：

- 测试过期：更新测试期望为两个 item。
- 代码回归：让 Project Agent 只选一个 code item。
- 配置污染：测试显式指定 `max_code_tasks_per_project=1`。

### Step 4：加入最小 CI

建议新增：

```text
.github/workflows/ci.yml
```

最小 job：

```yaml
name: CI

on:
  push:
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - uses: actions/setup-node@v4
        with:
          node-version: '22'
      - run: python -m pip install -e ".[dev]"
      - run: python -m ruff check app tests requirement_planning scripts
      - run: python -m pytest -q
```

### Step 5：加入 coverage 但可先不阻断

后续可增加：

- `pytest-cov`
- `coverage report`
- 初期只报告不 fail
- 稳定后设置阈值

建议先关注：

- `app/api`
- `app/db`
- `app/services`
- `app/temporal_app`
- `requirement_planning`

## 验收标准

当前已满足：

- `python -m ruff check app tests requirement_planning scripts` 通过。
- `python -m pytest -q` 通过。
- CI 能在 push / pull_request 上运行。
- Node 被固定安装，UI JS 相关测试不因缺 Node 静默跳过。
- 历史第一个 pytest 失败有明确语义决策记录。
- `requiresHumanReview` 重复 key 和 `explicit_must_not_modify` 未使用变量已不再出现在 Ruff 基线中。

仍建议后续补充：coverage 报告、类型检查基线、full suite 时长持续监控。

## 非目标

本阶段不新增 Execution Run API，不拆 routes/repository，不做真实 Temporal worker E2E。只建立可靠质量门禁。

## 后续依赖

完成本阶段后，进入 Phase 02：Execution Run 一等控制面。

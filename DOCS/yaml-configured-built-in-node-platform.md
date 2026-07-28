# 内置节点与 YAML 配置化工作流平台方案

> **状态：historical-snapshot / partial（2026-07-28 标注）**
>
> 本文是从硬编码任务图演进到 YAML 配置化工作流平台的早期方案。当前代码已经部分落地 workflow definitions、built-in nodes、runtime limits 和 API/UI 原型，但项目主定位已经扩展为 WorkItem planning and execution orchestration platform。当前事实请以 `README.md` 和 `DOCS/current-architecture-overview.md` 为准。

本文记录将当前项目从“硬编码任务图”演进为“内置通用节点 + YAML 工作流配置 + 界面编排”的平台化方案。

核心目标：

> YAML 只负责声明流程、参数、权限和依赖；真正能力由平台内置节点实现。每次需要特殊能力时，扩展平台节点能力，而不是为每个任务写临时代码。

该方案不只服务“贪吃蛇网页游戏”示例，而是面向通用任务自动化、真实项目接入、长任务执行、审计、审批和后续 agent 扩展。

---

## 1. 背景与问题

当前项目的任务执行链路大致是：

```text
FastAPI API
  ↓
Temporal Workflow
  ↓
run_task_graph activity
  ↓
硬编码 LangGraph:
intake → explore → plan → verify → deliver
```

当前能力边界：

- API 可以创建项目，项目有 `repo_path`。
- Task 可以关联项目。
- Worker 可以在项目目录下执行验证命令。
- `explore`、`plan` 仍是 MVP stub。
- 缺少真正通用的 `implement` 能力。
- 节点顺序和节点实现写死在 Python 中。

因此，如果每次遇到新需求都直接改 `task_graph.py`，系统会快速变成不可维护的任务脚本集合。更合理的方向是抽象出平台能力：

```text
内置节点提供能力
YAML 编排流程
UI 负责配置和操作
Temporal 负责长任务可靠执行
SQLite 负责审计和状态持久化
```

---

## 2. 目标架构

目标链路：

```text
FastAPI API / UI
  ↓
选择 Project + Workflow YAML + Task Inputs
  ↓
Temporal Workflow
  ↓
Workflow Runtime
  ↓
加载 YAML → 校验 → 编译 → 执行内置节点
  ↓
节点产出 Events / Artifacts / Logs / Diffs / Verify Result
```

用户侧体验：

```text
1. 创建项目，配置 repo_path、权限、默认验证命令
2. 选择工作流模板，如“静态网页生成”“代码修改”“文档生成”
3. 填写任务需求
4. 点击运行
5. 查看节点进度、产物、diff、命令输出、验证结果
6. 如有高风险操作，通过 UI 审批
```

平台开发侧体验：

```text
需要新能力 → 新增一个内置节点类型 → 注册到 Node Registry → YAML/UI 可选择
```

示例节点类型：

```text
builtin:intake
builtin:explore
builtin:plan
builtin:write_files
builtin:apply_patch
builtin:run_command
builtin:verify
builtin:approval_gate
builtin:agent_implement
builtin:code_review
builtin:deliver
builtin:lark_approval_create
builtin:github_issue_create
builtin:deploy_preview
```

---

## 3. 核心设计原则

### 3.1 YAML 不是编程语言

YAML 不应支持任意 Python、任意 import、任意 callable 或任意 shell 脚本。

不要支持：

```yaml
python: "import os; os.system(...)"
callable: "app.foo.bar"
script: |
  任意 Python 代码
```

推荐支持：

```yaml
uses: builtin:write_files
with:
  files:
    - path: index.html
      content_ref: templates/snake/index.html
```

也就是说：

```text
行为在平台代码里
配置在 YAML 里
操作在 UI 里
```

这样才能保证安全、可审计、可验证、可复用。

### 3.2 节点类型稳定，节点 ID 局部化

建议区分两个概念：

```yaml
id: implement
uses: builtin:write_files
```

| 字段 | 含义 |
|---|---|
| `id` | 当前 workflow 内部的节点名，用户可自定义 |
| `uses` | 平台内置节点类型，必须在注册表中存在 |

例如：

```yaml
- id: implement_game
  uses: builtin:write_files
```

`implement_game` 是当前 workflow 的节点名；真正执行能力来自 `builtin:write_files`。

### 3.3 特殊功能通过扩展节点，而不是扩展任务代码

例如后续需要“发飞书审批”，不要让 YAML 写 HTTP 细节，而是新增：

```text
builtin:lark_approval_create
```

YAML 只声明：

```yaml
- id: approval
  uses: builtin:lark_approval_create
  with:
    template_id: xxx
    approvers:
      - "{{ project.owner }}"
```

这样安全边界清晰，也方便 UI 做表单化配置。

### 3.4 Workflow 版本不可变

被使用过的 workflow 版本不应原地修改。

推荐规则：

```text
workflow_id + version + content_hash 唯一标识一个定义版本
active/default 指针可以变
历史任务记录自己使用的 workflow version/hash
```

这样旧任务可追溯，新任务可使用新版本。

---

## 4. 推荐目录结构

建议新增模块：

```text
app/
  workflows/
    __init__.py
    models.py              # Workflow YAML 的 Pydantic schema
    loader.py              # 加载 YAML，支持文件/DB
    validator.py           # 校验 DAG、节点类型、权限、输入输出
    compiler.py            # 把 WorkflowSpec 编译成可执行图
    runtime.py             # 执行 workflow，管理 state/artifacts/events
    templating.py          # 受限变量替换，不用完整 Jinja
    defaults/
      default_builtin_v1.yaml

  platform_nodes/
    __init__.py
    base.py                # PlatformNode 接口
    registry.py            # Node Registry
    builtins/
      intake.py
      explore.py
      plan.py
      write_files.py
      apply_patch.py
      run_command.py
      verify.py
      deliver.py
      approval_gate.py
      agent_implement.py   # 后续阶段
```

当前的 `app/graph/task_graph.py` 可以先保留为兼容入口，但内部逐步改成：

```python
run_task_graph(...) -> WorkflowRuntime.run(default_builtin_v1)
```

这样 Temporal 和 API 边界先不动，降低迁移风险。

---

## 5. 核心对象模型

建议统一术语，避免后续混乱。

### 5.1 Workflow Definition

工作流定义，也就是 YAML 模板。

示例：

```text
static-web-game-v1
code-change-v1
doc-generation-v1
```

特点：

- 有 ID。
- 有版本。
- 版本不可变。
- 每次运行记录使用的 workflow 版本和 hash。

### 5.2 Workflow Run

一次任务运行。

关联：

```text
task_id
project_id
workflow_id
workflow_version
workflow_hash
status
started_at
completed_at
```

### 5.3 Node Definition

YAML 中的节点声明：

```yaml
- id: implement
  uses: builtin:write_files
  with:
    ...
```

### 5.4 Node Run

某个节点的一次执行记录。

需要记录：

```text
workflow_run_id
node_id
node_type
status
attempt
started_at
completed_at
input_snapshot
config_snapshot
output_snapshot
error
```

### 5.5 Artifact

用户可见产物。

示例：

```text
INTAKE_SUMMARY
EXPLORE_REPORT
IMPLEMENT_PLAN
IMPLEMENT_RESULT
VERIFY_RESULT
DELIVERY_REPORT
DIFF_PREVIEW
APPROVAL_REQUEST
COMMAND_OUTPUT
```

当前已有 artifacts 表，可以继续使用。后续可加字段关联 workflow_run/node_run。

---

## 6. YAML Schema 设计

推荐采用类似 Kubernetes 的结构，便于版本化和 UI 扩展。

### 6.1 基础结构

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: static-web-game
  name: 静态网页生成
  version: 1
  description: 生成或修改静态网页项目

spec:
  entrypoint: intake

  inputs:
    task_title:
      type: string
      required: true
    task_description:
      type: string
      required: true

  permissions:
    filesystem:
      read:
        - "**/*"
      write:
        - "index.html"
        - "style.css"
        - "script.js"
      delete: []
    commands:
      allow:
        - argv: ["python"]
        - argv: ["npm"]
    network:
      enabled: false
    approvals:
      before_write: true
      before_command: true

  nodes:
    - id: intake
      uses: builtin:intake

    - id: explore
      uses: builtin:explore
      needs: [intake]
      with:
        include:
          - "**/*.html"
          - "**/*.css"
          - "**/*.js"
          - "package.json"
        exclude:
          - "node_modules/**"
          - ".git/**"

    - id: plan
      uses: builtin:plan
      needs: [explore]
      with:
        goal: "{{ task.description }}"

    - id: implement
      uses: builtin:write_files
      needs: [plan]
      with:
        files:
          - path: "index.html"
            content_ref: "templates/snake/index.html"
          - path: "style.css"
            content_ref: "templates/snake/style.css"
          - path: "script.js"
            content_ref: "templates/snake/script.js"

    - id: verify
      uses: builtin:run_command
      needs: [implement]
      with:
        cwd: "{{ project.repo_path }}"
        argv:
          - "python"
          - "-c"
          - "from pathlib import Path; assert Path('index.html').exists(); assert Path('style.css').exists(); assert Path('script.js').exists()"
        timeout_seconds: 30

    - id: deliver
      uses: builtin:deliver
      needs: [verify]
```

### 6.2 使用 `needs` 表达依赖

简单任务可以线性执行：

```text
A → B → C
```

但通用平台迟早需要 DAG：

```text
         explore_frontend
       ↗
intake → explore_backend → plan → implement → verify
       ↘
         explore_tests
```

因此建议一开始就使用 `needs` 表达依赖。MVP 可以先只执行线性或简单 DAG。

### 6.3 模板变量必须受限

可以支持简单变量：

```yaml
"{{ task.description }}"
"{{ project.repo_path }}"
"{{ nodes.explore.outputs.files }}"
```

不应支持完整 Jinja/Python 表达式。

推荐 MVP 只支持：

```text
task.*
project.*
workflow.*
nodes.<id>.outputs.*
```

不支持函数调用，不支持任意表达式。

---

## 7. 内置节点库设计

### 7.1 Node Registry

每个内置节点注册自己的能力：

```python
registry.register(
    key="builtin:write_files",
    node_class=WriteFilesNode,
    config_schema=WriteFilesConfig,
    capabilities=["filesystem.write"],
    side_effect_level="write",
    output_artifacts=["IMPLEMENT_RESULT", "DIFF_PREVIEW"],
)
```

UI 可以通过 Registry 获取节点能力，生成配置表单。

### 7.2 PlatformNode 接口

建议节点接口类似：

```python
class PlatformNode(Protocol):
    key: str
    config_model: type[BaseModel]

    def run(
        self,
        context: NodeExecutionContext,
        config: BaseModel,
        state: WorkflowState,
    ) -> NodeResult:
        ...
```

`NodeExecutionContext` 包含：

```python
@dataclass
class NodeExecutionContext:
    task_id: str
    project_id: str
    workflow_run_id: str
    node_run_id: str
    project: ProjectRecord
    repository: TaskRepository
    settings: Settings
    permissions: EffectivePermissions
```

`NodeResult` 包含：

```python
@dataclass
class NodeResult:
    status: str
    summary: str
    state_patch: dict[str, Any]
    artifacts: list[GraphArtifact]
    logs: list[str] = field(default_factory=list)
```

---

## 8. 第一批建议内置节点

### 8.1 `builtin:intake`

职责：

- 接收 task title/description。
- 标准化需求。
- 生成 `INTAKE_SUMMARY`。

### 8.2 `builtin:explore`

职责：

- 根据 include/exclude 扫描项目。
- 返回文件树、关键文件、风险。
- 不做修改。

配置示例：

```yaml
with:
  include:
    - "src/**/*.py"
    - "package.json"
  exclude:
    - ".git/**"
    - "node_modules/**"
```

### 8.3 `builtin:plan`

职责：

- 根据需求和 explore 结果生成计划。
- MVP 可以是模板化计划。
- 后续可以接 LLM/agent。

### 8.4 `builtin:write_files`

职责：

- 写入一组文件。
- 支持 `content` 或 `content_ref`。
- 写前生成 diff。
- 可配置是否覆盖。
- 必须受路径权限约束。

配置示例：

```yaml
with:
  overwrite: true
  files:
    - path: "index.html"
      content_ref: "templates/static/index.html"
```

### 8.5 `builtin:apply_patch`

职责：

- 应用 unified diff。
- 比 `write_files` 更适合修改已有项目。
- 写前展示 patch。
- 可做冲突检测。

### 8.6 `builtin:run_command`

职责：

- 在项目目录执行命令。
- 捕获 stdout/stderr/exit code。
- 支持 timeout。
- 推荐使用 argv 数组，不推荐 shell 字符串。

配置示例：

```yaml
with:
  cwd: "{{ project.repo_path }}"
  argv: ["npm", "test"]
  timeout_seconds: 120
```

### 8.7 `builtin:verify`

可以作为 `run_command` 的特化版本。

职责：

- 运行项目验证。
- 失败时把 task 标记失败。
- 产出 `VERIFY_RESULT`。

### 8.8 `builtin:approval_gate`

职责：

- 暂停流程，等待人工批准。
- 用于写文件、执行命令、部署等敏感动作前。

MVP 可以先设计 schema，但不一定第一期实现完整暂停/恢复。

### 8.9 `builtin:agent_implement`

后续重点节点。

职责：

- 调用 Claude Code / Agent SDK / 内部 agent。
- 根据需求修改项目。
- 初期最好只产出 patch，不直接写。
- 经审批后应用。

配置示例：

```yaml
- id: implement
  uses: builtin:agent_implement
  needs: [plan]
  with:
    instruction: "{{ task.description }}"
    allowed_paths:
      - "src/**"
      - "tests/**"
    mode: "patch"
```

### 8.10 `builtin:deliver`

职责：

- 汇总节点结果。
- 输出交付报告。
- 链接 artifacts、验证结果、diff。

---

## 9. 数据库设计

当前已有：

```text
projects
tasks
task_events
artifacts
runtime_components
```

建议分阶段扩展。

### 9.1 MVP1：先少改 DB

第一阶段可以不急着新增完整表，只在 event/artifact payload 里增加：

```json
{
  "workflow_id": "default_builtin",
  "workflow_version": 1,
  "workflow_hash": "sha256:..."
}
```

目标是先跑通 YAML 默认流程，并保持兼容。

### 9.2 MVP2：增加正式 workflow 表

建议新增：

```sql
CREATE TABLE workflow_definitions (
  id TEXT NOT NULL,
  version TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT,
  yaml_text TEXT NOT NULL,
  normalized_json TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (id, version)
);
```

```sql
CREATE TABLE workflow_runs (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  workflow_id TEXT NOT NULL,
  workflow_version TEXT NOT NULL,
  workflow_sha256 TEXT NOT NULL,
  status TEXT NOT NULL,
  input_json TEXT,
  output_json TEXT,
  started_at TEXT,
  completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

```sql
CREATE TABLE workflow_node_runs (
  id TEXT PRIMARY KEY,
  workflow_run_id TEXT NOT NULL,
  node_id TEXT NOT NULL,
  node_type TEXT NOT NULL,
  status TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 1,
  config_json TEXT,
  input_json TEXT,
  output_json TEXT,
  error_json TEXT,
  started_at TEXT,
  completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

后续可以给 artifacts 加：

```sql
ALTER TABLE artifacts ADD COLUMN workflow_run_id TEXT;
ALTER TABLE artifacts ADD COLUMN node_run_id TEXT;
```

老接口继续按 task 查 artifacts。

---

## 10. 执行模型

### 10.1 MVP1：一个 Temporal activity 执行整个 workflow

单 Workflow 任务的兼容路径是：

```text
TaskWorkflow.run
  → mark_task_running
  → plan_task_execution(mode=single)
  → run_task_graph
  → finalize_task
```

3 Workflow Pipeline 任务的路径是：

```text
TaskWorkflow.run
  → mark_task_running
  → plan_task_execution(mode=pipeline)
  → start_pipeline_step(A) → run_task_graph_for_workflow_run(A) → complete_pipeline_step(A)
  → start_pipeline_step(B) → run_task_graph_for_workflow_run(B) → complete_pipeline_step(B)
  → start_pipeline_step(C) → run_task_graph_for_workflow_run(C) → complete_pipeline_step(C)
  → finalize_pipeline_task
```

`run_task_graph_for_workflow_run` 仍然只执行一个 WorkflowDefinition：加载 YAML、校验 hash、编译、执行节点、记录 events/artifacts。Pipeline 编排发生在 TaskWorkflow / activities 层，而不是把三个 Workflow 合并成一个 LangGraph。

优点：

- 改动小。
- Temporal 历史兼容。
- 测试简单。
- 当前架构能快速演进。

### 10.2 MVP3：节点级调度

等 workflow_runs/node_runs 稳定后，可以升级为：

```text
Temporal workflow
  → execute node activity
  → wait dependencies
  → approval gate
  → execute next node
```

或者用自己的 scheduler：

```text
workflow_node_runs
  pending/running/succeeded/failed/skipped
```

再由 worker 拉取可运行节点。

此阶段支持：

- 节点重试。
- 节点暂停/恢复。
- 人工审批。
- 长任务。
- 多 worker。
- 资源锁。
- 并行节点。

---

## 11. 安全与权限模型

### 11.1 文件系统权限

项目配置中声明：

```yaml
permissions:
  filesystem:
    read:
      - "**/*"
    write:
      - "src/**"
      - "tests/**"
      - "index.html"
    delete: []
```

执行时必须检查：

```text
实际写入路径必须在 project.repo_path 内
实际写入路径必须匹配 write allowlist
禁止 ../ 跳出项目目录
禁止写 .git/**
禁止写敏感文件，除非显式允许
```

### 11.2 命令权限

推荐使用 argv：

```yaml
argv: ["npm", "test"]
```

不要默认支持：

```yaml
command: "npm test && rm -rf ..."
```

权限配置：

```yaml
commands:
  allow:
    - argv: ["npm"]
    - argv: ["python"]
    - argv: ["pytest"]
```

执行前校验：

```text
argv[0] 是否允许
cwd 是否在 project.repo_path 内
timeout 是否小于上限
stdout/stderr 是否限流
```

### 11.3 审批机制

对高风险能力加审批：

```yaml
permissions:
  approvals:
    before_write: true
    before_command: true
    before_delete: true
```

UI 展示：

```text
即将写入：
  index.html
  style.css
  script.js

即将执行：
  python -c "..."

是否批准？
```

MVP 可以先不做真正的 pause/resume，但要预留 schema。

### 11.4 Secret 管理

YAML 中不要写：

```yaml
token: abc123
```

而是：

```yaml
token_ref: "github.default"
```

由平台运行时解析 secret。

同时：

- artifact 里不能泄露 secret。
- logs 需要 redaction。
- prompt/agent 输入也要过滤敏感变量。

---

## 12. UI 设计

### 12.1 项目配置页

字段：

```text
项目名称
项目路径 repo_path
默认分支
默认 workflow
允许读路径
允许写路径
允许执行命令
默认验证命令
是否需要写入前审批
是否需要命令执行前审批
```

### 12.2 Workflow 模板页

功能：

```text
查看模板列表
查看 YAML
校验 YAML
预览 DAG
查看每个节点的输入/输出/权限
创建新版本
设置 active/default
```

注意：已被任务使用的版本不要原地修改，只能创建新版本。

### 12.3 任务创建页

用户选择：

```text
项目
Workflow 模板
任务标题
任务描述
可选输入参数
```

界面根据 YAML 的 `inputs` 自动生成表单。

### 12.4 任务详情页

展示：

```text
节点进度图
事件流
Artifacts
Diff
命令输出
验证结果
审批卡片
失败原因
重试按钮
```

节点状态：

```text
PENDING
RUNNING
SUCCEEDED
FAILED
SKIPPED
WAITING_APPROVAL
CANCELLED
```

---

## 13. 迁移路线

### 阶段 1：YAML 化当前硬编码流程

目标：不改变现有行为。

新增：

```text
app/workflows/models.py
app/workflows/loader.py
app/workflows/validator.py
app/workflows/compiler.py
app/platform_nodes/registry.py
app/platform_nodes/builtins/*
app/workflows/defaults/default_builtin_v1.yaml
```

默认 YAML 表达当前流程：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: default_builtin
  version: 1
  name: 默认任务流程

spec:
  entrypoint: intake

  nodes:
    - id: intake
      uses: builtin:intake

    - id: explore
      uses: builtin:explore
      needs: [intake]

    - id: plan
      uses: builtin:plan
      needs: [explore]

    - id: verify
      uses: builtin:verify
      needs: [plan]

    - id: deliver
      uses: builtin:deliver
      needs: [verify]
```

验收标准：

```text
当前 tests 仍通过
artifact 类型不变
event 顺序尽量不变
API 不变
Temporal workflow 不变
```

### 阶段 2：增加真正通用节点

新增：

```text
builtin:write_files
builtin:apply_patch
builtin:run_command
```

此时可以支持贪吃蛇、静态网站、简单文件生成、命令验证等场景。

### 阶段 3：DB 管理 workflow definitions

新增表：

```text
workflow_definitions
workflow_runs
workflow_node_runs
```

API 增加：

```text
GET    /workflows
POST   /workflows
GET    /workflows/{id}/versions/{version}
POST   /workflows/validate
POST   /projects/{project_id}/tasks  # 支持 workflow_id/version
```

### 阶段 4：UI 配置

先做只读/半配置：

```text
项目配置
Workflow 查看
YAML 校验
任务选择 workflow
任务执行图
```


多段式执行不使用 `spec.phases` 表达。`spec.phases` 仅可作为单个 Workflow 内部的节点分组 / legacy 展示元数据，不改变执行顺序。

真正的 3 段式配置发生在任务创建：

```json
{
  "title": "实现一个需求",
  "description": "...",
  "pipeline": {
    "steps": [
      {"step_key": "workflow_a", "step_name": "Workflow A", "workflow_id": "requirements"},
      {"step_key": "workflow_b", "step_name": "Workflow B", "workflow_id": "implementation"},
      {"step_key": "workflow_c", "step_name": "Workflow C", "workflow_id": "integration"}
    ]
  }
}
```

后端会把三个 step 引用的 WorkflowDefinition 快照到任务的 pipeline steps，并为每个 step 创建独立 `workflow_run`。任务详情按 stage 展示 run 状态、events 和 artifacts。

再做完整编辑器：

```text
YAML 编辑
节点表单化配置
版本发布
设置默认版本
```

### 阶段 5：审批和 Agent

新增：

```text
approval_gate
agent_implement
patch preview
human approve
apply_patch
verify
repair loop
```

---

## 14. 贪吃蛇作为普通 YAML 模板

贪吃蛇不应是特殊平台代码，而应是一个普通 workflow 模板，复用通用节点。

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: static-snake-game
  version: 1
  name: 生成贪吃蛇网页游戏

spec:
  entrypoint: intake

  permissions:
    filesystem:
      write:
        - "index.html"
        - "style.css"
        - "script.js"
    commands:
      allow:
        - argv: ["python"]

  nodes:
    - id: intake
      uses: builtin:intake

    - id: implement
      uses: builtin:write_files
      needs: [intake]
      with:
        overwrite: true
        files:
          - path: "index.html"
            content_ref: "templates/snake/index.html"
          - path: "style.css"
            content_ref: "templates/snake/style.css"
          - path: "script.js"
            content_ref: "templates/snake/script.js"

    - id: verify
      uses: builtin:run_command
      needs: [implement]
      with:
        cwd: "{{ project.repo_path }}"
        argv:
          - "python"
          - "-c"
          - "from pathlib import Path; assert Path('index.html').exists(); assert Path('style.css').exists(); assert Path('script.js').exists()"
        timeout_seconds: 30

    - id: deliver
      uses: builtin:deliver
      needs: [verify]
```

这里没有为“贪吃蛇”写特殊 Python 代码，只使用：

```text
write_files
run_command
deliver
```

---

## 15. 通用代码修改 workflow 示例

真实项目中通用的代码修改可以这样建模：

```yaml
apiVersion: task-manager/v1
kind: Workflow

metadata:
  id: generic-code-change
  version: 1
  name: 通用代码修改

spec:
  entrypoint: intake

  permissions:
    filesystem:
      read:
        - "**/*"
      write:
        - "src/**"
        - "tests/**"
      delete: []
    commands:
      allow:
        - argv: ["python"]
        - argv: ["pytest"]

  nodes:
    - id: intake
      uses: builtin:intake

    - id: explore
      uses: builtin:explore
      needs: [intake]
      with:
        include:
          - "src/**/*.py"
          - "tests/**/*.py"
          - "pyproject.toml"

    - id: plan
      uses: builtin:plan
      needs: [explore]

    - id: implement
      uses: builtin:agent_implement
      needs: [plan]
      with:
        mode: patch
        instruction: "{{ task.description }}"
        allowed_paths:
          - "src/**"
          - "tests/**"

    - id: approve_patch
      uses: builtin:approval_gate
      needs: [implement]
      with:
        title: "确认应用代码修改"

    - id: apply_patch
      uses: builtin:apply_patch
      needs: [approve_patch]
      with:
        patch_from: "{{ nodes.implement.outputs.patch }}"

    - id: verify
      uses: builtin:run_command
      needs: [apply_patch]
      with:
        cwd: "{{ project.repo_path }}"
        argv: ["pytest"]
        timeout_seconds: 180

    - id: deliver
      uses: builtin:deliver
      needs: [verify]
```

该 workflow 不绑定具体业务，可用于多数真实代码项目。

## 16. 验证与测试策略

### 16.1 YAML 校验测试

覆盖：

```text
未知 uses
重复 node id
缺失 needs 节点
DAG 有环
entrypoint 不存在
节点 config 不符合 schema
权限声明非法
路径越界
```

### 16.2 默认流程兼容测试

确保 YAML 化后，当前行为不变：

```text
INTAKE_SUMMARY
EXPLORE_REPORT
IMPLEMENT_PLAN
VERIFY_RESULT
DELIVERY_REPORT
```

仍然按预期产生。

### 16.3 节点测试

每个内置节点单测：

```text
write_files 写入正确
write_files 拒绝越权路径
run_command 捕获 stdout/stderr
run_command timeout
apply_patch 冲突失败
verify 失败时 task 失败
```

### 16.4 API/Temporal 测试

覆盖：

```text
创建任务时选择 workflow
启动任务后记录 workflow_run
节点成功/失败状态
artifact 关联 node_run
Temporal activity 失败后 task 标记 FAILED
```

---

## 17. 推荐 MVP 边界

### MVP1：YAML 替代硬编码流程

做：

```text
YAML schema
loader
validator
registry
default_builtin_v1
现有五个节点注册化
run_task_graph 兼容调用
测试兼容
```

不做：

```text
UI 编辑
DB workflow definitions
审批暂停/恢复
agent_implement
复杂权限
并行节点
```

### MVP2：通用文件和命令节点

做：

```text
builtin:write_files
builtin:run_command
builtin:apply_patch
基础权限校验
workflow definitions 表
task 选择 workflow
```

此时就能支持贪吃蛇和其他简单模板任务。

### MVP3：界面配置

做：

```text
项目配置页
workflow 列表
YAML 校验
任务选择 workflow
节点进度图
artifact/diff 展示
```

### MVP4：审批和 Agent

做：

```text
approval_gate
agent_implement
代码审查
修复循环
人工批准后 apply patch
```

---

## 18. 关键架构决策

建议现在定下这些规则：

1. YAML 只声明，不执行任意代码。
2. 所有可执行能力必须来自 Node Registry。
3. 节点类型用 `uses`，例如 `builtin:write_files`。
4. Workflow 版本不可变，任务运行记录使用的版本和 hash。
5. MVP 保持 Temporal workflow/activity 签名不变。
6. 默认 workflow 必须兼容当前 artifact/event 行为。
7. 命令执行优先使用 argv 数组，不默认开放 shell。
8. 文件写入必须限制在 `project.repo_path` 内。
9. UI 先做校验、预览和运行监控，再做高级编辑。
10. 特殊能力通过新增内置节点扩展平台，而不是让 YAML 写脚本。

---

## 19. 一句话总结

推荐将本项目演进为：

> 一个以 YAML 声明任务流程、以内置节点提供能力、以 Temporal 保证长任务执行、以 SQLite 记录审计轨迹、以 UI 做配置和审批的通用任务自动化平台。

短期先做：

```text
硬编码 graph → default_builtin_v1.yaml
节点函数 → Node Registry
run_task_graph → WorkflowRuntime
```

中期再做：

```text
write_files / apply_patch / run_command
workflow definitions DB
任务选择 workflow
基础 UI
```

长期做：

```text
approval_gate
agent_implement
代码审查
修复循环
部署/审批/通知等平台节点
```

这样以后“贪吃蛇”只是一个 YAML 模板；“发飞书审批”“创建 GitHub issue”“部署预览环境”“调用代码 agent”则是扩展内置节点能力。业务用户通过 YAML 和界面操作，平台开发者只在需要新能力时扩展节点。

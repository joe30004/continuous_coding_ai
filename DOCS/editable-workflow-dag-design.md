# 可编辑 Workflow DAG 设计

本文记录关于“有了 `BUILTIN` 列表之后，是否可以把 `WORKFLOW` 做成可编辑、可替换节点 DAG”的设计分析。

核心结论：

> 可以。`BUILTIN` 是可用节点能力库，`WORKFLOW` 是用户可编辑的 DAG 编排，LangGraph 是运行时编译执行引擎。

也就是说，用户不应该直接编辑 Python 里的 LangGraph 代码，而应该编辑 Workflow YAML/JSON；系统在保存或运行前校验该定义，并在运行时通过 `compile_workflow()` 编译成 LangGraph `StateGraph`。

---

## 1. 推荐整体链路

有了 `BUILTIN` 列表之后，可以形成如下链路：

```text
BUILTIN 节点注册表
  ↓
Builtin Catalog / 节点能力列表
  ↓
用户编辑 Workflow DAG
  ↓
保存为 Workflow YAML/JSON
  ↓
validate_workflow(...)
  ↓
compile_workflow(...)
  ↓
LangGraph StateGraph
  ↓
执行任务
```

其中：

```text
BUILTIN = 节点积木库
WORKFLOW = 用这些积木拼出来的 DAG
LangGraph = 运行时执行引擎
```

---

## 2. Workflow 应该允许编辑哪些内容

Workflow 可编辑后，建议允许用户修改以下内容：

```text
1. nodes：节点列表
2. node.uses：每个节点使用的 builtin 类型
3. node.with：每个节点的配置参数
4. entrypoint：入口节点
5. edges / next：节点之间的边
6. permissions：workflow 权限声明
7. metadata：name、version、description 等元信息
```

示例：

```yaml
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: code-change-local-cli
  version: 1
  name: Code Change With Local Agent
spec:
  entrypoint: intake
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "app/**"
        - "tests/**"
    commands:
      allow:
        - argv: ["claude"]

  nodes:
    - id: intake
      uses: builtin:intake

    - id: explore
      uses: builtin:explore

    - id: implement
      uses: builtin:agent_implement_cli
      with:
        backend:
          type: local_cli
          command:
            - claude
            - -p
          prompt_mode: append_arg
          timeout_seconds: 600
        allowed_paths:
          - "app/**"
          - "tests/**"

    - id: approve
      uses: builtin:approval_gate

    - id: apply
      uses: builtin:apply_patch

    - id: verify
      uses: builtin:run_command
      with:
        command:
          - pytest

    - id: deliver
      uses: builtin:deliver

  edges:
    - from: intake
      to: explore
    - from: explore
      to: implement
    - from: implement
      to: approve
    - from: approve
      to: apply
    - from: apply
      to: verify
    - from: verify
      to: deliver
```

---

## 3. 替换单个节点

Workflow 可编辑后，最直接的能力是替换某个节点类型。

例如原来使用 SDK 后端：

```yaml
- id: implement
  uses: builtin:agent_implement
  with:
    allowed_paths:
      - "app/**"
      - "tests/**"
```

可以替换为本地 CLI 后端：

```yaml
- id: implement
  uses: builtin:agent_implement_cli
  with:
    backend:
      type: local_cli
      command:
        - codex
        - exec
        - --print
      prompt_mode: stdin
      timeout_seconds: 600
    allowed_paths:
      - "app/**"
      - "tests/**"
```

这种替换可以保持原有 incoming / outgoing edges 不变，只重新校验节点配置和 workflow 权限。

UI 上可以表现为：

```text
右键节点
  ↓
Replace node type
  ↓
选择 builtin:agent_implement_cli
  ↓
根据新节点 config_schema 重新生成配置表单
  ↓
校验 workflow
```

---

## 4. 替换整个 DAG

除了替换单个节点，也可以替换整个 DAG。

例如从默认线性流程：

```text
intake → explore → plan → verify → deliver
```

替换为代码修改流程：

```text
intake
  ↓
explore
  ↓
agent_implement_cli
  ↓
approval_gate
  ↓
apply_patch
  ↓
run_tests
  ↓
deliver
```

这类能力本质上就是编辑完整的 `WorkflowDefinition`。

---

## 5. Builtin Catalog 的作用

为了让 Workflow 可编辑，内部 `NodeRegistry` 最好暴露成一个面向 UI / API 的 `Builtin Catalog`。

Catalog 不只是返回 key，还应该返回节点元数据，例如：

```json
[
  {
    "key": "builtin:intake",
    "stage": "INTAKE",
    "description": "Summarize task input",
    "config_schema": {},
    "capabilities": [],
    "output_artifacts": ["INTAKE_SUMMARY"]
  },
  {
    "key": "builtin:agent_implement_cli",
    "stage": "IMPLEMENT",
    "description": "Generate patch using local agent CLI",
    "config_schema": {
      "allowed_paths": "list[str]",
      "backend": "LocalCliBackendConfig"
    },
    "capabilities": ["llm.call", "process.exec"],
    "output_artifacts": ["DIFF_PREVIEW", "IMPLEMENT_RESULT"]
  }
]
```

前端可以基于这个 catalog 实现：

```text
左侧节点库：展示可用 builtin 节点
中间 DAG 编辑器：拖拽节点、连线、替换节点
右侧配置面板：根据 config_schema 自动生成表单
```

---

## 6. Workflow 校验要求

Workflow 一旦可编辑，校验必须成为保存前和运行前的核心步骤。

至少需要校验：

```text
1. node.uses 是否存在于 NodeRegistry
2. node.with 是否符合该 builtin 的 Pydantic config schema
3. entrypoint 是否存在
4. edges 指向的 node id 是否存在
5. 如果当前只支持 DAG，需要检查不能有环
6. 是否存在不可达节点
7. 节点 capabilities 是否被 workflow permissions 授权
8. filesystem.write 是否覆盖 agent/apply_patch 可能写入的路径
9. process.exec 类型节点是否在 commands.allow 中
10. artifact 输入输出是否满足后续节点需求
```

已有的 `validate_workflow(...)` 可以继续扩展，成为统一校验入口：

```text
保存草稿前校验
发布 workflow version 前校验
运行任务前校验
```

---

## 7. 运行时应使用 Workflow 快照

不要让正在运行的任务直接读取“最新 workflow”。

推荐模型是：

```text
Workflow Draft
  ↓ 编辑
Validate
  ↓
Publish Workflow Version
  ↓
Run Task with Workflow Version Snapshot
```

任务启动时绑定一个不可变版本，例如：

```text
workflow_id = "code-change"
workflow_version = 3
```

并保存完整快照：

```text
task.workflow_snapshot_json = version 3 的完整 WorkflowDefinition
```

这样即使用户后来编辑并发布了 version 4，也不会影响正在运行的 version 3 任务。

---

## 8. 建议数据模型

可以分成三层：

```text
BuiltinCatalog
WorkflowDefinition / WorkflowDraft
WorkflowVersion
```

数据库结构可以类似：

```text
workflows
  id
  name
  current_version
  created_at
  updated_at

workflow_versions
  id
  workflow_id
  version
  definition_json
  status: draft / published / archived
  created_at

tasks
  id
  workflow_id
  workflow_version
  workflow_snapshot_json
```

其中：

```text
workflow draft = 用户正在编辑的草稿
workflow version = 已发布、可运行、不可变的版本
workflow snapshot = 任务启动时绑定的 workflow 内容
```

---

## 9. 建议 API

第一阶段可以先做文本化编辑，不急着做可视化 DAG。

建议 API：

```text
GET  /builtin-nodes
GET  /workflows/{id}
PUT  /workflows/{id}/draft
POST /workflows/{id}/validate
POST /workflows/{id}/publish
GET  /workflows/{id}/versions
GET  /workflows/{id}/versions/{version}
```

其中：

```text
GET /builtin-nodes
```

返回当前 `NodeRegistry` 暴露出来的 catalog。

```text
POST /workflows/{id}/validate
```

调用 `validate_workflow(...)`，返回 schema、权限、DAG、artifact 等校验结果。

```text
POST /workflows/{id}/publish
```

在校验通过后生成不可变 workflow version。

---

## 10. UI 演进顺序

推荐分阶段实现。

### 第一阶段：文本化 Workflow 编辑器

先支持 YAML/JSON 编辑：

```text
用户编辑 YAML/JSON
  ↓
点击 Validate
  ↓
展示校验错误
  ↓
点击 Publish
```

优点是实现快，能尽早验证 workflow 配置和编译链路。


### 第四阶段：节点分组与 3 Workflow Pipeline

`spec.phases` 只表示单个 Workflow 内部的节点分组 / legacy 展示元数据，不能表示真正的三段式执行。真正的“3 段式 Workflow”应在任务创建时配置为三个独立 Workflow 串联：

```text
Task
  → Workflow A run
  → Workflow B run
  → Workflow C run
```

UI 上，任务创建支持“单 Workflow”和“3 Workflow Pipeline”两种模式；Pipeline 模式用三个有序 selector 选择现有 Workflow 定义。任务详情按 pipeline stage 展示各自的 `workflow_run`、状态、事件和 artifacts。单个 Workflow 的 DAG 编辑器仍只负责编辑该 Workflow 自己的节点、依赖和权限。

### 第二阶段：节点配置表单

基于 builtin catalog 的 `config_schema` 自动生成表单：

```text
选择 builtin
  ↓
读取 config_schema
  ↓
生成 with 配置表单
```

### 第三阶段：可视化 DAG 编辑器

再实现拖拽节点、连线、替换节点：

```text
左侧 builtin 节点库
中间 DAG 画布
右侧节点配置面板
底部校验结果 / 发布按钮
```

---

## 11. 实现顺序建议

建议按以下顺序落地：

```text
1. 暴露 Builtin Catalog API
2. 支持 workflow draft 的读取和保存
3. 支持 validate workflow API
4. 支持 publish workflow version
5. 任务启动时绑定 workflow snapshot
6. 文本化 YAML/JSON 编辑 UI
7. 基于 config_schema 的节点配置表单
8. 可视化 DAG 编辑器
```

这样可以先打通后端模型和运行时安全边界，再逐步增强 UI。

---

## 12. 结论

有了 `BUILTIN` 列表之后，可以把 `WORKFLOW` 做成可编辑、可替换节点 DAG 的配置层。

推荐架构是：

```text
BUILTIN = 可用节点能力库
WORKFLOW = 用户可编辑的 DAG 编排
LangGraph = 运行时编译执行引擎
```

关键原则：

```text
不要让用户编辑 LangGraph 代码；
让用户编辑 Workflow YAML/JSON；
通过 NodeRegistry + validate_workflow + compile_workflow 保证安全、权限、schema 和执行一致性。
```

这样既保留了灵活编排能力，又能维持平台节点权限、artifact 审计、workflow 版本管理和运行时稳定性。

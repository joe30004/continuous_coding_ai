# `builtin:agent_implement` 与可替换 Agent Backend 设计

本文记录关于 `builtin:agent_implement` 的实现讨论：当前节点如何工作、为什么会出现 `anthropic` 包依赖错误、是否可以调用本地 Claude CLI，以及如何把 CLI 调用抽象成可替换 backend，以便后续支持 Codex CLI、Gemini CLI 或内部 agent。

---

## 1. 背景

项目中的 `builtin:*` 节点不是 YAML 中的脚本，而是注册到 `NodeRegistry` 的平台能力。Workflow YAML 只声明节点类型和配置，例如：

```yaml
- id: implement
  uses: builtin:agent_implement
  with:
    allowed_paths:
      - "src/**"
```

运行时链路大致是：

```text
Workflow YAML
  ↓
WorkflowNodeSpec.uses = "builtin:agent_implement"
  ↓
NodeRegistry.get("builtin:agent_implement")
  ↓
compile_workflow(...)
  ↓
LangGraph StateGraph.add_node(...)
  ↓
node_fn(state, config, runtime)
```

因此，一个 builtin 节点通常由三部分组成：

```text
1. Pydantic config schema
2. node function: (state, config, runtime) -> new_state
3. 在 current_graph.py 中注册到 NodeRegistry
```

---

## 2. `builtin:agent_implement` 的推荐职责

`builtin:agent_implement` 不建议直接修改文件。推荐职责是：

```text
根据 task state 和 config 构造 prompt
  ↓
调用某个 agent backend 生成 unified diff
  ↓
解析 diff，得到 touched files
  ↓
检查 allowed_paths
  ↓
检查 workflow permissions.filesystem.write
  ↓
生成 DIFF_PREVIEW 和 IMPLEMENT_RESULT artifact
  ↓
不修改文件，等待人工确认或后续 apply_patch 节点
```

也就是说，`agent_implement` 应该生成 patch proposal，而不是直接落盘修改。

推荐流程：

```text
builtin:agent_implement
  ↓
builtin:approval_gate
  ↓
builtin:apply_patch
  ↓
builtin:run_command / verify
  ↓
builtin:deliver
```

这样可以保留：

- diff 预览；
- 人工确认；
- artifact 审计；
- 路径权限校验；
- workflow 权限模型；
- 后续失败重试和修复循环。

---

## 3. 当前 `anthropic` SDK 依赖问题

如果 `builtin:agent_implement` 直接使用 Anthropic Python SDK，代码里通常会有：

```python
import anthropic
```

运行环境未安装依赖时，会出现：

```text
RuntimeError: The anthropic package is required for builtin:agent_implement
```

项目可以在 `pyproject.toml` 中声明依赖：

```toml
dependencies = [
  "anthropic>=0.116",
]
```

但运行环境仍需要安装：

```bash
pip install -e .
```

如果还要开发依赖：

```bash
pip install -e ".[dev]"
```

同时 SDK 调用还需要可用的 Claude API 凭据，例如：

```bash
export ANTHROPIC_API_KEY=...
```

或者使用 SDK 支持的 OAuth profile / Anthropic CLI 登录态。

---

## 4. 是否可以调用本地 Claude CLI？

可以。技术上可以将 `agent_implement` 改为通过 `subprocess` 调用本机 Claude CLI，例如：

```bash
claude -p "Return only a unified diff ..."
```

这样可以复用本地 Claude CLI 的登录态和配置，也可以避免 Python 环境缺少 `anthropic` 包的问题。

但直接在 `agent_implement` 里写死 `claude` 命令不是最佳设计。原因是后续可能需要替换为：

```text
Claude CLI
Codex CLI
Gemini CLI
内部 agent CLI
远程 agent service
Anthropic SDK
```

因此推荐把“如何调用 agent”抽成单独 backend 层。

---

## 5. Agent Backend 抽象

推荐架构：

```text
builtin:agent_implement
  ↓
AgentPatchBackend
  ↓
anthropic_sdk backend
local_cli backend
future: codex_cli / gemini_cli / internal_agent backend
```

`agent_implement` 只依赖一个统一语义：

> 输入 prompt 和 repo_root，输出 unified diff 文本。

建议目录：

```text
app/platform_nodes/agent_backends/
  __init__.py
  base.py
  anthropic_sdk.py
  local_cli.py
  registry.py
```

基础接口：

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class AgentPatchResponse:
    text: str
    request_id: str | None = None


class AgentPatchBackend(Protocol):
    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        ...
```

这样 `builtin:agent_implement` 的主流程可以保持稳定：

```python
prompt = _build_patch_prompt(state, config, instruction)
backend = build_agent_backend(config.backend, config)
response = backend.generate_patch(prompt=prompt, repo_root=repo_root)

patch_text = _extract_unified_diff(response.text)
patched_files = generic._parse_unified_patch(patch_text, repo_root)
touched_files = sorted(patched_files)
```

---

## 6. 通用 Local CLI Backend

不要把 CLI 后端命名成 `ClaudeCliBackend`。推荐命名为 `LocalCliBackend`，因为它可以运行任何符合约定的本地 agent CLI。

示例实现：

```python
import subprocess
from pathlib import Path

from app.platform_nodes.agent_backends.base import AgentPatchResponse


class LocalCliBackend:
    def __init__(
        self,
        *,
        command: list[str],
        timeout_seconds: int,
    ) -> None:
        self.command = command
        self.timeout_seconds = timeout_seconds

    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        completed = subprocess.run(
            [*self.command, prompt],
            cwd=str(repo_root),
            text=True,
            capture_output=True,
            timeout=self.timeout_seconds,
            shell=False,
            check=False,
        )

        if completed.returncode != 0:
            raise RuntimeError(
                "Agent CLI failed: "
                f"{completed.stderr.strip() or completed.stdout.strip()}"
            )

        text = completed.stdout.strip()
        if not text:
            raise RuntimeError("Agent CLI returned empty output")

        return AgentPatchResponse(text=text)
```

Claude CLI 可以配置为：

```yaml
backend:
  type: local_cli
  command:
    - claude
    - -p
  timeout_seconds: 600
```

未来如果换成 Codex CLI，可以配置为：

```yaml
backend:
  type: local_cli
  command:
    - codex
    - exec
    - --print
  timeout_seconds: 600
```

具体命令参数以实际 CLI 支持的非交互模式为准。

---

## 7. `AgentImplementConfig` 实现结构

当前实现把 SDK 和 CLI 拆成两个 builtin schema，而不是让同一个 `builtin:agent_implement` 同时接受两个 backend。这样可以保持 `NodeRegistry.capabilities` 的静态权限表达准确。

```python
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class AnthropicSdkBackendConfig(BaseModel):
    type: Literal["anthropic_sdk"] = "anthropic_sdk"

    model_config = ConfigDict(extra="forbid")


class LocalCliBackendConfig(BaseModel):
    type: Literal["local_cli"] = "local_cli"
    command: list[str] = Field(min_length=1)
    timeout_seconds: int = Field(default=600, gt=0, le=3600)

    model_config = ConfigDict(extra="forbid")


class AgentImplementBaseConfig(BaseModel):
    instruction: str | None = None
    allowed_paths: list[str] = Field(min_length=1)
    model: str = "claude-opus-4-8"
    effort: EffortLevel = "high"
    max_tokens: int = Field(default=64000, gt=0, le=128000)
    context_artifact_limit: int = Field(default=5, ge=0, le=20)

    model_config = ConfigDict(extra="forbid")


class AgentImplementConfig(AgentImplementBaseConfig):
    backend: AnthropicSdkBackendConfig = Field(default_factory=AnthropicSdkBackendConfig)


class AgentImplementCliConfig(AgentImplementBaseConfig):
    backend: LocalCliBackendConfig
```

SDK workflow YAML 继续使用 `builtin:agent_implement`，不写 `backend` 也会默认使用 `anthropic_sdk`：

```yaml
- id: implement
  uses: builtin:agent_implement
  with:
    instruction: "{{ task.description }}"
    allowed_paths:
      - "app/**"
      - "tests/**"
```

CLI workflow YAML 使用独立的 `builtin:agent_implement_cli`，并显式配置本地命令：

```yaml
- id: implement
  uses: builtin:agent_implement_cli
  with:
    backend:
      type: local_cli
      command:
        - claude
        - -p
      timeout_seconds: 600
    instruction: "{{ task.description }}"
    allowed_paths:
      - "app/**"
      - "tests/**"
```

---

## 8. 是否拆分 `builtin:agent_implement_cli`

如果同一个 `builtin:agent_implement` 同时支持 SDK 和 CLI，会出现权限表达问题：

```text
SDK backend 需要：llm.call
CLI backend 需要：llm.call + process.exec
```

而当前 Node Registry 的 `capabilities` 是注册时固定的，不是按 `with.backend.type` 动态计算的。因此有两种方案。

### 方案 A：同一个 builtin 支持多个 backend

```text
builtin:agent_implement
```

优点：

- workflow 简单；
- 只维护一个节点类型。

缺点：

- validator 很难从 `capabilities` 层面精确表达 CLI 会启动本地进程；
- UI 和审计上不容易一眼看出是 SDK 调用还是本地进程调用。

### 方案 B：拆分注册，但复用内部逻辑

```text
builtin:agent_implement       # 默认 anthropic_sdk
builtin:agent_implement_cli   # 默认 local_cli
```

注册时区分 capabilities：

```python
registry.register(
    key="builtin:agent_implement",
    stage="IMPLEMENT",
    artifact_type="IMPLEMENT_RESULT",
    node_fn=agent.agent_implement,
    config_schema=agent.AgentImplementConfig,
    capabilities=("llm.call",),
    side_effect_level="external",
    output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
)

registry.register(
    key="builtin:agent_implement_cli",
    stage="IMPLEMENT",
    artifact_type="IMPLEMENT_RESULT",
    node_fn=agent.agent_implement_cli,
    config_schema=agent.AgentImplementCliConfig,
    capabilities=("llm.call", "process.exec"),
    side_effect_level="external",
    output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
)
```

推荐方案 B，原因是：

- 权限更清晰；
- UI 和审计更直观；
- validator 可以要求 `spec.permissions.commands.allow`；
- 后续限制 CLI 命令、超时、并发更容易。

---

## 9. CLI backend 的权限与安全要求

无论本地 CLI 是 Claude CLI、Codex CLI 还是内部 agent CLI，都应遵守以下规则：

1. CLI 必须支持非交互模式，不能等待登录、确认或 TTY 输入。
2. 必须设置 timeout，防止 workflow/worker 被挂起。
3. 使用 `subprocess.run(..., shell=False)`，不要拼 shell 字符串。
4. CLI prompt 必须要求：

   ```text
   Return only a unified diff.
   Do not modify files directly.
   Use paths relative to the project root.
   ```

5. CLI 输出必须经过 `_extract_unified_diff` 和 `_parse_unified_patch`。
6. 每个 touched file 必须检查 `allowed_paths` 和 `filesystem.write`。
7. CLI 不应绕过 `DIFF_PREVIEW`、`approval_gate`、`apply_patch`。
8. stdout/stderr 应限长并进入 artifact/log redaction 流程。
9. Windows 环境下 CLI 可执行名可能是 `claude.cmd` 或绝对路径，应允许配置。
10. 生产服务默认仍推荐 SDK/API 后端，本地 CLI 更适合作为开发、演示或受控自托管模式。

---

## 10. 示例 workflow

### 10.1 使用 Anthropic SDK 后端

```yaml
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: code-change-sdk
  version: 1
  name: SDK Agent Implement
spec:
  entrypoint: implement
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "src/**"
        - "tests/**"
  nodes:
    - id: implement
      uses: builtin:agent_implement
      with:
        backend:
          type: anthropic_sdk
        instruction: "{{ task.description }}"
        allowed_paths:
          - "src/**"
          - "tests/**"
```

### 10.2 使用本地 Claude CLI 后端

```yaml
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: code-change-local-cli
  version: 1
  name: Local CLI Agent Implement
spec:
  entrypoint: implement
  permissions:
    llm:
      allow: true
    filesystem:
      write:
        - "src/**"
        - "tests/**"
    commands:
      allow:
        - argv: ["claude"]
  nodes:
    - id: implement
      uses: builtin:agent_implement_cli
      with:
        backend:
          type: local_cli
          command:
            - claude
            - -p
          timeout_seconds: 600
        instruction: "{{ task.description }}"
        allowed_paths:
          - "src/**"
          - "tests/**"
```

### 10.3 将本地 CLI 替换为 Codex

```yaml
backend:
  type: local_cli
  command:
    - codex
    - exec
    - --print
  timeout_seconds: 600
```

如果 Codex CLI 的参数和 Claude CLI 差异较大，但仍然满足“stdin/prompt 输入、stdout 输出 unified diff”，则无需新增节点类型，只改 backend 配置即可。

---

## 11. 结论

推荐原则：

> `builtin:agent_implement` 不应该知道自己调用的是 Claude CLI、Codex CLI 还是 Anthropic SDK；它只应该依赖一个“输入 prompt，输出 unified diff”的统一 backend 接口。

短期可以先实现：

```text
anthropic_sdk backend
local_cli backend
```

中期可以增加：

```text
backend registry
backend_ref / project-level backend profile
builtin:agent_implement_cli
```

长期可以扩展：

```text
codex_cli backend
remote_agent backend
managed_agent backend
internal_agent backend
```

这样 workflow、UI、权限审计和节点主流程都保持稳定，具体 agent 实现可以随时替换。

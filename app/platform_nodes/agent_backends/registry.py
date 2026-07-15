from dataclasses import dataclass
from typing import Any

from app.platform_nodes.agent_backends.anthropic_sdk import AnthropicSdkBackend
from app.platform_nodes.agent_backends.base import (
    AgentBackendError,
    AgentPatchBackend,
    AgentTextBackend,
)
from app.platform_nodes.agent_backends.local_cli import LocalCliBackend
from app.platform_nodes.agent_backends.profiles import (
    DEFAULT_LOCAL_CLI_TIMEOUT_SECONDS,
    resolve_local_cli_backend_config,
)
from app.platform_nodes.runtime_limits import resolve_runtime_limits


@dataclass(frozen=True)
class BackendCatalogEntry:
    type: str
    title: str
    description: str
    capabilities: tuple[str, ...]
    builtin_node_key: str
    config_schema: dict[str, Any]
    example_config: dict[str, Any]
    workflow_example: str


def list_agent_backend_catalog(
    *,
    config_schemas: dict[str, dict[str, Any]],
) -> list[BackendCatalogEntry]:
    return [
        BackendCatalogEntry(
            type="anthropic_sdk",
            title="Anthropic SDK",
            description=(
                "Call Claude through the Anthropic Python SDK for agent text generation. "
                "Supports timeout_seconds overrides."
            ),
            capabilities=("llm.call",),
            builtin_node_key="builtin:agent_implement",
            config_schema=config_schemas.get("anthropic_sdk", {}),
            example_config={"type": "anthropic_sdk", "timeout_seconds": 1800},
            workflow_example='''spec:
  defaults:
    agent_backend:
      type: anthropic_sdk
      timeout_seconds: 1800
  nodes:
    - id: implement
      uses: builtin:agent_implement
      with:
        backend:
          type: anthropic_sdk
          timeout_seconds: 2400
        instruction: "{{ task.description }}"
        allowed_paths:
          - "src/**"
          - "tests/**"''',
        ),
        BackendCatalogEntry(
            type="local_cli",
            title="Local CLI",
            description=(
                "Run an allowlisted local agent CLI profile or command in non-interactive "
                "mode and read the generated text from stdout. Supports timeout_seconds "
                "overrides and profile/global timeout defaults."
            ),
            capabilities=("llm.call", "process.exec"),
            builtin_node_key="builtin:agent_implement",
            config_schema=config_schemas.get("local_cli", {}),
            example_config={
                "type": "local_cli",
                "profile": "claude_patch",
                "timeout_seconds": 600,
            },
            workflow_example='''spec:
  defaults:
    agent_backend:
      type: local_cli
      profile: claude_patch
      timeout_seconds: 1800
  permissions:
    commands:
      allow:
        - profile: claude_patch
  nodes:
    - id: implement
      uses: builtin:agent_implement
      with:
        backend:
          type: local_cli
          profile: claude_patch
          timeout_seconds: 2400
        instruction: "{{ task.description }}"
        allowed_paths:
          - "src/**"
          - "tests/**"''',
        ),
    ]


def build_agent_text_backend(
    config: Any,
    *,
    system_prompt: str,
    output_label: str,
) -> AgentTextBackend:
    backend_config = config.backend
    backend_type = backend_config.type
    runtime_limits = resolve_runtime_limits()
    default_timeout_seconds = (
        runtime_limits.agent_backend_timeout_seconds or DEFAULT_LOCAL_CLI_TIMEOUT_SECONDS
    )
    if backend_type == "anthropic_sdk":
        return AnthropicSdkBackend(
            model=config.model,
            effort=config.effort,
            max_tokens=config.max_tokens,
            system_prompt=system_prompt,
            output_label=output_label,
            timeout_seconds=backend_config.timeout_seconds or default_timeout_seconds,
        )
    if backend_type == "local_cli":
        resolved = resolve_local_cli_backend_config(
            backend_config,
            default_timeout_seconds=default_timeout_seconds,
        )
        return LocalCliBackend(
            command=resolved.command,
            timeout_seconds=resolved.timeout_seconds,
            system_prompt=system_prompt,
        )
    raise AgentBackendError(f"Unknown agent backend type: {backend_type}")


def build_agent_patch_backend(
    config: Any,
    *,
    system_prompt: str,
    output_label: str,
) -> AgentPatchBackend:
    backend = build_agent_text_backend(
        config,
        system_prompt=system_prompt,
        output_label=output_label,
    )
    return backend

from typing import Any

from app.platform_nodes.agent_backends.anthropic_sdk import AnthropicSdkBackend
from app.platform_nodes.agent_backends.base import AgentBackendError, AgentPatchBackend
from app.platform_nodes.agent_backends.local_cli import LocalCliBackend


def build_agent_patch_backend(
    config: Any,
    *,
    system_prompt: str,
    output_label: str,
) -> AgentPatchBackend:
    backend_config = config.backend
    backend_type = backend_config.type
    if backend_type == "anthropic_sdk":
        return AnthropicSdkBackend(
            model=config.model,
            effort=config.effort,
            max_tokens=config.max_tokens,
            system_prompt=system_prompt,
            output_label=output_label,
        )
    if backend_type == "local_cli":
        return LocalCliBackend(
            command=backend_config.command,
            timeout_seconds=backend_config.timeout_seconds,
        )
    raise AgentBackendError(f"Unknown agent backend type: {backend_type}")

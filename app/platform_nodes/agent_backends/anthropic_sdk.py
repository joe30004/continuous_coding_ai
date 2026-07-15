import time
from pathlib import Path
from typing import Any

from app.platform_nodes.agent_backends.base import (
    AgentBackendEmptyOutputError,
    AgentBackendError,
    AgentBackendTimeoutError,
    AgentPatchResponse,
    AgentTextResponse,
    AgentUsage,
)


def _usage_value(usage: Any, name: str) -> int:
    value = getattr(usage, name, None)
    if value is None and isinstance(usage, dict):
        value = usage.get(name)
    return int(value or 0)


def _usage_raw(usage: Any) -> dict[str, Any] | None:
    if usage is None:
        return None
    if isinstance(usage, dict):
        return dict(usage)
    model_dump = getattr(usage, "model_dump", None)
    if callable(model_dump):
        return model_dump(mode="json")
    return {
        key: value
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        )
        if (value := getattr(usage, key, None)) is not None
    }


class AnthropicSdkBackend:
    def __init__(
        self,
        *,
        model: str,
        effort: str,
        max_tokens: int,
        system_prompt: str,
        output_label: str,
        timeout_seconds: int,
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.system_prompt = system_prompt
        self.output_label = output_label
        self.timeout_seconds = timeout_seconds

    def generate(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentTextResponse:
        del repo_root
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - exercised only without dependency installed
            raise AgentBackendError(
                "The anthropic package is required for Claude agent builtins"
            ) from exc

        client = anthropic.Anthropic(
            timeout=float(self.timeout_seconds),
            max_retries=0,
        )
        started_at = time.monotonic()
        try:
            with client.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                system=self.system_prompt,
                thinking={"type": "adaptive"},
                output_config={"effort": self.effort},
                messages=[{"role": "user", "content": prompt}],
            ) as stream:
                message = stream.get_final_message()
        except anthropic.APITimeoutError as exc:
            raise AgentBackendTimeoutError(
                f"Anthropic SDK backend timed out after {self.timeout_seconds} seconds"
            ) from exc
        latency_seconds = time.monotonic() - started_at

        request_id = getattr(message, "_request_id", None)
        usage = getattr(message, "usage", None)
        agent_usage = AgentUsage(
            backend="anthropic_sdk",
            model=self.model,
            effort=self.effort,
            max_tokens=self.max_tokens,
            input_tokens=_usage_value(usage, "input_tokens"),
            output_tokens=_usage_value(usage, "output_tokens"),
            cache_creation_tokens=_usage_value(usage, "cache_creation_input_tokens"),
            cache_read_tokens=_usage_value(usage, "cache_read_input_tokens"),
            stop_reason=getattr(message, "stop_reason", None),
            request_id=request_id,
            latency_seconds=latency_seconds,
            timeout_seconds=self.timeout_seconds,
            raw=_usage_raw(usage),
        )

        if message.stop_reason == "refusal":
            raise AgentBackendError(f"Claude refused to generate a {self.output_label}")

        text_blocks = [block.text for block in message.content if block.type == "text"]
        text = "\n".join(text_blocks).strip()
        if not text:
            raise AgentBackendEmptyOutputError(f"Claude did not return a {self.output_label}")
        return AgentTextResponse(text=text, request_id=request_id, usage=agent_usage)

    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        return self.generate(prompt=prompt, repo_root=repo_root)

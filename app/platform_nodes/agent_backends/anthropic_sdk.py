from pathlib import Path

from app.platform_nodes.agent_backends.base import (
    AgentBackendEmptyOutputError,
    AgentBackendError,
    AgentPatchResponse,
    AgentTextResponse,
)


class AnthropicSdkBackend:
    def __init__(
        self,
        *,
        model: str,
        effort: str,
        max_tokens: int,
        system_prompt: str,
        output_label: str,
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.system_prompt = system_prompt
        self.output_label = output_label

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

        client = anthropic.Anthropic()
        with client.messages.stream(
            model=self.model,
            max_tokens=self.max_tokens,
            system=self.system_prompt,
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            message = stream.get_final_message()

        if message.stop_reason == "refusal":
            raise AgentBackendError(f"Claude refused to generate a {self.output_label}")

        text_blocks = [block.text for block in message.content if block.type == "text"]
        text = "\n".join(text_blocks).strip()
        if not text:
            raise AgentBackendEmptyOutputError(f"Claude did not return a {self.output_label}")
        return AgentTextResponse(text=text, request_id=getattr(message, "_request_id", None))

    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        return self.generate(prompt=prompt, repo_root=repo_root)

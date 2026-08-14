from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


class AgentBackendError(RuntimeError):
    """Base error for agent backend failures."""

    def __init__(self, *args: object, diagnostics: dict[str, Any] | None = None) -> None:
        super().__init__(*args)
        self.diagnostics = dict(diagnostics or {})


class AgentBackendTimeoutError(AgentBackendError):
    """Raised when an agent backend exceeds its configured timeout."""


class AgentBackendCleanupTimeoutError(AgentBackendTimeoutError):
    """Raised when bounded agent process-tree cleanup does not complete."""


class AgentBackendEmptyOutputError(AgentBackendError):
    """Raised when an agent backend returns no text output."""


@dataclass(frozen=True)
class AgentUsage:
    backend: str
    model: str | None = None
    effort: str | None = None
    max_tokens: int | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    stop_reason: str | None = None
    request_id: str | None = None
    latency_seconds: float | None = None
    command: list[str] | None = None
    timeout_seconds: int | None = None
    exit_code: int | None = None
    stdout_bytes: int | None = None
    stderr_bytes: int | None = None
    raw: dict[str, Any] | None = None

    @property
    def total_tokens(self) -> int:
        return max(0, self.input_tokens) + max(0, self.output_tokens)

    def to_metadata(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {"backend": self.backend}
        for key, value in {
            "model": self.model,
            "effort": self.effort,
            "max_tokens": self.max_tokens,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "total_tokens": self.total_tokens,
            "stop_reason": self.stop_reason,
            "request_id": self.request_id,
            "latency_seconds": self.latency_seconds,
            "command": self.command,
            "timeout_seconds": self.timeout_seconds,
            "exit_code": self.exit_code,
            "stdout_bytes": self.stdout_bytes,
            "stderr_bytes": self.stderr_bytes,
            "raw": self.raw,
        }.items():
            if value is not None:
                metadata[key] = value
        return metadata


@dataclass(frozen=True)
class AgentTextResponse:
    text: str
    request_id: str | None = None
    usage: AgentUsage | None = None


AgentPatchResponse = AgentTextResponse


class AgentTextBackend(Protocol):
    def generate(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentTextResponse:
        ...


class AgentPatchBackend(AgentTextBackend, Protocol):
    def generate_patch(
        self,
        *,
        prompt: str,
        repo_root: Path,
    ) -> AgentPatchResponse:
        ...

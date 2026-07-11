from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class AgentBackendError(RuntimeError):
    """Base error for agent backend failures."""


class AgentBackendTimeoutError(AgentBackendError):
    """Raised when an agent backend exceeds its configured timeout."""


class AgentBackendEmptyOutputError(AgentBackendError):
    """Raised when an agent backend returns no text output."""


@dataclass(frozen=True)
class AgentTextResponse:
    text: str
    request_id: str | None = None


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

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class AnthropicSdkBackendConfig(BaseModel):
    type: Literal["anthropic_sdk"] = "anthropic_sdk"
    timeout_seconds: int | None = Field(
        default=None,
        ge=1,
        le=3600,
        description=(
            "Maximum wall-clock seconds for a single Claude backend request. "
            "Overrides workflow and global runtime defaults when set."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class LocalCliBackendConfig(BaseModel):
    type: Literal["local_cli"] = "local_cli"
    profile: str | None = None
    command: list[str] | None = Field(default=None, min_length=1)
    timeout_seconds: int | None = Field(
        default=None,
        ge=1,
        le=3600,
        description=(
            "Maximum wall-clock seconds for the local agent CLI process. "
            "Overrides workflow, profile, and global runtime defaults when set."
        ),
    )

    model_config = ConfigDict(extra="forbid")


AgentBackendConfig = Annotated[
    AnthropicSdkBackendConfig | LocalCliBackendConfig,
    Field(discriminator="type"),
]

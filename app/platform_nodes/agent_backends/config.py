from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class AnthropicSdkBackendConfig(BaseModel):
    type: Literal["anthropic_sdk"] = "anthropic_sdk"

    model_config = ConfigDict(extra="forbid")


class LocalCliBackendConfig(BaseModel):
    type: Literal["local_cli"] = "local_cli"
    command: list[str] = Field(default_factory=lambda: ["claude", "-p"], min_length=1)
    timeout_seconds: int = Field(default=600, gt=0, le=3600)

    model_config = ConfigDict(extra="forbid")


AgentBackendConfig = Annotated[
    AnthropicSdkBackendConfig | LocalCliBackendConfig,
    Field(discriminator="type"),
]

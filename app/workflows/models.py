from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class WorkflowMetadata(BaseModel):
    id: str
    version: int | str
    name: str
    description: str | None = None
    category: str = "default"
    pinned: bool = False

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, value: object) -> str:
        if value is None:
            return "default"
        category = str(value).strip()
        return category or "default"

    model_config = ConfigDict(extra="forbid")


class WorkflowPhaseSpec(BaseModel):
    id: str
    name: str
    description: str | None = None
    order: int | None = None

    model_config = ConfigDict(extra="forbid")


class WorkflowNodeSpec(BaseModel):
    id: str
    uses: str
    needs: list[str] = Field(default_factory=list)
    phase: str | None = None
    config: dict[str, Any] = Field(default_factory=dict, alias="with")

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class WorkflowAgentBackendDefault(BaseModel):
    type: Literal["local_cli"] = "local_cli"
    command: list[str] = Field(min_length=1)
    timeout_seconds: int = Field(default=600, gt=0, le=3600)

    model_config = ConfigDict(extra="forbid")


class WorkflowDefaultsSpec(BaseModel):
    agent_backend: WorkflowAgentBackendDefault | None = None

    model_config = ConfigDict(extra="forbid")


class WorkflowSpec(BaseModel):
    entrypoint: str
    nodes: list[WorkflowNodeSpec]
    inputs: dict[str, Any] = Field(default_factory=dict)
    permissions: dict[str, Any] = Field(default_factory=dict)
    defaults: WorkflowDefaultsSpec = Field(default_factory=WorkflowDefaultsSpec)
    phases: list[WorkflowPhaseSpec] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class WorkflowDefinition(BaseModel):
    api_version: Literal["task-manager/v1"] = Field(alias="apiVersion")
    kind: Literal["Workflow"]
    metadata: WorkflowMetadata
    spec: WorkflowSpec

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

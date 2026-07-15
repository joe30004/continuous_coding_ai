from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.workflows.isolation import normalize_declared_paths

CapabilityName = Literal[
    "dependencies",
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
]
WorkflowTaskType = Literal[
    "analysis",
    "docs_tests",
    "code",
    "dependency",
    "release",
    "deployment",
    "pipeline",
]

from app.platform_nodes.agent_backends import AgentBackendConfig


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


class WorkflowDefaultsSpec(BaseModel):
    agent_backend: AgentBackendConfig | None = None

    model_config = ConfigDict(extra="forbid")


class WorkflowIsolationSpec(BaseModel):
    task_type: WorkflowTaskType | None = None
    code_modification: bool | None = None
    capability_locks: list[CapabilityName] = Field(default_factory=list)
    affected_paths: list[str] = Field(default_factory=list)
    human_gate_required: bool = False

    @field_validator("capability_locks")
    @classmethod
    def dedupe_capability_locks(cls, value: list[CapabilityName]) -> list[CapabilityName]:
        return list(dict.fromkeys(value))

    @field_validator("affected_paths")
    @classmethod
    def normalize_affected_paths(cls, value: list[str]) -> list[str]:
        return normalize_declared_paths(value)

    model_config = ConfigDict(extra="forbid")


class WorkflowSpec(BaseModel):
    entrypoint: str
    nodes: list[WorkflowNodeSpec]
    inputs: dict[str, Any] = Field(default_factory=dict)
    permissions: dict[str, Any] = Field(default_factory=dict)
    defaults: WorkflowDefaultsSpec = Field(default_factory=WorkflowDefaultsSpec)
    phases: list[WorkflowPhaseSpec] = Field(default_factory=list)
    isolation: WorkflowIsolationSpec | None = None

    model_config = ConfigDict(extra="forbid")


class WorkflowDefinition(BaseModel):
    api_version: Literal["task-manager/v1"] = Field(alias="apiVersion")
    kind: Literal["Workflow"]
    metadata: WorkflowMetadata
    spec: WorkflowSpec

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

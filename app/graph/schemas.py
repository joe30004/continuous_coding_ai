from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class GraphArtifact(BaseModel):
    type: str
    name: str
    payload: dict[str, Any]


class GraphResult(BaseModel):
    task_id: str
    status: Literal["SUCCEEDED", "FAILED"]
    artifacts: list[GraphArtifact]

    model_config = ConfigDict(extra="forbid")

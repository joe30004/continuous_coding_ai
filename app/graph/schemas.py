from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

GRAPH_SCHEMA_VERSION = 1

GraphStage = Literal["INTAKE", "EXPLORE", "PLAN", "IMPLEMENT", "VERIFY", "DELIVER"]
GraphStageStatus = Literal["STARTED", "COMPLETED", "FAILED", "SKIPPED"]
GraphRunStatus = Literal["SUCCEEDED", "FAILED"]

STAGE_STATUS_STARTED = "STARTED"
STAGE_STATUS_COMPLETED = "COMPLETED"
STAGE_STATUS_FAILED = "FAILED"
STAGE_STATUS_SKIPPED = "SKIPPED"

ARTIFACT_STAGE_BY_TYPE: dict[str, GraphStage] = {
    "INTAKE_SUMMARY": "INTAKE",
    "EXPLORE_REPORT": "EXPLORE",
    "IMPLEMENT_PLAN": "PLAN",
    "DIFF_PREVIEW": "IMPLEMENT",
    "IMPLEMENT_RESULT": "IMPLEMENT",
    "COMMAND_OUTPUT": "VERIFY",
    "VERIFY_RESULT": "VERIFY",
    "DELIVERY_REPORT": "DELIVER",
}


class GraphArtifact(BaseModel):
    schema_version: int = GRAPH_SCHEMA_VERSION
    stage: GraphStage
    stage_status: GraphStageStatus
    sequence: int
    type: str
    name: str
    payload: dict[str, Any]


class GraphResult(BaseModel):
    task_id: str
    status: GraphRunStatus
    artifacts: list[GraphArtifact]

    model_config = ConfigDict(extra="forbid")

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

GRAPH_SCHEMA_VERSION = 1

GraphStage = Literal["INTAKE", "EXPLORE", "PLAN", "IMPLEMENT", "VERIFY", "DELIVER"]
GraphStageStatus = Literal["STARTED", "COMPLETED", "FAILED", "SKIPPED"]
GraphRunStatus = Literal["SUCCEEDED", "FAILED", "WAITING_FOR_APPROVAL", "NEEDS_HUMAN"]

STAGE_STATUS_STARTED = "STARTED"
STAGE_STATUS_COMPLETED = "COMPLETED"
STAGE_STATUS_FAILED = "FAILED"
STAGE_STATUS_SKIPPED = "SKIPPED"

ARTIFACT_STAGE_BY_TYPE: dict[str, GraphStage] = {
    "INTAKE_SUMMARY": "INTAKE",
    "EXPLORE_REPORT": "EXPLORE",
    "IMPLEMENT_PLAN": "PLAN",
    "IMPLEMENTATION_PLAN": "PLAN",
    "REQUIREMENT_PACKAGE": "PLAN",
    "NOOP_RESULT": "PLAN",
    "SWITCH_RESULT": "PLAN",
    "JOIN_RESULT": "PLAN",
    "MAP_RESULT": "PLAN",
    "SUSPEND_REQUEST": "PLAN",
    "MANUAL_APPROVAL_REQUEST": "PLAN",
    "DIFF_PREVIEW": "IMPLEMENT",
    "IMPLEMENT_RESULT": "IMPLEMENT",
    "PATCH_SET": "IMPLEMENT",
    "HTTP_RESPONSE": "IMPLEMENT",
    "WORKTREE_CREATED": "IMPLEMENT",
    "GIT_CHECKOUT_RESULT": "IMPLEMENT",
    "ARTIFACT_UPLOAD_RESULT": "IMPLEMENT",
    "ARTIFACT_DOWNLOAD_RESULT": "IMPLEMENT",
    "COMMAND_OUTPUT": "VERIFY",
    "VERIFY_RESULT": "VERIFY",
    "TEST_RESULT": "VERIFY",
    "LINT_RESULT": "VERIFY",
    "TYPECHECK_RESULT": "VERIFY",
    "FAILURE_ANALYSIS": "VERIFY",
    "REPAIR_PLAN": "VERIFY",
    "FIX_ATTEMPT_LOG": "VERIFY",
    "AGENT_REVIEW_RESULT": "VERIFY",
    "DEBUG_INFO": "VERIFY",
    "DIFF_REVIEW_PACKAGE": "VERIFY",
    "INTEGRATION_ARBITER_REPORT": "VERIFY",
    "HUMAN_GATE_REQUEST": "PLAN",
    "GIT_COMMIT_CREATED": "DELIVER",
    "PR_RESULT": "DELIVER",
    "MERGE_RESULT": "DELIVER",
    "DEPLOYMENT_RESULT": "DELIVER",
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

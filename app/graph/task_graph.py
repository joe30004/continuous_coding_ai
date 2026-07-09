from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app.graph.schemas import (
    GRAPH_SCHEMA_VERSION,
    STAGE_STATUS_COMPLETED,
    STAGE_STATUS_FAILED,
    GraphArtifact,
    GraphResult,
    GraphStage,
    GraphStageStatus,
)
from app.graph.verify_command import run_verification_command


class TaskGraphState(TypedDict):
    task_id: str
    title: str
    description: str
    current_stage: str
    artifacts: list[dict[str, Any]]
    status: str


def preview_field(label: str, value: Any) -> dict[str, Any]:
    return {"label": label, "value": value}


def _artifact_payload(
    *,
    stage: GraphStage,
    stage_status: GraphStageStatus,
    summary: str,
    preview_fields: list[dict[str, Any]],
    values: dict[str, Any],
    ui_title: str,
) -> dict[str, Any]:
    return {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "stage": stage,
        "stage_status": stage_status,
        "summary": summary,
        **values,
        "ui": {
            "title": ui_title,
            "preview_fields": preview_fields,
        },
    }


def _append_artifact(
    state: TaskGraphState,
    *,
    stage: GraphStage,
    artifact_type: str,
    name: str,
    payload: dict[str, Any],
    stage_status: GraphStageStatus = STAGE_STATUS_COMPLETED,
) -> TaskGraphState:
    sequence = len(state["artifacts"]) + 1
    normalized_payload = {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "stage": stage,
        "stage_status": stage_status,
        **payload,
    }
    return {
        **state,
        "current_stage": stage,
        "artifacts": [
            *state["artifacts"],
            {
                "schema_version": GRAPH_SCHEMA_VERSION,
                "stage": stage,
                "stage_status": stage_status,
                "sequence": sequence,
                "type": artifact_type,
                "name": name,
                "payload": normalized_payload,
            },
        ],
    }


def intake(state: TaskGraphState) -> TaskGraphState:
    normalized_request = state["description"].strip()
    return _append_artifact(
        state,
        stage="INTAKE",
        artifact_type="INTAKE_SUMMARY",
        name="Intake summary",
        payload=_artifact_payload(
            stage="INTAKE",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Captured task requirement.",
            ui_title="Intake summary",
            values={
                "normalized_request": normalized_request,
                "title": state["title"],
            },
            preview_fields=[
                preview_field("Title", state["title"]),
                preview_field("Request", normalized_request),
            ],
        ),
    )


def explore(state: TaskGraphState) -> TaskGraphState:
    relevant_areas: list[str] = []
    risks = ["No real repository exploration in MVP."]
    return _append_artifact(
        state,
        stage="EXPLORE",
        artifact_type="EXPLORE_REPORT",
        name="Explore report",
        payload=_artifact_payload(
            stage="EXPLORE",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Stub exploration completed.",
            ui_title="Explore report",
            values={
                "relevant_areas": relevant_areas,
                "risks": risks,
            },
            preview_fields=[
                preview_field("Relevant areas", ", ".join(relevant_areas) or "None yet"),
                preview_field("Risks", ", ".join(risks)),
            ],
        ),
    )


def plan(state: TaskGraphState) -> TaskGraphState:
    steps = [
        "Understand request",
        "Identify relevant code",
        "Implement change",
        "Run verification",
        "Deliver summary",
    ]
    return _append_artifact(
        state,
        stage="PLAN",
        artifact_type="IMPLEMENT_PLAN",
        name="Implementation plan",
        payload=_artifact_payload(
            stage="PLAN",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Stub implementation plan generated.",
            ui_title="Implementation plan",
            values={"steps": steps},
            preview_fields=[
                preview_field("Step count", len(steps)),
                preview_field("Next step", steps[0]),
            ],
        ),
    )


def verify(state: TaskGraphState) -> TaskGraphState:
    verification_payload = run_verification_command()
    passed = bool(verification_payload["passed"])
    stage_status = STAGE_STATUS_COMPLETED if passed else STAGE_STATUS_FAILED
    summary = "Verification passed." if passed else "Verification failed."
    payload = _artifact_payload(
        stage="VERIFY",
        stage_status=stage_status,
        summary=summary,
        ui_title="Verification result",
        values=verification_payload,
        preview_fields=[
            preview_field("Passed", passed),
            preview_field("Exit code", verification_payload.get("exit_code")),
            preview_field("Command", verification_payload.get("command")),
        ],
    )
    next_state = _append_artifact(
        state,
        stage="VERIFY",
        stage_status=stage_status,
        artifact_type="VERIFY_RESULT",
        name="Verification result",
        payload=payload,
    )
    status = "SUCCEEDED" if passed else "FAILED"
    return {**next_state, "status": status}


def deliver(state: TaskGraphState) -> TaskGraphState:
    status = state["status"]
    summary = f"Task graph completed with status {status}."
    next_state = _append_artifact(
        state,
        stage="DELIVER",
        artifact_type="DELIVERY_REPORT",
        name="Delivery report",
        payload=_artifact_payload(
            stage="DELIVER",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=summary,
            ui_title="Delivery report",
            values={
                "status": status,
                "task_status": status,
            },
            preview_fields=[
                preview_field("Task status", status),
            ],
        ),
    )
    return {**next_state, "status": status}


def build_task_graph():
    graph = StateGraph(TaskGraphState)
    graph.add_node("intake", intake)
    graph.add_node("explore", explore)
    graph.add_node("plan", plan)
    graph.add_node("verify", verify)
    graph.add_node("deliver", deliver)

    graph.set_entry_point("intake")
    graph.add_edge("intake", "explore")
    graph.add_edge("explore", "plan")
    graph.add_edge("plan", "verify")
    graph.add_edge("verify", "deliver")
    graph.add_edge("deliver", END)
    return graph.compile()


def run_task_graph(*, task_id: str, title: str, description: str) -> GraphResult:
    initial_state: TaskGraphState = {
        "task_id": task_id,
        "title": title,
        "description": description,
        "current_stage": "START",
        "artifacts": [],
        "status": "RUNNING",
    }
    result = build_task_graph().invoke(initial_state)
    return GraphResult(
        task_id=task_id,
        status=result["status"],
        artifacts=[GraphArtifact.model_validate(artifact) for artifact in result["artifacts"]],
    )

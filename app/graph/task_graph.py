from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app.graph.schemas import GraphArtifact, GraphResult
from app.graph.verify_command import run_verification_command


class TaskGraphState(TypedDict):
    task_id: str
    title: str
    description: str
    current_step: str
    artifacts: list[dict[str, Any]]
    status: str


def _append_artifact(
    state: TaskGraphState,
    *,
    step: str,
    artifact_type: str,
    name: str,
    payload: dict[str, Any],
) -> TaskGraphState:
    return {
        **state,
        "current_step": step,
        "artifacts": [
            *state["artifacts"],
            {"type": artifact_type, "name": name, "payload": payload},
        ],
    }


def intake(state: TaskGraphState) -> TaskGraphState:
    return _append_artifact(
        state,
        step="INTAKE",
        artifact_type="INTAKE_SUMMARY",
        name="Intake summary",
        payload={
            "summary": "Captured task requirement.",
            "normalized_request": state["description"].strip(),
            "title": state["title"],
        },
    )


def explore(state: TaskGraphState) -> TaskGraphState:
    return _append_artifact(
        state,
        step="EXPLORE",
        artifact_type="EXPLORE_REPORT",
        name="Explore report",
        payload={
            "summary": "Stub exploration completed.",
            "relevant_areas": [],
            "risks": ["No real repository exploration in MVP."],
        },
    )


def plan(state: TaskGraphState) -> TaskGraphState:
    return _append_artifact(
        state,
        step="PLAN",
        artifact_type="IMPLEMENT_PLAN",
        name="Implementation plan",
        payload={
            "summary": "Stub implementation plan generated.",
            "steps": [
                "Understand request",
                "Identify relevant code",
                "Implement change",
                "Run verification",
                "Deliver summary",
            ],
        },
    )


def verify(state: TaskGraphState) -> TaskGraphState:
    payload = run_verification_command()
    next_state = _append_artifact(
        state,
        step="VERIFY",
        artifact_type="VERIFY_RESULT",
        name="Verification result",
        payload=payload,
    )
    status = "SUCCEEDED" if payload["passed"] else "FAILED"
    return {**next_state, "status": status}


def deliver(state: TaskGraphState) -> TaskGraphState:
    status = state["status"]
    next_state = _append_artifact(
        state,
        step="DELIVER",
        artifact_type="DELIVERY_REPORT",
        name="Delivery report",
        payload={
            "summary": f"Task graph completed with status {status}.",
            "status": status,
        },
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
        "current_step": "START",
        "artifacts": [],
        "status": "RUNNING",
    }
    result = build_task_graph().invoke(initial_state)
    return GraphResult(
        task_id=task_id,
        status=result["status"],
        artifacts=[GraphArtifact.model_validate(artifact) for artifact in result["artifacts"]],
    )

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app.graph.schemas import (
    ARTIFACT_STAGE_BY_TYPE,
    GRAPH_SCHEMA_VERSION,
    STAGE_STATUS_COMPLETED,
    STAGE_STATUS_FAILED,
    GraphArtifact,
    GraphResult,
    GraphStage,
    GraphStageStatus,
)
from app.graph.verify_command import run_verification_command
from app.workflows.models import WorkflowDefinition


class TaskGraphState(TypedDict):
    task_id: str
    title: str
    description: str
    project: dict[str, Any]
    current_stage: str
    artifacts: list[dict[str, Any]]
    status: str


@dataclass(frozen=True)
class GraphStepEvent:
    task_id: str
    stage: GraphStage
    stage_status: GraphStageStatus
    sequence: int
    artifact_type: str
    node_id: str | None = None
    node_type: str | None = None


@dataclass(frozen=True)
class GraphSideEffectEvent:
    task_id: str
    workflow_run_id: str
    node_id: str
    node_type: str
    side_effect_type: str
    idempotency_key: str
    attempt: int
    input: dict[str, Any]


@dataclass(frozen=True)
class GraphCallbacks:
    on_step_started: Callable[[GraphStepEvent], None] | None = None
    on_artifact_completed: Callable[[GraphArtifact], None] | None = None
    on_step_failed: Callable[[GraphStepEvent, BaseException], None] | None = None
    on_step_completed: Callable[[GraphStepEvent], None] | None = None
    get_completed_side_effect: Callable[[GraphSideEffectEvent], dict[str, Any] | None] | None = None
    on_side_effect_started: Callable[[GraphSideEffectEvent], None] | None = None
    on_side_effect_completed: Callable[[GraphSideEffectEvent, dict[str, Any]], None] | None = None
    on_side_effect_failed: Callable[[GraphSideEffectEvent, BaseException], None] | None = None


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


def _artifact_validation_errors(
    *,
    artifact_type: str,
    stage: GraphStage,
    stage_status: GraphStageStatus,
    payload: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    expected_stage = ARTIFACT_STAGE_BY_TYPE.get(artifact_type)
    if expected_stage is not None and expected_stage != stage:
        errors.append(f"Artifact type {artifact_type} is expected in stage {expected_stage}.")
    if payload.get("schema_version") != GRAPH_SCHEMA_VERSION:
        errors.append("Artifact payload schema_version did not match the current graph schema version.")
    if payload.get("stage") != stage:
        errors.append("Artifact payload stage did not match the artifact stage.")
    if payload.get("stage_status") != stage_status:
        errors.append("Artifact payload stage_status did not match the artifact stage_status.")
    if not str(payload.get("summary") or "").strip():
        errors.append("Artifact payload summary is missing.")
    return errors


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
    validation_errors = _artifact_validation_errors(
        artifact_type=artifact_type,
        stage=stage,
        stage_status=stage_status,
        payload=normalized_payload,
    )
    normalized_payload.setdefault("artifact_type", artifact_type)
    normalized_payload.setdefault("task_id", state["task_id"])
    normalized_payload.setdefault("validation_errors", validation_errors)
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
    project = state["project"]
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
                "project": {
                    "id": project.get("id"),
                    "name": project.get("name"),
                    "repo_path": project.get("repo_path"),
                    "default_branch": project.get("default_branch"),
                },
            },
            preview_fields=[
                preview_field("Title", state["title"]),
                preview_field("Request", normalized_request),
                preview_field("Project", project.get("name")),
                preview_field("Repo path", project.get("repo_path")),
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
    project = state["project"]
    if project.get("repo_path"):
        verification_payload = run_verification_command(
            project.get("verify_command"),
            cwd=project.get("repo_path"),
            timeout_seconds=project.get("verify_timeout_seconds"),
        )
    else:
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


NodeFunction = Callable[[TaskGraphState], TaskGraphState]

NODE_DEFINITIONS: tuple[tuple[str, GraphStage, str, NodeFunction], ...] = (
    ("intake", "INTAKE", "INTAKE_SUMMARY", intake),
    ("explore", "EXPLORE", "EXPLORE_REPORT", explore),
    ("plan", "PLAN", "IMPLEMENT_PLAN", plan),
    ("verify", "VERIFY", "VERIFY_RESULT", verify),
    ("deliver", "DELIVER", "DELIVERY_REPORT", deliver),
)


def _step_event(
    state: TaskGraphState,
    *,
    stage: GraphStage,
    stage_status: GraphStageStatus,
    artifact_type: str,
    node_id: str | None = None,
    node_type: str | None = None,
) -> GraphStepEvent:
    return GraphStepEvent(
        task_id=state["task_id"],
        stage=stage,
        stage_status=stage_status,
        sequence=len(state["artifacts"]) + 1,
        artifact_type=artifact_type,
        node_id=node_id,
        node_type=node_type,
    )


def _wrap_node(
    node_fn: NodeFunction,
    *,
    stage: GraphStage,
    artifact_type: str,
    callbacks: GraphCallbacks | None,
) -> NodeFunction:
    def wrapped(state: TaskGraphState) -> TaskGraphState:
        started_event = _step_event(
            state,
            stage=stage,
            stage_status="STARTED",
            artifact_type=artifact_type,
        )
        if callbacks and callbacks.on_step_started:
            callbacks.on_step_started(started_event)

        artifact_count = len(state["artifacts"])
        try:
            next_state = node_fn(state)
        except BaseException as exc:
            failed_event = GraphStepEvent(
                task_id=started_event.task_id,
                stage=started_event.stage,
                stage_status="FAILED",
                sequence=started_event.sequence,
                artifact_type=started_event.artifact_type,
                node_id=started_event.node_id,
                node_type=started_event.node_type,
            )
            if callbacks and callbacks.on_step_failed:
                callbacks.on_step_failed(failed_event, exc)
            raise

        if callbacks and callbacks.on_artifact_completed:
            for artifact in next_state["artifacts"][artifact_count:]:
                callbacks.on_artifact_completed(GraphArtifact.model_validate(artifact))
        if callbacks and callbacks.on_step_completed:
            callbacks.on_step_completed(
                GraphStepEvent(
                    task_id=started_event.task_id,
                    stage=started_event.stage,
                    stage_status="COMPLETED",
                    sequence=started_event.sequence,
                    artifact_type=started_event.artifact_type,
                    node_id=started_event.node_id,
                    node_type=started_event.node_type,
                )
            )
        return next_state

    return wrapped


DEFAULT_NODE_DEFINITIONS = NODE_DEFINITIONS


def build_task_graph(
    callbacks: GraphCallbacks | None = None,
    workflow: WorkflowDefinition | None = None,
    entrypoint: str | None = None,
    runtime_context: dict[str, Any] | None = None,
):
    if workflow is None and NODE_DEFINITIONS != DEFAULT_NODE_DEFINITIONS:
        return _build_legacy_task_graph(callbacks=callbacks)

    from app.platform_nodes.builtins.current_graph import build_default_registry
    from app.workflows.compiler import compile_workflow
    from app.workflows.loader import load_default_workflow

    return compile_workflow(
        workflow or load_default_workflow(),
        build_default_registry(),
        callbacks=callbacks,
        entrypoint=entrypoint,
        runtime_context=runtime_context,
    )


def _build_legacy_task_graph(callbacks: GraphCallbacks | None = None):
    graph = StateGraph(TaskGraphState)
    for node_name, stage, artifact_type, node_fn in NODE_DEFINITIONS:
        graph.add_node(
            node_name,
            _wrap_node(node_fn, stage=stage, artifact_type=artifact_type, callbacks=callbacks),
        )

    graph.set_entry_point("intake")
    graph.add_edge("intake", "explore")
    graph.add_edge("explore", "plan")
    graph.add_edge("plan", "verify")
    graph.add_edge("verify", "deliver")
    graph.add_edge("deliver", END)
    return graph.compile()


def run_task_graph(
    *,
    task_id: str,
    title: str,
    description: str,
    project: dict[str, Any] | None = None,
    workflow: WorkflowDefinition | None = None,
    callbacks: GraphCallbacks | None = None,
    initial_artifacts: list[dict[str, Any]] | None = None,
    entrypoint: str | None = None,
    initial_status: str = "RUNNING",
    runtime_context: dict[str, Any] | None = None,
) -> GraphResult:
    initial_state: TaskGraphState = {
        "task_id": task_id,
        "title": title,
        "description": description,
        "project": project or {},
        "current_stage": "START",
        "artifacts": list(initial_artifacts or []),
        "status": initial_status,
    }
    result = build_task_graph(
        callbacks=callbacks,
        workflow=workflow,
        entrypoint=entrypoint,
        runtime_context=runtime_context,
    ).invoke(initial_state)
    return GraphResult(
        task_id=task_id,
        status=result["status"],
        artifacts=[GraphArtifact.model_validate(artifact) for artifact in result["artifacts"]],
    )

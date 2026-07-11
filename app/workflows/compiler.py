from collections import defaultdict
from typing import Any

from langgraph.graph import END, StateGraph

from app.graph.schemas import GraphArtifact
from app.graph.task_graph import GraphCallbacks, GraphStepEvent, TaskGraphState
from app.platform_nodes.registry import NodeRegistry
from app.workflows.models import WorkflowDefinition, WorkflowNodeSpec
from app.workflows.validator import resolve_node_config, validate_workflow


def compile_workflow(
    workflow: WorkflowDefinition,
    registry: NodeRegistry,
    callbacks: GraphCallbacks | None = None,
):
    validate_workflow(workflow, registry)

    graph = StateGraph(TaskGraphState)
    runtime = {"permissions": workflow.spec.permissions}
    for node in workflow.spec.nodes:
        registration = registry.get(node.uses)
        config = registration.config_schema.model_validate(resolve_node_config(workflow, node))
        graph.add_node(
            node.id,
            _wrap_registered_node(
                registration.node_fn,
                config=config,
                runtime=runtime,
                stage=registration.stage,
                artifact_type=registration.artifact_type,
                node_id=node.id,
                node_type=node.uses,
                callbacks=callbacks,
            ),
        )

    graph.set_entry_point(workflow.spec.entrypoint)
    dependents = _dependents(workflow.spec.nodes)
    for node in workflow.spec.nodes:
        for dependent in dependents[node.id]:
            graph.add_edge(node.id, dependent)
        if not dependents[node.id]:
            graph.add_edge(node.id, END)

    return graph.compile()


def _dependents(nodes: list[WorkflowNodeSpec]) -> dict[str, list[str]]:
    dependents: dict[str, list[str]] = defaultdict(list)
    node_positions = {node.id: index for index, node in enumerate(nodes)}
    for node in nodes:
        dependents.setdefault(node.id, [])
        for need in node.needs:
            dependents[need].append(node.id)
    for node_id in dependents:
        dependents[node_id].sort(key=node_positions.__getitem__)
    return dependents


def _annotate_new_artifacts(
    state: TaskGraphState,
    *,
    artifact_count: int,
    node_id: str,
    node_type: str,
) -> TaskGraphState:
    artifacts = list(state["artifacts"])
    changed = False
    for index in range(artifact_count, len(artifacts)):
        artifact = artifacts[index]
        payload = dict(artifact.get("payload", {}))
        if payload.get("node_id") == node_id and payload.get("node_type") == node_type:
            continue
        payload.update({"node_id": node_id, "node_type": node_type})
        artifacts[index] = {**artifact, "payload": payload}
        changed = True
    if not changed:
        return state
    return {**state, "artifacts": artifacts}


def _step_event(
    state: TaskGraphState,
    *,
    stage: str,
    stage_status: str,
    artifact_type: str,
    node_id: str,
    node_type: str,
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


def _wrap_registered_node(
    node_fn,
    *,
    config,
    runtime: dict[str, Any],
    stage: str,
    artifact_type: str,
    node_id: str,
    node_type: str,
    callbacks: GraphCallbacks | None,
):
    def wrapped(state: TaskGraphState) -> TaskGraphState:
        started_event = _step_event(
            state,
            stage=stage,
            stage_status="STARTED",
            artifact_type=artifact_type,
            node_id=node_id,
            node_type=node_type,
        )
        if callbacks and callbacks.on_step_started:
            callbacks.on_step_started(started_event)

        artifact_count = len(state["artifacts"])
        try:
            next_state = node_fn(state, config, runtime)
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

        next_state = _annotate_new_artifacts(
            next_state,
            artifact_count=artifact_count,
            node_id=node_id,
            node_type=node_type,
        )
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

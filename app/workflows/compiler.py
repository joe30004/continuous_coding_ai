import time
from collections import defaultdict
from copy import deepcopy
from typing import Any

from langgraph.graph import END, StateGraph

from app.graph.schemas import GraphArtifact
from app.graph.task_graph import (
    GraphCallbacks,
    GraphSideEffectEvent,
    GraphStepEvent,
    TaskGraphState,
)
from app.observability.logging import get_logger, log_event
from app.platform_nodes.registry import NodeRegistry
from app.workflows.isolation import patterns_cover
from app.workflows.models import WorkflowDefinition, WorkflowNodeSpec
from app.workflows.validator import resolve_node_config, validate_workflow

logger = get_logger(__name__)


class NodeFailedWithState(Exception):
    def __init__(self, state: TaskGraphState, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.state = state
        self.cause = cause


def compile_workflow(
    workflow: WorkflowDefinition,
    registry: NodeRegistry,
    callbacks: GraphCallbacks | None = None,
    entrypoint: str | None = None,
    runtime_context: dict[str, Any] | None = None,
):
    validate_workflow(workflow, registry)
    node_ids = {node.id for node in workflow.spec.nodes}
    if entrypoint is not None and entrypoint not in node_ids:
        raise ValueError(f"Workflow resume entrypoint not found: {entrypoint}")

    graph = StateGraph(TaskGraphState)
    workflow_permissions = deepcopy(workflow.spec.permissions)
    permissions = deepcopy(workflow.spec.permissions)
    execution_scope = (runtime_context or {}).get("execution_scope")
    if isinstance(execution_scope, dict) and execution_scope.get("required"):
        filesystem = permissions.setdefault("filesystem", {})
        filesystem["write"] = list(execution_scope.get("write_allow") or [])
        filesystem["write_deny"] = list(execution_scope.get("write_deny") or [])
        requested_read = list(
            execution_scope.get("review_allow")
            or execution_scope.get("review_paths")
            or []
        )
        workflow_read_maximum = workflow_permissions.get("filesystem", {}).get("read") or workflow_permissions.get("filesystem", {}).get("write", [])
        filesystem["read"] = [
            pattern
            for pattern in requested_read
            if patterns_cover(workflow_read_maximum, pattern, case_sensitive=bool(execution_scope.get("case_sensitive", True)))
        ]
        filesystem["read_deny"] = list(execution_scope.get("review_deny") or [])
        filesystem["case_sensitive"] = bool(execution_scope.get("case_sensitive", True))
    runtime = {
        **(runtime_context or {}),
        "permissions": permissions,
        "workflow_permissions": workflow_permissions,
        "execution_scope": execution_scope,
    }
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
                side_effect_level=registration.side_effect_level,
                node_id=node.id,
                node_type=node.uses,
                callbacks=callbacks,
            ),
        )

    graph.set_entry_point(entrypoint or workflow.spec.entrypoint)
    dependents = _dependents(workflow.spec.nodes)
    for node in workflow.spec.nodes:
        graph.add_conditional_edges(
            node.id,
            _next_node_or_end(dependents[node.id]),
        )

    return graph.compile()


def _next_node_or_end(dependents: list[str]):
    def route(state: TaskGraphState) -> str:
        if state.get("status") in {"FAILED", "NEEDS_HUMAN", "WAITING_FOR_APPROVAL"} or not dependents:
            return END
        return dependents[0]

    return route


def next_node_after(workflow: WorkflowDefinition, node_id: str) -> str | None:
    node_ids = {node.id for node in workflow.spec.nodes}
    if node_id not in node_ids:
        raise ValueError(f"Workflow node not found: {node_id}")
    dependents = _dependents(workflow.spec.nodes)
    downstream = dependents.get(node_id, [])
    return downstream[0] if downstream else None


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


def _side_effect_event(
    state: TaskGraphState,
    *,
    node_id: str,
    node_type: str,
    side_effect_level: str,
    config: Any,
) -> GraphSideEffectEvent | None:
    if side_effect_level == "none":
        return None
    workflow_run_id = state.get("project", {}).get("workflow_run_id")
    if not isinstance(workflow_run_id, str) or not workflow_run_id:
        return None
    input_payload = {
        "node_type": node_type,
        "config": config.model_dump(mode="json") if hasattr(config, "model_dump") else str(config),
    }
    return GraphSideEffectEvent(
        task_id=state["task_id"],
        workflow_run_id=workflow_run_id,
        node_id=node_id,
        node_type=node_type,
        side_effect_type=node_type,
        idempotency_key=":".join((workflow_run_id, node_id, "1", node_type)),
        attempt=1,
        input=input_payload,
    )


def _state_from_completed_side_effect(
    state: TaskGraphState,
    result: dict[str, Any],
) -> TaskGraphState:
    stored_state = result.get("state") if isinstance(result, dict) else None
    if isinstance(stored_state, dict):
        return stored_state
    return state


def _duration_ms(started_at: float) -> float:
    return round((time.monotonic() - started_at) * 1000, 3)


def _node_log_fields(
    state: TaskGraphState,
    *,
    node_id: str,
    node_type: str,
    stage: str,
    artifact_type: str,
    side_effect_level: str,
    artifact_count: int,
) -> dict[str, Any]:
    project = state.get("project", {})
    workflow_run_id = project.get("workflow_run_id") if isinstance(project, dict) else None
    return {
        "task_id": state["task_id"],
        "workflow_run_id": workflow_run_id,
        "node_id": node_id,
        "node_type": node_type,
        "stage": stage,
        "artifact_type": artifact_type,
        "side_effect_level": side_effect_level,
        "artifact_count": artifact_count,
    }


def _wrap_registered_node(
    node_fn,
    *,
    config,
    runtime: dict[str, Any],
    stage: str,
    artifact_type: str,
    side_effect_level: str,
    node_id: str,
    node_type: str,
    callbacks: GraphCallbacks | None,
):
    def wrapped(state: TaskGraphState) -> TaskGraphState:
        started_at = time.monotonic()
        artifact_count = len(state["artifacts"])
        fields = _node_log_fields(
            state,
            node_id=node_id,
            node_type=node_type,
            stage=stage,
            artifact_type=artifact_type,
            side_effect_level=side_effect_level,
            artifact_count=artifact_count,
        )
        log_event(logger, "graph.node.started", **fields)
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

        side_effect_event = _side_effect_event(
            state,
            node_id=node_id,
            node_type=node_type,
            side_effect_level=side_effect_level,
            config=config,
        )
        completed_side_effect = None
        try:
            if side_effect_event and callbacks and callbacks.on_side_effect_started:
                log_event(
                    logger,
                    "graph.side_effect.started",
                    **fields,
                    side_effect_type=side_effect_event.side_effect_type,
                    idempotency_key=side_effect_event.idempotency_key,
                    attempt=side_effect_event.attempt,
                )
                callbacks.on_side_effect_started(side_effect_event)
            if side_effect_event and callbacks and callbacks.get_completed_side_effect:
                completed_side_effect = callbacks.get_completed_side_effect(side_effect_event)
            if completed_side_effect is not None:
                log_event(
                    logger,
                    "graph.side_effect.reused",
                    **fields,
                    side_effect_type=side_effect_event.side_effect_type,
                    idempotency_key=side_effect_event.idempotency_key,
                    attempt=side_effect_event.attempt,
                )
                next_state = _state_from_completed_side_effect(state, completed_side_effect)
            else:
                next_state = node_fn(state, config, runtime)
                if side_effect_event and callbacks and callbacks.on_side_effect_completed:
                    callbacks.on_side_effect_completed(side_effect_event, {"state": next_state})
                    log_event(
                        logger,
                        "graph.side_effect.completed",
                        **fields,
                        side_effect_type=side_effect_event.side_effect_type,
                        idempotency_key=side_effect_event.idempotency_key,
                        attempt=side_effect_event.attempt,
                    )
        except BaseException as exc:
            reported_exc = exc
            if isinstance(exc, NodeFailedWithState):
                reported_exc = exc.cause
                next_state = _annotate_new_artifacts(
                    exc.state,
                    artifact_count=artifact_count,
                    node_id=node_id,
                    node_type=node_type,
                )
                if callbacks and callbacks.on_artifact_completed:
                    for artifact in next_state["artifacts"][artifact_count:]:
                        callbacks.on_artifact_completed(GraphArtifact.model_validate(artifact))
            if side_effect_event and callbacks and callbacks.on_side_effect_failed:
                callbacks.on_side_effect_failed(side_effect_event, reported_exc)
                log_event(
                    logger,
                    "graph.side_effect.failed",
                    level="warning",
                    **fields,
                    side_effect_type=side_effect_event.side_effect_type,
                    idempotency_key=side_effect_event.idempotency_key,
                    attempt=side_effect_event.attempt,
                    error_type=type(reported_exc).__name__,
                    error=str(reported_exc),
                    duration_ms=_duration_ms(started_at),
                )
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
                callbacks.on_step_failed(failed_event, reported_exc)
            log_event(
                logger,
                "graph.node.failed",
                level="warning",
                **fields,
                error_type=type(reported_exc).__name__,
                error=str(reported_exc),
                duration_ms=_duration_ms(started_at),
            )
            if isinstance(exc, NodeFailedWithState):
                raise reported_exc from exc
            raise

        next_state = _annotate_new_artifacts(
            next_state,
            artifact_count=artifact_count,
            node_id=node_id,
            node_type=node_type,
        )
        new_artifact_count = max(0, len(next_state["artifacts"]) - artifact_count)
        if callbacks and callbacks.on_artifact_completed:
            for artifact in next_state["artifacts"][artifact_count:]:
                callbacks.on_artifact_completed(GraphArtifact.model_validate(artifact))
        if next_state.get("status") == "FAILED":
            failed_exc = RuntimeError("Workflow node returned FAILED status")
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
                callbacks.on_step_failed(failed_event, failed_exc)
            log_event(
                logger,
                "graph.node.returned_failed_status",
                level="warning",
                **fields,
                new_artifact_count=new_artifact_count,
                duration_ms=_duration_ms(started_at),
            )
        else:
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
            log_event(
                logger,
                "graph.node.completed",
                **fields,
                new_artifact_count=new_artifact_count,
                duration_ms=_duration_ms(started_at),
            )
        return next_state

    return wrapped

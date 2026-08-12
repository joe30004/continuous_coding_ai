from __future__ import annotations

import asyncio
from typing import Any

from app.graph.schemas import (
    GRAPH_SCHEMA_VERSION,
    STAGE_STATUS_COMPLETED,
    STAGE_STATUS_FAILED,
    GraphArtifact,
    GraphResult,
    GraphRunStatus,
)
from app.graph.task_graph import GraphCallbacks, GraphStepEvent

_SIMULATED_NODE_ID = "simulated_task_graph"
_SIMULATED_NODE_TYPE = "builtin:simulated_task_graph"
_SIMULATED_ARTIFACT_TYPE = "VERIFY_RESULT"


def _normalize_status(status: str | None) -> GraphRunStatus:
    normalized = (status or "SUCCEEDED").strip().upper()
    if normalized not in {"SUCCEEDED", "FAILED"}:
        raise ValueError(f"Unsupported simulated task graph status: {status}")
    return normalized  # type: ignore[return-value]


def _failed_task_ids(value: str | None) -> set[str]:
    if not value:
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


async def run_simulated_task_graph(
    *,
    task_id: str,
    title: str,
    description: str,
    project: dict[str, Any] | None = None,
    callbacks: GraphCallbacks | None = None,
    workflow: Any = None,
    initial_artifacts: list[dict[str, Any]] | None = None,
    entrypoint: str | None = None,
    initial_status: str = "RUNNING",
    runtime_context: dict[str, Any] | None = None,
    delay_seconds: float = 0.0,
    status: str = "SUCCEEDED",
    failed_task_ids: str | None = None,
) -> GraphResult:
    del workflow, runtime_context
    project_context = project or {}
    artifacts = [GraphArtifact.model_validate(artifact) for artifact in (initial_artifacts or [])]
    requested_status = _normalize_status(status)
    final_status: GraphRunStatus = "FAILED" if task_id in _failed_task_ids(failed_task_ids) else requested_status
    stage_status = STAGE_STATUS_FAILED if final_status == "FAILED" else STAGE_STATUS_COMPLETED
    sequence = len(artifacts) + 1
    event = GraphStepEvent(
        task_id=task_id,
        stage="VERIFY",
        stage_status="STARTED",
        sequence=sequence,
        artifact_type=_SIMULATED_ARTIFACT_TYPE,
        node_id=_SIMULATED_NODE_ID,
        node_type=_SIMULATED_NODE_TYPE,
    )
    if callbacks and callbacks.on_step_started:
        callbacks.on_step_started(event)

    if delay_seconds > 0:
        await asyncio.sleep(delay_seconds)

    artifact = GraphArtifact(
        schema_version=GRAPH_SCHEMA_VERSION,
        stage="VERIFY",
        stage_status=stage_status,
        sequence=sequence,
        type=_SIMULATED_ARTIFACT_TYPE,
        name="Simulated task graph result",
        payload={
            "schema_version": GRAPH_SCHEMA_VERSION,
            "simulated": True,
            "runner_mode": "simulated",
            "task_id": task_id,
            "title": title,
            "description": description,
            "workflow_run_id": project_context.get("workflow_run_id"),
            "pipeline_step_order": project_context.get("pipeline_step_order"),
            "pipeline_step_key": project_context.get("pipeline_step_key"),
            "pipeline_step_name": project_context.get("pipeline_step_name"),
            "entrypoint": entrypoint,
            "initial_status": initial_status,
            "requested_status": requested_status,
            "status": final_status,
            "passed": final_status == "SUCCEEDED",
            "accepted": final_status == "SUCCEEDED",
            "allowed_exit_code": False,
            "summary": f"Simulated task graph completed with status {final_status}.",
            "node_id": _SIMULATED_NODE_ID,
            "node_type": _SIMULATED_NODE_TYPE,
        },
    )
    artifacts.append(artifact)

    if callbacks and callbacks.on_artifact_completed:
        callbacks.on_artifact_completed(artifact)

    completed_event = GraphStepEvent(
        task_id=task_id,
        stage="VERIFY",
        stage_status=stage_status,
        sequence=sequence,
        artifact_type=_SIMULATED_ARTIFACT_TYPE,
        node_id=_SIMULATED_NODE_ID,
        node_type=_SIMULATED_NODE_TYPE,
    )
    if final_status == "FAILED":
        if callbacks and callbacks.on_step_failed:
            callbacks.on_step_failed(completed_event, RuntimeError("Simulated task graph failure"))
    elif callbacks and callbacks.on_step_completed:
        callbacks.on_step_completed(completed_event)

    return GraphResult(task_id=task_id, status=final_status, artifacts=artifacts)

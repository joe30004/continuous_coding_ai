from __future__ import annotations

from typing import Any

from app.platform_nodes.builtins.current_graph import build_default_registry
from app.workflows.isolation import build_materialized_execution_scope
from app.workflows.models import WorkflowDefinition
from app.workflows.validator import validate_workflow


def build_workflow_materialized_execution_scope(
    workflow: WorkflowDefinition,
    isolation: dict[str, Any],
    *,
    materialized: bool,
    case_sensitive: bool,
) -> dict[str, Any] | None:
    if not materialized:
        return None
    registry = build_default_registry()
    validate_workflow(workflow, registry)
    implementation_nodes = [
        node.id
        for node in workflow.spec.nodes
        if "filesystem.write" in registry.get(node.uses).capabilities
    ]
    if not implementation_nodes:
        return None
    filesystem_permissions = workflow.spec.permissions.get("filesystem", {})
    write_maximum = filesystem_permissions.get("write", [])
    read_maximum = filesystem_permissions.get("read", []) or write_maximum
    scope = build_materialized_execution_scope(
        isolation,
        workflow_write_maximum=write_maximum,
        workflow_read_maximum=read_maximum,
        case_sensitive=case_sensitive,
    )
    scope["implementation_nodes"] = implementation_nodes
    return scope

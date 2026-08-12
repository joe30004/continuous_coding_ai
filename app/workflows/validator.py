from collections import defaultdict, deque
from typing import Any

from pydantic import ValidationError

from app.platform_nodes.registry import NodeRegistry
from app.workflows.isolation import (
    normalize_permission_patterns,
    patterns_cover,
)
from app.workflows.models import WorkflowDefinition, WorkflowNodeSpec

BACKEND_AWARE_NODE_KEYS = {
    "builtin:agent_implement",
    "builtin:agent_implement_cli",
    "builtin:agent_implement_in_worktree",
    "builtin:agent_review",
    "builtin:agent_explore",
    "builtin:agent_plan",
    "builtin:requirement_breakdown",
}
HUMAN_GATE_REQUIRED_CAPABILITIES = {
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
}


class WorkflowValidationError(ValueError):
    pass


def validate_workflow(workflow: WorkflowDefinition, registry: NodeRegistry) -> None:
    nodes = workflow.spec.nodes
    if not nodes:
        raise WorkflowValidationError("Workflow must define at least one node")

    resolved_configs = {node.id: resolve_node_config(workflow, node) for node in nodes}

    by_id: dict[str, WorkflowNodeSpec] = {}
    for node in nodes:
        if node.id in by_id:
            raise WorkflowValidationError(f"Duplicate workflow node id: {node.id}")
        by_id[node.id] = node

    if workflow.spec.entrypoint not in by_id:
        raise WorkflowValidationError(f"Workflow entrypoint not found: {workflow.spec.entrypoint}")

    for node in nodes:
        if not registry.has(node.uses):
            raise WorkflowValidationError(f"Unknown node type for {node.id}: {node.uses}")
        missing_needs = [need for need in node.needs if need not in by_id]
        if missing_needs:
            raise WorkflowValidationError(
                f"Node {node.id} depends on missing nodes: {', '.join(missing_needs)}"
            )
        registration = registry.get(node.uses)
        resolved_config = resolved_configs[node.id]
        try:
            parsed_config = registration.config_schema.model_validate(resolved_config)
        except ValidationError as exc:
            raise WorkflowValidationError(f"Invalid config for node {node.id}: {exc}") from exc
        _ensure_capability_permissions(
            node,
            registration.capabilities,
            workflow.spec.permissions,
            parsed_config=parsed_config,
        )
        _ensure_filesystem_path_permissions(
            node,
            workflow.spec.permissions,
            capabilities=registration.capabilities,
            parsed_config=parsed_config,
        )

    _ensure_isolation_policy(workflow)
    _ensure_phase_references(workflow)
    _ensure_acyclic(nodes)
    _ensure_serial(nodes)
    _ensure_reachable_from_entrypoint(workflow.spec.entrypoint, nodes)


def resolve_node_config(workflow: WorkflowDefinition, node: WorkflowNodeSpec) -> dict[str, Any]:
    config = dict(node.config)
    default_backend = workflow.spec.defaults.agent_backend
    if node.uses not in BACKEND_AWARE_NODE_KEYS or default_backend is None:
        return config

    node_backend = config.get("backend")
    if node_backend is not None and not isinstance(node_backend, dict):
        return config

    default_backend_payload = default_backend.model_dump(mode="json")
    default_backend_type = default_backend_payload.get("type")
    node_backend_type = (
        node_backend.get("type", default_backend_type) if node_backend is not None else default_backend_type
    )
    if node_backend_type != default_backend_type:
        return config

    merged_backend = default_backend_payload
    if node_backend is not None:
        merged_backend.update(node_backend)
    config["backend"] = merged_backend
    return config


def _ensure_phase_references(workflow: WorkflowDefinition) -> None:
    phase_ids: set[str] = set()
    duplicates: set[str] = set()
    for phase in workflow.spec.phases:
        if phase.id in phase_ids:
            duplicates.add(phase.id)
        phase_ids.add(phase.id)
    if duplicates:
        raise WorkflowValidationError(f"Duplicate workflow phase id: {', '.join(sorted(duplicates))}")

    if not phase_ids:
        referenced = sorted(node.phase for node in workflow.spec.nodes if node.phase is not None)
        if referenced:
            raise WorkflowValidationError(
                "Workflow node phases require spec.phases definitions: " + ", ".join(referenced)
            )
        return

    missing = sorted({node.phase for node in workflow.spec.nodes if node.phase and node.phase not in phase_ids})
    if missing:
        raise WorkflowValidationError(
            "Workflow node phases reference missing phases: " + ", ".join(missing)
        )


def _ensure_isolation_policy(workflow: WorkflowDefinition) -> None:
    isolation = workflow.spec.isolation
    if isolation is None:
        return
    capabilities = set(isolation.capability_locks)
    gated_capabilities = sorted(capabilities & HUMAN_GATE_REQUIRED_CAPABILITIES)
    if gated_capabilities and not isolation.human_gate_required:
        raise WorkflowValidationError(
            "Workflow isolation capability locks require human_gate_required=true: "
            + ", ".join(gated_capabilities)
        )
    if isolation.human_gate_required and not any(node.uses == "builtin:human_gate" for node in workflow.spec.nodes):
        reason = ", ".join(gated_capabilities) if gated_capabilities else "human_gate_required"
        raise WorkflowValidationError(
            "Workflow isolation human gate policy requires a builtin:human_gate node for: "
            + reason
        )


def _ensure_capability_permissions(
    node: WorkflowNodeSpec,
    capabilities: tuple[str, ...],
    permissions: dict,
    *,
    parsed_config: Any,
) -> None:
    filesystem_permissions = permissions.get("filesystem", {})
    command_permissions = permissions.get("commands", {})
    llm_permissions = permissions.get("llm", {})
    network_permissions = permissions.get("network", {})
    if "filesystem.read" in capabilities and not filesystem_permissions.get("read"):
        raise WorkflowValidationError(f"Node {node.id} requires spec.permissions.filesystem.read")
    if "filesystem.write" in capabilities and not filesystem_permissions.get("write"):
        raise WorkflowValidationError(f"Node {node.id} requires spec.permissions.filesystem.write")
    requires_command = "process.exec" in capabilities or _resolved_backend_type(parsed_config) == "local_cli"
    if requires_command and not command_permissions.get("allow"):
        raise WorkflowValidationError(f"Node {node.id} requires spec.permissions.commands.allow")
    if "network.http" in capabilities and not network_permissions.get("http", {}).get("allow"):
        raise WorkflowValidationError(
            f"Node {node.id} requires spec.permissions.network.http.allow"
        )
    if "llm.call" in capabilities and llm_permissions.get("allow") is not True:
        raise WorkflowValidationError(f"Node {node.id} requires spec.permissions.llm.allow")


def _resolved_backend_type(parsed_config: Any) -> str | None:
    backend = getattr(parsed_config, "backend", None)
    return getattr(backend, "type", None)


def _ensure_filesystem_path_permissions(
    node: WorkflowNodeSpec,
    permissions: dict,
    *,
    capabilities: tuple[str, ...],
    parsed_config: Any,
) -> None:
    filesystem = permissions.get("filesystem", {})
    for permission_name in ("read", "write"):
        try:
            normalize_permission_patterns(filesystem.get(permission_name, []))
        except ValueError as exc:
            raise WorkflowValidationError(
                f"Invalid spec.permissions.filesystem.{permission_name} path: {exc}"
            ) from exc

    allowed_paths = getattr(parsed_config, "allowed_paths", None)
    if not isinstance(allowed_paths, list):
        return
    try:
        normalized_allowed = normalize_permission_patterns(allowed_paths)
    except ValueError as exc:
        raise WorkflowValidationError(
            f"Invalid config for node {node.id}: {exc}"
        ) from exc
    if "filesystem.write" not in capabilities:
        return
    maximums = normalize_permission_patterns(filesystem.get("write", []))
    for pattern in normalized_allowed:
        if pattern == "**/*":
            raise WorkflowValidationError(
                f"Node {node.id} allowed path cannot use repository-wide fallback: {pattern}"
            )
        if not patterns_cover(maximums, pattern):
            raise WorkflowValidationError(
                f"Node {node.id} allowed path exceeds spec.permissions.filesystem.write: {pattern}"
            )


def _ensure_acyclic(nodes: list[WorkflowNodeSpec]) -> None:
    dependency_count = {node.id: len(node.needs) for node in nodes}
    dependents: dict[str, list[str]] = defaultdict(list)
    for node in nodes:
        for need in node.needs:
            dependents[need].append(node.id)

    ready = deque(node_id for node_id, count in dependency_count.items() if count == 0)
    visited = 0
    while ready:
        node_id = ready.popleft()
        visited += 1
        for dependent in dependents[node_id]:
            dependency_count[dependent] -= 1
            if dependency_count[dependent] == 0:
                ready.append(dependent)

    if visited != len(nodes):
        raise WorkflowValidationError("Workflow graph must be acyclic")


def _ensure_serial(nodes: list[WorkflowNodeSpec]) -> None:
    dependents: dict[str, list[str]] = defaultdict(list)
    for node in nodes:
        for need in node.needs:
            dependents[need].append(node.id)

    branching_nodes = sorted(
        node_id for node_id, node_dependents in dependents.items() if len(node_dependents) > 1
    )
    fan_in_nodes = sorted(node.id for node in nodes if len(node.needs) > 1)
    if branching_nodes or fan_in_nodes:
        details = []
        if branching_nodes:
            details.append(f"branching nodes: {', '.join(branching_nodes)}")
        if fan_in_nodes:
            details.append(f"fan-in nodes: {', '.join(fan_in_nodes)}")
        raise WorkflowValidationError(
            "MVP workflow execution only supports serial node chains; " + "; ".join(details)
        )


def _ensure_reachable_from_entrypoint(entrypoint: str, nodes: list[WorkflowNodeSpec]) -> None:
    dependents: dict[str, list[str]] = defaultdict(list)
    for node in nodes:
        for need in node.needs:
            dependents[need].append(node.id)

    reachable: set[str] = set()
    stack = [entrypoint]
    while stack:
        node_id = stack.pop()
        if node_id in reachable:
            continue
        reachable.add(node_id)
        stack.extend(dependents[node_id])

    unreachable = sorted(node.id for node in nodes if node.id not in reachable)
    if unreachable:
        raise WorkflowValidationError(
            f"Workflow nodes are not reachable from entrypoint: {', '.join(unreachable)}"
        )

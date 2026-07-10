from app.graph import task_graph
from app.platform_nodes.builtins import agent, generic
from app.platform_nodes.registry import EmptyNodeConfig, NodeRegistry


def _legacy_node(node_fn):
    def wrapped(state, _config: EmptyNodeConfig, _runtime: dict):
        return node_fn(state)

    return wrapped


def register_current_graph_nodes(registry: NodeRegistry) -> None:
    registry.register(
        key="builtin:intake",
        stage="INTAKE",
        artifact_type="INTAKE_SUMMARY",
        node_fn=_legacy_node(task_graph.intake),
        output_artifacts=("INTAKE_SUMMARY",),
    )
    registry.register(
        key="builtin:explore",
        stage="EXPLORE",
        artifact_type="EXPLORE_REPORT",
        node_fn=_legacy_node(task_graph.explore),
        output_artifacts=("EXPLORE_REPORT",),
    )
    registry.register(
        key="builtin:plan",
        stage="PLAN",
        artifact_type="IMPLEMENT_PLAN",
        node_fn=_legacy_node(task_graph.plan),
        output_artifacts=("IMPLEMENT_PLAN",),
    )
    registry.register(
        key="builtin:verify",
        stage="VERIFY",
        artifact_type="VERIFY_RESULT",
        node_fn=_legacy_node(task_graph.verify),
        output_artifacts=("VERIFY_RESULT",),
    )
    registry.register(
        key="builtin:deliver",
        stage="DELIVER",
        artifact_type="DELIVERY_REPORT",
        node_fn=_legacy_node(task_graph.deliver),
        output_artifacts=("DELIVERY_REPORT",),
    )
    registry.register(
        key="builtin:write_files",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=generic.write_files,
        config_schema=generic.WriteFilesConfig,
        capabilities=("filesystem.write",),
        side_effect_level="write",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
    )
    registry.register(
        key="builtin:apply_patch",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=generic.apply_patch,
        config_schema=generic.ApplyPatchConfig,
        capabilities=("filesystem.write",),
        side_effect_level="write",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
    )
    registry.register(
        key="builtin:run_command",
        stage="VERIFY",
        artifact_type="COMMAND_OUTPUT",
        node_fn=generic.run_command,
        config_schema=generic.RunCommandConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("COMMAND_OUTPUT",),
    )
    registry.register(
        key="builtin:agent_implement",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=agent.agent_implement,
        config_schema=agent.AgentImplementConfig,
        capabilities=("llm.call",),
        side_effect_level="external",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
    )


def build_default_registry() -> NodeRegistry:
    registry = NodeRegistry()
    register_current_graph_nodes(registry)
    return registry

from app.graph import task_graph
from app.platform_nodes.registry import NodeRegistry


def register_current_graph_nodes(registry: NodeRegistry) -> None:
    registry.register(
        key="builtin:intake",
        stage="INTAKE",
        artifact_type="INTAKE_SUMMARY",
        node_fn=task_graph.intake,
        output_artifacts=("INTAKE_SUMMARY",),
    )
    registry.register(
        key="builtin:explore",
        stage="EXPLORE",
        artifact_type="EXPLORE_REPORT",
        node_fn=task_graph.explore,
        output_artifacts=("EXPLORE_REPORT",),
    )
    registry.register(
        key="builtin:plan",
        stage="PLAN",
        artifact_type="IMPLEMENT_PLAN",
        node_fn=task_graph.plan,
        output_artifacts=("IMPLEMENT_PLAN",),
    )
    registry.register(
        key="builtin:verify",
        stage="VERIFY",
        artifact_type="VERIFY_RESULT",
        node_fn=task_graph.verify,
        output_artifacts=("VERIFY_RESULT",),
    )
    registry.register(
        key="builtin:deliver",
        stage="DELIVER",
        artifact_type="DELIVERY_REPORT",
        node_fn=task_graph.deliver,
        output_artifacts=("DELIVERY_REPORT",),
    )


def build_default_registry() -> NodeRegistry:
    registry = NodeRegistry()
    register_current_graph_nodes(registry)
    return registry

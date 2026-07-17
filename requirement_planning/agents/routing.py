from dataclasses import dataclass

from requirement_planning.core import RequirementSize


@dataclass(frozen=True)
class AgentRoute:
    use_agent: bool = False
    requirement_analyzer: bool = False
    complexity_judge: bool = False
    plan_generator: bool = False
    plan_reviewer: bool = False
    require_human_approval: bool = False


@dataclass(frozen=True)
class AgentRoutingPolicy:
    routes_by_size: dict[RequirementSize, AgentRoute]


def default_agent_routing_policy() -> AgentRoutingPolicy:
    return AgentRoutingPolicy(
        routes_by_size={
            "XS": AgentRoute(),
            "S": AgentRoute(),
            "M": AgentRoute(
                use_agent=True,
                requirement_analyzer=True,
                plan_generator=True,
            ),
            "L": AgentRoute(
                use_agent=True,
                requirement_analyzer=True,
                complexity_judge=True,
                plan_generator=True,
                plan_reviewer=True,
            ),
            "XL": AgentRoute(
                use_agent=True,
                requirement_analyzer=True,
                complexity_judge=True,
                plan_generator=True,
                plan_reviewer=True,
                require_human_approval=True,
            ),
        }
    )


def route_for_size(
    size: RequirementSize,
    policy: AgentRoutingPolicy | None = None,
) -> AgentRoute:
    resolved_policy = policy or default_agent_routing_policy()
    return resolved_policy.routes_by_size.get(size, AgentRoute())

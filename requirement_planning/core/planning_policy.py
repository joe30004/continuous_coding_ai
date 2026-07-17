from .types import DecompositionStrategy, PlanningPolicy, RequirementSize


def default_planning_policy() -> PlanningPolicy:
    return PlanningPolicy(
        score_size_ranges=(
            (0, 2, "XS"),
            (3, 5, "S"),
            (6, 9, "M"),
            (10, 14, "L"),
            (15, None, "XL"),
        ),
        size_strategy_map={
            "XS": "direct_task",
            "S": "steps_only",
            "M": "process_phase",
            "L": "delivery_then_process_phase",
            "XL": "multi_delivery_phase",
        },
    )


def strategy_for_size(
    size: RequirementSize,
    policy: PlanningPolicy | None = None,
) -> DecompositionStrategy:
    resolved_policy = policy or default_planning_policy()
    return resolved_policy.size_strategy_map[size]

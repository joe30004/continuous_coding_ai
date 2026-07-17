from requirement_planning.core import RequirementInput, plan_requirement_rule_only, validate_plan


def test_rule_only_planning_returns_valid_final_plan_without_agent_runtime():
    plan = plan_requirement_rule_only(
        RequirementInput(title="Fix typo in settings label", description="修改文案 typo")
    )

    assert plan.validation is not None
    assert plan.validation.ok is True
    assert plan.agent is None
    assert plan.decomposition.strategy == "direct_task"


def test_rule_only_generation_validates_representative_sizes():
    cases = [
        ("Fix typo", "修复 typo 文案", "XS", "direct_task"),
        ("Add small setting", "Add a setting with UI verification", "S", "steps_only"),
        ("Add scheduler workflow API planning", "workflow scheduler api persistence", "M", "process_phase"),
        ("Add database workflow recovery", "database migration lock recovery workflow api", "L", "delivery_then_process_phase"),
        (
            "Add long-term automation planning",
            "database migration lock recovery workflow scheduler human gate api automation long-term multi-stage UI e2e regression",
            "XL",
            "multi_delivery_phase",
        ),
    ]

    for title, description, expected_size, expected_strategy in cases:
        plan = plan_requirement_rule_only(RequirementInput(title=title, description=description))

        assert plan.complexity.size == expected_size
        assert plan.decomposition.strategy == expected_strategy
        assert validate_plan(plan).ok is True

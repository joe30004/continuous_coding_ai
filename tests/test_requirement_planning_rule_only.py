from requirement_planning.core import (
    AUTOMATION_IMPACT_HINTS_KEY,
    RequirementInput,
    compile_execution_plan,
    execution_plan_to_wire,
    plan_requirement_rule_only,
    validate_plan,
)


def test_rule_only_planning_returns_valid_final_plan_without_agent_runtime():
    plan = plan_requirement_rule_only(
        RequirementInput(title="Fix typo in settings label", description="修改文案 typo")
    )

    assert plan.validation is not None
    assert plan.validation.ok is True
    assert plan.agent is None
    assert plan.decomposition.strategy == "direct_task"
    assert plan.decomposition.steps[0].title == "完成需求"
    assert "已实现并验证" in plan.decomposition.steps[0].acceptance_criteria[0]
    assert plan.decomposition.steps[0].id == "step-1"
    assert plan.decomposition.steps[0].risk_level == "low"


def test_rule_only_metadata_can_request_english_output():
    plan = plan_requirement_rule_only(
        RequirementInput(
            title="Fix typo in settings label",
            description="修改文案 typo",
            metadata={"planningLanguage": "en-US"},
        )
    )

    assert plan.decomposition.steps[0].title == "Complete the requirement"
    assert plan.decomposition.steps[0].acceptance_criteria[0] == "The requested requirement is implemented and verified."
    assert plan.decomposition.steps[0].id == "step-1"



def test_rule_only_clarification_metadata_resolves_unclear_points():
    unclear = RequirementInput(title="Build unclear game", description="Controls are tbd and unclear.")
    unclear_plan = plan_requirement_rule_only(unclear)
    assert unclear_plan.open_questions

    clarified = RequirementInput(
        title="Build unclear game",
        description="Controls are tbd and unclear.",
        metadata={
            "planning": {
                "clarifications": {
                    "schema_version": 1,
                    "answers": [
                        {
                            "source_plan_id": "plan-1",
                            "source_plan_version": 1,
                            "question_index": 0,
                            "question": unclear_plan.open_questions[0],
                            "answer": "Use desktop keyboard controls and Three.js.",
                            "answered_by": "tester",
                            "answered_at": "2026-07-19T12:00:00+08:00",
                        }
                    ],
                }
            }
        },
    )
    clarified_plan = plan_requirement_rule_only(clarified)

    assert clarified_plan.open_questions == []
    assert any(
        "Previously answered clarification" in criterion
        for step in clarified_plan.decomposition.steps
        for criterion in step.acceptance_criteria
    )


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


def test_rule_only_large_plans_use_dag_dependencies_and_compile_execution_plan():
    l_plan = plan_requirement_rule_only(
        RequirementInput(title="Add database workflow recovery", description="database migration lock recovery workflow api")
    )
    l_steps = {step.id: step for step in l_plan.decomposition.steps}

    assert l_plan.complexity.size == "L"
    assert l_steps["step-2"].dependencies == ["step-1"]
    assert l_steps["step-3"].dependencies == ["step-1"]
    assert l_steps["step-4"].dependencies == ["step-1"]
    assert l_steps["step-5"].dependencies == ["step-2", "step-3", "step-4"]
    l_execution_plan = execution_plan_to_wire(compile_execution_plan(l_plan, plan_id="plan-l"))
    assert l_execution_plan["schemaVersion"] == 1
    assert l_execution_plan["packages"]
    assert l_execution_plan["waves"]

    xl_plan = plan_requirement_rule_only(
        RequirementInput(
            title="Add long-term automation planning",
            description="database migration lock recovery workflow scheduler human gate api automation long-term multi-stage UI e2e regression",
        )
    )
    xl_steps = {step.id: step for step in xl_plan.decomposition.steps}
    middle_steps = [step for step in xl_plan.decomposition.steps if step.id not in {"step-1", f"step-{len(xl_plan.decomposition.steps)}"}]

    assert xl_plan.complexity.size == "XL"
    assert middle_steps
    assert all(step.dependencies == ["step-1"] for step in middle_steps)
    assert set(xl_steps[f"step-{len(xl_steps)}"].dependencies) == {step.id for step in middle_steps}



def test_rule_only_planning_attaches_advisory_prediction_hints_to_final_plan_and_steps():
    plan = plan_requirement_rule_only(
        RequirementInput(
            title="Add database auth deployment UI planning",
            description="database migration auth permission deploy frontend page",
        )
    )

    assert plan.prediction_hints is not None
    assert {hint.area for hint in plan.prediction_hints.affected_areas} >= {"db", "auth", "frontend"}
    assert {hint.capability for hint in plan.prediction_hints.capability_lock_hints} >= {
        "database_schema",
        "auth",
        "deployment",
    }
    assert plan.prediction_hints.requires_human_review is True
    assert plan.human_gates

    first_step = plan.decomposition.steps[0]
    assert first_step.human_gate_required is True
    assert first_step.risk_level == "high"
    assert "migration" in first_step.verification_strategy
    assert first_step.metadata[AUTOMATION_IMPACT_HINTS_KEY]["schemaVersion"] == 1
    assert "database_schema" in first_step.metadata[AUTOMATION_IMPACT_HINTS_KEY]["requiredCapabilities"]

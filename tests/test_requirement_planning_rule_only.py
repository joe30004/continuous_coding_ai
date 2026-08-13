from requirement_planning.core import (
    AUTOMATION_IMPACT_HINTS_KEY,
    RequirementInput,
    analyze_requirement,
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


def test_three_d_snake_rule_only_plan_is_concrete_and_clarification_aware():
    plan = plan_requirement_rule_only(RequirementInput(title="创建一个3D版贪吃蛇游戏"))

    assert plan.complexity.size in {"M", "L", "XL"}
    assert plan.complexity.score >= 6
    assert plan.decomposition.strategy == "clarification_first"
    assert len(plan.open_questions) == 6
    assert "目标运行平台" in plan.open_questions[0]
    assert any("3D 引擎" in question for question in plan.open_questions)
    assert len(plan.decomposition.steps) == 8
    assert all(step.title != "完成需求" for step in plan.decomposition.steps)
    titles = " ".join(step.title for step in plan.decomposition.steps)
    for term in ("基线", "渲染", "碰撞", "计分", "输入", "验证", "交付"):
        assert term in titles
    assert plan.decomposition.steps[-2].dependencies == ["step-3", "step-5", "step-6"]
    assert validate_plan(plan).ok is True
    assert "详细需求描述" not in {
        area for step in plan.decomposition.steps for area in step.affected_areas
    }


def test_three_d_snake_clarification_answers_resolve_question_by_question():
    initial = plan_requirement_rule_only(RequirementInput(title="创建一个3D版贪吃蛇游戏"))
    answered_question = initial.open_questions[0]
    clarified = plan_requirement_rule_only(
        RequirementInput(
            title="创建一个3D版贪吃蛇游戏",
            description="创建一个3D版贪吃蛇游戏",
            metadata={
                "planning": {
                    "clarifications": {
                        "answers": [
                            {"question": answered_question, "answer": "浏览器"},
                        ]
                    }
                }
            },
        )
    )

    assert answered_question not in clarified.open_questions
    assert len(clarified.open_questions) == 5
    assert any(
        "澄清：" in assumption
        for assumption in analyze_requirement(
        RequirementInput(
            title="创建一个3D版贪吃蛇游戏",
            description="创建一个3D版贪吃蛇游戏",
            metadata={"planning": {"clarifications": {"answers": [{"question": answered_question, "answer": "浏览器"}]}}},
        )
    ).assumptions)


def test_three_d_snake_rule_only_supports_english_output():
    plan = plan_requirement_rule_only(
        RequirementInput(
            title="Create a 3D Snake game",
            metadata={"planningLanguage": "en-US"},
        )
    )
    assert any("target runtime platform" in question for question in plan.open_questions)
    assert plan.decomposition.steps[0].title == "Inspect repository and technical baseline"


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


def test_medium_frontend_rule_only_generates_contract_first_parallel_steps():
    plan = plan_requirement_rule_only(
        RequirementInput(
            title="Add frontend dashboard page",
            description="Build a frontend UI page with API workflow wiring and e2e verification.",
            metadata={"planningLanguage": "en-US"},
        )
    )

    steps = {step.id: step for step in plan.decomposition.steps}
    implementation_steps = [step for step in plan.decomposition.steps if step.metadata.get("workPackageRole") == "implementation"]
    final_step = plan.decomposition.steps[-1]

    assert plan.complexity.size == "M"
    assert plan.decomposition.strategy == "process_phase"
    assert steps["step-1"].metadata["workPackageRole"] == "contract"
    assert len(implementation_steps) >= 2
    assert all(step.dependencies == ["step-1"] for step in implementation_steps)
    assert all(
        other.id not in step.dependencies
        for step in implementation_steps
        for other in implementation_steps
    )
    assert final_step.metadata["workPackageRole"] == "integration"
    assert set(final_step.dependencies) >= {step.id for step in implementation_steps}

    required_hint_keys = {
        "taskSplit",
        "affectedPaths",
        "ownedPaths",
        "readOnlyPaths",
        "mustNotModify",
        "resourceLockHints",
    }
    for step in plan.decomposition.steps:
        hints = step.metadata[AUTOMATION_IMPACT_HINTS_KEY]
        assert required_hint_keys <= set(hints)
        assert hints["taskSplit"]["recommended"] is True
        assert "frontend/package.json" in hints["mustNotModify"]
    for step in implementation_steps:
        hints = step.metadata[AUTOMATION_IMPACT_HINTS_KEY]
        assert "frontend/package.json" not in hints["ownedPaths"]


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
    implementation_packages = [
        package
        for package in l_execution_plan["packages"]
        if package["role"] == "implementation"
    ]
    assert implementation_packages
    assert all(package["metadata"]["ownedPaths"] for package in implementation_packages)
    assert {
        path
        for package in implementation_packages
        for path in package["metadata"]["ownedPaths"]
    } >= {"app/db/**", "app/api/**", "app/workflows/**", "app/temporal_app/**"}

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

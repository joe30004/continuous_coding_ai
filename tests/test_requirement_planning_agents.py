import pytest

from requirement_planning.agents import (
    MockAgentRuntime,
    PlanningAgentCancelledError,
    PlanningAgentDeadlineExceededError,
    PlanningAgentTimeoutError,
    PlanningExecutionBudget,
    ReviewPlanOutput,
    plan_requirement_with_runtime,
    plan_requirement_with_runtime_complexity,
    plan_work_item_with_runtime,
)
from requirement_planning.core import (
    ComplexityAssessment,
    DeliveryPhaseDraft,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    ProcessPhaseDraft,
    RequirementInput,
    normalize_plan,
    plan_requirement_rule_only,
    validate_fallback_plan_quality,
    validate_plan,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def _complexity(size: str) -> ComplexityAssessment:
    score_by_size = {"XS": 0, "S": 3, "M": 6, "L": 10, "XL": 15}
    return ComplexityAssessment(
        size=size,
        score=score_by_size[size],
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
        requires_agent=size in ("M", "L", "XL"),
        requires_human_review=size in ("L", "XL"),
    )


def _m_requirement() -> RequirementInput:
    return RequirementInput(
        title="Add scheduler workflow API planning",
        description="workflow scheduler api persistence",
    )


def _l_requirement() -> RequirementInput:
    return RequirementInput(
        title="Add database workflow recovery",
        description="database migration lock recovery workflow api",
    )


def _invalid_plan() -> PlanDraft:
    return PlanDraft(
        requirement_summary="Invalid",
        complexity=_complexity("M"),
        decomposition=PlanDecomposition(strategy="process_phase", steps=[]),
    )


def _concrete_plan(complexity: ComplexityAssessment | None = None) -> PlanDraft:
    resolved_complexity = complexity or _complexity("M")
    if resolved_complexity.size in ("L", "XL"):
        delivery_phases = [DeliveryPhaseDraft(id="delivery-1", name="Game MVP", order=1, goal="Deliver the game MVP")]
        process_phases = [
            ProcessPhaseDraft(id="implementation", name="Implementation", order=1, goal="Build gameplay", delivery_phase_id="delivery-1")
        ]
        strategy = "delivery_then_process_phase"
        delivery_phase_id = "delivery-1"
        process_phase_id = "implementation"
    else:
        delivery_phases = []
        process_phases = []
        strategy = "steps_only"
        delivery_phase_id = None
        process_phase_id = None
    return PlanDraft(
        requirement_summary="Build a 3D snake game",
        complexity=resolved_complexity,
        decomposition=PlanDecomposition(
            strategy=strategy,
            delivery_phases=delivery_phases,
            process_phases=process_phases,
            steps=[
                PlanStepDraft(
                    id="scene",
                    title="Build 3D snake scene",
                    description="Create the 3D board, camera, lights, and render loop.",
                    order=1,
                    expected_output="Playable 3D scene shell with visible board and snake.",
                    acceptance_criteria=["Scene renders", "Snake is visible"],
                    delivery_phase_id=delivery_phase_id,
                    process_phase_id=process_phase_id,
                    verification_strategy=["Run UI smoke test"],
                ),
                PlanStepDraft(
                    id="movement",
                    title="Implement snake movement and collisions",
                    description="Add direction controls, timed movement, wall collision, and self collision.",
                    order=2,
                    expected_output="Snake moves in 3D and collision rules end the game.",
                    acceptance_criteria=["Controls update direction", "Collisions trigger game over"],
                    dependencies=["scene"],
                    delivery_phase_id=delivery_phase_id,
                    process_phase_id=process_phase_id,
                    verification_strategy=["Run gameplay unit tests"],
                ),
            ],
        ),
    )


def test_xs_and_s_routes_do_not_call_runtime():
    runtime = MockAgentRuntime()

    for requirement in (
        RequirementInput(title="Fix typo", description="typo"),
        RequirementInput(title="Add small setting", description="Add a setting with UI verification"),
    ):
        result = plan_requirement_with_runtime(requirement, runtime=runtime)
        assert result.used_agent is False
        assert result.fallback_reason is None

    assert runtime.calls == []


def test_m_route_calls_analyzer_and_plan_generator_only():
    runtime = MockAgentRuntime()

    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)

    assert result.used_agent is True
    assert runtime.calls == ["requirement_analyzer", "plan_generator"]
    assert result.final_plan.complexity.size == "M"
    assert validate_plan(result.final_plan).ok is True


def test_l_route_calls_all_agent_roles():
    runtime = MockAgentRuntime()

    result = plan_requirement_with_runtime(_l_requirement(), runtime=runtime)

    assert result.used_agent is True
    assert runtime.calls == [
        "requirement_analyzer",
        "complexity_judge",
        "plan_generator",
        "plan_reviewer",
    ]
    assert result.review is not None
    assert validate_plan(result.final_plan).ok is True


def test_runtime_error_falls_back_to_rule_only():
    runtime = MockAgentRuntime(fail_on={"plan_generator"})

    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)
    rule_plan = plan_requirement_rule_only(_m_requirement())

    assert result.used_agent is True
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_execution_failed"
    assert result.final_plan.agent is not None
    assert result.final_plan.agent.metadata["fallback_used"] == "rule_only"
    assert result.final_plan.decomposition.strategy == rule_plan.decomposition.strategy


def test_invalid_agent_plan_falls_back_to_rule_only():
    runtime = MockAgentRuntime(plan=_invalid_plan())

    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)

    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "plan_validation_failed"
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True
    assert result.final_plan.decomposition.steps


def test_l_review_rejection_falls_back_to_rule_only():
    runtime = MockAgentRuntime(
        review=ReviewPlanOutput(approved=False, issues=["Blocking issue"], suggestions=[])
    )

    result = plan_requirement_with_runtime(_l_requirement(), runtime=runtime)

    assert result.fallback_reason is not None
    assert "Blocking issue" in result.fallback_reason
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True


def test_successful_agent_plan_is_normalized_and_valid():
    runtime = MockAgentRuntime()
    result = plan_requirement_with_runtime(_m_requirement(), runtime=runtime)

    assert result.fallback_reason is None
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True
    assert [step.order for step in result.final_plan.decomposition.steps] == sorted(
        step.order for step in result.final_plan.decomposition.steps
    )


def test_rule_only_behavior_does_not_regress():
    requirement = RequirementInput(title="Fix typo in settings label", description="修改文案 typo")

    direct = plan_requirement_rule_only(requirement)
    assisted = plan_requirement_with_runtime(requirement, runtime=MockAgentRuntime()).final_plan

    assert assisted.agent is None
    assert assisted.decomposition.strategy == direct.decomposition.strategy
    assert assisted.complexity.size == direct.complexity.size


def test_work_item_path_calls_complexity_and_plan_generator_for_small_requirements():
    runtime = MockAgentRuntime(plan=_concrete_plan(complexity=_complexity("S")))

    result = plan_work_item_with_runtime(
        RequirementInput(title="Add small 3D snake game", description="Build a small 3D snake game with UI verification"),
        runtime=runtime,
    )

    assert result.used_agent is True
    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert result.final_plan.agent is not None
    metadata = result.final_plan.agent.metadata
    assert metadata["complexity_source"] == "claude_cli"
    assert metadata["plan_source"] == "claude_cli"
    assert metadata["planning_language"] == "zh-CN"
    assert "requirement_analyzer" not in runtime.calls
    assert "plan_reviewer" not in runtime.calls


def test_work_item_path_shares_budget_identity_across_roles():
    seen_budgets = []

    class CapturingRuntime(MockAgentRuntime):
        def assess_complexity(self, input):
            seen_budgets.append(input.budget)
            return super().assess_complexity(input)

        def propose_plan(self, input):
            seen_budgets.append(input.budget)
            return super().propose_plan(input)

    budget = PlanningExecutionBudget(10)
    runtime = CapturingRuntime(plan=_concrete_plan(complexity=_complexity("S")))

    plan_work_item_with_runtime(_m_requirement(), runtime=runtime, budget=budget)

    assert seen_budgets == [budget, budget]


def test_work_item_path_does_not_fallback_after_budget_cancellation():
    class CancellingRuntime(MockAgentRuntime):
        def assess_complexity(self, input):
            self.calls.append("complexity_judge")
            input.budget.cancel("cancelled by test")
            return _complexity("S")

    budget = PlanningExecutionBudget(10)
    runtime = CancellingRuntime()

    with pytest.raises(PlanningAgentCancelledError, match="cancelled by test"):
        plan_work_item_with_runtime(_m_requirement(), runtime=runtime, budget=budget)

    assert runtime.calls == ["complexity_judge"]


def test_work_item_path_does_not_start_roles_after_deadline():
    budget = PlanningExecutionBudget(10)
    budget.deadline_monotonic = budget.started_monotonic
    runtime = MockAgentRuntime()

    with pytest.raises(PlanningAgentDeadlineExceededError):
        plan_work_item_with_runtime(_m_requirement(), runtime=runtime, budget=budget)

    assert runtime.calls == []


def test_work_item_path_falls_back_on_complexity_deadline_after_rule_analysis():
    class DeadlineComplexityRuntime(MockAgentRuntime):
        def assess_complexity(self, input):
            self.calls.append("complexity_judge")
            raise PlanningAgentDeadlineExceededError(
                "planning job exceeded its total execution deadline"
            )

    runtime = DeadlineComplexityRuntime()

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_timeout"
    assert result.agent_generation_status == "timed_out"
    assert result.outcome == "degraded_fallback"
    metadata = result.final_plan.agent.metadata
    assert metadata["fallback_used"] == "rule_only"
    assert metadata["fallback_stage"] == "complexity_judge"
    assert metadata["fallback_reason_code"] == "agent_timeout"
    assert metadata["agent_generation_status"] == "timed_out"
    assert metadata["generation_outcome"] == result.outcome


def test_work_item_path_falls_back_on_plan_generator_deadline_after_complexity():
    class DeadlinePlanRuntime(MockAgentRuntime):
        def propose_plan(self, input):
            self.calls.append("plan_generator")
            raise PlanningAgentDeadlineExceededError(
                "planning job exceeded its total execution deadline"
            )

    runtime = DeadlinePlanRuntime(complexity=_complexity("L"))

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_timeout"
    assert result.agent_generation_status == "timed_out"
    assert result.outcome == "degraded_fallback"
    assert result.final_plan.complexity.size == "L"
    metadata = result.final_plan.agent.metadata
    assert metadata["fallback_used"] == "rule_only"
    assert metadata["fallback_stage"] == "plan_generator"
    assert metadata["fallback_reason_code"] == "agent_timeout"
    assert metadata["agent_generation_status"] == "timed_out"
    assert metadata["generation_outcome"] == result.outcome


def test_work_item_path_preserves_concrete_agent_plan_and_reconciled_complexity():
    runtime = MockAgentRuntime(complexity=_complexity("L"), plan=_concrete_plan(complexity=_complexity("L")))

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert result.fallback_reason is None
    assert result.final_plan.complexity.size == "L"
    titles = [step.title for step in result.final_plan.decomposition.steps]
    assert "Build 3D snake scene" in titles
    assert "Implement snake movement and collisions" in titles
    metadata = result.final_plan.agent.metadata
    assert metadata["plan_source"] == "claude_cli"
    assert metadata["agent_complexity_size"] == "L"
    assert metadata["final_complexity_size"] == "L"


def test_work_item_path_falls_back_on_complexity_failure():
    runtime = MockAgentRuntime(fail_on={"complexity_judge"})

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_execution_failed"
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True
    metadata = result.final_plan.agent.metadata
    assert metadata["complexity_source"] == "rule_only"
    assert metadata["plan_source"] == "rule_only"
    assert metadata["planning_language"] == "zh-CN"
    assert metadata["fallback_stage"] == "complexity_judge"
    assert result.final_plan.decomposition.steps[0].title == "分析需求"


def test_fallback_quality_rejects_generic_plan_after_agent_failure():
    requirement = RequirementInput(
        title="重构工作流系统",
        description="重构工作流系统并完成端到端验证",
    )
    generic = PlanDraft(
        requirement_summary=requirement.title,
        complexity=_complexity("S"),
        decomposition=PlanDecomposition(
            strategy="steps_only",
            steps=[
                PlanStepDraft(
                    id="complete",
                    title="完成需求",
                    description=f"{requirement.title} {requirement.description}",
                    order=1,
                    expected_output="已实现并验证需求结果",
                    acceptance_criteria=["需求已实现"],
                )
            ],
        ),
    )

    quality = validate_fallback_plan_quality(
        requirement,
        normalize_plan(generic),
        agent_failure=True,
    )

    assert quality.status == "failed"
    assert {
        "generic_single_step",
        "non_concrete_output",
        "requirement_restatement",
        "missing_affected_areas",
        "complexity_scope_mismatch",
    } <= {issue.code for issue in quality.issues}


def test_fallback_quality_allows_concrete_one_step_plan():
    requirement = RequirementInput(
        title="Fix settings label typo",
        description="Replace the misspelled label in app/static/ui/app.js.",
    )
    concrete = PlanDraft(
        requirement_summary=requirement.title,
        complexity=_complexity("XS"),
        decomposition=PlanDecomposition(
            strategy="direct_task",
            steps=[
                PlanStepDraft(
                    id="fix-label",
                    title="Correct the settings label",
                    description="Update the misspelled settings label without changing behavior.",
                    order=1,
                    expected_output="The settings page displays the corrected label.",
                    acceptance_criteria=["The corrected label is visible."],
                    affected_areas=["app/static/ui/app.js"],
                    verification_strategy=["Open the settings page and verify the label."],
                )
            ],
        ),
    )

    quality = validate_fallback_plan_quality(
        requirement,
        normalize_plan(concrete),
        agent_failure=True,
    )

    assert quality.status == "passed"


def test_work_item_path_preserves_timeout_fallback_code_for_complexity_failure():
    class TimeoutComplexityRuntime(MockAgentRuntime):
        def assess_complexity(self, input):
            self.calls.append("complexity_judge")
            raise PlanningAgentTimeoutError("Claude CLI timed out after 300 seconds")

    runtime = TimeoutComplexityRuntime()

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_timeout"
    metadata = result.final_plan.agent.metadata
    assert metadata["fallback_used"] == "rule_only"
    assert metadata["fallback_stage"] == "complexity_judge"
    assert metadata["fallback_reason_code"] == "agent_timeout"
    assert result.agent_generation_status == "timed_out"
    assert result.outcome == "degraded_fallback"
    assert metadata["agent_generation_status"] == "timed_out"
    assert metadata["generation_outcome"] == result.outcome


def test_work_item_path_falls_back_on_plan_generator_failure():
    runtime = MockAgentRuntime(complexity=_complexity("L"), fail_on={"plan_generator"})

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_execution_failed"
    assert result.final_plan.complexity.size == "L"
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True
    metadata = result.final_plan.agent.metadata
    assert metadata["complexity_source"] == "claude_cli"
    assert metadata["plan_source"] == "rule_only"
    assert metadata["fallback_stage"] == "plan_generator"


def test_work_item_path_preserves_timeout_fallback_code_for_plan_generator_failure():
    class TimeoutPlanRuntime(MockAgentRuntime):
        def propose_plan(self, input):
            self.calls.append("plan_generator")
            raise PlanningAgentTimeoutError("Claude CLI timed out after 300 seconds")

    runtime = TimeoutPlanRuntime(complexity=_complexity("L"))

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_timeout"
    metadata = result.final_plan.agent.metadata
    assert metadata["fallback_used"] == "rule_only"
    assert metadata["fallback_stage"] == "plan_generator"
    assert metadata["fallback_reason_code"] == "agent_timeout"
    assert result.agent_generation_status == "timed_out"
    assert result.outcome == "degraded_fallback"
    assert metadata["agent_generation_status"] == "timed_out"
    assert metadata["generation_outcome"] == result.outcome


def test_work_item_path_falls_back_on_invalid_agent_plan():
    runtime = MockAgentRuntime(plan=_invalid_plan())

    result = plan_work_item_with_runtime(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge", "plan_generator"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "plan_validation_failed"
    assert result.final_plan.validation is not None
    assert result.final_plan.validation.ok is True
    assert result.final_plan.decomposition.steps
    assert result.final_plan.agent.metadata["fallback_stage"] == "plan_generator"


    runtime = MockAgentRuntime()

    result = plan_requirement_with_runtime_complexity(
        RequirementInput(title="Fix typo", description="typo"),
        runtime=runtime,
    )

    assert result.used_agent is True
    assert runtime.calls == ["complexity_judge"]
    assert result.final_plan.agent is not None
    assert result.final_plan.agent.metadata["complexity_source"] == "claude_cli"


def test_complexity_only_path_does_not_call_other_agent_roles_for_m_requirements():
    runtime = MockAgentRuntime()

    result = plan_requirement_with_runtime_complexity(_m_requirement(), runtime=runtime)

    assert result.used_agent is True
    assert runtime.calls == ["complexity_judge"]
    assert result.final_plan.complexity.size == "M"
    assert validate_plan(result.final_plan).ok is True


def test_complexity_only_path_reconciles_higher_agent_complexity():
    runtime = MockAgentRuntime(complexity=_complexity("L"))

    result = plan_requirement_with_runtime_complexity(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge"]
    assert result.final_plan.complexity.size == "L"
    assert result.final_plan.agent is not None
    metadata = result.final_plan.agent.metadata
    assert metadata["complexity_source"] == "claude_cli"
    assert metadata["agent_complexity_size"] == "L"
    assert metadata["final_complexity_size"] == "L"
    assert metadata["complexity_reconciled"] is True


def test_complexity_only_path_falls_back_to_rule_complexity_on_runtime_failure():
    runtime = MockAgentRuntime(fail_on={"complexity_judge"})
    rule_plan = plan_requirement_rule_only(_m_requirement())

    result = plan_requirement_with_runtime_complexity(_m_requirement(), runtime=runtime)

    assert runtime.calls == ["complexity_judge"]
    assert result.fallback_reason is not None
    assert result.fallback_reason_code == "agent_execution_failed"
    assert result.final_plan.complexity.size == rule_plan.complexity.size
    assert result.final_plan.agent is not None
    metadata = result.final_plan.agent.metadata
    assert metadata["complexity_source"] == "rule_only"
    assert metadata["fallback_used"] == "rule_only"
    assert metadata["fallback_stage"] == "complexity_judge"

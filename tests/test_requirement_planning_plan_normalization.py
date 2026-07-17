from requirement_planning.core import (
    ComplexityAssessment,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    normalize_plan,
)
from requirement_planning.core.types import COMPLEXITY_DIMENSIONS


def _assessment(size: str) -> ComplexityAssessment:
    return ComplexityAssessment(
        size=size,
        score=0,
        dimension_scores={dimension: 0 for dimension in COMPLEXITY_DIMENSIONS},
    )


def _step(index: int) -> PlanStepDraft:
    return PlanStepDraft(
        id=f"step-{index}",
        title=f"Micro step {index}",
        description="Small step.",
        order=index,
        expected_output="Output.",
        acceptance_criteria=["Done", "Done", f"Criterion {index}"],
        verification_strategy=[],
    )


def test_xs_over_split_plan_compresses_to_one_step_and_dedupes_criteria():
    plan = PlanDraft(
        requirement_summary="Fix typo",
        complexity=_assessment("XS"),
        decomposition=PlanDecomposition(strategy="direct_task", steps=[_step(1), _step(2)]),
    )

    normalized = normalize_plan(plan)

    assert len(normalized.decomposition.steps) == 1
    assert normalized.decomposition.steps[0].dependencies == []
    assert normalized.decomposition.steps[0].acceptance_criteria == ["Done", "Criterion 1", "Criterion 2"]
    assert normalized.decomposition.steps[0].verification_strategy


def test_s_over_split_plan_compresses_to_canonical_three_steps():
    plan = PlanDraft(
        requirement_summary="Small enhancement",
        complexity=_assessment("S"),
        decomposition=PlanDecomposition(strategy="steps_only", steps=[_step(1), _step(2), _step(3), _step(4)]),
    )

    normalized = normalize_plan(plan)

    assert [step.id for step in normalized.decomposition.steps] == ["step-1", "step-2", "step-3"]
    assert [step.title for step in normalized.decomposition.steps] == [
        "Confirm scope",
        "Implement change",
        "Verify result",
    ]
    assert normalized.decomposition.steps[1].dependencies == ["step-1"]
    assert normalized.decomposition.steps[2].dependencies == ["step-2"]

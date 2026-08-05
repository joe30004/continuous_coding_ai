from __future__ import annotations

import re

from .rule_semantics import classify_requirement_semantics
from .types import (
    FinalPlan,
    RequirementInput,
    SemanticQualityIssue,
    SemanticQualityResult,
)

_GENERIC_STEP_TITLES = {
    "完成需求",
    "complete the requirement",
    "实现需求",
    "implement the requirement",
}
_GENERIC_OUTPUTS = {
    "已实现并验证需求结果",
    "implemented and verified requirement result",
    "已完成需求",
    "requirement completed",
    "done",
    "完成",
}
_BROAD_REQUIREMENT_TERMS = (
    "重构",
    "迁移",
    "系统",
    "架构",
    "工作流",
    "全量",
    "多个",
    "端到端",
    "refactor",
    "migrate",
    "system",
    "architecture",
    "workflow",
    "end-to-end",
    "multiple",
)


def _normalized_text(value: str) -> str:
    return re.sub(r"[\W_]+", " ", value.casefold()).strip()


def _issue(code: str, message: str, path: str | None = None) -> SemanticQualityIssue:
    return SemanticQualityIssue(code=code, message=message, path=path)


def validate_fallback_plan_quality(
    requirement: RequirementInput,
    plan: FinalPlan,
    *,
    agent_failure: bool = False,
) -> SemanticQualityResult:
    """Assess whether a rule-generated plan is useful enough to advance.

    The gate intentionally combines weak semantic signals. A focused one-step
    plan is valid; a generic template becomes degraded when it follows an
    agent failure or conflicts with a broad requirement.
    """

    issues: list[SemanticQualityIssue] = []
    steps = plan.decomposition.steps
    requirement_text = _normalized_text(f"{requirement.title} {requirement.description}")

    generic_single_step = False
    if len(steps) == 1:
        step = steps[0]
        title = _normalized_text(step.title)
        output = _normalized_text(step.expected_output)
        generic_single_step = title in _GENERIC_STEP_TITLES
        if generic_single_step:
            issues.append(
                _issue(
                    "generic_single_step",
                    "The fallback uses a generic one-step template.",
                    "decomposition.steps[0].title",
                )
            )
        if output in _GENERIC_OUTPUTS:
            issues.append(
                _issue(
                    "non_concrete_output",
                    "The fallback does not name a concrete deliverable.",
                    "decomposition.steps[0].expected_output",
                )
            )
        description = _normalized_text(step.description)
        requirement_title = _normalized_text(requirement.title)
        if requirement_text and description in {requirement_text, requirement_title}:
            issues.append(
                _issue(
                    "requirement_restatement",
                    "The fallback step only restates the requirement.",
                    "decomposition.steps[0].description",
                )
            )
        normalized_criteria = {
            _normalized_text(criterion) for criterion in step.acceptance_criteria
        }
        if normalized_criteria and normalized_criteria <= {
            requirement_text,
            requirement_title,
            "需求已实现",
            "requirement implemented",
            "requirement completed",
        }:
            issues.append(
                _issue(
                    "acceptance_restatement",
                    "The fallback acceptance criteria only restate completion of the requirement.",
                    "decomposition.steps[0].acceptance_criteria",
                )
            )

    if steps and not any(step.affected_areas for step in steps):
        issues.append(
            _issue(
                "missing_affected_areas",
                "The fallback does not identify any affected area.",
                "decomposition.steps",
            )
        )
    if steps and not any(step.verification_strategy for step in steps):
        issues.append(
            _issue(
                "missing_verification_strategy",
                "The fallback does not provide a verification strategy.",
                "decomposition.steps",
            )
        )
    if not plan.risks and not any(step.risk_level in {"medium", "high"} for step in steps):
        issues.append(
            _issue(
                "missing_risk_analysis",
                "The fallback does not identify a concrete risk or elevated risk level.",
                "risks",
            )
        )
    if len(steps) > 1 and not any(step.dependencies for step in steps):
        issues.append(
            _issue(
                "missing_dependency_analysis",
                "The fallback does not identify dependencies between multiple steps.",
                "decomposition.steps",
            )
        )

    semantics = classify_requirement_semantics(requirement.title, requirement.description)
    broad_requirement = semantics.broad_product_creation or semantics.cross_layer or any(
        term in requirement_text for term in _BROAD_REQUIREMENT_TERMS
    )
    if broad_requirement and plan.complexity.size in {"XS", "S"} and len(steps) <= 1:
        issues.append(
            _issue(
                "complexity_scope_mismatch",
                "The fallback complexity and decomposition are too small for the requirement scope.",
                "complexity.size",
            )
        )

    if semantics.three_d_game and semantics.broad_product_creation:
        plan_text = _normalized_text(
            " ".join(
                value
                for step in steps
                for value in (
                    step.title,
                    step.description,
                    step.expected_output,
                    " ".join(step.affected_areas),
                    " ".join(step.verification_strategy),
                )
            )
        )
        required_coverage = {
            "baseline_scope": ("基线", "范围", "baseline", "scope", "platform"),
            "rendering": ("3d", "渲染", "场景", "rendering", "scene"),
            "gameplay": ("移动", "碰撞", "玩法", "movement", "collision", "gameplay"),
            "input_ui": ("输入", "hud", "界面", "input", "ui"),
            "runtime_verification": ("验证", "测试", "运行", "verification", "test", "runtime"),
        }
        missing = [
            name
            for name, terms in required_coverage.items()
            if not any(term in plan_text for term in terms)
        ]
        if missing:
            issues.append(
                _issue(
                    "missing_product_decomposition",
                    "The 3D game fallback is missing required coverage: " + ", ".join(missing),
                    "decomposition.steps",
                )
            )

    issue_codes = {issue.code for issue in issues}
    substantive_issue_codes = {
        "generic_single_step",
        "non_concrete_output",
        "requirement_restatement",
        "acceptance_restatement",
        "missing_affected_areas",
        "missing_verification_strategy",
        "missing_product_decomposition",
        "complexity_scope_mismatch",
    }
    generic_failure = agent_failure and generic_single_step and len(issue_codes) >= 2
    deficient_failure = agent_failure and len(issue_codes & substantive_issue_codes) >= 2
    broad_failure = "complexity_scope_mismatch" in issue_codes and generic_single_step
    status = "failed" if generic_failure or deficient_failure or broad_failure else "passed"
    return SemanticQualityResult(status=status, issues=issues)

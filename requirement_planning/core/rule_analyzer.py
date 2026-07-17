from .types import PlanningContext, RequirementAnalysis, RequirementInput

_LOW_SCOPE_TERMS = ("typo", "文案", "copy", "wording", "label", "默认值", "default value")
_STATE_RISK_TERMS = ("数据库", "database", "迁移", "migration", "状态机", "state machine", "并发", "concurrent", "锁", "lock", "恢复", "recovery")
_WORKFLOW_TERMS = ("workflow", "temporal", "scheduler", "human gate", "api", "persistence", "持久化", "审批")
_DELIVERY_SPAN_TERMS = ("自动化", "automation", "长期", "long-term", "演进", "evolution", "多阶段", "multi-stage", "phase")
_UNCLEAR_TERMS = ("需要确认", "不确定", "待定", "unclear", "tbd", "unknown", "not sure", "ambiguous")
_VERIFICATION_TERMS = ("ui", "e2e", "回归", "regression", "恢复", "recovery", "并发", "concurrency")


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(term.lower() in lowered for term in terms)


def _append_if_missing(values: list[str], value: str) -> None:
    if value not in values:
        values.append(value)


def analyze_requirement(
    input: RequirementInput,
    context: PlanningContext | None = None,
) -> RequirementAnalysis:
    text = "\n".join(part for part in (input.title, input.description) if part)
    in_scope = [input.title]
    out_of_scope: list[str] = []
    assumptions: list[str] = []
    unclear_points: list[str] = []
    acceptance_criteria = ["The requested requirement is implemented and verified."]
    risk_signals: list[str] = []
    suggested_context_needs: list[str] = []

    if input.description:
        assumptions.append("The description provides the intended implementation scope.")
    else:
        assumptions.append("Only the requirement title is available.")
        _append_if_missing(suggested_context_needs, "Detailed requirement description")

    if _contains_any(text, _LOW_SCOPE_TERMS):
        _append_if_missing(risk_signals, "low_scope_change")
    if _contains_any(text, _STATE_RISK_TERMS):
        _append_if_missing(risk_signals, "state_or_data_risk")
        _append_if_missing(suggested_context_needs, "State, data, migration, or lock constraints")
    if _contains_any(text, _WORKFLOW_TERMS):
        _append_if_missing(risk_signals, "workflow_or_system_impact")
        _append_if_missing(suggested_context_needs, "Workflow, scheduler, API, or persistence context")
    if _contains_any(text, _DELIVERY_SPAN_TERMS):
        _append_if_missing(risk_signals, "multi_stage_delivery")
    if _contains_any(text, _VERIFICATION_TERMS):
        _append_if_missing(risk_signals, "advanced_verification_needed")
        _append_if_missing(suggested_context_needs, "Verification and regression expectations")
    if _contains_any(text, _UNCLEAR_TERMS):
        unclear_points.append("Requirement includes unclear, pending, or confirmation-needed details.")
        acceptance_criteria.append("Blocking unclear points are resolved before execution.")

    if context is not None:
        for affected_area in context.affected_areas:
            _append_if_missing(suggested_context_needs, f"Affected area: {affected_area}")
        for constraint in context.constraints:
            _append_if_missing(assumptions, f"Constraint: {constraint}")

    if not out_of_scope:
        out_of_scope.append("Execution, persistence, approval, and materialization are outside core planning.")

    return RequirementAnalysis(
        normalized_goal=input.title,
        in_scope=in_scope,
        out_of_scope=out_of_scope,
        assumptions=assumptions,
        unclear_points=unclear_points,
        acceptance_criteria=acceptance_criteria,
        risk_signals=risk_signals,
        suggested_context_needs=suggested_context_needs,
    )

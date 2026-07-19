from typing import Any

from .localization import planning_messages, resolve_planning_language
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


def _clarification_answers_from_metadata(*metadata_values: dict[str, Any] | None) -> list[dict[str, Any]]:
    answers: list[dict[str, Any]] = []
    for metadata in metadata_values:
        if not isinstance(metadata, dict):
            continue
        planning = metadata.get("planning")
        if not isinstance(planning, dict):
            continue
        clarifications = planning.get("clarifications")
        if not isinstance(clarifications, dict):
            continue
        raw_answers = clarifications.get("answers")
        if not isinstance(raw_answers, list):
            continue
        for raw_answer in raw_answers:
            if isinstance(raw_answer, dict) and str(raw_answer.get("answer") or "").strip():
                answers.append(raw_answer)
    return answers


def _format_clarification_assumption(answer: dict[str, Any]) -> str:
    question = answer.get("question")
    question_text = question if isinstance(question, str) else "previous open question"
    return f"Clarification: {question_text} -> {str(answer.get('answer') or '').strip()}"


def analyze_requirement(
    input: RequirementInput,
    context: PlanningContext | None = None,
    *,
    language: str | None = None,
) -> RequirementAnalysis:
    resolved_language = language or resolve_planning_language(
        input.metadata,
        context.metadata if context is not None else None,
    )
    messages = planning_messages(resolved_language)
    text = "\n".join(part for part in (input.title, input.description) if part)
    clarification_answers = _clarification_answers_from_metadata(
        input.metadata,
        context.metadata if context is not None else None,
    )
    in_scope = [input.title]
    out_of_scope: list[str] = []
    assumptions: list[str] = []
    unclear_points: list[str] = []
    acceptance_criteria = [messages.default_acceptance_criteria]
    risk_signals: list[str] = []
    suggested_context_needs: list[str] = []

    if input.description:
        assumptions.append(messages.description_scope_assumption)
    else:
        assumptions.append(messages.title_only_assumption)
        _append_if_missing(suggested_context_needs, messages.detailed_requirement_description)

    if clarification_answers:
        for clarification_answer in clarification_answers:
            _append_if_missing(assumptions, _format_clarification_assumption(clarification_answer))
        acceptance_criteria.append("Previously answered clarification questions are incorporated into the plan.")

    if _contains_any(text, _LOW_SCOPE_TERMS):
        _append_if_missing(risk_signals, "low_scope_change")
    if _contains_any(text, _STATE_RISK_TERMS):
        _append_if_missing(risk_signals, "state_or_data_risk")
        _append_if_missing(suggested_context_needs, messages.state_data_context)
    if _contains_any(text, _WORKFLOW_TERMS):
        _append_if_missing(risk_signals, "workflow_or_system_impact")
        _append_if_missing(suggested_context_needs, messages.workflow_context)
    if _contains_any(text, _DELIVERY_SPAN_TERMS):
        _append_if_missing(risk_signals, "multi_stage_delivery")
    if _contains_any(text, _VERIFICATION_TERMS):
        _append_if_missing(risk_signals, "advanced_verification_needed")
        _append_if_missing(suggested_context_needs, messages.verification_context)
    if _contains_any(text, _UNCLEAR_TERMS) and not clarification_answers:
        unclear_points.append(messages.unclear_requirement)
        acceptance_criteria.append(messages.unresolved_acceptance)

    if context is not None:
        for affected_area in context.affected_areas:
            _append_if_missing(suggested_context_needs, f"{messages.affected_area_prefix}: {affected_area}")
        for constraint in context.constraints:
            _append_if_missing(assumptions, f"{messages.constraint_prefix}: {constraint}")

    if not out_of_scope:
        out_of_scope.append(messages.out_of_scope_core_planning)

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

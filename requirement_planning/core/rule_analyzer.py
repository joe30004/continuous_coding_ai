from typing import Any

from .localization import PlanningMessages, planning_messages, resolve_planning_language
from .rule_semantics import classify_requirement_semantics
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


def _normalize_question(value: object) -> str:
    return " ".join(str(value or "").casefold().split()).rstrip("?？。. ")


def _format_clarification_assumption(
    answer: dict[str, Any],
    messages: PlanningMessages,
) -> str:
    question = answer.get("question")
    question_text = question if isinstance(question, str) else messages.unclear_requirement
    return messages.clarification_assumption_template.format(
        question=question_text,
        answer=str(answer.get("answer") or "").strip(),
    )


def _unanswered_questions(
    questions: list[str],
    answers: list[dict[str, Any]],
) -> list[str]:
    answered = {
        _normalize_question(answer.get("question"))
        for answer in answers
        if isinstance(answer.get("question"), str)
    }
    return [question for question in questions if _normalize_question(question) not in answered]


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
    semantics = classify_requirement_semantics(input.title, input.description)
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

    if input.description and not semantics.title_only:
        assumptions.append(messages.description_scope_assumption)
    else:
        assumptions.append(messages.title_only_assumption)
        _append_if_missing(suggested_context_needs, messages.detailed_requirement_description)

    for signal in semantics.signals:
        _append_if_missing(risk_signals, signal)

    if clarification_answers:
        for clarification_answer in clarification_answers:
            _append_if_missing(
                assumptions,
                _format_clarification_assumption(clarification_answer, messages),
            )
        acceptance_criteria.append(messages.clarification_acceptance)
        _append_if_missing(
            acceptance_criteria,
            "Previously answered clarification questions are incorporated into the plan.",
        )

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
    if _contains_any(text, _UNCLEAR_TERMS):
        unclear_points.append(messages.unclear_requirement)
    if semantics.insufficient_context:
        product_questions = [
            messages.product_platform_question,
            messages.project_baseline_question,
            messages.feature_scope_question,
            messages.verification_question,
            messages.deliverables_question,
        ]
        if semantics.three_d:
            product_questions.insert(2, messages.rendering_stack_question)
        unclear_points.extend(product_questions)
        _append_if_missing(suggested_context_needs, messages.product_context)
    unclear_points = _unanswered_questions(unclear_points, clarification_answers)
    if unclear_points:
        _append_if_missing(acceptance_criteria, messages.unresolved_acceptance)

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

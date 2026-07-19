from dataclasses import replace
from typing import Literal

from .localization import planning_messages
from .planning_policy import default_planning_policy
from .types import HumanGateDraft, HumanGateStage, PlanDraft, PlanningPolicy, RequirementSize

PlanningHumanGateMode = Literal["always_skip", "policy_based", "always_require"]

_RISK_KEYWORDS_BY_STAGE: tuple[tuple[HumanGateStage, tuple[str, ...], str], ...] = (
    (
        "before_execution",
        (
            "data",
            "database",
            "db",
            "schema",
            "migration",
            "permission",
            "auth",
            "access",
            "concurrency",
            "lock",
            "race",
            "release",
            "deploy",
            "数据",
            "数据库",
            "迁移",
            "权限",
            "认证",
            "并发",
            "锁",
            "发布",
            "部署",
        ),
        "human_gate_data_risk",
    ),
    (
        "before_external_side_effect",
        (
            "external",
            "third-party",
            "webhook",
            "message",
            "notification",
            "email",
            "pull request",
            "deploy",
            "publish",
            "外部",
            "第三方",
            "消息",
            "通知",
            "邮件",
            "发布",
            "部署",
        ),
        "human_gate_external_side_effect",
    ),
)


def _dedupe(values: list[str] | tuple[str, ...] | None) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values or []:
        cleaned = value.strip() if isinstance(value, str) else str(value).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _size_at_least(size: RequirementSize, minimum: RequirementSize) -> bool:
    order = {"XS": 0, "S": 1, "M": 2, "L": 3, "XL": 4}
    return order[size] >= order[minimum]


def _risk_text(plan: PlanDraft) -> str:
    values: list[str] = []
    values.extend(plan.risks)
    for step in plan.decomposition.steps:
        values.extend((step.title, step.description, step.expected_output, step.risk_level))
        values.extend(step.affected_areas)
        values.extend(step.verification_strategy)
        if step.human_gate_required:
            values.append("human gate required")
    return "\n".join(values).lower()


def _append_gate(
    gates: list[HumanGateDraft],
    *,
    stage: HumanGateStage,
    reason: str,
    required: bool = True,
    related_step_ids: list[str] | None = None,
) -> None:
    gates.append(
        HumanGateDraft(
            required=required,
            reason=reason,
            stage=stage,
            related_step_ids=_dedupe(related_step_ids),
        )
    )


def merge_human_gates(gates: list[HumanGateDraft] | tuple[HumanGateDraft, ...] | None) -> list[HumanGateDraft]:
    merged: dict[HumanGateStage, HumanGateDraft] = {}
    order: list[HumanGateStage] = []
    for gate in gates or []:
        if gate.stage not in merged:
            merged[gate.stage] = replace(
                gate,
                reason="; ".join(_dedupe([gate.reason])),
                related_step_ids=_dedupe(gate.related_step_ids),
            )
            order.append(gate.stage)
            continue
        current = merged[gate.stage]
        reasons = _dedupe(current.reason.split("; ") + [gate.reason])
        merged[gate.stage] = replace(
            current,
            required=current.required or gate.required,
            reason="; ".join(reasons),
            related_step_ids=_dedupe(current.related_step_ids + gate.related_step_ids),
        )
    return [merged[stage] for stage in order]


def apply_human_gate_policy(
    plan: PlanDraft,
    policy: PlanningPolicy | None = None,
    *,
    human_gate_mode: PlanningHumanGateMode = "policy_based",
    materialization_requested: bool = False,
    fallback_used: str | None = None,
    fallback_reason_code: str | None = None,
    normalizer_auto_fixes: list[str] | None = None,
    language: str | None = None,
) -> PlanDraft:
    if human_gate_mode == "always_skip":
        return replace(plan, human_gates=[])

    resolved_policy = policy or default_planning_policy()
    messages = planning_messages(language)
    gates = list(plan.human_gates or [])
    size = plan.complexity.size

    if size == "M" and plan.open_questions:
        _append_gate(
            gates,
            stage="before_plan_acceptance",
            reason=messages.human_gate_m_unresolved_questions,
        )

    if size in resolved_policy.human_review_sizes:
        _append_gate(
            gates,
            stage="before_plan_acceptance",
            reason=messages.human_gate_size_acceptance_template.format(size=size),
        )
        _append_gate(
            gates,
            stage="before_materialization",
            reason=messages.human_gate_size_materialization_template.format(size=size),
        )

    if plan.complexity.requires_human_review:
        _append_gate(
            gates,
            stage="before_plan_acceptance",
            reason=messages.human_gate_complexity_review,
        )

    if materialization_requested:
        _append_gate(
            gates,
            stage="before_materialization",
            reason=messages.human_gate_materialization,
        )

    if fallback_used == "rule_only" and _size_at_least(size, "M"):
        suffix = f" ({fallback_reason_code})" if fallback_reason_code else ""
        _append_gate(
            gates,
            stage="before_plan_acceptance",
            reason=messages.human_gate_rule_fallback_template.format(size=size, suffix=suffix),
        )

    if normalizer_auto_fixes:
        _append_gate(
            gates,
            stage="before_plan_acceptance",
            reason=messages.human_gate_normalizer_fixes_prefix + ", ".join(_dedupe(normalizer_auto_fixes)),
        )

    gated_steps = [step.id for step in plan.decomposition.steps if step.human_gate_required]
    if gated_steps:
        _append_gate(
            gates,
            stage="before_execution",
            reason=messages.human_gate_step_required,
            related_step_ids=gated_steps,
        )

    high_risk_steps = [step.id for step in plan.decomposition.steps if step.risk_level == "high"]
    if high_risk_steps:
        _append_gate(
            gates,
            stage="before_execution",
            reason=messages.human_gate_high_risk,
            related_step_ids=high_risk_steps,
        )

    risk_text = _risk_text(plan)
    for stage, keywords, reason_key in _RISK_KEYWORDS_BY_STAGE:
        if any(keyword in risk_text for keyword in keywords):
            _append_gate(gates, stage=stage, reason=getattr(messages, reason_key))

    if human_gate_mode == "always_require":
        _append_gate(
            gates,
            stage="before_plan_acceptance",
            reason=messages.human_gate_complexity_review,
        )
        _append_gate(
            gates,
            stage="before_materialization",
            reason=messages.human_gate_materialization,
        )

    return replace(plan, human_gates=merge_human_gates(gates))

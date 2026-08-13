from __future__ import annotations

import json
from typing import Any

from app.api.schemas import (
    WorkItemPlanDetailResponse,
    WorkItemPlanGenerationStatusResponse,
    WorkItemPlanStepResponse,
)

_EMPTY = "-"


def _text(value: object, default: str = _EMPTY) -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _format_bool(value: bool | None) -> str:
    if value is None:
        return _EMPTY
    return "yes" if value else "no"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _json_block(value: Any) -> str:
    return f"```json\n{_json(value)}\n```"


def _model_json(value: Any) -> Any:
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return model_dump(mode="json", by_alias=True, exclude_none=True)
    return value


def _bullet_value(value: Any) -> str:
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return _text(value)
    return f"`{_json(_model_json(value))}`"


def _bullet_lines(items: list[Any] | None) -> list[str]:
    if not items:
        return [f"- {_EMPTY}"]
    return [f"- {_bullet_value(item)}" for item in items]


def _metadata_lines(rows: list[tuple[str, object]]) -> list[str]:
    return [f"- {label}: `{_text(value)}`" for label, value in rows]


def _action_line(name: str, action: Any) -> str:
    if action is None:
        return f"- {name}: `{_EMPTY}`"
    reason = getattr(action, "reason", None)
    suffix = f" — {_text(reason)}" if reason else ""
    return f"- {name}: `{_format_bool(getattr(action, 'allowed', None))}`{suffix}"


def _generation_status_lines(status: WorkItemPlanGenerationStatusResponse | None) -> list[str]:
    if status is None:
        return [f"- {_EMPTY}"]
    lines = _metadata_lines(
        [
            ("Source", status.source),
            ("Outcome", status.outcome),
            ("Degraded", _format_bool(status.degraded)),
            ("Agent status", status.agent_status),
            ("Failure stage", status.failure_stage),
            ("Failure code", status.failure_code),
            ("Failure reason", status.failure_reason),
            ("Fallback used", _format_bool(status.fallback_used)),
            ("Fallback persisted", _format_bool(status.fallback_persisted)),
            ("Semantic quality", status.semantic_quality_status),
            ("Execution plan status", status.execution_plan_status),
            ("Execution plan compiled", _format_bool(status.execution_plan_compiled)),
            ("Configured timeout seconds", status.configured_timeout_seconds),
            ("Actual duration ms", status.actual_duration_ms),
            ("Timeout phase", status.timeout_phase),
            ("Termination status", status.termination_status),
        ]
    )
    lines.extend(
        [
            "",
            "### Action Eligibility",
            _action_line("Regenerate", status.regenerate),
            _action_line("Approve", status.approve),
            _action_line("Materialize", status.materialize),
        ]
    )
    if status.traces:
        lines.extend(["", "### Planning Traces"])
        for trace in status.traces:
            trace_payload = trace.model_dump(mode="json", by_alias=True, exclude_none=True)
            role = trace_payload.get("role", "trace")
            provider = trace_payload.get("provider", _EMPTY)
            duration = trace_payload.get("durationMs", _EMPTY)
            lines.append(f"- `{role}` via `{provider}` — duration `{duration}` ms")
            error_summary = trace_payload.get("errorSummary")
            if error_summary:
                lines.append(f"  - Error: {_text(error_summary)}")
    if status.inferred_fields:
        lines.extend(["", "### Inferred Fields", *_bullet_lines(status.inferred_fields)])
    return lines


def _step_lines(step: WorkItemPlanStepResponse) -> list[str]:
    lines = [
        f"#### {step.step_key}. {step.title}",
        "",
        *_metadata_lines(
            [
                ("Step ID", step.id),
                ("Order", step.step_order),
                ("Risk", step.risk_level),
                ("Human gate required", _format_bool(step.human_gate_required)),
                ("Suggested task type", step.suggested_task_type),
                ("Dependencies", ", ".join(step.dependencies) if step.dependencies else None),
                ("Created", step.created_at),
                ("Updated", step.updated_at),
            ]
        ),
        "",
        _text(step.description),
        "",
        "Expected output:",
        "",
        _text(step.expected_output),
        "",
        "Acceptance criteria:",
        *_bullet_lines(step.acceptance_criteria),
        "",
        "Verification strategy:",
        *_bullet_lines(step.verification_strategy),
        "",
        "Affected areas:",
        *_bullet_lines(step.affected_areas),
    ]
    if step.metadata:
        lines.extend(["", "Metadata:", _json_block(step.metadata)])
    return lines


def render_work_item_plan_markdown(detail: WorkItemPlanDetailResponse) -> str:
    """Render a WorkItem plan detail response as a Markdown document."""

    work_item = detail.work_item
    plan = detail.plan
    lines: list[str] = [
        f"# WorkItem Plan: {work_item.title}",
        "",
        *_metadata_lines(
            [
                ("WorkItem ID", work_item.id),
                ("Project ID", work_item.project_id),
                ("Plan ID", plan.id),
                ("Plan version", plan.version),
                ("Plan status", plan.status),
                ("WorkItem status", work_item.status),
                ("Complexity", f"{plan.complexity_size} / {plan.complexity_score}"),
                ("Strategy", plan.decomposition_strategy),
                ("Validation", plan.validation_status),
                ("Semantic quality", plan.semantic_quality_status),
                ("Execution plan status", plan.execution_plan_status),
                ("Created by", plan.created_by),
                ("Plan created", plan.created_at),
                ("Plan updated", plan.updated_at),
                ("Approved", plan.approved_at),
                ("Rejected", plan.rejected_at),
                ("Superseded", plan.superseded_at),
                ("WorkItem created", work_item.created_at),
                ("WorkItem updated", work_item.updated_at),
            ]
        ),
        "",
        "## WorkItem Description",
        "",
        _text(work_item.description),
        "",
        "## Requirement Summary",
        "",
        _text(plan.requirement_summary),
        "",
        "## Generation Status",
        "",
        *_generation_status_lines(detail.generation_status),
        "",
        "## Open Questions",
        *_bullet_lines(plan.open_questions),
        "",
        "## Risks",
        *_bullet_lines(plan.risks),
        "",
        "## Human Gates",
        *_bullet_lines(plan.human_gates),
        "",
    ]
    if plan.validation_errors:
        lines.extend(["## Validation Errors", *_bullet_lines(plan.validation_errors), ""])
    if plan.semantic_quality_errors:
        lines.extend(["## Semantic Quality Errors", *_bullet_lines(plan.semantic_quality_errors), ""])

    lines.extend(["## Steps", ""])
    if detail.grouped_steps:
        for group in detail.grouped_steps:
            delivery = group.delivery_phase_name or group.delivery_phase_id or "Delivery phase"
            process = group.process_phase_name or group.process_phase_id or "Process phase"
            lines.extend([f"### {delivery} / {process}", ""])
            for step in group.steps:
                lines.extend([*_step_lines(step), ""])
    elif detail.steps:
        for step in detail.steps:
            lines.extend([*_step_lines(step), ""])
    else:
        lines.extend([f"- {_EMPTY}", ""])

    if detail.execution_plan is not None:
        lines.extend(["## Execution Plan", "", _json_block(detail.execution_plan), ""])
    lines.extend(["## Raw Plan JSON", "", _json_block(plan.raw_plan or plan.model_dump(mode="json", by_alias=True)), ""])
    return "\n".join(lines).rstrip() + "\n"

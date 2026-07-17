from requirement_planning.core.types import (
    COMPLEXITY_DIMENSIONS,
    DECOMPOSITION_STRATEGIES,
    REQUIREMENT_SIZES,
)

_RISK_LEVELS = ("low", "medium", "high")
_HUMAN_GATE_STAGES = (
    "before_plan_acceptance",
    "before_materialization",
    "before_execution",
    "before_external_side_effect",
)

_STRING_ARRAY = {"type": "array", "items": {"type": "string"}}
_DIMENSION_SCORES_SCHEMA = {
    "type": "object",
    "properties": {dimension: {"type": "integer"} for dimension in COMPLEXITY_DIMENSIONS},
    "required": list(COMPLEXITY_DIMENSIONS),
    "additionalProperties": False,
}

REQUIREMENT_ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "normalized_goal": {"type": "string"},
        "in_scope": _STRING_ARRAY,
        "out_of_scope": _STRING_ARRAY,
        "assumptions": _STRING_ARRAY,
        "unclear_points": _STRING_ARRAY,
        "acceptance_criteria": _STRING_ARRAY,
        "risk_signals": _STRING_ARRAY,
        "suggested_context_needs": _STRING_ARRAY,
    },
    "required": ["normalized_goal"],
    "additionalProperties": False,
}

COMPLEXITY_ASSESSMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "size": {"type": "string", "enum": list(REQUIREMENT_SIZES)},
        "score": {"type": "integer"},
        "dimension_scores": _DIMENSION_SCORES_SCHEMA,
        "reasons": _STRING_ARRAY,
        "requires_agent": {"type": "boolean"},
        "requires_human_review": {"type": "boolean"},
        "confidence": {"type": "number"},
    },
    "required": ["size", "score", "dimension_scores"],
    "additionalProperties": False,
}

_DELIVERY_PHASE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "order": {"type": "integer"},
        "goal": {"type": "string"},
        "acceptance_criteria": _STRING_ARRAY,
    },
    "required": ["id", "name", "order", "goal"],
    "additionalProperties": False,
}

_PROCESS_PHASE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "order": {"type": "integer"},
        "goal": {"type": "string"},
        "delivery_phase_id": {"type": ["string", "null"]},
    },
    "required": ["id", "name", "order", "goal"],
    "additionalProperties": False,
}

_STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "title": {"type": "string"},
        "description": {"type": "string"},
        "order": {"type": "integer"},
        "expected_output": {"type": "string"},
        "acceptance_criteria": _STRING_ARRAY,
        "dependencies": _STRING_ARRAY,
        "delivery_phase_id": {"type": ["string", "null"]},
        "process_phase_id": {"type": ["string", "null"]},
        "suggested_task_type": {"type": ["string", "null"]},
        "affected_areas": _STRING_ARRAY,
        "verification_strategy": _STRING_ARRAY,
        "risk_level": {"type": "string", "enum": list(_RISK_LEVELS)},
        "human_gate_required": {"type": "boolean"},
    },
    "required": ["id", "title", "description", "order", "expected_output"],
    "additionalProperties": False,
}

_DECOMPOSITION_SCHEMA = {
    "type": "object",
    "properties": {
        "strategy": {"type": "string", "enum": list(DECOMPOSITION_STRATEGIES)},
        "delivery_phases": {"type": "array", "items": _DELIVERY_PHASE_SCHEMA},
        "process_phases": {"type": "array", "items": _PROCESS_PHASE_SCHEMA},
        "steps": {"type": "array", "items": _STEP_SCHEMA},
    },
    "required": ["strategy", "steps"],
    "additionalProperties": False,
}

_HUMAN_GATE_SCHEMA = {
    "type": "object",
    "properties": {
        "required": {"type": "boolean"},
        "reason": {"type": "string"},
        "stage": {"type": "string", "enum": list(_HUMAN_GATE_STAGES)},
        "related_step_ids": _STRING_ARRAY,
    },
    "required": ["required", "reason", "stage"],
    "additionalProperties": False,
}

PLAN_DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "requirement_summary": {"type": "string"},
        "decomposition": _DECOMPOSITION_SCHEMA,
        "open_questions": _STRING_ARRAY,
        "risks": _STRING_ARRAY,
        "human_gates": {"type": "array", "items": _HUMAN_GATE_SCHEMA},
    },
    "required": ["requirement_summary", "decomposition"],
    "additionalProperties": False,
}

PLAN_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "approved": {"type": "boolean"},
        "issues": _STRING_ARRAY,
        "suggestions": _STRING_ARRAY,
        "confidence": {"type": "number"},
    },
    "required": ["approved", "issues", "suggestions"],
    "additionalProperties": False,
}

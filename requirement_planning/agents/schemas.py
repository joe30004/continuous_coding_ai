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
_GENERIC_OBJECT = {"type": "object"}
_HINT_STRING = {"type": "string"}
_HINT_NUMBER = {"type": "number"}
_HINT_BOOLEAN = {"type": "boolean"}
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
        "metadata": _GENERIC_OBJECT,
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

_HINT_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "source": _HINT_STRING,
        "confidence": _HINT_NUMBER,
        "reason": _HINT_STRING,
    },
    "additionalProperties": True,
}

_ISOLATION_HINT_SCHEMA = {
    "type": "object",
    "properties": {
        "worktree_required": _HINT_BOOLEAN,
        "branch_recommended": _HINT_BOOLEAN,
        "source": _HINT_STRING,
        "confidence": _HINT_NUMBER,
        "reason": _HINT_STRING,
    },
    "additionalProperties": False,
}

_TASK_SPLIT_HINT_SCHEMA = {
    "type": "object",
    "properties": {
        "recommended": _HINT_BOOLEAN,
        "reason": _HINT_STRING,
        "max_parallel_tasks": {"type": ["integer", "null"]},
        "suggested_task_type": {"type": ["string", "null"]},
        "source": _HINT_STRING,
        "confidence": _HINT_NUMBER,
    },
    "additionalProperties": False,
}

PREDICTION_HINTS_SCHEMA = {
    "type": "object",
    "properties": {
        "affected_areas": {"type": "array", "items": _HINT_ITEM_SCHEMA},
        "affected_paths": {"type": "array", "items": _HINT_ITEM_SCHEMA},
        "capability_lock_hints": {"type": "array", "items": _HINT_ITEM_SCHEMA},
        "required_capabilities": _STRING_ARRAY,
        "isolation": _ISOLATION_HINT_SCHEMA,
        "human_gate_hints": {"type": "array", "items": _HINT_ITEM_SCHEMA},
        "verification": {"type": "array", "items": _HINT_ITEM_SCHEMA},
        "task_split": _TASK_SPLIT_HINT_SCHEMA,
        "conflicts": {"type": "array", "items": _GENERIC_OBJECT},
        "requires_human_review": {"type": "boolean"},
        "sources": _STRING_ARRAY,
    },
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
        "prediction_hints": PREDICTION_HINTS_SCHEMA,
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

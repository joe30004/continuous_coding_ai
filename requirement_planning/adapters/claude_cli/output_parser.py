import json
from typing import Any

from requirement_planning.agents import (
    PlanningAgentInvalidOutputError,
    PlanningAgentParseError,
    PlanningAgentSchemaValidationError,
)
from requirement_planning.agents.conversion import canonicalize_payload
from requirement_planning.agents.schema_validation import (
    SchemaValidationError,
    validate_json_schema_instance,
)


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if len(lines) >= 3 and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return stripped


def _extract_balanced_object(text: str) -> str:
    start = text.find("{")
    if start < 0:
        return text
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(text[start:], start=start):
        if escaped:
            escaped = False
            continue
        if char == "\\" and in_string:
            escaped = True
            continue
        if char == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return text


def _json_loads_lenient(text: str) -> Any:
    candidates = [text.strip(), _strip_fence(text), _extract_balanced_object(_strip_fence(text))]
    last_error: json.JSONDecodeError | None = None
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
    raise PlanningAgentParseError(f"Invalid JSON output: {last_error}") from last_error


def parse_claude_cli_output(stdout: str, schema: dict[str, Any]) -> dict[str, Any]:
    parsed = _json_loads_lenient(stdout)
    if isinstance(parsed, dict) and isinstance(parsed.get("result"), str):
        parsed = _json_loads_lenient(parsed["result"])
    if not isinstance(parsed, dict):
        raise PlanningAgentInvalidOutputError("Agent output must be a JSON object")
    canonical = canonicalize_payload(parsed)
    if not isinstance(canonical, dict):
        raise PlanningAgentInvalidOutputError("Agent output must be a JSON object")
    try:
        validate_json_schema_instance(canonical, schema)
    except SchemaValidationError as exc:
        raise PlanningAgentSchemaValidationError(str(exc)) from exc
    return canonical

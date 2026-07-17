from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SchemaIssue:
    path: str
    message: str


class SchemaValidationError(ValueError):
    def __init__(self, issues: list[SchemaIssue]):
        self.issues = issues
        message = "; ".join(f"{issue.path}: {issue.message}" for issue in issues)
        super().__init__(message)


def _type_matches(instance: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(instance, dict)
    if expected == "array":
        return isinstance(instance, list)
    if expected == "string":
        return isinstance(instance, str)
    if expected == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if expected == "number":
        return isinstance(instance, int | float) and not isinstance(instance, bool)
    if expected == "boolean":
        return isinstance(instance, bool)
    if expected == "null":
        return instance is None
    return True


def _validate(instance: Any, schema: dict[str, Any], path: str, issues: list[SchemaIssue]) -> None:
    expected_type = schema.get("type")
    if isinstance(expected_type, list):
        if not any(_type_matches(instance, candidate) for candidate in expected_type):
            issues.append(SchemaIssue(path, f"Expected one of {expected_type}"))
            return
    elif isinstance(expected_type, str) and not _type_matches(instance, expected_type):
        issues.append(SchemaIssue(path, f"Expected {expected_type}"))
        return

    enum = schema.get("enum")
    if enum is not None and instance not in enum:
        issues.append(SchemaIssue(path, f"Expected one of {enum}"))
        return

    if expected_type == "object" or (expected_type is None and isinstance(instance, dict)):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        for key in required:
            if key not in instance:
                issues.append(SchemaIssue(f"{path}.{key}" if path else key, "Missing required property"))
        if schema.get("additionalProperties") is False:
            for key in instance:
                if key not in properties:
                    issues.append(SchemaIssue(f"{path}.{key}" if path else key, "Unknown property"))
        for key, value in instance.items():
            if key in properties:
                child_path = f"{path}.{key}" if path else key
                _validate(value, properties[key], child_path, issues)

    if expected_type == "array" or (expected_type is None and isinstance(instance, list)):
        item_schema = schema.get("items")
        if item_schema:
            for index, value in enumerate(instance):
                _validate(value, item_schema, f"{path}[{index}]", issues)


def validate_json_schema_instance(instance: Any, schema: dict[str, Any]) -> None:
    issues: list[SchemaIssue] = []
    _validate(instance, schema, "", issues)
    if issues:
        raise SchemaValidationError(issues)

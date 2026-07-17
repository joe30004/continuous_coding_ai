from dataclasses import replace

from .types import RequirementInput, RequirementSource

_ALLOWED_SOURCES: tuple[RequirementSource, ...] = ("manual", "scheduler", "api", "agent")


class RequirementNormalizationError(ValueError):
    pass


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def normalize_requirement(input: RequirementInput) -> RequirementInput:
    title = input.title.strip()
    if not title:
        raise RequirementNormalizationError("Requirement title is required")

    source = input.source or "manual"
    if source not in _ALLOWED_SOURCES:
        raise RequirementNormalizationError(f"Unsupported requirement source: {source}")

    return replace(
        input,
        id=_clean_optional(input.id),
        title=title,
        description=(input.description or "").strip(),
        requester=_clean_optional(input.requester),
        source=source,
        metadata=dict(input.metadata or {}),
    )

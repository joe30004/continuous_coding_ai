---
paths:
  - requirement_planning/core/**
  - requirement_planning/agents/**
  - requirement_planning/adapters/**
---
# Planning Boundaries
- Keep `requirement_planning/core/` pure; use dataclasses in `requirement_planning/core/types.py` and return validated plans.
- Preserve `RequirementSize`, dependency-cycle checks, semantic-quality checks, localization, and human-gate policy.
- Keep Claude CLI output schema-validated through `requirement_planning/adapters/claude_cli/output_parser.py`.
- Keep project context injection in `app/integrations/requirement_planning/`, not in core.

---
paths:
  - tests/**
  - scripts/**
  - app/static/ui/**
---
# Verification Patterns
- Use `python -m pytest` with focused files or `-k` selectors first.
- Run `python -m ruff check app tests requirement_planning scripts` for Python changes.
- API/runtime changes require `python scripts/smoke_check.py --expect degraded` when Temporal is unavailable.
- Temporal changes require server, worker, API, and an HTTP-driven path when runtime validation is feasible.
- UI changes must validate `/ui`, JavaScript syntax, relevant API calls, and persistence after refresh.

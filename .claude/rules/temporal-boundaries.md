---
paths:
  - app/temporal_app/**
  - app/workflows/**
  - app/services/**
---
# Temporal and Execution Boundaries
- Keep `app/temporal_app/workflows.py` deterministic: no SQLite, filesystem, git, network, subprocess, or wall-clock calls.
- Put side effects in `app/temporal_app/activities.py` or `app/services/` and make retries/idempotency explicit.
- Preserve `human_gate`, `resource_lock`, `spec_freeze`, and `patch_queue` checks before execution.
- Keep workflow YAML permissions aligned with `app/workflows/validator.py` and declared command/path scopes.

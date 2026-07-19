# Plan: configurable implement-node Claude execution durations

## Context

The current implement flow has two time limits that are mostly hard-coded: local Claude CLI backends default to 600 seconds, while Temporal task graph activities default to 12 minutes. The user wants these maximum durations to be configurable from the UI, with **global defaults plus per-node overrides**, and is comfortable allowing the outer task graph limit to be raised up to **1 hour**.

The intended outcome is that operators can raise or lower the time budget for Claude-powered implement nodes without editing code, while workflow authors can still override a specific node when needed.

## Recommended approach

### 1. Add a persisted runtime limits settings model

Create a small validated settings module for runtime limits, following the existing backend profile YAML pattern rather than introducing a database migration.

Modify/add representative files:

- `app/config.py`
  - Add a path setting such as `runtime_limits_path: str = "./runtime_limits.yaml"` and normalize it with existing `resolve_app_path()`.
- New helper module, e.g. `app/platform_nodes/runtime_limits.py` or `app/temporal_app/runtime_limits.py`
  - Define defaults:
    - `agent_backend_timeout_seconds = 600`
    - `task_graph_activity_timeout_seconds = 720`
  - Validate both as `1..3600` seconds.
  - Provide helpers similar to backend profiles:
    - `default_runtime_limits_yaml()`
    - `load_runtime_limits()`
    - `read_runtime_limits_text()` or structured read
    - `write_runtime_limits(...)`
    - `validate_runtime_limits(...)`
    - clamp/resolve helpers for safe fallbacks.

This keeps existing behavior when the file is absent, and gives the UI a durable place to save settings.

### 2. Support backend-neutral Claude execution timeout

Update backend config and construction so both local CLI and SDK-backed Claude calls share the same effective timeout concept.

Modify:

- `app/platform_nodes/agent_backends/config.py`
  - Keep `LocalCliBackendConfig.timeout_seconds` but add a useful description for UI help text.
  - Add `timeout_seconds: int | None = Field(default=None, gt=0, le=3600, description=...)` to `AnthropicSdkBackendConfig`.
- `app/platform_nodes/agent_backends/profiles.py`
  - Allow `LocalCliProfileConfig.timeout_seconds` to be optional.
  - Update built-in profile YAML so `claude_code` / `claude_patch` can inherit the global default rather than always hardcoding `600`.
  - Preserve compatibility with existing profile files that still explicitly set `timeout_seconds`.
- `app/platform_nodes/agent_backends/registry.py`
  - Resolve effective timeout using this precedence:
    1. Node backend override: `with.backend.timeout_seconds`
    2. Workflow default backend override: `spec.defaults.agent_backend.timeout_seconds`
    3. Named local CLI profile timeout, if set
    4. Global runtime limit `agent_backend_timeout_seconds`
    5. Fallback `600`
  - Pass the resolved timeout to `LocalCliBackend` and `AnthropicSdkBackend`.
- `app/platform_nodes/agent_backends/anthropic_sdk.py`
  - Accept `timeout_seconds`.
  - Configure the Anthropic SDK request/client timeout with that value.
  - Convert SDK timeout errors into `AgentBackendTimeoutError`.
  - Include `timeout_seconds` in `AgentUsage` metadata.

For hard maximum semantics, prefer disabling SDK retries for these agent calls or clearly document retry behavior, since SDK retries can otherwise extend total wall-clock duration beyond a single timeout value.

### 3. Make Temporal task graph activity timeout configurable

Modify:

- `app/temporal_app/activities.py`
  - Extend `plan_task_execution()` so it includes the currently effective `task_graph_activity_timeout_seconds` in the plan returned to the workflow.
- `app/temporal_app/workflows.py`
  - Keep `GRAPH_ACTIVITY_TIMEOUT = timedelta(minutes=12)` as a fallback for compatibility.
  - After `plan_task_execution`, derive `graph_activity_timeout = timedelta(seconds=plan.get("task_graph_activity_timeout_seconds", 720))`.
  - Use that value for:
    - `run_task_graph`
    - `run_task_graph_for_workflow_run`
    - `resume_task_graph_after_human_gate`

Using the activity result keeps Temporal workflow replay deterministic: new workflow runs read the current setting once through `plan_task_execution`; old histories replay with their recorded plan.

### 4. Add UI entry points

The UI is inline in `app/api/routes.py`, so keep changes localized.

Modify:

- `app/api/schemas.py`
  - Add request/response schemas for structured runtime limits, e.g. `RuntimeLimitsResponse` and `UpdateRuntimeLimitsRequest` with `ge=1, le=3600`.
- `app/api/routes.py`
  - Add endpoints:
    - `GET /runtime-limits`
    - `PUT /runtime-limits`
    - Optional: `POST /runtime-limits/validate` if mirroring backend profile UX.
  - Add a “运行时长 / Agent 超时” section near the existing Backend configuration page.
  - Fields:
    - “默认 Claude 执行超时（秒）” → global backend timeout.
    - “任务图执行超时（秒）” → Temporal graph activity timeout per attempt.
  - Help text should state:
    - Per-node `backend.timeout_seconds` overrides the global Claude execution timeout.
    - Task graph timeout is per activity attempt; retries may make total elapsed time longer.
    - The task graph timeout should generally be larger than the longest Claude execution timeout plus graph overhead.

### 5. Improve generic node config form bounds

Per-node overrides already flow through JSON schemas exposed by `/builtins` and rendered by the generic node config editor.

Modify:

- `app/api/routes.py` `renderSchemaField()` numeric branch
  - Map JSON Schema bounds to HTML attributes:
    - `minimum` / `exclusiveMinimum` → `min`
    - `maximum` / `exclusiveMaximum` → `max`
    - integer → `step="1"`
  - Continue showing schema `description` as help text.

This makes `backend.timeout_seconds` visible and bounded in the workflow node editor without special-casing implement nodes.

### 6. Update examples and catalog descriptions

Modify:

- `app/platform_nodes/agent_backends/registry.py`
  - Update Local CLI and Anthropic SDK backend examples to show `timeout_seconds`.
  - Update workflow examples to show both workflow default backend timeout and per-node override.
- `app/platform_nodes/agent_backends/config.py`
  - Add field descriptions so `/backends`, `/builtins`, and the form renderer explain the timeout semantics.

Example shape to support:

```yaml
spec:
  defaults:
    agent_backend:
      type: local_cli
      profile: claude_patch
      timeout_seconds: 1800
  nodes:
    - id: implement
      uses: builtin:agent_implement
      with:
        backend:
          type: local_cli
          profile: claude_patch
          timeout_seconds: 2400
        allowed_paths:
          - "src/**"
```

### 7. Backward compatibility

- Existing workflows remain valid.
- Existing default behavior remains effectively:
  - Claude backend timeout: 600 seconds.
  - Task graph activity timeout: 720 seconds.
- Existing custom backend profile files with explicit `timeout_seconds: 600` continue to override the new global default. Document this in UI help text or backend profile display.
- New built-in/default profile text should inherit global defaults where possible.

## Verification

Run targeted tests and an end-to-end UI smoke check.

Recommended automated tests:

1. `tests/test_agent_nodes.py`
   - Validate local and SDK backend `timeout_seconds` bounds: `0` rejected, `3600` accepted, `3601` rejected.
   - Verify effective timeout precedence: node override > profile timeout > global default > fallback.
   - Verify local CLI timeout still raises `AgentBackendTimeoutError`.
   - Add an SDK backend test using a fake/monkeypatched Anthropic client to verify timeout wiring and timeout-error conversion.

2. `tests/test_temporal_activities.py`
   - Verify `plan_task_execution()` includes `task_graph_activity_timeout_seconds` from runtime limits.
   - Verify missing config file falls back to `720`.

3. `tests/test_worker_runtime.py` or workflow-level tests, if practical
   - Verify `TaskWorkflow.run()` uses the plan-provided graph timeout for graph activities, while retaining fallback behavior.

4. `tests/test_api_tasks.py` or a new API test file
   - `GET /runtime-limits` returns defaults when config file is absent.
   - `PUT /runtime-limits` persists valid values.
   - Out-of-range values return validation errors.

5. `tests/test_workflow_yaml.py`
   - Workflow YAML accepts `backend.timeout_seconds` for implement nodes.
   - Invalid timeout values fail workflow validation.

Manual verification:

- Start the app with the project run path.
- Open `/ui`.
- Update global runtime limits from the new UI section and reload to confirm persistence.
- Edit a workflow implement node and set `backend.timeout_seconds`; confirm the number input has min/max/step and the saved workflow contains the override.
- Run a small implement workflow with a short timeout to confirm timeout failure is reported cleanly.
- Run with a larger timeout and confirm normal patch generation still works.

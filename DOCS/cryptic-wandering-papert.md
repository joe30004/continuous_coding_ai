# Plan: Add 15 builtin DAG nodes and a Builtins menu

## Context

The project already has a platform-node registry for workflow DAG nodes. Current nodes are registered in `app/platform_nodes/builtins/current_graph.py` through `NodeRegistry`, then validated by `app/workflows/validator.py` and executed by `app/workflows/compiler.py`. The user wants the recommended 15 additional `builtin:*` nodes added and wants a dedicated menu/page to list builtins.

Important implementation constraint: the current workflow runtime is intentionally serial. `app/workflows/validator.py` rejects branching and fan-in through `_ensure_serial(...)`, and `app/workflows/compiler.py` creates only static unconditional edges from `needs`. So this implementation should register all 15 builtins and make them useful/visible, but keep `switch`, `join`, `map`, `suspend`, and `manual_approval` as safe MVP nodes that emit structured decision/checkpoint/request artifacts rather than introducing real conditional routing, fan-in, dynamic fan-out, or Temporal resume behavior in this iteration.

## Recommended Approach

### 1. Extend builtin catalog metadata

Modify `app/platform_nodes/registry.py`:

- Extend `NodeRegistration` with optional display/catalog fields:
  - `title: str | None`
  - `description: str | None`
  - `category: str | None`
- Extend `NodeRegistry.register(...)` to accept and store these fields.
- Preserve the existing duplicate-key behavior.

Update all registrations in `app/platform_nodes/builtins/current_graph.py` to include concise metadata for both existing and new builtins. This makes the new menu data-driven instead of hardcoding builtin docs in frontend JavaScript.

### 2. Add a focused builtin implementation module

Add a new module such as `app/platform_nodes/builtins/platform.py` for non-agent platform nodes.

Reuse existing utilities instead of duplicating behavior:

- From `app/platform_nodes/builtins/generic.py`:
  - `_project_root`
  - `_resolve_project_path`
  - `_resolve_cwd`
  - `_ensure_write_allowed`
  - `_ensure_command_allowed`
  - `_render_template`
  - `_normalize_executable`
  - `_stringify_output`
- From `app/graph/task_graph.py`:
  - `_append_artifact`
  - `_artifact_payload`
  - `preview_field`
- From `app/platform_nodes/builtins/agent.py`:
  - existing Anthropic SDK streaming pattern for the new review node.

Each config model should be a Pydantic `BaseModel` with `ConfigDict(extra="forbid")`, following `RunCommandConfig`, `WriteFilesConfig`, and `AgentImplementConfig`.

### 3. Implement the 15 builtins with MVP semantics

Register these exact keys in `app/platform_nodes/builtins/current_graph.py`:

#### Control/checkpoint nodes

- `builtin:noop`
  - Config: optional `message`.
  - Emits `NOOP_RESULT`.
  - No side effects.

- `builtin:switch`
  - Config: `value`, `cases`, optional `default`.
  - Renders `value`, selects matching case/default, emits `SWITCH_RESULT`.
  - Does not route workflow branches yet; artifact should clearly state routing is not enforced in MVP.

- `builtin:join`
  - Config: optional `inputs`, `strategy="serial_checkpoint"`.
  - Emits `JOIN_RESULT` summarizing configured inputs and current artifact count.
  - Does not enable fan-in; `_ensure_serial(...)` remains unchanged.

- `builtin:map`
  - Config: `items`, optional `item_template`.
  - Emits `MAP_RESULT` with rendered item records.
  - Does not dynamically expand graph nodes.

- `builtin:suspend`
  - Config: `reason`, optional `resume_hint`.
  - Emits `SUSPEND_REQUEST`.
  - Returns `SUCCEEDED` with payload field such as `enforced: false` because current Temporal flow cannot actually pause/resume mid-activity.

- `builtin:manual_approval`
  - Config: `prompt`, `approved: bool = False`, optional `approver`, optional `note`.
  - Emits `MANUAL_APPROVAL_REQUEST`.
  - If `approved=True`, return `SUCCEEDED`; otherwise return `FAILED` with a clear pending/rejected payload.
  - Do not implement interactive approval/resume in this iteration.

- `builtin:debug`
  - Config: optional `message`, `include_project: bool = True`, `include_artifacts: bool = False`, `artifact_limit`.
  - Emits `DEBUG_INFO` containing sanitized task/project/artifact summaries.
  - Avoid environment variables, permissions dumps, secrets, and raw large payloads.

#### External/integration/artifact nodes

- `builtin:http_request`
  - Config: method, URL, optional headers/body, timeout, expected statuses.
  - Use stdlib `urllib.request` to avoid adding dependencies.
  - Render URL/body/header values via `_render_template`.
  - Cap response body size and redact sensitive headers such as `Authorization`, `Cookie`, `Set-Cookie`.
  - Emits `HTTP_RESPONSE` and fails when status is not expected.
  - Capability: `network.http`.

- `builtin:git_checkout`
  - Config: `ref`, optional `cwd`, `create_branch: bool = False`.
  - Use safe cwd resolution and `subprocess.run(..., shell=False)` like `run_command`.
  - Enforce existing command permissions for `git` via `_ensure_command_allowed`.
  - Emits `GIT_CHECKOUT_RESULT`.
  - Capability: `process.exec`.

- `builtin:upload_artifact`
  - Config: `path`, optional `name`, `include_content: bool = True`, `max_bytes`.
  - Resolve path under project root using `_resolve_project_path`.
  - Read file content if text and within max size; otherwise include metadata/preview only.
  - Emits `ARTIFACT_UPLOAD_RESULT` into workflow state; no external blob store in this iteration.
  - Capability: `filesystem.read`.

- `builtin:download_artifact`
  - Config: `path`, optional `artifact_type`, optional `artifact_name`, `content_key="content"`, `overwrite: bool = False`.
  - Find the most recent matching prior artifact from `state["artifacts"]`.
  - Write content to a safe project-relative path after `_ensure_write_allowed`.
  - Emits `ARTIFACT_DOWNLOAD_RESULT`.
  - Capability: `filesystem.write`.

#### Quality command wrappers

Implement these as thin command wrappers around the `run_command` pattern, but emitting distinct artifact types:

- `builtin:run_tests`
  - Default argv: `['python', '-m', 'pytest']`.
  - Emits `TEST_RESULT`.
  - Capability: `process.exec`.

- `builtin:run_lint`
  - Default argv: `['python', '-m', 'ruff', 'check', '.']`.
  - Emits `LINT_RESULT`.
  - Capability: `process.exec`.

- `builtin:run_typecheck`
  - Default argv: `['python', '-m', 'mypy', '.']`.
  - Emits `TYPECHECK_RESULT`.
  - Capability: `process.exec`.

All three should accept override `argv`, `cwd`, and `timeout_seconds`, normalize `python`/`python3`, use `shell=False`, and return failed status on non-zero exit code or timeout.

#### Agent review node

Modify `app/platform_nodes/builtins/agent.py`:

- Add `AgentReviewConfig` with fields such as:
  - `instruction: str | None = None`
  - `model: str = "claude-opus-4-8"`
  - `effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"`
  - `max_tokens: int = Field(default=64000, gt=0, le=128000)`
  - `context_artifact_limit: int = Field(default=10, ge=0, le=50)`
  - optionally `paths: list[str] = []` as metadata only unless file-read permission is added later.
- Add `agent_review(...)` that builds a review prompt from task title/description/project/recent artifacts.
- Reuse the official Anthropic Python SDK pattern already present in `_invoke_claude_for_patch`:
  - `anthropic.Anthropic()`
  - `client.messages.stream(...)`
  - `model=config.model`
  - `max_tokens=config.max_tokens`
  - `thinking={"type": "adaptive"}`
  - `output_config={"effort": config.effort}`
  - `stream.get_final_message()`
  - check `message.stop_reason == "refusal"` before reading text.
- Emit `AGENT_REVIEW_RESULT` with review text, model, effort, and request id.
- Capability: `llm.call` only. It should not write files.

### 4. Extend validation permissions narrowly

Modify `app/workflows/validator.py`:

- Keep existing permission checks for:
  - `filesystem.write`
  - `process.exec`
  - `llm.call`
- Add:
  - `filesystem.read` → requires `spec.permissions.filesystem.read`
  - `network.http` → requires `spec.permissions.network.http.allow`

Do not remove `_ensure_serial(...)` in this iteration. That protects the existing runtime from unsupported true branching/fan-in.

Node-level implementation should also enforce its own safe behavior:

- HTTP: scheme `http`/`https`, timeout, size cap, header redaction.
- File paths: project-relative, no `..`, no `.git`, no absolute paths.
- Commands: list argv, `shell=False`, executable allowlist through existing command permission logic.

### 5. Add artifact mappings

Modify `app/graph/schemas.py`:

Add new artifact types to `ARTIFACT_STAGE_BY_TYPE`:

- `NOOP_RESULT`
- `SWITCH_RESULT`
- `JOIN_RESULT`
- `MAP_RESULT`
- `SUSPEND_REQUEST`
- `MANUAL_APPROVAL_REQUEST`
- `HTTP_RESPONSE`
- `GIT_CHECKOUT_RESULT`
- `ARTIFACT_UPLOAD_RESULT`
- `ARTIFACT_DOWNLOAD_RESULT`
- `TEST_RESULT`
- `LINT_RESULT`
- `TYPECHECK_RESULT`
- `AGENT_REVIEW_RESULT`
- `DEBUG_INFO`

Suggested stages:

- Control/checkpoint: `PLAN`
- External/artifact/git/http: `IMPLEMENT`
- Quality/review/debug: `VERIFY`

Mirror these mappings in the frontend JavaScript artifact map inside `app/api/routes.py` so UI grouping remains consistent.

### 6. Add Builtins API endpoint

Modify `app/api/schemas.py`:

- Add `BuiltinNodeResponse` with fields:
  - `key: str`
  - `title: str | None`
  - `description: str | None`
  - `category: str | None`
  - `stage: str`
  - `artifact_type: str`
  - `capabilities: list[str]`
  - `side_effect_level: str`
  - `output_artifacts: list[str]`
  - `config_schema: dict[str, Any]`

Modify `app/api/routes.py`:

- Add a converter from `NodeRegistration` to `BuiltinNodeResponse`.
- Add `GET /builtins`, using `build_default_registry()` and sorted `registry.keys()`.
- Return only registry metadata and JSON schemas. Do not execute nodes or access task repository.

### 7. Add dedicated Builtins menu/page

Modify the inline UI in `app/api/routes.py`:

- Add sidebar nav link:
  - `data-route="builtins"`
  - `href="#/builtins"`
  - label can be `Builtins` / `内置节点`.
- Add page section:
  - `id="page-builtins"`
  - `data-page="builtins"`
  - include filter/summary area and `id="builtins-list"`.
- Extend JS state with `builtins: []` and optional selected filter.
- Add `builtins` to `getRouteFromHash()` allowed route list.
- Add `loadBuiltins()` that calls `/builtins`.
- Add `renderBuiltins()`/`renderBuiltinCard(node)`.
- Add a `builtins` branch to `refreshCurrentPage()`.
- Reuse existing UI classes (`panel`, `stack`, `badge`, `detail-grid`, `workflow-node-list`, `node-card`, `details > pre`) rather than adding a separate frontend framework.
- Render config schemas escaped in `<pre>` only.

### 8. Tests

Update/add tests in these areas:

- `tests/test_workflow_yaml.py`
  - Assert registry includes all 15 new builtin keys.
  - Assert representative capabilities and output artifacts.
  - Assert validator rejects missing permissions for `network.http`, `filesystem.read`, `filesystem.write`, `process.exec`, and `llm.call` as applicable.
  - Keep existing serial-branching rejection tests unchanged.

- `tests/test_generic_nodes.py` or new focused tests such as `tests/test_platform_nodes.py`
  - Direct node-call tests for `noop`, `switch`, `join`, `map`, `suspend`, `manual_approval`, `debug`.
  - Deterministic command-wrapper tests using safe `python -c ...` commands.
  - File artifact upload/download path and permission tests.
  - HTTP tests using monkeypatch/local stubs rather than real internet.
  - `git_checkout` test via monkeypatched subprocess or a temporary git repo.

- `tests/test_agent_nodes.py`
  - Add `agent_review` test by monkeypatching the Claude invocation helper.
  - Verify it emits `AGENT_REVIEW_RESULT` and does not write files.

- `tests/test_api_tasks.py`
  - Add `GET /builtins` API test.
  - Assert response contains current builtins plus the 15 new ones.
  - Assert metadata and `config_schema` are present.
  - Extend UI smoke test to assert `page-builtins`, `data-route="builtins"`, `/builtins`, `loadBuiltins`, and `renderBuiltins` exist.

## Verification

After implementation, run targeted tests first:

```bash
python -m pytest tests/test_workflow_yaml.py
python -m pytest tests/test_generic_nodes.py
python -m pytest tests/test_agent_nodes.py
python -m pytest tests/test_api_tasks.py
```

Then run the full suite:

```bash
python -m pytest
```

Also run lint if available in the project:

```bash
python -m ruff check app tests
```

For end-to-end UI verification after tests pass:

- Start the app using the project run workflow.
- Open the UI in a browser.
- Navigate to `#/builtins`.
- Confirm the dedicated Builtins page renders.
- Confirm existing and new builtins appear.
- Confirm config schemas expand safely.
- Confirm workflow validation still rejects unsupported branching/fan-in.

## Explicit Non-goals for This Iteration

- Do not implement real conditional routing for `builtin:switch`.
- Do not implement real fan-in for `builtin:join`.
- Do not implement dynamic graph expansion for `builtin:map`.
- Do not implement Temporal signal/resume support for `builtin:suspend` or `builtin:manual_approval`.
- Do not add external artifact/blob storage.
- Do not make `agent_review` modify files.

These can be designed as later stages after the serial MVP remains stable and visible in the new Builtins menu.

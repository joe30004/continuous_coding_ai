# Plan: Make backend-aware BUILTINS configurable with local CLI default

## Context

The project already has two agent backend implementations: `anthropic_sdk` and `local_cli`. However, backend configurability is currently split and incomplete: `builtin:agent_implement_cli` can use `local_cli`, while `builtin:agent_implement`, `builtin:agent_implement_in_worktree`, `builtin:agent_review`, and `builtin:requirement_breakdown` still default to or directly call the Anthropic SDK path. The requested outcome is to audit all BACKEND-related BUILTINS, make backend selection configurable, and default them to local CLI.

The recommended target behavior is:

- All agent/Claude BACKEND-related builtins accept a backend config.
- Default backend is `local_cli` with `command: ["claude", "-p"]` and `timeout_seconds: 600`.
- `anthropic_sdk` remains available as an explicit override.
- Local CLI execution is permission-gated everywhere it can be selected.
- Existing Anthropic SDK request shape remains current: `claude-opus-4-8`, adaptive thinking, `output_config.effort`, and streaming via `messages.stream(...).get_final_message()`.

## Recommended implementation

### 1. Unify backend config models

Modify `app/platform_nodes/builtins/agent.py`:

- Introduce a shared discriminated backend config union for:
  - `AnthropicSdkBackendConfig`
  - `LocalCliBackendConfig`
- Give `LocalCliBackendConfig.command` a default factory returning `["claude", "-p"]`.
- Change these configs to use the shared backend union and default to `LocalCliBackendConfig`:
  - `AgentImplementConfig`
  - `AgentImplementInWorktreeConfig` via inheritance
  - `AgentReviewConfig` by adding `backend`
  - `RequirementBreakdownConfig` by adding `backend`
- Keep `AgentImplementCliConfig` for backward compatibility. It may remain CLI-only, but should benefit from the same local CLI defaults.

### 2. Generalize backend execution beyond patch generation

Modify:

- `app/platform_nodes/agent_backends/base.py`
- `app/platform_nodes/agent_backends/local_cli.py`
- `app/platform_nodes/agent_backends/anthropic_sdk.py`
- `app/platform_nodes/agent_backends/registry.py`
- `app/platform_nodes/builtins/agent.py`

The current abstraction is patch-oriented (`AgentPatchBackend.generate_patch`). Add a generic text-generation path, or refactor the existing backend interface so both patch and non-patch agent nodes can call the same backend. Reuse the existing backend classes and registry instead of adding a separate execution stack.

For local CLI, preserve the current subprocess behavior and stdout handling. Ensure CLI prompts include the applicable system prompt content, since local CLI does not receive a separate SDK `system=` argument. This is important for:

- implementation patch instructions
- review instructions
- requirement breakdown instructions

Then route these through the backend registry:

- `_generate_patch_response`
- `_invoke_claude_for_review`
- `_invoke_claude_for_requirement_breakdown`

After this, direct Anthropic SDK usage should live behind the Anthropic backend implementation, not in individual builtin functions.

### 3. Apply workflow defaults to every backend-aware builtin

Modify `app/workflows/models.py`:

- Change `WorkflowDefaultsSpec.agent_backend` from local-cli-only to the same backend union, allowing both `local_cli` and explicit `anthropic_sdk` defaults.

Modify `app/workflows/validator.py`:

- Replace the current `node.uses == "builtin:agent_implement_cli"` check with a backend-aware set such as:
  - `builtin:agent_implement`
  - `builtin:agent_implement_cli`
  - `builtin:agent_implement_in_worktree`
  - `builtin:agent_review`
  - `builtin:requirement_breakdown`
- Preserve the existing merge semantics: workflow default first, node-level `with.backend` override second.
- Only merge default fields into compatible backend types. Do not merge a local CLI default into a node that explicitly selects `anthropic_sdk`.

### 4. Add backend-sensitive command permission checks

Modify `app/platform_nodes/builtins/agent.py` and `app/workflows/validator.py`.

Currently only `builtin:agent_implement_cli` calls `generic._ensure_command_allowed(...)`. Move or duplicate this check into shared backend execution so every resolved `local_cli` backend is checked at runtime, including:

- `builtin:agent_implement`
- `builtin:agent_implement_in_worktree`
- `builtin:agent_review`
- `builtin:requirement_breakdown`

Also update validation so any node whose resolved backend is `local_cli` requires `spec.permissions.commands.allow`. This avoids a permission gap when non-CLI builtin keys become backend-polymorphic.

Keep SDK-only resolved configs requiring `llm.allow` but not command permissions.

### 5. Update registry/catalog metadata

Modify:

- `app/platform_nodes/builtins/current_graph.py`
- `app/platform_nodes/agent_backends/registry.py`
- `app/api/routes.py` only if schema assembly needs updates
- `app/api/schemas.py` only if the response shape changes

Update backend catalog examples so `local_cli` is presented as the default configurable backend for the primary agent builtins, not only as `builtin:agent_implement_cli`. Keep `builtin:agent_implement_cli` as a compatibility node unless a later product decision removes it.

For capabilities, prefer backend-sensitive validation over statically adding `process.exec` to every backend-polymorphic node. Static expansion is simpler but would force command permissions even for explicit `anthropic_sdk` configs.

### 6. Update default workflow YAMLs

Modify default workflows that use backend-aware agent nodes, including representative files:

- `app/workflows/defaults/agent_implement_v1.yaml`
- `app/workflows/defaults/agent_implement_preview_v1.yaml`
- `app/workflows/defaults/development_implementation_v1.yaml`
- `app/workflows/defaults/one_sentence_to_product_v1.yaml`
- `app/workflows/defaults/pr_review_v1.yaml`
- `app/workflows/defaults/requirement_breakdown_v1.yaml`

Add or normalize:

```yaml
defaults:
  agent_backend:
    type: local_cli
    command:
      - claude
      - -p
    timeout_seconds: 600
```

Ensure each workflow using local CLI also includes command permissions for `claude`, alongside existing `llm.allow`.

## Tests to update or add

Update `tests/test_agent_nodes.py`:

- Replace tests that assert `AgentImplementConfig` rejects `local_cli`.
- Replace tests that assert `builtin:agent_implement` ignores default local CLI.
- Add coverage that default backend for `agent_implement`, `agent_implement_in_worktree`, `agent_review`, and `requirement_breakdown` is local CLI.
- Add node-level override coverage for explicit `anthropic_sdk`.
- Add runtime permission tests proving local CLI checks `commands.allow` for every backend-aware builtin.
- Add artifact assertions for `backend_type` on review and requirement artifacts if those payloads are extended.

Update `tests/test_workflow_yaml.py`:

- Validate `spec.defaults.agent_backend` applies to all backend-aware builtins.
- Validate node-level backend overrides workflow defaults.
- Validate default workflow YAMLs load with local CLI defaults and command permissions.
- Validate bad backend types or incompatible backend fields are rejected.

Update `tests/test_api_tasks.py`:

- Update backend catalog assertions so `local_cli` is no longer tied only to `builtin:agent_implement_cli`.
- Keep schema/example coverage for both `local_cli` and `anthropic_sdk`.

## Verification

Run focused tests first:

```bash
python -m pytest tests/test_agent_nodes.py tests/test_workflow_yaml.py tests/test_api_tasks.py
```

Then run the full suite if the focused tests pass:

```bash
python -m pytest
```

Also inspect the final diff for these properties:

- No direct `_invoke_claude()` path remains for backend-aware builtins except behind the Anthropic backend implementation.
- Default backend resolves to local CLI when no backend is specified.
- Explicit `backend: {type: anthropic_sdk}` still works.
- Local CLI command execution is always permission-gated.
- Default workflow YAMLs include both backend defaults and command permissions.

# Plan: Claude API Backend Integration

## Context

The orchestrator currently has a working fixed DAG (`EXPLORE -> IMPLEMENT -> VERIFY -> DELIVER`) and a backend abstraction, but the development work is still executed by `MockBackend`. The next goal is to replace the mock explore/implement steps with a real Claude-powered backend while preserving the existing scheduler, artifact store, verification, and dashboard flows.

This is a different task from the previous filesystem artifact viewer plan, so this plan replaces the old one. The filesystem artifact work is already useful here because Claude-produced reports, patches, diff stats, logs, and final reports can now be persisted and viewed through the artifact content API.

## Recommended approach

Add a first incremental **Claude API backend** using the official TypeScript SDK package `@anthropic-ai/sdk`. Use it for `EXPLORE` and `IMPLEMENT` when enabled by environment configuration, while keeping `VERIFY` on `LocalRunnerBackend` and `DELIVER` on `DeliverService`.

Do **not** start with a Claude Code CLI backend in this increment. Claude Code CLI integration should be a later backend because it introduces local process supervision, workspace mutation, CLI output parsing, and stronger approval/security concerns. The Claude API backend fits the current `BackendAdapter` boundary immediately and is easier to test deterministically.

Use env-driven rollout first; do not add backend/model dropdowns to the UI yet. The plan is still fixed in code, so per-task backend/model selection should wait until task-level execution profiles are persisted intentionally.

## Existing code to reuse

- `src/domain/backend.ts`
  - Reuse `BackendAdapter`, `RunNodeInput`, `BackendCapabilities`, and `NormalizedAgentEvent` streaming pattern.
- `src/infrastructure/backends/mock-backend.ts`
  - Reuse lifecycle event shape: `node_started`, `message`, `artifact_created`, `node_completed`.
  - Reuse artifact helper pattern for content-backed artifacts.
- `src/infrastructure/backends/local-runner-backend.ts`
  - Reuse error event behavior and artifact metadata/content conventions.
- `src/application/scheduler.service.ts`
  - Keep scheduler flow mostly unchanged: it already persists `artifact_created` events through `ArtifactStore.save()` and marks a node failed when an `error` event appears.
- `src/application/planner.service.ts`
  - Keep the fixed DAG shape but make the `EXPLORE` and `IMPLEMENT` backend names configurable.
- `src/composition/create-orchestrator-services.ts`
  - Reuse central service composition and backend registration.
- `src/config/env.ts`
  - Extend zod-based env parsing for Claude config.

## Implementation steps

### 1. Add official Anthropic SDK dependency

Modify `package.json`:

- Add `@anthropic-ai/sdk` to `dependencies`.

Do not use raw `fetch`/HTTP for Claude calls. Production code should construct the SDK client with `new Anthropic()` so credentials resolve through standard SDK behavior (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or an active `ant auth login` profile). Do not hardcode API keys.

### 2. Extend env configuration

Modify `src/config/env.ts` to add Claude backend settings with safe defaults:

- `CLAUDE_API_ENABLED`: `"true" | "false"`, default `"false"`.
- `CLAUDE_MODEL`: default exact model id `"claude-opus-4-8"`.
- `CLAUDE_MAX_TOKENS`: numeric string/default suitable for streaming, e.g. `"64000"` parsed to a number if the project wants typed numeric config.
- `CLAUDE_EFFORT`: enum such as `"low" | "medium" | "high" | "xhigh" | "max"`, default `"high"`.
- Optional `CLAUDE_TIMEOUT_MS` if request timeout is wired in this increment.

Keep existing `CLAUDE_CODE_ENABLED` untouched unless replacing it with a clearer setting is necessary. Prefer adding `CLAUDE_API_ENABLED` so Claude API and future Claude Code CLI backends remain distinct.

### 3. Add `ClaudeApiBackend`

Create `src/infrastructure/backends/claude-api-backend.ts` implementing `BackendAdapter`:

- `name = "claude_api"`.
- `capabilities()` returns:
  - `supportsStreaming: true`
  - `supportsResume: false` for the first increment
  - `supportsArtifacts: true`
  - `requiresWorkspace: false`

Constructor should accept injected dependencies/options for tests:

- a small Anthropic client interface or SDK client instance
- model, max tokens, effort

Production composition can pass `new Anthropic()`.

### 4. Use current Claude API request shape

For nontrivial `EXPLORE` and `IMPLEMENT` calls:

- model defaults to `claude-opus-4-8`
- use `thinking: { type: "adaptive" }`
- use `output_config: { effort: <env effort> }`
- use streaming via `client.messages.stream(...)`
- use `await stream.finalMessage()` for the complete response
- do not send `temperature`, `top_p`, `top_k`, or `budget_tokens`

Avoid emitting one orchestrator event per token. Buffer streamed text into coarse `message` events or emit a small progress message plus final artifact events.

### 5. Implement EXPLORE behavior

For `TaskNode.kind === "EXPLORE"`, prompt Claude with:

- root task title and description
- repository context (`localPath`, `repoUrl`, `baseBranch`) when provided
- node spec
- summaries of input artifacts if any

Ask Claude for a Markdown exploration report with:

- task understanding
- likely relevant code areas/files, if inferable from the task description
- implementation risks/unknowns
- recommended implementation strategy
- verification suggestions

Create one artifact:

- type `EXPLORE_REPORT`
- content type `text/markdown; charset=utf-8`
- content from Claude's final text
- metadata including backend name, model, usage tokens if available, and a short summary if available

### 6. Implement IMPLEMENT behavior

For `TaskNode.kind === "IMPLEMENT"`, keep the first increment non-mutating: Claude should produce a patch artifact, not edit the workspace directly.

Input should include:

- root task title and description
- node spec
- prior `EXPLORE_REPORT` content/summary from `inputArtifacts`
- any other relevant artifact metadata

Ask Claude to produce a machine-validated implementation response. Recommended shape:

```json
{
  "summary": "...",
  "patch": "diff --git ...",
  "diffStat": {
    "filesChanged": 1,
    "insertions": 10,
    "deletions": 2
  }
}
```

Validate with zod before creating artifacts. If parsing/validation fails, emit a normalized `error` event and do not store a bogus patch.

Create two artifacts on success:

- `PATCH` with `text/x-diff; charset=utf-8`
- `DIFF_STAT` with `application/json; charset=utf-8`

### 7. Normalize errors

In `ClaudeApiBackend`, catch SDK errors and map them into `error` events:

- authentication, permission, bad request, and model-not-found errors: `retryable: false`
- rate limit, overloaded/server, and connection errors: `retryable: true`
- malformed Claude output for required JSON/patch shape: `retryable: true` or `false` depending on whether the prompt can reasonably be retried; default to `true` for first increment

Also consider a small scheduler hardening change in `src/application/scheduler.service.ts`: wrap backend iteration in `try/catch` so unexpected backend exceptions become normalized failed nodes instead of escaping `runUntilIdle`.

### 8. Wire backend registration

Modify `src/composition/create-orchestrator-services.ts`:

- load env once with `loadEnv()`
- always register `MockBackend`
- always register `LocalRunnerBackend`
- register `ClaudeApiBackend` when `CLAUDE_API_ENABLED === "true"`

Backend construction must not make a network call. Missing/invalid credentials should surface only when a Claude-backed node actually runs.

### 9. Make planner backend assignment configurable

Modify `src/application/planner.service.ts` so the fixed DAG remains unchanged but `EXPLORE` and `IMPLEMENT` backend names can be configured:

```ts
new PlannerService({
  exploreBackend: env.CLAUDE_API_ENABLED === "true" ? "claude_api" : "mock",
  implementBackend: env.CLAUDE_API_ENABLED === "true" ? "claude_api" : "mock",
})
```

Defaults should preserve current behavior:

- `EXPLORE`: `mock`
- `IMPLEMENT`: `mock`
- `VERIFY`: `local_runner`
- `DELIVER`: `deliver` and still special-cased by the scheduler

Wire the configured planner in `createOrchestratorServices()`.

### 10. Keep API/UI unchanged for this increment

Do not change `POST /tasks` schema yet.

Do not change `web/src/components/CreateTaskForm.tsx` yet.

Reason: UI/backend selection requires a durable task execution profile, validation against a server-side allowlist, and plan reproducibility. This should be a follow-up after the env-driven Claude backend works.

Optional lightweight follow-up in this increment only if trivial: display node backend names in the plan view if they are already present in API responses. Do not make it required.

## Tests

### Claude backend unit tests

Add tests for `ClaudeApiBackend` using a fake SDK client; do not call the live Claude API in automated tests.

Cover:

- `EXPLORE` emits lifecycle events and one `EXPLORE_REPORT` artifact.
- `IMPLEMENT` emits `PATCH` and `DIFF_STAT` artifacts when Claude returns valid structured JSON.
- malformed implementation JSON emits an `error` event and no patch artifacts.
- authentication/permission errors map to non-retryable errors.
- rate limit/server/connection-like errors map to retryable errors.

### Planner tests

Add or update tests to verify:

- default planner still produces `mock` for `EXPLORE` and `IMPLEMENT`.
- Claude-enabled planner produces `claude_api` for `EXPLORE` and `IMPLEMENT`.
- `VERIFY` remains `local_runner`.
- `DELIVER` remains `deliver`.

### Composition tests

Add tests around service composition or a small helper extracted from composition:

- Claude backend is registered/configured when enabled.
- mock-only behavior remains the default when disabled.

If direct composition testing is awkward because `loadEnv()` reads process env, prefer extracting a small pure helper or allowing `createOrchestratorServices(envOverrides)` rather than mutating global state broadly in tests.

### Scheduler/API tests

Keep the existing mock closed-loop tests intact.

Add a deterministic closed-loop scheduler test only if a fake Claude backend can be injected cleanly. It should prove the scheduler/artifact pipeline works with a backend named `claude_api` without making a network request.

Existing API tests should continue passing because API request/response shape is unchanged.

## Verification

Run automated checks:

```sh
npm run typecheck
npm test
npm run web:build
npm run verify
```

For manual Claude smoke testing after implementation:

1. Ensure credentials are available through the official SDK credential chain.
2. Start the API with Claude enabled, for example:

```sh
CLAUDE_API_ENABLED=true npm run api
```

3. Start the dashboard:

```sh
npm run web:dev
```

4. Create and run a task.
5. Confirm the plan uses `claude_api` for `EXPLORE`/`IMPLEMENT` and `local_runner` for `VERIFY`.
6. Expand artifacts in the dashboard and verify Claude-generated `EXPLORE_REPORT`, `PATCH`, and `DIFF_STAT` content is readable.
7. If credentials are missing or invalid, confirm the node fails with a clear non-retryable error event instead of crashing the API.

## Critical files

- `package.json`
- `src/config/env.ts`
- `src/domain/backend.ts` (reference only; likely no interface change needed)
- `src/domain/events.ts` (reference only; likely no event type change needed)
- `src/infrastructure/backends/claude-api-backend.ts`
- `src/infrastructure/backends/backend-registry.ts` (reference only)
- `src/infrastructure/backends/mock-backend.ts` (reference pattern)
- `src/application/planner.service.ts`
- `src/application/scheduler.service.ts`
- `src/composition/create-orchestrator-services.ts`
- `tests/infrastructure/claude-api-backend.test.ts`
- planner/composition/scheduler tests as needed

## Deferred follow-ups

- Claude Code CLI backend for local workspace mutation.
- Applying `PATCH` artifacts to a workspace.
- Per-task backend/model selection in API and UI.
- Persisted execution profiles on `RootTask` or `TaskPlan`.
- Managed Agents integration for hosted long-running sessions.
- Resume support and richer streaming/cost telemetry in the dashboard.

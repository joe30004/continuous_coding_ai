# Requirement Planning

> **Status: partially outdated / boundary note (marked 2026-07-28)**
>
> This README originally described the Phase 00 package boundary when the package had no planning business logic. The boundary remains valid, but the package now contains implemented planning core, agent runtime contracts, Claude CLI adapter code, execution plan compiler, parallelization optimizer, diagnostics, and policy helpers. Treat the "Future" wording below as historical; use `DOCS/current-architecture-overview.md` and `DOCS/tasks/README.md` for current status.

This package reserves the independent requirement-planning module boundary defined by:

- `DOCS/tasks/requirement-planning-phase-00-architecture-boundary.md`
- `DOCS/tasks/requirement-planning-architecture-contract.md`

Phase 00 intentionally contains no planning business logic. The files in this package are namespace markers and documentation only.

## Layers

```text
requirement_planning.core
  Future pure planning core: types, rules, scoring, strategy selection, validation, normalization.

requirement_planning.agents
  Future Agent Runtime Port: adapter-neutral contracts only.

requirement_planning.adapters.claude_cli
  Future Claude CLI adapter: the only planning package location that may couple to Claude CLI details.

app.integrations.requirement_planning
  Future task-manager integration layer: context, persistence, approval bridge, materialization, status, and audit.
```

## Phase 00 Non-Goals

Do not add the following in Phase 00:

- `RequirementInput`, `RequirementAnalysis`, `ComplexityAssessment`, or `PlanDraft` business models.
- Rule analyzers, complexity scorers, strategy selectors, validators, or normalizers.
- Agent runtime methods, Claude CLI subprocess runners, prompt renderers, or output parsers.
- Database migrations, repository methods, API routes, workflow changes, resource locks, human gates, or frontend UI.

The core package must remain independent from `app.*` and all task-manager execution systems.

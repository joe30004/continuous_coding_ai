---
name: workitem-planning
description: Creates or updates WorkItem requirement plans through `requirement_planning/core/`, including requirement normalization, rule analysis, complexity scoring, prediction hints, validation, normalization, human-gate policy, agent fallback metadata, and execution-plan compilation. Use when the request says “add requirement planning,” “change plan generation,” “modify WorkItem plans,” or changes plan decomposition and approval behavior. Do NOT use for task execution, Temporal workflow implementation, patch application, or UI-only changes.
paths:
  - requirement_planning/core/**/*.py
  - requirement_planning/agents/**/*.py
  - requirement_planning/adapters/**/*.py
  - app/services/work_item_plan_generation.py
  - app/db/repository.py
  - tests/test_requirement_planning_*.py
  - tests/test_work_item_plan_generation_service.py
---
# WorkItem Planning

## Critical

- Keep `requirement_planning/core/` pure planning logic. Core modules must not import `app`, FastAPI, Temporal, `subprocess`, filesystem APIs, network clients, or Anthropic SDK code. Put integrations in `requirement_planning/agents/`, `requirement_planning/adapters/`, `app/integrations/requirement_planning/`, or `app/db/` as appropriate.
- Preserve the rule-only planning pipeline and its ordering:
  `normalize_requirement()` → `analyze_requirement()` → `score_complexity()` → `build_rule_prediction_bundle()` → `generate_rule_plan()` → `apply_prediction_hints_to_plan()` → `normalize_plan()`.
- Do not bypass `normalize_plan()`. It deduplicates fields, normalizes phases and steps, compresses XS/S plans, applies human-gate policy, validates the result, and raises `PlanValidationError` for invalid plans.
- Preserve the public types in `requirement_planning/core/types.py`: `RequirementInput`, `PlanningContext`, `PlanningPolicy`, `PlanDraft`, `FinalPlan`, `PlanStepDraft`, `HumanGateDraft`, `ValidationResult`, and execution-plan draft types.
- Preserve planning-size policy from `default_planning_policy()`:
  - `XS`: `direct_task`
  - `S`: `steps_only`
  - `M`: `process_phase`
  - `L`: `delivery_then_process_phase`
  - `XL`: `multi_delivery_phase`
- XS and S plans must not contain delivery or process phases. L plans require delivery phases, process phases, and at least one required human gate. XL plans require multiple delivery phases and at least one required human gate.
- Execution-plan compilation is eligible only when the policy enables it, the size is in `execution_plan_sizes`, steps exist, `open_questions` is empty, and validation is absent or successful. Check `should_compile_execution_plan()` before calling `compile_execution_plan()`.
- Preserve human approval, spec-freeze, resource-lock, patch-queue, and isolated-worktree behavior. Planning must describe or emit these controls; it must not execute external side effects.
- Use disposable `tmp_path` databases in tests. Never delete `task_manager.db`, `*.db-wal`, or `*.db-shm`.
- Before editing, inspect the relevant symbols with CodeGraph. Verify the current call path and callers before changing shared planning types or normalization behavior.

## Instructions

1. **Map the WorkItem planning entry point**
   - Start with `mcp__codegraph__codegraph_explore` for the requested behavior, querying symbols such as `plan_requirement_rule_only`, `normalize_plan`, `validate_plan`, `plan_work_item_with_runtime`, `should_compile_execution_plan`, and `compile_execution_plan`.
   - Rule-only planning is implemented in `requirement_planning/core/plan_requirement.py`.
   - Agent-backed planning and fallback behavior are implemented in `requirement_planning/agents/planner.py`, with runtime contracts in `requirement_planning/agents/runtime.py`.
   - WorkItem generation lifecycle and degraded outcomes are handled by `app/services/work_item_plan_generation.py` and repository persistence in `app/db/repository.py`.
   - Verify the affected callers and existing tests before proceeding to Step 2.

2. **Define the requirement and context inputs**
   - Use `RequirementInput` from `requirement_planning/core/types.py`:
     ```python
     RequirementInput(
         title="Add scheduler workflow API planning",
         description="workflow scheduler api persistence",
     )
     ```
   - Pass optional `PlanningContext` with `available_context`, `affected_areas`, `constraints`, and `metadata`.
   - Normalize user text through `normalize_requirement()` in `requirement_planning/core/requirement_normalizer.py`; do not duplicate trimming or requirement cleanup in callers.
   - Resolve language through `resolve_planning_language()` using normalized requirement metadata and context metadata.
   - Verify the resulting requirement has a non-empty title/summary and that context fields remain serializable before proceeding to Step 3.

3. **Analyze and score complexity**
   - In `requirement_planning/core/plan_requirement.py`, preserve this sequence:
     ```python
     normalized = normalize_requirement(input)
     resolved_context = context or PlanningContext()
     language = resolve_planning_language(normalized.metadata, resolved_context.metadata)
     analysis = analyze_requirement(normalized, resolved_context, language=language)
     complexity = score_complexity(analysis, resolved_policy)
     ```
   - Use `score_complexity()` from `requirement_planning/core/complexity_scorer.py` and the supplied `PlanningPolicy` rather than hard-coding thresholds.
   - Complexity assessments must include every dimension in `COMPLEXITY_DIMENSIONS`, a valid size in `REQUIREMENT_SIZES`, a numeric score, and the policy-derived `requires_agent` and `requires_human_review` flags.
   - Verify the size and strategy agree with `default_planning_policy()` before proceeding to Step 4.

4. **Build prediction hints without making them authoritative**
   - Use `build_rule_prediction_bundle()` and `apply_prediction_hints_to_plan()` from `requirement_planning/core/predictions.py`.
   - Preserve the hint dataclasses and their meaning: `AffectedAreaHint`, `AffectedPathHint`, `CapabilityLockHint`, `IsolationHint`, `HumanGateHint`, `VerificationHint`, `TaskSplitHint`, and `PredictionConflict`.
   - Keep confidence values clamped to `0.0`–`1.0`; retain source, reason, and conflict information.
   - Hints may add affected areas, affected paths, capability locks, isolation recommendations, verification strategy, or human-gate hints. They must not silently remove explicit requirement constraints.
   - Verify hints are deterministic for the same requirement/context/policy and that conflicts have an explicit resolution before proceeding to Step 5.

5. **Generate a valid plan draft**
   - Use `generate_rule_plan()` from `requirement_planning/core/rule_plan_generator.py` for deterministic fallback planning.
   - Construct `PlanDraft` with `requirement_summary`, `complexity`, `decomposition`, `open_questions`, `risks`, `human_gates`, optional `agent`, and optional `prediction_hints`.
   - Each `PlanStepDraft` must have a non-empty `id`, `title`, `expected_output`, and at least one `acceptance_criteria` entry. Dependencies must reference existing step IDs and form an acyclic graph.
   - Preserve step fields including `order`, `description`, `verification_strategy`, `risk_level`, `affected_areas`, `suggested_task_type`, `human_gate_required`, and metadata.
   - Verify phase references and phase order values are valid before proceeding to Step 6.

6. **Normalize, apply gates, and validate**
   - Call:
     ```python
     final_plan = normalize_plan(
         draft,
         resolved_policy,
         language=language,
     )
     ```
   - `normalize_plan()` deduplicates `open_questions` and `risks`, merges human gates through `merge_human_gates()`, normalizes steps/phases, compresses oversized XS/S drafts, applies `apply_human_gate_policy()`, and calls `validate_plan()`.
   - Validation is implemented in `requirement_planning/core/plan_validator.py` and checks required fields, enums, step fields, dependency references, cycles, phase references/orders, size policy, and human-gate policy.
   - For a non-raising boundary, use `try_plan_requirement_rule_only()`, which returns `(None, ValidationResult)` with error code `plan_validation_failed` on `PlanValidationError`.
   - Verify `final_plan.validation.ok is True` and inspect `final_plan.validation.errors` and `.warnings` before proceeding to Step 7.

7. **Integrate agent-backed planning only at the adapter boundary**
   - Use `requirement_planning/agents/planner.py` and the runtime interfaces in `requirement_planning/agents/runtime.py`; do not import agent adapters into `requirement_planning/core/`.
   - Follow `default_agent_routing_policy()` in `requirement_planning/agents/routing.py`: XS/S are rule-only; M uses requirement analysis and plan generation; L adds complexity judging and plan review; XL additionally requires human approval.
   - Share one `PlanningExecutionBudget` across the planning job. Respect `raise_if_stopped()`, `remaining_seconds()`, cancellation, bounded timeouts, retry limits, and deadline errors.
   - If an agent phase fails, preserve the rule-only fallback and record metadata such as `fallback_used`, `fallback_stage`, and `fallback_reason_code`. Known timeout behavior uses `fallback_reason_code == "agent_timeout"`.
   - Validate agent output against the existing schema/conversion path before converting it into a `PlanDraft`; never trust raw model text as a valid plan.
   - Verify agent failures do not trigger fallback after budget cancellation and that the fallback reason remains visible before proceeding to Step 8.

8. **Compile the execution plan when eligible**
   - In `requirement_planning/core/execution_plan_compiler.py`, call `should_compile_execution_plan(final_plan, policy)` first.
   - Then call:
     ```python
     execution_plan = compile_execution_plan(
         final_plan,
         plan_id=plan_id,
         policy=policy,
     )
     ```
   - The compiler topologically orders steps, infers work-package ownership, adds dependency/conflict edges, computes safe parallelism, applies spec-freeze policy, adds acceptance-test skeletons, packs waves, optimizes parallelism, and may add integration packages.
   - Preserve `EXECUTION_PLAN_SCHEMA_VERSION`, `SPEC_FREEZE_PACKAGE_ID`, `ACCEPTANCE_TEST_SKELETON_PACKAGE_ID`, and execution-plan wire conversion behavior.
   - Verify hard dependencies remain acyclic, conflicts serialize overlapping work, spec-sensitive plans include spec-freeze references, and metadata contains before/after wave diagnostics before proceeding to Step 9.

9. **Persist and expose the WorkItem result**
   - Keep database persistence in `app/db/repository.py`; core planning functions should return typed plans, not write to SQLite.
   - Preserve generation status/outcome values from `app/services/work_item_plan_generation.py`, especially `degraded_fallback` and `degraded_rule_only`.
   - A degraded plan may be saved for retry, but the result must communicate that it requires regeneration before approval. Do not represent degraded output as a normal completed plan.
   - Preserve progress stages such as `rule_analysis_started`, `complexity_completed`, `plan_generation_completed`, `validation_completed`, and `persistence_completed` when modifying the generation lifecycle.
   - Verify persistence and API presenters retain validation, prediction, human-gate, fallback, and execution-plan metadata before proceeding to Step 10.

10. **Add focused tests and run project verification**
    - Add or update tests beside the affected behavior under `tests/`, following existing names such as:
      - `tests/test_requirement_planning_rule_only.py`
      - `tests/test_requirement_planning_plan_validation.py`
      - `tests/test_requirement_planning_plan_normalization.py`
      - `tests/test_requirement_planning_predictions.py`
      - `tests/test_requirement_planning_execution_plan_compiler.py`
      - `tests/test_requirement_planning_agents.py`
      - `tests/test_work_item_plan_generation_service.py`
    - Cover at minimum: each complexity size, normalization/compression, missing fields, missing dependencies, cyclic dependencies, human-gate requirements, prediction hints/conflicts, execution-plan eligibility, agent fallback, timeout/cancellation, and degraded outcomes.
    - Use disposable databases through pytest fixtures and `tmp_path`; do not use the persistent `task_manager.db`.
    - Run, in order:
      ```powershell
      python -m pytest -q tests/test_requirement_planning_rule_only.py tests/test_requirement_planning_plan_validation.py tests/test_requirement_planning_plan_normalization.py tests/test_requirement_planning_predictions.py tests/test_requirement_planning_execution_plan_compiler.py tests/test_requirement_planning_agents.py
      python -m pytest -q
      python -m ruff check app tests requirement_planning scripts
      python -m compileall app tests requirement_planning
      python scripts/smoke_check.py --expect degraded
      ```
    - Verify focused tests pass before the full suite; report any failed or skipped command and remaining risks.

## Examples

### Example: add a rule-only WorkItem planning rule

**User says:** “Add planning support for a scheduler workflow API with persistence and targeted verification.”

**Actions taken:**

1. Update the rule analysis or generator under `requirement_planning/core/` without importing `app`, Temporal, or Anthropic.
2. Add a focused `RequirementInput` fixture in `tests/test_requirement_planning_rule_only.py`.
3. Run `plan_requirement_rule_only()` and verify the returned `FinalPlan` has a policy-valid complexity size, acceptance criteria, verification strategy, prediction hints, and required gates for L/XL.
4. If the size is S/M/L/XL and there are no open questions, check `should_compile_execution_plan()` and verify compiled waves and dependency edges in `tests/test_requirement_planning_execution_plan_compiler.py`.
5. Run the focused pytest command, then the full suite, Ruff, compileall, and degraded smoke check.

**Result:** A deterministic, validated `FinalPlan` is produced through the existing normalization pipeline; eligible plans compile to an execution-plan draft while ineligible or degraded plans remain clearly marked for review/retry.

### Example: change agent fallback behavior

**User says:** “When Claude CLI plan generation times out, preserve the rule-only plan and identify the failed stage.”

**Actions taken:**

1. Modify the agent orchestration in `requirement_planning/agents/planner.py`, not `requirement_planning/core/`.
2. Preserve the shared `PlanningExecutionBudget` and timeout exception handling.
3. Return the rule-only plan with metadata containing `fallback_used == "rule_only"`, `fallback_stage == "plan_generator"`, and `fallback_reason_code == "agent_timeout"`.
4. Add a regression test modeled on `test_work_item_path_preserves_timeout_fallback_code_for_plan_generator_failure()` in `tests/test_requirement_planning_agents.py`.
5. Verify cancellation does not incorrectly fall back after the budget is cancelled.

**Result:** The WorkItem retains a usable degraded fallback with an explicit reason and stage, and the generation service can expose it as `degraded_rule_only` rather than a normal completed plan.

## Common Issues

- **`PlanValidationError: Plan must define at least one step`**
  1. Ensure `generate_rule_plan()` returns at least one `PlanStepDraft`.
  2. Ensure the step has a non-empty `id`, `title`, `expected_output`, and `acceptance_criteria`.
  3. Run `python -m pytest -q tests/test_requirement_planning_plan_validation.py`.

- **`PlanValidationError: Complexity dimension scores are missing: ...`**
  1. Populate every dimension listed in `COMPLEXITY_DIMENSIONS` in `ComplexityAssessment.dimension_scores`.
  2. Do not add ad-hoc dimension names without updating the shared type and tests.
  3. Re-run the rule-only and complexity tests.

- **`PlanValidationError: XS/S plans must not define ... phases`**
  1. Check `default_planning_policy()` and the plan size.
  2. Let `normalize_plan()` remove phase assignments for XS/S instead of manually retaining them.
  3. Add or update the normalization regression test.

- **`PlanValidationError: L plans must define at least one required human gate`** or **`XL plans must define at least one required human gate`**
  1. Add a `HumanGateDraft` with a valid stage from `HUMAN_GATE_STAGES`.
  2. Give required gates a non-empty `reason`.
  3. Ensure every `related_step_id` exists.
  4. Verify `apply_human_gate_policy()` is still called by `normalize_plan()`.

- **Execution plan is not compiled when expected**
  1. Inspect `should_compile_execution_plan()` inputs.
  2. Remove or resolve `open_questions` if they are genuinely answered.
  3. Confirm `final_plan.validation.ok` is true and `policy.enable_execution_plan_compiler` is enabled.
  4. Confirm the size is in `policy.execution_plan_sizes`.

- **`ExecutionPlanCompilerError` or invalid dependency waves**
  1. Verify step dependencies are acyclic using `validate_plan()`.
  2. Check that package ownership and conflict edges do not create cycles.
  3. Confirm hard edges use the compiler's dependency semantics and that serialization edges are deduplicated.
  4. Run `python -m pytest -q tests/test_requirement_planning_execution_plan_compiler.py`.

- **Agent output is rejected by schema conversion**
  1. Keep raw agent output at the adapter boundary.
  2. Validate it through `requirement_planning/agents/schema_validation.py` and the existing conversion path.
  3. Preserve a rule-only fallback with explicit fallback metadata rather than coercing malformed output.
  4. Add a regression test in `tests/test_requirement_planning_agents.py`.

- **`PlanningAgentDeadlineExceededError` or `PlanningAgentCancelledError`**
  1. Check `PlanningExecutionBudget.remaining_seconds()` before starting the next phase.
  2. Do not invoke another agent phase after `budget.cancel()`.
  3. Preserve the cancellation/deadline outcome and verify the test asserting no post-cancellation fallback.

- **WorkItem generation reports success for a degraded plan**
  1. Inspect `_finish_succeeded()` in `app/services/work_item_plan_generation.py`.
  2. Ensure `generation_outcome` is `degraded_fallback` or `degraded_rule_only` when fallback metadata indicates degradation.
  3. Ensure the terminal event is `plan_degraded`, not `plan_completed`.
  4. Add or update `tests/test_work_item_plan_generation_service.py`.

- **Tests alter the persistent project database**
  1. Replace the database path with the existing disposable `tmp_path` fixture.
  2. Do not remove WAL or SHM files manually.
  3. Re-run the focused test and verify the repository status before reporting completion.

- **Ruff reports imports from application layers in core**
  1. Remove imports of `app`, FastAPI, Temporal, subprocess, filesystem, network, or Anthropic from `requirement_planning/core/`.
  2. Pass required values through `RequirementInput`, `PlanningContext`, or `PlanningPolicy`.
  3. Move integration code to the agent adapter, service, repository, or application layer.
  4. Run `python -m ruff check app tests requirement_planning scripts`.
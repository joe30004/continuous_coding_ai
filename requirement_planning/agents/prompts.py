import json
from typing import Any

from requirement_planning.core.localization import (
    DEFAULT_PLANNING_LANGUAGE,
    planning_prompt_language_instruction,
)

TEMPORARY_PLANNING_CONTRACT = """You are running as a requirement-planning agent in an isolated Phase 02 run directory.
You may only read these files in the current directory: input.json, context.json, planning-policy.md, complexity-model.md, output-schema.json.
Do not create tasks. Do not modify files. Do not call external systems. Do not write code. Do not submit git changes. Do not access databases. Do not start workflows. Do not assign resource locks.
Return only JSON that conforms to output-schema.json. Do not wrap the JSON in markdown fences."""

PROJECT_AWARE_PLANNING_CONTRACT = """You are running as a requirement-planning agent in an isolated detached Git worktree of the target project, pinned to the committed source HEAD captured when planning began. Uncommitted source-checkout changes are intentionally absent.
Read input.json, context.json, planning-policy.md, complexity-model.md, and output-schema.json in the current directory. You may inspect other source files, documentation, CLAUDE.md, and .claude configuration in this isolated planning workspace as read-only context.
Do not create tasks. Do not modify files. Do not create branches or worktrees. Do not call external systems or tools with side effects. Do not write code. Do not submit git changes. Do not access databases. Do not start workflows. Do not assign resource locks.
Return only JSON that conforms to output-schema.json. Do not wrap the JSON in markdown fences."""


def _prompt(
    role: str,
    role_instructions: str,
    *,
    language: str,
    project_aware: bool = False,
) -> str:
    contract = (
        PROJECT_AWARE_PLANNING_CONTRACT
        if project_aware
        else TEMPORARY_PLANNING_CONTRACT
    )
    return f"""{contract}

Role: {role}

Language: {language}
{planning_prompt_language_instruction(language)}

{role_instructions}
"""


def build_analyze_requirement_prompt(
    language: str = DEFAULT_PLANNING_LANGUAGE,
    *,
    project_aware: bool = False,
) -> str:
    return _prompt(
        "requirement_analyzer",
        "Analyze the requirement and produce a normalized requirement analysis. Preserve explicit scope, assumptions, unclear points, acceptance criteria, risk signals, and context needs. Use snake_case field names. Inspect requirement.metadata.planning.clarifications.answers when present: treat those entries as user-provided answers to previous plan open_questions, incorporate them into assumptions and acceptance criteria, and do not repeat an unclear point that the clarification answers already resolve. Only emit unclear_points for information that is still genuinely unresolved.",
        language=language,
        project_aware=project_aware,
    )


def build_assess_complexity_prompt(
    language: str = DEFAULT_PLANNING_LANGUAGE,
    *,
    project_aware: bool = False,
) -> str:
    return _prompt(
        "complexity_judge",
        "Assess requirement complexity using the complexity model. Score every required dimension key exactly as provided. Use size XS, S, M, L, or XL and explain concise reasons.",
        language=language,
        project_aware=project_aware,
    )


def build_propose_plan_prompt(
    language: str = DEFAULT_PLANNING_LANGUAGE,
    *,
    project_aware: bool = False,
) -> str:
    project_access_instruction = (
        "Inspect the isolated project workspace when needed, but do not access the original "
        "source checkout."
        if project_aware
        else "Do not access the project root."
    )
    return _prompt(
        "plan_generator",
        f"Propose a PlanDraft decomposition for the analyzed requirement and supplied complexity. Do not include or override complexity in your output. Use stable ids and valid dependency references. Plan steps must be concrete executable WorkItem tasks, not generic lifecycle placeholders. Avoid generic step titles such as Analyze requirement, Design implementation, Implement plan, and Verify plan unless the requirement is actually about analysis, design, implementation orchestration, or verification. Each step should be materializable as a standalone Task with a tangible deliverable in expected_output, acceptance criteria, and a verification strategy. Prefer parallelizable work packages over lifecycle-only chains: first freeze shared contracts or acceptance boundaries when needed, then fan out independent implementation/test/documentation slices by module or file ownership, then fan in to integration and final verification. For medium frontend/UI/page/component requirements, use a contract-first structure: first create a shared acceptance/interface contract step; then create at least two implementation steps that depend on that contract and do not depend on each other; finally create integration/final verification steps that depend on all implementation steps. Dependencies must model real hard ordering constraints only; do not make packages depend on each other just because humans might perform them in that order. Each step metadata must include workPackageRole and metadata.automationImpactHints with taskSplit, affectedPaths, ownedPaths, readOnlyPaths, mustNotModify, and resourceLockHints. Repository paths must be exact repo-relative paths such as frontend/src/Snake3D.tsx or terminal subtree paths such as frontend/src/games/snake3d/**. Never emit shell globs, interior **, filename *, ?, or character classes; frontend/src/**/Snake3D* is invalid. If an exact filename is unknown, use a terminal dir/** subtree only as affected or read-only context, not as precise ownership. For ordinary frontend implementation packages, use precise ownedPaths for that package, broader readOnlyPaths for adjacent frontend code, and put package manifests/lockfiles such as frontend/package.json, package-lock.json, yarn.lock, and pnpm-lock.yaml in mustNotModify unless the requirement explicitly changes dependencies or configuration. Assign clear ownership in metadata when possible: workPackageRole, affectedPaths, requiredCapabilities, and any must-not-modify or integration notes. Use precise paths rather than broad roots, and reserve dependency/package-manager capabilities for real manifest or lockfile changes. Delivery and process phases are grouping metadata; they must not replace concrete task names. Inspect requirement.metadata.planning.clarifications.answers when present: treat those entries as user-provided answers to previous plan open_questions, incorporate them into scope, assumptions, acceptance criteria, and concrete plan steps, and do not repeat an open_questions item that already has an answer. Only emit new open_questions for genuinely unresolved information. Treat rulePredictions as advisory safety hints: preserve them, add only conservative prediction_hints, choose the more conservative option on conflicts, and require human review for lock, migration, concurrency, external side effect, or multi-task risks. Do not apply locks, create worktrees or branches, or start implementation agents. {project_access_instruction}",
        language=language,
        project_aware=project_aware,
    )


def build_review_plan_prompt(
    language: str = DEFAULT_PLANNING_LANGUAGE,
    *,
    project_aware: bool = False,
) -> str:
    return _prompt(
        "plan_reviewer",
        "Review whether the proposed plan is structurally valid, policy-compliant, and actionable. Set approved=false for blocking issues that should fall back to rule-only planning.",
        language=language,
        project_aware=project_aware,
    )


def build_repair_prompt(previous_prompt: str, error: Exception, schema: dict[str, Any]) -> str:
    return f"""{previous_prompt}

Your previous output could not be parsed or validated.
Error: {error}

Return a corrected JSON object only, with no markdown fence, conforming to this schema:
{json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True)}
"""

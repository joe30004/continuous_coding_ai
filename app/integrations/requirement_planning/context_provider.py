from __future__ import annotations

from dataclasses import dataclass

from requirement_planning.core import PlanningContext, RequirementInput, resolve_planning_language
from requirement_planning.core.predictions import LOCKABLE_CAPABILITY_HINTS


@dataclass(frozen=True)
class ProjectContextProvider:
    def build_planning_context(self, requirement: RequirementInput) -> PlanningContext:
        metadata = dict(requirement.metadata or {})
        project_metadata = dict(metadata.get("project") or {})
        project_metadata.setdefault(
            "moduleCatalog",
            [
                "api",
                "db",
                "workflow",
                "temporal",
                "scheduler",
                "resource_locks",
                "frontend",
                "human_gate",
                "approval",
                "isolation",
            ],
        )
        project_metadata.setdefault(
            "taskTypeCatalog",
            ["agent_step", "verification_step", "human_gate", "deliver"],
        )
        project_metadata.setdefault(
            "riskCatalog",
            [
                "database_schema",
                "auth",
                "concurrency",
                "external_side_effect",
                "release",
                "deployment",
            ],
        )
        project_metadata.setdefault(
            "verificationCatalog",
            ["unit", "api", "ui", "concurrency", "recovery", "manual_review"],
        )
        project_metadata.setdefault("capabilityCatalog", list(LOCKABLE_CAPABILITY_HINTS))
        project_metadata.setdefault(
            "pathOwnershipCatalog",
            [
                {"area": "api", "path": "app/api/**"},
                {"area": "db", "path": "app/db/**"},
                {"area": "workflow", "path": "app/workflows/**"},
                {"area": "temporal", "path": "app/temporal_app/**"},
                {"area": "frontend", "path": "frontend/src/**"},
                {"area": "ci_config", "path": ".github/workflows/**"},
            ],
        )
        metadata["project"] = project_metadata
        metadata["planningLanguage"] = resolve_planning_language(metadata)
        return PlanningContext(
            available_context=list(project_metadata.get("moduleCatalog", [])),
            affected_areas=[],
            constraints=["Planning predictions are advisory only and must not acquire locks or create worktrees."],
            metadata=metadata,
        )


__all__ = ["ProjectContextProvider"]

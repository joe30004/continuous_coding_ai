from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.platform_nodes.builtins import generic

PATCH_SET_ARTIFACT_TYPE = "PATCH_SET"
INTEGRATION_ARBITER_REPORT_ARTIFACT_TYPE = "INTEGRATION_ARBITER_REPORT"
PATCH_SET_SCHEMA_VERSION = 1
INTEGRATION_ARBITER_REPORT_SCHEMA_VERSION = 1

PatchSetStatus = Literal["pending", "ready_to_apply", "needs_repair", "rejected"]
RiskLevel = Literal["low", "medium", "high"]


class VerificationResult(BaseModel):
    passed: bool | None = None
    summary: str | None = None

    model_config = ConfigDict(extra="allow")


class PatchSetBody(BaseModel):
    id: str = Field(min_length=1)
    workItemId: str = Field(min_length=1)
    planId: str = Field(min_length=1)
    workPackageId: str = Field(min_length=1)
    producingTaskId: str = Field(min_length=1)
    baseCommit: str = Field(min_length=1)
    status: PatchSetStatus = "pending"
    diff: str | None = None
    diffArtifactPath: str | None = None
    affectedPaths: list[str] = Field(default_factory=list)
    addedTests: list[str] = Field(default_factory=list)
    verificationCommands: list[str] = Field(default_factory=list)
    verificationResult: VerificationResult | None = None
    assumptions: list[str] = Field(default_factory=list)
    integrationNotes: str | None = None
    riskLevel: RiskLevel = "medium"
    specFreezeId: str | None = None
    specVersion: int | None = None
    declaredSpecDrift: bool = False
    declaredSpecDriftReason: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    supersedesPatchSetId: str | None = None

    model_config = ConfigDict(extra="allow")

    @model_validator(mode="after")
    def require_diff_or_ref(self) -> PatchSetBody:
        if not self.diff and not self.diffArtifactPath:
            raise ValueError("PatchSet requires diff or diffArtifactPath")
        return self


class PatchSetArtifact(BaseModel):
    schemaVersion: Literal[1]
    artifactType: Literal["PATCH_SET"]
    patchSet: PatchSetBody

    model_config = ConfigDict(extra="allow")


class PatchSetValidationIssue(BaseModel):
    severity: Literal["error", "warning"] = "error"
    code: str
    message: str
    patchSetId: str | None = None
    artifactId: int | None = None
    workPackageId: str | None = None


@dataclass(frozen=True)
class PatchSetEntry:
    artifact: Any
    payload: dict[str, Any]
    model: PatchSetArtifact | None
    issues: list[dict[str, Any]]


def validate_patch_set_artifact(
    payload: dict[str, Any],
    *,
    artifact_id: int | None = None,
) -> tuple[PatchSetArtifact | None, list[dict[str, Any]]]:
    try:
        model = PatchSetArtifact.model_validate(payload)
    except ValidationError as exc:
        patch_set = payload.get("patchSet") if isinstance(payload, dict) else None
        patch_set_id = patch_set.get("id") if isinstance(patch_set, dict) else None
        work_package_id = patch_set.get("workPackageId") if isinstance(patch_set, dict) else None
        issues = [
            PatchSetValidationIssue(
                code=_validation_issue_code(error),
                message=_validation_issue_message(error),
                patchSetId=str(patch_set_id) if patch_set_id else None,
                artifactId=artifact_id,
                workPackageId=str(work_package_id) if work_package_id else None,
            ).model_dump(exclude_none=True)
            for error in exc.errors()
        ]
        return None, issues

    issues: list[dict[str, Any]] = []
    if model.patchSet.diff:
        try:
            generic.canonicalize_unified_patch(model.patchSet.diff)
        except ValueError as exc:
            issues.append(
                PatchSetValidationIssue(
                    code=_diff_validation_issue_code(str(exc)),
                    message=str(exc),
                    patchSetId=model.patchSet.id,
                    artifactId=artifact_id,
                    workPackageId=model.patchSet.workPackageId,
                ).model_dump(exclude_none=True)
            )
            return None, issues
    if model.patchSet.declaredSpecDrift and not model.patchSet.declaredSpecDriftReason:
        issues.append(
            PatchSetValidationIssue(
                severity="warning",
                code="declared_drift_missing_reason",
                message="PatchSet declares spec drift but does not include declaredSpecDriftReason.",
                patchSetId=model.patchSet.id,
                artifactId=artifact_id,
                workPackageId=model.patchSet.workPackageId,
            ).model_dump(exclude_none=True)
        )
    return model, issues


def build_patch_queue(context: Any, plan_id: str | None = None) -> dict[str, Any]:
    entries = _patch_set_entries(getattr(context, "artifacts", []), plan_id=plan_id)
    latest_by_patch_id = _dedupe_latest_entries(entries)
    patch_artifacts = [_artifact_to_response_payload(entry.artifact) for entry in latest_by_patch_id]
    pending: list[dict[str, Any]] = []
    ready: list[dict[str, Any]] = []
    needs_repair: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    validation_issues: list[dict[str, Any]] = []

    for entry in latest_by_patch_id:
        artifact_payload = _artifact_to_response_payload(entry.artifact)
        validation_issues.extend(entry.issues)
        if entry.model is None:
            rejected.append(artifact_payload)
            continue
        status = _effective_patch_status(entry.model, entry.issues)
        if status == "ready_to_apply":
            ready.append(artifact_payload)
        elif status == "needs_repair":
            needs_repair.append(artifact_payload)
        elif status == "rejected":
            rejected.append(artifact_payload)
        else:
            pending.append(artifact_payload)

    latest_report = _latest_artifact_of_type(
        getattr(context, "artifacts", []),
        INTEGRATION_ARBITER_REPORT_ARTIFACT_TYPE,
        plan_id=plan_id,
    )
    return {
        "patchSets": patch_artifacts,
        "pending": pending,
        "readyToApply": ready,
        "needsRepair": needs_repair,
        "rejected": rejected,
        "latestArbiterReport": _artifact_to_response_payload(latest_report) if latest_report else None,
        "validationIssues": validation_issues,
    }


def build_integration_arbiter_report(
    artifacts_or_context: Any,
    *,
    work_item_id: str | None = None,
    plan_id: str | None = None,
    spec_freeze_id: str | None = None,
    frozen_path_patterns: list[str] | None = None,
    require_same_base_commit: bool = True,
    stop_on_first_repair: bool = True,
    max_repair_attempts: int = 2,
) -> dict[str, Any]:
    artifacts = getattr(artifacts_or_context, "artifacts", artifacts_or_context)
    entries = _dedupe_latest_entries(_patch_set_entries(artifacts, plan_id=plan_id))
    valid_entries = [entry for entry in entries if entry.model is not None]
    patch_sets = [entry.model.patchSet for entry in valid_entries if entry.model is not None]
    rejections = _rejections(entries)
    conflicts = _path_conflicts(patch_sets)
    if require_same_base_commit:
        conflicts.extend(_base_commit_conflicts(patch_sets))
    spec_drift = _spec_drift(patch_sets, frozen_path_patterns or [])
    needs_repair = _needs_repair(entries, spec_drift)
    recommended_order = _recommended_apply_order(patch_sets)
    targeted_verification = [
        {"afterPatchSetId": patch.id, "commands": patch.verificationCommands}
        for patch in patch_sets
        if patch.verificationCommands
    ]
    resolved_work_item_id = work_item_id or _first_string([patch.workItemId for patch in patch_sets])
    resolved_plan_id = plan_id or _first_string([patch.planId for patch in patch_sets])
    resolved_spec_freeze_id = spec_freeze_id or _first_string(
        [patch.specFreezeId for patch in patch_sets if patch.specFreezeId]
    )
    return {
        "schemaVersion": INTEGRATION_ARBITER_REPORT_SCHEMA_VERSION,
        "artifactType": INTEGRATION_ARBITER_REPORT_ARTIFACT_TYPE,
        "workItemId": resolved_work_item_id,
        "planId": resolved_plan_id,
        "specFreezeId": resolved_spec_freeze_id,
        "patchSets": [
            {
                "patchSetId": patch.id,
                "workPackageId": patch.workPackageId,
                "status": _report_patch_status(patch, needs_repair, rejections),
                "riskLevel": patch.riskLevel,
                "baseCommit": patch.baseCommit,
                "affectedPaths": patch.affectedPaths,
            }
            for patch in patch_sets
        ],
        "recommendedApplyOrder": recommended_order,
        "conflicts": conflicts,
        "specDrift": spec_drift,
        "rejections": rejections,
        "needsRepair": needs_repair,
        "targetedVerification": targeted_verification,
        "mode": "automated",
        "deliveryGate": "full_verification_required",
        "policy": {
            "stopOnFirstRepair": stop_on_first_repair,
            "requireDriftApproval": True,
            "maxRepairAttempts": max_repair_attempts,
        },
        "manualSteps": [
            "Apply patches only through IntegrationArbiterWorkflow while holding the integration lock.",
            "Use an isolated integration worktree or branch; never apply PatchSets directly in the main workspace.",
            "Run targeted verification after each patch and full verification before final delivery.",
        ],
    }


def _diff_validation_issue_code(message: str) -> str:
    lowered = message.lower()
    if "path" in lowered and ("relative" in lowered or ".." in lowered or ".git" in lowered):
        return "unsafe_patch_path"
    return "invalid_diff"


def _validation_issue_code(error: dict[str, Any]) -> str:
    loc = [str(item) for item in error.get("loc", ())]
    location = ".".join(loc)
    if "baseCommit" in loc:
        return "missing_base_commit"
    if "workPackageId" in loc:
        return "missing_work_package_id"
    if "diff" in str(error.get("msg", "")) or "diffArtifactPath" in str(error.get("msg", "")):
        return "missing_diff"
    if location:
        return "invalid_" + location.replace(".", "_")
    return "invalid_patch_set"


def _validation_issue_message(error: dict[str, Any]) -> str:
    loc = ".".join(str(item) for item in error.get("loc", ()))
    msg = str(error.get("msg") or "Invalid PatchSet artifact")
    return f"{loc}: {msg}" if loc else msg


def _patch_set_entries(artifacts: list[Any], *, plan_id: str | None = None) -> list[PatchSetEntry]:
    entries: list[PatchSetEntry] = []
    for artifact in artifacts:
        artifact_type = _artifact_type(artifact)
        payload = _artifact_payload(artifact)
        if artifact_type != PATCH_SET_ARTIFACT_TYPE and payload.get("artifactType") != PATCH_SET_ARTIFACT_TYPE:
            continue
        model, issues = validate_patch_set_artifact(payload, artifact_id=_artifact_id(artifact))
        if plan_id and model is not None and model.patchSet.planId != plan_id:
            continue
        if plan_id and model is None:
            raw_patch = payload.get("patchSet") if isinstance(payload, dict) else None
            raw_plan_id = raw_patch.get("planId") if isinstance(raw_patch, dict) else None
            if raw_plan_id and str(raw_plan_id) != plan_id:
                continue
        entries.append(PatchSetEntry(artifact=artifact, payload=payload, model=model, issues=issues))
    return entries


def _dedupe_latest_entries(entries: list[PatchSetEntry]) -> list[PatchSetEntry]:
    latest: dict[str, PatchSetEntry] = {}
    invalid: list[PatchSetEntry] = []
    for entry in sorted(entries, key=lambda item: _artifact_id(item.artifact)):
        if entry.model is None:
            invalid.append(entry)
            continue
        latest[entry.model.patchSet.id] = entry
    return [*invalid, *latest.values()]


def _artifact_to_response_payload(artifact: Any) -> dict[str, Any]:
    if artifact is None:
        return {}
    if isinstance(artifact, dict):
        return dict(artifact)
    return {
        "id": getattr(artifact, "id", None),
        "task_id": getattr(artifact, "task_id", None),
        "type": getattr(artifact, "type", None),
        "name": getattr(artifact, "name", None),
        "payload": getattr(artifact, "payload", {}),
        "workflow_run_id": getattr(artifact, "workflow_run_id", None),
        "node_run_id": getattr(artifact, "node_run_id", None),
        "idempotency_key": getattr(artifact, "idempotency_key", None),
        "created_at": getattr(artifact, "created_at", None),
    }


def _artifact_type(artifact: Any) -> str | None:
    if isinstance(artifact, dict):
        value = artifact.get("type")
    else:
        value = getattr(artifact, "type", None)
    return str(value) if value is not None else None


def _artifact_payload(artifact: Any) -> dict[str, Any]:
    if isinstance(artifact, dict):
        payload = artifact.get("payload")
    else:
        payload = getattr(artifact, "payload", None)
    return payload if isinstance(payload, dict) else {}


def _artifact_id(artifact: Any) -> int:
    if isinstance(artifact, dict):
        value = artifact.get("id") or artifact.get("sequence") or 0
    else:
        value = getattr(artifact, "id", 0)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _latest_artifact_of_type(artifacts: list[Any], artifact_type: str, *, plan_id: str | None = None) -> Any | None:
    candidates = []
    for artifact in artifacts:
        payload = _artifact_payload(artifact)
        if _artifact_type(artifact) != artifact_type and payload.get("artifactType") != artifact_type:
            continue
        if plan_id and payload.get("planId") not in {None, plan_id}:
            continue
        candidates.append(artifact)
    if not candidates:
        return None
    return sorted(candidates, key=_artifact_id)[-1]


def _effective_patch_status(model: PatchSetArtifact, issues: list[dict[str, Any]]) -> str:
    if any(issue.get("severity") == "error" for issue in issues):
        return "rejected"
    if model.patchSet.declaredSpecDrift:
        return "needs_repair"
    return model.patchSet.status


def _rejections(entries: list[PatchSetEntry]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for entry in entries:
        if entry.model is not None:
            continue
        results.append(
            {
                "artifactId": _artifact_id(entry.artifact),
                "reason": "invalid_patch_set_schema",
                "issues": entry.issues,
            }
        )
    return results


def _path_conflicts(patches: list[PatchSetBody]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    for index, left in enumerate(patches):
        left_paths = set(left.affectedPaths)
        for right in patches[index + 1 :]:
            overlap = sorted(left_paths.intersection(right.affectedPaths))
            if overlap:
                conflicts.append(
                    {
                        "type": "affected_path_overlap",
                        "patchSetIds": [left.id, right.id],
                        "affectedPaths": overlap,
                        "severity": "warning",
                    }
                )
    return conflicts


def _base_commit_conflicts(patches: list[PatchSetBody]) -> list[dict[str, Any]]:
    base_commits = sorted({patch.baseCommit for patch in patches if patch.baseCommit})
    if len(base_commits) <= 1:
        return []
    return [
        {
            "type": "base_commit_mismatch",
            "baseCommits": base_commits,
            "patchSetIds": [patch.id for patch in patches],
            "severity": "warning",
        }
    ]


def _spec_drift(patches: list[PatchSetBody], frozen_patterns: list[str]) -> list[dict[str, Any]]:
    drift: list[dict[str, Any]] = []
    for patch in patches:
        if patch.declaredSpecDrift:
            drift.append(
                {
                    "patchSetId": patch.id,
                    "workPackageId": patch.workPackageId,
                    "type": "declared_spec_drift",
                    "reason": patch.declaredSpecDriftReason,
                    "severity": "warning",
                }
            )
        if not patch.specFreezeId or patch.specVersion is None:
            drift.append(
                {
                    "patchSetId": patch.id,
                    "workPackageId": patch.workPackageId,
                    "type": "missing_spec_reference",
                    "severity": "warning",
                }
            )
        suspect_paths = [path for path in patch.affectedPaths if _is_frozen_or_contract_path(path, frozen_patterns)]
        if suspect_paths and not patch.declaredSpecDrift:
            drift.append(
                {
                    "patchSetId": patch.id,
                    "workPackageId": patch.workPackageId,
                    "type": "suspected_undeclared_contract_drift",
                    "affectedPaths": suspect_paths,
                    "severity": "warning",
                }
            )
    return drift


def _is_frozen_or_contract_path(path: str, frozen_patterns: list[str]) -> bool:
    normalized = path.replace("\\", "/").lower()
    tokens = ("contract", "schema", "schemas", "api/", "routes", "model", "migration", "db/")
    if any(token in normalized for token in tokens):
        return True
    for pattern in frozen_patterns:
        candidate = pattern.replace("\\", "/").strip("*").lower()
        if candidate and candidate in normalized:
            return True
    return False


def _needs_repair(entries: list[PatchSetEntry], spec_drift: list[dict[str, Any]]) -> list[dict[str, Any]]:
    needs: list[dict[str, Any]] = []
    drift_ids = {item.get("patchSetId") for item in spec_drift if item.get("patchSetId")}
    for entry in entries:
        if entry.model is None:
            continue
        patch = entry.model.patchSet
        if patch.status == "needs_repair" or patch.id in drift_ids:
            needs.append(
                {
                    "patchSetId": patch.id,
                    "workPackageId": patch.workPackageId,
                    "reason": "policy_review_required" if patch.id in drift_ids else "patch_status_needs_repair",
                }
            )
    return needs


def _recommended_apply_order(patches: list[PatchSetBody]) -> list[str]:
    by_id = {patch.id: patch for patch in patches}
    ordered: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(patch: PatchSetBody) -> None:
        if patch.id in visited or patch.id in visiting:
            return
        visiting.add(patch.id)
        for dependency_id in patch.dependencies:
            dependency = by_id.get(dependency_id)
            if dependency is not None:
                visit(dependency)
        visiting.remove(patch.id)
        visited.add(patch.id)
        ordered.append(patch.id)

    for patch in sorted(patches, key=_patch_order_key):
        visit(patch)
    return ordered


def _patch_order_key(patch: PatchSetBody) -> tuple[int, int, str]:
    return (_patch_role_score(patch), {"low": 0, "medium": 1, "high": 2}.get(patch.riskLevel, 1), patch.id)


def _patch_role_score(patch: PatchSetBody) -> int:
    paths = " ".join(patch.affectedPaths).lower()
    notes = f"{patch.workPackageId} {patch.integrationNotes or ''}".lower()
    haystack = f"{paths} {notes}"
    if any(term in haystack for term in ("contract", "shared", "type")):
        return 10
    if any(term in haystack for term in ("db", "repository", "migration", "model")):
        return 20
    if any(term in haystack for term in ("api", "route", "endpoint", "schema")):
        return 30
    if any(term in haystack for term in ("frontend", "client", "ui", "web")):
        return 40
    if patch.affectedPaths and all(
        path.replace("\\", "/").startswith(("tests/", "docs/", "DOCS/")) for path in patch.affectedPaths
    ):
        return 50
    if "cleanup" in haystack:
        return 60
    return 45


def _report_patch_status(
    patch: PatchSetBody,
    needs_repair: list[dict[str, Any]],
    rejections: list[dict[str, Any]],
) -> str:
    if patch.status == "rejected":
        return "rejected"
    if any(item.get("patchSetId") == patch.id for item in needs_repair):
        return "needs_repair"
    if rejections:
        return patch.status
    return "ready_to_apply" if patch.status == "pending" else patch.status


def _first_string(values: list[str | None]) -> str | None:
    for value in values:
        if value:
            return value
    return None

from app.services.patch_queue import build_integration_arbiter_report, validate_patch_set_artifact


def patch_payload(**overrides):
    patch = {
        "id": "patch-api",
        "workItemId": "wi-1",
        "planId": "plan-1",
        "workPackageId": "pkg-api",
        "producingTaskId": "task-api",
        "baseCommit": "abc123",
        "status": "pending",
        "diff": "--- a/app/api/routes.py\n+++ b/app/api/routes.py\n",
        "diffArtifactPath": None,
        "affectedPaths": ["app/api/routes.py"],
        "addedTests": ["tests/test_api_tasks.py"],
        "verificationCommands": ["python -m pytest tests/test_api_tasks.py"],
        "verificationResult": {"passed": True, "summary": "targeted tests passed"},
        "assumptions": [],
        "integrationNotes": "Apply after DB patch.",
        "riskLevel": "medium",
        "specFreezeId": "spec-plan-1-v1",
        "specVersion": 1,
        "declaredSpecDrift": False,
        "declaredSpecDriftReason": None,
    }
    patch.update(overrides)
    return {"schemaVersion": 1, "artifactType": "PATCH_SET", "patchSet": patch}


def test_validate_patch_set_requires_base_commit():
    payload = patch_payload(baseCommit="")

    model, issues = validate_patch_set_artifact(payload)

    assert model is None
    assert any(issue["code"] == "missing_base_commit" for issue in issues)


def test_validate_patch_set_requires_diff_or_artifact_path():
    payload = patch_payload(diff=None, diffArtifactPath=None)

    model, issues = validate_patch_set_artifact(payload)

    assert model is None
    assert any(issue["code"] == "missing_diff" for issue in issues)


def test_build_integration_arbiter_report_orders_conflicts_and_verification():
    db = patch_payload(
        id="patch-db",
        workPackageId="pkg-db",
        producingTaskId="task-db",
        affectedPaths=["app/api/routes.py"],
        integrationNotes="DB repository change.",
    )
    api = patch_payload(
        id="patch-api",
        workPackageId="pkg-api",
        producingTaskId="task-api",
        affectedPaths=["app/api/routes.py"],
        integrationNotes="API route patch.",
    )

    report = build_integration_arbiter_report(
        [
            {"sequence": 1, "type": "PATCH_SET", "payload": api},
            {"sequence": 2, "type": "PATCH_SET", "payload": db},
        ],
        work_item_id="wi-1",
        plan_id="plan-1",
    )

    assert report["artifactType"] == "INTEGRATION_ARBITER_REPORT"
    assert report["recommendedApplyOrder"] == ["patch-db", "patch-api"]
    assert report["conflicts"][0]["type"] == "affected_path_overlap"
    assert report["targetedVerification"][0]["afterPatchSetId"] in {"patch-api", "patch-db"}


def test_build_integration_arbiter_report_marks_declared_drift():
    payload = patch_payload(declaredSpecDrift=True, declaredSpecDriftReason="API contract change")

    report = build_integration_arbiter_report(
        [{"sequence": 1, "type": "PATCH_SET", "payload": payload}],
        work_item_id="wi-1",
        plan_id="plan-1",
    )

    assert report["specDrift"][0]["type"] == "declared_spec_drift"
    assert report["needsRepair"][0]["patchSetId"] == "patch-api"

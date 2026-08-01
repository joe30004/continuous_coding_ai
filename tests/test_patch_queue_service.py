from types import SimpleNamespace

from app.services.patch_queue import build_integration_arbiter_report, build_patch_queue, validate_patch_set_artifact


def patch_payload(**overrides):
    patch = {
        "id": "patch-api",
        "workItemId": "wi-1",
        "planId": "plan-1",
        "workPackageId": "pkg-api",
        "producingTaskId": "task-api",
        "baseCommit": "abc123",
        "status": "pending",
        "diff": "--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1 @@\n+route\n",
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


def test_validate_patch_set_rejects_malformed_diff_counts():
    payload = patch_payload(diff="--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1,2 @@\n+route\n")

    model, issues = validate_patch_set_artifact(payload, artifact_id=42)

    assert model is None
    assert issues == [
        {
            "severity": "error",
            "code": "invalid_diff",
            "message": "Patch hunk line count mismatch for app/api/routes.py at @@ -0,0 +1,2 @@: "
            "header declares -0 +2, body has -0 +1",
            "patchSetId": "patch-api",
            "artifactId": 42,
            "workPackageId": "pkg-api",
        }
    ]


def test_validate_patch_set_rejects_unsafe_patch_path():
    payload = patch_payload(diff="--- a/../secrets.txt\n+++ b/../secrets.txt\n@@ -0,0 +1 @@\n+secret\n")

    model, issues = validate_patch_set_artifact(payload, artifact_id=42)

    assert model is None
    assert issues[0]["code"] == "unsafe_patch_path"
    assert ".." in issues[0]["message"]



def test_build_patch_queue_rejects_malformed_patch_set_artifact():
    payload = patch_payload(diff="--- a/app/api/routes.py\n+++ b/app/api/routes.py\n@@ -0,0 +1,2 @@\n+route\n")

    artifact = SimpleNamespace(id=42, type="PATCH_SET", payload=payload)

    queue = build_patch_queue(SimpleNamespace(artifacts=[artifact]), plan_id="plan-1")

    assert queue["readyToApply"] == []
    assert queue["rejected"][0]["payload"] == payload
    assert queue["validationIssues"][0]["code"] == "invalid_diff"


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

from app.api.schemas import (
    WorkItemDeliveryReportResponse,
    WorkItemExecutionMapResponse,
    WorkItemOverviewResponse,
)
from app.db.repository import (
    APPROVAL_STATUS_PENDING,
    TASK_STATUS_FAILED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_SUCCEEDED,
    TaskRepository,
)
from app.services.work_item_observability import WorkItemObservabilityService


def _materialized_multi_task_work_item(sqlite_path):
    repository = TaskRepository(sqlite_path, planning_human_gate_mode="policy_based")
    project = repository.create_project("Phase 08", "/repo/phase-08")
    work_item = repository.create_work_item(
        project_id=project.id,
        title="Implement WorkItem observability and scheduling signal",
        description=(
            "Expose WorkItem overview, phase structure, execution mapping, delivery report, "
            "and scheduling signal for a multi-step implementation."
        ),
    )
    detail = repository.generate_rule_only_work_item_plan(work_item.id)
    repository.approve_work_item_plan(work_item.id, detail.plan.id, approver="tester")
    for record in repository.list_planning_approval_records(work_item.id, detail.plan.id):
        if record.approval_status == APPROVAL_STATUS_PENDING:
            repository.approve_work_item_plan_gate(
                work_item.id,
                detail.plan.id,
                record.gate_stage,
                approver="tester",
            )
    result = repository.materialize_work_item_plan(work_item.id, detail.plan.id, mode="multi_task")
    return repository, project, work_item, detail, result


def test_work_item_observability_maps_plan_steps_to_tasks_and_structure(sqlite_path):
    repository, _project, work_item, detail, result = _materialized_multi_task_work_item(sqlite_path)
    service = WorkItemObservabilityService(repository)

    execution_map = service.execution_map(work_item.id)
    assert execution_map is not None
    assert execution_map["work_item"]["id"] == work_item.id
    assert execution_map["plan"]["id"] == detail.plan.id
    assert len(execution_map["entries"]) == len(detail.steps)
    assert {entry["plan_step"]["id"] for entry in execution_map["entries"]} == {
        step.id for step in detail.steps
    }
    task_summaries = [entry["task"] for entry in execution_map["entries"] if entry["task"]]
    plan_step_task_ids = {link.task_id for link in result.links if link.plan_step_id is not None}
    assert {task["id"] for task in task_summaries} == plan_step_task_ids
    assert all("workflow_run_id" in task for task in task_summaries)
    WorkItemExecutionMapResponse(**execution_map)
    assert all("dependency_summary" in entry for entry in execution_map["entries"])
    assert all("upstream_dependencies" in entry for entry in execution_map["entries"])
    assert all("downstream_dependencies" in entry for entry in execution_map["entries"])
    dependency_entries = [
        entry for entry in execution_map["entries"]
        if entry["dependency_summary"]["upstream_total"] or entry["dependency_summary"]["downstream_total"]
    ]
    assert dependency_entries
    assert any(entry["upstream_dependencies"] for entry in execution_map["entries"])
    assert any(entry["downstream_dependencies"] for entry in execution_map["entries"])

    structure = service.plan_structure(work_item.id, detail.plan.id)
    assert structure is not None
    assert structure["delivery_phases"]
    assert structure["delivery_phases"][0]["source"] == "derived"
    assert structure["delivery_phases"][0]["process_phases"]
    assert any(
        phase["steps"]
        for delivery in structure["delivery_phases"]
        for phase in delivery["process_phases"]
    )


def test_work_item_progress_scheduling_and_recovery_actions(sqlite_path):
    repository, _project, work_item, detail, result = _materialized_multi_task_work_item(sqlite_path)
    service = WorkItemObservabilityService(repository)
    task_id_by_step_id = {
        link.plan_step_id: link.task_id
        for link in result.links
        if link.plan_step_id is not None
    }
    completed_task_id = task_id_by_step_id[detail.steps[0].id]
    failed_task_id = task_id_by_step_id[detail.steps[1].id]
    running_task_id = task_id_by_step_id[detail.steps[2].id]
    repository.update_task_status(completed_task_id, TASK_STATUS_SUCCEEDED)
    repository.update_task_status(failed_task_id, TASK_STATUS_FAILED)
    repository.update_task_status(running_task_id, TASK_STATUS_RUNNING)

    overview = service.overview(work_item.id)

    assert overview is not None
    assert overview["progress"]["total_steps"] == len(detail.steps)
    assert overview["progress"]["completed_steps"] == 1
    assert overview["progress"]["failed_steps"] == 1
    assert overview["failed_tasks"][0]["id"] == failed_task_id
    assert "workflow_run_id" in overview["failed_tasks"][0]
    WorkItemOverviewResponse(**overview)
    assert overview["next_action"] == "retry_failed_task"
    assert overview["scheduling_signal"]["work_item_id"] == work_item.id
    expected_diagnostics = detail.plan.raw_plan["executionPlan"]["parallelizationDiagnostics"]
    assert overview["parallelization"] is not None
    assert overview["parallelization"]["diagnostics"] == expected_diagnostics
    assert isinstance(overview["parallelization"]["suggestions"], list)
    assert failed_task_id == overview["recovery_actions"][0]["target_id"]
    assert overview["recovery_actions"][0]["enabled"] is True


def test_work_item_delivery_report_includes_verification_artifacts(sqlite_path):
    repository, _project, work_item, _detail, result = _materialized_multi_task_work_item(sqlite_path)
    first_task_id = result.task_ids[0]
    run = repository.create_workflow_run_for_task_step(
        task_id=first_task_id,
        step_order=1,
        status="RUNNING",
    )
    repository.complete_workflow_run(run.id, output={"ok": True})
    repository.create_artifact(
        first_task_id,
        "VERIFY_RESULT",
        "Verify result",
        {"passed": True, "summary": "ok"},
        workflow_run_id=run.id,
    )

    report = WorkItemObservabilityService(repository).delivery_report(work_item.id)

    assert report is not None
    assert report["work_item"]["id"] == work_item.id
    assert report["task_summaries"]
    assert all("workflow_run_id" in task for task in report["task_summaries"])
    WorkItemDeliveryReportResponse(**report)
    assert report["verification_results"][0]["type"] == "VERIFY_RESULT"
    assert report["approvals"]


def test_work_item_delivery_report_blocks_on_pending_patch_sets(sqlite_path):
    repository, _project, work_item, detail, result = _materialized_multi_task_work_item(sqlite_path)
    repository.create_patch_set(
        {
            "id": "patch-observability-pending",
            "workItemId": work_item.id,
            "planId": detail.plan.id,
            "workPackageId": "pkg-observability",
            "producingTaskId": result.task_ids[0],
            "baseCommit": "abc123",
            "status": "pending",
            "affectedPaths": ["app/services/work_item_observability.py"],
            "addedTests": [],
            "verificationCommands": ["pytest"],
            "verificationResult": {"passed": True},
            "assumptions": [],
            "integrationNotes": "Pending integration.",
            "riskLevel": "medium",
            "declaredSpecDrift": False,
        }
    )

    report = WorkItemObservabilityService(repository).delivery_report(work_item.id)

    assert report is not None
    assert report["integration"]["deliveryAllowed"] is False
    assert report["integration"]["blockedReason"] == "pending_integration"
    assert report["integration"]["blockedLabel"] == "待集成"
    assert report["integration"]["blockedDetail"]["pendingPatchSetIds"] == ["patch-observability-pending"]
    WorkItemDeliveryReportResponse(**report)


def test_work_item_delivery_allowed_ignores_stale_passed_verification_when_patch_pending(sqlite_path):
    repository, project, work_item, detail, result = _materialized_multi_task_work_item(sqlite_path)
    run = repository.start_integration_run(
        project_id=project.id,
        work_item_id=work_item.id,
        plan_id=detail.plan.id,
        workflow_id="integration-stale-verification",
        status="passed",
        force_new_attempt=True,
    )
    repository.record_integration_full_verification(
        {
            "integrationRunId": run.id,
            "workItemId": work_item.id,
            "planId": detail.plan.id,
            "integrationTaskId": run.integration_task_id,
            "status": "passed",
            "commands": ["pytest"],
            "result": {"passed": True},
            "finalCommit": "def456",
            "deliveryAllowed": True,
        }
    )
    repository.create_patch_set(
        {
            "id": "patch-after-verification",
            "workItemId": work_item.id,
            "planId": detail.plan.id,
            "workPackageId": "pkg-after-verification",
            "producingTaskId": result.task_ids[0],
            "baseCommit": "abc123",
            "status": "pending",
            "affectedPaths": ["app/api/routes.py"],
            "addedTests": [],
            "verificationCommands": ["pytest"],
            "verificationResult": {"passed": True},
            "assumptions": [],
            "integrationNotes": "New patch after verification.",
            "riskLevel": "medium",
            "declaredSpecDrift": False,
        }
    )

    report = WorkItemObservabilityService(repository).delivery_report(work_item.id)

    assert repository.is_work_item_delivery_allowed(work_item.id, detail.plan.id) is False
    assert report is not None
    assert report["integration"]["deliveryAllowed"] is False
    assert report["integration"]["blockedReason"] == "pending_integration"

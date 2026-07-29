from typing import Any

from app.api import routes_legacy as _routes_legacy

_EXPORTS = [
    "backend_profiles_response",
    "human_gate_policy_config_response",
    "project_agent_observability_response",
    "resource_lock_blocking_from_task_detail",
    "runtime_health_to_check",
    "runtime_limits_response",
    "task_blockers_from_detail",
    "to_agent_backend_response",
    "to_approval_request_response",
    "to_artifact_response",
    "to_automation_decision_response",
    "to_automation_rule_response",
    "to_backlog_item_response",
    "to_builtin_node_response",
    "to_full_verification_response",
    "to_integration_run_response",
    "to_materialize_work_item_plan_response",
    "to_patch_set_drift_approval_response",
    "to_planning_approval_record_response",
    "to_project_agent_response",
    "to_project_agent_run_response",
    "to_project_response",
    "to_project_state_response",
    "to_recovery_operation_response",
    "to_repair_work_package_response",
    "to_resource_lock_response",
    "to_scheduler_firing_response",
    "to_start_ready_materialized_plan_response",
    "to_task_pipeline_step_response",
    "to_task_response",
    "to_task_summary",
    "to_task_template_pipeline_step_response",
    "to_task_template_response",
    "to_task_work_item_membership_response",
    "to_work_item_execution_plan_response",
    "to_work_item_patch_apply_attempt_response",
    "to_work_item_patch_set_response",
    "to_work_item_plan_detail_response",
    "to_work_item_plan_execution_response",
    "to_work_item_plan_step_response",
    "to_work_item_plan_summary_response",
    "to_work_item_response",
    "to_work_item_spec_freeze_list_response",
    "to_work_item_task_link_response",
    "to_workflow_definition_response",
    "to_workflow_definition_summary",
    "to_workflow_draft_response",
    "to_workflow_node_run_response",
    "to_workflow_run_response",
]

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        return getattr(_routes_legacy, name)
    raise AttributeError(name)

from app.api.routes._legacy_bridge import router_for_paths

router = router_for_paths([
    "/execution-runs/{execution_run_id}/detail",
    "/execution-runs/{execution_run_id}/recover",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/status",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/detail",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/cancel",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/retry",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/continue",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution-runs",
    "/projects/{project_id}/work-items/{work_item_id}/plans/{plan_id}/execution/start-ready",
])

from app.api.routes._legacy_bridge import router_for_paths

router = router_for_paths([
    "/projects/{project_id}/approval-requests",
    "/projects/{project_id}/human-participation",
    "/approval-requests/{approval_request_id}",
    "/approval-requests/{approval_request_id}/approve",
    "/approval-requests/{approval_request_id}/request-changes",
    "/approval-requests/{approval_request_id}/reject",
    "/human-gates/{approval_request_id}/approve",
    "/human-gates/{approval_request_id}/request-changes",
    "/human-gates/{approval_request_id}/reject",
])

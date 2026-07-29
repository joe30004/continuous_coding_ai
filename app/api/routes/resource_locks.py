from app.api.routes._legacy_bridge import router_for_paths

router = router_for_paths([
    "/resource-locks/active",
    "/projects/{project_id}/resource-locks",
    "/projects/{project_id}/resource-locks/active",
    "/projects/{project_id}/resource-locks/timeline",
    "/projects/{project_id}/resource-locks/stale",
])

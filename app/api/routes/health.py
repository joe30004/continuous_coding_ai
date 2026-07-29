from app.api.routes._legacy_bridge import router_for_paths

router = router_for_paths([
    "/live",
    "/health",
    "/ready",
])

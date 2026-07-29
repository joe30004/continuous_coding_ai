from fastapi import APIRouter

from app.api import routes_legacy
from app.api.routes.approvals import router as approvals_router
from app.api.routes.diagnostics import router as diagnostics_router
from app.api.routes.execution_runs import router as execution_runs_router
from app.api.routes.health import router as health_router
from app.api.routes.resource_locks import router as resource_locks_router
from app.api.routes.ui import router as ui_router
from app.api.routes_legacy import (
    get_repository,
    get_task_event_stream_service,
    get_temporal_client,
    get_work_item_plan_generation_service,
)
from app.db.connection import check_connection

_EXTRACTED_PATHS = {
    "/live",
    "/health",
    "/ready",
    "/diagnostics/logs",
    "/diagnostics/logs/{log_name}",
    "/ui",
    "/resource-locks/active",
    "/projects/{project_id}/resource-locks",
    "/projects/{project_id}/resource-locks/active",
    "/projects/{project_id}/resource-locks/timeline",
    "/projects/{project_id}/resource-locks/stale",
    "/projects/{project_id}/approval-requests",
    "/projects/{project_id}/human-participation",
    "/approval-requests/{approval_request_id}",
    "/approval-requests/{approval_request_id}/approve",
    "/approval-requests/{approval_request_id}/request-changes",
    "/approval-requests/{approval_request_id}/reject",
    "/human-gates/{approval_request_id}/approve",
    "/human-gates/{approval_request_id}/request-changes",
    "/human-gates/{approval_request_id}/reject",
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
}

router = APIRouter()
router.include_router(health_router)
router.include_router(diagnostics_router)
router.include_router(ui_router)
router.include_router(execution_runs_router)
router.include_router(approvals_router)
router.include_router(resource_locks_router)
router.routes.extend(route for route in routes_legacy.router.routes if route.path not in _EXTRACTED_PATHS)

__all__ = [
    "check_connection",
    "get_repository",
    "get_task_event_stream_service",
    "get_temporal_client",
    "get_work_item_plan_generation_service",
    "router",
]

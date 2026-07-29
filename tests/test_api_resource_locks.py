# Re-export focused Phase 05 tests from the legacy broad API suite.
from test_api_tasks import (
    test_resource_lock_control_plane_endpoints as test_resource_lock_control_plane_endpoints,
)
from test_api_tasks import (
    test_stale_resource_lock_endpoint_is_read_only as test_stale_resource_lock_endpoint_is_read_only,
)
from test_api_tasks import (
    test_task_detail_includes_resource_lock_blocking_context as test_task_detail_includes_resource_lock_blocking_context,
)

# Re-export focused Phase 05 tests from the legacy broad API suite.
from test_api_tasks import (
    test_ui_embedded_script_is_valid_javascript as test_ui_embedded_script_is_valid_javascript,
)
from test_api_tasks import (
    test_ui_embedded_script_prefers_specific_failure_reason as test_ui_embedded_script_prefers_specific_failure_reason,
)
from test_api_tasks import test_ui_prototype_renders as test_ui_prototype_renders
from test_api_tasks import (
    test_ui_routes_keep_nav_pages_and_allowed_routes_in_sync as test_ui_routes_keep_nav_pages_and_allowed_routes_in_sync,
)
from test_api_tasks import (
    test_ui_work_item_text_uses_readable_rich_text_renderer as test_ui_work_item_text_uses_readable_rich_text_renderer,
)

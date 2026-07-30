WORK_ITEM_PLAN_INTEGRATION_STATE_KEY_PREFIX = "work_item_plan_integration"
LEGACY_WORK_ITEM_PLAN_INTEGRATION_STATE_KEY_PREFIX = "integration"


def work_item_plan_integration_state_key(work_item_id: str, plan_id: str) -> str:
    return f"{WORK_ITEM_PLAN_INTEGRATION_STATE_KEY_PREFIX}:{work_item_id}:{plan_id}"


def legacy_work_item_plan_integration_state_key(work_item_id: str, plan_id: str) -> str:
    return f"{LEGACY_WORK_ITEM_PLAN_INTEGRATION_STATE_KEY_PREFIX}:{work_item_id}:{plan_id}"

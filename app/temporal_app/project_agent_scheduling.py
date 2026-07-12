from __future__ import annotations

DEFAULT_WAKEUP_SECONDS = 15 * 60
MIN_WAKEUP_SECONDS = 60
MAX_WAKEUP_SECONDS = 24 * 60 * 60


def clamp_wakeup_seconds(value: object) -> int:
    if value is None or value == "":
        seconds = DEFAULT_WAKEUP_SECONDS
    else:
        try:
            seconds = int(value)
        except (TypeError, ValueError):
            seconds = DEFAULT_WAKEUP_SECONDS
    return max(MIN_WAKEUP_SECONDS, min(MAX_WAKEUP_SECONDS, seconds))

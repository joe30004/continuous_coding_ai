import json
import logging

from app.config import Settings
from app.observability.logging import configure_logging, get_logger, log_event


def test_configure_logging_is_idempotent_and_writes_json_lines(tmp_path):
    settings = Settings(
        sqlite_path=str(tmp_path / "task_manager.db"),
        diagnostics_log_dir=str(tmp_path / "logs"),
        diagnostics_log_level="DEBUG",
    )

    logger = configure_logging(settings, component="test-component")
    configure_logging(settings, component="test-component")
    diagnostic_handlers = [
        handler
        for handler in logger.handlers
        if getattr(handler, "_task_manager_diagnostics_handler", False)
    ]

    assert len(diagnostic_handlers) == 1

    log_event(logger, "diagnostics.test", task_id="task-1", large="x" * 1200)
    diagnostic_handlers[0].flush()

    log_path = tmp_path / "logs" / "test-component.log"
    payload = json.loads(log_path.read_text(encoding="utf-8").strip())
    assert payload["event"] == "diagnostics.test"
    assert payload["component"] == "test-component"
    assert payload["task_id"] == "task-1"
    assert payload["large"].endswith("... [truncated]")


def test_get_logger_adds_one_marked_null_handler():
    logger = get_logger("tests.diagnostics")
    get_logger("tests.diagnostics")

    marked_null_handlers = [
        handler
        for handler in logger.handlers
        if isinstance(handler, logging.NullHandler)
        and getattr(handler, "_task_manager_diagnostics_handler", False)
    ]

    assert len(marked_null_handlers) == 1

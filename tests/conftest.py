from pathlib import Path

import pytest

from app.db.schema import init_db

_FOCUSED_REEXPORT_TEST_FILES = {
    "test_api_approvals.py",
    "test_api_execution_runs.py",
    "test_api_health_diagnostics.py",
    "test_api_resource_locks.py",
    "test_api_ui_static.py",
}


def _path_from_pytest_arg(raw_arg: str) -> Path | None:
    candidate = raw_arg.split("::", 1)[0]
    if not candidate:
        return None
    path = Path(candidate)
    if not path.exists() or not path.is_file():
        return None
    try:
        return path.resolve()
    except OSError:
        return None


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool:
    path = Path(collection_path)
    if path.name not in _FOCUSED_REEXPORT_TEST_FILES:
        return False

    resolved_path = path.resolve()
    explicit_files = {
        selected_path
        for raw_arg in config.invocation_params.args
        if (selected_path := _path_from_pytest_arg(raw_arg)) is not None
    }
    return resolved_path not in explicit_files


@pytest.fixture
def sqlite_path(tmp_path):
    path = tmp_path / "test_task_manager.db"
    init_db(str(path))
    return str(path)

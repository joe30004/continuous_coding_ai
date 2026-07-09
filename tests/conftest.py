import pytest

from app.db.schema import init_db


@pytest.fixture
def sqlite_path(tmp_path):
    path = tmp_path / "test_task_manager.db"
    init_db(str(path))
    return str(path)

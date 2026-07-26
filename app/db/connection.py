import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from app.config import get_settings, resolve_app_path


@contextmanager
def open_connection(sqlite_path: str | None = None) -> Iterator[sqlite3.Connection]:
    path = resolve_app_path(sqlite_path or get_settings().sqlite_path)
    connection = sqlite3.connect(path, timeout=30.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA journal_mode=WAL")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def check_connection(sqlite_path: str | None = None) -> bool:
    with open_connection(sqlite_path) as connection:
        connection.execute("SELECT 1")
    return True

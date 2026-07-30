import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

from app.config import get_settings, resolve_app_path

T = TypeVar("T")


def is_sqlite_busy_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    message = str(exc).lower()
    return "database is locked" in message or "database is busy" in message


def retry_sqlite_busy(
    operation: Callable[[], T],
    *,
    attempts: int = 4,
    base_delay_seconds: float = 0.05,
    max_delay_seconds: float = 0.5,
) -> T:
    bounded_attempts = max(1, int(attempts))
    delay = max(0.0, float(base_delay_seconds))
    max_delay = max(delay, float(max_delay_seconds))
    for attempt in range(1, bounded_attempts + 1):
        try:
            return operation()
        except Exception as exc:
            if attempt >= bounded_attempts or not is_sqlite_busy_error(exc):
                raise
            time.sleep(min(delay, max_delay))
            delay = min(delay * 2 if delay else 0.05, max_delay)
    raise AssertionError("unreachable sqlite busy retry state")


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

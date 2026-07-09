from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.db.connection import open_connection

DEFAULT_PROJECT_ID = "default"
DEFAULT_PROJECT_NAME = "Default Project"
DEFAULT_PROJECT_DESCRIPTION = "Backfilled project for tasks created before project support."
DEFAULT_PROJECT_BRANCH = "main"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  repo_path TEXT NOT NULL,
  description TEXT,
  default_branch TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  project_id TEXT,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  status TEXT NOT NULL,
  workflow_id TEXT,
  workflow_run_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  type TEXT NOT NULL,
  message TEXT NOT NULL,
  payload_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS artifacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  type TEXT NOT NULL,
  name TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS runtime_components (
  name TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  detail_json TEXT,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_projects_name ON projects(name);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_task_events_task_id ON task_events(task_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_task_id ON artifacts(task_id);
CREATE INDEX IF NOT EXISTS idx_runtime_components_status ON runtime_components(status);
CREATE INDEX IF NOT EXISTS idx_runtime_components_last_seen_at
  ON runtime_components(last_seen_at);
"""


def _tasks_has_project_id(connection) -> bool:
    columns = connection.execute("PRAGMA table_info(tasks)").fetchall()
    return any(column["name"] == "project_id" for column in columns)


def _current_timestamp() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")


def _ensure_default_project(connection) -> None:
    now = _current_timestamp()
    connection.execute(
        """
        INSERT INTO projects (
          id,
          name,
          repo_path,
          description,
          default_branch,
          created_at,
          updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (
            DEFAULT_PROJECT_ID,
            DEFAULT_PROJECT_NAME,
            str(Path.cwd()),
            DEFAULT_PROJECT_DESCRIPTION,
            DEFAULT_PROJECT_BRANCH,
            now,
            now,
        ),
    )


def _migrate_tasks_project_id(connection) -> None:
    if not _tasks_has_project_id(connection):
        connection.execute("ALTER TABLE tasks ADD COLUMN project_id TEXT")

    _ensure_default_project(connection)
    connection.execute(
        "UPDATE tasks SET project_id = ? WHERE project_id IS NULL",
        (DEFAULT_PROJECT_ID,),
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_tasks_project_id ON tasks(project_id)")
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_tasks_project_status
          ON tasks(project_id, status, created_at)
        """
    )


def init_db(sqlite_path: str | None = None) -> None:
    with open_connection(sqlite_path) as connection:
        connection.executescript(SCHEMA_SQL)
        _migrate_tasks_project_id(connection)

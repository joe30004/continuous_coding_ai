from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def resolve_app_path(value: str) -> str:
    if value == ":memory:":
        return value
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return str(path.resolve())


class Settings(BaseSettings):
    sqlite_path: str = "./task_manager.db"
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    temporal_task_queue: str = "task-manager"
    temporal_agent_task_queue: str = "task-manager-agent"
    temporal_worker_mode: str = "all"
    worker_heartbeat_interval_seconds: float = 5.0
    worker_heartbeat_stale_after_seconds: float = 15.0
    worker_reconcile_interval_seconds: float = 30.0
    worker_runtime_component_name: str = "temporal-worker"
    verify_command: str = "python -m pytest"
    verify_timeout_seconds: float = 600.0
    claude_model: str = "claude-opus-4-8"
    claude_max_tokens: int = 64000
    claude_effort: str = "high"
    task_graph_runner_mode: str = "real"
    task_graph_simulated_delay_seconds: float = 0.0
    task_graph_simulated_status: str = "SUCCEEDED"
    task_graph_simulated_failed_task_ids: str = ""
    agent_backend_profiles_path: str = "./agent_backend_profiles.yaml"
    runtime_limits_path: str = "./runtime_limits.yaml"
    human_gate_policy_config_path: str = "./human_gate_policy.yaml"
    diagnostics_enabled: bool = True
    diagnostics_log_dir: str = "./.claude/run-logs"
    diagnostics_log_level: str = "INFO"
    diagnostics_log_max_bytes: int = 5_000_000
    diagnostics_log_backup_count: int = 3
    diagnostics_failure_tail_chars: int = 4000
    api_auth_enabled: bool = False
    api_dev_token: str = ""
    api_bootstrap_admin_user_id: str = "admin"
    api_bootstrap_admin_display_name: str = "API Admin"
    api_bootstrap_admin_email: str = ""
    api_trusted_identity_headers_enabled: bool = False

    @field_validator("sqlite_path", "runtime_limits_path", "human_gate_policy_config_path", "diagnostics_log_dir")
    @classmethod
    def normalize_app_path(cls, value: str) -> str:
        return resolve_app_path(value)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    sqlite_path: str = "./task_manager.db"
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    temporal_task_queue: str = "task-manager"
    worker_heartbeat_interval_seconds: float = 5.0
    worker_heartbeat_stale_after_seconds: float = 15.0
    worker_reconcile_interval_seconds: float = 30.0
    worker_runtime_component_name: str = "temporal-worker"
    verify_command: str = "python -m pytest"
    verify_timeout_seconds: float = 120.0
    claude_model: str = "claude-opus-4-8"
    claude_max_tokens: int = 64000
    claude_effort: str = "high"
    agent_backend_profiles_path: str = "./agent_backend_profiles.yaml"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()

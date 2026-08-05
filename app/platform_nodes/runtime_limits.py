import logging
import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

DEFAULT_AGENT_BACKEND_TIMEOUT_SECONDS = 600
DEFAULT_TASK_GRAPH_ACTIVITY_TIMEOUT_SECONDS = 720
DEFAULT_WORK_ITEM_PLANNING_TOTAL_TIMEOUT_SECONDS = 240
DEFAULT_WORK_ITEM_COMPLEXITY_TIMEOUT_SECONDS = 45
DEFAULT_WORK_ITEM_PLAN_GENERATOR_TIMEOUT_SECONDS = 150
DEFAULT_WORK_ITEM_REPAIR_TIMEOUT_SECONDS = 45
DEFAULT_WORK_ITEM_TERMINATE_GRACE_SECONDS = 5
DEFAULT_WORK_ITEM_KILL_GRACE_SECONDS = 5
DEFAULT_WORK_ITEM_PIPE_DRAIN_GRACE_SECONDS = 3
DEFAULT_WORK_ITEM_MAX_INVALID_OUTPUT_REPAIRS = 1
MIN_RUNTIME_LIMIT_SECONDS = 1
MAX_RUNTIME_LIMIT_SECONDS = 3600
DEFAULT_MAX_RUNNING_TASKS_PER_PROJECT = 3
DEFAULT_MAX_RUNNING_TASKS_PER_WORK_ITEM = 2
DEFAULT_MAX_CODE_TASKS_PER_PROJECT = 1
DEFAULT_MAX_DOC_TEST_TASKS_PER_PROJECT = 2
DEFAULT_TASK_AUTO_EXECUTION_ENABLED = True
DEFAULT_TASK_AUTO_EXECUTION_SCOPE = "materialized_work_items"
DEFAULT_RESOURCE_LOCK_TTL_SECONDS = 1800
DEFAULT_RESOURCE_LOCK_HEARTBEAT_INTERVAL_SECONDS = 60
DEFAULT_RESOURCE_LOCK_RECLAIM_BATCH_SIZE = 200
DEFAULT_HUMAN_GATE_LOCK_STRATEGY = "hold"
EXCLUSIVE_CAPABILITY_LOCKS = (
    "dependencies",
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
)
DEFAULT_MODULE_LOCK_ROOTS = ("app",)
DEFAULT_EXACT_PATH_LOCKS = (
    "pyproject.toml",
    "poetry.lock",
    "requirements.txt",
    "requirements-dev.txt",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "alembic.ini",
    ".github/workflows/**",
    ".gitlab-ci.yml",
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
)
_MAX_RUNTIME_LIMITS_BYTES = 16 * 1024
CapabilityLockName = Literal[
    "dependencies",
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
]

DEFAULT_RUNTIME_LIMITS_YAML = f"""version: 1
agent_backend_timeout_seconds: {DEFAULT_AGENT_BACKEND_TIMEOUT_SECONDS}
task_graph_activity_timeout_seconds: {DEFAULT_TASK_GRAPH_ACTIVITY_TIMEOUT_SECONDS}
work_item_planning:
  total_timeout_seconds: {DEFAULT_WORK_ITEM_PLANNING_TOTAL_TIMEOUT_SECONDS}
  complexity_judge_timeout_seconds: {DEFAULT_WORK_ITEM_COMPLEXITY_TIMEOUT_SECONDS}
  plan_generator_timeout_seconds: {DEFAULT_WORK_ITEM_PLAN_GENERATOR_TIMEOUT_SECONDS}
  invalid_output_repair_timeout_seconds: {DEFAULT_WORK_ITEM_REPAIR_TIMEOUT_SECONDS}
  terminate_grace_seconds: {DEFAULT_WORK_ITEM_TERMINATE_GRACE_SECONDS}
  kill_grace_seconds: {DEFAULT_WORK_ITEM_KILL_GRACE_SECONDS}
  pipe_drain_grace_seconds: {DEFAULT_WORK_ITEM_PIPE_DRAIN_GRACE_SECONDS}
  max_invalid_output_repairs: {DEFAULT_WORK_ITEM_MAX_INVALID_OUTPUT_REPAIRS}
task_execution:
  concurrency:
    max_running_tasks_per_project: {DEFAULT_MAX_RUNNING_TASKS_PER_PROJECT}
    max_running_tasks_per_work_item: {DEFAULT_MAX_RUNNING_TASKS_PER_WORK_ITEM}
    max_code_tasks_per_project: {DEFAULT_MAX_CODE_TASKS_PER_PROJECT}
    max_doc_test_tasks_per_project: {DEFAULT_MAX_DOC_TEST_TASKS_PER_PROJECT}
  auto_execution:
    enabled: {str(DEFAULT_TASK_AUTO_EXECUTION_ENABLED).lower()}
    scope: {DEFAULT_TASK_AUTO_EXECUTION_SCOPE}
code_task_isolation:
  concurrency:
    max_code_tasks_per_project: {DEFAULT_MAX_CODE_TASKS_PER_PROJECT}
    max_doc_test_tasks_per_project: {DEFAULT_MAX_DOC_TEST_TASKS_PER_PROJECT}
  locks:
    exclusive_capabilities:
{chr(10).join(f'      - {capability}' for capability in EXCLUSIVE_CAPABILITY_LOCKS)}
    path_module_locks_enabled: true
    path_case_sensitive: false
    max_predicted_paths: 20
    module_lock_roots:
{chr(10).join(f'      - {root}' for root in DEFAULT_MODULE_LOCK_ROOTS)}
    exact_path_locks:
{chr(10).join(f'      - {path}' for path in DEFAULT_EXACT_PATH_LOCKS)}
    resource_lock_ttl_seconds: {DEFAULT_RESOURCE_LOCK_TTL_SECONDS}
    resource_lock_heartbeat_interval_seconds: {DEFAULT_RESOURCE_LOCK_HEARTBEAT_INTERVAL_SECONDS}
    resource_lock_reclaim_batch_size: {DEFAULT_RESOURCE_LOCK_RECLAIM_BATCH_SIZE}
    human_gate_lock_strategy: {DEFAULT_HUMAN_GATE_LOCK_STRATEGY}
"""


class CodeTaskIsolationConcurrencyConfig(BaseModel):
    max_code_tasks_per_project: int = Field(default=DEFAULT_MAX_CODE_TASKS_PER_PROJECT, ge=1, le=20)
    max_doc_test_tasks_per_project: int = Field(
        default=DEFAULT_MAX_DOC_TEST_TASKS_PER_PROJECT,
        ge=1,
        le=50,
    )

    model_config = ConfigDict(extra="forbid")


class TaskExecutionConcurrencyConfig(BaseModel):
    max_running_tasks_per_project: int = Field(
        default=DEFAULT_MAX_RUNNING_TASKS_PER_PROJECT,
        ge=1,
        le=100,
    )
    max_running_tasks_per_work_item: int = Field(
        default=DEFAULT_MAX_RUNNING_TASKS_PER_WORK_ITEM,
        ge=1,
        le=100,
    )
    max_code_tasks_per_project: int = Field(default=DEFAULT_MAX_CODE_TASKS_PER_PROJECT, ge=1, le=20)
    max_doc_test_tasks_per_project: int = Field(
        default=DEFAULT_MAX_DOC_TEST_TASKS_PER_PROJECT,
        ge=1,
        le=50,
    )

    model_config = ConfigDict(extra="forbid")


class TaskExecutionAutoExecutionConfig(BaseModel):
    enabled: bool = DEFAULT_TASK_AUTO_EXECUTION_ENABLED
    scope: Literal["materialized_work_items"] = DEFAULT_TASK_AUTO_EXECUTION_SCOPE

    model_config = ConfigDict(extra="forbid")


class TaskExecutionConfig(BaseModel):
    concurrency: TaskExecutionConcurrencyConfig = Field(
        default_factory=TaskExecutionConcurrencyConfig
    )
    auto_execution: TaskExecutionAutoExecutionConfig = Field(
        default_factory=TaskExecutionAutoExecutionConfig
    )

    model_config = ConfigDict(extra="forbid")


class CodeTaskIsolationLocksConfig(BaseModel):
    exclusive_capabilities: list[CapabilityLockName] = Field(
        default_factory=lambda: list(EXCLUSIVE_CAPABILITY_LOCKS)
    )
    path_module_locks_enabled: bool = True
    path_case_sensitive: bool = False
    max_predicted_paths: int = Field(default=20, ge=0, le=100)
    module_lock_roots: list[str] = Field(default_factory=lambda: list(DEFAULT_MODULE_LOCK_ROOTS))
    exact_path_locks: list[str] = Field(default_factory=lambda: list(DEFAULT_EXACT_PATH_LOCKS))
    resource_lock_ttl_seconds: int = Field(default=DEFAULT_RESOURCE_LOCK_TTL_SECONDS, ge=60, le=86400)
    resource_lock_heartbeat_interval_seconds: int = Field(
        default=DEFAULT_RESOURCE_LOCK_HEARTBEAT_INTERVAL_SECONDS,
        ge=10,
        le=3600,
    )
    resource_lock_reclaim_batch_size: int = Field(
        default=DEFAULT_RESOURCE_LOCK_RECLAIM_BATCH_SIZE,
        ge=1,
        le=1000,
    )
    human_gate_lock_strategy: Literal["hold"] = DEFAULT_HUMAN_GATE_LOCK_STRATEGY

    model_config = ConfigDict(extra="forbid")


class CodeTaskIsolationConfig(BaseModel):
    concurrency: CodeTaskIsolationConcurrencyConfig = Field(
        default_factory=CodeTaskIsolationConcurrencyConfig
    )
    locks: CodeTaskIsolationLocksConfig = Field(default_factory=CodeTaskIsolationLocksConfig)

    model_config = ConfigDict(extra="forbid")


class WorkItemPlanningRuntimeLimits(BaseModel):
    total_timeout_seconds: float = Field(
        default=DEFAULT_WORK_ITEM_PLANNING_TOTAL_TIMEOUT_SECONDS, gt=0, le=3600
    )
    complexity_judge_timeout_seconds: float = Field(
        default=DEFAULT_WORK_ITEM_COMPLEXITY_TIMEOUT_SECONDS, gt=0, le=3600
    )
    plan_generator_timeout_seconds: float = Field(
        default=DEFAULT_WORK_ITEM_PLAN_GENERATOR_TIMEOUT_SECONDS, gt=0, le=3600
    )
    invalid_output_repair_timeout_seconds: float = Field(
        default=DEFAULT_WORK_ITEM_REPAIR_TIMEOUT_SECONDS, gt=0, le=3600
    )
    terminate_grace_seconds: float = Field(
        default=DEFAULT_WORK_ITEM_TERMINATE_GRACE_SECONDS, ge=0, le=300
    )
    kill_grace_seconds: float = Field(
        default=DEFAULT_WORK_ITEM_KILL_GRACE_SECONDS, ge=0, le=300
    )
    pipe_drain_grace_seconds: float = Field(
        default=DEFAULT_WORK_ITEM_PIPE_DRAIN_GRACE_SECONDS, ge=0, le=300
    )
    max_invalid_output_repairs: int = Field(
        default=DEFAULT_WORK_ITEM_MAX_INVALID_OUTPUT_REPAIRS, ge=0, le=10
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _validate_role_timeouts(self) -> "WorkItemPlanningRuntimeLimits":
        for name in (
            "complexity_judge_timeout_seconds",
            "plan_generator_timeout_seconds",
            "invalid_output_repair_timeout_seconds",
        ):
            if getattr(self, name) > self.total_timeout_seconds:
                raise ValueError(f"{name} must not exceed total_timeout_seconds")
        return self


class RuntimeLimitsConfig(BaseModel):
    version: Literal[1] = 1
    agent_backend_timeout_seconds: int = Field(
        default=DEFAULT_AGENT_BACKEND_TIMEOUT_SECONDS,
        ge=MIN_RUNTIME_LIMIT_SECONDS,
        le=MAX_RUNTIME_LIMIT_SECONDS,
    )
    task_graph_activity_timeout_seconds: int = Field(
        default=DEFAULT_TASK_GRAPH_ACTIVITY_TIMEOUT_SECONDS,
        ge=MIN_RUNTIME_LIMIT_SECONDS,
        le=MAX_RUNTIME_LIMIT_SECONDS,
    )
    task_execution: TaskExecutionConfig = Field(default_factory=TaskExecutionConfig)
    work_item_planning: WorkItemPlanningRuntimeLimits = Field(
        default_factory=WorkItemPlanningRuntimeLimits
    )
    code_task_isolation: CodeTaskIsolationConfig = Field(default_factory=CodeTaskIsolationConfig)

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _apply_legacy_code_task_isolation_defaults(cls, data: object) -> object:
        if not isinstance(data, dict) or "task_execution" in data:
            return data
        legacy_concurrency = (
            data.get("code_task_isolation", {}).get("concurrency", {})
            if isinstance(data.get("code_task_isolation"), dict)
            else {}
        )
        if not isinstance(legacy_concurrency, dict):
            return data
        task_execution = {
            "concurrency": {
                "max_running_tasks_per_project": DEFAULT_MAX_RUNNING_TASKS_PER_PROJECT,
                "max_running_tasks_per_work_item": DEFAULT_MAX_RUNNING_TASKS_PER_WORK_ITEM,
                "max_code_tasks_per_project": legacy_concurrency.get(
                    "max_code_tasks_per_project",
                    DEFAULT_MAX_CODE_TASKS_PER_PROJECT,
                ),
                "max_doc_test_tasks_per_project": legacy_concurrency.get(
                    "max_doc_test_tasks_per_project",
                    DEFAULT_MAX_DOC_TEST_TASKS_PER_PROJECT,
                ),
            },
            "auto_execution": {
                "enabled": DEFAULT_TASK_AUTO_EXECUTION_ENABLED,
                "scope": DEFAULT_TASK_AUTO_EXECUTION_SCOPE,
            },
        }
        return {**data, "task_execution": task_execution}


def runtime_limits_path(settings: Settings | None = None) -> Path:
    active_settings = settings or get_settings()
    return Path(active_settings.runtime_limits_path)


def resolve_task_execution_concurrency(
    runtime_limits: RuntimeLimitsConfig,
) -> TaskExecutionConcurrencyConfig:
    return runtime_limits.task_execution.concurrency


def allows_materialized_work_item_auto_execution(
    runtime_limits: RuntimeLimitsConfig,
) -> bool:
    auto_execution = runtime_limits.task_execution.auto_execution
    return auto_execution.enabled and auto_execution.scope == "materialized_work_items"


def default_runtime_limits_yaml() -> str:
    return DEFAULT_RUNTIME_LIMITS_YAML


def default_runtime_limits() -> RuntimeLimitsConfig:
    return RuntimeLimitsConfig()


def parse_runtime_limits_yaml(yaml_text: str) -> RuntimeLimitsConfig:
    if len(yaml_text.encode("utf-8")) > _MAX_RUNTIME_LIMITS_BYTES:
        raise ValueError("Runtime limits config exceeds 16 KiB")
    try:
        raw = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid runtime limits YAML: {exc}") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Runtime limits YAML must contain an object")
    try:
        return RuntimeLimitsConfig.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc


def load_runtime_limits(path: str | Path | None = None) -> RuntimeLimitsConfig:
    config_path = Path(path) if path is not None else runtime_limits_path()
    if not config_path.exists():
        raise FileNotFoundError(f"Runtime limits config file not found: {config_path}")
    return parse_runtime_limits_yaml(config_path.read_text(encoding="utf-8"))


def read_runtime_limits_text(settings: Settings | None = None) -> tuple[Path, bool, str]:
    config_path = runtime_limits_path(settings)
    if not config_path.exists():
        return config_path, False, default_runtime_limits_yaml()
    return config_path, True, config_path.read_text(encoding="utf-8")


def validate_runtime_limits_yaml(
    yaml_text: str,
) -> tuple[RuntimeLimitsConfig | None, list[str]]:
    try:
        return parse_runtime_limits_yaml(yaml_text), []
    except Exception as exc:
        return None, [str(exc)]


def runtime_limits_to_yaml(config: RuntimeLimitsConfig) -> str:
    data = config.model_dump(mode="json")
    return yaml.safe_dump(data, sort_keys=False)


def write_runtime_limits(
    config: RuntimeLimitsConfig | dict,
    settings: Settings | None = None,
) -> RuntimeLimitsConfig:
    limits = config if isinstance(config, RuntimeLimitsConfig) else RuntimeLimitsConfig.model_validate(config)
    config_path = runtime_limits_path(settings)
    parent = config_path.parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True)
    temp_path = config_path.with_name(f".{config_path.name}.tmp")
    temp_path.write_text(runtime_limits_to_yaml(limits), encoding="utf-8")
    os.replace(temp_path, config_path)
    return limits


def resolve_runtime_limits(settings: Settings | None = None) -> RuntimeLimitsConfig:
    config_path = runtime_limits_path(settings)
    try:
        return load_runtime_limits(config_path)
    except FileNotFoundError:
        return default_runtime_limits()
    except Exception as exc:
        logger.warning("Invalid runtime limits config at %s; using defaults: %s", config_path, exc)
        return default_runtime_limits()

import logging
import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

PlanningHumanGateMode = Literal["always_skip", "policy_based", "always_require"]
DEFAULT_PLANNING_HUMAN_GATE_MODE: PlanningHumanGateMode = "policy_based"
_MAX_HUMAN_GATE_POLICY_CONFIG_BYTES = 16 * 1024

DEFAULT_HUMAN_GATE_POLICY_CONFIG_YAML = f"""version: 1
work_item_planning:
  human_gate_mode: {DEFAULT_PLANNING_HUMAN_GATE_MODE}
"""


class WorkItemPlanningHumanGateConfig(BaseModel):
    human_gate_mode: PlanningHumanGateMode = DEFAULT_PLANNING_HUMAN_GATE_MODE

    model_config = ConfigDict(extra="forbid")


class HumanGatePolicyConfig(BaseModel):
    version: Literal[1] = 1
    work_item_planning: WorkItemPlanningHumanGateConfig = Field(
        default_factory=WorkItemPlanningHumanGateConfig
    )

    model_config = ConfigDict(extra="forbid")


def human_gate_policy_config_path(settings: Settings | None = None) -> Path:
    active_settings = settings or get_settings()
    return Path(active_settings.human_gate_policy_config_path)


def default_human_gate_policy_config_yaml() -> str:
    return DEFAULT_HUMAN_GATE_POLICY_CONFIG_YAML


def default_human_gate_policy_config() -> HumanGatePolicyConfig:
    return HumanGatePolicyConfig()


def parse_human_gate_policy_config_yaml(yaml_text: str) -> HumanGatePolicyConfig:
    if len(yaml_text.encode("utf-8")) > _MAX_HUMAN_GATE_POLICY_CONFIG_BYTES:
        raise ValueError("Human Gate policy config exceeds 16 KiB")
    try:
        raw = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid Human Gate policy YAML: {exc}") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Human Gate policy YAML must contain an object")
    try:
        return HumanGatePolicyConfig.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc


def load_human_gate_policy_config(path: str | Path | None = None) -> HumanGatePolicyConfig:
    config_path = Path(path) if path is not None else human_gate_policy_config_path()
    if not config_path.exists():
        raise FileNotFoundError(f"Human Gate policy config file not found: {config_path}")
    return parse_human_gate_policy_config_yaml(config_path.read_text(encoding="utf-8"))


def read_human_gate_policy_config_text(settings: Settings | None = None) -> tuple[Path, bool, str]:
    config_path = human_gate_policy_config_path(settings)
    if not config_path.exists():
        return config_path, False, default_human_gate_policy_config_yaml()
    return config_path, True, config_path.read_text(encoding="utf-8")


def validate_human_gate_policy_config_yaml(
    yaml_text: str,
) -> tuple[HumanGatePolicyConfig | None, list[str]]:
    try:
        return parse_human_gate_policy_config_yaml(yaml_text), []
    except Exception as exc:
        return None, [str(exc)]


def human_gate_policy_config_to_yaml(config: HumanGatePolicyConfig) -> str:
    data = config.model_dump(mode="json")
    return yaml.safe_dump(data, sort_keys=False)


def write_human_gate_policy_config(
    config: HumanGatePolicyConfig | dict,
    settings: Settings | None = None,
) -> HumanGatePolicyConfig:
    policy_config = config if isinstance(config, HumanGatePolicyConfig) else HumanGatePolicyConfig.model_validate(config)
    config_path = human_gate_policy_config_path(settings)
    parent = config_path.parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True)
    temp_path = config_path.with_name(f".{config_path.name}.tmp")
    temp_path.write_text(human_gate_policy_config_to_yaml(policy_config), encoding="utf-8")
    os.replace(temp_path, config_path)
    return policy_config


def resolve_human_gate_policy_config(settings: Settings | None = None) -> HumanGatePolicyConfig:
    config_path = human_gate_policy_config_path(settings)
    try:
        return load_human_gate_policy_config(config_path)
    except FileNotFoundError:
        return default_human_gate_policy_config()
    except Exception as exc:
        logger.warning("Invalid Human Gate policy config at %s; using defaults: %s", config_path, exc)
        return default_human_gate_policy_config()

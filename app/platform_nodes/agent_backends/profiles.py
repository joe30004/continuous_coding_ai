import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.config import Settings, get_settings
from app.platform_nodes.agent_backends.base import AgentBackendError
from app.platform_nodes.agent_backends.config import LocalCliBackendConfig

DEFAULT_LOCAL_CLI_PROFILE = "claude_code"
DEFAULT_PATCH_LOCAL_CLI_PROFILE = "claude_patch"
DEFAULT_LOCAL_CLI_COMMAND = [
    "claude",
    "-p",
    "--input-format",
    "text",
    "--output-format",
    "json",
    "--permission-mode",
    "plan",
]
DEFAULT_PATCH_LOCAL_CLI_COMMAND = [
    "claude",
    "-p",
    "--input-format",
    "text",
    "--output-format",
    "text",
]
DEFAULT_LOCAL_CLI_TIMEOUT_SECONDS = 600
_MAX_PROFILE_CONFIG_BYTES = 64 * 1024
_PROFILE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

DEFAULT_BACKEND_PROFILES_YAML = """version: 1
profiles:
  claude_code:
    type: local_cli
    description: Claude Code CLI in print mode with JSON result output
    command:
      - claude
      - -p
      - --input-format
      - text
      - --output-format
      - json
      - --permission-mode
      - plan

  claude_patch:
    type: local_cli
    description: Claude Code CLI in print mode for unified diff patch generation
    command:
      - claude
      - -p
      - --input-format
      - text
      - --output-format
      - text

  codex:
    type: local_cli
    description: Codex CLI profile
    command:
      - codex
      - exec
    timeout_seconds: 600
"""


class LocalCliProfileConfig(BaseModel):
    type: Literal["local_cli"] = "local_cli"
    description: str | None = None
    command: list[str] = Field(min_length=1)
    timeout_seconds: int | None = Field(default=None, ge=1, le=3600)

    model_config = ConfigDict(extra="forbid")


class BackendProfilesConfig(BaseModel):
    version: Literal[1] = 1
    profiles: dict[str, LocalCliProfileConfig] = Field(default_factory=dict)

    @field_validator("profiles")
    @classmethod
    def validate_profile_names(
        cls, value: dict[str, LocalCliProfileConfig]
    ) -> dict[str, LocalCliProfileConfig]:
        invalid_names = sorted(name for name in value if not _PROFILE_NAME_PATTERN.fullmatch(name))
        if invalid_names:
            raise ValueError(
                "Profile names must match ^[A-Za-z0-9_.-]{1,64}$: "
                + ", ".join(invalid_names)
            )
        return value

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class ResolvedLocalCliBackend:
    profile: str | None
    command: list[str]
    timeout_seconds: int


def profile_config_path(settings: Settings | None = None) -> Path:
    active_settings = settings or get_settings()
    return Path(active_settings.agent_backend_profiles_path)


def default_backend_profiles_yaml() -> str:
    return DEFAULT_BACKEND_PROFILES_YAML


def builtin_backend_profiles() -> BackendProfilesConfig:
    return parse_backend_profiles_yaml(DEFAULT_BACKEND_PROFILES_YAML)


def load_backend_profiles(path: str | Path | None = None) -> BackendProfilesConfig:
    config_path = Path(path) if path is not None else profile_config_path()
    if not config_path.exists():
        raise FileNotFoundError(f"Local CLI backend profile file not found: {config_path}")
    yaml_text = config_path.read_text(encoding="utf-8")
    return parse_backend_profiles_yaml(yaml_text)


def parse_backend_profiles_yaml(yaml_text: str) -> BackendProfilesConfig:
    if len(yaml_text.encode("utf-8")) > _MAX_PROFILE_CONFIG_BYTES:
        raise ValueError("Backend profile config exceeds 64 KiB")
    try:
        raw = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid backend profiles YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("Backend profiles YAML must contain an object")
    try:
        return BackendProfilesConfig.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc


def summarize_backend_profiles(config: BackendProfilesConfig) -> dict[str, dict[str, Any]]:
    return {
        name: profile.model_dump(mode="json") for name, profile in sorted(config.profiles.items())
    }


def validate_backend_profiles_yaml(
    yaml_text: str,
) -> tuple[BackendProfilesConfig | None, list[str]]:
    try:
        return parse_backend_profiles_yaml(yaml_text), []
    except Exception as exc:
        return None, [str(exc)]


def read_backend_profiles_text(settings: Settings | None = None) -> tuple[Path, bool, str]:
    config_path = profile_config_path(settings)
    if not config_path.exists():
        return config_path, False, default_backend_profiles_yaml()
    return config_path, True, config_path.read_text(encoding="utf-8")


def write_backend_profiles_text(
    yaml_text: str,
    settings: Settings | None = None,
) -> BackendProfilesConfig:
    config = parse_backend_profiles_yaml(yaml_text)
    config_path = profile_config_path(settings)
    parent = config_path.parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True)
    temp_path = config_path.with_name(f".{config_path.name}.tmp")
    temp_path.write_text(yaml_text, encoding="utf-8")
    os.replace(temp_path, config_path)
    return config


def _merged_backend_profiles(settings: Settings | None = None) -> BackendProfilesConfig:
    builtin_profiles = builtin_backend_profiles()
    config_path = profile_config_path(settings)
    try:
        file_profiles = load_backend_profiles(config_path)
    except FileNotFoundError:
        return builtin_profiles

    merged_profiles = {**builtin_profiles.profiles, **file_profiles.profiles}
    return BackendProfilesConfig(version=1, profiles=merged_profiles)


def resolve_local_cli_backend_config(
    config: LocalCliBackendConfig,
    *,
    settings: Settings | None = None,
    default_timeout_seconds: int | None = None,
) -> ResolvedLocalCliBackend:
    command = config.command
    timeout_seconds = config.timeout_seconds
    profile_name = config.profile

    if profile_name:
        try:
            profiles = _merged_backend_profiles(settings)
        except Exception as exc:
            raise AgentBackendError(f"Invalid local CLI backend profiles config: {exc}") from exc
        try:
            profile = profiles.profiles[profile_name]
        except KeyError as exc:
            raise AgentBackendError(f"Local CLI backend profile not found: {profile_name}") from exc
        if command is None:
            command = list(profile.command)
        if timeout_seconds is None:
            timeout_seconds = profile.timeout_seconds

    return ResolvedLocalCliBackend(
        profile=profile_name,
        command=list(command or DEFAULT_LOCAL_CLI_COMMAND),
        timeout_seconds=(
            timeout_seconds
            or default_timeout_seconds
            or DEFAULT_LOCAL_CLI_TIMEOUT_SECONDS
        ),
    )

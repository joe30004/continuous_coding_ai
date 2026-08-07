import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ClaudeCliTimeoutPolicy:
    execution_timeout_seconds: float
    terminate_grace_seconds: float = 5.0
    kill_grace_seconds: float = 5.0
    pipe_drain_grace_seconds: float = 3.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.execution_timeout_seconds) or self.execution_timeout_seconds <= 0:
            raise ValueError("execution_timeout_seconds must be finite and greater than zero")
        for name in (
            "terminate_grace_seconds",
            "kill_grace_seconds",
            "pipe_drain_grace_seconds",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")


@dataclass(frozen=True)
class ClaudeCliAgentConfig:
    command: tuple[str, ...] = (
        "claude",
        "-p",
        "--input-format",
        "text",
        "--output-format",
        "json",
    )
    working_directory_mode: str = "temporary"
    timeout_seconds: int = 300
    max_retries: int = 1
    run_root: Path | None = None
    trace_retention: str = "redacted"
    terminate_grace_seconds: float = 5.0
    kill_grace_seconds: float = 5.0
    pipe_drain_grace_seconds: float = 3.0
    complexity_timeout_seconds: float | None = None
    plan_generator_timeout_seconds: float | None = None
    invalid_output_repair_timeout_seconds: float | None = None
    max_invalid_output_repairs: int | None = None
    project_root: Path | str | None = None
    workspace_root: Path | None = None  # Parent directory for disposable planning worktrees.

    def __post_init__(self) -> None:
        if self.working_directory_mode not in {"temporary", "project_aware", "isolated_snapshot"}:
            raise ValueError("working_directory_mode must be temporary, project_aware, or isolated_snapshot")
        if self.working_directory_mode != "temporary" and self.project_root is None:
            raise ValueError("project_root is required for project-aware planning")
        ClaudeCliTimeoutPolicy(
            execution_timeout_seconds=float(self.timeout_seconds),
            terminate_grace_seconds=self.terminate_grace_seconds,
            kill_grace_seconds=self.kill_grace_seconds,
            pipe_drain_grace_seconds=self.pipe_drain_grace_seconds,
        )
        for name in (
            "complexity_timeout_seconds",
            "plan_generator_timeout_seconds",
            "invalid_output_repair_timeout_seconds",
        ):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be finite and greater than zero")
        if self.max_invalid_output_repairs is not None and not 0 <= self.max_invalid_output_repairs <= 10:
            raise ValueError("max_invalid_output_repairs must be between zero and ten")

    def timeout_for_role(self, role: str) -> float:
        if role == "complexity_judge" and self.complexity_timeout_seconds is not None:
            return self.complexity_timeout_seconds
        if role == "plan_generator" and self.plan_generator_timeout_seconds is not None:
            return self.plan_generator_timeout_seconds
        return float(self.timeout_seconds)

    def repair_timeout(self) -> float:
        value = self.invalid_output_repair_timeout_seconds
        return float(self.timeout_seconds if value is None else value)

    def invalid_output_repairs(self) -> int:
        return self.max_retries if self.max_invalid_output_repairs is None else self.max_invalid_output_repairs

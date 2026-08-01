from dataclasses import dataclass
from pathlib import Path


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

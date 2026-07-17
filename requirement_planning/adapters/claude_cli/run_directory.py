import json
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ClaudeCliRunDirectory:
    run_id: str
    path: Path

    def write_json(self, name: str, payload: Any) -> None:
        (self.path / name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def write_text(self, name: str, content: str) -> None:
        (self.path / name).write_text(content, encoding="utf-8")

    def append_trace(self, line: str) -> None:
        with (self.path / "trace.log").open("a", encoding="utf-8") as handle:
            handle.write(line.rstrip() + "\n")


def create_run_directory(run_root: Path | None = None) -> ClaudeCliRunDirectory:
    root = run_root or Path(tempfile.gettempdir()) / "requirement-planning-runs"
    run_id = uuid.uuid4().hex
    path = root / run_id
    path.mkdir(parents=True, exist_ok=False)
    return ClaudeCliRunDirectory(run_id=run_id, path=path)


PLANNING_POLICY_TEXT = """# Planning Policy

- XS/S requirements use rule-only planning.
- M requirements may use requirement analysis and plan generation agents.
- L/XL requirements may use analysis, complexity judging, plan generation, and plan review agents.
- XL plans require human review.
- The final orchestrator, not the agent, decides authoritative complexity and validates the plan.
"""

COMPLEXITY_MODEL_TEXT = """# Complexity Model

Dimension scores are integers from 0 to 3 for these keys: clarity, moduleImpact, scopeSize, stateRisk, dependency, verification, deliverySpan.
Sizes are XS, S, M, L, and XL. Use conservative sizing when risk or uncertainty is high.
"""

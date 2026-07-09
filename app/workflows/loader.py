from pathlib import Path
from typing import Any

import yaml

from app.workflows.models import WorkflowDefinition

DEFAULT_WORKFLOW_PATH = Path(__file__).parent / "defaults" / "default_builtin_v1.yaml"


def load_workflow_yaml(path: str | Path = DEFAULT_WORKFLOW_PATH) -> WorkflowDefinition:
    workflow_path = Path(path)
    raw = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Workflow YAML must contain an object: {workflow_path}")
    return WorkflowDefinition.model_validate(raw)


def load_default_workflow() -> WorkflowDefinition:
    return load_workflow_yaml(DEFAULT_WORKFLOW_PATH)


def workflow_identity(workflow: WorkflowDefinition) -> dict[str, Any]:
    return {
        "workflow_id": workflow.metadata.id,
        "workflow_version": workflow.metadata.version,
    }

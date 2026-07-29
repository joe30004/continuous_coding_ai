import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from app.workflows.models import WorkflowDefinition

DEFAULT_WORKFLOW_PATH = Path(__file__).parent / "defaults" / "default_builtin_v1.yaml"
DEFAULT_WORKFLOW_DIR = Path(__file__).parent / "defaults"
BUILTIN_WORKFLOW_PATHS = (
    DEFAULT_WORKFLOW_PATH,
    DEFAULT_WORKFLOW_DIR / "static_file_generation_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "agent_implement_preview_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "code_quality_check_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "ci_test_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "agent_implement_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "pr_review_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "release_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "security_scan_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "dependency_update_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "deploy_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "infra_plan_apply_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "issue_triage_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "docs_publish_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "scheduled_maintenance_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "one_sentence_to_product_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "requirement_breakdown_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "requirement_analysis_with_human_gate_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "requirement_analysis_delivery_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "implementation_planning_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "agent_implementation_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "development_implementation_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "real_agent_execution_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "integration_merge_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "verification_autofix_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "diff_review_with_human_gate_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "pr_delivery_v1.yaml",
    DEFAULT_WORKFLOW_DIR / "delivery_report_v1.yaml",
)


def load_workflow_yaml(path: str | Path = DEFAULT_WORKFLOW_PATH) -> WorkflowDefinition:
    workflow_path = Path(path)
    raw = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Workflow YAML must contain an object: {workflow_path}")
    return WorkflowDefinition.model_validate(raw)


def load_workflow_yaml_text(yaml_text: str) -> WorkflowDefinition:
    raw = yaml.safe_load(yaml_text)
    if not isinstance(raw, dict):
        raise ValueError("Workflow YAML must contain an object")
    return WorkflowDefinition.model_validate(raw)


def load_default_workflow() -> WorkflowDefinition:
    return load_workflow_yaml(DEFAULT_WORKFLOW_PATH)


def workflow_normalized_json(workflow: WorkflowDefinition) -> str:
    normalized = workflow.model_dump(by_alias=True, mode="json")
    metadata = normalized.get("metadata")
    if isinstance(metadata, dict):
        metadata.pop("category", None)
        metadata.pop("pinned", None)
    spec = normalized.get("spec")
    if isinstance(spec, dict):
        if spec.get("defaults") == {"agent_backend": None}:
            spec.pop("defaults", None)
        if spec.get("isolation") is None:
            spec.pop("isolation", None)
    return json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def workflow_sha256(workflow: WorkflowDefinition) -> str:
    digest = hashlib.sha256(workflow_normalized_json(workflow).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def workflow_identity(workflow: WorkflowDefinition) -> dict[str, Any]:
    return {
        "workflow_id": workflow.metadata.id,
        "workflow_version": str(workflow.metadata.version),
        "workflow_hash": workflow_sha256(workflow),
    }

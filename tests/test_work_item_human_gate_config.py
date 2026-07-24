import pytest

from app.work_item_human_gate_config import (
    HumanGatePolicyConfig,
    parse_human_gate_policy_config_yaml,
    resolve_task_workflow_human_gate_mode,
)


def test_legacy_policy_config_adds_task_workflow_defaults():
    config = parse_human_gate_policy_config_yaml(
        """
version: 1
work_item_planning:
  human_gate_mode: always_skip
"""
    )

    assert config.work_item_planning.human_gate_mode == "always_skip"
    assert config.task_workflow.human_gate_mode == "policy_based"
    assert config.task_workflow.gate_types["requirement_confirmation"] == "always_skip"
    assert config.task_workflow.gate_types["diff_review"] == "always_require"


def test_task_workflow_policy_config_parses_overrides():
    config = parse_human_gate_policy_config_yaml(
        """
version: 1
work_item_planning:
  human_gate_mode: policy_based
task_workflow:
  human_gate_mode: always_skip
  auto_decided_by: test_policy
  auto_decision_reason: Skipped in tests.
  gate_types:
    diff_review: always_skip
"""
    )

    assert config.task_workflow.human_gate_mode == "always_skip"
    assert config.task_workflow.auto_decided_by == "test_policy"
    assert config.task_workflow.auto_decision_reason == "Skipped in tests."
    assert config.task_workflow.gate_types == {"diff_review": "always_skip"}


@pytest.mark.parametrize(
    ("gate_type", "risk_level", "expected"),
    [
        ("requirement_confirmation", "medium", "always_skip"),
        ("diff_review", "medium", "always_require"),
        ("unknown_gate", "high", "always_require"),
        ("unknown_gate", "medium", "always_skip"),
    ],
)
def test_resolve_task_workflow_policy_based_mode(gate_type, risk_level, expected):
    config = HumanGatePolicyConfig()

    assert (
        resolve_task_workflow_human_gate_mode(
            config,
            gate_type=gate_type,
            risk_level=risk_level,
        )
        == expected
    )


@pytest.mark.parametrize("mode", ["always_skip", "always_require"])
def test_resolve_task_workflow_global_mode_wins(mode):
    config = HumanGatePolicyConfig.model_validate(
        {"task_workflow": {"human_gate_mode": mode}}
    )

    assert (
        resolve_task_workflow_human_gate_mode(
            config,
            gate_type="diff_review",
            risk_level="high",
        )
        == mode
    )


def test_invalid_task_workflow_gate_type_mode_fails():
    with pytest.raises(ValueError):
        parse_human_gate_policy_config_yaml(
            """
version: 1
task_workflow:
  gate_types:
    diff_review: sometimes
"""
        )

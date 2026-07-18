import json
import subprocess

import pytest

from requirement_planning.adapters.claude_cli import ClaudeCliAgentConfig, ClaudeCliAgentRuntime
from requirement_planning.adapters.claude_cli.output_parser import parse_claude_cli_output
from requirement_planning.adapters.claude_cli.runner import run_claude_cli
from requirement_planning.agents import (
    PlanningAgentError,
    PlanningAgentInvalidOutputError,
    PlanningAgentTimeoutError,
    PlanningAgentUnavailableError,
)
from requirement_planning.agents.runtime import ProposePlanInput
from requirement_planning.agents.schemas import PLAN_DRAFT_SCHEMA
from requirement_planning.core import (
    PlanningContext,
    RequirementInput,
    build_rule_prediction_bundle,
    default_planning_policy,
)
from requirement_planning.core.complexity_scorer import score_complexity
from requirement_planning.core.rule_analyzer import analyze_requirement


def _plan_payload() -> dict:
    return {
        "requirement_summary": "Add scheduler workflow API planning",
        "decomposition": {
            "strategy": "process_phase",
            "delivery_phases": [],
            "process_phases": [
                {"id": "process-1", "name": "Analysis", "order": 1, "goal": "Analyze"},
                {"id": "process-2", "name": "Design", "order": 2, "goal": "Design"},
                {"id": "process-3", "name": "Implementation", "order": 3, "goal": "Implement"},
                {"id": "process-4", "name": "Verification", "order": 4, "goal": "Verify"},
            ],
            "steps": [
                {
                    "id": "step-1",
                    "title": "Analyze",
                    "description": "Analyze scope.",
                    "order": 1,
                    "expected_output": "Analysis.",
                    "acceptance_criteria": ["Analyzed"],
                    "dependencies": [],
                    "process_phase_id": "process-1",
                }
            ],
        },
        "open_questions": [],
        "risks": [],
        "human_gates": [],
    }


def _propose_input() -> ProposePlanInput:
    requirement = RequirementInput(
        title="Add scheduler workflow API planning",
        description="workflow scheduler api persistence",
    )
    context = PlanningContext()
    policy = default_planning_policy()
    analysis = analyze_requirement(requirement, context)
    complexity = score_complexity(analysis, policy)
    rule_predictions = build_rule_prediction_bundle(requirement, context, analysis, complexity, policy)
    return ProposePlanInput(requirement, context, policy, analysis, complexity, rule_predictions)


def test_runner_uses_shell_false_stdin_and_temporary_cwd(monkeypatch, tmp_path):
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(_plan_payload()), stderr="")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)

    result = run_claude_cli(("claude", "-p"), "PROMPT", tmp_path, 12)

    assert result.returncode == 0
    assert captured["kwargs"]["shell"] is False
    assert captured["kwargs"]["input"] == "PROMPT"
    assert captured["kwargs"]["cwd"] == str(tmp_path)
    assert captured["kwargs"]["encoding"] == "utf-8"
    assert captured["kwargs"]["errors"] == "replace"
    assert captured["kwargs"]["timeout"] == 12


def test_runtime_writes_phase_02_run_directory_files(monkeypatch, tmp_path):
    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(_plan_payload()), stderr="")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runtime = ClaudeCliAgentRuntime(ClaudeCliAgentConfig(run_root=tmp_path))

    plan = runtime.propose_plan(_propose_input())

    run_dirs = list(tmp_path.iterdir())
    assert len(run_dirs) == 1
    names = {path.name for path in run_dirs[0].iterdir()}
    assert {
        "input.json",
        "context.json",
        "planning-policy.md",
        "complexity-model.md",
        "output-schema.json",
        "prompt.md",
        "result.json",
        "trace.log",
    }.issubset(names)
    assert plan.decomposition.steps[0].id == "step-1"
    input_payload = json.loads((run_dirs[0] / "input.json").read_text(encoding="utf-8"))
    assert input_payload["rulePredictions"]["sources"] == ["rule", "context"]
    assert input_payload["rulePredictions"]["affected_areas"]


def test_output_parser_supports_wrapper_and_raw_json():
    raw = json.dumps(_plan_payload())
    wrapped = json.dumps({"result": raw})

    assert parse_claude_cli_output(raw, PLAN_DRAFT_SCHEMA)["requirement_summary"]
    assert parse_claude_cli_output(wrapped, PLAN_DRAFT_SCHEMA)["requirement_summary"]


def test_claude_missing_tries_claude_cmd(monkeypatch, tmp_path):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        if argv[0] == "claude":
            raise FileNotFoundError("missing")
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(_plan_payload()), stderr="")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)

    run_claude_cli(("claude", "-p"), "PROMPT", tmp_path, 12)

    assert calls[0][0] == "claude"
    assert calls[1][0] == "claude.cmd"


def test_timeout_nonzero_empty_and_malformed_json_errors(monkeypatch, tmp_path):
    from requirement_planning.adapters.claude_cli import runner

    def timeout_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=1)

    monkeypatch.setattr(runner.subprocess, "run", timeout_run)
    with pytest.raises(PlanningAgentTimeoutError):
        run_claude_cli(("claude",), "PROMPT", tmp_path, 1)

    def nonzero_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 2, stdout="", stderr="bad")

    monkeypatch.setattr(runner.subprocess, "run", nonzero_run)
    with pytest.raises(PlanningAgentError):
        run_claude_cli(("claude",), "PROMPT", tmp_path, 1)

    def empty_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(runner.subprocess, "run", empty_run)
    with pytest.raises(PlanningAgentInvalidOutputError):
        run_claude_cli(("claude",), "PROMPT", tmp_path, 1)

    with pytest.raises(PlanningAgentInvalidOutputError):
        parse_claude_cli_output("not json", PLAN_DRAFT_SCHEMA)


def test_missing_non_claude_executable_does_not_try_cmd(monkeypatch, tmp_path):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        raise FileNotFoundError("missing")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)

    with pytest.raises(PlanningAgentUnavailableError):
        run_claude_cli(("other",), "PROMPT", tmp_path, 1)
    assert calls == [["other"]]


def test_parse_schema_invalid_triggers_one_repair_retry(monkeypatch, tmp_path):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(kwargs["input"])
        if len(calls) == 1:
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(_plan_payload()), stderr="")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runtime = ClaudeCliAgentRuntime(ClaudeCliAgentConfig(run_root=tmp_path, max_retries=1))

    plan = runtime.propose_plan(_propose_input())

    assert len(calls) == 2
    assert "previous output could not be parsed" in calls[1]
    assert plan.requirement_summary


def test_adapter_does_not_check_anthropic_api_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(_plan_payload()), stderr="")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runtime = ClaudeCliAgentRuntime(ClaudeCliAgentConfig(run_root=tmp_path))

    assert runtime.propose_plan(_propose_input()).requirement_summary

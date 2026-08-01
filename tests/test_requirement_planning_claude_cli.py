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
from requirement_planning.agents.prompts import (
    build_analyze_requirement_prompt,
    build_propose_plan_prompt,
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


def test_default_claude_cli_command_uses_print_json_without_plan_mode():
    command = ClaudeCliAgentConfig().command

    assert command == (
        "claude",
        "-p",
        "--input-format",
        "text",
        "--output-format",
        "json",
    )
    assert "--permission-mode" not in command
    assert "plan" not in command


def test_plan_generator_prompt_requests_concrete_work_item_tasks():
    prompt = build_propose_plan_prompt()

    assert "concrete executable WorkItem tasks" in prompt
    assert "not generic lifecycle placeholders" in prompt
    assert "Analyze requirement" in prompt
    assert "Design implementation" in prompt
    assert "Implement plan" in prompt
    assert "Verify plan" in prompt
    assert "materializable as a standalone Task" in prompt
    assert "tangible deliverable in expected_output" in prompt
    assert "verification strategy" in prompt
    assert "Simplified Chinese (zh-CN)" in prompt
    assert "Keep JSON keys, ids, dependency ids, enum values" in prompt


def test_plan_generator_prompt_can_request_english_output():
    prompt = build_propose_plan_prompt("en-US")

    assert "English (en-US)" in prompt
    assert "Keep JSON keys" in prompt



def test_planning_prompts_use_clarification_answers():
    analyze_prompt = build_analyze_requirement_prompt()
    propose_prompt = build_propose_plan_prompt()

    assert "requirement.metadata.planning.clarifications.answers" in analyze_prompt
    assert "previous plan open_questions" in analyze_prompt
    assert "do not repeat" in analyze_prompt
    assert "requirement.metadata.planning.clarifications.answers" in propose_prompt
    assert "do not repeat an open_questions item" in propose_prompt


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
    prompt = (run_dirs[0] / "prompt.md").read_text(encoding="utf-8")
    assert "Simplified Chinese (zh-CN)" in prompt
    input_payload = json.loads((run_dirs[0] / "input.json").read_text(encoding="utf-8"))
    assert input_payload["rulePredictions"]["sources"] == ["rule", "context"]
    assert input_payload["rulePredictions"]["affected_areas"]
    trace_text = (run_dirs[0] / "trace.log").read_text(encoding="utf-8")
    assert "timeout_seconds=300" in trace_text
    traces = runtime.drain_traces()
    assert traces[0].permission_mode is None


def test_runtime_traces_explicit_permission_mode(monkeypatch, tmp_path):
    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(_plan_payload()), stderr="")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            command=(
                "claude",
                "-p",
                "--input-format",
                "text",
                "--output-format",
                "json",
                "--permission-mode",
                "plan",
            ),
            run_root=tmp_path,
            timeout_seconds=77,
        )
    )

    runtime.propose_plan(_propose_input())

    assert runtime.drain_traces()[0].permission_mode == "plan"
    run_dir = next(tmp_path.iterdir())
    trace_text = (run_dir / "trace.log").read_text(encoding="utf-8")
    assert "timeout_seconds=77" in trace_text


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

    result = run_claude_cli(("claude", "-p"), "PROMPT", tmp_path, 12)

    assert calls[0][0] == "claude"
    assert calls[1][0] == "claude.cmd"
    assert [attempt.requested_executable for attempt in result.attempts] == ["claude", "claude.cmd"]
    assert [attempt.outcome for attempt in result.attempts] == ["start_failed", "success"]
    assert [attempt.candidate_attempt_number for attempt in result.attempts] == [1, 2]
    assert result.selected_attempt.argv == ("claude.cmd", "-p")
    assert result.selected_attempt.pid is None
    assert "pid_not_exposed_by_subprocess_run" in result.selected_attempt.observation_limitations


def test_timeout_nonzero_empty_and_malformed_json_errors(monkeypatch, tmp_path):
    from requirement_planning.adapters.claude_cli import runner

    def timeout_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=1)

    monkeypatch.setattr(runner.subprocess, "run", timeout_run)
    with pytest.raises(PlanningAgentTimeoutError) as timeout_info:
        run_claude_cli(("claude",), "PROMPT", tmp_path, 1)
    timeout_evidence = timeout_info.value.attempt_evidence[0]
    assert timeout_evidence.outcome == "timed_out"
    assert timeout_evidence.timeout_phase == "subprocess_run_wait"
    assert timeout_evidence.timeout_fired_at is not None
    assert timeout_evidence.termination_status == "delegated_to_subprocess_run_unobserved"
    assert [event.name for event in timeout_evidence.lifecycle_events] == [
        "cli_started",
        "cli_timeout_fired",
        "cli_completed",
    ]
    assert timeout_evidence.terminate_started_at is None
    assert timeout_evidence.force_kill_started_at is None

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


def test_timeout_preserves_partial_output_and_bounds_summary(monkeypatch, tmp_path):
    from requirement_planning.adapters.claude_cli import runner

    partial = "prefix-" + ("x" * 5000)

    def timeout_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=1, output=partial, stderr=b"token=secret")

    monkeypatch.setattr(runner.subprocess, "run", timeout_run)

    with pytest.raises(PlanningAgentTimeoutError) as error_info:
        run_claude_cli(("other",), "PROMPT", tmp_path, 1)

    evidence = error_info.value.attempt_evidence[0]
    assert evidence.stdout_bytes == len(partial.encode("utf-8"))
    assert evidence.stdout_summary.startswith("[truncated ")
    assert len(evidence.stdout_summary) < 4100
    assert evidence.stderr_summary == "token=[redacted]"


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
    traces = runtime.drain_traces()
    assert len(traces) == 2
    assert [trace.attempt_evidence.role_attempt_number for trace in traces] == [1, 2]
    assert [trace.attempt_evidence.physical_attempt_number for trace in traces] == [1, 2]
    assert [trace.attempt_evidence.outcome for trace in traces] == ["schema_failed", "success"]
    assert [trace.schema_validation_status for trace in traces] == ["failed", "success"]


def test_adapter_does_not_check_anthropic_api_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(_plan_payload()), stderr="")

    from requirement_planning.adapters.claude_cli import runner

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runtime = ClaudeCliAgentRuntime(ClaudeCliAgentConfig(run_root=tmp_path))

    assert runtime.propose_plan(_propose_input()).requirement_summary

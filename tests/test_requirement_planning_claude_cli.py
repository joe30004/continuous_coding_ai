import json
import subprocess
import sys
from pathlib import Path

import pytest

from requirement_planning.adapters.claude_cli import ClaudeCliAgentConfig, ClaudeCliAgentRuntime
from requirement_planning.adapters.claude_cli.output_parser import parse_claude_cli_output
from requirement_planning.adapters.claude_cli.runner import run_claude_cli
from requirement_planning.agents import (
    PlanningAgentError,
    PlanningAgentExecutionTimeoutError,
    PlanningAgentParseError,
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

ROOT = Path(__file__).resolve().parents[1]


def _fake_cli_command(tmp_path: Path, outputs: list[tuple[int, str, str]]) -> tuple[str, ...]:
    script = tmp_path / "fake_claude_cli.py"
    script.write_text(
        """import json
import sys
from pathlib import Path

responses = json.loads(Path(sys.argv[1]).read_text(encoding=\"utf-8\"))
index_path = Path(sys.argv[2])
index = int(index_path.read_text()) if index_path.exists() else 0
index_path.write_text(str(index + 1))
if len(sys.argv) > 3:
    Path(sys.argv[3]).write_text(str(Path.cwd()), encoding="utf-8")
sys.stdin.read()
returncode, stdout, stderr = responses[min(index, len(responses) - 1)]
sys.stdout.write(stdout)
sys.stderr.write(stderr)
raise SystemExit(returncode)
""",
        encoding="utf-8",
    )
    responses = tmp_path / "responses.json"
    responses.write_text(json.dumps(outputs), encoding="utf-8")
    return sys.executable, str(script), str(responses), str(tmp_path / "response-index")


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
    assert "frontend/src/**/Snake3D* is invalid" in prompt
    assert "terminal dir/** subtree" in prompt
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


def test_runtime_writes_phase_02_run_directory_files(tmp_path):
    command = _fake_cli_command(tmp_path, [(0, json.dumps(_plan_payload()), "")])
    runtime = ClaudeCliAgentRuntime(ClaudeCliAgentConfig(command=command, run_root=tmp_path / "runs"))

    plan = runtime.propose_plan(_propose_input())

    run_dirs = list((tmp_path / "runs").iterdir())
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


def test_runtime_traces_explicit_permission_mode(tmp_path):
    command = (*_fake_cli_command(tmp_path, [(0, json.dumps(_plan_payload()), "")]), "--permission-mode", "plan")
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(command=command, run_root=tmp_path / "runs", timeout_seconds=77)
    )

    runtime.propose_plan(_propose_input())

    assert runtime.drain_traces()[0].permission_mode == "plan"
    run_dir = next((tmp_path / "runs").iterdir())
    trace_text = (run_dir / "trace.log").read_text(encoding="utf-8")
    assert "timeout_seconds=77" in trace_text


def test_output_parser_supports_wrapper_and_raw_json():
    raw = json.dumps(_plan_payload())
    wrapped = json.dumps({"result": raw})

    assert parse_claude_cli_output(raw, PLAN_DRAFT_SCHEMA)["requirement_summary"]
    assert parse_claude_cli_output(wrapped, PLAN_DRAFT_SCHEMA)["requirement_summary"]


def test_missing_non_claude_executable_does_not_try_cmd(tmp_path):
    missing = tmp_path / "missing-cli"

    with pytest.raises(PlanningAgentUnavailableError) as error_info:
        run_claude_cli((str(missing),), "PROMPT", tmp_path, 1)

    assert len(error_info.value.attempt_evidence) == 1
    assert error_info.value.attempt_evidence[0].requested_executable == str(missing)
    assert error_info.value.attempt_evidence[0].outcome == "start_failed"


def test_nonzero_empty_and_malformed_json_errors(tmp_path):
    with pytest.raises(PlanningAgentError):
        run_claude_cli(_fake_cli_command(tmp_path, [(2, "", "bad")]), "PROMPT", tmp_path, 1)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    result = run_claude_cli(
        _fake_cli_command(empty_dir, [(0, "", "")]),
        "PROMPT",
        empty_dir,
        1,
    )
    assert result.stdout == ""
    with pytest.raises(PlanningAgentParseError):
        parse_claude_cli_output(result.stdout, PLAN_DRAFT_SCHEMA)

    with pytest.raises(PlanningAgentParseError):
        parse_claude_cli_output("not json", PLAN_DRAFT_SCHEMA)


def test_parse_schema_invalid_triggers_one_repair_retry(tmp_path):
    command = _fake_cli_command(
        tmp_path,
        [(0, "{}", ""), (0, json.dumps(_plan_payload()), "")],
    )
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(command=command, run_root=tmp_path / "runs", max_retries=1)
    )

    plan = runtime.propose_plan(_propose_input())

    assert (tmp_path / "response-index").read_text() == "2"
    assert plan.requirement_summary
    traces = runtime.drain_traces()
    assert len(traces) == 2
    assert [trace.attempt_evidence.role_attempt_number for trace in traces] == [1, 2]
    assert [trace.attempt_evidence.physical_attempt_number for trace in traces] == [1, 2]
    assert [trace.attempt_evidence.outcome for trace in traces] == ["schema_failed", "success"]
    assert [trace.schema_validation_status for trace in traces] == ["failed", "success"]


def test_converter_invalid_path_triggers_repair_retry(tmp_path):
    invalid = _plan_payload()
    invalid["decomposition"]["steps"][0]["metadata"] = {
        "automationImpactHints": {"ownedPaths": ["frontend/src/**/Snake3D*"]}
    }
    command = _fake_cli_command(
        tmp_path,
        [(0, json.dumps(invalid), ""), (0, json.dumps(_plan_payload()), "")],
    )
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(command=command, run_root=tmp_path / "runs", max_retries=1)
    )

    plan = runtime.propose_plan(_propose_input())

    assert plan.requirement_summary
    assert (tmp_path / "response-index").read_text() == "2"
    traces = runtime.drain_traces()
    assert [trace.attempt_evidence.outcome for trace in traces] == ["schema_failed", "success"]


def test_adapter_does_not_check_anthropic_api_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    command = _fake_cli_command(tmp_path, [(0, json.dumps(_plan_payload()), "")])
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(command=command, run_root=tmp_path / "runs")
    )

    assert runtime.propose_plan(_propose_input()).requirement_summary


def _init_runtime_git_repo(repo_path: Path) -> str:
    repo_path.mkdir()
    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "tests@example.invalid"],
        cwd=repo_path,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Tests"],
        cwd=repo_path,
        check=True,
    )
    (repo_path / "module.py").write_text("VALUE = 42\\n", encoding="utf-8")
    subprocess.run(["git", "add", "module.py"], cwd=repo_path, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo_path, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_path,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()


def test_project_aware_runtime_uses_worktree_and_keeps_artifacts_separate(tmp_path: Path) -> None:
    repo_path = tmp_path / "target-repository"
    revision = _init_runtime_git_repo(repo_path)
    (repo_path / "module.py").write_text("VALUE = 99\\n", encoding="utf-8")
    command = (
        *_fake_cli_command(tmp_path, [(0, json.dumps(_plan_payload()), "")]),
        str(tmp_path / "observed-cwd"),
    )
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            command=command,
            run_root=tmp_path / "runs",
            working_directory_mode="project_aware",
            project_root=repo_path,
        )
    )
    runtime.propose_plan(_propose_input())
    run_dir = next((tmp_path / "runs").iterdir())
    observed = Path((tmp_path / "observed-cwd").read_text(encoding="utf-8"))
    assert observed != run_dir
    assert observed.name.startswith("planning-worktree-")
    assert not observed.exists()
    assert (repo_path / "module.py").read_text(encoding="utf-8") == "VALUE = 99\\n"
    trace_text = (run_dir / "trace.log").read_text(encoding="utf-8")
    assert f"cwd={observed}" in trace_text
    assert f"artifact_dir={run_dir}" in trace_text
    assert f"source_root={repo_path.resolve()}" in trace_text
    assert f"worktree_path={observed}" in trace_text
    assert f"revision={revision}" in trace_text
    assert "source_dirty=True" in trace_text
    assert "creation_status=created" in trace_text
    assert "workspace_cleanup_status=cleaned" in trace_text
    assert runtime.drain_traces()[0].working_directory == str(observed)


def test_shared_planning_attempt_reuses_one_worktree_and_traces_cleanup(tmp_path: Path) -> None:
    repo_path = tmp_path / "target-repository"
    _init_runtime_git_repo(repo_path)
    command = (
        *_fake_cli_command(
            tmp_path,
            [
                (0, json.dumps(_plan_payload()), ""),
                (0, json.dumps(_plan_payload()), ""),
            ],
        ),
        str(tmp_path / "observed-cwd"),
    )
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            command=command,
            run_root=tmp_path / "runs",
            working_directory_mode="isolated_snapshot",
            project_root=repo_path,
        )
    )

    with runtime.planning_attempt():
        runtime.propose_plan(_propose_input())
        first = Path((tmp_path / "observed-cwd").read_text(encoding="utf-8"))
        runtime.propose_plan(_propose_input())
        second = Path((tmp_path / "observed-cwd").read_text(encoding="utf-8"))
        assert first == second
        assert first.exists()

    assert not first.exists()
    run_dirs = list((tmp_path / "runs").iterdir())
    assert len(run_dirs) == 2
    for run_dir in run_dirs:
        trace_text = (run_dir / "trace.log").read_text(encoding="utf-8")
        assert "workspace_cleanup_status=cleaned" in trace_text


@pytest.mark.parametrize(
    ("outputs", "error_type"),
    [
        ([(2, "", "CLI failed")], PlanningAgentError),
        ([(0, "{}", "")], PlanningAgentError),
        ([(0, "not json", "")], PlanningAgentParseError),
    ],
)
def test_project_aware_runtime_cleans_worktree_on_cli_and_output_failures(
    tmp_path: Path,
    outputs: list[tuple[int, str, str]],
    error_type: type[Exception],
) -> None:
    repo_path = tmp_path / "target-repository"
    _init_runtime_git_repo(repo_path)
    observed_path = tmp_path / "observed-cwd"
    command = (*_fake_cli_command(tmp_path, outputs), str(observed_path))
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            command=command,
            run_root=tmp_path / "runs",
            workspace_root=tmp_path / "worktrees",
            working_directory_mode="project_aware",
            project_root=repo_path,
            max_retries=0,
        )
    )

    with pytest.raises(error_type):
        runtime.propose_plan(_propose_input())

    observed = Path(observed_path.read_text(encoding="utf-8"))
    assert not observed.exists()
    run_dir = next((tmp_path / "runs").iterdir())
    trace_text = (run_dir / "trace.log").read_text(encoding="utf-8")
    assert "workspace_cleanup_status=cleaned" in trace_text


def test_project_aware_runtime_cleans_worktree_on_converter_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo_path = tmp_path / "target-repository"
    _init_runtime_git_repo(repo_path)
    observed_path = tmp_path / "observed-cwd"
    command = (
        *_fake_cli_command(tmp_path, [(0, json.dumps(_plan_payload()), "")]),
        str(observed_path),
    )
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            command=command,
            run_root=tmp_path / "runs",
            working_directory_mode="isolated_snapshot",
            project_root=repo_path,
        )
    )

    def fail_conversion(*_args, **_kwargs):
        raise RuntimeError("converter failed")

    monkeypatch.setattr(
        "requirement_planning.adapters.claude_cli.runtime.plan_draft_from_payload",
        fail_conversion,
    )

    with pytest.raises(RuntimeError, match="converter failed"):
        runtime.propose_plan(_propose_input())

    observed = Path(observed_path.read_text(encoding="utf-8"))
    assert not observed.exists()
    run_dir = next((tmp_path / "runs").iterdir())
    assert "workspace_cleanup_status=cleaned" in (run_dir / "trace.log").read_text(
        encoding="utf-8"
    )


def test_project_aware_runtime_cleans_worktree_on_timeout(tmp_path: Path) -> None:
    repo_path = tmp_path / "target-repository"
    _init_runtime_git_repo(repo_path)
    fixture = ROOT / "tests" / "helpers" / "claude_cli_blocking_fixture.py"
    workspace_root = tmp_path / "worktrees"
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            command=(sys.executable, str(fixture), "--mode", "partial-output"),
            run_root=tmp_path / "runs",
            workspace_root=workspace_root,
            working_directory_mode="project_aware",
            project_root=repo_path,
            timeout_seconds=0.1,
            terminate_grace_seconds=0.1,
            kill_grace_seconds=0.1,
            pipe_drain_grace_seconds=0.1,
        )
    )

    with pytest.raises(PlanningAgentExecutionTimeoutError):
        runtime.propose_plan(_propose_input())

    assert not list(workspace_root.glob("planning-worktree-*"))
    assert "planning-worktree-" not in subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo_path,
        text=True,
        capture_output=True,
        check=True,
    ).stdout


def test_staging_replaces_committed_symlink_without_mutating_target(tmp_path: Path) -> None:
    if not hasattr(Path, "symlink_to"):
        pytest.skip("symlinks are unavailable")
    repo_path = tmp_path / "target-repository"
    external = tmp_path / "external-input.json"
    external.write_text("do not change", encoding="utf-8")
    repo_path.mkdir()
    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tests@example.invalid"], cwd=repo_path, check=True)
    subprocess.run(["git", "config", "user.name", "Tests"], cwd=repo_path, check=True)
    (repo_path / "module.py").write_text("VALUE = 42\n", encoding="utf-8")
    try:
        (repo_path / "input.json").symlink_to(external)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    subprocess.run(["git", "add", "module.py", "input.json"], cwd=repo_path, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo_path, check=True)
    command = _fake_cli_command(tmp_path, [(0, json.dumps(_plan_payload()), "")])
    runtime = ClaudeCliAgentRuntime(
        ClaudeCliAgentConfig(
            command=command,
            run_root=tmp_path / "runs",
            working_directory_mode="project_aware",
            project_root=repo_path,
        )
    )

    runtime.propose_plan(_propose_input())

    assert external.read_text(encoding="utf-8") == "do not change"

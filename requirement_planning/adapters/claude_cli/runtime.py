from collections.abc import Callable
from dataclasses import replace
from typing import Any, TypeVar

from requirement_planning.agents import (
    AnalyzeRequirementInput,
    AssessComplexityInput,
    PlanningAgentInvalidOutputError,
    PlanningAgentRuntime,
    ProposePlanInput,
    ReviewPlanInput,
    ReviewPlanOutput,
)
from requirement_planning.agents.conversion import (
    complexity_assessment_from_payload,
    plan_draft_from_payload,
    requirement_analysis_from_payload,
    review_plan_output_from_payload,
    to_json_safe,
)
from requirement_planning.agents.prompts import (
    build_analyze_requirement_prompt,
    build_assess_complexity_prompt,
    build_propose_plan_prompt,
    build_repair_prompt,
    build_review_plan_prompt,
)
from requirement_planning.agents.schemas import (
    COMPLEXITY_ASSESSMENT_SCHEMA,
    PLAN_DRAFT_SCHEMA,
    PLAN_REVIEW_SCHEMA,
    REQUIREMENT_ANALYSIS_SCHEMA,
)
from requirement_planning.core import (
    AgentPlanMetadata,
    ComplexityAssessment,
    PlanDraft,
    RequirementAnalysis,
)

from .config import ClaudeCliAgentConfig
from .output_parser import parse_claude_cli_output
from .run_directory import COMPLEXITY_MODEL_TEXT, PLANNING_POLICY_TEXT, create_run_directory
from .runner import run_claude_cli

T = TypeVar("T")


class ClaudeCliAgentRuntime(PlanningAgentRuntime):
    def __init__(self, config: ClaudeCliAgentConfig | None = None):
        self.config = config or ClaudeCliAgentConfig()

    def analyze_requirement(self, input: AnalyzeRequirementInput) -> RequirementAnalysis:
        return self._invoke_role(
            role="requirement_analyzer",
            prompt=build_analyze_requirement_prompt(),
            schema=REQUIREMENT_ANALYSIS_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "rule_analysis": input.rule_analysis,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=requirement_analysis_from_payload,
        )

    def assess_complexity(self, input: AssessComplexityInput) -> ComplexityAssessment:
        return self._invoke_role(
            role="complexity_judge",
            prompt=build_assess_complexity_prompt(),
            schema=COMPLEXITY_ASSESSMENT_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "rule_complexity": input.rule_complexity,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=complexity_assessment_from_payload,
        )

    def propose_plan(self, input: ProposePlanInput) -> PlanDraft:
        def convert(payload: dict[str, Any]) -> PlanDraft:
            plan = plan_draft_from_payload(
                payload,
                input.complexity,
                AgentPlanMetadata(provider="claude_cli", raw_output_reference=None),
            )
            return replace(plan, complexity=input.complexity)

        return self._invoke_role(
            role="plan_generator",
            prompt=build_propose_plan_prompt(),
            schema=PLAN_DRAFT_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "complexity": input.complexity,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=convert,
        )

    def review_plan(self, input: ReviewPlanInput) -> ReviewPlanOutput:
        return self._invoke_role(
            role="plan_reviewer",
            prompt=build_review_plan_prompt(),
            schema=PLAN_REVIEW_SCHEMA,
            input_payload={
                "requirement": input.requirement,
                "analysis": input.analysis,
                "complexity": input.complexity,
                "plan": input.plan,
            },
            context_payload={"context": input.context, "policy": input.policy},
            converter=review_plan_output_from_payload,
        )

    def _invoke_role(
        self,
        *,
        role: str,
        prompt: str,
        schema: dict[str, Any],
        input_payload: dict[str, Any],
        context_payload: dict[str, Any],
        converter: Callable[[dict[str, Any]], T],
    ) -> T:
        run_directory = create_run_directory(self.config.run_root)
        run_directory.write_json("input.json", to_json_safe(input_payload))
        run_directory.write_json("context.json", to_json_safe(context_payload))
        run_directory.write_text("planning-policy.md", PLANNING_POLICY_TEXT)
        run_directory.write_text("complexity-model.md", COMPLEXITY_MODEL_TEXT)
        run_directory.write_json("output-schema.json", schema)
        run_directory.write_text("prompt.md", prompt)
        run_directory.append_trace(f"run_id={run_directory.run_id} role={role} cwd={run_directory.path}")
        run_directory.append_trace("command=" + " ".join(self.config.command))

        current_prompt = prompt
        attempts = 0
        while True:
            attempts += 1
            run_directory.append_trace(f"attempt={attempts} status=started")
            result = run_claude_cli(
                self.config.command,
                current_prompt,
                run_directory.path,
                self.config.timeout_seconds,
            )
            run_directory.write_text("result.json", result.stdout)
            run_directory.append_trace(
                f"attempt={attempts} exit_code={result.returncode} stdout_bytes={len(result.stdout.encode('utf-8'))} stderr_bytes={len(result.stderr.encode('utf-8'))}"
            )
            try:
                parsed = parse_claude_cli_output(result.stdout, schema)
                converted = converter(parsed)
                run_directory.append_trace(f"attempt={attempts} status=success")
                return converted
            except (PlanningAgentInvalidOutputError, ValueError, TypeError, KeyError) as exc:
                run_directory.append_trace(f"attempt={attempts} status=invalid_output error={exc}")
                if attempts > self.config.max_retries:
                    raise PlanningAgentInvalidOutputError(str(exc)) from exc
                current_prompt = build_repair_prompt(prompt, exc, schema)
                run_directory.write_text("prompt.md", current_prompt)

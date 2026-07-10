from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.graph.schemas import STAGE_STATUS_COMPLETED
from app.graph.task_graph import TaskGraphState, _append_artifact, _artifact_payload, preview_field
from app.platform_nodes.builtins import generic

EffortLevel = Literal["low", "medium", "high", "xhigh", "max"]


class AgentImplementConfig(BaseModel):
    instruction: str | None = None
    allowed_paths: list[str] = Field(min_length=1)
    model: str = "claude-opus-4-8"
    effort: EffortLevel = "high"
    max_tokens: int = Field(default=64000, gt=0, le=128000)
    context_artifact_limit: int = Field(default=5, ge=0, le=20)

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class AgentPatchResponse:
    text: str
    request_id: str | None = None


SYSTEM_PROMPT = """You are an implementation agent for a YAML-configured task workflow platform.
Produce a unified diff patch proposal only. Do not write prose before or after the patch.
The patch will be validated and reviewed by a human before it can be applied."""


def agent_implement(
    state: TaskGraphState,
    config: AgentImplementConfig,
    runtime: dict[str, Any],
) -> TaskGraphState:
    repo_root = generic._project_root(state)
    permissions = runtime.get("permissions", {})
    _ensure_allowed_patterns_are_safe(config.allowed_paths)

    instruction = (
        generic._render_template(config.instruction, state)
        if config.instruction is not None
        else state["description"]
    )
    prompt = _build_patch_prompt(state, config, instruction)
    response = _invoke_claude_for_patch(prompt, config)
    patch_text = _extract_unified_diff(response.text)
    patched_files = generic._parse_unified_patch(patch_text, repo_root)
    touched_files = sorted(patched_files)

    for relative_path in touched_files:
        _ensure_agent_path_allowed(relative_path, config.allowed_paths)
        generic._ensure_write_allowed(relative_path, permissions)

    diff_state = _append_artifact(
        state,
        stage="IMPLEMENT",
        artifact_type="DIFF_PREVIEW",
        name="Agent patch proposal",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary=f"Generated patch proposal for {len(touched_files)} file(s).",
            ui_title="Agent patch proposal",
            values={
                "diff": patch_text,
                "files": touched_files,
                "applied": False,
                "source": "agent_implement",
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
            },
            preview_fields=[
                preview_field("Files", len(touched_files)),
                preview_field("Applied", False),
                preview_field("Model", config.model),
            ],
        ),
    )
    result_state = _append_artifact(
        diff_state,
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        name="Agent implementation result",
        payload=_artifact_payload(
            stage="IMPLEMENT",
            stage_status=STAGE_STATUS_COMPLETED,
            summary="Generated a patch proposal. No files were modified.",
            ui_title="Agent implementation result",
            values={
                "status": "patch_generated",
                "applied": False,
                "files_touched": touched_files,
                "allowed_paths": config.allowed_paths,
                "model": config.model,
                "effort": config.effort,
                "request_id": response.request_id,
            },
            preview_fields=[
                preview_field("Status", "patch_generated"),
                preview_field("Applied", False),
                preview_field("Files touched", len(touched_files)),
            ],
        ),
    )
    return {**result_state, "status": "SUCCEEDED"}


def _build_patch_prompt(
    state: TaskGraphState,
    config: AgentImplementConfig,
    instruction: str,
) -> str:
    artifacts = state["artifacts"][-config.context_artifact_limit :]
    artifact_summaries = []
    for artifact in artifacts:
        payload = artifact.get("payload", {})
        artifact_summaries.append(
            {
                "type": artifact.get("type"),
                "name": artifact.get("name"),
                "summary": payload.get("summary"),
                "status": payload.get("status"),
            }
        )

    return "\n".join(
        [
            "Task title:",
            state["title"],
            "",
            "Task description:",
            state["description"],
            "",
            "Implementation instruction:",
            instruction,
            "",
            "Project:",
            f"- id: {state['project'].get('id', '')}",
            f"- name: {state['project'].get('name', '')}",
            f"- repo_path: {state['project'].get('repo_path', '')}",
            "",
            "Allowed patch paths:",
            "\n".join(f"- {path}" for path in config.allowed_paths),
            "",
            "Recent workflow artifacts:",
            repr(artifact_summaries),
            "",
            "Return only a unified diff. Use paths relative to the project root.",
            "Do not include Markdown fences unless they contain only the diff.",
        ]
    )


def _invoke_claude_for_patch(prompt: str, config: AgentImplementConfig) -> AgentPatchResponse:
    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover - exercised only without dependency installed
        raise RuntimeError("The anthropic package is required for builtin:agent_implement") from exc

    client = anthropic.Anthropic()
    with client.messages.stream(
        model=config.model,
        max_tokens=config.max_tokens,
        system=SYSTEM_PROMPT,
        thinking={"type": "adaptive"},
        output_config={"effort": config.effort},
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        message = stream.get_final_message()

    if message.stop_reason == "refusal":
        raise RuntimeError("Claude refused to generate an implementation patch")

    text_blocks = [block.text for block in message.content if block.type == "text"]
    text = "\n".join(text_blocks).strip()
    if not text:
        raise RuntimeError("Claude did not return a patch proposal")
    return AgentPatchResponse(text=text, request_id=getattr(message, "_request_id", None))


def _extract_unified_diff(text: str) -> str:
    stripped = text.strip()
    fenced = _extract_fenced_diff(stripped)
    if fenced is not None:
        stripped = fenced.strip()

    lines = stripped.splitlines()
    for index, line in enumerate(lines):
        has_next_header = index + 1 < len(lines) and lines[index + 1].startswith("+++ ")
        if line.startswith("--- ") and has_next_header:
            return "\n".join(lines[index:]).rstrip() + "\n"
    raise ValueError("Agent response did not contain a unified diff")


def _extract_fenced_diff(text: str) -> str | None:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not line.strip().startswith("```"):
            continue
        language = line.strip()[3:].strip().lower()
        if language and language not in {"diff", "patch"}:
            continue
        for end_index in range(index + 1, len(lines)):
            if lines[end_index].strip() == "```":
                return "\n".join(lines[index + 1 : end_index])
    return None


def _ensure_allowed_patterns_are_safe(patterns: list[str]) -> None:
    for pattern in patterns:
        normalized = pattern.replace("\\", "/")
        if not normalized or normalized.startswith("/"):
            raise generic.PermissionError(f"Agent allowed path must be relative: {pattern}")
        parts = normalized.split("/")
        if ".." in parts:
            raise generic.PermissionError(f"Agent allowed path cannot contain '..': {pattern}")
        if ".git" in parts:
            raise generic.PermissionError(f"Agent allowed path cannot target .git: {pattern}")


def _ensure_agent_path_allowed(relative_path: str, allowed_paths: list[str]) -> None:
    if not generic._matches_any(relative_path, allowed_paths):
        raise generic.PermissionError(
            "Patch path is not allowed by agent_implement.allowed_paths: " f"{relative_path}"
        )

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.db.repository import (
    AUTOMATION_DECISION_APPROVAL_REQUIRED,
    AUTOMATION_DECISION_BLOCKED,
    AUTOMATION_DECISION_DELAYED,
    AUTOMATION_DECISION_DISABLED,
    AUTOMATION_DECISION_PROPOSAL_ONLY,
    AUTOMATION_DECISION_WOULD_RUN,
    AUTOMATION_MODE_APPROVAL_REQUIRED,
    AUTOMATION_MODE_AUTO_RUN_TO_PR,
    AUTOMATION_MODE_DISABLED,
    AUTOMATION_MODE_PROPOSE_ONLY,
    AUTOMATION_MODE_SHADOW_AUTO_RUN,
    BacklogItemRecord,
    ProjectAgentRecord,
    ProjectAutomationRuleRecord,
)

DEFAULT_SENSITIVE_PATHS = [
    ".env*",
    "**/secrets/**",
    "**/*secret*",
    "**/*credential*",
    "**/*token*",
    "**/auth/**",
    "**/payment/**",
    "**/billing/**",
    "**/migration*/**",
    "**/migrations/**",
    ".github/workflows/**",
    "**/infra/**",
    "**/terraform/**",
    "Dockerfile",
    "docker-compose*.yml",
]
DEFAULT_COMMAND_ALLOWLIST = ["pytest", "ruff check", "mypy", "npm test", "npm run lint"]


@dataclass(frozen=True)
class PolicyDecision:
    mode: str
    decision: str
    would_run: bool
    risk_level: str
    risk_reasons: list[str]
    matched_allowlist: list[str]
    matched_denylist: list[str]
    trace: dict[str, Any]


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        try:
            return datetime.strptime(value, "%Y/%m/%d %H:%M:%S")
        except ValueError:
            return None


def _is_future(value: str | None, now: str) -> bool:
    parsed = _parse_time(value)
    current = _parse_time(now)
    if parsed is None or current is None:
        return False
    if parsed.tzinfo is not None and current.tzinfo is None:
        current = current.replace(tzinfo=parsed.tzinfo)
    if parsed.tzinfo is None and current.tzinfo is not None:
        parsed = parsed.replace(tzinfo=current.tzinfo)
    return parsed > current


def _policy_value(rule: ProjectAutomationRuleRecord | None, agent: ProjectAgentRecord, key: str, default: Any = None) -> Any:
    rule_policy = (rule.policy or {}) if rule else {}
    payload = (rule.payload or {}) if rule else {}
    agent_autonomy = ((agent.settings or {}).get("autonomy") or {}) if agent.settings else {}
    if key in rule_policy:
        return rule_policy[key]
    if key in payload:
        return payload[key]
    return agent_autonomy.get(key, default)


def _metadata(rule: ProjectAutomationRuleRecord | None) -> dict[str, Any]:
    if not rule:
        return {}
    payload = rule.payload or {}
    metadata = payload.get("metadata")
    return metadata if isinstance(metadata, dict) else payload


def _as_string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    return []


def _extract_files(item: BacklogItemRecord, rule: ProjectAutomationRuleRecord | None) -> list[str]:
    metadata = _metadata(rule)
    for key in ("files", "touched_files", "files_to_modify", "paths"):
        files = _as_string_list(metadata.get(key))
        if files:
            return files
    # TODO-scan source IDs are path:line:digest and can be classified without running a scan.
    if item.source_type == "todo-scan" and ":" in item.source_id:
        return [item.source_id.split(":", 1)[0]]
    return []


def _extract_commands(rule: ProjectAutomationRuleRecord | None) -> list[str]:
    metadata = _metadata(rule)
    for key in ("commands", "commands_to_run", "test_commands"):
        commands = _as_string_list(metadata.get(key))
        if commands:
            return commands
    return []


def _matches_any(path: str, patterns: list[str]) -> list[str]:
    normalized = path.replace("\\", "/")
    return [pattern for pattern in patterns if fnmatch.fnmatch(normalized, pattern)]


def _command_allowed(command: str, allowlist: list[str]) -> bool:
    normalized = " ".join(command.strip().split())
    return any(normalized == allowed or normalized.startswith(f"{allowed} ") for allowed in allowlist)


def evaluate_shadow_policy(
    *,
    agent: ProjectAgentRecord,
    rule: ProjectAutomationRuleRecord | None,
    item: BacklogItemRecord,
    now: str,
    budget_snapshot: dict[str, Any],
    concurrency_snapshot: dict[str, Any],
    storm_snapshot: dict[str, Any],
    cooldown_snapshot: dict[str, Any],
) -> PolicyDecision:
    mode = rule.mode if rule else AUTOMATION_MODE_PROPOSE_ONLY
    risk_reasons: list[str] = []
    matched_allowlist: list[str] = []
    matched_denylist: list[str] = []

    trace: dict[str, Any] = {
        "project_agent_id": agent.id,
        "backlog_item_id": item.id,
        "rule_id": rule.id if rule else None,
        "mode": mode,
        "source_type": item.source_type,
        "source_id": item.source_id,
        "checks": [],
    }

    if not agent.enabled:
        return PolicyDecision(mode, AUTOMATION_DECISION_DISABLED, False, item.risk_level, ["project_agent_disabled"], [], [], trace)

    agent_autonomy = ((agent.settings or {}).get("autonomy") or {}) if agent.settings else {}
    if agent_autonomy.get("paused") or _is_future(str(agent_autonomy.get("paused_until") or ""), now):
        return PolicyDecision(mode, AUTOMATION_DECISION_BLOCKED, False, item.risk_level, ["project_paused"], [], [], trace)

    if rule is not None and (not rule.enabled or mode == AUTOMATION_MODE_DISABLED):
        return PolicyDecision(mode, AUTOMATION_DECISION_DISABLED, False, item.risk_level, ["rule_disabled"], [], [], trace)
    if rule is not None and (rule.pause_reason and not rule.paused_until or _is_future(rule.paused_until, now)):
        return PolicyDecision(mode, AUTOMATION_DECISION_BLOCKED, False, item.risk_level, ["rule_paused"], [], [], trace)

    if mode == AUTOMATION_MODE_PROPOSE_ONLY:
        return PolicyDecision(mode, AUTOMATION_DECISION_PROPOSAL_ONLY, False, item.risk_level, ["rule_propose_only"], [], [], trace)
    if mode == AUTOMATION_MODE_APPROVAL_REQUIRED:
        return PolicyDecision(mode, AUTOMATION_DECISION_APPROVAL_REQUIRED, False, item.risk_level, ["rule_requires_approval"], [], [], trace)
    if mode not in {AUTOMATION_MODE_SHADOW_AUTO_RUN, AUTOMATION_MODE_AUTO_RUN_TO_PR}:
        return PolicyDecision(mode, AUTOMATION_DECISION_BLOCKED, False, item.risk_level, ["unsupported_rule_mode"], [], [], trace)

    if budget_snapshot.get("exhausted"):
        risk_reasons.append("budget_exhausted")
    if int(concurrency_snapshot.get("available_capacity") or 0) <= 0:
        risk_reasons.append("concurrency_full")
    if storm_snapshot.get("pending_count", 0) > storm_snapshot.get("max_pending", 20):
        risk_reasons.append("backlog_storm_guard")
    if storm_snapshot.get("daily_would_run_count", 0) >= storm_snapshot.get("daily_cap", 3):
        risk_reasons.append("daily_auto_candidate_cap_reached")
    if cooldown_snapshot.get("active"):
        risk_reasons.append("cooldown_active")

    files = _extract_files(item, rule)
    sensitive_patterns = _as_string_list(_policy_value(rule, agent, "sensitive_path_denylist", DEFAULT_SENSITIVE_PATHS))
    low_risk_patterns = _as_string_list(_policy_value(rule, agent, "low_risk_file_globs", ["docs/**", "tests/**", "*.md", "**/*.md"]))
    for file_path in files:
        matched_denylist.extend(_matches_any(file_path, sensitive_patterns))
        matched_allowlist.extend(_matches_any(file_path, low_risk_patterns))
    max_changed_files = int(_policy_value(rule, agent, "max_changed_files", 5) or 5)
    if len(files) > max_changed_files:
        risk_reasons.append("changed_files_too_many")
    if matched_denylist:
        risk_reasons.append("sensitive_path_matched")

    allow_unknown_files = bool(_policy_value(rule, agent, "allow_unknown_files", False))
    if not files and not allow_unknown_files:
        risk_reasons.append("unknown_files")
    if files and not matched_allowlist and not bool(_policy_value(rule, agent, "allow_unlisted_files", False)):
        risk_reasons.append("files_not_low_risk_allowlisted")

    commands = _extract_commands(rule)
    command_allowlist = _as_string_list(_policy_value(rule, agent, "command_allowlist", DEFAULT_COMMAND_ALLOWLIST))
    disallowed_commands = [command for command in commands if not _command_allowed(command, command_allowlist)]
    if disallowed_commands:
        risk_reasons.append("command_not_allowlisted")
        matched_denylist.extend(disallowed_commands)

    metadata = _metadata(rule)
    max_diff_lines = int(_policy_value(rule, agent, "max_diff_lines", 50) or 50)
    diff_lines = metadata.get("diff_lines")
    if diff_lines is not None and int(diff_lines) > max_diff_lines:
        risk_reasons.append("diff_too_large")
    elif diff_lines is None and not bool(_policy_value(rule, agent, "allow_unknown_diff", False)):
        risk_reasons.append("unknown_diff")

    dependency_change = metadata.get("dependency_change")
    if dependency_change in {"major", "minor", "runtime"}:
        risk_reasons.append("dependency_change_requires_approval")

    if item.risk_level.upper() != "LOW":
        risk_reasons.append("backlog_risk_not_low")

    trace["checks"] = [
        {"name": "budget", "snapshot": budget_snapshot},
        {"name": "concurrency", "snapshot": concurrency_snapshot},
        {"name": "storm", "snapshot": storm_snapshot},
        {"name": "cooldown", "snapshot": cooldown_snapshot},
        {"name": "files", "files": files, "max_changed_files": max_changed_files, "matched_allowlist": matched_allowlist, "matched_denylist": matched_denylist},
        {"name": "commands", "commands": commands, "allowlist": command_allowlist},
        {"name": "risk", "risk_level": item.risk_level, "reasons": risk_reasons},
    ]

    if any(reason in risk_reasons for reason in ("budget_exhausted", "concurrency_full", "daily_auto_candidate_cap_reached", "cooldown_active", "backlog_storm_guard")):
        decision = AUTOMATION_DECISION_DELAYED
    elif risk_reasons:
        decision = AUTOMATION_DECISION_APPROVAL_REQUIRED if item.risk_level.upper() != "LOW" else AUTOMATION_DECISION_BLOCKED
    else:
        decision = AUTOMATION_DECISION_WOULD_RUN

    return PolicyDecision(
        mode=mode,
        decision=decision,
        would_run=decision == AUTOMATION_DECISION_WOULD_RUN,
        risk_level="LOW" if decision == AUTOMATION_DECISION_WOULD_RUN else item.risk_level,
        risk_reasons=sorted(set(risk_reasons)),
        matched_allowlist=sorted(set(matched_allowlist)),
        matched_denylist=sorted(set(matched_denylist)),
        trace=trace,
    )

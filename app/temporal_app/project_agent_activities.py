from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from temporalio import activity

from app.db.repository import (
    AUTOMATION_DECISION_WOULD_RUN,
    AUTOMATION_EXECUTION_FAILED,
    AUTOMATION_EXECUTION_SUCCEEDED,
    AUTOMATION_MODE_AUTO_RUN_TO_PR,
    AUTOMATION_MODE_SHADOW_AUTO_RUN,
    BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
    BACKLOG_STATUS_CLAIMED,
    BACKLOG_STATUS_PENDING,
    BACKLOG_STATUS_QUEUED,
    BACKLOG_STATUS_RUNNING,
    BACKLOG_STATUS_WAITING_FOR_APPROVAL,
    PROJECT_AGENT_MODE_ASSISTED,
    PROJECT_AGENT_RUN_FAILED,
    PROJECT_AGENT_RUN_RUNNING,
    PROJECT_AGENT_STATE_DISABLED,
    PROJECT_AGENT_STATE_IDLE,
    PROJECT_AGENT_STATE_RUNNING,
    RESOURCE_LOCK_EXCLUSIVE,
    TaskRepository,
    current_timestamp,
)
from app.platform_nodes.runtime_limits import (
    resolve_runtime_limits,
    resolve_task_execution_concurrency,
)
from app.services.project_agent_policy import evaluate_shadow_policy
from app.temporal_app.project_agent_scheduling import DEFAULT_WAKEUP_SECONDS, clamp_wakeup_seconds
from app.workflows.isolation import (
    extract_path_tokens,
    path_lock_specs_for_paths,
    path_resource_keys_overlap,
)

MAX_TODO_CANDIDATES = 20
MAX_TODO_FILES = 100
TEXT_SUFFIXES = {".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".yml", ".yaml", ".txt"}
SKIPPED_DIRS = {".git", ".claude", ".venv", "venv", "node_modules", "__pycache__"}
AUTO_RUN_TO_PR_PIPELINE = [
    {"step_key": "requirements", "step_name": "需求理解与安全边界", "workflow_id": "requirement_breakdown"},
    {"step_key": "implementation_planning", "step_name": "实现方案规划与确认", "workflow_id": "implementation_planning"},
    {"step_key": "development", "step_name": "隔离分支实现与验证", "workflow_id": "development_implementation"},
    {"step_key": "diff_review", "step_name": "变更审核与人工确认", "workflow_id": "diff_review_with_human_gate"},
    {"step_key": "pr_delivery", "step_name": "创建 PR 并交付链接", "workflow_id": "pr_delivery"},
    {"step_key": "delivery_report", "step_name": "交付总结", "workflow_id": "delivery_report"},
]
DOC_TEST_FILE_PREFIXES = ("docs/", "doc/", "tests/", "test/")
DOC_TEST_FILE_SUFFIXES = (".md", ".mdx", ".rst", ".txt")
CAPABILITY_KEYWORDS = {
    "dependencies": ("dependency", "dependencies", "package", "lockfile", "requirements", "pyproject", "npm", "pip"),
    "database_schema": ("schema", "migration", "database", "migrations", "alembic"),
    "auth": ("auth", "permission", "login", "oauth", "token"),
    "ci_config": ("ci", "github actions", "workflow", ".github", "pipeline"),
    "release": ("release", "version", "changelog", "publish", "tag"),
    "deployment": ("deploy", "deployment", "staging", "production", "environment"),
}


def _next_wakeup_timestamp(seconds: object = DEFAULT_WAKEUP_SECONDS) -> str:
    next_wakeup = datetime.fromisoformat(current_timestamp()) + timedelta(
        seconds=clamp_wakeup_seconds(seconds)
    )
    return next_wakeup.isoformat(timespec="seconds")


def _trigger_type(trigger: dict[str, Any] | None) -> str:
    if not trigger:
        return "timer"
    return str(trigger.get("type") or trigger.get("trigger_type") or "signal")


def _trigger_id(trigger: dict[str, Any] | None) -> str | None:
    if not trigger:
        return None
    value = trigger.get("id") or trigger.get("source_id") or trigger.get("event_id")
    return str(value) if value else None


def _backlog_counts(repository: TaskRepository, project_id: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for status in (
        BACKLOG_STATUS_PENDING,
        BACKLOG_STATUS_CLAIMED,
        BACKLOG_STATUS_QUEUED,
        BACKLOG_STATUS_RUNNING,
        BACKLOG_STATUS_WAITING_FOR_APPROVAL,
    ):
        counts[status] = len(repository.list_backlog_items(project_id=project_id, status=status, limit=200))
    return counts


def _active_backlog_count(repository: TaskRepository, project_id: str) -> int:
    return sum(
        len(repository.list_backlog_items(project_id=project_id, status=status, limit=200))
        for status in (BACKLOG_STATUS_CLAIMED, BACKLOG_STATUS_QUEUED, BACKLOG_STATUS_RUNNING)
    )


def _active_backlog_items(repository: TaskRepository, project_id: str) -> list:
    items = []
    for status in (BACKLOG_STATUS_CLAIMED, BACKLOG_STATUS_QUEUED, BACKLOG_STATUS_RUNNING):
        items.extend(repository.list_backlog_items(project_id=project_id, status=status, limit=200))
    return items


def _backlog_isolation_bucket(item, *, project_id: str | None = None, lock_config=None) -> dict[str, Any]:
    text = f"{item.title}\n{item.description}"
    lower_text = text.lower()
    case_sensitive = bool(getattr(lock_config, "path_case_sensitive", False))
    max_predicted_paths = int(getattr(lock_config, "max_predicted_paths", 20) or 0)
    predicted_paths = extract_path_tokens(
        text,
        max_paths=max_predicted_paths,
        case_sensitive=case_sensitive,
    )
    path_locks = []
    if project_id and bool(getattr(lock_config, "path_module_locks_enabled", True)):
        path_locks = path_lock_specs_for_paths(
            predicted_paths,
            project_id=project_id,
            module_lock_roots=getattr(lock_config, "module_lock_roots", ["app"]),
            exact_path_locks=getattr(lock_config, "exact_path_locks", []),
            case_sensitive=case_sensitive,
        )
    capabilities = sorted(
        capability
        for capability, keywords in CAPABILITY_KEYWORDS.items()
        if any(keyword in lower_text for keyword in keywords)
    )
    bucket_type = "code"
    if capabilities:
        bucket_type = "capability"
    elif predicted_paths and all(
        path.startswith(DOC_TEST_FILE_PREFIXES) or path.endswith(DOC_TEST_FILE_SUFFIXES)
        for path in predicted_paths
    ):
        bucket_type = "docs_tests"
    return {
        "type": bucket_type,
        "capabilities": capabilities,
        "predicted_paths": predicted_paths,
        "path_locks": path_locks,
    }


def _bucket_count(buckets: list[dict[str, Any]], bucket_type: str) -> int:
    return sum(1 for bucket in buckets if bucket.get("type") == bucket_type)


def _lock_mode(value: object) -> str:
    return str(value or RESOURCE_LOCK_EXCLUSIVE).strip().lower() or RESOURCE_LOCK_EXCLUSIVE


def _lock_modes_conflict(requested_mode: str, blocking_mode: str) -> bool:
    return requested_mode == RESOURCE_LOCK_EXCLUSIVE or blocking_mode == RESOURCE_LOCK_EXCLUSIVE


def _lock_conflict_reason(requested_mode: str, blocking_mode: str, *, path_overlap: bool) -> str:
    prefix = "path_overlap" if path_overlap else "exact_key"
    if requested_mode == RESOURCE_LOCK_EXCLUSIVE and blocking_mode == RESOURCE_LOCK_EXCLUSIVE:
        return f"{prefix}_exclusive_conflict"
    return f"{prefix}_shared_exclusive_conflict"


def _lock_record_payload(lock) -> dict[str, Any]:
    return {
        "resource_key": lock.resource_key,
        "mode": lock.mode,
        "holder_type": lock.holder_type,
        "holder_id": lock.holder_id,
        "task_id": lock.task_id,
        "heartbeat_at": lock.heartbeat_at,
        "expires_at": lock.expires_at,
    }


def _selection_block_reason(
    *,
    project_id: str,
    bucket: dict[str, Any],
    active_buckets: list[dict[str, Any]],
    selected_buckets: list[dict[str, Any]],
    isolation_limits,
    active_capability_locks: dict[str, list[dict[str, Any]]],
    active_path_locks: list[dict[str, Any]],
) -> dict[str, Any] | None:
    all_buckets = [*active_buckets, *selected_buckets]
    bucket_type = bucket.get("type")
    for path_lock in bucket.get("path_locks") or []:
        requested_key = path_lock.get("resource_key")
        requested_mode = _lock_mode(path_lock.get("mode"))
        if not requested_key:
            continue
        for active_lock in active_path_locks:
            active_key = str(active_lock.get("resource_key") or "")
            blocking_mode = _lock_mode(active_lock.get("mode"))
            if (
                path_resource_keys_overlap(str(requested_key), active_key)
                and _lock_modes_conflict(requested_mode, blocking_mode)
            ):
                return {
                    "kind": "active_resource_lock",
                    "reason": "path_lock_active",
                    "conflict_reason": _lock_conflict_reason(
                        requested_mode,
                        blocking_mode,
                        path_overlap=True,
                    ),
                    "requested_resource_key": requested_key,
                    "requested_mode": requested_mode,
                    "blocking_resource_key": active_key,
                    "blocking_mode": blocking_mode,
                    "blocking_holder_id": active_lock.get("holder_id"),
                    "blocking_task_id": active_lock.get("task_id"),
                    "blocking_lock_heartbeat_at": active_lock.get("heartbeat_at"),
                    "blocking_lock_expires_at": active_lock.get("expires_at"),
                }
        for selected in selected_buckets:
            for selected_lock in selected.get("path_locks") or []:
                selected_key = selected_lock.get("resource_key")
                selected_mode = _lock_mode(selected_lock.get("mode"))
                if (
                    selected_key
                    and path_resource_keys_overlap(str(requested_key), str(selected_key))
                    and _lock_modes_conflict(requested_mode, selected_mode)
                ):
                    return {
                        "kind": "selected_resource_lock",
                        "reason": "path_selection_full",
                        "conflict_reason": _lock_conflict_reason(
                            requested_mode,
                            selected_mode,
                            path_overlap=True,
                        ),
                        "requested_resource_key": requested_key,
                        "requested_mode": requested_mode,
                        "blocking_resource_key": selected_key,
                        "blocking_mode": selected_mode,
                    }
    if bucket_type == "docs_tests":
        if _bucket_count(all_buckets, "docs_tests") >= isolation_limits.max_doc_test_tasks_per_project:
            return {"kind": "capacity", "reason": "doc_test_capacity_full"}
        return None
    if bucket_type == "capability":
        for capability in bucket.get("capabilities") or []:
            resource_key = f"capability:{project_id}:{capability}"
            requested_mode = RESOURCE_LOCK_EXCLUSIVE
            for active_lock in active_capability_locks.get(resource_key, []):
                blocking_mode = _lock_mode(active_lock.get("mode"))
                if _lock_modes_conflict(requested_mode, blocking_mode):
                    return {
                        "kind": "active_resource_lock",
                        "reason": f"capability_lock_active:{capability}",
                        "conflict_reason": _lock_conflict_reason(
                            requested_mode,
                            blocking_mode,
                            path_overlap=False,
                        ),
                        "requested_resource_key": resource_key,
                        "requested_mode": requested_mode,
                        "blocking_resource_key": resource_key,
                        "blocking_mode": blocking_mode,
                        "blocking_holder_id": active_lock.get("holder_id"),
                        "blocking_task_id": active_lock.get("task_id"),
                        "blocking_lock_heartbeat_at": active_lock.get("heartbeat_at"),
                        "blocking_lock_expires_at": active_lock.get("expires_at"),
                    }
            if any(capability in (selected.get("capabilities") or []) for selected in selected_buckets):
                return {
                    "kind": "selected_resource_lock",
                    "reason": f"capability_selection_full:{capability}",
                    "conflict_reason": "exact_key_exclusive_conflict",
                    "requested_resource_key": resource_key,
                    "requested_mode": requested_mode,
                    "blocking_resource_key": resource_key,
                    "blocking_mode": RESOURCE_LOCK_EXCLUSIVE,
                }
        return None
    if _bucket_count(all_buckets, "code") >= isolation_limits.max_code_tasks_per_project:
        return {"kind": "capacity", "reason": "code_capacity_full"}
    return None


def _budget_exhausted(repository: TaskRepository, project_id: str, daily_budget: float | None) -> bool:
    if daily_budget is None:
        return False
    usage = repository.get_project_budget_usage(
        project_id=project_id,
        usage_date=current_timestamp()[:10],
    )
    return float(usage["cost"]) >= daily_budget


def _safe_branch_segment(value: str) -> str:
    chars = [character.lower() if character.isalnum() else "-" for character in value]
    segment = "".join(chars).strip("-")
    while "--" in segment:
        segment = segment.replace("--", "-")
    return segment[:48] or "task"


def _auto_run_branch_name(backlog_item_id: str, title: str) -> str:
    return f"auto/{backlog_item_id[:8]}-{_safe_branch_segment(title)}"[:100].rstrip("-/")


def _safe_todo_candidates(project_id: str, repo_path: str) -> list[dict[str, Any]]:
    root = Path(repo_path)
    if not root.exists() or not root.is_dir():
        return []

    candidates: list[dict[str, Any]] = []
    scanned_files = 0
    for path in root.rglob("*"):
        if len(candidates) >= MAX_TODO_CANDIDATES or scanned_files >= MAX_TODO_FILES:
            break
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if any(part in SKIPPED_DIRS for part in path.parts):
            continue
        scanned_files += 1
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line_number, line in enumerate(lines, start=1):
            marker = "TODO" if "TODO" in line else "FIXME" if "FIXME" in line else None
            if marker is None:
                continue
            relative_path = str(path.relative_to(root)).replace("\\", "/")
            digest = hashlib.sha256(f"{relative_path}:{line_number}:{line.strip()}".encode()).hexdigest()[:16]
            title = f"Review {marker} in {relative_path}:{line_number}"
            candidates.append(
                {
                    "source_type": "todo-scan",
                    "source_id": f"{relative_path}:{line_number}:{digest}",
                    "title": title[:200],
                    "description": f"Project agent found {marker} in `{relative_path}:{line_number}`: {line.strip()}",
                    "priority": 0,
                    "risk_level": "LOW",
                    "idempotency_key": f"project-agent:{project_id}:todo:{digest}",
                    "proposal_reason": "TODO/FIXME scan candidate; assisted mode creates a backlog proposal first.",
                }
            )
            if len(candidates) >= MAX_TODO_CANDIDATES:
                break
    return candidates


@activity.defn
async def apply_project_agent_enabled(project_agent_id: str, enabled: bool) -> dict[str, Any]:
    repository = TaskRepository()
    state = PROJECT_AGENT_STATE_IDLE if enabled else PROJECT_AGENT_STATE_DISABLED
    agent = repository.update_project_agent(project_agent_id, enabled=enabled, state=state)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    return {"project_agent_id": agent.id, "enabled": agent.enabled, "state": agent.state}


@activity.defn
async def load_project_agent_context(project_agent_id: str, trigger: dict[str, Any] | None = None) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    project = repository.get_project(agent.project_id)
    if project is None:
        raise ValueError(f"Project not found: {agent.project_id}")

    run = repository.create_project_agent_run(
        project_agent_id=project_agent_id,
        trigger_type=_trigger_type(trigger),
        trigger_payload=trigger or {},
        trigger_id=_trigger_id(trigger),
    )
    state = PROJECT_AGENT_STATE_RUNNING if agent.enabled else PROJECT_AGENT_STATE_DISABLED
    repository.update_project_agent(project_agent_id, state=state)
    return {
        "project_agent_id": agent.id,
        "project_id": project.id,
        "run_id": run.id,
        "mode": agent.mode,
        "enabled": agent.enabled,
        "max_concurrent_tasks": agent.max_concurrent_tasks,
        "daily_budget": agent.daily_budget,
        "settings": agent.settings or {},
        "project": {
            "id": project.id,
            "name": project.name,
            "repo_path": project.repo_path,
            "default_branch": project.default_branch,
        },
        "trigger": trigger or {"type": "timer"},
        "run_status": run.status,
    }


@activity.defn
async def observe_project(project_agent_id: str, run_id: str) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    project = repository.get_project(agent.project_id)
    if project is None:
        raise ValueError(f"Project not found: {agent.project_id}")

    settings = agent.settings or {}
    scan_todos = bool(settings.get("scan_todos", True))
    candidates = _safe_todo_candidates(project.id, project.repo_path) if scan_todos else []
    observation = {
        "project": {
            "id": project.id,
            "name": project.name,
            "repo_path": project.repo_path,
            "default_branch": project.default_branch,
        },
        "backlog_counts": _backlog_counts(repository, project.id),
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    repository.upsert_project_state(
        project_id=project.id,
        key="last_observation_summary",
        value={
            "run_id": run_id,
            "candidate_count": len(candidates),
            "backlog_counts": observation["backlog_counts"],
        },
        source_run_id=run_id,
    )
    return observation


@activity.defn
async def create_project_agent_backlog_proposals(
    project_agent_id: str,
    run_id: str,
    observation: dict[str, Any],
) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")

    proposal_ids: list[str] = []
    candidates = observation.get("candidates") or []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        item = repository.create_backlog_item(
            project_id=agent.project_id,
            title=str(candidate.get("title") or "Project agent proposal")[:200],
            description=str(candidate.get("description") or candidate.get("proposal_reason") or "Project agent proposal"),
            source_type=str(candidate.get("source_type") or "project-agent"),
            source_id=str(candidate.get("source_id") or candidate.get("idempotency_key") or "proposal"),
            priority=int(candidate.get("priority") or 0),
            risk_level=str(candidate.get("risk_level") or "LOW"),
            idempotency_key=str(candidate.get("idempotency_key") or "" ) or None,
        )
        proposal_ids.append(item.id)

    decision = {
        "mode": agent.mode,
        "proposal_first": True,
        "candidate_count": len(candidates),
        "proposals_created": len(set(proposal_ids)),
        "proposal_ids": sorted(set(proposal_ids)),
    }
    repository.upsert_project_state(
        project_id=agent.project_id,
        key="last_agent_decision",
        value=decision,
        source_run_id=run_id,
    )
    return decision


@activity.defn
async def expire_due_project_agent_approvals(project_agent_id: str, run_id: str) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    expired_count = repository.expire_due_approval_requests(now=current_timestamp())
    if expired_count:
        repository.upsert_project_state(
            project_id=agent.project_id,
            key="last_approval_expiration",
            value={"run_id": run_id, "expired_count": expired_count},
            source_run_id=run_id,
        )
    return {"expired_count": expired_count}


@activity.defn
async def evaluate_project_agent_shadow_autonomy(
    project_agent_id: str,
    run_id: str,
    observation: dict[str, Any],
    proposal_decision: dict[str, Any],
) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")

    today = current_timestamp()[:10]
    budget_usage = repository.get_project_budget_usage(project_id=agent.project_id, usage_date=today)
    budget_snapshot = {
        "usage_date": today,
        "daily_budget": agent.daily_budget,
        "usage": budget_usage,
        "exhausted": _budget_exhausted(repository, agent.project_id, agent.daily_budget),
    }
    active_count = _active_backlog_count(repository, agent.project_id)
    concurrency_snapshot = {
        "max_concurrent_tasks": agent.max_concurrent_tasks,
        "active_child_workflows": active_count,
        "available_capacity": max(0, agent.max_concurrent_tasks - active_count),
    }
    autonomy_settings = ((agent.settings or {}).get("autonomy") or {}) if agent.settings else {}
    daily_cap = int(autonomy_settings.get("daily_auto_candidate_cap") or 3)
    daily_would_run_count = repository.count_automation_decisions(
        project_id=agent.project_id,
        mode=AUTOMATION_MODE_SHADOW_AUTO_RUN,
        would_run=True,
        since=f"{today}T00:00:00",
    )
    daily_auto_pr_count = repository.count_automation_decisions(
        project_id=agent.project_id,
        mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
        would_run=True,
        since=f"{today}T00:00:00",
    )

    proposal_ids = [str(item_id) for item_id in proposal_decision.get("proposal_ids") or []]
    items = repository.list_backlog_items_for_policy(
        project_id=agent.project_id,
        backlog_item_ids=proposal_ids or None,
        limit=int(autonomy_settings.get("policy_evaluation_limit") or 50),
    )
    decisions = []
    counts: dict[str, int] = {}
    top_reasons: dict[str, int] = {}

    for item in items:
        rule = repository.get_automation_rule(item.rule_id) if item.rule_id else None
        pending_count = len(repository.list_backlog_items(project_id=agent.project_id, status=BACKLOG_STATUS_PENDING, limit=200))
        rule_policy = (rule.policy or {}) if rule else {}
        max_pending = int(rule_policy.get("max_pending_backlog") or autonomy_settings.get("max_pending_backlog_per_source") or 20)
        mode = rule.mode if rule else None
        if mode == AUTOMATION_MODE_AUTO_RUN_TO_PR:
            max_auto_pr_per_day = int(rule_policy.get("max_auto_pr_per_day") or autonomy_settings.get("max_auto_pr_per_day") or 1)
            daily_count = daily_auto_pr_count
            cap = max_auto_pr_per_day
        else:
            daily_count = daily_would_run_count
            cap = int(rule_policy.get("daily_auto_candidate_cap") or daily_cap)
        storm_snapshot = {
            "pending_count": pending_count,
            "max_pending": max_pending,
            "daily_would_run_count": daily_count,
            "daily_auto_pr_count": daily_auto_pr_count,
            "daily_cap": cap,
        }
        cooldown_until = rule.cooldown_until if rule else None
        cooldown_snapshot = {
            "active": bool(cooldown_until and cooldown_until > current_timestamp()),
            "cooldown_until": cooldown_until,
        }
        policy_decision = evaluate_shadow_policy(
            agent=agent,
            rule=rule,
            item=item,
            now=current_timestamp(),
            budget_snapshot=budget_snapshot,
            concurrency_snapshot=concurrency_snapshot,
            storm_snapshot=storm_snapshot,
            cooldown_snapshot=cooldown_snapshot,
        )
        idempotency_key = ":".join(
            [
                "automation-decision",
                run_id,
                item.id,
                policy_decision.mode,
            ]
        )
        record = repository.record_automation_decision(
            project_id=agent.project_id,
            project_agent_id=agent.id,
            project_agent_run_id=run_id,
            rule_id=rule.id if rule else None,
            backlog_item_id=item.id,
            candidate_id=item.source_id,
            mode=policy_decision.mode,
            decision=policy_decision.decision,
            would_run=policy_decision.would_run,
            risk_level=policy_decision.risk_level,
            risk_reasons=policy_decision.risk_reasons,
            matched_allowlist=policy_decision.matched_allowlist,
            matched_denylist=policy_decision.matched_denylist,
            budget_snapshot=budget_snapshot,
            concurrency_snapshot=concurrency_snapshot,
            storm_snapshot=storm_snapshot,
            cooldown_snapshot=cooldown_snapshot,
            trace=policy_decision.trace,
            idempotency_key=idempotency_key,
        )
        if policy_decision.would_run:
            if policy_decision.mode == AUTOMATION_MODE_AUTO_RUN_TO_PR:
                daily_auto_pr_count += 1
            else:
                daily_would_run_count += 1
        counts[record.decision] = counts.get(record.decision, 0) + 1
        for reason in policy_decision.risk_reasons:
            top_reasons[reason] = top_reasons.get(reason, 0) + 1
        decisions.append(
            {
                "automation_decision_id": record.id,
                "backlog_item_id": item.id,
                "rule_id": rule.id if rule else None,
                "mode": record.mode,
                "decision": record.decision,
                "would_run": record.would_run,
                "risk_level": record.risk_level,
                "risk_reasons": policy_decision.risk_reasons,
            }
        )

    summary = {
        "run_id": run_id,
        "evaluated_count": len(decisions),
        "would_run_count": counts.get(AUTOMATION_DECISION_WOULD_RUN, 0),
        "auto_run_to_pr_count": daily_auto_pr_count,
        "decision_counts": counts,
        "decision_ids": [decision["automation_decision_id"] for decision in decisions],
        "top_risk_reasons": [
            {"reason": reason, "count": count}
            for reason, count in sorted(top_reasons.items(), key=lambda item: (-item[1], item[0]))[:10]
        ],
        "decisions": decisions[:20],
    }
    repository.upsert_project_state(
        project_id=agent.project_id,
        key="last_shadow_autonomy_summary",
        value=summary,
        source_run_id=run_id,
    )
    return summary


@activity.defn
async def select_runnable_project_backlog(
    project_agent_id: str,
    run_id: str,
    limit: int = 1,
) -> list[dict[str, Any]]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    settings = agent.settings or {}
    auto_run_low_risk = bool(settings.get("auto_run_low_risk", False))
    if not agent.enabled or agent.mode != PROJECT_AGENT_MODE_ASSISTED or not auto_run_low_risk:
        return []

    if _budget_exhausted(repository, agent.project_id, agent.daily_budget):
        repository.upsert_project_state(
            project_id=agent.project_id,
            key="last_budget_block",
            value={
                "run_id": run_id,
                "reason": "daily_budget_exhausted",
                "daily_budget": agent.daily_budget,
                "usage_date": current_timestamp()[:10],
            },
            source_run_id=run_id,
        )
        return []

    repository.requeue_unblocked_resource_lock_backlog_items(agent.project_id)
    active_count = _active_backlog_count(repository, agent.project_id)
    runtime_limits = resolve_runtime_limits()
    isolation_config = getattr(runtime_limits, "code_task_isolation", None)
    isolation_limits = resolve_task_execution_concurrency(runtime_limits)
    active_project_tasks = repository.count_active_tasks_for_project(agent.project_id)
    project_capacity = max(0, isolation_limits.max_running_tasks_per_project - active_project_tasks)
    capacity = max(0, min(limit, agent.max_concurrent_tasks - active_count, project_capacity))
    lock_config = getattr(isolation_config, "locks", None)
    active_buckets = [
        _backlog_isolation_bucket(item, project_id=agent.project_id, lock_config=lock_config)
        for item in _active_backlog_items(repository, agent.project_id)
    ]
    active_capability_locks: dict[str, list[dict[str, Any]]] = {}
    for lock in repository.list_active_resource_locks(
        project_id=agent.project_id,
        resource_key_prefix=f"capability:{agent.project_id}:",
    ):
        active_capability_locks.setdefault(lock.resource_key, []).append(_lock_record_payload(lock))
    active_path_locks = [
        _lock_record_payload(lock)
        for lock in repository.list_active_resource_locks(
            project_id=agent.project_id,
            resource_key_prefix=f"path:{agent.project_id}:",
        )
    ]
    selected_buckets: list[dict[str, Any]] = []
    runnable: list[dict[str, Any]] = []
    allowed_sources = set(settings.get("auto_run_source_types") or ["manual-approved", "low-risk-approved"])
    while len(runnable) < capacity:
        item = repository.claim_next_backlog_item(
            project_id=agent.project_id,
            claimed_by=f"project-agent:{project_agent_id}:{run_id}",
        )
        if item is None:
            break
        approved = repository.get_approved_approval_for_backlog_item(item.id)
        bucket = _backlog_isolation_bucket(item, project_id=agent.project_id, lock_config=lock_config)
        block_reason = _selection_block_reason(
            project_id=agent.project_id,
            bucket=bucket,
            active_buckets=active_buckets,
            selected_buckets=selected_buckets,
            isolation_limits=isolation_limits,
            active_capability_locks=active_capability_locks,
            active_path_locks=active_path_locks,
        )
        if block_reason is not None:
            if block_reason.get("kind") == "active_resource_lock":
                repository.mark_backlog_item_status(
                    item.id,
                    status=BACKLOG_STATUS_BLOCKED_BY_RESOURCE_LOCK,
                    reason=f"Blocked by resource lock: {block_reason.get('reason')}",
                    error={"resource_block_reason": block_reason.get("reason"), "isolation_bucket": bucket, **block_reason},
                )
                continue
            repository.mark_backlog_item_status(
                item.id,
                status=BACKLOG_STATUS_PENDING,
                reason=f"Resource-aware scheduler skipped item: {block_reason.get('reason')}",
                error={"resource_block_reason": block_reason.get("reason"), "isolation_bucket": bucket, **block_reason},
            )
            if block_reason.get("kind") == "selected_resource_lock":
                continue
            break
        if item.risk_level == "LOW" and item.source_type in allowed_sources:
            decision = repository.list_automation_decisions(
                project_id=agent.project_id,
                backlog_item_id=item.id,
                mode=AUTOMATION_MODE_AUTO_RUN_TO_PR,
                decision=AUTOMATION_DECISION_WOULD_RUN,
                would_run=True,
                limit=1,
            )
            if decision:
                runnable.append(
                    {
                        "backlog_item_id": item.id,
                        "title": item.title,
                        "automation_decision_id": decision[0].id,
                        "execution_mode": AUTOMATION_MODE_AUTO_RUN_TO_PR,
                    }
                )
                selected_buckets.append(bucket)
                continue
            runnable.append({"backlog_item_id": item.id, "title": item.title})
            selected_buckets.append(bucket)
            continue
        if approved is not None:
            runnable.append({"backlog_item_id": item.id, "title": item.title})
            selected_buckets.append(bucket)
            continue
        risk_reason = "Assisted project agent requires approval before running this backlog item."
        approval = repository.create_approval_request(
            project_id=agent.project_id,
            project_agent_id=project_agent_id,
            project_agent_run_id=run_id,
            backlog_item_id=item.id,
            risk_level=item.risk_level,
            risk_reason=risk_reason,
            requested_by=f"project-agent:{project_agent_id}",
            metadata={"source_type": item.source_type, "title": item.title},
        )
        repository.upsert_project_state(
            project_id=agent.project_id,
            key="last_approval_request",
            value={
                "run_id": run_id,
                "approval_request_id": approval.id,
                "backlog_item_id": item.id,
                "risk_level": item.risk_level,
                "risk_reason": risk_reason,
            },
            source_run_id=run_id,
        )
    return runnable


@activity.defn
async def create_auto_run_to_pr_task(
    project_agent_id: str,
    run_id: str,
    backlog_item_id: str,
    automation_decision_id: str,
) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    item = repository.get_backlog_item(backlog_item_id)
    if item is None:
        raise ValueError(f"Backlog item not found: {backlog_item_id}")
    if item.task_id:
        return {
            "backlog_item_id": item.id,
            "task_id": item.task_id,
            "workflow_id": item.workflow_id or f"task-{item.task_id}",
            "automation_decision_id": automation_decision_id,
            "already_created": True,
        }

    branch_name = _auto_run_branch_name(item.id, item.title)
    task_description = "\n\n".join(
        [
            item.description,
            "Phase 6 constrained auto-run-to-PR guardrails:",
            f"- Autonomous source decision: {automation_decision_id}",
            f"- Required isolated branch: {branch_name}",
            "- Open a PR for human review only; do not merge automatically.",
            "- Respect policy allowlists, changed-file and diff limits, and configured validation commands.",
        ]
    )
    task = repository.create_task(
        item.title,
        task_description,
        project_id=item.project_id,
        pipeline_steps=AUTO_RUN_TO_PR_PIPELINE,
    )
    workflow_id = f"auto-pr-{task.id}"
    updated = repository.mark_backlog_item_queued(item.id, task_id=task.id, workflow_id=workflow_id)
    repository.mark_automation_decision_execution_started(
        automation_decision_id,
        task_id=task.id,
        workflow_id=workflow_id,
        branch_name=branch_name,
        artifacts_summary={
            "mode": AUTOMATION_MODE_AUTO_RUN_TO_PR,
            "branch_name": branch_name,
            "pipeline": AUTO_RUN_TO_PR_PIPELINE,
            "human_reviewer_required": True,
            "auto_merge": False,
        },
    )
    repository.upsert_project_state(
        project_id=agent.project_id,
        key="last_auto_run_to_pr_started",
        value={
            "run_id": run_id,
            "automation_decision_id": automation_decision_id,
            "backlog_item_id": item.id,
            "task_id": task.id,
            "workflow_id": workflow_id,
            "branch_name": branch_name,
            "auto_merge": False,
        },
        source_run_id=run_id,
    )
    return {
        "backlog_item_id": item.id,
        "task_id": task.id,
        "workflow_id": workflow_id,
        "automation_decision_id": automation_decision_id,
        "branch_name": branch_name,
        "backlog_status": updated.status if updated else None,
        "already_created": False,
    }


@activity.defn
async def create_task_for_backlog_item(
    project_agent_id: str,
    run_id: str,
    backlog_item_id: str,
) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    item = repository.get_backlog_item(backlog_item_id)
    if item is None:
        raise ValueError(f"Backlog item not found: {backlog_item_id}")
    if item.task_id:
        return {
            "backlog_item_id": item.id,
            "task_id": item.task_id,
            "workflow_id": item.workflow_id or f"task-{item.task_id}",
            "already_created": True,
        }

    task = repository.create_task(item.title, item.description, project_id=item.project_id)
    workflow_id = f"task-{task.id}"
    updated = repository.mark_backlog_item_queued(item.id, task_id=task.id, workflow_id=workflow_id)
    repository.upsert_project_state(
        project_id=agent.project_id,
        key="last_child_workflow_started",
        value={
            "run_id": run_id,
            "backlog_item_id": item.id,
            "task_id": task.id,
            "workflow_id": workflow_id,
        },
        source_run_id=run_id,
    )
    return {
        "backlog_item_id": item.id,
        "task_id": task.id,
        "workflow_id": workflow_id,
        "backlog_status": updated.status if updated else None,
        "already_created": False,
    }


@activity.defn
async def record_project_child_completed(
    project_agent_id: str,
    run_id: str,
    child: dict[str, Any],
    result: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    status_value = (result or {}).get("status") if result else "FAILED"
    summary = {
        "run_id": run_id,
        "backlog_item_id": child.get("backlog_item_id"),
        "task_id": child.get("task_id"),
        "workflow_id": child.get("workflow_id"),
        "status": status_value,
        "error": error,
    }
    automation_decision_id = child.get("automation_decision_id")
    if automation_decision_id:
        succeeded = status_value == "SUCCEEDED"
        repository.complete_automation_decision_execution(
            automation_decision_id,
            execution_status=AUTOMATION_EXECUTION_SUCCEEDED if succeeded else AUTOMATION_EXECUTION_FAILED,
            verification_summary={"child_result": result} if result else None,
            artifacts_summary={
                "branch_name": child.get("branch_name"),
                "workflow_id": child.get("workflow_id"),
                "task_id": child.get("task_id"),
                "pull_request_created": False,
                "pull_request_required": True,
                "human_reviewer_required": True,
                "auto_merge": False,
            },
            execution_error=error,
        )
    repository.upsert_project_state(
        project_id=agent.project_id,
        key="last_child_workflow_completed",
        value=summary,
        source_run_id=run_id,
    )
    return summary


@activity.defn
async def complete_project_agent_cycle(
    project_agent_id: str,
    run_id: str,
    observation: dict[str, Any] | None = None,
    decision: dict[str, Any] | None = None,
    child_results: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    tasks_started = len(child_results or [])
    proposals_created = int((decision or {}).get("proposals_created") or 0)
    run = repository.complete_project_agent_run(
        run_id,
        observation=observation,
        decision={**(decision or {}), "child_results": child_results or []},
        proposals_created=proposals_created,
        tasks_started=tasks_started,
    )
    next_wakeup_at = _next_wakeup_timestamp((agent.settings or {}).get("wakeup_seconds"))
    repository.update_project_agent(
        project_agent_id,
        state=PROJECT_AGENT_STATE_IDLE if agent.enabled else PROJECT_AGENT_STATE_DISABLED,
        next_wakeup_at=next_wakeup_at,
        last_observed_at=current_timestamp(),
    )
    return {
        "run_id": run.id if run else run_id,
        "status": run.status if run else PROJECT_AGENT_RUN_RUNNING,
        "next_wakeup_at": next_wakeup_at,
        "tasks_started": tasks_started,
        "proposals_created": proposals_created,
    }


@activity.defn
async def fail_project_agent_cycle(
    project_agent_id: str,
    run_id: str | None,
    reason: str,
) -> dict[str, Any]:
    repository = TaskRepository()
    agent = repository.get_project_agent(project_agent_id)
    if agent is None:
        raise ValueError(f"Project agent not found: {project_agent_id}")
    if run_id:
        repository.fail_project_agent_run(run_id, reason=reason)
    next_wakeup_at = _next_wakeup_timestamp((agent.settings or {}).get("wakeup_seconds"))
    repository.update_project_agent(
        project_agent_id,
        state=PROJECT_AGENT_STATE_IDLE if agent.enabled else PROJECT_AGENT_STATE_DISABLED,
        next_wakeup_at=next_wakeup_at,
    )
    return {"run_id": run_id, "status": PROJECT_AGENT_RUN_FAILED, "next_wakeup_at": next_wakeup_at}

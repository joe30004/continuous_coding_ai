from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

RESOURCE_LOCK_EXCLUSIVE = "exclusive"
RESOURCE_LOCK_SHARED = "shared"
_DEFAULT_EXCLUSIVE_CAPABILITIES = {
    "dependencies",
    "database_schema",
    "auth",
    "ci_config",
    "release",
    "deployment",
    "filesystem_write",
    "package_install",
    "database_migration",
    "api_contract",
}

_PATH_TOKEN_RE = re.compile(r"[A-Za-z0-9_@.\\/:-]+")
_TRIM_CHARS = " \t\r\n`'\",;:?)]}>([{<"
_PATH_EXTENSIONS = {
    ".cfg",
    ".css",
    ".env",
    ".go",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".jsx",
    ".lock",
    ".md",
    ".py",
    ".rst",
    ".sh",
    ".sql",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".yaml",
    ".yml",
}
_DOC_TEST_PREFIXES = ("docs/", "doc/", "tests/", "test/")
_DOC_TEST_SUFFIXES = (".md", ".rst", ".txt")
_REPOSITORY_WIDE_PATTERN = "**/*"
_PROTECTED_PATH_PARTS = {".git", ".task-manager"}


class ExecutionScopeError(ValueError):
    pass


@dataclass(frozen=True)
class PathLockKey:
    project_id: str
    pattern: str
    subtree: bool


def _dedupe(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def normalize_repo_path(
    value: object,
    *,
    case_sensitive: bool = True,
    allow_subtree: bool = True,
) -> str | None:
    path = str(value or "").strip().strip(_TRIM_CHARS).rstrip(".")
    if not path:
        return None
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", path):
        return None
    if re.match(r"^[A-Za-z]:", path):
        return None
    path = path.replace("\\", "/")
    path = re.sub(r"/{2,}", "/", path)
    while path.startswith("./"):
        path = path[2:]
    path = path.strip().strip(_TRIM_CHARS).rstrip(".")
    if not path or path.startswith("/"):
        return None
    subtree = path.endswith("/**")
    wildcard_source = path[:-3] if subtree else path
    if any(char in wildcard_source for char in "*?[]"):
        return None
    if not allow_subtree and subtree:
        return None
    parts = [part for part in path.split("/") if part]
    if not parts or any(part == ".." for part in parts):
        return None
    normalized = "/".join(parts)
    if subtree and not normalized.endswith("/**"):
        normalized = f"{normalized.removesuffix('/**')}/**"
    if not case_sensitive:
        normalized = normalized.lower()
    return normalized


def normalize_declared_path(value: object, *, case_sensitive: bool = True) -> str:
    normalized = normalize_repo_path(value, case_sensitive=case_sensitive)
    if normalized is None:
        raise ValueError(f"Invalid repo-relative path: {value!r}")
    return normalized


def normalize_declared_paths(values: Iterable[object], *, case_sensitive: bool = True) -> list[str]:
    normalized = [normalize_declared_path(value, case_sensitive=case_sensitive) for value in values]
    return _dedupe(normalized)


def normalize_permission_pattern(value: object, *, case_sensitive: bool = True) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if text == _REPOSITORY_WIDE_PATTERN:
        return text
    if re.fullmatch(r"[^/*?\[\]]+\*", text) and "/" not in text:
        return text if case_sensitive else text.lower()
    normalized = normalize_declared_path(value, case_sensitive=case_sensitive)
    if any(part.lower() in _PROTECTED_PATH_PARTS for part in normalized.split("/")):
        raise ValueError(f"Protected repository path is not allowed: {value!r}")
    return normalized


def normalize_permission_patterns(
    values: Iterable[object], *, case_sensitive: bool = True
) -> list[str]:
    return _dedupe(
        normalize_permission_pattern(value, case_sensitive=case_sensitive) for value in values
    )


def path_matches_pattern(path: str, pattern: str, *, case_sensitive: bool = True) -> bool:
    normalized_path = normalize_repo_path(path, case_sensitive=case_sensitive, allow_subtree=False)
    normalized_pattern = normalize_permission_pattern(pattern, case_sensitive=case_sensitive)
    if normalized_path is None:
        return False
    if normalized_pattern == _REPOSITORY_WIDE_PATTERN:
        return True
    if normalized_pattern.endswith("/**"):
        prefix = normalized_pattern[:-3].rstrip("/")
        return normalized_path == prefix or normalized_path.startswith(f"{prefix}/")
    return normalized_path == normalized_pattern


def path_pattern_contains(
    maximum: str, requested: str, *, case_sensitive: bool = True
) -> bool:
    normalized_maximum = normalize_permission_pattern(maximum, case_sensitive=case_sensitive)
    normalized_requested = normalize_permission_pattern(requested, case_sensitive=case_sensitive)
    if normalized_maximum == _REPOSITORY_WIDE_PATTERN:
        return True
    if normalized_requested == _REPOSITORY_WIDE_PATTERN:
        return False
    maximum_subtree = normalized_maximum.endswith("/**")
    requested_subtree = normalized_requested.endswith("/**")
    maximum_prefix = normalized_maximum[:-3].rstrip("/") if maximum_subtree else normalized_maximum
    requested_prefix = normalized_requested[:-3].rstrip("/") if requested_subtree else normalized_requested
    if maximum_subtree:
        return requested_prefix == maximum_prefix or requested_prefix.startswith(f"{maximum_prefix}/")
    return not requested_subtree and requested_prefix == maximum_prefix


def patterns_cover(
    maximums: Iterable[object], requested: str, *, case_sensitive: bool = True
) -> bool:
    return any(
        path_pattern_contains(str(maximum), requested, case_sensitive=case_sensitive)
        for maximum in maximums
    )


def _scope_error(message: str) -> ExecutionScopeError:
    return ExecutionScopeError(f"Task execution scope preflight failed: {message}")


def _normalize_scope_paths(
    values: Iterable[object], *, case_sensitive: bool, field: str
) -> list[str]:
    paths: list[str] = []
    for value in values:
        try:
            normalized = normalize_permission_pattern(value, case_sensitive=case_sensitive)
        except ValueError as exc:
            raise _scope_error(f"invalid {field} path {value!r}: {exc}") from exc
        if normalized == _REPOSITORY_WIDE_PATTERN:
            raise _scope_error("repository-wide task scope is not allowed")
        paths.append(normalized)
    return _dedupe(paths)


def _must_not_modify_path(value: object) -> bool:
    text = str(value or "").strip().strip(_TRIM_CHARS).rstrip(".")
    if not text:
        return False
    return (
        "/" in text
        or "\\" in text
        or text.endswith("/**")
        or text.startswith(".")
        or bool(re.match(r"^[A-Za-z]:", text))
        or any(text.lower().endswith(extension) for extension in _PATH_EXTENSIONS)
        or text.lower() in {"dockerfile", "makefile", "license", "codeowners"}
    )


def build_materialized_execution_scope(
    isolation: dict[str, Any],
    *,
    workflow_write_maximum: Iterable[object],
    workflow_read_maximum: Iterable[object] | None = None,
    case_sensitive: bool = True,
) -> dict[str, Any]:
    maximums = normalize_permission_patterns(
        workflow_write_maximum,
        case_sensitive=case_sensitive,
    )
    read_maximums = normalize_permission_patterns(
        workflow_read_maximum or [],
        case_sensitive=case_sensitive,
    )
    positive_values = list(isolation.get("owned_paths") or [])
    if not positive_values:
        positive_values = list(isolation.get("affected_paths") or [])
    write_allow = _normalize_scope_paths(
        positive_values,
        case_sensitive=case_sensitive,
        field="writable",
    )
    negatives = [
        *(isolation.get("read_only_paths") or []),
        *(isolation.get("integration_only_paths") or []),
    ]
    write_deny = _normalize_scope_paths(
        negatives,
        case_sensitive=case_sensitive,
        field="non-writable",
    )
    path_like_must_not_modify = [
        value
        for value in isolation.get("must_not_modify") or []
        if _must_not_modify_path(value)
    ]
    write_deny.extend(
        _normalize_scope_paths(
            path_like_must_not_modify,
            case_sensitive=case_sensitive,
            field="must-not-modify",
        )
    )
    write_deny = _dedupe(write_deny)
    write_allow = [
        pattern
        for pattern in write_allow
        if not any(path_pattern_contains(denied, pattern, case_sensitive=case_sensitive) for denied in write_deny)
    ]
    if not write_allow:
        raise _scope_error("effective write scope is empty")
    for pattern in write_allow:
        if not patterns_cover(maximums, pattern, case_sensitive=case_sensitive):
            raise _scope_error(
                f"{pattern} exceeds workflow filesystem.write maximum"
            )
    review_allow = list(write_allow)
    if read_maximums:
        for pattern in review_allow:
            if not patterns_cover(read_maximums, pattern, case_sensitive=case_sensitive):
                raise _scope_error(
                    f"{pattern} exceeds workflow filesystem.read maximum"
                )
    return {
        "required": True,
        "source": "materialized_work_package",
        "write_allow": write_allow,
        "write_deny": write_deny,
        "review_allow": review_allow,
        "review_deny": write_deny,
        "case_sensitive": case_sensitive,
        # Keep the legacy key for callers/artifacts that have not migrated yet.
        "review_paths": review_allow,
    }


def extract_path_tokens(text: str | None, *, max_paths: int = 20, case_sensitive: bool = True) -> list[str]:
    if not text or max_paths <= 0:
        return []
    paths: list[str] = []
    for match in _PATH_TOKEN_RE.finditer(text):
        token = match.group(0)
        if "://" in token:
            continue
        has_separator = "/" in token or "\\" in token
        lower_token = token.lower()
        has_extension = any(lower_token.endswith(ext) for ext in _PATH_EXTENSIONS)
        if not has_separator and not has_extension:
            continue
        normalized = normalize_repo_path(token, case_sensitive=case_sensitive)
        if normalized is None:
            continue
        paths.append(normalized)
        if len(_dedupe(paths)) >= max_paths:
            break
    return _dedupe(paths)[:max_paths]


def _path_matches_pattern(path: str, pattern: str) -> bool:
    parsed_path = PathLockKey("", path, path.endswith("/**"))
    parsed_pattern = PathLockKey("", pattern, pattern.endswith("/**"))
    return _patterns_overlap(parsed_path, parsed_pattern)


def _is_doc_or_test_path(path: str) -> bool:
    lower = path.lower()
    return lower.startswith(_DOC_TEST_PREFIXES) or lower.endswith(_DOC_TEST_SUFFIXES)


def _pattern_for_path(
    raw_path: str,
    *,
    module_lock_roots: Iterable[str],
    exact_path_locks: Iterable[str],
    case_sensitive: bool,
) -> tuple[str, str]:
    original_directory = str(raw_path).strip().replace("\\", "/").endswith("/")
    path = normalize_repo_path(raw_path, case_sensitive=case_sensitive)
    if path is None:
        raise ValueError(f"Invalid repo-relative path: {raw_path!r}")
    if path.endswith("/**"):
        return path, "declared_subtree"
    if original_directory:
        return f"{path.rstrip('/')}/**", "declared_directory"

    normalized_exact_patterns = [
        normalize_repo_path(pattern, case_sensitive=case_sensitive)
        for pattern in exact_path_locks
    ]
    for exact_pattern in sorted(pattern for pattern in normalized_exact_patterns if pattern):
        if _path_matches_pattern(path, exact_pattern):
            return exact_pattern, "configured_exact_path"

    if _is_doc_or_test_path(path):
        return path, "doc_test_exact_path"

    roots = [
        normalize_repo_path(root, case_sensitive=case_sensitive, allow_subtree=False)
        for root in module_lock_roots
    ]
    for root in sorted(root for root in roots if root):
        if path == root or path.startswith(f"{root}/"):
            parts = path.split("/")
            root_parts = root.split("/")
            if len(parts) > len(root_parts):
                module_parts = parts[: len(root_parts) + 1]
                return f"{'/'.join(module_parts)}/**", "module_subtree"
            return f"{root}/**", "module_root_subtree"
    return path, "exact_path"


def path_lock_specs_for_paths(
    paths: Iterable[object],
    *,
    project_id: str,
    module_lock_roots: Iterable[str] = ("app",),
    exact_path_locks: Iterable[str] = (),
    case_sensitive: bool = True,
) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for raw_path in paths:
        normalized = normalize_repo_path(raw_path, case_sensitive=case_sensitive)
        if normalized is None:
            continue
        pattern, reason = _pattern_for_path(
            str(raw_path),
            module_lock_roots=module_lock_roots,
            exact_path_locks=exact_path_locks,
            case_sensitive=case_sensitive,
        )
        resource_key = f"path:{project_id}:{pattern}"
        if resource_key not in grouped:
            grouped[resource_key] = {
                "resource_key": resource_key,
                "mode": RESOURCE_LOCK_EXCLUSIVE,
                "reason": reason,
                "lock_type": "path",
                "path_pattern": pattern,
                "source_paths": [],
            }
        source_paths = grouped[resource_key]["source_paths"]
        if normalized not in source_paths:
            source_paths.append(normalized)
    return [grouped[key] for key in sorted(grouped)]


def parse_path_resource_key(resource_key: str, *, case_sensitive: bool = False) -> PathLockKey | None:
    if not resource_key.startswith("path:"):
        return None
    parts = resource_key.split(":", 2)
    if len(parts) != 3 or not parts[1] or not parts[2]:
        return None
    pattern = normalize_repo_path(parts[2], case_sensitive=case_sensitive)
    if pattern is None:
        return None
    return PathLockKey(project_id=parts[1], pattern=pattern, subtree=pattern.endswith("/**"))


def _subtree_prefix(pattern: str) -> str:
    return pattern[:-3].rstrip("/") if pattern.endswith("/**") else pattern


def _exact_in_subtree(exact: str, subtree_pattern: str) -> bool:
    prefix = _subtree_prefix(subtree_pattern)
    return exact == prefix or exact.startswith(f"{prefix}/")


def _patterns_overlap(left: PathLockKey, right: PathLockKey) -> bool:
    if not left.subtree and not right.subtree:
        return left.pattern == right.pattern
    if left.subtree and right.subtree:
        left_prefix = _subtree_prefix(left.pattern)
        right_prefix = _subtree_prefix(right.pattern)
        return (
            left_prefix == right_prefix
            or left_prefix.startswith(f"{right_prefix}/")
            or right_prefix.startswith(f"{left_prefix}/")
        )
    if left.subtree:
        return _exact_in_subtree(right.pattern, left.pattern)
    return _exact_in_subtree(left.pattern, right.pattern)


def path_resource_keys_overlap(
    left_resource_key: str,
    right_resource_key: str,
    *,
    case_sensitive: bool = False,
) -> bool:
    left = parse_path_resource_key(left_resource_key, case_sensitive=case_sensitive)
    right = parse_path_resource_key(right_resource_key, case_sensitive=case_sensitive)
    if left is None or right is None:
        return False
    if left.project_id != right.project_id:
        return False
    return _patterns_overlap(left, right)


def _list_from_payload(payload: dict[str, Any], *keys: str) -> list[Any]:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return value
    return []


def _bool_from_payload(payload: dict[str, Any], *keys: str) -> bool:
    for key in keys:
        if key in payload:
            return bool(payload.get(key))
    return False


def normalize_materialized_execution_hints(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    materialized = payload.get("materializedExecutionHints")
    if isinstance(materialized, dict):
        payload = materialized
    isolation_payload = payload.get("isolationHints") if isinstance(payload.get("isolationHints"), dict) else {}
    execution_plan = payload.get("executionPlan") if isinstance(payload.get("executionPlan"), dict) else {}
    execution_metadata = execution_plan.get("metadata") if isinstance(execution_plan.get("metadata"), dict) else {}
    affected_paths = _list_from_payload(isolation_payload, "affectedPaths", "affected_paths")
    required_capabilities = _list_from_payload(
        isolation_payload,
        "requiredCapabilities",
        "required_capabilities",
        "capabilityLocks",
        "capability_locks",
    )
    resource_lock_hints = _list_from_payload(
        isolation_payload,
        "resourceLockHints",
        "resource_lock_hints",
    )
    owned_paths = _list_from_payload(isolation_payload, "ownedPaths", "owned_paths") or _list_from_payload(execution_metadata, "ownedPaths", "owned_paths")
    read_only_paths = _list_from_payload(isolation_payload, "readOnlyPaths", "read_only_paths") or _list_from_payload(execution_metadata, "readOnlyPaths", "read_only_paths")
    integration_only_paths = _list_from_payload(isolation_payload, "integrationOnlyPaths", "integration_only_paths") or _list_from_payload(execution_metadata, "integrationOnlyPaths", "integration_only_paths")
    must_not_modify = _list_from_payload(isolation_payload, "mustNotModify", "must_not_modify") or _list_from_payload(execution_metadata, "mustNotModify", "must_not_modify")
    normalized: dict[str, Any] = {
        "executionPlan": dict(execution_plan),
        "isolationHints": {
            "affectedPaths": list(affected_paths),
            "requiredCapabilities": [str(item) for item in required_capabilities],
            "resourceLockHints": list(resource_lock_hints),
            "ownedPaths": list(owned_paths),
            "readOnlyPaths": list(read_only_paths),
            "integrationOnlyPaths": list(integration_only_paths),
            "mustNotModify": list(must_not_modify),
            "worktreeRequired": _bool_from_payload(isolation_payload, "worktreeRequired", "worktree_required"),
            "branchRecommended": _bool_from_payload(isolation_payload, "branchRecommended", "branch_recommended"),
        },
        "humanGateRequired": _bool_from_payload(payload, "humanGateRequired", "human_gate_required"),
    }
    for key in ("workPackageId", "executionWaveId", "workPackageRole", "parallelGroup", "integrationRequired"):
        if key in payload:
            normalized[key] = payload.get(key)
    return normalized


def materialized_hints_to_isolation_plan(
    hints: dict[str, Any] | None,
    *,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base = dict(fallback or {})
    base.setdefault("task_type", "analysis")
    base.setdefault("code_modification", False)
    base.setdefault("capability_locks", [])
    base.setdefault("affected_paths", [])
    base.setdefault("resource_lock_hints", [])
    base.setdefault("human_gate_required", False)
    if not hints:
        base["source"] = base.get("source") or "workflow_yaml"
        return base
    isolation_hints = hints.get("isolationHints") if isinstance(hints.get("isolationHints"), dict) else {}
    execution_plan = hints.get("executionPlan") if isinstance(hints.get("executionPlan"), dict) else {}
    execution_metadata = execution_plan.get("metadata") if isinstance(execution_plan.get("metadata"), dict) else {}
    affected_paths = _list_from_payload(isolation_hints, "affectedPaths", "affected_paths")
    capabilities = _list_from_payload(
        isolation_hints,
        "requiredCapabilities",
        "required_capabilities",
        "capabilityLocks",
        "capability_locks",
    )
    resource_lock_hints = _list_from_payload(isolation_hints, "resourceLockHints", "resource_lock_hints")
    owned_paths = _list_from_payload(isolation_hints, "ownedPaths", "owned_paths") or _list_from_payload(execution_metadata, "ownedPaths", "owned_paths")
    read_only_paths = _list_from_payload(isolation_hints, "readOnlyPaths", "read_only_paths") or _list_from_payload(execution_metadata, "readOnlyPaths", "read_only_paths")
    integration_only_paths = _list_from_payload(isolation_hints, "integrationOnlyPaths", "integration_only_paths") or _list_from_payload(execution_metadata, "integrationOnlyPaths", "integration_only_paths")
    must_not_modify = _list_from_payload(isolation_hints, "mustNotModify", "must_not_modify") or _list_from_payload(execution_metadata, "mustNotModify", "must_not_modify")
    if affected_paths:
        base["affected_paths"] = list(affected_paths)
    if owned_paths:
        base["owned_paths"] = list(owned_paths)
    if read_only_paths:
        base["read_only_paths"] = list(read_only_paths)
    if integration_only_paths:
        base["integration_only_paths"] = list(integration_only_paths)
    if must_not_modify:
        base["must_not_modify"] = list(must_not_modify)
    if capabilities:
        base["capability_locks"] = [str(item) for item in capabilities]
    if resource_lock_hints:
        base["resource_lock_hints"] = list(resource_lock_hints)
    if affected_paths or owned_paths or resource_lock_hints or capabilities:
        base["code_modification"] = True
        base["task_type"] = "code"
    if bool(hints.get("humanGateRequired")):
        base["human_gate_required"] = True
    base["execution_plan"] = hints.get("executionPlan") if isinstance(hints.get("executionPlan"), dict) else None
    base["materialized_hints"] = hints
    base["source"] = "materialized_work_package"
    return base


def task_execution_bucket_for_materialized_hints(hints: dict[str, Any] | None) -> str:
    normalized = normalize_materialized_execution_hints(hints)
    isolation = materialized_hints_to_isolation_plan(normalized, fallback={})
    execution_plan = normalized.get("executionPlan") if isinstance(normalized, dict) else None
    metadata = execution_plan.get("metadata") if isinstance(execution_plan, dict) else None
    task_type = str(
        (execution_plan or {}).get("taskType")
        or (metadata or {}).get("taskType")
        or (normalized or {}).get("taskType")
        or ""
    ).lower()
    role = str((normalized or {}).get("workPackageRole") or (metadata or {}).get("role") or "").lower()
    affected_paths = [str(path) for path in isolation.get("affected_paths") or []]
    owned_paths = [str(path) for path in isolation.get("owned_paths") or []]
    lock_domain_paths = owned_paths or affected_paths
    capability_locks = [str(lock) for lock in isolation.get("capability_locks") or []]
    resource_lock_hints = list(isolation.get("resource_lock_hints") or [])
    has_exclusive_resource = bool(capability_locks or resource_lock_hints)
    paths_are_docs_tests = bool(lock_domain_paths) and all(_is_doc_or_test_path(path) for path in lock_domain_paths)
    doc_test_types = {
        "acceptance_test_skeleton",
        "doc",
        "docs",
        "documentation",
        "spec_freeze",
        "test",
        "tests",
        "verification",
    }
    if paths_are_docs_tests and not has_exclusive_resource:
        return "docs_tests"
    if task_type in doc_test_types and not has_exclusive_resource and not lock_domain_paths:
        return "docs_tests"
    if bool(isolation.get("code_modification")) or has_exclusive_resource:
        return "code"
    if role in {"implementation", "integration"}:
        return "code"
    if role in {"verification", "spec"} or task_type in doc_test_types:
        return "docs_tests"
    return "other"


def resource_locks_for_isolation_plan(
    project_id: str,
    isolation: dict[str, Any],
    *,
    module_lock_roots: Iterable[str] = ("app",),
    exact_path_locks: Iterable[str] = (),
    case_sensitive: bool = False,
    exclusive_capabilities: Iterable[str] | None = None,
    predicted_paths: Iterable[str] = (),
    path_module_locks_enabled: bool = True,
) -> list[dict[str, Any]]:
    configured = set(exclusive_capabilities or _DEFAULT_EXCLUSIVE_CAPABILITIES)
    resource_locks: list[dict[str, Any]] = []
    for capability in sorted(set(str(item) for item in isolation.get("capability_locks") or [])):
        if capability not in configured:
            continue
        resource_locks.append(
            {
                "resource_key": f"capability:{project_id}:{capability}",
                "mode": RESOURCE_LOCK_EXCLUSIVE,
                "reason": f"capability:{capability}",
                "capability": capability,
            }
        )
    for hint in isolation.get("resource_lock_hints") or []:
        if not isinstance(hint, dict):
            continue
        resource_key = str(hint.get("resourceKey") or hint.get("resource_key") or "").strip()
        capability = str(hint.get("capability") or "").strip()
        if not resource_key and capability:
            resource_key = f"capability:{project_id}:{capability}"
        if not resource_key:
            continue
        if resource_key.startswith("path:") and resource_key.count(":") == 1:
            resource_key = f"path:{project_id}:{resource_key.split(':', 1)[1]}"
        mode = str(hint.get("mode") or RESOURCE_LOCK_EXCLUSIVE)
        if mode not in {RESOURCE_LOCK_EXCLUSIVE, RESOURCE_LOCK_SHARED}:
            mode = RESOURCE_LOCK_EXCLUSIVE
        lock = {
            "resource_key": resource_key,
            "mode": mode,
            "reason": hint.get("reason") or "structured_resource_lock_hint",
            "lock_type": hint.get("lockType") or hint.get("lock_type"),
        }
        if capability:
            lock["capability"] = capability
        resource_locks.append(lock)
    if bool(isolation.get("code_modification")) and path_module_locks_enabled:
        execution_scope = isolation.get("execution_scope")
        effective_paths = (
            list(execution_scope.get("write_allow") or [])
            if isinstance(execution_scope, dict)
            else []
        )
        owned_paths = effective_paths or list(isolation.get("owned_paths") or [])
        if owned_paths:
            for raw_path in owned_paths:
                normalized = normalize_repo_path(raw_path, case_sensitive=case_sensitive)
                if normalized is None:
                    continue
                resource_locks.append(
                    {
                        "resource_key": f"path:{project_id}:{normalized}",
                        "mode": RESOURCE_LOCK_EXCLUSIVE,
                        "reason": "owned_path",
                        "lock_type": "path",
                        "path_pattern": normalized,
                        "source_paths": [normalized],
                    }
                )
        else:
            resource_locks.extend(
                path_lock_specs_for_paths(
                    [*(isolation.get("affected_paths") or []), *list(predicted_paths)],
                    project_id=project_id,
                    module_lock_roots=module_lock_roots,
                    exact_path_locks=exact_path_locks,
                    case_sensitive=case_sensitive,
                )
            )
    deduped: dict[str, dict[str, Any]] = {}
    for lock in resource_locks:
        resource_key = str(lock.get("resource_key") or "")
        if resource_key:
            deduped.setdefault(resource_key, lock)
    return [deduped[key] for key in sorted(deduped)]


def resource_lock_specs_conflict(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    case_sensitive: bool = False,
) -> bool:
    left_key = str(left.get("resource_key") or "")
    right_key = str(right.get("resource_key") or "")
    if not left_key or not right_key:
        return False
    left_mode = str(left.get("mode") or RESOURCE_LOCK_EXCLUSIVE)
    right_mode = str(right.get("mode") or RESOURCE_LOCK_EXCLUSIVE)
    if left_mode != RESOURCE_LOCK_EXCLUSIVE and right_mode != RESOURCE_LOCK_EXCLUSIVE:
        return False
    if left_key == right_key:
        return True
    if left_key.startswith("path:") and right_key.startswith("path:"):
        return path_resource_keys_overlap(left_key, right_key, case_sensitive=case_sensitive)
    return False

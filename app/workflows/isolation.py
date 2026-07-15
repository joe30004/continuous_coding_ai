from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

RESOURCE_LOCK_EXCLUSIVE = "exclusive"

_PATH_TOKEN_RE = re.compile(r"[A-Za-z0-9_@.\\/:-]+")
_TRIM_CHARS = " \t\r\n`'\",;:!?)\]}>([{<"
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
    if re.match(r"^[A-Za-z]:[\\/]", path):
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

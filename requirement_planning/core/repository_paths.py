from __future__ import annotations

import re

REPOSITORY_PATH_EXPECTATION = (
    "expected an exact repo-relative path or a terminal 'dir/**' subtree"
)
REPOSITORY_PATH_TRIM_CHARS = " \t\r\n`'\",;:?)]}>([{<"
REPOSITORY_PATH_EXTENSIONS = {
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


def normalize_repository_path(
    value: object,
    *,
    case_sensitive: bool = True,
    allow_subtree: bool = True,
) -> str | None:
    path = str(value or "").strip().strip(REPOSITORY_PATH_TRIM_CHARS).rstrip(".")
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
    path = path.strip().strip(REPOSITORY_PATH_TRIM_CHARS).rstrip(".")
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


def is_path_like_constraint(value: object) -> bool:
    text = str(value or "").strip().strip(REPOSITORY_PATH_TRIM_CHARS).rstrip(".")
    if not text:
        return False
    return (
        "/" in text
        or "\\" in text
        or text.endswith("/**")
        or text.startswith(".")
        or bool(re.match(r"^[A-Za-z]:", text))
        or any(text.lower().endswith(extension) for extension in REPOSITORY_PATH_EXTENSIONS)
        or text.lower() in {"dockerfile", "makefile", "license", "codeowners"}
    )

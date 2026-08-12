import subprocess
import sys

import pytest

from app.platform_nodes.builtins import generic
from app.platform_nodes.builtins.current_graph import build_default_registry
from app.workflows.compiler import compile_workflow
from app.workflows.models import WorkflowDefinition


def make_state(tmp_path):
    return {
        "task_id": "task-1",
        "title": "Demo",
        "description": "Generate files",
        "project": {
            "id": "project-1",
            "name": "Demo Project",
            "repo_path": str(tmp_path),
        },
        "current_stage": "START",
        "artifacts": [],
        "status": "RUNNING",
    }


def make_workflow(nodes, permissions):
    return WorkflowDefinition.model_validate(
        {
            "apiVersion": "task-manager/v1",
            "kind": "Workflow",
            "metadata": {"id": "test", "version": 1, "name": "Test"},
            "spec": {
                "entrypoint": nodes[0]["id"],
                "permissions": permissions,
                "nodes": nodes,
            },
        }
    )


def test_write_files_writes_allowed_file_and_emits_diff(tmp_path):
    state = make_state(tmp_path)
    config = generic.WriteFilesConfig.model_validate(
        {
            "overwrite": True,
            "files": [{"path": "index.html", "content": "hello\n"}],
        }
    )

    result = generic.write_files(
        state,
        config,
        {"permissions": {"filesystem": {"write": ["index.html"]}}},
    )

    assert (tmp_path / "index.html").read_text(encoding="utf-8") == "hello\n"
    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "DIFF_PREVIEW",
        "IMPLEMENT_RESULT",
    ]
    assert "+++ b/index.html" in result["artifacts"][0]["payload"]["diff"]


def test_write_files_rejects_path_outside_permissions(tmp_path):
    state = make_state(tmp_path)
    config = generic.WriteFilesConfig.model_validate(
        {"files": [{"path": "secrets.txt", "content": "nope"}]}
    )

    with pytest.raises(generic.PermissionError, match="not allowed"):
        generic.write_files(
            state,
            config,
            {"permissions": {"filesystem": {"write": ["index.html"]}}},
        )


@pytest.mark.parametrize("path", ["../escape.txt", ".git/config", ".task-manager/state.json"])
def test_write_files_rejects_unsafe_paths(tmp_path, path):
    state = make_state(tmp_path)
    config = generic.WriteFilesConfig.model_validate(
        {"files": [{"path": path, "content": "nope"}]}
    )

    with pytest.raises(generic.PermissionError):
        generic.write_files(
            state,
            config,
            {"permissions": {"filesystem": {"write": ["**/*"]}}},
        )


def test_write_files_rejects_runtime_deny_case_insensitively(tmp_path):
    config = generic.WriteFilesConfig.model_validate(
        {"files": [{"path": "Src/Secret.txt", "content": "nope"}]}
    )

    with pytest.raises(generic.PermissionError, match="denied"):
        generic.write_files(
            make_state(tmp_path),
            config,
            {
                "permissions": {
                    "filesystem": {
                        "write": ["src/**"],
                        "write_deny": ["src/secret.txt"],
                        "case_sensitive": False,
                    }
                }
            },
        )


def test_write_files_accepts_allowed_case_variant(tmp_path):
    config = generic.WriteFilesConfig.model_validate(
        {"files": [{"path": "Src/Allowed.txt", "content": "ok"}]}
    )

    generic.write_files(
        make_state(tmp_path),
        config,
        {
            "permissions": {
                "filesystem": {
                    "write": ["src/**"],
                    "case_sensitive": False,
                }
            }
        },
    )

    assert (tmp_path / "Src" / "Allowed.txt").read_text(encoding="utf-8") == "ok"


def test_write_files_rejects_protected_resolved_alias(tmp_path):
    protected = tmp_path / ".task-manager"
    protected.mkdir()
    alias = tmp_path / "safe"
    try:
        alias.symlink_to(protected, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are not available")

    with pytest.raises(generic.PermissionError, match="resolved alias"):
        generic.write_files(
            make_state(tmp_path),
            generic.WriteFilesConfig.model_validate(
                {"files": [{"path": "safe/state.json", "content": "nope"}]}
            ),
            {"permissions": {"filesystem": {"write": ["safe/**"]}}},
        )


def test_write_files_rejects_overwrite_by_default(tmp_path):
    (tmp_path / "index.html").write_text("old\n", encoding="utf-8")
    state = make_state(tmp_path)
    config = generic.WriteFilesConfig.model_validate(
        {"files": [{"path": "index.html", "content": "new\n"}]}
    )

    with pytest.raises(generic.PermissionError, match="overwrite=true"):
        generic.write_files(
            state,
            config,
            {"permissions": {"filesystem": {"write": ["index.html"]}}},
        )


def test_apply_patch_applies_unified_diff(tmp_path):
    (tmp_path / "hello.txt").write_text("old\n", encoding="utf-8")
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1 +1 @@\n-old\n+new\n"
    state = make_state(tmp_path)

    result = generic.apply_patch(
        state,
        generic.ApplyPatchConfig(patch=patch),
        {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
    )

    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "new\n"
    assert result["status"] == "SUCCEEDED"
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "DIFF_PREVIEW",
        "IMPLEMENT_RESULT",
    ]


def test_apply_patch_renders_artifact_template_at_runtime(tmp_path):
    patch = "--- app/index.html\n+++ app/index.html\n@@ -0,0 +1 @@\n+hello\n"
    state = make_state(tmp_path)
    state["artifacts"].append(
        {
            "type": "IMPLEMENT_RESULT",
            "payload": {"node_id": "implement", "diff": patch},
        }
    )

    result = generic.apply_patch(
        state,
        generic.ApplyPatchConfig(patch="{{ artifacts.implement.diff }}"),
        {"permissions": {"filesystem": {"write": ["app/**"]}}},
    )

    assert (tmp_path / "app" / "index.html").read_text(encoding="utf-8") == "hello\n"
    assert result["status"] == "SUCCEEDED"
    assert result["artifacts"][-2]["payload"]["diff"] == patch


def test_apply_patch_rejects_conflicting_context(tmp_path):
    (tmp_path / "hello.txt").write_text("actual\n", encoding="utf-8")
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1 +1 @@\n-old\n+new\n"

    with pytest.raises(ValueError, match="Patch removal does not match.*expected 'old'.*found 'actual'"):
        generic.apply_patch(
            make_state(tmp_path),
            generic.ApplyPatchConfig(patch=patch),
            {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
        )


def test_apply_patch_rejects_old_hunk_count_mismatch(tmp_path):
    (tmp_path / "hello.txt").write_text("old\nkeep\n", encoding="utf-8")
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1,2 +1 @@\n-old\n+new\n"

    with pytest.raises(ValueError, match=r"header declares -2 \+1, body has -1 \+1"):
        generic.apply_patch(
            make_state(tmp_path),
            generic.ApplyPatchConfig(patch=patch),
            {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
        )

    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "old\nkeep\n"


def test_apply_patch_rejects_new_hunk_count_mismatch(tmp_path):
    patch = "--- /dev/null\n+++ b/hello.txt\n@@ -0,0 +1,2 @@\n+new\n"

    with pytest.raises(ValueError, match=r"header declares -0 \+2, body has -0 \+1"):
        generic.apply_patch(
            make_state(tmp_path),
            generic.ApplyPatchConfig(patch=patch),
            {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
        )

    assert not (tmp_path / "hello.txt").exists()


def test_normalize_unified_patch_hunk_counts_preserves_hunk_details():
    patch = (
        "--- a/hello.txt\r\n"
        "+++ b/hello.txt\r\n"
        "@@ -2,9 +2,9 @@ section name\r\n"
        " context\r\n"
        "-old\r\n"
        "+new\r\n"
        "\\ No newline at end of file\r\n"
        "@@ -8,1 +8,4 @@\r\n"
        "-gone\r\n"
        "+one\r\n"
        "+two\r\n"
    )

    normalized = generic._normalize_unified_patch_hunk_counts(patch)

    assert "@@ -2,2 +2,2 @@ section name\r\n" in normalized
    assert "@@ -8,1 +8,2 @@\r\n" in normalized
    assert "\\ No newline at end of file\r\n" in normalized
    generic._validate_unified_patch_syntax(normalized)


def test_normalize_unified_patch_hunk_counts_rejects_unsupported_lines():
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1 +1 @@\ninvalid\n"

    with pytest.raises(ValueError, match="Unsupported patch line"):
        generic._normalize_unified_patch_hunk_counts(patch)


def test_apply_patch_matches_lf_patch_against_crlf_file(tmp_path):
    (tmp_path / "hello.txt").write_text("old\r\nkeep\r\n", encoding="utf-8", newline="")
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1,2 +1,2 @@\n-old\n+new\n keep\n"

    generic.apply_patch(
        make_state(tmp_path),
        generic.ApplyPatchConfig(patch=patch),
        {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
    )

    with (tmp_path / "hello.txt").open(encoding="utf-8", newline="") as file:
        assert file.read() == "new\r\nkeep\r\n"


def test_apply_patch_relocates_hunk_when_context_is_unique(tmp_path):
    (tmp_path / "hello.txt").write_text("prefix\nold\nkeep\n", encoding="utf-8")
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1,2 +1,2 @@\n-old\n+new\n keep\n"

    generic.apply_patch(
        make_state(tmp_path),
        generic.ApplyPatchConfig(patch=patch),
        {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
    )

    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "prefix\nnew\nkeep\n"


def test_apply_patch_rejects_ambiguous_relocated_hunk(tmp_path):
    (tmp_path / "hello.txt").write_text("prefix\nold\nkeep\nold\nkeep\n", encoding="utf-8")
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1,2 +1,2 @@\n-old\n+new\n keep\n"

    with pytest.raises(ValueError, match="ambiguous"):
        generic.apply_patch(
            make_state(tmp_path),
            generic.ApplyPatchConfig(patch=patch),
            {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
        )

    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "prefix\nold\nkeep\nold\nkeep\n"


def test_apply_patch_rejects_new_file_patch_for_existing_file(tmp_path):
    (tmp_path / "hello.txt").write_text("old\n", encoding="utf-8")
    patch = "--- /dev/null\n+++ b/hello.txt\n@@ -0,0 +1 @@\n+new\n"

    with pytest.raises(ValueError, match="creates existing file"):
        generic.apply_patch(
            make_state(tmp_path),
            generic.ApplyPatchConfig(patch=patch),
            {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
        )

    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "old\n"


def test_apply_patch_creates_new_file_from_dev_null(tmp_path):
    patch = "--- /dev/null\n+++ b/hello.txt\n@@ -0,0 +1 @@\n+new\n"

    generic.apply_patch(
        make_state(tmp_path),
        generic.ApplyPatchConfig(patch=patch),
        {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
    )

    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "new\n"


def test_apply_patch_handles_removed_line_that_looks_like_file_header(tmp_path):
    (tmp_path / "hello.txt").write_text("before\n-- section\nafter\n", encoding="utf-8")
    patch = "--- a/hello.txt\n+++ b/hello.txt\n@@ -1,3 +1,2 @@\n before\n--- section\n after\n"

    generic.apply_patch(
        make_state(tmp_path),
        generic.ApplyPatchConfig(patch=patch),
        {"permissions": {"filesystem": {"write": ["hello.txt"]}}},
    )

    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "before\nafter\n"


def test_git_worktree_diff_uses_utf8_and_preserves_unicode(tmp_path, monkeypatch):
    diff = (
        "diff --git a/DOCS/契约.md b/DOCS/契约.md\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/DOCS/契约.md\n"
        "@@ -0,0 +1 @@\n"
        "+验收基线\n"
    )
    calls = []
    results = iter(
        [
            subprocess.CompletedProcess([], 0, stdout=f"{tmp_path.resolve()}\n", stderr=""),
            subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            subprocess.CompletedProcess([], 0, stdout=diff, stderr=""),
        ]
    )

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return next(results)

    monkeypatch.setattr(generic.subprocess, "run", fake_run)

    result = generic.git_worktree_diff(tmp_path)

    assert result.diff == diff
    assert result.affected_paths == ["DOCS/契约.md"]
    assert len(calls) == 3
    assert calls[1][0] == ["git", "add", "--intent-to-add", "--all"]
    assert calls[2][0] == [
        "git",
        "-c",
        "core.quotePath=false",
        "diff",
        "--binary",
        "--src-prefix=a/",
        "--dst-prefix=b/",
    ]
    for _argv, kwargs in calls:
        assert kwargs["text"] is True
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"
        assert kwargs["capture_output"] is True
        assert kwargs["check"] is False


def test_git_worktree_diff_handles_real_unicode_path(tmp_path):
    subprocess.run(
        ["git", "init", "--quiet"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    unicode_file = tmp_path / "DOCS" / "契约.md"
    unicode_file.parent.mkdir()
    unicode_file.write_text("验收基线\n", encoding="utf-8")

    result = generic.git_worktree_diff(tmp_path)

    assert result.affected_paths == ["DOCS/契约.md"]
    assert "+++ b/DOCS/契约.md" in result.diff


def test_git_worktree_diff_handles_none_stdout(tmp_path, monkeypatch):
    results = iter(
        [
            subprocess.CompletedProcess([], 0, stdout=f"{tmp_path.resolve()}\n", stderr=""),
            subprocess.CompletedProcess([], 0, stdout=None, stderr=None),
        ]
    )
    monkeypatch.setattr(generic.subprocess, "run", lambda *_args, **_kwargs: next(results))

    with pytest.raises(ValueError, match="Worktree did not produce a diff"):
        generic.git_worktree_diff(tmp_path, include_untracked=False)


def test_git_worktree_diff_handles_missing_failure_output(tmp_path, monkeypatch):
    monkeypatch.setattr(
        generic.subprocess,
        "run",
        lambda argv, **_kwargs: subprocess.CompletedProcess(
            argv,
            1,
            stdout=None,
            stderr=None,
        ),
    )

    with pytest.raises(ValueError, match="not a git worktree"):
        generic.git_worktree_diff(tmp_path)


def test_run_command_captures_success(tmp_path):
    result = generic.run_command(
        make_state(tmp_path),
        generic.RunCommandConfig(
            argv=["python", "-c", "print('ok')"],
            cwd="{{ project.repo_path }}",
            timeout_seconds=5,
        ),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    artifact = result["artifacts"][0]
    assert result["status"] == "SUCCEEDED"
    assert artifact["type"] == "COMMAND_OUTPUT"
    assert artifact["payload"]["argv"] == ["python", "-c", "print('ok')"]
    assert artifact["payload"]["stdout"] == "ok\n"
    assert artifact["payload"]["passed"] is True


def test_run_command_rejects_disallowed_command(tmp_path):
    with pytest.raises(generic.PermissionError, match="not allowed"):
        generic.run_command(
            make_state(tmp_path),
            generic.RunCommandConfig(argv=["python", "-c", "print('ok')"]),
            {"permissions": {"commands": {"allow": [{"argv": ["pytest"]}]}}},
        )


def test_run_command_reports_timeout(tmp_path):
    result = generic.run_command(
        make_state(tmp_path),
        generic.RunCommandConfig(
            argv=["python", "-c", "import time; time.sleep(2)"],
            timeout_seconds=0.1,
        ),
        {"permissions": {"commands": {"allow": [{"argv": ["python"]}]}}},
    )

    payload = result["artifacts"][0]["payload"]
    assert result["status"] == "FAILED"
    assert payload["timed_out"] is True
    assert payload["exit_code"] is None
    assert payload["passed"] is False


def test_generic_nodes_run_from_compiled_workflow(tmp_path):
    workflow = make_workflow(
        [
            {
                "id": "write",
                "uses": "builtin:write_files",
                "with": {"files": [{"path": "index.html", "content": "ok\n"}]},
            },
            {
                "id": "verify",
                "uses": "builtin:run_command",
                "needs": ["write"],
                "with": {
                    "argv": [
                        "python",
                        "-c",
                        "from pathlib import Path; assert Path('index.html').exists()",
                    ]
                },
            },
        ],
        {
            "filesystem": {"write": ["index.html"]},
            "commands": {"allow": [{"argv": ["python"]}]},
        },
    )

    result = compile_workflow(workflow, build_default_registry()).invoke(make_state(tmp_path))

    assert result["status"] == "SUCCEEDED"
    assert (tmp_path / "index.html").exists()
    assert [artifact["type"] for artifact in result["artifacts"]] == [
        "DIFF_PREVIEW",
        "IMPLEMENT_RESULT",
        "COMMAND_OUTPUT",
    ]
    assert sys.executable

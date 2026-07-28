import sys

from app.graph.verify_command import VERIFY_ACTIVE_ENV, command_to_argv, run_verification_command


def test_command_to_argv_uses_current_python_executable():
    assert command_to_argv("python -m pytest")[:3] == [sys.executable, "-m", "pytest"]


def test_run_verification_command_reports_empty_command():
    result = run_verification_command("", timeout_seconds=5)

    assert result["passed"] is False
    assert result["stderr"] == "Verification command is empty"
    assert result["exit_code"] is None


def test_run_verification_command_captures_success():
    result = run_verification_command(
        "python -c \"print('ok')\"",
        timeout_seconds=5,
    )

    assert result["passed"] is True
    assert result["exit_code"] == 0
    assert result["stdout"] == "ok\n"
    assert result["stderr"] == ""
    assert result["timed_out"] is False
    assert result["cwd"]


def test_run_verification_command_uses_explicit_cwd(tmp_path):
    result = run_verification_command(
        "python -c \"import pathlib; print(pathlib.Path.cwd())\"",
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result["passed"] is True
    assert result["cwd"] == str(tmp_path.resolve())
    assert result["stdout"].strip() == str(tmp_path.resolve())


def test_run_verification_command_reports_invalid_cwd(tmp_path):
    missing = tmp_path / "missing"

    result = run_verification_command("python -c \"print('ok')\"", cwd=missing)

    assert result["passed"] is False
    assert result["cwd"] == str(missing.resolve())
    assert result["stderr"] == f"Verification cwd is not a directory: {missing.resolve()}"
    assert result["exit_code"] is None


def test_run_verification_command_captures_failure():
    result = run_verification_command(
        "python -c \"import sys; print('bad', file=sys.stderr); sys.exit(7)\"",
        timeout_seconds=5,
    )

    assert result["passed"] is False
    assert result["exit_code"] == 7
    assert result["stdout"] == ""
    assert result["stderr"] == "bad\n"
    assert result["timed_out"] is False


def test_run_verification_command_reports_timeout():
    result = run_verification_command(
        "python -c \"import time; time.sleep(2)\"",
        timeout_seconds=0.1,
    )

    assert result["passed"] is False
    assert result["exit_code"] is None
    assert result["timed_out"] is True


def test_run_verification_command_rejects_recursive_execution(monkeypatch):
    monkeypatch.setenv(VERIFY_ACTIVE_ENV, "1")

    result = run_verification_command("python -m pytest", timeout_seconds=5)

    assert result["passed"] is False
    assert result["exit_code"] is None
    assert VERIFY_ACTIVE_ENV in result["stderr"]

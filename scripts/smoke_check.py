import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

EXPECTED_ARTIFACT_TYPES = {
    "INTAKE_SUMMARY",
    "EXPLORE_REPORT",
    "IMPLEMENT_PLAN",
    "VERIFY_RESULT",
    "DELIVERY_REPORT",
}
_AUTH_TOKEN: str | None = None


class SmokeFailure(Exception):
    pass


def log_ok(message: str) -> None:
    print(f"[ok] {message}")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)


def decode_body(raw_body: bytes) -> Any:
    text = raw_body.decode("utf-8", errors="replace")
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def request_json(base_url: str, method: str, path: str, body: dict[str, Any] | None = None):
    url = base_url.rstrip("/") + path
    data = None
    headers = {}
    if _AUTH_TOKEN:
        headers["Authorization"] = f"Bearer {_AUTH_TOKEN}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, decode_body(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, decode_body(exc.read())
    except urllib.error.URLError as exc:
        raise SmokeFailure(f"Failed to connect to {url}: {exc}") from exc


def assert_status(label: str, actual: int, expected: int, body: Any) -> None:
    require(
        actual == expected,
        f"{label} expected HTTP {expected}, got {actual}: {body}",
    )


def check_live(base_url: str) -> None:
    status_code, body = request_json(base_url, "GET", "/live")
    assert_status("GET /live", status_code, 200, body)
    require(body == {"status": "alive"}, f"GET /live returned unexpected body: {body}")
    log_ok("/live returned 200 alive")


def check_health(base_url: str) -> None:
    check_live(base_url)
    status_code, body = request_json(base_url, "GET", "/health")
    assert_status("GET /health", status_code, 200, body)
    require(body == {"status": "ok"}, f"GET /health returned unexpected body: {body}")
    log_ok("/health returned 200 ok")


def ready_temporal_unavailable(body: Any) -> bool:
    if not isinstance(body, dict):
        return False
    checks = body.get("checks")
    if not isinstance(checks, dict):
        return False
    temporal = checks.get("temporal")
    if not isinstance(temporal, dict):
        return False
    return temporal.get("status") == "unavailable"


def worker_status(body: Any) -> str | None:
    if not isinstance(body, dict):
        return None
    checks = body.get("checks")
    if not isinstance(checks, dict):
        return None
    worker = checks.get("worker")
    if not isinstance(worker, dict):
        return None
    status = worker.get("status")
    return status if isinstance(status, str) else None


def check_ready_degraded(base_url: str) -> None:
    status_code, body = request_json(base_url, "GET", "/ready")
    assert_status("GET /ready", status_code, 503, body)
    require(isinstance(body, dict), f"GET /ready returned non-object body: {body}")
    require(body.get("status") == "not_ready", f"GET /ready body was not degraded: {body}")
    checks = body.get("checks", {})
    require(checks.get("sqlite", {}).get("status") == "ok", f"SQLite is not ok: {body}")
    require(ready_temporal_unavailable(body), f"Temporal is not unavailable: {body}")
    require(worker_status(body) in {"unavailable", "stale", "ok"}, f"Worker check missing: {body}")
    log_ok("/ready reported SQLite ok, Temporal unavailable, and worker status")


def check_ready_ok(base_url: str) -> None:
    status_code, body = request_json(base_url, "GET", "/ready")
    assert_status("GET /ready", status_code, 200, body)
    require(isinstance(body, dict), f"GET /ready returned non-object body: {body}")
    require(body.get("status") == "ready", f"GET /ready was not ready: {body}")
    checks = body.get("checks", {})
    require(checks.get("sqlite", {}).get("status") == "ok", f"SQLite is not ok: {body}")
    require(checks.get("temporal", {}).get("status") == "ok", f"Temporal is not ok: {body}")
    require(worker_status(body) in {"unavailable", "stale", "ok"}, f"Worker check missing: {body}")
    log_ok("/ready reported SQLite ok, Temporal ok, and worker status")


def get_or_create_project(args) -> str:
    status_code, body = request_json(args.base_url, "GET", "/projects")
    assert_status("GET /projects", status_code, 200, body)
    require(isinstance(body, list), f"GET /projects returned non-list body: {body}")
    for project in body:
        if not isinstance(project, dict):
            continue
        project_id = project.get("id")
        if project.get("name") == args.project_name and isinstance(project_id, str):
            log_ok(f"using existing project {project_id}")
            return project_id

    status_code, body = request_json(
        args.base_url,
        "POST",
        "/projects",
        {
            "name": args.project_name,
            "repo_path": args.project_repo_path,
            "description": "Smoke check project",
            "default_branch": args.project_default_branch,
        },
    )
    assert_status("POST /projects", status_code, 201, body)
    require(isinstance(body, dict), f"POST /projects returned non-object body: {body}")
    project_id = body.get("id")
    require(isinstance(project_id, str) and project_id, f"POST /projects did not return id: {body}")
    log_ok(f"created project {project_id}")
    return project_id


def create_task(base_url: str, project_id: str, title: str, description: str) -> str:
    status_code, body = request_json(
        base_url,
        "POST",
        f"/projects/{project_id}/tasks",
        {"title": title, "description": description},
    )
    assert_status(f"POST /projects/{project_id}/tasks", status_code, 201, body)
    require(
        isinstance(body, dict),
        f"POST /projects/{{project_id}}/tasks returned non-object body: {body}",
    )
    task_id = body.get("id")
    require(
        isinstance(task_id, str) and task_id,
        f"POST /projects/{{project_id}}/tasks did not return task id: {body}",
    )
    require(
        body.get("project_id") == project_id,
        f"New task was not project-scoped: {body}",
    )
    require(body.get("status") == "CREATED", f"New task was not CREATED: {body}")
    log_ok(f"created task {task_id}")
    return task_id


def start_task_degraded(base_url: str, task_id: str) -> None:
    status_code, body = request_json(base_url, "POST", f"/tasks/{task_id}/start")
    assert_status(f"POST /tasks/{task_id}/start", status_code, 503, body)
    require(isinstance(body, dict), f"/start returned non-object body: {body}")
    require(
        "Temporal" in str(body.get("detail")),
        f"/start failure was not Temporal-related: {body}",
    )
    log_ok("/start returned expected 503 while Temporal is unavailable")


def start_task_temporal(base_url: str, task_id: str) -> None:
    status_code, body = request_json(base_url, "POST", f"/tasks/{task_id}/start")
    assert_status(f"POST /tasks/{task_id}/start", status_code, 200, body)
    require(isinstance(body, dict), f"/start returned non-object body: {body}")
    require(body.get("status") == "QUEUED", f"/start did not queue the task: {body}")
    require(body.get("workflow_id") == f"task-{task_id}", f"unexpected workflow id: {body}")
    log_ok("/start queued Temporal workflow")


def get_task_detail(base_url: str, task_id: str) -> dict[str, Any]:
    status_code, body = request_json(base_url, "GET", f"/tasks/{task_id}")
    assert_status(f"GET /tasks/{task_id}", status_code, 200, body)
    require(isinstance(body, dict), f"task detail returned non-object body: {body}")
    return body


def artifact_types(detail: dict[str, Any]) -> set[str]:
    artifacts = detail.get("artifacts", [])
    require(isinstance(artifacts, list), f"task artifacts were not a list: {detail}")
    return {
        artifact.get("type")
        for artifact in artifacts
        if isinstance(artifact, dict) and isinstance(artifact.get("type"), str)
    }


def poll_for_success(
    base_url: str,
    task_id: str,
    timeout: float,
    interval: float,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_detail: dict[str, Any] | None = None
    while time.monotonic() <= deadline:
        detail = get_task_detail(base_url, task_id)
        last_detail = detail
        task = detail.get("task", {})
        task_status = task.get("status") if isinstance(task, dict) else None
        if task_status == "SUCCEEDED":
            log_ok("task reached SUCCEEDED")
            return detail
        if task_status == "FAILED":
            raise SmokeFailure(f"task failed: {detail}")
        time.sleep(interval)
    raise SmokeFailure(f"task did not reach SUCCEEDED before timeout: {last_detail}")


def maybe_poll_for_worker(
    base_url: str,
    task_id: str,
    timeout: float,
    interval: float,
) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    last_detail: dict[str, Any] | None = None
    while time.monotonic() <= deadline:
        detail = get_task_detail(base_url, task_id)
        last_detail = detail
        task = detail.get("task", {})
        task_status = task.get("status") if isinstance(task, dict) else None
        if task_status == "SUCCEEDED":
            log_ok("task reached SUCCEEDED")
            return detail
        if task_status == "FAILED":
            raise SmokeFailure(f"task failed: {detail}")
        time.sleep(interval)

    task = last_detail.get("task", {}) if last_detail else {}
    task_status = task.get("status") if isinstance(task, dict) else None
    require(
        task_status in {"QUEUED", "RUNNING"},
        f"task ended in unexpected status without worker completion: {last_detail}",
    )
    log_ok("Temporal is reachable; task did not complete, so the worker may not be running")
    return None


def check_expected_artifacts(detail: dict[str, Any]) -> None:
    actual = artifact_types(detail)
    missing = EXPECTED_ARTIFACT_TYPES - actual
    require(not missing, f"task is missing expected artifacts {sorted(missing)}: {detail}")
    log_ok("task detail contains expected graph artifacts")


def run_degraded(args) -> None:
    check_health(args.base_url)
    check_ready_degraded(args.base_url)
    project_id = get_or_create_project(args)
    task_id = create_task(args.base_url, project_id, args.title, args.description)
    start_task_degraded(args.base_url, task_id)


def run_temporal(args) -> str:
    check_health(args.base_url)
    check_ready_ok(args.base_url)
    project_id = get_or_create_project(args)
    task_id = create_task(args.base_url, project_id, args.title, args.description)
    start_task_temporal(args.base_url, task_id)
    detail = get_task_detail(args.base_url, task_id)
    task = detail.get("task", {})
    require(isinstance(task, dict), f"task detail missing task object: {detail}")
    require(task.get("status") in {"QUEUED", "RUNNING", "SUCCEEDED"}, f"unexpected task: {detail}")
    log_ok(f"task detail is readable with status {task.get('status')}")
    return task_id


def check_worker_ready(base_url: str) -> None:
    status_code, body = request_json(base_url, "GET", "/ready")
    assert_status("GET /ready", status_code, 200, body)
    require(worker_status(body) == "ok", f"Worker is not reporting ok: {body}")
    log_ok("/ready reported worker ok")


def run_worker(args) -> None:
    check_worker_ready(args.base_url)
    task_id = run_temporal(args)
    detail = poll_for_success(args.base_url, task_id, args.timeout, args.interval)
    check_expected_artifacts(detail)


def run_auto(args) -> None:
    check_health(args.base_url)
    ready_status, ready_body = request_json(args.base_url, "GET", "/ready")
    if ready_status == 503 and ready_temporal_unavailable(ready_body):
        log_ok("auto mode detected degraded API with Temporal unavailable")
        project_id = get_or_create_project(args)
        task_id = create_task(args.base_url, project_id, args.title, args.description)
        start_task_degraded(args.base_url, task_id)
        return

    assert_status("GET /ready", ready_status, 200, ready_body)
    require(isinstance(ready_body, dict), f"GET /ready returned non-object body: {ready_body}")
    require(ready_body.get("status") == "ready", f"GET /ready was not ready: {ready_body}")
    log_ok("auto mode detected Temporal-ready API")
    project_id = get_or_create_project(args)
    task_id = create_task(args.base_url, project_id, args.title, args.description)
    start_task_temporal(args.base_url, task_id)
    detail = maybe_poll_for_worker(args.base_url, task_id, args.timeout, args.interval)
    if detail is not None:
        check_expected_artifacts(detail)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Smoke-check the local task manager API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--expect",
        choices=["auto", "degraded", "temporal", "worker"],
        default="auto",
    )
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--title", default="Smoke task")
    parser.add_argument("--description", default="Run smoke check through the local MVP.")
    parser.add_argument("--project-name", default="Smoke Project")
    parser.add_argument("--project-repo-path", default=".")
    parser.add_argument("--project-default-branch", default="main")
    parser.add_argument(
        "--api-key",
        default=os.environ.get("TASK_MANAGER_SMOKE_API_KEY"),
        help="Bearer token for APIs protected by API_AUTH_ENABLED.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    global _AUTH_TOKEN
    _AUTH_TOKEN = args.api_key
    try:
        if args.expect == "degraded":
            run_degraded(args)
        elif args.expect == "temporal":
            run_temporal(args)
        elif args.expect == "worker":
            run_worker(args)
        else:
            run_auto(args)
    except SmokeFailure as exc:
        print(f"[fail] {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

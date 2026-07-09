# Verify

Use this skill to verify runtime behavior for this FastAPI task manager project.

## API-only changes

For changes reachable through the FastAPI API and not requiring Temporal execution:

1. Start the API against a disposable SQLite database:

```bash
rm -f /tmp/task_manager_verify.sqlite /tmp/task_manager_verify_uvicorn.log
SQLITE_PATH=/tmp/task_manager_verify.sqlite python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 > /tmp/task_manager_verify_uvicorn.log 2>&1
```

Run it in the background. Use another command to poll `http://127.0.0.1:8765/health` until it returns `200`.

2. Drive the affected HTTP endpoint with a real request. For task persistence/timestamp changes, use:

```bash
python - <<'PY'
import json
import urllib.request

base = "http://127.0.0.1:8765"
body = {"title": "Verify change", "description": "Observe runtime API behavior."}
req = urllib.request.Request(
    base + "/tasks",
    data=json.dumps(body).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req, timeout=5) as response:
    print(response.status)
    print(response.read().decode())
PY
```

3. Include at least one adjacent probe through the API, such as malformed JSON/body validation, a missing task id, or a start request while Temporal is unavailable.

4. Stop the background uvicorn task when done.

## Full workflow changes

If the change requires Temporal, follow the README local run steps: start `temporal server start-dev`, `python -m app.temporal_app.worker`, and the API, then run the flow via HTTP (`POST /tasks`, `POST /tasks/{task_id}/start`, and `GET /tasks/{task_id}`).

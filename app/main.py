from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import get_settings
from app.db.repository import TaskRepository
from app.db.schema import init_db
from app.observability.logging import configure_logging, log_event, log_exception


def create_app() -> FastAPI:
    settings = get_settings()
    logger = configure_logging(settings, component="api")
    log_event(logger, "api.startup.started", sqlite_path=settings.sqlite_path)
    try:
        init_db(settings.sqlite_path)
        log_event(logger, "api.database.initialized", sqlite_path=settings.sqlite_path)
        repository = TaskRepository(settings.sqlite_path, settings=settings)
        recovery = repository.recover_stale_work_item_plan_generation_attempts()
        log_event(logger, "api.work_item_plan_generation.recovered", **recovery)
        repository.ensure_builtin_workflow_definitions()
        log_event(logger, "api.workflow_definitions.initialized")
    except Exception:
        log_exception(logger, "api.startup.failed")
        raise
    app = FastAPI(title="Long-running Task Manager", version="0.1.0")
    log_event(logger, "api.app.created", title="Long-running Task Manager", version="0.1.0")
    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def hello_world() -> str:
        return """<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Hello World</title>
</head>
<body>
    <h1>Hello World</h1>
</body>
</html>"""

    app.include_router(router)
    return app


app = create_app()

from fastapi import FastAPI

from app.api.routes import router
from app.config import get_settings
from app.db.repository import TaskRepository
from app.db.schema import init_db


def create_app() -> FastAPI:
    settings = get_settings()
    init_db(settings.sqlite_path)
    TaskRepository(settings.sqlite_path).ensure_builtin_workflow_definitions()
    app = FastAPI(title="Long-running Task Manager", version="0.1.0")
    app.include_router(router)
    return app


app = create_app()

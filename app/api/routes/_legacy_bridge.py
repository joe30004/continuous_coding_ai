from collections.abc import Iterable

from fastapi import APIRouter

from app.api import routes_legacy


def router_for_paths(paths: Iterable[str]) -> APIRouter:
    selected_paths = set(paths)
    router = APIRouter()
    router.routes.extend(route for route in routes_legacy.router.routes if route.path in selected_paths)
    return router

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, status

from app.config import Settings
from app.db.repository import TaskRepository

SYSTEM_ROLE_ADMIN = "admin"
SYSTEM_ROLE_USER = "user"
PROJECT_ROLE_OWNER = "owner"
PROJECT_ROLE_MAINTAINER = "maintainer"
PROJECT_ROLE_REVIEWER = "reviewer"
PROJECT_ROLE_VIEWER = "viewer"
PROJECT_ROLE_AUTOMATION = "automation"

_PROJECT_ROLE_RANK = {
    PROJECT_ROLE_VIEWER: 10,
    PROJECT_ROLE_REVIEWER: 20,
    PROJECT_ROLE_MAINTAINER: 30,
    PROJECT_ROLE_AUTOMATION: 30,
    PROJECT_ROLE_OWNER: 40,
}


@dataclass(frozen=True)
class AuthenticatedUser:
    id: str
    display_name: str
    email: str | None = None
    external_id: str | None = None
    role: str = SYSTEM_ROLE_USER
    authenticated: bool = True

    @property
    def is_admin(self) -> bool:
        return self.role == SYSTEM_ROLE_ADMIN

    @property
    def audit_display(self) -> str:
        if self.email:
            return f"{self.display_name} <{self.email}>"
        return self.display_name


def _bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization")
    if authorization:
        scheme, _separator, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value:
            return value.strip()
    api_key = request.headers.get("x-api-key")
    return api_key.strip() if api_key else None


def _dev_principal(settings: Settings) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=settings.api_bootstrap_admin_user_id,
        display_name=settings.api_bootstrap_admin_display_name,
        email=settings.api_bootstrap_admin_email or None,
        role=SYSTEM_ROLE_ADMIN,
        authenticated=False,
    )


def authenticate_request(
    request: Request,
    settings: Settings,
    repository: TaskRepository,
) -> AuthenticatedUser:
    if not settings.api_auth_enabled:
        return _dev_principal(settings)

    if settings.api_trusted_identity_headers_enabled:
        header_user_id = request.headers.get("x-task-manager-user-id")
        if header_user_id:
            principal = AuthenticatedUser(
                id=header_user_id.strip(),
                display_name=(
                    request.headers.get("x-task-manager-user-name")
                    or request.headers.get("x-task-manager-user-email")
                    or header_user_id
                ).strip(),
                email=(request.headers.get("x-task-manager-user-email") or "").strip() or None,
                external_id=header_user_id.strip(),
                role=(request.headers.get("x-task-manager-user-role") or SYSTEM_ROLE_USER).strip()
                or SYSTEM_ROLE_USER,
            )
            repository.upsert_user(
                user_id=principal.id,
                display_name=principal.display_name,
                email=principal.email,
                external_id=principal.external_id,
                role=principal.role,
            )
            return principal

    token = _bearer_token(request)
    if settings.api_dev_token and token and secrets.compare_digest(token, settings.api_dev_token):
        principal = AuthenticatedUser(
            id=settings.api_bootstrap_admin_user_id,
            display_name=settings.api_bootstrap_admin_display_name,
            email=settings.api_bootstrap_admin_email or None,
            role=SYSTEM_ROLE_ADMIN,
        )
        repository.upsert_user(
            user_id=principal.id,
            display_name=principal.display_name,
            email=principal.email,
            external_id=principal.external_id,
            role=principal.role,
        )
        return principal

    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


def require_system_admin(principal: AuthenticatedUser) -> None:
    if principal.is_admin:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin permission required")


def require_project_role(
    repository: TaskRepository,
    principal: AuthenticatedUser,
    project_id: str | None,
    required_role: str,
) -> None:
    if not repository.settings.api_auth_enabled or principal.is_admin:
        return
    if not project_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Project permission required")
    membership = repository.get_project_membership(project_id, principal.id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Project permission required")
    current_rank = _PROJECT_ROLE_RANK.get(membership.role, 0)
    required_rank = _PROJECT_ROLE_RANK.get(required_role, 0)
    if current_rank < required_rank:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Project permission required")


def audit_event(
    repository: TaskRepository,
    principal: AuthenticatedUser,
    *,
    action: str,
    target_type: str,
    target_id: str | None = None,
    project_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
    request_id: str | None = None,
    status_value: str = "succeeded",
) -> None:
    repository.record_audit_event(
        actor_user_id=principal.id if principal.authenticated else None,
        actor_display=principal.audit_display,
        action=action,
        target_type=target_type,
        target_id=target_id,
        project_id=project_id,
        before=before,
        after=after,
        reason=reason,
        request_id=request_id,
        status=status_value,
    )

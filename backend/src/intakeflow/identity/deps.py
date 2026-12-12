import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.audit.service import Actor, record_independent
from intakeflow.core.config import Settings, get_settings
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.identity import tokens
from intakeflow.identity.models import Role, RolePermission, User, UserRole
from intakeflow.identity.permissions import Permission


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    display_name: str
    roles: frozenset[str]
    permissions: frozenset[str]

    @property
    def actor(self) -> Actor:
        return Actor("user", str(self.user_id), self.tenant_id)

    def has(self, permission: Permission) -> bool:
        return permission.value in self.permissions


def _unauthorized() -> AppError:
    return AppError(401, "unauthenticated", "Authentication required")


def load_grants(session: Session, user_id: uuid.UUID) -> tuple[frozenset[str], frozenset[str]]:
    rows = session.execute(
        select(Role.name, RolePermission.permission_code)
        .select_from(UserRole)
        .join(Role, Role.id == UserRole.role_id)
        .outerjoin(RolePermission, RolePermission.role_id == Role.id)
        .where(UserRole.user_id == user_id)
    ).all()
    return frozenset(r[0] for r in rows), frozenset(r[1] for r in rows if r[1])


def get_principal(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    """Identity, tenant and grants come only from the verified token and the database.

    Nothing in a request body or query string can influence them.
    """
    if settings.auth_mode == "disabled" or not authorization:
        raise _unauthorized()
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized()
    try:
        user_id = tokens.verify(token, settings.auth_secret.get_secret_value())
    except tokens.InvalidToken as exc:
        raise _unauthorized() from exc
    user = session.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized()
    roles, permissions = load_grants(session, user.id)
    return Principal(user.id, user.tenant_id, user.email, user.display_name, roles, permissions)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def route_template(request: Request) -> str:
    """The request path with path-parameter values replaced by their names, so
    audit rows record which endpoint was attempted, not which entity IDs."""
    by_value = {str(v): k for k, v in request.path_params.items()}
    return "/".join(
        f"{{{by_value[seg]}}}" if seg in by_value else seg for seg in request.url.path.split("/")
    )


def require(permission: Permission) -> Callable[..., Principal]:
    """Dependency factory: the endpoint runs only if the principal holds `permission`.

    Denials are audited in their own transaction (the request's transaction
    rolls back on the error) and the response does not say which permission
    was missing beyond its code.
    """

    def dependency(request: Request, principal: CurrentPrincipal) -> Principal:
        if not principal.has(permission):
            record_independent(
                principal.actor,
                "authz.denied",
                outcome="denied",
                reason_code="missing_permission",
                details={
                    "permission": permission.value,
                    "method": request.method,
                    "route": route_template(request),
                },
            )
            raise AppError(403, "forbidden", "You do not have permission to perform this action")
        return principal

    # docs/reference/endpoints.md reads the permission from here (intakeflow.docsgen).
    setattr(dependency, "permission", permission)  # noqa: B010
    return dependency

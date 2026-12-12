import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.identity.deps import Principal, load_grants, require
from intakeflow.identity.models import Role, User, UserRole
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned

router = APIRouter(tags=["identity"])


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    is_active: bool
    roles: list[str]


class RoleOut(BaseModel):
    name: str
    description: str


def _out(session: Session, user: User) -> UserOut:
    roles, _ = load_grants(session, user.id)
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_active=user.is_active,
        roles=sorted(roles),
    )


@router.get("/users", response_model=list[UserOut])
def list_users(
    session: Annotated[Session, Depends(get_session)],
    principal: Annotated[Principal, Depends(require(P.USERS_READ))],
) -> list[UserOut]:
    users = session.scalars(
        select(User).where(User.tenant_id == principal.tenant_id).order_by(User.email)
    )
    return [_out(session, u) for u in users]


@router.get("/roles", response_model=list[RoleOut])
def list_roles(
    session: Annotated[Session, Depends(get_session)],
    _: Annotated[Principal, Depends(require(P.USERS_READ))],
) -> list[RoleOut]:
    return [
        RoleOut(name=r.name, description=r.description)
        for r in session.scalars(select(Role).order_by(Role.name))
    ]


class SetRolesRequest(BaseModel):
    roles: list[str] = Field(max_length=10)
    reason: str = Field(min_length=3, max_length=500)


@router.put("/users/{user_id}/roles", response_model=UserOut)
def set_roles(
    user_id: uuid.UUID,
    body: SetRolesRequest,
    session: Annotated[Session, Depends(get_session)],
    principal: Annotated[Principal, Depends(require(P.USERS_MANAGE))],
) -> UserOut:
    user = get_owned(session, User, user_id, principal)
    wanted = set(body.roles)
    roles = {r.name: r for r in session.scalars(select(Role).where(Role.name.in_(wanted)))}
    unknown = wanted - roles.keys()
    if unknown:
        raise AppError(422, "unknown_role", "Unknown role", ", ".join(sorted(unknown)))
    if user.id == principal.user_id and "administrator" not in wanted:
        raise AppError(422, "self_lockout", "You cannot remove your own administrator role")
    before, _ = load_grants(session, user.id)
    session.query(UserRole).filter(UserRole.user_id == user.id).delete()
    session.add_all(UserRole(user_id=user.id, role_id=r.id) for r in roles.values())
    session.flush()
    audit.record(
        session,
        principal.actor,
        "user.roles_changed",
        entity_type="user",
        entity_id=user.id,
        from_state=",".join(sorted(before)) or None,
        to_state=",".join(sorted(wanted)) or None,
        reason_code="admin_change",
        details={"reason": body.reason},
    )
    return _out(session, user)

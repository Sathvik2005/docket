"""Sync the code-defined permission catalog and built-in roles into the database."""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from intakeflow.identity.models import PermissionRow, Role, RolePermission
from intakeflow.identity.permissions import BUILTIN_ROLES, Permission


def sync_catalog(session: Session) -> None:
    existing = set(session.scalars(select(PermissionRow.code)))
    for perm in Permission:
        if perm.value not in existing:
            session.add(PermissionRow(code=perm.value))
    session.flush()
    for name, (description, perms) in BUILTIN_ROLES.items():
        role = session.scalar(select(Role).where(Role.name == name))
        if role is None:
            role = Role(name=name, description=description)
            session.add(role)
            session.flush()
        role.description = description
        # Built-in roles are defined in code; the database mirrors them exactly.
        session.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
        session.add_all(RolePermission(role_id=role.id, permission_code=p.value) for p in perms)
    session.flush()

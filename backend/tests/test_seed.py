from sqlalchemy import func, select

from docket.core.db import get_sessionmaker
from docket.identity.models import RolePermission, User, UserRole
from docket.identity.permissions import BUILTIN_ROLES
from docket.seed import seed


def test_seed_is_idempotent(env: None) -> None:
    for _ in range(2):
        with get_sessionmaker().begin() as s:
            seed(s)
    with get_sessionmaker()() as s:
        assert s.scalar(select(func.count()).select_from(User)) == 6
        assert s.scalar(select(func.count()).select_from(UserRole)) == 7
        expected = sum(len(p) for _, p in BUILTIN_ROLES.values())
        assert s.scalar(select(func.count()).select_from(RolePermission)) == expected

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.config import Settings, get_settings
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.identity import tokens
from intakeflow.identity.deps import CurrentPrincipal
from intakeflow.identity.models import Tenant, User

router = APIRouter(tags=["identity"])


class MeResponse(BaseModel):
    user_id: str
    email: str
    display_name: str
    tenant_id: str
    roles: list[str]
    permissions: list[str]


@router.get("/me", response_model=MeResponse)
def me(principal: CurrentPrincipal) -> MeResponse:
    return MeResponse(
        user_id=str(principal.user_id),
        email=principal.email,
        display_name=principal.display_name,
        tenant_id=str(principal.tenant_id),
        roles=sorted(principal.roles),
        permissions=sorted(principal.permissions),
    )


class DevTokenRequest(BaseModel):
    tenant: str
    email: EmailStr


class DevTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 (OAuth token type, not a secret)
    expires_in: int


@router.post("/auth/dev-token", response_model=DevTokenResponse)
def dev_token(
    body: DevTokenRequest,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> DevTokenResponse:
    """Local-only sign-in for seeded fictional users. Not a production mechanism."""
    if settings.auth_mode != "local" or settings.environment not in ("local", "test"):
        raise AppError(404, "not_found", "Not found")
    user = session.scalar(
        select(User).join(Tenant).where(Tenant.slug == body.tenant, User.email == body.email)
    )
    if user is None or not user.is_active:
        # Same response for unknown tenant and unknown user.
        raise AppError(401, "unauthenticated", "Unknown user")
    token = tokens.issue(
        user.id, settings.auth_secret.get_secret_value(), settings.auth_token_ttl_s
    )
    return DevTokenResponse(access_token=token, expires_in=settings.auth_token_ttl_s)

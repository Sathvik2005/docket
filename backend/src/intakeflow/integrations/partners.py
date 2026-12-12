"""Partner lookup, secret resolution, and the fictional demo partner."""

import logging
import os
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.audit.service import Actor
from intakeflow.integrations.models import Partner

log = logging.getLogger(__name__)

SECRET_REF_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,99}$")

# Fictional broker used by the local demo and tests. Its webhook secret is read from
# this environment variable; nothing secret is stored in the database or the repo.
DEMO_PARTNERS: dict[str, list[tuple[str, str, str]]] = {
    "acme-insurance": [
        (
            "northwind-broker",
            "Northwind Brokerage (fictional)",
            "INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET",
        )
    ],
}


@dataclass(frozen=True)
class PartnerSubmitter:
    """A partner acting as the submitter of a document version (no user row)."""

    tenant_id: uuid.UUID
    slug: str
    user_id: uuid.UUID | None = None

    @property
    def actor(self) -> Actor:
        return Actor("partner", self.slug, self.tenant_id)


def resolve_secret(ref: str | None, min_length: int) -> str | None:
    """The secret value for a reference, or None when unset, malformed or too weak."""
    if not ref or not SECRET_REF_PATTERN.match(ref):
        return None
    value = os.environ.get(ref)
    if not value or len(value) < min_length or value.startswith("change-me"):
        log.error("webhook_secret_unavailable", extra={"secret_ref": ref})
        return None
    return value


def by_slug(session: Session, slug: str) -> Partner | None:
    return session.scalar(select(Partner).where(Partner.slug == slug))


def seed_demo_partners(session: Session, tenant_id: uuid.UUID, tenant_slug: str) -> None:
    for slug, name, secret_ref in DEMO_PARTNERS.get(tenant_slug, []):
        if by_slug(session, slug) is None:
            session.add(
                Partner(
                    tenant_id=tenant_id,
                    slug=slug,
                    name=name,
                    inbound_hmac_secret_ref=secret_ref,
                    is_enabled=True,
                )
            )
    session.flush()

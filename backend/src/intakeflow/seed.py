"""Seed data: `python -m intakeflow.seed [--catalog-only]`. Idempotent.

The permission catalog is always synced. Demo tenants and users are
fictional and only created when the environment is local or test.
"""

import argparse
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

import intakeflow.models  # noqa: F401  (register every table)
from intakeflow.audit.service import Actor
from intakeflow.core.config import get_settings
from intakeflow.core.db import get_sessionmaker
from intakeflow.core.logging import configure_logging
from intakeflow.delivery.service import seed_demo_destination
from intakeflow.identity.catalog import sync_catalog
from intakeflow.identity.models import Role, Tenant, User, UserRole
from intakeflow.integrations.partners import seed_demo_partners
from intakeflow.mortgage.schemas import MORTGAGE_SCHEMAS
from intakeflow.mortgage.service import seed_programs
from intakeflow.schemas import service as schema_service
from intakeflow.schemas.defaults import DEFAULT_SCHEMAS
from intakeflow.schemas.models import SchemaDefinition
from intakeflow.schemas.spec import SchemaSpec

log = logging.getLogger(__name__)

DEMO_TENANTS: dict[str, tuple[str, list[tuple[str, str, list[str]]]]] = {
    "acme-insurance": (
        "Acme Mutual Insurance (fictional)",
        [
            ("admin@acme.example", "Avery Admin", ["administrator"]),
            ("intake@acme.example", "Indra Intake", ["intake_operator"]),
            ("reviewer@acme.example", "Riley Reviewer", ["reviewer"]),
            ("senior.reviewer@acme.example", "Sam Senior", ["senior_reviewer"]),
            ("integrations@acme.example", "Ines Integrations", ["integration_operator"]),
        ],
    ),
    # A second tenant exists to demonstrate and test tenant isolation.
    "globex-claims": (
        "Globex Claims Services (fictional)",
        [("reviewer@globex.example", "Gale Globex", ["reviewer", "intake_operator"])],
    ),
}


def seed_demo(session: Session) -> None:
    roles = {r.name: r for r in session.scalars(select(Role))}
    for slug, (name, users) in DEMO_TENANTS.items():
        tenant = session.scalar(select(Tenant).where(Tenant.slug == slug))
        if tenant is None:
            tenant = Tenant(slug=slug, name=name)
            session.add(tenant)
            session.flush()
        for email, display, role_names in users:
            user = session.scalar(
                select(User).where(User.tenant_id == tenant.id, User.email == email)
            )
            if user is None:
                user = User(tenant_id=tenant.id, email=email, display_name=display)
                session.add(user)
                session.flush()
            held = set(session.scalars(select(UserRole.role_id).where(UserRole.user_id == user.id)))
            for rn in role_names:
                if roles[rn].id not in held:
                    session.add(UserRole(user_id=user.id, role_id=roles[rn].id))
        seed_schemas(session, tenant)
        seed_programs(session, tenant.id)
        seed_demo_partners(session, tenant.id, slug)
        seed_demo_destination(session, tenant.id, slug)
    session.flush()


def seed_schemas(session: Session, tenant: Tenant) -> None:
    """Create and activate default schemas for document types the tenant doesn't have yet."""
    have = set(
        session.scalars(
            select(SchemaDefinition.document_type).where(SchemaDefinition.tenant_id == tenant.id)
        )
    )
    actor = Actor.system(tenant.id)
    for raw in [*DEFAULT_SCHEMAS, *MORTGAGE_SCHEMAS]:
        spec = SchemaSpec.model_validate(raw)
        if spec.document_type in have:
            continue
        version = schema_service.create_draft(session, tenant.id, actor, None, spec)
        schema_service.activate(session, actor, None, version)


def seed(session: Session, demo: bool = True) -> None:
    sync_catalog(session)
    if demo:
        seed_demo(session)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog-only", action="store_true")
    args = parser.parse_args()
    configure_logging()
    settings = get_settings()
    demo = not args.catalog_only and settings.environment in ("local", "test")
    with get_sessionmaker().begin() as session:
        seed(session, demo=demo)
    log.info("seed_complete", extra={"demo_data": demo})


if __name__ == "__main__":
    main()

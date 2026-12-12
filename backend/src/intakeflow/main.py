from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import intakeflow.models  # noqa: F401  (register every table)
from intakeflow import __version__
from intakeflow.api import (
    ai_studio,
    audit,
    deliveries,
    documents,
    health,
    improvement,
    me,
    mortgage,
    mortgage_events,
    mortgage_governance,
    mortgage_rules,
    operations,
    results,
    reviews,
    schemas,
    trace,
    users,
)
from intakeflow.core.config import get_settings
from intakeflow.core.correlation import HEADER, CorrelationIdMiddleware
from intakeflow.core.errors import install_error_handlers
from intakeflow.core.logging import configure_logging
from intakeflow.integrations import events_router, partners_router, webhooks_router

API_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="IntakeFlow",
        version=__version__,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", HEADER, "Idempotency-Key", "If-Match"],
        expose_headers=[HEADER],
    )
    # Outermost, so every response (including CORS and error responses) carries the ID.
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(me.router, prefix=API_PREFIX)
    app.include_router(users.router, prefix=API_PREFIX)
    app.include_router(audit.router, prefix=API_PREFIX)
    app.include_router(documents.router, prefix=API_PREFIX)
    app.include_router(schemas.router, prefix=API_PREFIX)
    app.include_router(results.router, prefix=API_PREFIX)
    app.include_router(trace.router, prefix=API_PREFIX)
    app.include_router(reviews.router, prefix=API_PREFIX)
    app.include_router(webhooks_router, prefix=API_PREFIX)
    app.include_router(events_router, prefix=API_PREFIX)
    app.include_router(partners_router, prefix=API_PREFIX)
    app.include_router(deliveries.router, prefix=API_PREFIX)
    app.include_router(deliveries.demo_router, prefix=API_PREFIX)
    app.include_router(operations.router, prefix=API_PREFIX)
    app.include_router(mortgage.router, prefix=API_PREFIX)
    app.include_router(mortgage_events.router, prefix=API_PREFIX)
    app.include_router(mortgage_rules.router, prefix=API_PREFIX)
    app.include_router(mortgage_governance.router, prefix=API_PREFIX)
    app.include_router(ai_studio.router, prefix=API_PREFIX)
    app.include_router(improvement.router, prefix=API_PREFIX)
    if settings.environment in ("local", "test"):
        # The simulated downstream partner exists only for local demos and tests.
        from intakeflow import partner_sim

        app.include_router(partner_sim.router, prefix="/sim/partner")
    return app

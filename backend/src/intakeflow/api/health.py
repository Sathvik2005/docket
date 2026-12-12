"""Liveness and readiness.

/health answers "is the process alive" and never touches dependencies, so an
orchestrator doesn't restart healthy API pods during a database outage.

/ready answers "can this instance accept work". Accepting work needs the
database (state, jobs and outbox all live there) and writable storage.
Redis only wakes workers early; without it they poll, so it is reported as
"degraded" and does not make the instance unready (see docs/design/02).
"""

import logging
import os
import tempfile
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from intakeflow import __version__
from intakeflow.core.config import Settings, get_settings
from intakeflow.core.db import get_engine, ping
from intakeflow.core.redis import get_redis

router = APIRouter(tags=["operations"])
log = logging.getLogger(__name__)

CheckStatus = Literal["ok", "fail", "degraded"]


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


def _check_database(engine: Engine) -> dict[str, Any]:
    try:
        ping(engine)
        return {"status": "ok", "required": True}
    except SQLAlchemyError as exc:
        log.warning("readiness_database_failed", extra={"error_type": type(exc).__name__})
        return {"status": "fail", "required": True, "error": "database_unreachable"}


def _check_storage(settings: Settings) -> dict[str, Any]:
    try:
        settings.storage_dir.mkdir(parents=True, exist_ok=True)
        fd, path = tempfile.mkstemp(dir=settings.storage_dir, prefix=".ready-")
        os.close(fd)
        os.unlink(path)
        return {"status": "ok", "required": True}
    except OSError as exc:
        log.warning("readiness_storage_failed", extra={"error_type": type(exc).__name__})
        return {"status": "fail", "required": True, "error": "storage_not_writable"}


def _check_redis(client: Redis) -> dict[str, Any]:
    try:
        client.ping()
        return {"status": "ok", "required": False}
    except (RedisError, OSError) as exc:
        log.warning("readiness_redis_degraded", extra={"error_type": type(exc).__name__})
        return {
            "status": "degraded",
            "required": False,
            "error": "redis_unreachable",
            "impact": "workers fall back to polling; no work is lost",
        }


@router.get("/ready")
def ready(
    settings: Annotated[Settings, Depends(get_settings)],
    engine: Annotated[Engine, Depends(get_engine)],
    redis_client: Annotated[Redis, Depends(get_redis)],
) -> JSONResponse:
    checks = {
        "database": _check_database(engine),
        "storage": _check_storage(settings),
        "redis": _check_redis(redis_client),
    }
    required_ok = all(c["status"] == "ok" for c in checks.values() if c["required"])
    degraded = any(c["status"] != "ok" for c in checks.values() if not c["required"])
    status: CheckStatus = ("degraded" if degraded else "ok") if required_ok else "fail"
    return JSONResponse(
        {"status": status, "checks": checks}, status_code=200 if required_ok else 503
    )

"""RFC 9457 problem-details responses that never leak internals."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError
from starlette.exceptions import HTTPException

from intakeflow.core.correlation import get_correlation_id

log = logging.getLogger(__name__)


def problem(
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"https://intakeflow.local/problems/{code}",
        "title": title,
        "status": status,
        "code": code,
        "detail": detail,
        "correlation_id": get_correlation_id(),
        **(extra or {}),
    }
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


class AppError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(title)
        self.status, self.code, self.title, self.detail = status, code, title, detail
        self.extra = extra


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return problem(exc.status, exc.code, exc.title, exc.detail, exc.extra)

    @app.exception_handler(HTTPException)
    async def _http_error(_: Request, exc: HTTPException) -> JSONResponse:
        resp = problem(exc.status_code, f"http_{exc.status_code}", str(exc.detail))
        if exc.headers:
            resp.headers.update(exc.headers)
        return resp

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations and messages only; input values are dropped so payloads aren't echoed.
        errors = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return problem(
            422, "validation_failed", "Request validation failed", extra={"errors": errors}
        )

    @app.exception_handler(OperationalError)
    async def _db_unavailable(_: Request, exc: OperationalError) -> JSONResponse:
        log.error("database_unavailable", extra={"error_type": type(exc.orig).__name__})
        return problem(503, "database_unavailable", "The database is temporarily unavailable")

    @app.exception_handler(DBAPIError)
    async def _db_error(_: Request, exc: DBAPIError) -> JSONResponse:
        log.error("database_error", extra={"error_type": type(exc.orig).__name__})
        return problem(500, "internal_error", "Internal server error")

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error", extra={"error_type": type(exc).__name__})
        return problem(500, "internal_error", "Internal server error")

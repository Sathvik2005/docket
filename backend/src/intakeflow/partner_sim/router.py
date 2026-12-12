"""HTTP surface of the simulated claims-management partner (mounted at /sim/partner).

Request handling order for POST /claims (docs/partner-sim.md):
  configured? -> authenticated? -> Idempotency-Key well-formed? -> body size
  -> injected pre-commit fault? -> optional delay -> JSON + record validation
  -> idempotent accept (one transaction) -> injected post-commit fault.
"""

import asyncio
import hmac
import json
import logging
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.errors import problem
from intakeflow.partner_sim import service
from intakeflow.partner_sim.schemas import (
    CLAIM_NUMBER_PATTERN,
    IDEMPOTENCY_KEY_PATTERN,
    PRE_COMMIT_FAULTS,
    ClaimSubmission,
    ScenarioMode,
    ScenarioRequest,
    ScenarioView,
    StatusView,
)
from intakeflow.partner_sim.settings import (
    fault_injection_allowed,
    get_sim_settings,
    status_endpoint_allowed,
)

router = APIRouter(tags=["simulated partner"])
log = logging.getLogger(__name__)
_KEY = re.compile(IDEMPOTENCY_KEY_PATTERN)
REPLAY_HEADER = "Idempotent-Replayed"


class _TruncatedResponse(Response):
    """Simulated transport failure: send a status line and part of the body, then stop.

    The server closes the connection with the body incomplete, which an HTTP client sees as a
    protocol/transport error (httpx: RemoteProtocolError), not as an HTTP status.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json"), (b"content-length", b"512")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"claim_num', "more_body": True})


def _unauthorized() -> JSONResponse:
    resp = problem(401, "unauthorized", "Missing or invalid partner credentials")
    resp.headers["WWW-Authenticate"] = "Bearer"
    return resp


def _authenticate(authorization: str | None) -> JSONResponse | None:
    token = get_sim_settings().api_token
    if token is None:
        return problem(
            503,
            "partner_sim_not_configured",
            "Simulated partner is not configured",
            "Set INTAKEFLOW_PARTNER_SIM_API_TOKEN.",
        )
    scheme, _, presented = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        presented.strip().encode(), token.get_secret_value().encode()
    ):
        return _unauthorized()
    return None


def require_status_endpoint() -> None:
    """Runs before body validation, so a disabled endpoint can't be probed via 422s."""
    if not status_endpoint_allowed():
        raise HTTPException(404, "Not Found")


def require_fault_injection() -> None:
    if not fault_injection_allowed():
        raise HTTPException(404, "Not Found")


def _fault_response(fault: service.Fault) -> Response:
    cfg = fault.config
    match fault.mode:
        case ScenarioMode.RATE_LIMITED:
            resp = problem(429, "rate_limited", "Too many requests")
            resp.headers["Retry-After"] = str(cfg["retry_after_s"])
            return resp
        case ScenarioMode.OUTAGE:
            resp = problem(503, "partner_unavailable", "Claims service temporarily unavailable")
            resp.headers["Retry-After"] = str(cfg["retry_after_s"])
            return resp
        case ScenarioMode.SERVER_ERROR:
            return problem(cfg["status_code"], "partner_error", "Claims service error")
        case ScenarioMode.AUTH_FAILURE:
            return _unauthorized()
        case _:
            return _TruncatedResponse()


def _status_of(resp: Response) -> int | None:
    return None if isinstance(resp, _TruncatedResponse) else resp.status_code


@router.post("/claims", status_code=201)
async def submit_claim(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> Response:
    settings = get_sim_settings()
    cid = get_correlation_id()

    def reject(outcome: str, resp: Response, key: str | None = None) -> Response:
        service.record_request(
            outcome=outcome, status_code=_status_of(resp), idempotency_key=key, correlation_id=cid
        )
        return resp

    if (denied := _authenticate(authorization)) is not None:
        if denied.status_code == 503:
            return denied
        return reject("unauthorized", denied)
    if idempotency_key is None:
        return reject(
            "bad_idempotency_key",
            problem(400, "idempotency_key_required", "Idempotency-Key header is required"),
        )
    if not _KEY.fullmatch(idempotency_key):
        return reject(
            "bad_idempotency_key",
            problem(
                400,
                "idempotency_key_invalid",
                "Idempotency-Key must be 8-128 characters of A-Z a-z 0-9 . _ : -",
            ),
        )
    key = idempotency_key

    raw = await request.body()
    if len(raw) > settings.max_body_bytes:
        return reject("payload_too_large", problem(413, "payload_too_large", "Body too large"), key)

    fault = await run_in_threadpool(service.take_fault) if fault_injection_allowed() else None
    mode = fault.mode.value if fault else None
    if fault is not None:
        log.info("partner_sim_fault_injected", extra={"mode": mode, "idempotency_key": key})
        if fault.mode in PRE_COMMIT_FAULTS:
            resp = _fault_response(fault)
            await run_in_threadpool(
                lambda: service.record_request(
                    outcome="fault",
                    status_code=_status_of(resp),
                    idempotency_key=key,
                    scenario_mode=mode,
                    correlation_id=cid,
                )
            )
            return resp
        if fault.mode == ScenarioMode.SLOW:
            await asyncio.sleep(_delay_s(fault))

    try:
        parsed: Any = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return reject("invalid_json", problem(400, "invalid_json", "Body is not valid JSON"), key)
    try:
        claim = ClaimSubmission.model_validate(parsed)
    except ValidationError as exc:
        # Locations and messages only; never echo submitted values.
        errors = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return reject(
            "invalid_body",
            problem(422, "validation_failed", "Claim record is invalid", extra={"errors": errors}),
            key,
        )

    sha = service.canonical_sha256(parsed)
    result = await run_in_threadpool(
        lambda: service.submit_claim(
            idempotency_key=key,
            request_sha256=sha,
            claim=claim,
            correlation_id=cid,
            scenario_mode=mode,
        )
    )
    log.info(
        "partner_sim_claim",
        extra={"outcome": result.outcome, "idempotency_key": key, "scenario_mode": mode},
    )
    if result.outcome == "conflict":
        return problem(
            409,
            "idempotency_key_reused",
            "Idempotency-Key was already used with a different request body",
        )

    if fault is not None and fault.mode == ScenarioMode.INVALID_RESPONSE:
        # The claim is committed; the caller just can't read the answer.
        return Response(
            b'{"claim_number": "SIM-', status_code=result.status, media_type="application/json"
        )
    if fault is not None and fault.mode == ScenarioMode.COMMIT_THEN_TIMEOUT:
        await asyncio.sleep(_delay_s(fault))

    headers = {REPLAY_HEADER: "true"} if result.outcome == "replayed" else {}
    return JSONResponse(result.body, status_code=result.status, headers=headers)


def _delay_s(fault: service.Fault) -> float:
    return min(int(fault.config["delay_ms"]), get_sim_settings().max_delay_ms) / 1000


@router.get("/claims/{claim_number}")
async def get_claim(
    claim_number: Annotated[str, Path(pattern=CLAIM_NUMBER_PATTERN)],
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    if (denied := _authenticate(authorization)) is not None:
        return denied
    found = await run_in_threadpool(service.get_claim, claim_number)
    if found is None:
        return problem(404, "claim_not_found", "No claim with that number")
    return JSONResponse(json.loads(json.dumps(found, default=_iso)))


def _iso(v: Any) -> str:
    return str(v.isoformat()).replace("+00:00", "Z")


@router.get("/_status", response_model=StatusView, dependencies=[Depends(require_status_endpoint)])
async def get_status(
    authorization: Annotated[str | None, Header()] = None,
    external_document_id: Annotated[str | None, Query(max_length=128)] = None,
    idempotency_key: Annotated[str | None, Query(pattern=IDEMPOTENCY_KEY_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Any:
    """Test-only receipts for automated evidence and reconciliation. local/test only."""
    if (denied := _authenticate(authorization)) is not None:
        return denied
    return await run_in_threadpool(
        lambda: service.status(
            fault_injection_enabled=fault_injection_allowed(),
            external_document_id=external_document_id,
            idempotency_key=idempotency_key,
            limit=limit,
        )
    )


@router.get(
    "/_scenario",
    response_model=ScenarioView | None,
    dependencies=[Depends(require_fault_injection)],
)
async def read_scenario(authorization: Annotated[str | None, Header()] = None) -> Any:
    if (denied := _authenticate(authorization)) is not None:
        return denied
    return await run_in_threadpool(service.get_scenario)


@router.put(
    "/_scenario",
    response_model=ScenarioView | None,
    dependencies=[Depends(require_fault_injection)],
)
async def put_scenario(
    body: ScenarioRequest, authorization: Annotated[str | None, Header()] = None
) -> Any:
    """Fault injection. 404 unless environment is local/test AND it is enabled."""
    if (denied := _authenticate(authorization)) is not None:
        return denied
    if body.delay_ms > get_sim_settings().max_delay_ms:
        return problem(
            422,
            "validation_failed",
            "Scenario is invalid",
            extra={"errors": [{"loc": ["body", "delay_ms"], "msg": "exceeds max_delay_ms"}]},
        )
    view = await run_in_threadpool(service.set_scenario, body)
    log.info("partner_sim_scenario_set", extra={"mode": body.mode.value})
    return view

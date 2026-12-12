"""Partner-side business logic: idempotent claim acceptance and fault scenarios.

All functions are synchronous and own their transaction; the router calls them in a
thread pool so injected delays (asyncio.sleep) never block the event loop.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from intakeflow.core.clock import utcnow
from intakeflow.core.db import get_sessionmaker
from intakeflow.partner_sim.models import SimClaim, SimIdempotencyRecord, SimRequestLog, SimScenario
from intakeflow.partner_sim.schemas import (
    ClaimReceipt,
    ClaimSubmission,
    ScenarioMode,
    ScenarioRequest,
    ScenarioView,
    StatusView,
)

ACTIVE = "active"


def canonical_sha256(parsed_body: Any) -> str:
    """Hash of the parsed JSON with sorted keys, so key order and whitespace don't matter."""
    canonical = json.dumps(parsed_body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def claim_number_for(idempotency_key: str) -> str:
    """Deterministic: the same key always yields the same claim number."""
    return "SIM-" + hashlib.sha256(idempotency_key.encode()).hexdigest()[:16].upper()


@dataclass(frozen=True)
class Fault:
    mode: ScenarioMode
    config: dict[str, Any]


@dataclass(frozen=True)
class SubmitResult:
    outcome: str  # accepted | replayed | conflict
    status: int
    body: dict[str, Any]


def take_fault() -> Fault | None:
    """Consume one unit of the active scenario, atomically.

    The single conditional UPDATE takes a row lock, so with fail_count=N exactly N concurrent
    requests are faulted, never more.
    """
    stmt = (
        update(SimScenario)
        .where(
            SimScenario.name == ACTIVE,
            (SimScenario.remaining_failures.is_(None)) | (SimScenario.remaining_failures > 0),
            (SimScenario.expires_at.is_(None)) | (SimScenario.expires_at > func.now()),
        )
        .values(remaining_failures=SimScenario.remaining_failures - 1)
        .returning(SimScenario.mode, SimScenario.config)
    )
    with get_sessionmaker().begin() as s:
        row = s.execute(stmt).one_or_none()
    if row is None or row.mode == ScenarioMode.SUCCESS:
        return None
    return Fault(ScenarioMode(row.mode), dict(row.config))


def record_request(
    *,
    outcome: str,
    status_code: int | None,
    idempotency_key: str | None = None,
    request_sha256: str | None = None,
    scenario_mode: str | None = None,
    claim_number: str | None = None,
    correlation_id: str | None = None,
    session: Session | None = None,
) -> None:
    row = SimRequestLog(
        outcome=outcome,
        status_code=status_code,
        idempotency_key=idempotency_key,
        request_sha256=request_sha256,
        scenario_mode=scenario_mode,
        claim_number=claim_number,
        correlation_id=correlation_id,
    )
    if session is not None:
        session.add(row)
        return
    with get_sessionmaker().begin() as s:
        s.add(row)


def submit_claim(
    *,
    idempotency_key: str,
    request_sha256: str,
    claim: ClaimSubmission,
    correlation_id: str | None,
    scenario_mode: str | None,
) -> SubmitResult:
    """Accept a claim exactly once per idempotency key.

    The claim, its idempotency record and the request-log row commit in one transaction. A
    transaction-scoped advisory lock on the key serialises concurrent requests for the same key,
    so the second one sees the first one's committed record instead of racing it.
    """
    with get_sessionmaker().begin() as s:
        if s.get_bind().dialect.name != "sqlite":
            s.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": idempotency_key},
            )
        existing = s.get(SimIdempotencyRecord, idempotency_key)
        if existing is not None:
            if existing.request_sha256 != request_sha256:
                result = SubmitResult("conflict", 409, {})
            else:
                result = SubmitResult(
                    "replayed", existing.response_status, dict(existing.response_body)
                )
            record_request(
                outcome=result.outcome,
                status_code=result.status,
                idempotency_key=idempotency_key,
                request_sha256=request_sha256,
                scenario_mode=scenario_mode,
                claim_number=existing.response_body.get("claim_number"),
                correlation_id=correlation_id,
                session=s,
            )
            return result

        now = utcnow()
        number = claim_number_for(idempotency_key)
        row = SimClaim(
            claim_number=number,
            external_document_id=claim.external_document_id,
            idempotency_key=idempotency_key,
            payload=claim.model_dump(mode="json"),
            correlation_id=correlation_id,
            received_at=now,
        )
        s.add(row)
        s.flush()
        body = {
            "claim_number": number,
            "status": "accepted",
            "external_document_id": claim.external_document_id,
            "claim_reference": claim.claim_reference,
            "received_at": now.isoformat().replace("+00:00", "Z"),
        }
        s.add(
            SimIdempotencyRecord(
                idempotency_key=idempotency_key,
                request_sha256=request_sha256,
                response_status=201,
                response_body=body,
                claim_id=row.id,
            )
        )
        record_request(
            outcome="accepted",
            status_code=201,
            idempotency_key=idempotency_key,
            request_sha256=request_sha256,
            scenario_mode=scenario_mode,
            claim_number=number,
            correlation_id=correlation_id,
            session=s,
        )
        return SubmitResult("accepted", 201, body)


def get_claim(claim_number: str) -> dict[str, Any] | None:
    with get_sessionmaker().begin() as s:
        row = s.scalars(select(SimClaim).where(SimClaim.claim_number == claim_number)).first()
        if row is None:
            return None
        return {
            "claim_number": row.claim_number,
            "status": "accepted",
            "external_document_id": row.external_document_id,
            "received_at": row.received_at,
            "claim": row.payload,
        }


def _view(row: SimScenario) -> ScenarioView:
    now = utcnow()
    active = (row.remaining_failures is None or row.remaining_failures > 0) and (
        row.expires_at is None or row.expires_at > now
    )
    return ScenarioView(
        mode=ScenarioMode(row.mode),
        config=dict(row.config),
        remaining_failures=row.remaining_failures,
        expires_at=row.expires_at,
        active=active and row.mode != ScenarioMode.SUCCESS,
    )


def set_scenario(req: ScenarioRequest) -> ScenarioView | None:
    """Replace the active scenario. `success` simply removes it."""
    with get_sessionmaker().begin() as s:
        s.execute(delete(SimScenario).where(SimScenario.name == ACTIVE))
        if req.mode == ScenarioMode.SUCCESS:
            return None
        now = utcnow()
        row = SimScenario(
            name=ACTIVE,
            mode=req.mode.value,
            config=req.config(),
            remaining_failures=req.fail_count,
            expires_at=now + timedelta(seconds=req.duration_s) if req.duration_s else None,
            updated_at=now,
        )
        s.add(row)
        return _view(row)


def get_scenario() -> ScenarioView | None:
    with get_sessionmaker().begin() as s:
        row = s.get(SimScenario, ACTIVE)
        return _view(row) if row is not None else None


def status(
    *,
    fault_injection_enabled: bool,
    external_document_id: str | None,
    idempotency_key: str | None,
    limit: int,
) -> StatusView:
    with get_sessionmaker().begin() as s:
        claims = select(SimClaim)
        requests = select(SimRequestLog.outcome, func.count()).group_by(SimRequestLog.outcome)
        if external_document_id is not None:
            claims = claims.where(SimClaim.external_document_id == external_document_id)
        if idempotency_key is not None:
            claims = claims.where(SimClaim.idempotency_key == idempotency_key)
            requests = requests.where(SimRequestLog.idempotency_key == idempotency_key)
        total = s.scalar(select(func.count()).select_from(claims.subquery())) or 0
        dupes = s.scalars(
            select(SimClaim.external_document_id)
            .group_by(SimClaim.external_document_id)
            .having(func.count() > 1)
            .order_by(SimClaim.external_document_id)
        ).all()
        rows = s.scalars(claims.order_by(SimClaim.received_at.desc()).limit(limit)).all()
        by_outcome = {outcome: n for outcome, n in s.execute(requests).all()}
        scenario = s.get(SimScenario, ACTIVE)
        return StatusView(
            fault_injection_enabled=fault_injection_enabled,
            scenario=_view(scenario) if scenario is not None else None,
            claims_total=total,
            duplicate_external_document_ids=list(dupes),
            receipts=[
                ClaimReceipt(
                    claim_number=r.claim_number,
                    external_document_id=r.external_document_id,
                    idempotency_key=r.idempotency_key,
                    received_at=r.received_at,
                    correlation_id=r.correlation_id,
                )
                for r in rows
            ],
            requests_total=sum(by_outcome.values()),
            requests_by_outcome=by_outcome,
        )

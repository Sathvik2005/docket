"""Reconciliation: compare approved records, local delivery records and partner receipts.

Safe to rerun: findings are upserted by (tenant, kind, entity, fingerprint) and
nothing here sends a delivery. The only automatic change is the documented
safe rule `delivered → reconciled` when the partner holds a receipt for the
operation's own idempotency key. Every other discrepancy is classified,
recorded with evidence and a recommended action, and left to an operator.
"""

import hashlib
import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol

import httpx
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.errors import AppError
from intakeflow.delivery import service as delivery
from intakeflow.delivery.models import DeliveryOperation, OutboxMessage
from intakeflow.documents.models import Document
from intakeflow.documents.states import DeliveryState as DS
from intakeflow.documents.states import ReviewState as RS
from intakeflow.jobs import queue
from intakeflow.jobs.models import ProcessingJob
from intakeflow.operations.models import ReconciliationFinding, ReconciliationRun
from intakeflow.reviews.models import ReviewDecision
from intakeflow.storage.base import Storage

log = logging.getLogger(__name__)

RECEIPT_KINDS = {
    "local_success_without_receipt",
    "receiver_accepted_missing_local",
    "duplicate_business_operation",
}
MAX_RECEIPT_LOOKUPS = 500


class ReceiptSource(Protocol):
    def lookup(self, idempotency_key: str) -> dict[str, Any] | None: ...

    def duplicate_external_ids(self) -> list[str]: ...


class PartnerStatusReceipts:
    """Receipts from the simulated partner's test-only status endpoint."""

    def __init__(self, base_url: str, token: str, timeout_s: float = 5.0) -> None:
        self._base = base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout_s, headers={"Authorization": f"Bearer {token}"})
        self._status: dict[str, Any] | None = None

    def _get(self, **params: Any) -> dict[str, Any]:
        r = self._client.get(f"{self._base}/_status", params=params)
        r.raise_for_status()
        body: dict[str, Any] = r.json()
        return body

    def lookup(self, idempotency_key: str) -> dict[str, Any] | None:
        receipts = self._get(idempotency_key=idempotency_key, limit=5).get("receipts", [])
        return receipts[0] if receipts else None

    def duplicate_external_ids(self) -> list[str]:
        return list(self._get(limit=1).get("duplicate_external_document_ids", []))

    def close(self) -> None:
        self._client.close()


@dataclass
class _Found:
    kind: str
    severity: str
    entity_type: str
    entity_id: uuid.UUID
    document_id: uuid.UUID | None
    discriminator: str
    evidence: dict[str, Any]
    action: str

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(
            f"{self.kind}|{self.entity_id}|{self.discriminator}".encode()
        ).hexdigest()


@dataclass
class _Ctx:
    s: Session
    tenant_id: uuid.UUID
    settings: Settings
    found: list[_Found] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- checks


def _approved_without_delivery(c: _Ctx) -> None:
    grace = utcnow() - timedelta(seconds=c.settings.reconciliation_outbox_grace_s)
    docs = c.s.scalars(
        select(Document).where(
            Document.tenant_id == c.tenant_id,
            Document.review_state == RS.APPROVED,
            Document.archived_at.is_(None),
        )
    )
    checked = 0
    for doc in docs:
        decision = c.s.scalar(
            select(ReviewDecision)
            .where(ReviewDecision.document_id == doc.id)
            .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc())
            .limit(1)
        )
        if decision is None or decision.decision != "approve" or not decision.approved_record:
            continue
        deliverable = [
            i
            for i in decision.approved_record.get("instances", [])
            if i.get("document_type") in delivery.DELIVERABLE_TYPES
        ]
        if not deliverable:
            continue
        checked += 1
        msgs = list(
            c.s.scalars(
                select(OutboxMessage).where(
                    OutboxMessage.aggregate_id == doc.id,
                    OutboxMessage.payload["decision_id"].as_string() == str(decision.id),
                )
            )
        )
        ops = list(
            c.s.scalars(
                select(DeliveryOperation).where(DeliveryOperation.decision_id == decision.id)
            )
        )
        base = {"decision_id": str(decision.id), "approved_at": decision.created_at.isoformat()}
        if not msgs:
            c.found.append(
                _Found(
                    "missing_outbox",
                    "error",
                    "document",
                    doc.id,
                    doc.id,
                    str(decision.id),
                    base,
                    "The approval has no delivery intent recorded. Investigate; do not replay "
                    "blindly. A new review and approval records a fresh outbox entry.",
                )
            )
            continue
        for m in msgs:
            if m.published_at is None and m.created_at < grace:
                c.found.append(
                    _Found(
                        "outbox_not_published",
                        "warning",
                        "outbox_message",
                        m.id,
                        doc.id,
                        "",
                        {**base, "created_at": m.created_at.isoformat()},
                        "Check that a delivery worker is running; the relay publishes it on its "
                        "next run.",
                    )
                )
            elif m.publish_outcome == "no_destination":
                c.found.append(
                    _Found(
                        "no_destination",
                        "error",
                        "outbox_message",
                        m.id,
                        doc.id,
                        "",
                        base,
                        "Configure an enabled destination partner with a base URL.",
                    )
                )
            elif m.publish_outcome == "already_submitted":
                c.found.append(
                    _Found(
                        "resubmission_blocked",
                        "warning",
                        "outbox_message",
                        m.id,
                        doc.id,
                        "",
                        base,
                        "Re-approved after this claim was already sent: the partner keeps the "
                        "earlier submission. Send an amendment as an explicit new operation.",
                    )
                )
            elif m.published_at is not None and not ops:
                c.found.append(
                    _Found(
                        "missing_delivery_operation",
                        "error",
                        "outbox_message",
                        m.id,
                        doc.id,
                        "",
                        {**base, "publish_outcome": m.publish_outcome},
                        "Published without an operation. Investigate before creating one manually.",
                    )
                )
    c.stats["approved_documents_checked"] = checked


def _stuck_and_expired(c: _Ctx) -> None:
    now = utcnow()
    stuck_before = now - timedelta(seconds=c.settings.reconciliation_stuck_after_s)
    for op in c.s.scalars(
        select(DeliveryOperation).where(
            DeliveryOperation.tenant_id == c.tenant_id,
            DeliveryOperation.state.in_((DS.READY, DS.RETRY_SCHEDULED)),
            DeliveryOperation.next_attempt_at < stuck_before,
        )
    ):
        c.found.append(
            _Found(
                "stuck_delivery",
                "warning",
                "delivery_operation",
                op.id,
                op.document_id,
                op.state,
                {
                    "state": op.state,
                    "next_attempt_at": op.next_attempt_at.isoformat(),
                    "attempts": op.attempts,
                },
                "Due but not picked up: check that a delivery worker is running.",
            )
        )
    for op in c.s.scalars(
        select(DeliveryOperation).where(
            DeliveryOperation.tenant_id == c.tenant_id,
            DeliveryOperation.state == DS.IN_FLIGHT,
            DeliveryOperation.lease_expires_at < now,
        )
    ):
        assert op.lease_expires_at is not None
        c.found.append(
            _Found(
                "expired_delivery_lease",
                "warning",
                "delivery_operation",
                op.id,
                op.document_id,
                str(op.claim_token),
                {
                    "lease_owner": op.lease_owner,
                    "lease_expires_at": op.lease_expires_at.isoformat(),
                },
                "The worker died mid-request; the next worker re-claims it and retries with the "
                "same idempotency key (outcome of the lost attempt is unknown).",
            )
        )
    for job in c.s.scalars(
        select(ProcessingJob).where(
            ProcessingJob.tenant_id == c.tenant_id,
            ProcessingJob.status == "leased",
            ProcessingJob.lease_expires_at < now,
        )
    ):
        c.found.append(
            _Found(
                "expired_job_lease",
                "warning",
                "processing_job",
                job.id,
                None,
                str(job.claim_token),
                {"queue": job.queue, "kind": job.kind, "lease_owner": job.lease_owner},
                "A worker stopped while holding this job; the next worker re-claims it.",
            )
        )
    for job in c.s.scalars(
        select(ProcessingJob).where(
            ProcessingJob.tenant_id == c.tenant_id,
            ProcessingJob.status == "queued",
            ProcessingJob.run_after < stuck_before,
        )
    ):
        c.found.append(
            _Found(
                "stale_job",
                "warning",
                "processing_job",
                job.id,
                None,
                "",
                {"queue": job.queue, "kind": job.kind, "run_after": job.run_after.isoformat()},
                f"Queued and due for over {c.settings.reconciliation_stuck_after_s} s: check "
                f"workers for queue {job.queue}.",
            )
        )


def _receipts(c: _Ctx, source: ReceiptSource, actor: Actor) -> int:
    ops = list(
        c.s.scalars(
            select(DeliveryOperation)
            .where(
                DeliveryOperation.tenant_id == c.tenant_id,
                DeliveryOperation.state.in_(
                    (DS.DELIVERED, DS.RETRY_SCHEDULED, DS.DEAD_LETTERED, "cancelled")
                ),
            )
            .order_by(DeliveryOperation.updated_at.desc())
            .limit(MAX_RECEIPT_LOOKUPS)
        )
    )
    reconciled = 0
    for op in ops:
        receipt = source.lookup(op.idempotency_key)
        if op.state == DS.DELIVERED:
            if receipt is not None:
                # Safe rule: the partner holds the record under this operation's own key.
                delivery._op_transition(c.s, op, DS.RECONCILED, "receipt_matched", actor)
                delivery.refresh_document(c.s, op.document_id)
                reconciled += 1
            else:
                c.found.append(
                    _Found(
                        "local_success_without_receipt",
                        "error",
                        "delivery_operation",
                        op.id,
                        op.document_id,
                        op.idempotency_key,
                        {
                            "receipt_reference": op.receipt_reference,
                            "delivered_at": op.delivered_at.isoformat()
                            if op.delivered_at
                            else None,
                        },
                        "We recorded success but the partner has no record for this key. Confirm "
                        "with "
                        "the partner before any re-send.",
                    )
                )
        elif receipt is not None:
            c.found.append(
                _Found(
                    "receiver_accepted_missing_local",
                    "warning",
                    "delivery_operation",
                    op.id,
                    op.document_id,
                    op.idempotency_key,
                    {"local_state": op.state, "partner_claim_number": receipt.get("claim_number")},
                    "The partner accepted it but we have no confirmation. A replay is safe: it "
                    "reuses "
                    "the key and the partner returns its stored receipt.",
                )
            )
    ours = {
        str(d) for d in c.s.scalars(select(Document.id).where(Document.tenant_id == c.tenant_id))
    }
    for ext in source.duplicate_external_ids():
        doc_part = ext.split(".", 1)[0]
        if doc_part in ours:
            c.found.append(
                _Found(
                    "duplicate_business_operation",
                    "error",
                    "document",
                    uuid.UUID(doc_part),
                    uuid.UUID(doc_part),
                    ext,
                    {"external_document_id": ext},
                    "The partner holds more than one claim for this document instance (different "
                    "operations, e.g. re-approval after reprocessing). Ask the partner to void "
                    "one.",
                )
            )
    c.stats["receipt_lookups"] = len(ops)
    return reconciled


# --------------------------------------------------------------------------- run


def _upsert(c: _Ctx, run: ReconciliationRun, f: _Found) -> bool:
    existing = c.s.scalar(
        select(ReconciliationFinding).where(
            ReconciliationFinding.tenant_id == c.tenant_id,
            ReconciliationFinding.kind == f.kind,
            ReconciliationFinding.entity_id == f.entity_id,
            ReconciliationFinding.fingerprint == f.fingerprint,
        )
    )
    now = utcnow()
    if existing is None:
        c.s.add(
            ReconciliationFinding(
                tenant_id=c.tenant_id,
                first_run_id=run.id,
                last_run_id=run.id,
                kind=f.kind,
                severity=f.severity,
                entity_type=f.entity_type,
                entity_id=f.entity_id,
                document_id=f.document_id,
                fingerprint=f.fingerprint,
                evidence=f.evidence,
                recommended_action=f.action[:300],
                resolution="open",
                seen_count=1,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        return True
    existing.last_run_id = run.id
    existing.last_seen_at = now
    existing.seen_count += 1
    existing.evidence = f.evidence
    if existing.resolution != "open":
        existing.resolution = "open"
        existing.resolved_at = None
    return False


QUEUE = "reconciliation"
JOB_KIND = "reconcile"
ACTIVE = ("queued", "running")


def _lock(s: Session, tenant_id: uuid.UUID) -> bool:
    if s.get_bind().dialect.name == "sqlite":
        return True  # writers are already serialised
    return bool(
        s.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtext('reconciliation:' || :t))"),
            {"t": str(tenant_id)},
        ).scalar()
    )


def request_run(
    s: Session, tenant_id: uuid.UUID, actor: Actor, settings: Settings
) -> ReconciliationRun:
    """Queue a run for the reconciliation worker. One queued or running run per tenant."""
    active = s.scalar(
        select(ReconciliationRun).where(
            ReconciliationRun.tenant_id == tenant_id, ReconciliationRun.status.in_(ACTIVE)
        )
    )
    if active is not None or not _lock(s, tenant_id):
        raise AppError(
            409,
            "reconciliation_running",
            "A reconciliation run is already queued or in progress",
            extra={"run_id": str(active.id)} if active else None,
        )
    run = ReconciliationRun(
        tenant_id=tenant_id,
        triggered_by=f"{actor.type}:{actor.id}",
        status="queued",
        stats={},
        correlation_id=get_correlation_id(),
    )
    s.add(run)
    s.flush()
    queue.enqueue(
        s,
        queue=QUEUE,
        kind=JOB_KIND,
        payload={"run_id": str(run.id)},
        max_attempts=1,  # a failed run is recorded; the operator starts a new one
        tenant_id=tenant_id,
        dedupe_key=f"reconcile:{run.id}",
    )
    audit.record(
        s,
        actor,
        "operations.reconciliation_requested",
        entity_type="reconciliation_run",
        entity_id=run.id,
    )
    return run


def handle(
    c: queue.Claim, sessions: sessionmaker[Session], storage: Storage, settings: Settings
) -> None:
    """Worker handler for `reconcile` jobs: the whole run is one fenced transaction."""
    run_id = uuid.UUID(c.payload["run_id"])
    try:
        with sessions.begin() as s:
            queue.assert_current(s, c)
            run = s.get(ReconciliationRun, run_id, with_for_update=True)
            if run is None or run.status not in ACTIVE:
                queue.succeed(s, c)
                return
            run_reconciliation(
                s,
                run.tenant_id,
                settings,
                Actor("system", "reconciliation", run.tenant_id),
                run=run,
            )
            queue.succeed(s, c)
    except queue.StaleClaim:
        log.warning("reconciliation_stale_claim", extra={"job_id": str(c.job_id)})
    except Exception as exc:
        log.exception("reconciliation_failed", extra={"run_id": str(run_id)})
        with sessions.begin() as s:
            run = s.get(ReconciliationRun, run_id)
            if run is not None:
                run.status = "failed"
                run.finished_at = utcnow()
                run.stats = {"error_type": type(exc).__name__}
            queue.kill(s, c, error_category="permanent", error_code=type(exc).__name__[:64])


def run_reconciliation(
    s: Session,
    tenant_id: uuid.UUID,
    settings: Settings,
    actor: Actor,
    source: ReceiptSource | None = None,
    run: ReconciliationRun | None = None,
) -> ReconciliationRun:
    if not _lock(s, tenant_id):
        raise AppError(409, "reconciliation_running", "A reconciliation run is already in progress")
    if run is None:
        run = ReconciliationRun(
            tenant_id=tenant_id,
            triggered_by=f"{actor.type}:{actor.id}",
            stats={},
            correlation_id=get_correlation_id(),
        )
        s.add(run)
    run.status = "running"
    run.started_at = utcnow()
    s.flush()
    c = _Ctx(s, tenant_id, settings)
    _approved_without_delivery(c)
    _stuck_and_expired(c)
    own_source = None
    if source is None:
        partner = delivery.destination(s, tenant_id)
        token = delivery.resolve_secret(partner.auth_secret_ref) if partner else None
        if partner is not None and partner.base_url and token:
            source = own_source = PartnerStatusReceipts(partner.base_url, token)
    receipts_checked = False
    reconciled = 0
    if source is not None:
        try:
            reconciled = _receipts(c, source, actor)
            receipts_checked = True
        except httpx.HTTPError as exc:
            log.warning(
                "reconciliation_receipts_unavailable", extra={"error_type": type(exc).__name__}
            )
        finally:
            if own_source is not None:
                own_source.close()
    c.stats["receipts"] = "checked" if receipts_checked else "unavailable"
    created = sum(_upsert(c, run, f) for f in c.found)
    seen = {(f.kind, f.entity_id, f.fingerprint) for f in c.found}
    cleared = 0
    for old in s.scalars(
        select(ReconciliationFinding).where(
            ReconciliationFinding.tenant_id == tenant_id, ReconciliationFinding.resolution == "open"
        )
    ):
        if (old.kind, old.entity_id, old.fingerprint) in seen:
            continue
        if old.kind in RECEIPT_KINDS and not receipts_checked:
            continue  # could not check; keep it open
        op = (
            s.get(DeliveryOperation, old.entity_id)
            if old.entity_type == "delivery_operation"
            else None
        )
        # A missing-receipt finding whose operation the safe rule just reconciled.
        old.resolution = (
            "auto_resolved" if op is not None and op.state == DS.RECONCILED else "cleared"
        )
        old.resolved_at = utcnow()
        cleared += 1
    run.status = "completed"
    run.finished_at = utcnow()
    run.stats = {
        **c.stats,
        "findings": len(c.found),
        "new_findings": created,
        "cleared_findings": cleared,
        "reconciled_operations": reconciled,
        "by_kind": _count(f.kind for f in c.found),
    }
    audit.record(
        s,
        actor,
        "operations.reconciliation_run",
        entity_type="reconciliation_run",
        entity_id=run.id,
        details={
            "findings": len(c.found),
            "new": created,
            "cleared": cleared,
            "reconciled": reconciled,
        },
    )
    return run


def _count(items: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out

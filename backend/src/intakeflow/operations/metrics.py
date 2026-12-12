"""Operational metrics for one tenant over an explicit window.

Every metric carries its definition so the console can show what a number
means. Current-state counts (queue depth, deliveries by state) ignore the
window and say so; everything else counts events whose timestamp falls in
`[now - window, now]`. Values come straight from the database; nothing here
is estimated or sampled.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from intakeflow.audit.models import AuditEvent
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings, get_settings
from intakeflow.delivery.models import DeliveryAttempt, DeliveryOperation
from intakeflow.documents.models import Document, ProcessingAttempt
from intakeflow.evaluation import runner as evaluation
from intakeflow.extraction.models import ExtractedField, ExtractionResult
from intakeflow.integrations.models import InboundEvent, Partner
from intakeflow.jobs.models import ProcessingJob
from intakeflow.reviews.models import ReviewDecision, ReviewTask
from intakeflow.usage.models import ProviderUsageRecord

WINDOWS = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7)}


def _metric(value: Any, definition: str, unit: str | None = None) -> dict[str, Any]:
    return {"value": value, "unit": unit, "definition": definition}


def _epoch(s: Session, later: Any, earlier: Any) -> Any:
    """Seconds between two timestamp columns, portable across Postgres and SQLite."""
    if s.get_bind().dialect.name == "sqlite":
        return (func.julianday(later) - func.julianday(earlier)) * 86400.0
    return func.extract("epoch", later - earlier)


def _percentile(values: list[float], q: float) -> float:
    vals = sorted(values)
    pos = (len(vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def _pct(s: Session, column: Any, *where: Any) -> dict[str, float | None]:
    if s.get_bind().dialect.name == "sqlite":
        rows = [r for r in s.execute(select(column).where(*where)).scalars()]
        vals = [float(r) for r in rows if r is not None]
        p50 = _percentile(vals, 0.5) if vals else None
        p95 = _percentile(vals, 0.95) if vals else None
        n = len(rows)
    else:
        p50, p95, n = s.execute(
            select(
                func.percentile_cont(0.5).within_group(column),
                func.percentile_cont(0.95).within_group(column),
                func.count(),
            ).where(*where)
        ).one()
    return {
        "p50": round(float(p50), 1) if p50 is not None else None,
        "p95": round(float(p95), 1) if p95 is not None else None,
        "samples": int(n),
    }


def _reliability(
    s: Session, tenant_id: uuid.UUID, window: str, now: datetime, since: datetime
) -> dict[str, Any]:
    op_t = DeliveryOperation.tenant_id == tenant_id

    by_state = dict(
        s.execute(
            select(DeliveryOperation.state, func.count())
            .where(op_t)
            .group_by(DeliveryOperation.state)
        ).all()
    )
    pending = by_state.get("ready", 0) + by_state.get("in_flight", 0)
    delivered_in_window = s.scalar(
        select(func.count()).where(op_t, DeliveryOperation.delivered_at >= since)
    )
    dead_in_window = s.scalar(
        select(func.count()).where(op_t, DeliveryOperation.dead_lettered_at >= since)
    )

    ev_t = (InboundEvent.tenant_id == tenant_id, InboundEvent.received_at >= since)
    ev_states = dict(
        s.execute(
            select(InboundEvent.state, func.count()).where(*ev_t).group_by(InboundEvent.state)
        ).all()
    )

    queues = []
    for queue, queued, oldest in s.execute(
        select(ProcessingJob.queue, func.count(), func.min(ProcessingJob.run_after))
        .where(
            ProcessingJob.tenant_id == tenant_id,
            ProcessingJob.status == "queued",
            ProcessingJob.run_after <= now,
        )
        .group_by(ProcessingJob.queue)
        .order_by(ProcessingJob.queue)
    ):
        queues.append(
            {
                "queue": queue,
                "due": int(queued),
                "oldest_due_age_s": round((now - oldest).total_seconds(), 1),
            }
        )
    leased = dict(
        s.execute(
            select(ProcessingJob.queue, func.count())
            .where(ProcessingJob.tenant_id == tenant_id, ProcessingJob.status == "leased")
            .group_by(ProcessingJob.queue)
        ).all()
    )
    scheduled = s.scalar(
        select(func.count()).where(
            ProcessingJob.tenant_id == tenant_id,
            ProcessingJob.status == "queued",
            ProcessingJob.run_after > now,
        )
    )
    # Delivery operations are their own queue (claimed straight from delivery_operations).
    delivery_due = s.execute(
        select(func.count(), func.min(DeliveryOperation.next_attempt_at)).where(
            op_t,
            DeliveryOperation.state.in_(("ready", "retry_scheduled")),
            DeliveryOperation.next_attempt_at <= now,
        )
    ).one()
    queues.append(
        {
            "queue": "delivery_operations",
            "due": int(delivery_due[0]),
            "oldest_due_age_s": round((now - delivery_due[1]).total_seconds(), 1)
            if delivery_due[1]
            else None,
        }
    )

    at_t = (DeliveryAttempt.tenant_id == tenant_id, DeliveryAttempt.started_at >= since)
    errors: dict[str, dict[str, int]] = {"delivery": {}, "processing": {}, "inbound": {}}
    for cat, n in s.execute(
        select(DeliveryAttempt.error_category, func.count())
        .where(*at_t, DeliveryAttempt.error_category.is_not(None))
        .group_by(DeliveryAttempt.error_category)
    ):
        errors["delivery"][str(cat)] = int(n)
    for cat, n in s.execute(
        select(ProcessingJob.last_error_category, func.count())
        .where(
            ProcessingJob.tenant_id == tenant_id,
            ProcessingJob.updated_at >= since,
            ProcessingJob.last_error_category.is_not(None),
        )
        .group_by(ProcessingJob.last_error_category)
    ):
        errors["processing"][str(cat)] = int(n)
    for cat, n in s.execute(
        select(InboundEvent.last_error_category, func.count())
        .where(*ev_t, InboundEvent.last_error_category.is_not(None))
        .group_by(InboundEvent.last_error_category)
    ):
        errors["inbound"][str(cat)] = int(n)

    attempt_latency = _pct(
        s, DeliveryAttempt.latency_ms, *at_t, DeliveryAttempt.outcome == "success"
    )
    approval_to_delivery = _pct(
        s,
        _epoch(s, DeliveryOperation.delivered_at, DeliveryOperation.created_at) * 1000,
        op_t,
        DeliveryOperation.delivered_at >= since,
    )
    end_to_end = _pct(
        s,
        _epoch(s, DeliveryOperation.delivered_at, Document.created_at) * 1000,
        op_t,
        DeliveryOperation.document_id == Document.id,
        DeliveryOperation.delivered_at >= since,
    )

    retry_hist = {
        str(attempts): int(n)
        for attempts, n in s.execute(
            select(DeliveryOperation.attempts, func.count())
            .where(
                op_t,
                func.coalesce(DeliveryOperation.delivered_at, DeliveryOperation.dead_lettered_at)
                >= since,
            )
            .group_by(DeliveryOperation.attempts)
            .order_by(DeliveryOperation.attempts)
        )
    }

    partners = []
    for p in s.scalars(
        select(Partner).where(Partner.tenant_id == tenant_id).order_by(Partner.slug)
    ):
        rows = s.execute(
            select(DeliveryAttempt.status_code, DeliveryAttempt.outcome, func.count())
            .join(DeliveryOperation, DeliveryOperation.id == DeliveryAttempt.operation_id)
            .where(
                *at_t, DeliveryOperation.partner_id == p.id, DeliveryAttempt.outcome != "running"
            )
            .group_by(DeliveryAttempt.status_code, DeliveryAttempt.outcome)
        ).all()
        total = sum(int(n) for _, _, n in rows)
        r429 = sum(int(n) for code, _, n in rows if code == 429)
        r5xx = sum(int(n) for code, _, n in rows if code is not None and code >= 500)
        no_response = sum(
            int(n) for code, outcome, n in rows if code is None and outcome not in ("stale",)
        )
        partners.append(
            {
                "partner": p.slug,
                "attempts": total,
                "success": sum(int(n) for _, o, n in rows if o == "success"),
                "http_429": r429,
                "http_5xx": r5xx,
                "no_response": no_response,
                "availability": round((total - r5xx - no_response) / total, 4) if total else None,
            }
        )

    return {
        "window": window,
        "since": since.isoformat(),
        "until": now.isoformat(),
        "deliveries": {
            "pending": _metric(
                pending, "Current operations in ready or in_flight (not windowed).", "operations"
            ),
            "retry_scheduled": _metric(
                by_state.get("retry_scheduled", 0),
                "Current operations waiting for a retry (not windowed).",
                "operations",
            ),
            "dead_lettered": _metric(
                by_state.get("dead_lettered", 0),
                "Current operations in the dead-letter queue (not windowed).",
                "operations",
            ),
            "delivered": _metric(
                by_state.get("delivered", 0) + by_state.get("reconciled", 0),
                "Current operations delivered or reconciled (not windowed).",
                "operations",
            ),
            "delivered_in_window": _metric(
                int(delivered_in_window or 0),
                "Operations whose delivered_at is in the window.",
                "operations",
            ),
            "dead_lettered_in_window": _metric(
                int(dead_in_window or 0),
                "Operations whose dead_lettered_at is in the window.",
                "operations",
            ),
            "by_state": by_state,
        },
        "webhooks": {
            "failed": _metric(
                ev_states.get("dead_lettered", 0) + ev_states.get("rejected", 0),
                "Inbound events received in the window that were rejected or are dead-lettered.",
                "events",
            ),
            "rejected": ev_states.get("rejected", 0),
            "dead_lettered": ev_states.get("dead_lettered", 0),
            "received": sum(int(n) for n in ev_states.values()),
            "by_state": ev_states,
        },
        "queues": {
            "definition": "Jobs due now (queued with run_after <= now) per queue and the age of "
            "the "
            "oldest due job. Not windowed.",
            "due": queues,
            "leased": leased,
            "scheduled_later": int(scheduled or 0),
        },
        "error_categories": {
            "definition": "Delivery attempts started in the window by error category; processing "
            "jobs and inbound events updated or received in the window by last error category.",
            **errors,
        },
        "latency_ms": {
            "delivery_attempt": {
                **attempt_latency,
                "definition": "HTTP round trip of successful delivery attempts started in the "
                "window.",
            },
            "approval_to_delivery": {
                **approval_to_delivery,
                "definition": "Operation created (approval) to delivered_at, for operations "
                "delivered "
                "in the window.",
            },
            "end_to_end": {
                **end_to_end,
                "definition": "Document upload (created_at) to delivered_at, for operations "
                "delivered "
                "in the window. Includes human review time.",
            },
        },
        "retry_distribution": {
            "definition": "Attempts used by operations that reached delivered or dead_lettered in "
            "the window: {attempts: operations}.",
            "histogram": retry_hist,
        },
        "partners": {
            "definition": "Finished delivery attempts started in the window. availability = "
            "attempts "
            "that got a non-5xx HTTP response / attempts (429 counts as available).",
            "items": partners,
        },
    }


def _rate(num: int, den: int, definition: str) -> dict[str, Any]:
    return {
        "value": round(num / den, 4) if den else None,
        "numerator": num,
        "denominator": den,
        "unit": "ratio",
        "definition": definition,
    }


def _count_where(s: Session, *where: Any) -> int:
    return int(s.scalar(select(func.count()).where(*where)) or 0)


def _workflow(s: Session, tenant_id: uuid.UUID, since: datetime) -> dict[str, Any]:
    au = (AuditEvent.tenant_id == tenant_id, AuditEvent.created_at >= since)
    uploaded = _count_where(s, *au, AuditEvent.action == "document.uploaded")
    rejected = _count_where(s, *au, AuditEvent.action == "document.upload_rejected")

    pa = (ProcessingAttempt.tenant_id == tenant_id, ProcessingAttempt.finished_at >= since)
    statuses = dict(
        s.execute(
            select(ProcessingAttempt.status, func.count())
            .where(*pa)
            .group_by(ProcessingAttempt.status)
        ).all()
    )
    finished = sum(int(n) for n in statuses.values())
    failures = {
        str(code): int(n)
        for code, n in s.execute(
            select(ProcessingAttempt.error_code, func.count())
            .where(*pa, ProcessingAttempt.status == "failed")
            .group_by(ProcessingAttempt.error_code)
        )
    }
    timeouts = sum(n for code, n in failures.items() if "timeout" in code)

    er = (ExtractionResult.tenant_id == tenant_id, ExtractionResult.created_at >= since)
    with_schema = _count_where(s, *er, ExtractionResult.schema_version_id.is_not(None))
    failing = int(
        s.scalar(
            select(func.count(func.distinct(ExtractedField.result_id)))
            .join(ExtractionResult, ExtractionResult.id == ExtractedField.result_id)
            .where(*er, ExtractedField.validation_status.in_(("invalid", "missing")))
        )
        or 0
    )
    results = _count_where(s, *er)
    review = _count_where(s, *er, ExtractionResult.review_required.is_(True))

    turnaround = _pct(
        s,
        _epoch(s, ReviewDecision.created_at, ReviewTask.created_at),
        ReviewDecision.tenant_id == tenant_id,
        ReviewDecision.task_id == ReviewTask.id,
        ReviewDecision.created_at >= since,
    )
    queue_wait = _pct(
        s,
        _epoch(s, ProcessingAttempt.started_at, ProcessingJob.created_at) * 1000,
        ProcessingAttempt.tenant_id == tenant_id,
        ProcessingAttempt.job_id == ProcessingJob.id,
        ProcessingAttempt.attempt_number == 1,
        ProcessingAttempt.started_at >= since,
    )

    op_t = DeliveryOperation.tenant_id == tenant_id
    delivered = _count_where(s, op_t, DeliveryOperation.delivered_at >= since)
    dead = _count_where(
        s,
        op_t,
        DeliveryOperation.state == "dead_lettered",
        DeliveryOperation.dead_lettered_at >= since,
    )
    retried_ok = _count_where(
        s, op_t, DeliveryOperation.delivered_at >= since, DeliveryOperation.attempts > 1
    )
    retried_dead = _count_where(
        s,
        op_t,
        DeliveryOperation.state == "dead_lettered",
        DeliveryOperation.dead_lettered_at >= since,
        DeliveryOperation.attempts > 1,
    )
    partner_latency = _pct(
        s,
        DeliveryAttempt.latency_ms,
        DeliveryAttempt.tenant_id == tenant_id,
        DeliveryAttempt.started_at >= since,
        DeliveryAttempt.status_code.is_not(None),
    )
    return {
        "upload_acceptance_rate": _rate(
            uploaded,
            uploaded + rejected,
            "Uploads accepted / uploads accepted or rejected by validation, in the window "
            "(audit events document.uploaded and document.upload_rejected).",
        ),
        "processing_completion_rate": _rate(
            int(statuses.get("succeeded", 0)),
            finished,
            "Processing attempts that finished in the window and succeeded / all that finished "
            "(succeeded, failed or abandoned). A retried document counts each attempt.",
        ),
        "validation_failure_rate": _rate(
            failing,
            with_schema,
            "Extraction results created in the window with at least one field invalid or "
            "missing / results that had a schema.",
        ),
        "human_review_rate": _rate(
            review,
            results,
            "Extraction results created in the window that require human review / all results. "
            "Claim forms always require approval by policy.",
        ),
        "review_turnaround_s": {
            **turnaround,
            "unit": "s",
            "definition": "Review task created to decision, for decisions made in the window.",
        },
        "queue_wait_ms": {
            **queue_wait,
            "unit": "ms",
            "definition": "Processing job created to its first attempt starting, for first "
            "attempts started in the window.",
        },
        "delivery_success_rate": _rate(
            delivered,
            delivered + dead,
            "Operations delivered in the window / operations delivered or dead-lettered in it.",
        ),
        "retry_recovery_rate": _rate(
            retried_ok,
            retried_ok + retried_dead,
            "Of operations that needed more than one attempt and ended in the window, the share "
            "delivered rather than dead-lettered.",
        ),
        "dead_letter_rate": _rate(
            dead,
            delivered + dead,
            "Operations dead-lettered in the window / operations delivered or dead-lettered in it.",
        ),
        "partner_response_latency_ms": {
            **partner_latency,
            "unit": "ms",
            "definition": "All delivery attempts started in the window that got an HTTP response.",
        },
        "provider_failures": {
            "by_error_code": failures,
            "timeouts": timeouts,
            "definition": "Failed processing attempts that finished in the window, by error code; "
            "timeouts are codes containing 'timeout'.",
        },
    }


def _usage(s: Session, tenant_id: uuid.UUID, since: datetime) -> dict[str, Any]:
    rows = s.execute(
        select(
            ProviderUsageRecord.usage_kind,
            ProviderUsageRecord.provider,
            ProviderUsageRecord.pricing_version,
            ProviderUsageRecord.currency,
            func.count(),
            func.sum(ProviderUsageRecord.estimated_input_tokens),
            func.sum(ProviderUsageRecord.estimated_cost),
        )
        .where(ProviderUsageRecord.tenant_id == tenant_id, ProviderUsageRecord.created_at >= since)
        .group_by(
            ProviderUsageRecord.usage_kind,
            ProviderUsageRecord.provider,
            ProviderUsageRecord.pricing_version,
            ProviderUsageRecord.currency,
        )
        .order_by(ProviderUsageRecord.usage_kind, ProviderUsageRecord.provider)
    ).all()
    by_kind: dict[str, list[dict[str, Any]]] = {"actual": [], "estimated": [], "synthetic": []}
    for kind, provider, pv, cur, n, tokens, cost in rows:
        by_kind.setdefault(kind, []).append(
            {
                "provider": provider,
                "records": int(n),
                "estimated_input_tokens": int(tokens) if tokens is not None else None,
                "estimated_cost": str(cost) if cost is not None else None,
                "currency": cur,
                "pricing_version": pv,
            }
        )
    return {
        "definition": "Provider usage recorded per pipeline stage for attempts in the window, "
        "kept apart by kind: actual (provider-reported units), estimated (units we estimated "
        "for a hosted provider that reported none) and synthetic (local deterministic "
        "providers, which have no bill). estimated_input_tokens is characters / 4, an "
        "estimate. estimated_cost comes from the versioned pricing file and is never a "
        "provider invoice. Kinds are never summed together.",
        "by_kind": by_kind,
    }


def _alerts(m: dict[str, Any], settings: Settings) -> list[dict[str, Any]]:
    oldest = max(
        (q["oldest_due_age_s"] or 0 for q in m["queues"]["due"]),
        default=0,
    )
    avail = [p["availability"] for p in m["partners"]["items"] if p["availability"] is not None]
    review_backlog = m["workflow"]["open_review_tasks"]["value"]
    failed_rate = m["workflow"]["processing_completion_rate"]["value"]

    def alert(
        name: str, value: Any, threshold: Any, firing: bool, definition: str
    ) -> dict[str, Any]:
        return {
            "name": name,
            "value": value,
            "threshold": threshold,
            "firing": firing,
            "definition": definition,
        }

    return [
        alert(
            "dead_letters",
            m["deliveries"]["dead_lettered"]["value"],
            settings.alert_dead_letters_max,
            m["deliveries"]["dead_lettered"]["value"] > settings.alert_dead_letters_max,
            "Current dead-lettered deliveries above INTAKEFLOW_ALERT_DEAD_LETTERS_MAX.",
        ),
        alert(
            "oldest_due_job_age_s",
            oldest,
            settings.alert_oldest_job_age_s,
            oldest > settings.alert_oldest_job_age_s,
            "Oldest due job or delivery older than INTAKEFLOW_ALERT_OLDEST_JOB_AGE_S.",
        ),
        alert(
            "failed_webhooks",
            m["webhooks"]["failed"]["value"],
            settings.alert_failed_webhooks_max,
            m["webhooks"]["failed"]["value"] > settings.alert_failed_webhooks_max,
            "Rejected or dead-lettered inbound events in the window above "
            "INTAKEFLOW_ALERT_FAILED_WEBHOOKS_MAX.",
        ),
        alert(
            "partner_availability",
            min(avail) if avail else None,
            settings.alert_partner_availability_min,
            bool(avail) and min(avail) < settings.alert_partner_availability_min,
            "Lowest partner availability in the window below "
            "INTAKEFLOW_ALERT_PARTNER_AVAILABILITY_MIN (no attempts: not firing).",
        ),
        alert(
            "processing_completion_rate",
            failed_rate,
            settings.alert_processing_completion_min,
            failed_rate is not None and failed_rate < settings.alert_processing_completion_min,
            "Processing completion rate in the window below "
            "INTAKEFLOW_ALERT_PROCESSING_COMPLETION_MIN.",
        ),
        alert(
            "review_backlog",
            review_backlog,
            settings.alert_review_backlog_max,
            review_backlog > settings.alert_review_backlog_max,
            "Open or claimed review tasks above INTAKEFLOW_ALERT_REVIEW_BACKLOG_MAX.",
        ),
    ]


def collect(s: Session, tenant_id: uuid.UUID, window: str) -> dict[str, Any]:
    now = utcnow()
    since = now - WINDOWS[window]
    out = _reliability(s, tenant_id, window, now, since)
    out["workflow"] = _workflow(s, tenant_id, since)
    out["workflow"]["open_review_tasks"] = _metric(
        _count_where(
            s, ReviewTask.tenant_id == tenant_id, ReviewTask.status.in_(("open", "claimed"))
        ),
        "Review tasks open or claimed now (not windowed).",
        "tasks",
    )
    out["usage"] = _usage(s, tenant_id, since)
    out["evaluation"] = {
        "definition": "Latest offline evaluation on labelled synthetic fixtures "
        "(python -m intakeflow.evaluation run). Not production accuracy and not windowed.",
        **evaluation.latest(s),
    }
    out["alerts"] = _alerts(out, get_settings())
    return out

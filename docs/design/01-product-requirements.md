# 01 — Product Requirements

Status: draft for Milestone 01. Scenario and all data are fictional.

## Problem

An insurance carrier receives claim documents from external brokers. Today, operators retype fields from PDFs and scans into a claims-management system, and failed hand-offs to that system are discovered days later, if at all. IntakeFlow automates the intake path while keeping a human in control of anything uncertain, and makes the hand-off to the downstream system observable and recoverable.

## Goals

1. Turn an inbound claim document into a validated, structured claim record.
2. Never deliver a record that has not passed validation and required approval.
3. Send uncertain or invalid fields, not whole documents by default, to a reviewer.
4. Deliver approved records to the claims API safely under failure: retries are bounded, duplicates are prevented by idempotency keys, and nothing fails silently.
5. Make every state transition explainable from stored history.
6. Run fully offline with deterministic providers for demos and tests.

## Non-goals (for this portfolio version)

- Real OCR/LLM accuracy claims. Local adapters are deterministic fixtures and their confidence values are labelled synthetic.
- Multi-region deployment, Kubernetes, Kafka, microservices.
- Production identity (SSO/OIDC). Local auth is for development only; the boundary is designed so OIDC can replace it.
- Real personal data. Fixtures are synthetic.

## Personas and primary jobs

| Persona | Primary jobs | Must not be able to |
|---|---|---|
| Intake operator | Upload documents, monitor processing, trigger reprocessing | Approve reviews, replay deliveries, edit schemas |
| Document reviewer | Claim review tasks, correct fields, approve/reject/request correction | Replay deliveries, edit schemas |
| Integration operator | Inspect events and deliveries, replay eligible operations, run reconciliation | Approve documents or edit field values |
| Administrator | Manage schemas, validation policies, partners, users and roles | Bypass approval for delivery (no role can) |

## Core user stories

- As an intake operator, I upload a PDF or image and see it move through Received → Queued → Processing → Processed or Failed, with the reason when it fails.
- As a broker system, I POST a signed webhook announcing a claim document; a retry of the same event does not create a second claim.
- As a reviewer, I see only the fields that need attention highlighted, with the confidence (labelled synthetic in demo mode), the validation message, and the source snippet. I correct a value, the system revalidates it, and my correction is stored next to the original.
- As a reviewer, I cannot approve while a mandatory condition (missing required field, failed validation without permitted override) is unresolved.
- As an integration operator, I see deliveries that are retry-scheduled or dead-lettered, why, and when the next attempt is. I replay one with a reason; the replay reuses the same idempotency key, so the partner does not create a duplicate claim.
- As an administrator, I draft a new schema version, the system rejects invalid configurations, and I activate it explicitly. Old results keep pointing at the version that produced them.

## Functional requirements (by area)

**Ingestion.** PDF, PNG, JPEG, TIFF. Validate extension, declared MIME, magic bytes, size limit, non-empty, parseable. SHA-256 content hash. Logical document separated from uploaded versions. Duplicate content policy: identical hash for the same tenant within a window is *flagged* (linked as `possible_duplicate_of`), never silently merged, because two legitimate submissions can share a file.

**Processing.** Pipeline stages: load → OCR (if no text layer) → classify → select active schema → extract → normalize → validate → persist with provenance → decide review. Supported types: `claim_form`, `invoice`, `identity_placeholder`, `supporting_evidence`. Each run is a processing attempt with its own processing version; a failed attempt never overwrites the last successful result.

**Validation.** Four layers: structural, field, cross-field, business. Deterministic and separate from extraction. Schema versions are immutable once active.

**Review.** Triggers: missing required field, validation failure, confidence below threshold, cross-field contradiction, provider-reported uncertainty, policy requires approval. Optimistic concurrency on review tasks. Reasons required for rejection and for overriding a failed validation.

**Inbound webhooks.** HMAC-SHA256 signature over `timestamp.body`, 5-minute replay window, dedupe on `(partner_id, partner_event_id)`, same ID with different payload hash rejected with 409 and recorded. Event persisted before 202 is returned.

**Delivery.** Transactional outbox written in the same transaction as approval. Worker claims with lease. Retry classification, exponential backoff with full jitter, `Retry-After` honoured within a cap, max attempts and max age, dead-letter queue, operator replay with reason.

**Simulated partner.** Separate router and tables representing the claims-management API; stores idempotency keys and returns the original response for repeats; fault-injection scenarios enabled only when `INTAKEFLOW_ENVIRONMENT` is `local` or `test` and `INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED=true`.

**Operations.** Dashboard metrics with defined windows, delivery detail with attempt history, reconciliation that classifies discrepancies and is safe to rerun, audit log.

## Success measures (portfolio)

Measured on a versioned synthetic dataset and reported honestly with dataset size: classification accuracy, field exact-match and normalized-match accuracy, review rate, delivery success after transient faults, duplicate effects prevented (target: zero duplicate partner records across all fault scenarios), end-to-end latency. These measure the fixtures, not production accuracy.

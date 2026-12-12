# IntakeFlow: a technical case study

## The problem

A broker sends an insurance claim document. Someone has to read it, check it, fix what is wrong and get the approved claim into a claims system that sometimes rate-limits, times out or goes down. The hard part is not reading the document. The hard parts are:

- making sure uncertain data reaches a person instead of slipping through;
- making sure a flaky downstream system never ends up with two claims, or with none;
- being able to explain afterwards what happened to every document.

IntakeFlow is a working, local, synthetic-data implementation of that workflow: Receive → Process → Validate → Review → Approve → Deliver → Observe → Recover. It runs with `docker compose up`, needs no paid APIs, and is demonstrated end to end by one script ([walkthrough](guides/demo-walkthrough.md)).

## Shape

- **A modular monolith plus workers.** That means one FastAPI app, one worker process consuming four queues (processing, inbound, delivery, reconciliation), Postgres and Redis. Design 02 records which modules could be split out later, and why it was not worth doing yet.
- **Postgres is the queue of record.** Jobs are rows written in the same transaction as the business change, and they are claimed with `SKIP LOCKED` and a fenced lease. Redis only wakes workers early, so losing Redis slows work down but never loses it.
- **Three states per document.** Processing, review and delivery are modelled separately instead of as one status field, so "processed, in review, not yet deliverable" is representable and enforced.
- **Provider interfaces with deterministic local adapters** for OCR, classification and extraction. Confidence from the local adapters is labelled `synthetic`, never presented as calibrated.

## Decisions that mattered

1. **Classification as six independent decisions, with "hold, don't guess".** Identity, boundary, instance, sequence, completeness and anomalies are each graded on their own, never blended into one score. Ambiguous outcomes are valid answers that route to a person. On 28 scenarios (69 pages), this gave zero silent errors at the cost of a 22% hold rate, which is the trade we wanted for claims.
2. **Confidence and validation are separate signals.** A 0.97-confidence value that fails a rule still goes to review. Ambiguous dates are flagged, not guessed. The hard dataset shows this working: conflicting amounts and ambiguous dates reached a reviewer 16 out of 16 times.
3. **Transactional outbox and a stable idempotency key.** The approval and the intent to deliver commit together. The key is derived from the business operation and the destination, and it is reused by every retry and every operator replay. A timeout after the partner committed is classified `unknown` and retried with the same key, so the partner returns its stored result. In the live run, five approved claims produced exactly five claims at the partner.
4. **Fencing over trust.** Every worker write is conditional on its claim token, so a worker whose lease expired cannot overwrite newer state. Reconciliation is safe to rerun: findings are upserted, and the only automatic change it makes is the provably safe one (delivered → reconciled when the partner holds the receipt).
5. **Documentation generated from code.** The endpoint permissions, error codes, roles and configuration reference are generated from the code, and a test fails if they drift. Every number in the guides came from a real run.

## What the evaluation found

These results are on synthetic fixtures, so they say nothing about production accuracy.

- **Classification:** 28 of 28 scenarios passed, with no silent errors and a 22% hold rate.
- **Template fields:** 320 of 320 correct. This mostly proves the wiring, because the forms use the labels the extractor knows.
- **Perturbed fields:** 2 silent errors in 512 fields, both real weaknesses. First, an optional field under an unknown label disappears without a flag. Second, a dropped digit that leaves a valid amount passes every check. They are pinned by tests and listed as limitations, not hidden.
- **Workflow:** all 5 approved claims were delivered despite an injected 429, four 503s and a commit-then-timeout. There were no duplicate claims at the partner, and the duplicate webhook was absorbed.
- **The fresh-install audit found two packaging bugs that more than 500 passing tests had missed.** A dependency used at runtime was declared dev-only, and the storage volume was not writable by the container user. Both are fixed and guarded by a test and a CI job. This is the clearest argument in the project for running the real install, not just the test suite.

## Trade-offs and limitations

- At-least-once delivery with idempotency keys is not exactly-once. A partner that ignores the key could still see duplicates. Reconciliation reports them but cannot undo them.
- Postgres-as-queue is right at this scale and would need revisiting at high throughput.
- The local providers mean the AI-shaped parts are deterministic and offline. That is good for demos and tests, but the adversarial tests (prompt injection, malformed output) must be rerun against any real model.
- Not built: production identity (OIDC), partner management through the API, per-partner outbound rate limiting, scheduled retention and reconciliation, claim amendments. See [known limitations](known-limitations.md). The final audit records one FAIL (retention is not enforced automatically) and lists what was not verified.

## Technical review

**Strongest engineering decisions**

- The outbox, stable idempotency keys and `unknown`-outcome handling together. This is what makes "retry" safe, and the live timeout drill proves it.
- Holding instead of guessing, with confidence and validation kept separate. The silent-error metric is the one that matters for claims, and the design optimises for it.
- Treating the evidence as a deliverable: generated references, a demo script that fails loudly, recorded runs, and a traceability matrix with PASS, FAIL and NOT VERIFIED rather than only PASS.

**Remaining weaknesses**

- Single-document field reading can be silently wrong when a corrupted value is still valid (the dropped digit).
- Optional fields under unknown labels vanish without a flag.
- Retention, reconciliation and orphan sweeps are not scheduled.
- Only fixture-based accuracy evidence exists, and CI has never run on a hosted runner.

**Next three improvements**

1. **Cross-document checks inside a package.** Reconcile the claim amount against the repair invoice or estimate in the same submission. Also flag a missing optional field whenever a cross-field rule depends on it. This closes both silent-error classes the hard dataset found.
2. **A scheduler for the operational jobs.** Run reconciliation, the webhook payload purge and the orphan-file sweep periodically through the existing durable job queue, with their own alerts. This turns the one audit FAIL into a PASS.
3. **A real provider behind the existing interfaces, evaluated on labelled real-world-like documents.** Run the same evaluation suites and adversarial tests against it, and report actual against estimated usage and cost with the versioned pricing file already in place.

# Mortgage evolution: Phase 0 audit and migration plan

Source plan: `IntakeFlow_Mortgage_Operations_Intelligence_Architecture.md` (repo root).
Scope of this document: Phases 0 and 1 only. Fine-tuning (Phase 6) is deferred.

## 1. What exists and is reusable as-is

| Plan need | Existing implementation | Verdict |
| --- | --- | --- |
| Immutable document versions, storage | `documents/`, `storage/` (`StoredFile`, `DocumentVersion`) | Reuse unchanged |
| Durable async processing | `jobs/` (Postgres queue, lease, fencing token), `worker.py` | Reuse unchanged |
| Transactional outbox + delivery | `delivery/`, `integrations/` | Reuse; mortgage events will publish through it (Phase 2) |
| Human review, corrections, decisions | `reviews/` (optimistic concurrency, append-only history) | Reuse; extend feedback fields in Phase 5 |
| Append-only audit | `audit/` (DB trigger) | Reuse; all new mortgage actions write audit rows |
| Tenant RBAC, SoD, 404 on cross-tenant | `identity/` | Reuse; four new permission codes added |
| Versioned extraction schemas | `schemas/` (immutable once active) | Reuse; mortgage schemas seeded as v1 |
| Provider interfaces | `providers/` (text/OCR behind interfaces) | Extend in Phase 3 (VLM adapter) |
| Usage/cost, offline evaluation | `usage/`, `evaluation/` | Reuse; becomes the frozen-benchmark base in Phase 7 |

## 2. Insurance-specific assumptions found

- `schemas/defaults.py`: claim/policy/loss-type schemas (kept; mortgage schemas are added alongside).
- `classification/` + `profiles/*.yaml` + `catalog/*.yaml`: six insurance document profiles
  (claim form, police report, repair estimate/invoice, supporting evidence). The engine is generic
  (profile-driven), so mortgage types need new profiles, not engine changes. **Phase 3.**
- `integrations/contract.py`, `delivery/service.py` (`claim_payload`), `partner_sim/`: the partner
  contract is a claim submission. Mortgage delivery needs its own contract. **Phase 4/5.**
- Domain wording (`claim`, `claimant`, `incident`) in validation messages, demo data and docs.
- Config/names: product is already "IntakeFlow"; no rename required.

## 3. Compatibility plan

Additive, never destructive:

1. New tables only (`0011_mortgage_foundation`); no existing table altered.
2. Insurance pipeline keeps working and stays under the existing tests and scenarios.
3. A mortgage case *links* existing `documents` rows (`case_documents`); documents are not copied.
4. Mortgage schemas are seeded next to the claim schemas per tenant; the extraction pipeline picks
   schemas by classified document type, so unclassified mortgage types simply do not run yet.
5. Insurance-specific pieces are retired only when Phase 3/4 replace them, in their own migration.

## 4. Phase 1 deliverable (implemented)

- Domain model: `loan_programs`, `loan_products` (versioned, draft/approved/retired, effective
  dates), `mortgage_cases`, `loan_participants`, `case_documents`.
- Code-defined taxonomy (`mortgage/taxonomy.py`): 19 lifecycle stages, 29 event types (borrower and
  property events flagged `sensitive`), 18 document types, 6 program families. **No eligibility
  thresholds or document requirements are encoded**; those belong to approved, versioned
  guideline sources in Phase 4.
- Canonical extraction schemas (`mortgage/schemas.py`): URLA 1003, pay stub, W-2, bank statement,
  closing disclosure. SSN and account numbers are last-4 only.
- API under `/api/v1/mortgage`: taxonomy, programs, products (+status), cases (+stage with
  optimistic concurrency), participants, document links.
- Permissions: `cases:read`, `cases:manage`, `knowledge:read`, `knowledge:manage`. Product approval
  sits with the administrator (`knowledge:manage`), not case operators.
- Privacy: participant names are never written to audit details or logs.

## 5. Known gaps / next phases

- Phase 2: `mortgage_events`, `temporal_facts` (bitemporal), entities and relationships.
- Phase 3: real OCR/VLM, mortgage classification profiles, document-type-driven case linking.
- Phase 4: guideline sources/versions, rules, approvals; product `approved` status will gate rule use.
- Lifecycle changes are audited but there is no dedicated stage-history table yet (arrives with
  Phase 2 events, which will record `loan.*` stage events with valid/recorded time).

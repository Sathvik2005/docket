# Mortgage platform: security model and production readiness assessment

Scope: Phases 1-5, 7 and 8 of `IntakeFlow_Mortgage_Operations_Intelligence_Architecture.md`.
Phase 6 (GPU fine-tuning, W&B, model registry) is **not built**. All data is synthetic.

## 1. Threat model (what the design defends against)

| Threat | Control | Evidence |
| --- | --- | --- |
| Cross-tenant data access | Every row has `tenant_id`; lookups use `get_owned` and answer 404 for other tenants' IDs | `test_mortgage*.py` tenant-isolation tests per area |
| Unauthenticated access | Every route depends on a permission check; sweep test calls every `/mortgage`, `/ai`, `/improvement` route without a token | `test_mortgage_security.py::test_every_mortgage_route_rejects_unauthenticated_requests` |
| Privilege escalation / insider abuse | Permission codes, never role names; segregation of duties (below) | `test_rbac.py` plus per-feature 403 tests |
| Tampering with history | Append-only DB triggers (events, facts, evaluations, replay results, release records, dataset versions); hash chain over events with an integrity endpoint | `test_mortgage_intelligence.py`, `test_improvement.py`, `test_ai_datasets.py` |
| Model/LLM inventing policy | Rules are validated data (no code, no model output); approval needs an approved cited guideline, passing tests and a different approver | `test_mortgage_rules.py` |
| Unverified or sensitive events driving actions | Rules may only be triggered by verified events; sensitive event/fact types need a permission and evidence; rules cannot read sensitive facts | `test_mortgage_rules.py`, `test_mortgage_intelligence.py` |
| Bad data becoming training data | Only explicitly reviewed fields from approved, override-free tasks enter datasets; exclusions are counted by reason | `test_ai_datasets.py` |
| Unreviewed automation | A matched rule only *proposes* an action; a person must execute it; replay writes no evaluations, actions or events | `test_mortgage_rules.py`, `test_improvement.py` |
| Sensitive data leakage | Names and values are never written to audit details or logs; identifiers are stored as keyed hashes; dataset values leave only through an audited export | `test_sensitive_names_never_reach_the_audit_log` |

### Segregation of duties
Event recorder cannot verify their own event. Rule author cannot approve their rule. Guideline
author cannot approve their guideline version. Improvement proposer cannot release it. The
administrator authors rules and datasets but cannot approve them or decide reviews.

## 2. Privacy and retention
- Sensitive event and fact types are flagged in `mortgage/taxonomy.py` and hidden from callers
  without `mortgage_events:read_sensitive`.
- Legal holds (`/mortgage/cases/{id}/legal-holds`, permission `legal:manage`) block closing a case
  and exclude it from retention review.
- Retention: `INTAKEFLOW_RETENTION_CLOSED_CASE_DAYS` (default 2555) drives a **report only**
  (`/mortgage/retention/report`). Nothing is deleted: events, audit rows and dataset versions are
  append-only by design. A real archival/erasure procedure needs legal sign-off and is not built.
- No data is sent to external experiment tracking: there is no W&B integration (Phase 6 not built).

## 3. Readiness status

| Area | Status |
| --- | --- |
| Tenant isolation tests | Pass (SQLite dev mode). Not yet run on Postgres. |
| Threat model | This document; no external review. |
| Privacy / retention | Policy and report implemented; deletion procedure **not built**. |
| Backup / restore | Procedure in `docs/guides/mortgage-runbooks.md`; **never exercised**. |
| Load testing | **Not done.** SQLite dev mode is single-writer and not a performance target. |
| GPU cost controls | Not applicable until Phase 6. |
| Model / rule regression tests | Rules: test cases gate approval; replay compares versions. Models: none yet. |
| Operational runbooks | `docs/guides/mortgage-runbooks.md`. |
| Postgres migrations 0011-0016 | Written to mirror the models; **not executed against Postgres** (none available during development). Run `alembic upgrade head` and `tests/test_migrations.py` before relying on them. |
| Frontend | Functional console; the visual redesign has not been done. |

**Verdict:** a complete, tested feature set for local/demo use. It is **not production-ready**
until the Postgres migration check, load test and backup/restore drill are done and Phase 6 scope
is decided.

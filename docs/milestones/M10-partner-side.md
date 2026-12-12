# Track B: simulated partner (Prompt 10, partner side)

**What changed.** New `partner_sim` module: simulated claims-management API with record validation, idempotency (same key + body → original response, different body → 409, concurrency-safe), persisted claims, test-only status endpoint, and nine fault modes plus recover-after-N and timed outages. Fault injection only when environment is local/test and the partner_sim flag is on, checked per request. Contract: [docs/partner-sim.md](../partner-sim.md).

**Files.** `backend/src/intakeflow/partner_sim/{__init__,settings,models,schemas,service,router}.py`, `backend/migrations/versions/b001_partner_sim.py`, `backend/tests/partner_sim/*`, `docs/partner-sim.md`; edited `backend/tests/test_migrations.py` (import sim models), `backend/tests/conftest.py` (ruff format only), `.env.example`, `docs/design/01` and `03` (actual setting names and tables), `docs/traceability.md`.

**Tests (actual).** `uv run pytest`: 92 passed (25 existing + 67 new). `tests/partner_sim` run 5 times in a row: 67 passed each time. `ruff check`, `ruff format --check`, `mypy --strict`: clean.

**Limitations.** Connection reset is a cut-off response, not a TCP RST. One global scenario. The nine Prompt 10 demonstrations need M08/M09 to be verified end to end.

**Risks.** The main thread must mount the router only in local/test, re-chain `b001`, and import `partner_sim.models` in `migrations/env.py` (otherwise autogenerate would propose dropping `sim_*`). The M09 delivery payload must match `ClaimSubmission` exactly (extra fields are rejected).

**Next.** M09 delivery engine against this partner, then record the nine demonstrations end to end.

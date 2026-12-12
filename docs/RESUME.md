# Resume notes (2026-10-26 23:00 UTC)

**Main:** M01–M16 merged (backend 527 tests, frontend 78; ruff, mypy, lint, build clean; clean Docker Compose install verified). Docs start at `docs/README.md`; final audit in `docs/traceability.md`.

**Next:** all prompt-pack milestones are done. Candidate follow-ups (case study): cross-document checks inside a package (fixes the 2 silent errors), a scheduler for retention/reconciliation (fixes the one audit FAIL), a real provider evaluated with the same suites. The user said they will supply test scenarios; add them as data under `backend/tests/scenarios/`.

**Open gaps** (see `docs/known-limitations.md`): per-partner outbound rate limit, review reassign/cancel endpoints, scheduled reconciliation, `update_claim` amendments, partner management API, hosted CI run.

**Local environment after a restart:**
1. Start `dockerd`, then `docker compose up -d postgres redis`.
2. In `backend/`: `set -a; . ../.env; set +a`, then `uv run alembic upgrade head`.
3. Demo stack: see `docs/guides/demo-walkthrough.md`. Fault injection and the webhook secret are set in the shell, not in `.env`.

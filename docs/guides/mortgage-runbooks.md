# Mortgage operations runbooks

Procedures only; none of the backup steps have been exercised in this repository.

## Local run without Postgres (SQLite dev mode)
`powershell -ExecutionPolicy Bypass -File scripts\dev-sqlite.ps1 [-Reset]`, then open
http://localhost:5173. Run a **single** worker in this mode. Not for production.
Optional real OCR: set `INTAKEFLOW_OCR_ENGINE=tesseract` (or `auto`); Tesseract must be installed.

## Integrity check of the event history
`GET /api/v1/mortgage/integrity/events` (needs `audit:read`). `ok: false` with `first_break_seq`
means an event or its position in the hash chain no longer matches. Treat as a security incident:
preserve the database, do not repair in place, compare against the last good backup.

## Roll back a bad rule release
1. Improvement & replay page, open the released proposal, **Roll back** (needs
   `improvement:approve`).
2. This retires the candidate and restores the baseline definition as a *new* approved version.
3. Check the live-monitoring panel and re-run evaluations on a sample case.

## Legal hold
Place with `POST /mortgage/cases/{id}/legal-holds` (administrator). A held case cannot be closed
and never appears in the retention report. Release with `POST /mortgage/legal-holds/{id}/release`.

## Backup and restore (Postgres, to be drilled before production)
- Back up the database with `pg_dump -Fc` on a schedule, plus the storage directory
  (`INTAKEFLOW_STORAGE_DIR`) at the same point in time; neither alone is a valid backup.
- Restore into an empty database, run `alembic upgrade head`, restore storage, start the API, then
  run the integrity check above and `uv run python -m intakeflow.evaluation run`.
- Record the restore time and any divergence; this drill has not been performed.

## Dataset export
Exports contain field values and are audited (`ai_dataset_version.exported`). Only
`ai:export_data` holders (administrator) can export. Treat the file as sensitive; delete after use.

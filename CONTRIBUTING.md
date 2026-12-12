# Contributing

Docket is free to use and change (MIT). Issues and pull requests are welcome.

## Get running in two minutes (no Postgres, Docker or Redis)

Windows: `scripts/dev-sqlite.ps1` creates the schema, seeds demo users, and starts the API, one worker and the frontend.

Anywhere else, see the SQLite section of [CLAUDE.md](CLAUDE.md) and the Docker quick start in the [README](README.md).

## Before you open a pull request

CI runs these; run them locally first.

```bash
# backend/   (the full suite needs Postgres; `docker compose up -d postgres redis`)
uv sync && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
# frontend/
npm ci && npm run lint && npm run typecheck && npm test && npm run build
```

- Endpoint, error, permission or config changes: run `uv run python -m docket.docsgen`. Generated docs are never hand-edited.
- Schema changes need an Alembic migration.
- New test scenarios go as data under `backend/tests/scenarios/`.
- All data is synthetic. Never commit real documents, secrets or `.env` files.

## Releases

Pushing a tag like `v0.1.0` publishes the backend image to `ghcr.io/sathvik2005/docket`.

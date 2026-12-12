## What and why

## Checklist
- [ ] Backend: `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest`
- [ ] Frontend: `npm run lint && npm run typecheck && npm test && npm run build`
- [ ] Ran `uv run python -m docket.docsgen` if endpoints, errors, permissions or config changed
- [ ] Added an Alembic migration if the schema changed

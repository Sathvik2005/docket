FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
# The storage directory must exist in the image: Compose seeds a new named volume from it,
# so it is owned by the app user instead of root.
RUN uv sync --frozen --no-dev && useradd --system --uid 10001 app \
    && mkdir -p /app/var/storage && chown -R app /app/var
USER app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn --factory intakeflow.main:create_app --host 0.0.0.0 --port 8000"]

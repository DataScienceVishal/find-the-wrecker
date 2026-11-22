FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev

FROM python:3.12-slim-bookworm AS runtime

WORKDIR /app
COPY --from=builder /app /app

# No /data directory here on purpose. The Container App mounts the Azure Files
# share there, and a missing /data is how the server knows nothing is mounted:
# it then refuses live LLM games rather than run with caps that reset.
ARG GIT_COMMIT=unknown
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DEADPAN_COMMIT=$GIT_COMMIT

EXPOSE 8000

CMD ["serve", "--host", "0.0.0.0"]

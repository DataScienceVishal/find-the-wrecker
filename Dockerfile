FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

# With this set, both syncs compile site-packages, so a container starting cold
# after scale-to-zero loads CrewAI and the rest from .pyc files instead of
# compiling them. The project itself is installed editable from src/, which uv
# leaves uncompiled, so its own modules still compile on first import.
ENV UV_COMPILE_BYTECODE=1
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

# A stalled Azure call ends a live game in about a minute, not fifteen, and the
# SDK makes no retries, for two reasons. The referee already asks once more
# after a rejected reply, and a retry after a timeout can pay twice for one
# failed call, since Azure may finish and bill the first request anyway. And
# Broadcast.stop() waits LLM_TIMEOUT_SECONDS plus 5 s for a call in flight,
# which covers one attempt and not two. A transient error ends that live game
# instead, and the server's cool-down then holds live games off for 15 minutes.
ENV LLM_TIMEOUT_SECONDS=60 \
    LLM_MAX_RETRIES=0

EXPOSE 8000

CMD ["serve", "--host", "0.0.0.0"]

# Build context is src/: the gateway deliberately has no agent-library dependencies.
FROM python:3.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app/runtime_gateway
COPY runtime_gateway /app/runtime_gateway

RUN uv sync --frozen --no-dev --no-editable --compile-bytecode \
    && groupadd --system runtime-gateway \
    && useradd --system --gid runtime-gateway --home /app/runtime-gateway runtime-gateway

ENV PATH="/app/runtime_gateway/.venv/bin:${PATH}"

USER runtime-gateway

EXPOSE 8880
CMD ["runtime-gateway"]

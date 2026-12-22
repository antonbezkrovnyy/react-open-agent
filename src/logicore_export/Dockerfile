# Build context is src/: only the independent exporter and vendored converter are required.
FROM python:3.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app/logicore_export

COPY mpsiem_xp_converter /app/mpsiem_xp_converter
COPY logicore_export /app/logicore_export

RUN uv sync --frozen --no-dev --no-editable --extra api --compile-bytecode \
    && groupadd --system logicore-export \
    && useradd --system --gid logicore-export --home /app/logicore-export logicore-export

ENV PATH="/app/logicore_export/.venv/bin:${PATH}"

USER logicore-export

EXPOSE 8803
CMD ["logicore-export-api"]

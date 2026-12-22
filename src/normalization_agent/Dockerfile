# Build context is src/: the runtime reads parser releases through its public library seam.
FROM python:3.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app/normalization_agent

COPY agent_core /app/agent_core
COPY mp_siem_sdk /app/mp_siem_sdk
COPY parser_agent /app/parser_agent
COPY normalization_agent /app/normalization_agent

RUN uv sync --frozen --no-dev --no-editable --extra api --compile-bytecode \
    && groupadd --system normalization-agent \
    && useradd --system --gid normalization-agent --home /app/normalization-agent normalization-agent \
    && mkdir -p /var/lib/normalization-agent \
    && chown -R normalization-agent:normalization-agent /var/lib/normalization-agent

ENV PATH="/app/normalization_agent/.venv/bin:${PATH}"

USER normalization-agent

EXPOSE 8801
CMD ["normalization-api"]

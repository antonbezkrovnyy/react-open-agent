# Build context is src/: taxonomy uses public parser/normalization contracts and its own schema.
FROM python:3.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app/taxonomy_agent

COPY agent_core /app/agent_core
COPY mp_siem_sdk /app/mp_siem_sdk
COPY parser_agent /app/parser_agent
COPY normalization_agent /app/normalization_agent
COPY taxonomy_agent /app/taxonomy_agent

RUN uv sync --frozen --no-dev --no-editable --extra api --compile-bytecode \
    && groupadd --system taxonomy-agent \
    && useradd --system --gid taxonomy-agent --home /app/taxonomy-agent taxonomy-agent \
    && mkdir -p /var/lib/taxonomy-agent/factory-archive/projections \
    && chown -R taxonomy-agent:taxonomy-agent /var/lib/taxonomy-agent

ENV PATH="/app/taxonomy_agent/.venv/bin:${PATH}"

USER taxonomy-agent

EXPOSE 8802
CMD ["taxonomy-api"]

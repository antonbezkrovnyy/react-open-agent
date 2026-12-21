# Build context is src/: only parser_agent, agent_core and mp_siem_sdk are copied.
FROM python:3.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app/parser_agent

COPY agent_core /app/agent_core
COPY mp_siem_sdk /app/mp_siem_sdk
COPY parser_agent /app/parser_agent

RUN uv sync --frozen --no-dev --no-editable --extra api --compile-bytecode \
    && groupadd --system parser-agent \
    && useradd --system --gid parser-agent --home /app/parser-agent parser-agent \
    && mkdir -p /var/lib/parser-agent \
    && chown -R parser-agent:parser-agent /var/lib/parser-agent /app/parser_agent

ENV PATH="/app/parser_agent/.venv/bin:${PATH}" \
    PARSER_INGESTION_TRACE_DIR=/var/lib/parser-agent/ingestion \
    PARSER_TRACE_PATH=/var/lib/parser-agent/traces/observations.jsonl

USER parser-agent

EXPOSE 8800
CMD ["parser-api"]

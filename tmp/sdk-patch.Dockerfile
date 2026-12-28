# Surgical patch of the stale mp-siem-sdk sidecar image: replace the Python package
# (server-side request schema) with the current source, keep the baked official SDK binaries.
FROM mp-siem-sdk:local

USER root
WORKDIR /app/mp_siem_sdk
COPY mp_siem_sdk /app/mp_siem_sdk
RUN uv sync --frozen --no-dev --no-editable --extra api --compile-bytecode \
    && chown -R mp-siem-sdk:mp-siem-sdk /app/mp_siem_sdk
USER mp-siem-sdk

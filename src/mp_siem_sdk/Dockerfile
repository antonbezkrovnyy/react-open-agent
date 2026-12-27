# The only image that contains the official MP SDK and its compatibility runtime.
FROM python:3.14-slim-bookworm AS sdk-packager

COPY mp_siem_sdk/scripts/prepare_linux_sdk.py /tmp/prepare_linux_sdk.py
COPY --from=sdk-dist PTSIEMSDK_GUI.5.2.4.1483-28.0.tar.gz /tmp/mp-siem-sdk.tar.gz
RUN python /tmp/prepare_linux_sdk.py /tmp/mp-siem-sdk.tar.gz /opt/mp-siem/sdk-baked

FROM mcr.microsoft.com/dotnet/runtime:10.0.0-noble AS dotnet-runtime

FROM python:3.14-slim-bookworm AS runtime

COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app/mp_siem_sdk
COPY mp_siem_sdk /app/mp_siem_sdk

RUN apt-get update \
    && apt-get install -y --no-install-recommends wine64 \
    && rm -rf /var/lib/apt/lists/* \
    && uv sync --frozen --no-dev --no-editable --extra api --compile-bytecode \
    && groupadd --system mp-siem-sdk \
    && useradd --system --gid mp-siem-sdk --home /app/mp-siem-sdk-home mp-siem-sdk \
    && mkdir -p /app/mp-siem-sdk-home /var/lib/mp-siem-sdk/wineprefix \
    && chown -R mp-siem-sdk:mp-siem-sdk /app/mp-siem-sdk-home /var/lib/mp-siem-sdk

COPY --from=dotnet-runtime /usr/share/dotnet /opt/dotnet
COPY --from=sdk-packager /opt/mp-siem/sdk-baked /opt/mp-siem/sdk-baked
COPY mp_siem_sdk/scripts/docker-entrypoint.sh /usr/local/bin/mp-siem-sdk-entrypoint
RUN chmod +x /usr/local/bin/mp-siem-sdk-entrypoint

ENV PATH="/app/mp_siem_sdk/.venv/bin:${PATH}" \
    DOTNET_ROOT=/opt/dotnet \
    DOTNET_ReadyToRun=0 \
    COMPlus_ReadyToRun=0 \
    WINEDEBUG=-all \
    WINEDLLOVERRIDES=winemenubuilder.exe=d \
    WINEPREFIX=/var/lib/mp-siem-sdk/wineprefix

USER mp-siem-sdk

EXPOSE 8870
ENTRYPOINT ["mp-siem-sdk-entrypoint"]
CMD ["mp-siem-sdk-api"]

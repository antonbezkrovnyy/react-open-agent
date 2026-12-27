#!/usr/bin/env bash
set -euo pipefail

# Initialize .NET and the Wine prefix before the first bounded replay, not during it.
/opt/mp-siem/sdk-baked/bin/rcc --version
/opt/mp-siem/sdk-baked/bin/normalizer-cli --version

exec "$@"

# Optional MP SIEM SDK mount

Set `MP_SIEM_SDK_HOST_ROOT` to a directory containing the official Linux-compatible
`rcc`, `normalizer-cli`, taxonomy, knowledge base and support libraries. Compose mounts
it read-only at `/opt/mp-siem/sdk`.

Set the corresponding `MP_SIEM_SDK_*` paths in `.env` to files below that mount. Empty
or unavailable SDK configuration is not replaced by emulation: official compile/replay
tools return their typed configuration error. Reference documentation is mounted
separately through `MP_SIEM_DOCS_HOST_DIR`.

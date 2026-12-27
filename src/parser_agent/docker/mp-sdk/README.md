# Optional MP SIEM SDK supporting-file mount

The shared `compose.mp.yaml` starts one `mp-siem-sdk` sidecar for Parser, Normalization and Taxonomy.
Agent images do not contain Wine, .NET or the SDK archive. Set `MP_SIEM_SDK_DIST_HOST_DIR` to the
directory containing `PTSIEMSDK_GUI.5.2.4.1483-28.0.tar.gz`; it is used only while building the sidecar.

The sidecar owns its executable, taxonomy and KB paths. `MP_SIEM_SDK_HOST_ROOT` mounts optional external
supporting files read-only at `/opt/mp-siem/sdk-external`; point sidecar `MP_SIEM_SDK_SCHEMA`,
`MP_SIEM_SDK_APPENDIX` or `MP_SIEM_SDK_LIB_PATH` there only when the selected rules require them.
Agents receive only `MP_SIEM_SDK_URL`, the explicit `mp_siem_8.0|mp_siem_28.0` profile and optional bearer.

For standalone Parser, use both files:

```powershell
docker compose -f compose.yaml -f compose.mp.yaml up -d --build --wait
```

Native mode does not start the sidecar. Local SDK execution remains available for development/tests
without `MP_SIEM_SDK_URL`; there is no automatic local/remote fallback. Final XP artifacts remain in
Taxonomy PostgreSQL, not in the sidecar or this mount. Wine compatibility is not MP import acceptance.

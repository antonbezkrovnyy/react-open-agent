# AGENTS.md — runtime_gateway

Synchronous runtime and on-demand authoring composition for Parser, Normalization and Taxonomy.

- The gateway communicates with agents only through HTTP APIs. Do not import agent packages, their
  storage, domain models, LLM loops or `rule_orchestration` into this package. Gateway owns only its
  independent `runtime_gateway_runs` / `runtime_gateway_stage_runs` schema and never writes agent registries.
- `RUNTIME_STATE_DATABASE_URL` is required and has no implicit local-file default. Compose supplies the
  selected-mode PostgreSQL DSN; isolated tests explicitly inject their own temporary store.
- `runtime_run_id` is created before the first upstream call and propagated as `X-Runtime-Run-Id` into
  runtime/research/read/error paths. Agent-local research/run/attempt IDs remain separate references.
  Identical RAW values in different calls receive different runtime run IDs; reads are by exact ID only.
- `POST /v1/process` is the single user entrypoint. `target=normalized` stops after Normalization;
  `target=event` also calls Taxonomy. Known releases always execute deterministically without LLM.
  Default semantic mode is `factory`: callers supply record_id/tenant_id/received_timestamp/raw_reference and
  receive typed Factory `result` with semantic `event_type` and exact `event_modules`, never a flat MP event. MP requires explicit `RUNTIME_TAXONOMY_MODE=mp`;
  MP-only proxies reject Factory mode before agent side effects. `persist=none` is the default; `persist=runtime`
  is Factory event-only and invokes archive/ClickHouse persistence with read-back. `authoring=never` does not
  prohibit these requested operational writes; failures never degrade silently to `persist=none`.
  `/v1/factory/modules/search` is a Factory-only HTTP proxy for tenant-scoped typed module search with
  `materialize=never|auto`; MP mode rejects it before Taxonomy calls, and physical archive paths stay upstream.
  Root Compose uses SeaweedFS + Iceberg + Polaris with pinned snapshots; Polaris credentials, REST/S3 endpoints
  and snapshot IDs are never exposed by this proxy. `/v1/factory/events/search` applies the same Factory-only guard
  and returns only complete `core + applied_modules + lineage + releases`, never partial assembled events.
- `authoring=never` forbids LLM, agent cases, drafts and registry releases; durable runtime audit writes
  are separate and documented. `authoring=auto` (the user-selected default) may call the
  owning agent's `/v1/research` only for `no_parser_matched`, `normalization_profile_not_found`,
  `taxonomy_mapping_not_found`, `factory_mapping_not_found`, `factory_active_release_missing` or
  `taxonomy_mp_artifact_not_found`. Ambiguity, invalid data, stale releases and other errors never trigger
  a blind retry. Pure MP `missing_required_field` and Factory `factory_module_incomplete` errors additionally allow
  read-only Taxonomy semantic discovery; Factory agent requests and deterministic discoveries use the same shared
  RequirementClient, exact evidence and `factory_record`. Only a complete bundle backed by exact historical evidence
  for the same RAW is created and executed once in the current run. Pending returns HTTP 202 with the durable run
  `running`; success requires a fresh deterministic replay.
  Each successful research stage is followed by deterministic replay. In particular, a Factory research response
  with `requirement_id` may have advanced Normalization internally: Gateway must run a fresh full `replay_only`
  pass before response/persistence instead of reusing the original normalization release or normalized payload.
- Only the owning agent creates cases, drafts, research or releases through its existing submit,
  validation and publication gates. Gateway never writes a registry or bypasses a gate. Blocked or
  unproven research is a failed response, not a guessed normalized/event result.
- Return `authoring.stages` with stage, decision, case/research/release IDs and open-feedback count.
  Full traces stay in owning trace catalogs/volumes. `GET /v1/runs/{id}` returns durable stage history;
  `GET /v1/runs/{id}/evidence` aggregates owning traces, open feedback and analysis runs by exact ID.
  Read models are allowlisted and omit host paths, DSNs, tokens and arbitrary tool payloads.
- Normalization/Taxonomy analysis is deterministic and read-only except its own audit runs/findings.
  Baselines advance only after succeeded audits; failed analysis cannot mutate a registry or close feedback.
- `/v1/requirements` is a proxy for the owning Taxonomy RequirementClient, not a Gateway controller.
  Root creation assigns a Gateway runtime_run_id and durable audit run; execute propagates exact revisions
  and marks run succeeded only after the final replay, pending remains running and failures remain failed.
- Taxonomy owns validated MP XP bytes in `taxonomy_mp_xp_artifacts`. Gateway returns `mp_artifact` metadata
  and proxies exact formula/graph/validation/ZIP downloads through `/v1/mp-artifacts`; it never stores XP
  in runtime run JSON or claims MP import acceptance. Native-tooling MP mappings are an explicit standalone
  diagnostic only; Gateway MP readiness rejects them in favor of the full XP-producing pipeline.
- `/health/ready` is the startup/readiness handshake: Parser and Normalization must report the selected
  `native|mp` target; Taxonomy must report matching `mode=factory|mp` and `target_mode`. A mismatch returns
  HTTP 503 `config_mode_mismatch` before the gateway is ready, without registry/case/research side effects.
- Upstream transport failures are HTTP 503 and contain only the exception type, not credentials,
  database DSNs, internal URLs or response secrets. Configuration diagnostics redact all URLs/tokens.
- Root Compose scopes its project, volumes and physical PostgreSQL database by `TAXONOMY_MODE`:
  `log-runtime-factory`/`log_runtime_factory` versus `log-runtime-mp`/`log_runtime_mp`. The selected
  pipeline and Gateway audit share that mode's DSN by default; run-specific `-p` projects remain isolated.
- The root `compose.yaml` is local/loopback runtime infrastructure, not a claim of production HA,
  TLS, network policy or multi-tenant authn/authz. Web and Rust are outside this stack. SearXNG is
  included for bounded documentation research; Gateway does not receive LLM credentials.
  `AGENT_ENV_FILE` supplies shared provider settings; optional `PARSER_AGENT_ENV_FILE`,
  `NORMALIZATION_AGENT_ENV_FILE` and `TAXONOMY_AGENT_ENV_FILE` override only their owning service. A reasoning
  model is a per-agent fallback after demonstrated model-side authoring failure, never a transport/gate bypass.
- Optional Compose profile `logs` starts Vector + VictoriaLogs with project-scoped volumes. Vector's Docker
  source must retain the exact `com.docker.compose.project` filter so run-specific projects never ingest each
  other's logs. The UI is loopback-only and does not replace owning durable trace catalogs.
  `scripts/smoke_logs_docker.py` proves Vector ingestion, structured fields, exact project isolation and UI on
  an isolated project without agent builds or LLM credentials; it stops its own emitters and preserves volumes.
- `scripts/smoke_docker.py` uses synthetic seeded releases and no LLM. `smoke_factory_docker.py` additionally
  proves default-Factory empty registry, model-authored genesis, typed process and identical restart replay.
  `smoke_factory_runtime_docker.py` proves archive/Core recovery plus cold-auto → warm-never → restart-never
  Iceberg reuse, all FieldTypes, late-arrival commits, failed-commit non-readiness, SeaweedFS multipart/Range/List,
  complete-event auto/incomplete/restart behavior and cross-tenant denial on an isolated project.
  `smoke_factory_research_docker.py` seeds only Parser deterministically, then uses real LLM research from empty
  Normalization and Factory registries. It requires capture/reason coverage upstream, deterministic rejection of partial
  transforms without full direct-source preservation, reviewed unused captures, exact closed-domain value maps,
  nondecreasing numeric severity, reusable subject-matter coverage for every distinct normalized value (or an emitted exact duplicate), a second compatible event without LLM or stale
  severity/device-version constants, negative applicability, complete-event restart behavior and zero open feedback
  in both owning agents.
  `smoke_authoring_docker.py` starts with empty
  registries, uses real LLM authoring in all three agents,
  correlates traces/analysis by runtime_run_id and proves replay with `authoring=never` after restart. All use
  separate Compose projects/volumes and never reset existing user registries.

Checks: `uv run ruff check .`, `uv run pyright`, `uv run pytest -q -m "not db"`. Runtime/readiness tests marked
`db` create a unique database on the isolated `parser_test` PostgreSQL cluster and drop only that database after
disposing its pool; config/container tests never open the placeholder DSN. SQLite is not a Gateway fallback.
From the repository root,
validate topology with `$env:PARSER_TARGET_MODE="native"; docker compose config --quiet`.
Run the deterministic Docker smoke after runtime contract/topology changes and the live authoring
smoke after research contracts, agent loops/prompts or authoring orchestration changes. Review feedback
from the live run; open feedback must be zero before claiming success.

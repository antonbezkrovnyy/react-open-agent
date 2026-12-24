# AGENTS.md — services/

- Services own all embedding/provider and reference-file I/O. Engine stays pure;
  storage receives only already loaded domain snapshots and performs persistence.
- The index always covers the entire selected snapshot: fields + Enum values + categories
  (666 documents for MP SIEM 8.0; 923 for MP SIEM 28.0), never only required fields.
  `load_taxonomy()` keeps legacy 8.0 as default; `load_taxonomy("mp_siem_28.0")` explicitly
  selects the new reference. Vectors and canonical
  all-document state are persistent per model in `taxonomy_semantic_embeddings` and
  `taxonomy_metadata`.
- Use `agent_core.embedding.encode/encode_many/lexical_score`; do not create a custom
  embedding algorithm. The taxonomy env wrapper builds the real configured provider
  by default; client and model can be injected for isolated tests.
- Compact mapping guidelines must preserve semantic invariants, not only fallback:
  action/object/status, complete monotonic severity maps, reviewed category branches,
  subject/event_src roles, dedicated targets and semantic preview review. Meaningful distinct
  strings use `datafield1..10` for 8.0 or `datafield1..20` for 28.0, and integers use
  `numfield1..5`, only when no dedicated non-automatic target fits; counters search `count.*`
  first. Search summaries retain
  `metadata`; compact inspection retains normalized `allowed_values`.
- Mapping search defaults to the current parser and three summaries. `all_parsers=True`
  opts into bounded sibling comparison with tokenized AND matching, constants/value_map
  content, sources in summaries and deterministic current-release/relevance ranking.
- Search remains available on provider failure. Report `provider_mode` honestly as
  `semantic`, `lexical` or `lexical_fallback:<diagnosis>`; never hide degradation.
  Failed lazy indexing rolls back and search remains read-only/lexical.
- `semantic_mode="lexical"` is for isolated tests/explicit local operation only. Do
  not globally disable a configured provider.
- `save_draft` accepts only version-zero snapshots. `publish_draft` is the sole release
  path: it validates every mapping target/order/coverage and exact evidence event,
  rechecks base and normalization releases under the active metadata lock, assigns a
  monotonic version and reindexes in the same transaction. Provider failure rolls back
  release, metadata, vectors and draft publication state; there is no partial publish.
  MP target additionally requires controller-owned official formula validation; exact XP bytes are inserted
  by the same transaction through `services.mp_artifacts`, with deterministic read-back and ZIP packaging.
  `list_latest_mp_formulas` is the complete read-only latest-per-parser source for independent Logicore Export;
  it has no list cap and performs no target-specific conversion.
- Public `RuntimeMpTaxonomy.map_normalized` accepts the canonical typed NormalizationResult,
  rebuilds its observation with actual ParserDefinition/FieldDefinition metadata, resolves the
  active mapping for parser_id + normalization_release and returns MappingResult without LLM.
  `map_raw` is the explicitly named convenience path through RuntimeNormalization; no
  compatibility `map` alias remains.
- Authoring controllers live in `services.authoring`: `AuthoringMpTaxonomy` owns the
  bounded MP research entrypoint and `AuthoringNativeTaxonomy` owns Factory research,
  finalization and replay. The former `agent.suggest`/`FactoryResearchService` names are removed.
- Case services derive verdicts and enforce row-locked single submit plus optimistic
  draft guards. Research and feedback are durable per run and consumed by the loop.
  Agent sessions expose local work only; controller alone calls save/publish.
- Dream review is deterministic/read-only. Apply may invoke only typed exact-evidence maintenance and
  fenced ordinary publication; duplicate review and feedback never authorize an automatic merge/close.
- Ingestion accepts successful typed NormalizationResult only. Covered input never calls LLM; researched
  input requires exact draft/official MP validation or Factory gates plus deterministic replay. Lease
  heartbeat/fences are mandatory around external mutations, and no DB transaction spans LLM/SDK work.

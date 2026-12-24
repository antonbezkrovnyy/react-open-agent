# AGENTS.md — storage/

- Storage imports only domain/public primitives and SQLAlchemy/Alembic. It never imports
  engine, services, agent or entrypoints; reference-file and embedding I/O stay in services.
- The schema is owned exclusively by `migrations/` and `taxonomy_alembic_version`.
  Runtime DDL and `Base.metadata.create_all` are forbidden.
- Only consumed tables belong here: metadata, releases, drafts, semantic embeddings,
  cases, per-run research/feedback, traces/analysis, validated downloadable MP XP artifacts, plus the
  Dream/outbox tables consumed by `taxonomy-dream` and `taxonomy-ingest` (migration 0011).
  Dream and ingestion claims/final writes use owner-token CAS and absolute leases; stale decisions stay in services.
- Repositories perform persistence and dialect-compatible upserts. Release eligibility,
  validation, stale decisions and provider policy belong to services.
  `list_latest_artifacts` selects max `taxonomy_release` per parser+taxonomy reference (not latest `created_at`) without a cap;
  its consumer is the read-only Logicore formula source and it must stay dialect-compatible.
- ORM objects do not escape their session. Public read helpers return domain models or
  plain dictionaries; expected data failures use catalogued `ok: false` responses.
- Publication inserts releases only through `services.publication.publish_draft`; active
  metadata is row-locked and reindex rollback includes release, metadata and draft state.
- Every schema change requires an explicit migration plus PostgreSQL upgrade/downgrade roundtrip.
  Former SQLite suites use unique disposable PostgreSQL databases and are marked `db`; no fallback driver remains.

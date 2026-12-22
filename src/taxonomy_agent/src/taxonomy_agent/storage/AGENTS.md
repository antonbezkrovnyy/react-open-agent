# AGENTS.md — storage/

- Storage imports only domain/public primitives and SQLAlchemy/Alembic. It never imports
  engine, services, agent or entrypoints; reference-file and embedding I/O stay in services.
- The schema is owned exclusively by `migrations/` and `taxonomy_alembic_version`.
  Runtime DDL and `Base.metadata.create_all` are forbidden.
- Only consumed tables belong here: metadata, releases, drafts, semantic embeddings,
  cases, per-run research/feedback, traces/analysis and validated downloadable MP XP artifacts.
  Outbox/Dream tables require a later phase with an actual consumer.
- Repositories perform persistence and dialect-compatible upserts. Release eligibility,
  validation, stale decisions and provider policy belong to services.
  `list_latest_artifacts` selects max `taxonomy_release` per parser (not latest `created_at`) without a cap;
  its consumer is the read-only Logicore formula source and it must stay dialect-compatible.
- ORM objects do not escape their session. Public read helpers return domain models or
  plain dictionaries; expected data failures use catalogued `ok: false` responses.
- Publication inserts releases only through `services.publication.publish_draft`; active
  metadata is row-locked and reindex rollback includes release, metadata and draft state.
- Every schema change requires an explicit migration plus SQLite upgrade/downgrade
  roundtrip. PostgreSQL integration coverage is marked `db` and uses the same migration.

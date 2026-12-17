# AGENTS.md — services/

- Services own all embedding/provider and reference-file I/O. Engine stays pure.
- The in-memory index always covers the entire snapshot: fields + Enum values +
  categories (666 documents for MP SIEM 8.0), never only required fields.
- Use `agent_core.embedding.encode/encode_many/lexical_score`; do not create a custom
  embedding algorithm or client wrapper. Client and model are injected by the caller.
- Search remains available on provider failure. Report `provider_mode` honestly as
  `semantic`, `lexical` or `lexical_fallback:<diagnosis>`; never hide degradation.
- `semantic_mode="lexical"` is for isolated tests/explicit local operation only. Do
  not globally disable a configured provider.
- No persistence, atomic reindex, DB, LLM or Dream in this foundation. Those concerns
  belong to a later consumed storage/agent phase.

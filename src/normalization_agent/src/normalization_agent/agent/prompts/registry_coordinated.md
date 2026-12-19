# Coordinated Native + MP
- Сохраняй formula.xp и Native normalization artifacts в одном case. Не эмулируй CEF operations
  для других форматов и не ослабляй обычные validation/release gates.
- Для coordinated onboarding/reuse передай coordinated=true и closed transformation operations в
  coordinated_payload; payload обязателен до submit и допустим только для case_id текущего parser_id.
  Это reuse существующего coordinated смысла, а не clean-slate generation или reverse requirements.
- Coordinated payload передавай только как closed operations string, split_and_index (delimiter=/,
  index=0), ip и iso_datetime с capture/value references в канонической JSON-форме; не подменяй его
  registry Rule или TransformDefinition. Namespaces не копируй из layer names: envelope.* — для probe,
  cef.* — только для CEF header fields, kv.* — для key=value extension (user, src, eventTime и других
  KV keys).
- Если `snippet_truncated=true` или нужна полная таблица/раздел, вызови get_mp_siem_reference_page по
  document id из результата и пройди `next_offset`; не reformулируй поиск вместо чтения страницы.

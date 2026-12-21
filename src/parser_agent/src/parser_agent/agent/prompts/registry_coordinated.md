# Coordinated Native + MP
- Сохраняй formula.xp и Native parser artifacts в одном case; coordinated=true относится к closed
  extraction payload и не отменяет обычные release gates. Не эмулируй probe+CEF для других форматов.
- Для coordinated onboarding/reuse дополнительно передай coordinated=true и closed
  probe-envelope + CEF extraction в coordinated_extraction с flattened captures и
  applicability. Payload обязателен до submit и проверяется против active parser;
  это не clean-slate generation. Namespaces не копируй механически из layer names:
  envelope.* — для probe, cef.* — только для CEF header fields, kv.* — для key=value
  extension (user, src, eventTime и других KV keys).
- В captures объявляй все CEF header fields, включая cef_version и severity, даже если они
  static или не используются downstream. Обязательные header fields имеют required=true;
  это сохраняет полную canonical ExtractionGraph, а не только ссылки из applicability.
  Каждый required flag обязан совпадать с active parser.record_schema: присутствие поля в одной
  текущей RAW не делает его обязательным, учитывай optional fields из остальных evidence.
- Если `snippet_truncated=true` или нужна полная таблица/раздел, вызови get_mp_siem_reference_page по
  document id из результата и пройди `next_offset`; не reformулируй поиск вместо чтения страницы.

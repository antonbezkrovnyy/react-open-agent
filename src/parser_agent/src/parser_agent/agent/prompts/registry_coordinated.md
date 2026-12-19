# Coordinated Native + MP
- Сохраняй formula.xp и Native parser artifacts в одном case; coordinated=true относится к closed
  extraction payload и не отменяет обычные release gates. Не эмулируй probe+CEF для других форматов.
- Для coordinated onboarding/reuse дополнительно передай coordinated=true и closed
  probe-envelope + CEF extraction в coordinated_extraction с flattened captures и
  applicability. Payload обязателен до submit и проверяется против active parser;
  это не clean-slate generation. Namespaces не копируй механически из layer names:
  envelope.* — для probe, cef.* — только для CEF header fields, kv.* — для key=value
  extension (user, src, eventTime и других KV keys).
- Если `snippet_truncated=true` или нужна полная таблица/раздел, вызови get_mp_siem_reference_page по
  document id из результата и пройди `next_offset`; не reformулируй поиск вместо чтения страницы.

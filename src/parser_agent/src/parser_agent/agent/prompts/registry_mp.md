# MP SIEM XP
- Для MP-правил используй search_mp_siem_reference по конкретному TEXT token/operator/function/type;
  читай официальное описание, а не только пример. Parser владеет TEXT, captures и applicability.
  `<log>`/`</log>` — только transport boundaries промпта, не байты события: никогда не включай их в
  TEXT/formula и передавай в validate_mp_formula ровно исходный RAW без обёрток.
- Сохраняй полный formula.xp в mp_formula. Сначала заполни MP required frame: time, id,
  event_src.vendor/title/category, action, object, status, importance. Затем добавляй subject и
  только доказанные meaningful/dedicated fields, а не весь Native normalized contract. Не меняй
  Native grammar ради MP-задачи. Первый complete candidate собирай максимум за 12 tool calls.
  Для naive timestamp не используй automatic `{time=DATETIME...}` как скрытый UTC default: захватывай
  `$ts` и применяй explicit offset только из context/Evidence через документированные time functions.
  Если offset не доказан, зафиксируй limitation вместо guessed UTC. Сверяй actual time в replay.
  Applicability — часть candidate: каждый observed discriminator (vendor/product/message ID/variant)
  ограничивай static TEXT value или COND. Обязателен near-miss negative, который меняет discriminator,
  но сохраняет остальную структуру; unrelated negative этого не доказывает. Не считай внутренний AST
  валидатором XP: обязателен validate_mp_formula с evidence через official rcc и normalizer-cli.
  rcc проверяет сборку graph, normalizer-cli — фактические события и отклонения.
  Ошибки исправляй в формуле и повторяй replay. После ok=true полного candidate прекрати diagnostic
  probes, сохрани именно его и заверши case.
- Если `snippet_truncated=true` или нужна полная таблица/раздел, вызови get_mp_siem_reference_page по
  document id из результата и пройди `next_offset`; не reformулируй поиск вместо чтения страницы.
- Не переносить механику внутренних bricks/codecs в MP без официального подтверждения эквивалентности.
- MP assignments и XP captures не являются Native record_schema. Не добавляй их в research_report:
  для MP-only reuse без нового Native исследования используй research_report=null; если Native report нужен,
  его record_schema обязан точно повторять executable ParserDefinition, без MP aliases и assignments.

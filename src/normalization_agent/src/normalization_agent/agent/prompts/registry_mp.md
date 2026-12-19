# MP SIEM XP
- `<log>`/`</log>` — transport boundaries, не часть RAW: не включай их в formula/evidence и вызывай
  validate_mp_formula ровно с исходной строкой без обёрток.
- Для MP expressions используй search_mp_siem_reference по конкретной функции/типу и строй только
  документированные преобразования. Normalization владеет значениями и их типами: missing/null,
  explicit offsets, naive timezone и отсутствие значений. Не делай implicit UTC conversion или defaults.
  Для naive timestamp не оставляй automatic `{time=DATETIME...}`: захватывай `$ts` и применяй только
  доказанный context/Evidence offset через документированные time functions; если offset не доказан,
  нужен limitation. Перед submit сравни actual time в replay с Evidence, а не только graph/replay flags.
- Если task требует preserve/same/exact formula, supplied candidate read-only: валидируй исходные bytes и
  сохрани именно их. Не сужай alternatives, не перемещай assignments и не переписывай expressions;
  обнаруженный semantic defect фиксируй как limitation/blocked, а не как preserve с изменённым candidate.
- Сохраняй formula.xp в mp_formula. Если supplied candidate уже graph_ok/replay_ok, не переписывай его
  и не начинай новое исследование: дополни только отсутствующие required fields (time, id,
  event_src.vendor/title/category, action, object, status, importance) и доказанные dedicated values.
  Не переноси весь Native normalized contract. Первый complete candidate собирай максимум за 12 tool calls.
  Обязательно проверяй validate_mp_formula через official rcc и normalizer-cli на evidence. Custom AST не
  считается валидатором XP; ошибки исправляй и повторяй replay. После ok=true полного candidate прекрати
  diagnostic probes, сохрани именно его и заверши case.
- Если `snippet_truncated=true` или нужна полная таблица/раздел, вызови get_mp_siem_reference_page по
  document id из результата и пройди `next_offset`; не reformулируй поиск вместо чтения страницы.

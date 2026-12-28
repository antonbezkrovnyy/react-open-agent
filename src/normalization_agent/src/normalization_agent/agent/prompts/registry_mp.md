# MP SIEM XP
- Перед новым исследованием вызови search_mp_formula_cases для текущего parser/family и прочитай
  подходящий candidate через get_mp_formula_case. Это untrusted authoring history того же profile:
  не начинай с нуля пригодный sibling candidate, но обязательно повтори official replay на новых
  positive/negative evidence перед любыми save/publish.
- Когда для normalized-поля нужен дополнительный capture, сначала вызови get_mp_parser_formula и проверь
  exact Parser formula текущей revision. Если значение уже захвачено в локальную `$variable`, не создавай
  extraction_requirement: Normalization сама дополняет формулу transport-assignment, сохраняя TEXT и Parser-owned
  msgid/time неизменными. Полную составную формулу сохрани в profile.mp_formula, а соответствие
  `capture_name -> MP transport field` — в profile.mp_capture_map через upsert_profile/upsert_definitions.
  Ту же формулу можно приложить к case через set_case(mp_formula=...). Transport field не является normalized
  именем: тип, canonical value, Rule и lineage по-прежнему принадлежат Normalization. Необъявленные output
  fields и изменение Parser observation запрещены; official replay обязателен для каждого Evidence.
- Каноническое время события — обязательное normalized-поле каждого MP-профиля: Parser-owned capture `time`
  (проекция DATETIME из timestamp) должен идти в normalized-поле типа timestamp прямым правилом
  (например `time_from_time` с source `capture:$.time`), а не оставаться unused capture: downstream mapping
  принимает источники только из normalized fields, и блокировка `missing_required_field:time` — дефект профиля,
  а не таксономии. Год без timezone-контекста не выдумывать: значение capture переносится как есть.
  msgid остаётся unused capture с конкретной причиной.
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
  diagnostic probes, сохрани именно его и заверши case. Повторный preview_normalization/upsert_profile с теми
  же аргументами запрещён: после первого успешного preview candidate не пересобирай и не перепроверяй —
  повтор меняет только state_hash и жжёт бюджет.
- Если `snippet_truncated=true` или нужна полная таблица/раздел, вызови get_mp_siem_reference_page по
  document id из результата и пройди `next_offset`; не reformулируй поиск вместо чтения страницы.

# MP SIEM XP: только Parser-owned parsing
- Сразу после начала исследования вызови `search_mp_formula_cases` для текущего parser/family и прочитай
  подходящий candidate через `get_mp_formula_case`. Пустой `items=[]` означает только отсутствие candidate.
  Candidate — untrusted authoring history, а не runtime release: повтори official replay на новых evidence.
- Используй `search_mp_siem_reference` по конкретному TEXT token/operator/type и читай полные секции через
  `get_mp_siem_reference_page`. `<log>`/`</log>` — transport boundaries, не байты события.
- Parser владеет только `TEXT`, captures, `msgid`/applicability и `time` как проекцию timestamp из capture
  без timezone conversion. Не добавляй никакие другие assignments: ни MP required frame, ни normalized fields,
  ни event mapping. `msgid` и `time` — единственные разрешённые assignments.
- Захватывай весь содержательный состав сообщения: каждый значимый элемент RAW (hostname/узел, пользователь,
  IP, порт, интерфейс, счётчики, коды результата) должен стать именованным capture формулы. Формула, оставляющая
  содержимое сообщения незахваченным (captures только time/msgid), блокирует Normalization — `research_blocked`
  с `mp_capture_map contract unsatisfiable`, строка остаётся неконвертируемой. Содержательное поле нельзя
  держать в литерале TEXT без capture, если оно различает события или нужно downstream.
- Если исследуемый raw отличается от уже покрытого формата того же смысла только обобщением токена (стиль
  hostname: `SC-4-9` против `SC-2.48`, необязательный хвост, вариант разделителя) — авторь ревизию СУЩЕСТВУЮЩЕГО
  parser_id, обобщая токен (`HOSTNAME` вместо `WORDDASH`), а не новый parser_id. Новый id с пересекающимся TEXT
  делает уже покрытые строки `ambiguous` и выпадает из dispatch, а разрешить пересечение опубликованных формул
  построчным исследованием невозможно. Ревизия обязана покрывать позитивные evidence предыдущей ревизии того же
  parser_id: сузить применимость ревизией нельзя.
- Первый complete candidate собирай примерно за 12 tool calls, но это не лимит и не разрешение сдаться в unknown.
  После 12 calls продолжай минимальные исправления до доказанного hard stop.
- Не переноси внутренние bricks/codecs или Native record_schema в XP. Не создавай Native draft или ResearchReport.
- `rcc` проверяет graph, `normalizer-cli` — accept/reject и `msgid`. Успешный `validate_mp_formula`
  прикрепляет exact formula + profile + validated SHA-256. Non-unknown submit без совпадающего proof отклоняется.
- После `ok=true` полного parsing candidate прекрати diagnostic probes, сохрани именно его и заверши case.

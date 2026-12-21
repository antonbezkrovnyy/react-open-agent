# engine/ — детерминированная нормализация

Исполнение без LLM: из captures одного `parser_id` и профиля собрать
`normalized` + `lineage`. Тот же вход (snapshots + raw/captures + context) даёт
байт-в-байт тот же результат — движок вызывают пакетные прогоны и валидация
релизов. Timestamp-transform без года требует aware `context.reference_time` от
controller/ingestion; без него возвращается `timestamp_requires_reference_time`.
Движок не читает системные часы и не использует локальную зону хоста.

Собственного парсинга здесь нет: исполнение grammar — общий `parser_agent.engine.execute_parser`
(seam ядра); нормализатор зависит от parser-**domain** (схемы) и этого исполнения.
Вход движка — captures; `$raw` недостижим: `Rule` отбраковывает его ещё
валидатором домена.

## Файлы

| Файл | Поверхность |
|---|---|
| `normalize.py` | `expand_profile_rules` (развёртка ComponentBinding → `Rule` с provenance), `normalize` (главный проход: профиль → normalized + lineage + unused_captures + errors), `renormalize` (перепрогон предыдущего результата на новом профиле), `coerce_type`, `same_value`, `run_transform` |
| `transforms.py` | `TRANSFORM_IMPLEMENTATIONS` — реестр код-владемых реализаций (`lowercase_v1`, `to_integer_v1`, `bsd_timestamp_no_year_v1`, `bsd_timestamp_with_year_v1`, `timestamp_parts_v1`); `TransformError` — отказ значения с кодом |
| `validate.py` | `validate_normalization` — валидация релиза против active release парсеров: каждый Evidence-кейс прогоняется тем же `normalize`, ссылки (field/lookup/transform/component) сверяются по реестру; issues-список, без БД |
| `gates.py` | `pre_gate_errors` / `golden_errors` — гейты extraction-требований (покрытие, границы контракта, golden против текущего парсера); только списки ошибок |

## Семантика `normalize`

1. Парсер обязателен: `parser_not_found`, неудачный разбор →
   `parser_context_not_proven:<код>` (нормализатор не угадывает разбор).
2. Присланные captures/trace сверяются с фактическим исполнением:
   `captures_parser_mismatch`, `parser_trace_mismatch` — чужие captures не проходят.
3. Профиль ровно один и свежий: `duplicate_normalization_profile`,
   `normalization_profile_not_found`, `parser_release_mismatch:expected=…:actual=…`,
   сверка `parser_schema_version`.
4. Правила разворачиваются (`expand_profile_rules`), применяются с `conditions`
   и `priority`/`conflict_policy`; каждый выход — с `Provenance` (правило, источник,
   transform/lookup, context). Неиспользованные captures — `unused_captures`
   (факт, не ошибка). Отсутствующий `normalized` допустим, если он доказан
   правилами: значение может не встречаться в RAW, но обязано следовать из captures.

Ошибки слоя — коды в `result["errors"]`, никогда исключение на данных;
исключение — только сломанный реестр (невалидная модель не соберётся до движка).

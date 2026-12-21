# Решённые вопросы по доменным моделям (архив)

Записано 2026-12-11, решения завершены 2026-12-12. Открытых вопросов в этом
документе нет; он сохранён только как история контрактных решений.

## 1. FieldSpec — решено (2026-12-12)

**Сомнение:** не уверен, что FieldSpec вообще нужен. С другой стороны, он используется
в двух местах: `ParserDefinition.record_schema` (ядро) и `ResearchReport.record_schema`
(модели LLM).

**Что показал анализ кода (2026-12-11):**

Исполняется движком на каждой строке (`engine/execute.py::_record_schema_error`):
- `type` — проверка значения (`invalid_field_type:…`, ip/hex/timestamp/boolean/integer);
- `category="static"` + `value` — поле-константа (`static_field_mismatch`);
- `allowed_when` / `required_when` — условные поля (`forbidden_field`, `missing_conditional_field`);
- `required` — синхронизация с `required_fields` (`schema_required_mismatch`), вход в `ParserOutputContract`;
- язык сверки отчёта с парсером: `research_schema_mismatch` (`agent/validation.py`).

Не исполняется логикой: `role` (только эхо в semantic/UI), `sources` (write-only
provenance: ни один промпт URL обратно не подаёт), `confidence` (гейтов нет).

**Решение (2026-12-12):** модель остаётся — она исполняема и это контракт выхода.
`role` / `confidence` / `sources` вырезаны (читателей нет; заполняемые LLM поля
без читателя ещё и шумят в `canonical_hash`). Попутно закрыта дыра: ветка `json`
в `field_type_error` (раньше `type="json"` не проверялся).

## 2. CaptureCondition — решено (2026-12-12)

**Сомнение (2026-12-11):** не уверен, что CaptureCondition нужен — «если в реестре
нет парсеров с непустым applicability, модель кажется мёртвой».

**Решение:** оставляем — посылка устарела. Эталонный cisco-реестр использует модель
системно (`app=ASA`, `host present`, `hit_kind="first hit"`, `interval_seconds
present`): парсеры одной грамматики разведены именно conditions'ами, без них dispatch
на корпусе был бы `ambiguous` навсегда («первый match» запрещён `agent/validation.py`).
Исполняется на каждой строке (`_applicability_error`, `not_applicable:…`), входит в
`ParserOutputContract`. Из трёх предикатов `one_of` в эталонном реестре не используется
(живёт в юнит-тестах) — оставлен как минимальная union-форма: без неё N значений =
N парсеров-побратимов.

## 3. EvidenceCase.expected — решено (2026-12-12)

Описание обещало «пусто = только факт совпадения», но пустой `expected` при
непустых `required_fields` (а они `min_length=1`) гарантированно ловит
`missing_expected_captures` — легальной пустой формы не было. Исправлено: форма —
`min_length=1` (пустой dict запрещён модели), описание — честное. Покрытие
`required_fields` остаётся проверкой `validate` (issue `missing_expected_captures`
— recoverable-подсказка LLM, превращать её в жёсткий конструкторский error нельзя).

**Дополнение (2026-12-12, бой case-form):** пустой `expected` снова легален, но
как **транзитная**, не финальная форма: `_fill_expected_evidence` в сборке
(`engine/build.py`) дописывает захваты прогоном парсера по raw до validate,
непустые значения не переписываются никогда (иначе evidence перестанет пинить
поведение). Причина: модель и так копировала в expected ровно вывод `execute` —
те же байты ценой 18K output-токенов одним tool-call (упёрлось в лимит 16 384
у модели-кандидата). Выводимые байты считает код, а не пересказывает LLM
(§7 DESIGN_case-form). Неразобранная строка остаётся пустой — validate честно
возвращает `missing_expected_captures`/`positive_evidence`.

## Остальные модели реестра

Вопросов нет (Literal, Atom, Composite, слои, ParserDefinition, RegistrySnapshot,
ResearchReport, ParserResponse). Из слоёв вычищено (2026-12-12): `params` перенесён
из `LayerBase` в `CodecLayer` (читался только codec-веткой `engine/execute.py`,
у pattern-слоёв молча игнорировался); вырезана мёртвая ветка `codec == "regex"`
из `engine/pipeline.py` (хвост эпохи regex-композитов: в закрытом наборе
`CodecLayer.codec` её нет, из domain'а недостижима).

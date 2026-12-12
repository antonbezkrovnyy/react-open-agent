# Открытые вопросы по доменным моделям

Записано 2026-12-11 в ходе разбора доменного слоя. Вернуться к решению позже.

## 1. FieldSpec — под вопросом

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

Не исполняется логикой (кандидаты на упрощение):
- `role` (terminal/intermediate) — только текст в semantic/UI;
- `sources` — только provenance (URL документации);
- `confidence` — потребителей в движке не найдено.

**Открытый вопрос:** нужен ли FieldSpec целиком; если оставляем — резать ли
`role` / `sources` / `confidence`.

## 2. CaptureCondition — под вопросом

**Сомнение:** не уверен, что CaptureCondition нужен.

**Что показал анализ кода (2026-12-11):**

Исполняется на каждой строке: `engine/execute.py::_applicability_error` отклоняет
парсер (`not_applicable:…`), если captures не удовлетворяют условию
(equals / one_of / present). Назначение — развести парсеры одной семьи с одинаковой
грамматикой и разным смыслом (например `hit-mode=deny` vs `permit`); без него dispatch
даёт `ambiguous` навсегда, а «выбор первого match» запрещён (`agent/validation.py`).
Участвует в `schema_version` контракта, отдаётся в UI и в тул `inspect`.

Если сейчас в реестре нет парсеров с непустым applicability, модель кажется мёртвой,
но нужна с первым же конфликтом грамматик.

**Открытый вопрос:** оставляем как есть (резервный механизм) или упрощаем.

## Остальные модели реестра

Вопросов нет (Literal, Atom, Composite, слои, ParserDefinition, RegistrySnapshot,
ResearchReport, ParserResponse).

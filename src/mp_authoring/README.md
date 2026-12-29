# mp_authoring — один агент на MP-контур

Одна bounded LLM-петля авторит **всю цепочку** для строки: парсерскую XP-формулу →
normalization-профиль → taxonomy-маппинг, и публикует все три стадии через
существующие детерминированные пути. Решение владельца от 29.12: трёхагентный
MP-контур падает на швах (маппинг строился в отрыве от формулы, captures терялись
между контурами, release-pins расползались) — merge'уется авторинг-петля, не движки.

## Границы (не нарушать)

- **Три движка и три гейта остаются раздельными и детерминированными**: компиляция +
  official replay формулы (rcc/normalizer-cli), equivalence-валидация нормализации,
  mapping-валидация + official replay таксономии. Вердикты деривирует код; модели
  верить нельзя — всё через инструменты-гейты.
- **Реестры не сливаются**: публикации идут через существующие пути (parser mp_cases,
  normalization drafts/releases, taxonomy drafts + XP-артефакты), но одной сессией —
  release-pins согласованы по построению.
- Пакет — композиционный корень: импортирует публичные сервисы и сессии трёх агентов;
  свои слои — `services → {agent, entrypoints}`, домен минимальный.

## Инструменты петли (все детерминированные)

- `search_mp_reference` / `get_mp_reference_page` — официальная документация MP SIEM (SDK).
- `inspect_chain` — dispatch строки +/releases трёх реестров.
- `search_formula_cases` / `get_formula_case` — authoring history парсера.
- `validate_formula` — SDK compile + replay + parser-scope (msgid/time only).
- `submit_parser_formula` — старт кейса, fill_form, mark_case_submitted (formal parser stage).
- `upsert_normalization_*` / `preview_normalization` / `validate_normalization` /
  `save_normalization_draft` — сессия нормализатора (equivalence-гейт).
- `search_taxonomy_fields` / `upsert_mapping` / `preview_event` / `validate_mapping` —
  сессия таксономии.
- `publish_chain` — финальный гейт: MP-артефакт (official compile+replay с expected
  event) → save_draft → publish_draft таксономии; возвращает итоговое событие.

## Приёмка контура

eurohim.log через `mp-authoring run-corpus` → 12+ правил за один проход без
много-попыточного флэйлинга.

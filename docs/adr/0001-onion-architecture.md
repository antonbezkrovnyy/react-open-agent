# ADR 0001: Луковичная архитектура Parser Registry

## Статус

Принято.

## Контекст

До рефакторинга доменные модели, execution, PostgreSQL и publication orchestration
были связаны в крупных корневых модулях. Storage вызывал runtime для publication,
semantic смешивал provider и persistence, а agent зависел от этих деталей напрямую.
Стоимость изменений увеличивали скрытые циклы и отсутствие быстрых unit-проверок.

Требовалось сохранить детерминированные `covered / ambiguous / unknown`, tool API и
`ParserResponse`, а также все historical releases и research-артефакты.

## Решение

Использовать луковичную архитектуру с зависимостями внутрь:

```text
entrypoints → agent → services → engine
                     services → storage
engine → domain
storage → domain
```

- `domain` содержит независимые модели, primitives, issues и tool contracts.
- `engine` выполняет build/execute/dispatch/validate без БД и внешних слоёв.
- `storage` ограничен ORM, repositories, `SessionFactory` и транзакциями.
- `services.publication` оркестрирует stale → evidence → validate → release → index
  с `with_for_update` и rollback при semantic index failure.
- `agent` и `entrypoints` являются внешними адаптерами; корневые модули остаются
  compatibility shim-ами.
- Схема БД изменяется только Alembic-миграциями с обратимым downgrade.
- `registry_base.py` и `schemas.py` сохранены в `legacy/` и не используются runtime.
- Generated research/build/tmp-артефакты хранятся вне git и перемещаются, а не
  удаляются. Текущее хранилище:
  `C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts`.

## Последствия

- Fast engine/domain tests не требуют PostgreSQL; DB integration явно помечен `db`.
- Import contracts блокируют обратные зависимости.
- Старые entrypoints и Web UI продолжают работать через compatibility shim-ы.
- Tool JSON получил только `schema_version`; `ParserResponse`, tool names и prompt
  text не изменились.
- Новые research-артефакты создаются в игнорируемом `research/`; существующие
  артефакты сохранены во внешнем хранилище.
- Изменение границ требует обновления ADR, README и import contracts.

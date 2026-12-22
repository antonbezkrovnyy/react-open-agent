# AGENTS.md — vendored mpsiem-xp-converter

Правила для maintainer/AI-агента. Пользовательская документация — `README.md`, происхождение — `VENDORED.md`, исходный справочник — `UPSTREAM_README.md`.

## Назначение и границы

- Это vendored third-party конвертер MP SIEM правил в Saturn VRL/YAML.
- Единственный текущий потребитель монорепо — `logicore_export`, только normalization.
- Пакет не импортирует агентов, Taxonomy, storage, Logicore Export, LLM SDK или Runtime Gateway.
- Публичный API — только верхнеуровневый `mpsiem_xp_converter`. Импортировать `lib.*` из других пакетов запрещено.
- Correlation и legacy сохранены как upstream-код, но не имеют монорепо-потребителя. Не развивать их без отдельного подтверждённого consumer.

## Инварианты

- Один входной normalization rule даёт ровно один `results` item в исходном порядке.
- В YAML попадают только `success`; `failure` содержит исходную русскую диагностику и не прерывает batch.
- YAML собирается только штатными `dump_*`; сторонний потребитель не редактирует VRL постфактум.
- Успешная конвертация не является Saturn replay, Logicore acceptance или доказательством runtime helpers.
- Нельзя чинить неподдерживаемую формулу через LLM или отдельный одноразовый путь.

## Разрешённые локальные отличия от upstream

1. Packaging через `uv`/Hatch и общий Python 3.14/Pydantic 2 stack.
2. Импорты исходных v1-моделей через `pydantic.v1`.
3. Удаление доказуемо неиспользуемого `curses.ascii.isascii` для Windows.

Любое новое отличие — только минимальное compatibility fix с тестом, воспроизводящим проблему. Список обновляется одновременно в `README.md` и `VENDORED.md`. Нельзя незаметно переписывать grammar, AST или VRL emitter.

## Обновление из upstream

1. Зафиксировать upstream URL и точный commit в `VENDORED.md`.
2. Обновить runtime `src/mpsiem_xp_converter/**`, `tests/**` и `UPSTREAM_README.md` из одного снапшота.
3. Не перезаписывать локальные `README.md`, `AGENTS.md`, `VENDORED.md`, `pyproject.toml` и `justfile` без сравнения.
4. Повторно применить/проверить Pydantic v1 compatibility imports и Windows-specific unused import.
5. Проверить, что публичный normalization facade и result contract не изменились; если изменились — отдельно адаптировать `logicore_export`.
6. Прогнать полный набор этого пакета, затем полный `just test` в `logicore_export`.
7. В описании изменений отдельно перечислить upstream diff и локальные compatibility diff.

## Проверки

```powershell
uv sync
just test
just test-fast
```

Перед завершением изменения обязателен полный `just test`, даже если менялся только packaging. Тесты не требуют БД или live LLM. Предупреждения upstream SLY/fixtures не следует маскировать или «чинить» без отдельного доказанного дефекта.

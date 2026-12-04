# Parser Pack YAML — экспорт парсера или Family

## Назначение

Конкретный ParserDefinition или вся выбранная Family выгружаются в человекочитаемый YAML вместе с зависимостями, необходимыми для самостоятельной работы на другой системе. Файл предназначен для sharing, Git review и последующей загрузки в пустую или существующую базу. Полный Registry экспортируется только явным выбором Family, если она содержит весь нужный набор; глобального экспорта всей БД нет.

Сейчас реализован **только экспорт**. Импорт пока отсутствует.

## Скачивание

В UI откройте **«Парсеры»** и нажмите значок скачивания напротив нужного `parser_id` или в заголовке Family.

API:

```text
GET /api/exports/parser-pack.yaml?parser_id=solaris.sshd.received_disconnect
GET /api/exports/parser-pack.yaml?family=solaris.sshd
```

Нужно указать ровно один `parser_id` или `family`. Ответ — attachment `<parser_id|family>.yaml` с `application/yaml; charset=utf-8`. Неизвестный selection возвращает 404, отсутствующий или двойной selection — 400.

## Содержимое

```yaml
pack_format: parser-pack-v1
created_at: 2026-12-03T15:00:00+00:00
registry_format: bricks-v1
source:
  release: 20
  content_hash: ...
  parser_id: solaris.sshd.received_disconnect
selection:
  mode: parser
  parser_id: solaris.sshd.received_disconnect
family_descriptions:
  solaris.sshd: Solaris OpenSSH events
literals: []
atoms: []
composites: []
parsers: []
research: []
feedback: []
pack_hash: ...
```

В pack входят только:

- выбранный ParserDefinition или все ParserDefinition выбранной Family с Layers, applicability, RecordSchema и Evidence;
- description только этой Family;
- Literal, Atom и Composite из объединённого dependency closure без дублей;
- Research только с `response.parser_id` из выбранного набора;
- Feedback, связанный с выбранными parser_id или их positive/negative RAW.

Никаких других парсеров, Families или неиспользуемых компонентов.

`source.release` и `source.content_hash` описывают исходный полный Registry. `source_id` в Research — идентификатор исходной БД, а не гарантированный ID после переноса.

Не экспортируются drafts, releases history, runtime metrics, traces, embeddings, Database URL и API keys. Embeddings являются перестраиваемым производным индексом.

Evidence может содержать чувствительные RAW. Перед передачей файла его необходимо просмотреть.

## YAML-сериализация

- regex, RAW и длинные описания записываются block scalars (`|-`);
- Unicode сохраняется;
- строки вроде `on`, `0x0`, `None` остаются строками;
- YAML anchors/aliases не генерируются;
- порядок секций и сущностей стабилен.

`pack_hash` считается по каноническому JSON-представлению `pack_format` и содержимого, исключая `created_at` и сам `pack_hash`. Форматирование YAML не определяет идентичность.

Тесты подтверждают round-trip без потерь, точный dependency closure, исключение чужих parsers/Research/Feedback и восстановление standalone `RegistrySnapshot`. Family-тест доказывает включение всех её parsers без дублирования общих компонентов.

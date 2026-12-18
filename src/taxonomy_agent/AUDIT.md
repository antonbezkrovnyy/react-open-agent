# Аудит taxonomy_agent — 2026-12-18

Документ фиксирует фактические гарантии текущего среза, найденное расхождение и
границы acceptance. Он не заменяет правила в `AGENTS.md` и публичный контракт в
`README.md`.

## Что проверено

- Входной контракт: `NormalizationResult + ParserDefinition/FieldDefinition metadata
  → TaxonomyObservation`; RAW доступен только как untrusted evidence.
- Полный MP SIEM 8.0 reference: 212 fields, 232 Enum values, 222 categories и 666
  searchable documents с RU/EN описаниями и aliases. Exact, semantic и hybrid search
  используют один полный corpus, включая optional `datafield*`/`numfield*`.
- Детерминированный mapping: плоский event, required fields, типы/Enum/categories,
  запрет unknown/automatic targets, provenance каждого output и стабильные errors.
- Case/research/feedback: verdict выводится кодом, agent tools не сохраняют и не
  публикуют; только controller вызывает save/publish после независимой валидации.
- Persistence: собственные Alembic migrations, versioned drafts/releases и атомарная
  публикация с semantic reindex.

## Найденная проблема и исправление

Формальная проверка раньше требовала лишь непустую `unused_normalized_reason`.
Поэтому mapping мог пройти validation и replay, но потерять meaningful value с
правдоподобной причиной «нет dedicated taxonomy field». На Cisco first_hit это
проявилось на двух ACL hash codes.

Исправление сделано на общем уровне, без vendor-specific user prompt:

1. System prompt и compact `get_mapping_guidelines` требуют сохранять meaningful
   distinct strings в свободные `datafield1..10`, signed integers — в `numfield1..5`.
2. Dedicated target имеет приоритет: перед `numfield*` для counter нужно искать
   `count.*`; для packet/ACL hit counter подходит `count.packets`.
3. Дубли, transport-only metadata, исчерпанная ёмкость и неподдерживаемый тип могут
   остаться unused только с конкретной причиной.
4. `tmp/smoke_agent.py` проверяет не только `submitted new_mapping`, но и фактические
   targets/values: оба hash code, hit kind, interfaces и hit counter обязаны присутствовать.

Для ASA 106100 смысл hash codes подтверждён официальной документацией Cisco: первый
относится к object-group ACE, второй — к constituent regular ACE; это внутренние
идентификаторы сработавших ACL entries, видимые через `show access-list`, а не хэши
содержимого пакета. Источник:
<https://www.cisco.com/c/en/us/td/docs/security/asa/syslog/asa-syslog/syslog-messages-101001-to-199021.html#con_4769049>.

## Подтверждённый live-smoke

Команда: `uv run python tmp/smoke_agent.py`.

- `submitted new_mapping`, draft сохранён, `active_release=0`, публикации не было;
- open feedback: 0;
- `acl_hit_first_hex=0x6921d058 → datafield3`;
- `acl_hit_last_hex=0x00000000 → datafield4`;
- `acl_hit_kind=first_hit → datafield2`;
- `source_interface=Outside → interface`, dedicated target вместо fallback;
- `destination_interface=PUB_DMZ → datafield1`;
- `acl_hit_count=1 → count.packets`;
- model metrics последнего прогона: 38 calls, 984766 total tokens.

Артефакты: `tmp/smoke_taxonomy_report.json` и `tmp/smoke_taxonomy_trace.jsonl`.
Метрики относятся только к этому прогону и не являются performance SLA.

## Подтверждённый deterministic replay

Команда: `uv run python tmp/acceptance_cisco_mapping.py --replay-only`.

- 11 сохранённых MappingDefinitions, 49 normalized FieldDefinitions;
- 1752/1752 events приняты;
- 1752/1752 одинаковых результатов во втором проходе;
- required fields и exact event/lineage keys проверены для каждого row;
- corpus/release hashes совпали;
- 0 LLM calls, 0 tokens, open feedback 0;
- длительность последнего прогона: 7.791 seconds.

Артефакты: `tmp/taxonomy-cisco-acceptance/manifest.json`, summaries и replay JSONL.

## Статические и integration gates

- `src/taxonomy_agent`: `just test` — Ruff, Pyright, domain docs, error catalog,
  4 import contracts и **71 passed / 1 deselected**.
- `src/agent_core`: Ruff и **48 passed**.
- `checks/check-fast.ps1`: parser **182 passed**, normalization **164 passed**,
  taxonomy **71 passed**, web **5 passed**; Ruff/Pyright/import contracts зелёные.
- `checks/check-db.ps1`: parser **79 passed / 2 skipped**, normalization
  **104 passed**, taxonomy **1 passed**; Alembic upgrade head выполнен для всех
  трёх схем.
- `git diff --check` не выявил whitespace errors.

## Границы доказательства

- Replay доказывает детерминизм и структурную валидность сохранённых definitions на
  Cisco corpus, а не универсальную семантическую правильность всех mappings.
- Engine не может оценить смысл произвольной unused reason. Поэтому после изменений
  prompt/guidelines нужен live-smoke с assertions на содержимое event, а не только на
  статус case. Это осознанное разделение: код не пытается угадывать семантику текста.
- Live-smoke исследует один representative parser. Остальные 10 definitions проходят
  offline full-corpus validation; 11 обязательных LLM-запусков больше нет.
- Static corpus ограничен 11 Cisco parser IDs и 1752 rows. Это не сертификация других
  vendors, parser releases или normalization schemas.
- Taxonomy отсутствует в `src/web`; операторский web UI сейчас обслуживает parser и
  normalization.
- Exchange с parser/normalization у taxonomy не реализован. Текущий typed input —
  observation; feedback хранится в собственной taxonomy схеме.
- Outbox и Dream намеренно отсутствуют; их таблицы и заготовки не нужны текущему
  потребителю. Resume и controller repairs неполных mappings не поддерживаются.
- Semantic search зависит от внешнего embedding provider. При сбое поиск остаётся
  доступен lexical fallback и обязан честно вернуть `provider_mode`; это не скрытый
  semantic success.

## Документация

Корневые README/AGENTS и `agent_core` обновлены: учтён третий агент, taxonomy verdicts,
feedback и проверки всех затронутых потребителей. README пакета синхронизирован с
фактическими `--metadata-only` / `--replay-only` / `--live`; устаревшие 11 live-запусков,
`--resume`, aggregate publication и controller repairs из инструкций удалены.

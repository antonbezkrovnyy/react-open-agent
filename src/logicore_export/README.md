# logicore-export

Независимый read-only пакет и HTTP-сервис: **последние сохранённые MP SIEM XP normalization rules → один `normalization.yml` для Saturn/Логикора + `results.json` для разработки**.

Пакет не обращается к БД, не импортирует Taxonomy/Parser/Normalization, не запускает LLM и не изменяет Registry. XP-формулы поставляет owning Taxonomy API, а конвертацию выполняет vendored [`mpsiem_xp_converter`](../mpsiem_xp_converter/README.md).

> Taxonomy `/v1/mp-artifacts/latest-formulas` реализован. Источник обязан работать с `TAXONOMY_MODE=mp`: в default Factory mode MP-only endpoint возвращает HTTP 409, который Export преобразует в свой sanitized 503 source error.

## Границы

Что делает:

- запрашивает по HTTP последнюю XP-формулу для каждого `(parser_id, taxonomy)`;
- проверяет SHA-256 точного UTF-8 содержимого;
- передаёт весь набор в normalization converter;
- отдаёт один YAML со всеми успешными правилами;
- сохраняет per-rule ошибки в development report.

Чего намеренно нет:

- correlation, Logstash и Ruby;
- подключения к `taxonomy_mp_xp_artifacts` или другой БД;
- выбора/изменения Taxonomy releases;
- cases, drafts, releases, миграций и серверного хранения экспортов;
- исправления неподдерживаемых формул и повторных попыток через LLM;
- собственного XP parser или ручной правки VRL;
- загрузки YAML в Логикор и runtime acceptance.

## Архитектура

```text
Taxonomy DB
    │ владеет Taxonomy
    ▼
Taxonomy /v1/mp-artifacts/latest-formulas
    │ HTTP, последняя taxonomy_release на parser_id + reference
    ▼
logicore_export.sources.TaxonomyFormulaSource
    │ list[XpFormula]
    ▼
logicore_export.services.convert_formulas
    │ mpsiem_xp_converter.convert_norm_rules + dump_norm_rules_to_string
    ├── /v1/normalization.yml
    └── /v1/results.json
```

Направление зависимостей:

```text
entrypoints → sources → domain
     │           │
     └→ services → domain + mpsiem_xp_converter
```

### Состав пакета

| Путь | Ответственность |
|---|---|
| `domain/models.py` | Закрытые Pydantic-модели источника, YAML export и report |
| `services/conversion.py` | Детерминированная batch-конвертация без I/O |
| `sources/taxonomy.py` | HTTP-контракт к owning Taxonomy API |
| `entrypoints/api.py` | Bearer auth, downloadable responses, публичные HTTP errors |
| `config.py` | Typed env-настройки и redacted diagnostics |
| `errors.py` | `ERROR_CATALOG` и транспортные исключения |
| `Dockerfile` | Standalone Python 3.14 image без agent dependencies |

## Source contract

`TaxonomyFormulaSource` выполняет:

```http
GET {LOGICORE_EXPORT_TAXONOMY_URL}/v1/mp-artifacts/latest-formulas
Authorization: Bearer <LOGICORE_EXPORT_UPSTREAM_BEARER_TOKEN>
```

Authorization header отправляется только при настроенном upstream token.

Ожидаемый ответ:

```json
{
  "ok": true,
  "items": [
    {
      "artifact_id": "content-derived-artifact-id",
      "parser_id": "rubackup.603.pool_group_deleted",
      "taxonomy_release": 8,
      "taxonomy": "mp_siem_28.0",
      "formula_sha256": "64 lowercase hex characters",
      "formula": "TEXT = '...'\n..."
    }
  ]
}
```

Обязанности источника:

- вернуть **одну последнюю по `taxonomy_release` запись для каждого `(parser_id, taxonomy)`**;
- не включать исторические дубли;
- передать точный текст `formula.xp` без newline normalization;
- вычислить `formula_sha256` от тех же UTF-8 bytes;
- не ограничивать набор текущими 50/100-item list endpoints.

`artifact_id` становится YAML `uuid`, `parser_id` — YAML `name`.

Невалидный envelope, HTTP error или несоответствие модели дают `logicore_export_source_failed` без утечки URL, token или тела ответа.

## Библиотечный API

```python
import hashlib

from logicore_export import XpFormula, convert_formulas

formula = "TEXT = '{$a=WORD}'\nmsgid = $a\n"
source = XpFormula(
    artifact_id="artifact-1",
    parser_id="parser.example",
    taxonomy_release=8,
    taxonomy="mp_siem_28.0",
    formula_sha256=hashlib.sha256(formula.encode("utf-8")).hexdigest(),
    formula=formula,
)

exported = convert_formulas([source])

yaml_text = exported.yaml
report_dict = exported.report.model_dump(mode="json")
```

Публично экспортируются:

- `XpFormula`;
- `ConversionItem`;
- `ConversionReport`;
- `LogicoreExport`;
- `convert_formulas()`.

## Детерминизм и ошибки

Перед конвертацией элементы сортируются по `(parser_id, taxonomy, artifact_id)`. Поэтому порядок ответа источника не меняет YAML или report.

Для каждого элемента:

1. SHA-256 `formula.encode("utf-8")` сверяется с `formula_sha256`.
2. Все элементы передаются одним `NormRulesInput` в `convert_norm_rules()`.
3. Проверяется one-to-one cardinality между исходными правилами и результатами.
4. `success` попадает в общий `rules`, `failure` — только в report.

Особые случаи:

- пустая `formula` — обычный per-rule `failure`, остальные продолжаются;
- пустой набор — валидный YAML с `appendix: null` и `rules: []`;
- если все правила failed — HTTP 200 и YAML с `rules: []`;
- hash mismatch — повреждённый source snapshot, экспорт отклоняется целиком, а не маскируется под языковую ошибку;
- `appendix.xp` искусственно не создаётся;
- валидный upstream `parser_id="appendix.xp"` зарезервирован самим конвертером: Export возвращает для него development `failure`, не допускает молчаливого исчезновения success-правила или подмены общего appendix;
- каждый converter `success` проверяется на наличие output rule с соответствующим `artifact_id`.

`source_set_sha256` вычисляется из отсортированных `artifact_id`, `parser_id`, `taxonomy`, `taxonomy_release` и `formula_sha256`. Тот же reference записывается в каждый development item; версия конвертера указывается отдельно.

## Пример YAML

Для формулы из библиотечного примера:

```yaml
---
appendix: null
rules:
- name: "parser.example"
  uuid: "artifact-1"
  subformulas: null
  rule_info:
    grok:
      kind: TEXT
      pattern: "{$a=WORD}"
    condition: null
    body: |
      ."msgid" = mp_string(."$a")
...
```

## Development report

`GET /v1/results.json` возвращает:

```json
{
  "source_set_sha256": "64 hex characters",
  "converter_version": "0.2.0",
  "total": 2,
  "succeeded": 1,
  "failed": 1,
  "items": [
    {
      "artifact_id": "artifact-broken",
      "parser_id": "parser.broken",
      "taxonomy_release": 8,
      "taxonomy": "mp_siem_28.0",
      "formula_sha256": "64 hex characters",
      "status": "failure",
      "error_message": "Исходная диагностика конвертера"
    },
    {
      "artifact_id": "artifact-good",
      "parser_id": "parser.good",
      "taxonomy_release": 8,
      "taxonomy": "mp_siem_28.0",
      "formula_sha256": "64 hex characters",
      "status": "success",
      "error_message": null
    }
  ]
}
```

Report предназначен для разработки. Он не меняет статусы Registry и не требует исправления каждой неподдерживаемой формулы.

## HTTP API

| Endpoint | Результат |
|---|---|
| `GET /v1/normalization.yml` | `application/yaml`, attachment `normalization.yml` |
| `GET /v1/results.json` | JSON attachment `results.json` |
| `GET /health/live` | 200 `live` без source calls; используется Docker healthcheck |
| `GET /health/ready` | 200 `ready`; 503 `unsupported` для non-MP target или `unavailable` при source failure |

Readiness делает только lightweight Taxonomy `/health/ready` probe и проверяет `mode=mp` +
`target_mode=mp`; формулы не скачиваются и конвертация не запускается. Ответы не содержат URL/секреты.

Оба download endpoint вызывают конвертацию заново из текущего source snapshot и возвращают header:

```text
X-Source-Set-Sha256: <source-set-hash>
```

Так как YAML и report скачиваются раздельно, клиент должен сравнить этот header. Совпадение подтверждает, что ответы относятся к одинаковому исходному набору; при изменении БД между запросами хэши могут отличаться.

### HTTP errors

| HTTP | Код | Значение |
|---|---|---|
| 200 с частичным YAML | per-rule `failure` в report | Неподдерживаемые правила пропущены |
| 401 | `logicore_export_api_unauthorized` | Неверный или отсутствующий bearer |
| 503 | `logicore_export_source_failed` | Taxonomy transport/contract failure |
| 500 | `logicore_export_failed` | Нарушение source identity или внутренняя assembly failure |

Публичный JSON содержит только `ok`, `error` и, где применимо, `exception_type`. Внутренние URL, токены, DSN и тело upstream-ответа не возвращаются.

## Настройка

| Переменная | Default | Назначение |
|---|---|---|
| `LOGICORE_EXPORT_API_HOST` | `127.0.0.1` | Listen address |
| `LOGICORE_EXPORT_API_PORT` | `8803` | Listen port |
| `LOGICORE_EXPORT_API_BEARER_TOKEN` | unset | Bearer, который требуется от клиентов |
| `LOGICORE_EXPORT_TAXONOMY_URL` | `http://127.0.0.1:8802` | Owning Taxonomy API |
| `LOGICORE_EXPORT_UPSTREAM_BEARER_TOKEN` | unset | Bearer для Taxonomy |
| `LOGICORE_EXPORT_UPSTREAM_TIMEOUT_SECONDS` | `30` | Timeout source request |

Пример — `.env.example`. Для production-like запуска bearer auth и сетевая политика должны задаваться инфраструктурой; пакет не заявляет TLS/HA.

## Запуск

### Локально

```powershell
cd src/logicore_export
uv sync
uv run logicore-export-api
```

Скачивание без настроенной API авторизации:

```powershell
curl.exe -o normalization.yml http://127.0.0.1:8803/v1/normalization.yml
curl.exe -o results.json http://127.0.0.1:8803/v1/results.json
```

При `LOGICORE_EXPORT_API_BEARER_TOKEN=secret`:

```powershell
curl.exe -H "Authorization: Bearer secret" -o normalization.yml http://127.0.0.1:8803/v1/normalization.yml
curl.exe -H "Authorization: Bearer secret" -o results.json http://127.0.0.1:8803/v1/results.json
```

### Docker

Build context — `src/`:

```powershell
cd src
docker build -f logicore_export/Dockerfile -t logicore-export:local .
docker run --rm `
  -p 127.0.0.1:8803:8803 `
  -e LOGICORE_EXPORT_API_HOST=0.0.0.0 `
  -e LOGICORE_EXPORT_TAXONOMY_URL=http://host.docker.internal:8802 `
  logicore-export:local
```

Корневой Compose также содержит `logicore-export` на порту `8803`. Для рабочего источника задайте
`TAXONOMY_MODE=mp`; полная MP-настройка и команды скачивания приведены в `docs/refactoring/RUNTIME.md`.

## Проверки

```powershell
cd src/logicore_export
uv sync
just test       # Ruff + import-linter + Pyright + pytest
just test-fast  # только pytest
```

Тесты покрывают:

- общий YAML и partial failure;
- пустой и детерминированно перемешанный набор;
- текущую RuBackup-формулу с `csv`, IP и DateTime;
- source contract и sanitization;
- YAML/report attachments и совпадающий source-set header;
- 401/503/500 error contracts.

Дополнительно для изменений packaging/Docker:

```powershell
uv build
cd ..
docker build -f logicore_export/Dockerfile -t logicore-export:local .
```

Тесты не требуют БД или live LLM.

Изолированный HTTP smoke с настоящими Taxonomy/PostgreSQL/Logicore Export запускается из корня:

```powershell
uv run --project src/taxonomy_agent python checks/smoke-logicore-export.py
```

Он создаёт и удаляет отдельные Compose project/volumes, заносит synthetic artifacts через owning Taxonomy service,
проверяет latest selection и partial report, затем сохраняет результаты в `tmp/logicore_export_smoke.*`.
Существующие реестры и БД не используются.
